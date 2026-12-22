#!/usr/bin/env python3
"""Deployment/configuration CLI. All backup operations use upstream Restic."""
import argparse
import base64
import datetime
import getpass
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
IMAGE = "ghcr.io/garethgeorge/backrest:v1.15.1"
SAFE_PATH = re.compile(r"/[A-Za-z0-9_./:+-]*\Z")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,49}\Z")
RETENTION = {"policyTimeBucketed": {"daily": 30, "weekly": 12, "monthly": 12, "yearly": 3}}


def fail(message):
    raise RuntimeError(message)


def run(args, **kw):
    # argv arrays only; no shell, and never print captured environments/secrets.
    kw.setdefault("check", True)
    return subprocess.run([str(x) for x in args], **kw)


def output(args):
    return run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


def write(path, content, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".new-")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save(path, data):
    write(path, json.dumps(data, indent=2) + "\n")


def safe_path(raw, exists=True):
    p = Path(raw)
    if not p.is_absolute() or not SAFE_PATH.fullmatch(str(p)) or ".." in p.parts:
        fail("Use an absolute Linux path without spaces, shell metacharacters or '..'.")
    p = p.resolve(strict=exists)
    if not SAFE_PATH.fullmatch(str(p)):
        fail("Resolved path contains unsupported characters")
    return p


def identifier(value):
    if not ID.fullmatch(value) or value in (".", ".."):
        fail("Use 1–50 letters, digits, dots, hyphens or underscores; start with a letter/digit.")
    return value


def under(a, b):
    return Path(a) == Path(b) or Path(b) in Path(a).parents


def state_dir():
    env = ROOT / ".env"
    if not env.exists():
        fail("Run scripts/install.sh first")
    values = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return safe_path(values["STATE_DIR"])


def load():
    state = state_dir()
    trusted_root_path(state)
    if state.stat().st_mode & 0o077:
        fail("Private state directory must have mode 0700")
    return state, json.loads((state / "endpoint.json").read_text())


def compose(state, *args, **kw):
    return run(["docker", "compose", "--project-directory", ROOT, "--env-file", ROOT / ".env",
                "-f", ROOT / "compose.yaml", "-f", state / "mounts.json", *args], **kw)


def require_root():
    if sys.platform != "linux" or os.geteuid() != 0:
        fail("Deployment requires root on Linux (not Docker Desktop/macOS). Offline tests work on macOS.")


def dependencies(*extra):
    require_root()
    names = ("docker", "findmnt", "lsblk", "tailscale", "ssh-keygen", "ssh-keyscan", "htpasswd", "systemctl", *extra)
    missing = [x for x in names if not shutil.which(x)]
    if missing:
        fail("Missing dependencies: " + ", ".join(missing) + ". See docs/SETUP.md.")
    output(["docker", "compose", "version"])
    output(["docker", "info", "--format", "{{.Architecture}}"])


def lsblk():
    return json.loads(output(["lsblk", "--json", "--bytes", "--paths", "-o",
                              "NAME,TYPE,SIZE,FSTYPE,UUID,MOUNTPOINTS,PKNAME,MODEL,SERIAL"]))["blockdevices"]


def flatten(nodes):
    for node in nodes:
        yield node
        yield from flatten(node.get("children", []))


def disks():
    result = []
    for n in flatten(lsblk()):
        if n.get("fstype") and n.get("uuid") and n.get("type") not in ("loop", "rom"):
            result.append(n)
    return result


def pick_disk(role, optional=True):
    while True:
        nodes = disks()
        print(f"\n{role}: choose an ALREADY MOUNTED filesystem; no format/mount/fstab changes.")
        for i, n in enumerate(nodes, 1):
            mounts = ",".join(x for x in n.get("mountpoints", []) if x) or "NOT MOUNTED"
            print(f" {i}) {n['name']}  {n['size']/2**30:.1f} GiB  {n['fstype']}  UUID={n['uuid']}  {mounts}")
        choice = input("Number, r to refresh after connecting a disk" + (", s to skip: " if optional else ": ")).strip()
        if choice.lower() == "r":
            continue
        if optional and choice.lower() == "s":
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(nodes):
            n = nodes[int(choice) - 1]
            mounts = [x for x in n.get("mountpoints", []) if x]
            if len(mounts) != 1:
                print("Mount this filesystem at exactly one stable mountpoint first, then refresh.")
                continue
            m = filesystem(safe_path(mounts[0]))
            if m["uuid"].lower() != n["uuid"].lower():
                fail("Filesystem changed during selection")
            if m["mount"] == "/" or m["mount"].startswith(("/boot", "/dev", "/proc", "/sys")):
                print("The OS/boot filesystem cannot be a backup destination.")
                continue
            return m


def physical(device):
    # A partition, LUKS mapping or LVM LV may resolve to multiple physical disks.
    rows = json.loads(output(["lsblk", "--json", "--inverse", "--paths", "-o", "NAME,TYPE", device]))["blockdevices"]
    result = sorted({n["name"] for n in flatten(rows) if n["type"] == "disk"})
    if not result:
        fail(f"Cannot identify physical storage for {device}; refuse ambiguous deployment")
    return result


def filesystem(path):
    d = json.loads(output(["findmnt", "--json", "--target", path, "-o", "TARGET,SOURCE,UUID,FSTYPE,MAJ:MIN,ID"]))["filesystems"][0]
    if not d.get("uuid") or d["fstype"] not in ("ext4", "xfs", "btrfs"):
        fail(f"{path}: requires identifiable Linux ext4, XFS or Btrfs storage")
    mount = str(safe_path(d["target"]))
    device = d["source"].split("[", 1)[0]
    return {"mount": mount, "uuid": d["uuid"], "fstype": d["fstype"],
            "device": d["maj:min"], "mount_id": str(d["id"]), "physical": physical(device)}


def validate_layout(cfg):
    sources = cfg["sources"]
    if not sources:
        fail("Select at least one source directory (use a disposable fixture for first tests)")
    dests = [cfg[x] for x in ("local", "incoming") if cfg.get(x)]
    for i, a in enumerate(dests):
        for b in dests[i + 1:]:
            if set(a["physical"]) & set(b["physical"]):
                fail("Local and incoming repositories must use different physical disks")
    for src in sources:
        p = Path(src["path"])
        if str(p) in ("/", "/dev", "/proc", "/sys", "/run", "/var/lib/docker"):
            fail(f"Unsafe or overly broad source: {p}")
        if under(p, cfg["state"]) or under(cfg["state"], p):
            fail("State/cache/repository secrets are recovered separately; do not recursively include state")
        for dest in dests:
            if set(src["fs"]["physical"]) & set(dest["physical"]):
                fail("Sources and each backup destination must be on distinct physical disks")
            if under(p, dest["mount"]) or under(dest["mount"], p):
                fail("A source must not contain or be inside a backup destination")
    if cfg.get("local") and set(cfg["system_fs"]["physical"]) & set(cfg["local"]["physical"]):
        fail("Local backup disk must differ from OS disk")
    if cfg.get("incoming") and set(cfg["system_fs"]["physical"]) & set(cfg["incoming"]["physical"]):
        fail("Incoming backup disk must differ from OS disk")


def verify_fs(expected):
    current = filesystem(expected["mount"])
    if current["mount"] != expected["mount"] or current["uuid"].lower() != expected["uuid"].lower():
        fail(f"Expected UUID {expected['uuid']} is not mounted at {expected['mount']}")
    return current


def volume_dir(fs, role):
    current = verify_fs(fs)
    path = Path(fs["mount"]) / ("mutual-offsite-local" if role == "local" else "mutual-offsite-incoming")
    # Never adopt someone else's existing folder, follow a symlink, chmod their
    # files, or place credentials into an old repository with unknown ownership.
    if path.is_symlink() or (path.exists() and (not path.is_dir() or any(path.iterdir()))):
        fail(f"Reserved backup directory already exists and is not empty: {path}. No existing files changed; import/recovery requires an explicit procedure.")
    path.mkdir(mode=0o700 if role == "local" else 0o755, exist_ok=True)
    marker = path / ".volume-id"
    if not marker.exists():
        write(marker, secrets.token_hex(32) + "\n", 0o644)
    current["path"] = str(path)
    current["token"] = marker.read_text().strip()
    return current


def source_mounts(cfg):
    mounts = []
    for i, s in enumerate(cfg["sources"]):
        mounts.append((s["path"], f"/sources/s{i:03d}", True))
    mounts.append((str(Path(cfg["state"]) / "canary"), "/sources/restore-canary", True))
    if cfg.get("db_jobs"):
        mounts.append((str(Path(cfg["state"]) / "dumps"), "/sources/db-dumps", True))
    if local_enabled(cfg):
        mounts.extend([(cfg["local"]["path"], "/local-guard", True),
                       (str(Path(cfg["local"]["path"]) / "repository"), "/repos/local", False)])
    return {"services": {"backrest": {"volumes": [
        {"type": "bind", "source": a, "target": b, "read_only": ro, "bind": {"create_host_path": False}}
        for a, b, ro in mounts]}}}


def refresh_guards(state, cfg):
    lines = []
    for src in cfg["sources"]:
        m = verify_fs(src["fs"])
        if not Path(src["path"]).is_dir():
            fail(f"Source disappeared: {src['path']}")
        # Sources may have a separate mount at the selected subdirectory.
        actual = filesystem(src["path"])
        if actual["uuid"] != m["uuid"] or actual["mount"] != m["mount"]:
            fail("Source filesystem changed")
        lines.append(["source", m["mount_id"], m["device"], m["mount"], "-", "-"])
    if local_enabled(cfg):
        m = verify_fs(cfg["local"])
        marker = Path(cfg["local"]["path"]) / ".volume-id"
        if marker.read_text().strip() != cfg["local"]["token"]:
            fail("Wrong local disk marker")
        lines.append(["local", m["mount_id"], m["device"], m["mount"], "/local-guard/.volume-id", cfg["local"]["token"]])
    write(state / "guards.tsv", "".join("\t".join(x) + "\n" for x in lines))


def hook(command, conditions):
    return {"conditions": conditions, "onError": "ON_ERROR_FATAL", "actionCommand": {"command": command}}


def repo_config(kind, uri):
    return {"id": kind, "uri": uri, "password": "${file:/secrets/" + kind + ".password}",
            "autoInitialize": False, "autoUnlock": False, "flags": ["--retry-lock=10m"],
            "prunePolicy": {"schedule": {"cron": "0 5 * * 2" if kind == "local" else "0 6 * * 3"}},
            "checkPolicy": {"schedule": {"cron": "0 4 * * 0" if kind == "local" else "0 4 * * 1"}, "structureOnly": True},
            "hooks": [hook("/scripts/restore-canary.sh " + kind + " {{ .ShellEscape .Repo.Uri }}", ["CONDITION_CHECK_SUCCESS"])]}


def excludes(cfg):
    result = ["**/.cache", "**/node_modules", "**/__pycache__", "**/.Trash-*", "**/lost+found", "/sources/db-dumps/.dump-in-progress"]
    for raw in cfg.get("raw_excludes", []):
        for i, src in enumerate(cfg["sources"]):
            if under(raw, src["path"]):
                relative = Path(raw).relative_to(src["path"])
                result.append(f"/sources/s{i:03d}/" + str(relative))
    # Defense in depth: no destination can enter source_mounts in the first place.
    return result


def plan_config(kind, cfg):
    paths = [f"/sources/s{i:03d}" for i in range(len(cfg["sources"]))] + ["/sources/restore-canary"]
    if cfg.get("db_jobs"):
        paths.append("/sources/db-dumps")
    return {"id": kind + "-data", "repo": kind, "paths": paths, "excludes": excludes(cfg),
            "backup_flags": ["--one-file-system", "--compression=auto"],
            "schedule": {"disabled": True}, "retention": RETENTION}


def password_file(state, name):
    p = state / "secrets" / (name + ".password")
    if not p.exists():
        write(p, secrets.token_urlsafe(48) + "\n")


def new_config(cfg, user, bcrypt_hash):
    result = {"version": 7, "modno": 1, "instance": cfg["instance"],
              "auth": {"disabled": False, "users": [{"name": user, "passwordBcrypt": base64.b64encode(bcrypt_hash.encode()).decode()}]},
              "repos": [], "plans": []}
    if cfg.get("local"):
        result["repos"].append(repo_config("local", "/repos/local"))
        result["plans"].append(plan_config("local", cfg))
    return result


def restic(state, kind, *args):
    cfg = json.loads((state / "config/config.json").read_text())
    repo = next(x for x in cfg["repos"] if x["id"] == kind)
    compose(state, "run", "--rm", "--no-deps", "--entrypoint", "/scripts/restic-guard.sh", "backrest",
            "--repo", repo["uri"], "--password-file", f"/secrets/{kind}.password", *args)


def ensure_idle(state):
    ids = output(["docker", "ps", "-q", "--filter", "label=com.docker.compose.project=mutual-offsite-backup"])
    if ids:
        fail("Stop this backup stack first: sudo python3 scripts/manage.py stop. Other services are unaffected.")


def trusted_root_path(path):
    for p in (Path(path), *Path(path).parents):
        st = p.stat()
        if st.st_uid != 0 or st.st_mode & 0o022:
            fail(f"Root service path must be root-owned and not group/world writable: {p}")


def unit_files(state, cfg):
    trusted_root_path(ROOT / "scripts/manage.py")
    unit = f"""[Unit]
Description=Private Backrest deployment with disk guards
Requires=docker.service
After=docker.service tailscaled.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/python3 {ROOT}/scripts/manage.py start
ExecStop=/usr/bin/python3 {ROOT}/scripts/manage.py stop
TimeoutStartSec=180
Restart=on-failure
RestartSec=30

[Install]
WantedBy=multi-user.target
"""
    write("/etc/systemd/system/mutual-offsite-backup.service", unit, 0o644)
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "mutual-offsite-backup.service"])


def configure_db_jobs(state, cfg, manifest):
    jobs = json.loads(Path(manifest).read_text())["jobs"] if manifest else []
    raw = []
    names = set()
    for j in jobs:
        name = identifier(j["name"])
        if name in names:
            fail("Duplicate database dump names")
        names.add(name)
        if j["type"] == "postgres":
            for key in ("container", "user", "database"):
                identifier(j[key])
            inspect = json.loads(output(["docker", "inspect", j["container"]]))[0]
            if "postgres" not in inspect["Config"]["Image"].lower():
                fail("Postgres dump job must target an inventoried PostgreSQL image")
            raw.extend(m["Source"] for m in inspect["Mounts"] if m["Destination"].startswith("/var/lib/postgresql"))
            j["source_filesystems"] = [filesystem(m["Source"]) for m in inspect["Mounts"]
                                       if m["Destination"].startswith("/var/lib/postgresql")]
        elif j["type"] == "sqlite":
            j["path"] = str(safe_path(j["path"]))
            j["source_filesystems"] = [filesystem(j["path"])]
            raw.extend([j["path"], j["path"] + "-wal", j["path"] + "-shm"])
        else:
            fail("Supported dump jobs: postgres (pg_dump -Fc) and sqlite (official backup API). Other DBs require an audited recipe.")
    cfg["db_jobs"] = jobs
    cfg["raw_excludes"] = raw
    audit_databases(cfg)
    if jobs:
        (state / "dumps").mkdir(mode=0o700, exist_ok=True)
        write(state / "dumps/required", "Managed consistent dumps, maximum age 2 hours\n")


def audit_databases(cfg):
    """Reject known raw databases in sources unless a consistent export exists."""
    jobs = cfg.get("db_jobs", [])
    ids = output(["docker", "ps", "-aq"]).splitlines()
    for container_id in ids:
        c = json.loads(output(["docker", "inspect", container_id]))[0]
        image = c["Config"]["Image"].lower()
        if not any(x in image for x in ("postgres", "mysql", "mariadb", "mongo", "redis", "valkey")):
            continue
        for mount in c.get("Mounts", []):
            raw = mount["Source"]
            if not any(under(raw, s["path"]) or under(s["path"], raw) for s in cfg["sources"]):
                continue
            if any(j["type"] == "postgres" and j["container"] == c["Name"].lstrip("/") for j in jobs) and "postgres" in image:
                if raw not in cfg["raw_excludes"]:
                    cfg["raw_excludes"].append(raw)
            else:
                fail("A selected source includes raw data of database container " + c["Name"] + ". Supply an official consistent export or select narrower source directories excluding that data.")
    sqlite_paths = {j["path"] for j in jobs if j["type"] == "sqlite"}
    # A filename-assisted check, not a complete detector of every embedded DB.
    for source in cfg["sources"]:
        for directory, subdirs, files in os.walk(source["path"], followlinks=False):
            subdirs[:] = [x for x in subdirs if x not in (".git", "node_modules", ".cache", "__pycache__")
                          and not any(under(Path(directory) / x, p) for p in cfg["raw_excludes"])]
            for name in files:
                path = Path(directory) / name
                if any(under(path, omitted) for omitted in cfg.get("raw_excludes", [])):
                    continue
                if path.suffix.lower() not in (".db", ".sqlite", ".sqlite3") or path.is_symlink():
                    continue
                with path.open("rb") as f:
                    is_sqlite = f.read(16) == b"SQLite format 3\x00"
                if is_sqlite and str(path) not in sqlite_paths:
                    fail(f"SQLite database needs a declared consistent export: {path}")


def dump_databases(state, cfg):
    import fcntl
    lock = open(state / "dump.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    directory = state / "dumps"
    temporary = directory / ".dump-in-progress"
    try:
        for j in cfg.get("db_jobs", []):
            for fs in j.get("source_filesystems", []):
                verify_fs(fs)
            if temporary.exists():
                temporary.unlink()
            if j["type"] == "postgres":
                with temporary.open("wb") as f:
                    run(["docker", "exec", j["container"], "pg_dump", "-U", j["user"], "-d", j["database"], "-Fc"], stdout=f)
                with temporary.open("rb") as f:
                    run(["docker", "exec", "-i", j["container"], "pg_restore", "--list"], stdin=f, stdout=subprocess.DEVNULL)
                suffix = ".pgdump"
            else:
                # sqlite3.Connection.backup uses SQLite's official Online Backup API.
                source = sqlite3.connect(Path(j["path"]).as_uri() + "?mode=ro", uri=True, timeout=30)
                target = sqlite3.connect(temporary)
                try:
                    source.backup(target, pages=256, sleep=0.1)
                    if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        fail("SQLite backup integrity check failed")
                finally:
                    target.close()
                    source.close()
                suffix = ".sqlite"
            if not temporary.stat().st_size:
                fail("Empty database dump")
            temporary.chmod(0o600)
            os.replace(temporary, directory / (j["name"] + suffix))
        write(directory / "completed", str(int(time.time())) + "\n")
        (directory / "failed").unlink(missing_ok=True)
    except Exception:
        write(directory / "failed", "Dump failed; inspect journalctl -u mutual-backup-dumps\n")
        raise
    finally:
        temporary.unlink(missing_ok=True)
        lock.close()


def db_timer(state, cfg):
    if not cfg.get("db_jobs"):
        return
    dump_databases(state, cfg)
    write("/etc/systemd/system/mutual-backup-dumps.service", f"""[Unit]
Description=Consistent database exports for Backrest
After=docker.service
[Service]
Type=oneshot
UMask=0077
ExecStart=/usr/bin/python3 {ROOT}/scripts/manage.py dump
TimeoutStartSec=7200
""", 0o644)
    write("/etc/systemd/system/mutual-backup-dumps.timer", """[Unit]
Description=Hourly database export (freshness checked before backups)
[Timer]
OnCalendar=hourly
Persistent=true
RandomizedDelaySec=120
[Install]
WantedBy=timers.target
""", 0o644)
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", "mutual-backup-dumps.timer"])


def install(args):
    dependencies()
    safe_path(str(ROOT))
    if (ROOT / ".env").exists():
        state, cfg = load()
        verify_configuration(state, cfg)
        print("Existing installation preserved; GUI changes, passwords and snapshots were not overwritten.")
        print("Use manage.py local to add Disk 2 later; manage.py start to start.")
        return
    trusted_root_path(ROOT / "scripts/manage.py")
    print(output(["lsblk", "-e7", "-o", "NAME,TYPE,SIZE,FSTYPE,UUID,MOUNTPOINTS"]))
    state = safe_path(input("Private state directory [/var/lib/mutual-offsite-backup]: ").strip() or "/var/lib/mutual-offsite-backup", exists=False)
    if under(state, ROOT) or under(ROOT, state):
        fail("Keep private state outside the distributable repository")
    cfg = {"state": str(state), "instance": identifier(input("Unique instance name (e.g. your-name-backup): ").strip()),
           "system_fs": filesystem("/"), "sources": [], "local": None, "incoming": None}
    print("Choose explicit source DIRECTORIES. For initial tests use only a disposable fixture. Empty line ends selection.")
    while True:
        raw = input("Source directory: ").strip()
        if not raw:
            break
        p = safe_path(raw)
        if not p.is_dir():
            fail("Source must be a directory")
        cfg["sources"].append({"path": str(p), "fs": filesystem(p)})
    cfg["local"] = pick_disk("Disk 2 — YOUR optional local backup")
    cfg["incoming"] = pick_disk("Disk 3 — REMOTE backups RECEIVED from your peer (not your offsite destination)")
    validate_layout(cfg)
    for role, name in (("local", "mutual-offsite-local"), ("incoming", "mutual-offsite-incoming")):
        if cfg.get(role):
            print(f"{role}: create only {Path(cfg[role]['mount']) / name}; existing disk contents are preserved.")
    print("Review selected layout:\n" + json.dumps(cfg, indent=2))
    if input("Create the above new deployment (type INSTALL): ") != "INSTALL":
        fail("Cancelled without changing disks or services")
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    trusted_root_path(state)
    if state.stat().st_mode & 0o077:
        fail("Choose a root-owned 0700 private state directory")
    if any(state.iterdir()):
        fail("State directory is nonempty but this checkout has no .env; recover the existing deployment instead of overwriting it")
    for directory in ("config", "data", "cache", "secrets", "ssh", "canary"):
        (state / directory).mkdir(mode=0o700)
    write(state / "canary/known.txt", secrets.token_hex(32) + "\n")
    for role in ("local", "incoming"):
        if cfg.get(role):
            cfg[role] = volume_dir(cfg[role], role)
    if cfg.get("local"):
        (Path(cfg["local"]["path"]) / "repository").mkdir(mode=0o700, exist_ok=True)
    configure_db_jobs(state, cfg, args.databases)
    user = identifier(input("Backrest GUI username [admin]: ").strip() or "admin")
    password = getpass.getpass("Backrest GUI password (minimum 16 characters): ")
    if len(password) < 16 or len(password.encode()) > 72 or password != getpass.getpass("Repeat password: "):
        fail("Passwords differ or length is outside 16 characters / 72 bytes")
    hashed = run(["htpasswd", "-niBC", "12", user], input=password + "\n", text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip().split(":", 1)[1]
    password_file(state, "local")
    password_file(state, "offsite")
    run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "mutual-backup-only", "-f", state / "ssh/id_ed25519"])
    write(state / "ssh/known_hosts", "")
    write(state / "ssh/config", "Host *\n    BatchMode yes\n    IdentitiesOnly yes\n    StrictHostKeyChecking yes\n    UserKnownHostsFile /root/.ssh/known_hosts\n    IdentityFile /root/.ssh/id_ed25519\n    ConnectTimeout 15\n    ServerAliveInterval 15\n    ServerAliveCountMax 3\n")
    save(state / "config/config.json", new_config(cfg, user, hashed))
    save(state / "endpoint.json", cfg)
    write(ROOT / ".env", f"STATE_DIR={state}\nGUI_BIND=127.0.0.1\nGUI_PORT=9898\nTZ=Europe/Rome\n")
    save(state / "mounts.json", source_mounts(cfg))
    refresh_guards(state, cfg)
    compose(state, "config", "--quiet")
    compose(state, "pull")
    print("Bundled Restic:")
    compose(state, "run", "--rm", "--no-deps", "--entrypoint", "/bin/restic", "backrest", "version")
    if cfg.get("local"):
        repository = Path(cfg["local"]["path"]) / "repository"
        if (repository / "config").exists():
            restic(state, "local", "cat", "config")
        elif any(repository.iterdir()):
            fail("Local repository is nonempty but uninitialized; refusing to overwrite")
        else:
            restic(state, "local", "init", "--repository-version", "2")
    unit_files(state, cfg)
    db_timer(state, cfg)
    start(state, cfg)
    print("GUI: http://127.0.0.1:9898 (SSH tunnel initially). Schedules start DISABLED for disposable-data testing.")
    print("Export offline recovery credentials before using real data. See docs/RECOVERY.md.")


def verify_configuration(state, cfg):
    validate_layout(cfg)
    for role in ("local", "incoming"):
        if cfg.get(role):
            if role == "local" and not local_enabled(cfg):
                continue
            fs = cfg[role]
            verify_fs(fs)
            if (Path(fs["path"]) / ".volume-id").read_text().strip() != fs["token"]:
                fail(f"Incorrect {role} disk marker")
    for src in cfg["sources"]:
        verify_fs(src["fs"])


def start(state, cfg):
    # Recreate after mount ID changes so Docker cannot keep a stale bind mount.
    ensure_idle(state)
    validate_layout(cfg)
    refresh_guards(state, cfg)
    try:
        compose(state, "up", "-d", "--force-recreate", "--wait", "--wait-timeout", "120")
    except subprocess.SubprocessError:
        compose(state, "stop", "-t", "60")
        raise


def local_enabled(cfg):
    return bool(cfg.get("local") and cfg["local"].get("enabled", True))


def local(state, cfg, args):
    ensure_idle(state)
    if cfg.get("local"):
        if args.action not in ("enable", "disable"):
            print("Use manage.py local enable|disable. Disable stops local schedules and detaches Disk 2 from this container; offsite stays independent.")
            return
        if local_enabled(cfg) == (args.action == "enable"):
            print("Local destination already in requested state; nothing changed.")
            return
        cfg["local"]["enabled"] = args.action == "enable"
        if local_enabled(cfg):
            verify_fs(cfg["local"])
        config_path = state / "config/config.json"
        config = json.loads(config_path.read_text())
        for plan in config["plans"]:
            if plan["repo"] == "local":
                plan["schedule"] = {"disabled": True}
        for repo in config["repos"]:
            if repo["id"] == "local":
                if not local_enabled(cfg):
                    cfg["local"]["saved_policies"] = {k: repo[k] for k in ("checkPolicy", "prunePolicy", "forgetPolicy") if k in repo}
                    for k in cfg["local"]["saved_policies"]:
                        repo[k] = {"schedule": {"disabled": True}}
                else:
                    repo.update(cfg["local"].get("saved_policies", {}))
        save(config_path, config)
        save(state / "endpoint.json", cfg)
        save(state / "mounts.json", source_mounts(cfg))
        refresh_guards(state, cfg)
        print("Local destination " + args.action + "d. Start stack. Local backup schedule remains disabled; enable it in GUI when ready.")
        return
    disk = pick_disk("Add optional Disk 2")
    if disk is None:
        return
    cfg["local"] = disk
    validate_layout(cfg)
    cfg["local"] = volume_dir(disk, "local")
    repository = Path(cfg["local"]["path"]) / "repository"
    repository.mkdir(mode=0o700, exist_ok=True)
    if any(repository.iterdir()):
        fail("Choose an empty repository directory; existing repositories require an explicit recovery/import")
    config = json.loads((state / "config/config.json").read_text())
    if any(x["id"] == "local" for x in config["repos"]):
        fail("GUI already contains a local repo; reconcile manually")
    config["repos"].append(repo_config("local", "/repos/local"))
    config["plans"].append(plan_config("local", cfg))
    save(state / "config/config.json", config)
    save(state / "endpoint.json", cfg)
    save(state / "mounts.json", source_mounts(cfg))
    refresh_guards(state, cfg)
    restic(state, "local", "init", "--repository-version", "2")
    print("Local repository added, schedule disabled. Start the stack and enable it in the GUI after a restore test.")


def private_host(host):
    if host.endswith(".ts.net") and re.fullmatch(r"[A-Za-z0-9.-]+\.ts\.net", host):
        return host
    try:
        if ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10"):
            return host
    except ValueError:
        pass
    fail("Use the peer's Tailscale IPv4 or full .ts.net name, never a public/LAN destination")


def setup_send(state, cfg, args):
    ensure_idle(state)
    if not all((args.host, args.user, args.fingerprint)):
        fail("send requires --host, --user, --fingerprint SHA256:... (obtained independently from the peer)")
    host = private_host(args.host)
    user = identifier(args.user)
    if not 1024 <= args.port <= 65535:
        fail("Use a dedicated non-administrative SFTP port >= 1024")
    output(["tailscale", "ping", "--c=1", "--timeout=10s", host])
    # Scan alone is untrusted: compare the independently supplied fingerprint.
    keys = output(["ssh-keyscan", "-T", "10", "-t", "ed25519", "-p", str(args.port), host])
    lines = [line for line in keys.splitlines() if line and not line.startswith("#")]
    if len(lines) != 1:
        fail("Expected exactly one Ed25519 host key")
    with tempfile.NamedTemporaryFile(mode="w+") as f:
        f.write(lines[0] + "\n"); f.flush()
        actual = output(["ssh-keygen", "-lf", f.name, "-E", "sha256"]).split()[1]
    if actual != args.fingerprint:
        fail("HOST KEY FINGERPRINT MISMATCH: no configuration changed")
    config_path = state / "config/config.json"
    config = json.loads(config_path.read_text())
    if any(x["id"] == "offsite" for x in config["repos"]):
        fail("Offsite repo exists; preserve its credentials and use GUI settings for changes")
    old_config = config_path.read_text()
    old_hosts = (state / "ssh/known_hosts").read_text()
    old_ssh = (state / "ssh/config").read_text()
    write(state / "ssh/known_hosts", lines[0] + "\n")
    ssh_config = (state / "ssh/config").read_text()
    write(state / "ssh/config", f"Host backup-peer\n    HostName {host}\n    Port {args.port}\n    User {user}\n" + ssh_config)
    remote_path = str(safe_path(args.remote_path, exists=False))
    uri = "sftp:backup-peer:" + remote_path
    config["repos"].append(repo_config("offsite", uri))
    config["plans"].append(plan_config("offsite", cfg))
    save(config_path, config)
    # Initialization is explicit. Never treat a generic connectivity/auth error as
    # permission to initialize or overwrite an existing repository.
    try:
        if args.initialize_empty:
            try:
                restic(state, "offsite", "init", "--repository-version", "2")
            except subprocess.SubprocessError:
                # Retry after an interrupted init can find an already valid repo.
                # Opening with our saved password is safe; no overwrite/reset.
                restic(state, "offsite", "cat", "config")
        else:
            restic(state, "offsite", "cat", "config")
    except Exception:
        write(config_path, old_config)
        write(state / "ssh/known_hosts", old_hosts)
        write(state / "ssh/config", old_ssh)
        raise
    cfg["peer"] = {"host": host, "port": args.port, "user": user, "fingerprint": actual, "uri": uri}
    save(state / "endpoint.json", cfg)
    print("Independent offsite repo configured. Start stack; run a manual fixture backup and restore, then enable schedule in GUI.")


def setup_receive(state, cfg, args):
    if not 1024 <= args.port <= 65535:
        fail("SFTP port must be >= 1024")
    if not cfg.get("incoming"):
        cfg["incoming"] = pick_disk("Disk 3 — encrypted repository RECEIVED from peer", optional=False)
        validate_layout(cfg)
        cfg["incoming"] = volume_dir(cfg["incoming"], "incoming")
    fs = cfg["incoming"]
    verify_fs(fs)
    if not args.public_key:
        fail("receive requires --public-key /path/to/PEER-id_ed25519.pub")
    keypath = safe_path(args.public_key)
    key = keypath.read_text().strip()
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+={0,3}(?: [^\r\n]*)?", key):
        fail("Provide one plain Ed25519 public key, no authorized_keys options")
    output(["ssh-keygen", "-lf", keypath])
    trusted_root_path(ROOT / "scripts/authorize-peer.sh")
    chroot = Path(fs["path"])
    chroot.chmod(0o755)
    trusted_root_path(chroot)
    peer_user = "mutual-backup-peer"
    existing = subprocess.run(["getent", "passwd", peer_user], capture_output=True, text=True)
    if existing.returncode == 0:
        if not cfg.get("receiver"):
            fail("Account mutual-backup-peer already exists and is not owned by this deployment")
    else:
        run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/repo", "--shell", "/usr/sbin/nologin", peer_user])
    import pwd
    account = pwd.getpwnam(peer_user)
    writable = chroot / "repo"
    writable.mkdir(mode=0o700, exist_ok=True)
    os.chown(writable, account.pw_uid, account.pw_gid)
    write(state / "peer_authorized_keys", "restrict " + key + "\n")
    # Server identity stays outside the client's .ssh mount in Backrest.
    (state / "receiver").mkdir(mode=0o700, exist_ok=True)
    host_key = state / "receiver/host_ed25519"
    if not host_key.exists():
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "mutual-backup-host", "-f", host_key])
    bind = output(["tailscale", "ip", "-4"]).splitlines()[0]
    private_host(bind)
    if not 1024 <= args.port <= 65535:
        fail("SFTP port must be >= 1024")
    conf = f"""Port {args.port}
ListenAddress {bind}
AddressFamily inet
HostKey {host_key}
PidFile /run/mutual-backup-sshd.pid
UsePAM yes
PermitRootLogin no
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
AuthenticationMethods publickey
AllowUsers {peer_user}
AuthorizedKeysFile none
AuthorizedKeysCommand {ROOT}/scripts/authorize-peer.sh %u
AuthorizedKeysCommandUser root
StrictModes yes
ChrootDirectory {chroot}
ForceCommand internal-sftp -d /repo -u 077
Subsystem sftp internal-sftp
DisableForwarding yes
AllowAgentForwarding no
AllowTcpForwarding no
X11Forwarding no
PermitTunnel no
PermitTTY no
PermitUserRC no
PermitUserEnvironment no
MaxAuthTries 3
LogLevel VERBOSE
"""
    write(state / "sshd_config", conf)
    Path("/run/sshd").mkdir(mode=0o755, exist_ok=True)
    run(["/usr/sbin/sshd", "-t", "-f", state / "sshd_config"])
    mount_unit = output(["systemd-escape", "--path", "--suffix=mount", fs["mount"]])
    write("/etc/systemd/system/mutual-backup-sftp.service", f"""[Unit]
Description=Dedicated private SFTP-only backup receiver (existing OpenSSH binary)
After=tailscaled.service network-online.target {mount_unit}
BindsTo={mount_unit}
RequiresMountsFor={chroot}
[Service]
Type=simple
ExecStartPre=/usr/bin/python3 {ROOT}/scripts/manage.py check-incoming
ExecStart=/usr/sbin/sshd -D -e -f {state}/sshd_config
Restart=on-failure
RestartSec=15
[Install]
WantedBy=multi-user.target
""", 0o644)
    cfg["receiver"] = {"user": peer_user, "port": args.port, "bind": bind}
    save(state / "endpoint.json", cfg)
    run(["systemctl", "daemon-reload"])
    # Do NOT start before the owner explicitly confirms policy review via CLI flag.
    if args.acl_reviewed:
        run(["systemctl", "enable", "--now", "mutual-backup-sftp.service"])
        run(["systemctl", "restart", "mutual-backup-sftp.service"])
    print("Receiver prepared" + (" and started." if args.acl_reviewed else "; NOT started. Review docs/NETWORK.md, then run receive again with --acl-reviewed."))
    print("Give peer only host/port, username, this PUBLIC fingerprint and the path /repo/repository:")
    print(output(["ssh-keygen", "-lf", str(host_key) + ".pub", "-E", "sha256"]))


def check_incoming(cfg):
    fs = cfg.get("incoming")
    if not fs:
        fail("No incoming disk configured")
    verify_fs(fs)
    if (Path(fs["path"]) / ".volume-id").read_text().strip() != fs["token"]:
        fail("Wrong incoming disk marker")


def publish_gui(state, cfg, args):
    ensure_idle(state)
    if not args.acl_reviewed:
        fail("Review and test tailnet policy per docs/NETWORK.md, then pass --acl-reviewed. No policies are changed automatically.")
    bind = output(["tailscale", "ip", "-4"]).splitlines()[0]
    private_host(bind)
    config = json.loads((state / "config/config.json").read_text())
    if config.get("auth", {}).get("disabled", True) or not config["auth"].get("users"):
        fail("GUI authentication must be enabled before publishing privately")
    text = (ROOT / ".env").read_text()
    text = re.sub(r"^GUI_BIND=.*$", "GUI_BIND=" + bind, text, flags=re.M)
    write(ROOT / ".env", text)
    start(state, cfg)
    print(f"Private GUI: http://{bind}:9898 — owner only through reviewed Tailscale grants")


def inventory():
    require_root()
    # No docker Config.Env, command arguments, configuration contents or DB contents.
    for args in (["uname", "-a"], ["cat", "/etc/os-release"], ["free", "-m"],
                 ["lsblk", "-e7", "-o", "NAME,TYPE,SIZE,FSTYPE,UUID,MOUNTPOINTS,MODEL"], ["df", "-hT"],
                 ["docker", "ps", "--format", "{{.Names}}\t{{.Image}}\t{{.Ports}}"],
                 ["ss", "-lntu"], ["tailscale", "status", "--json"],
                 ["tailscale", "serve", "status"], ["systemctl", "is-active", "ssh", "sftpgo", "caddy"]):
        print("\n$ " + " ".join(args), flush=True)
        subprocess.run(args, check=False)
    ids = output(["docker", "ps", "-q"]).splitlines()
    if ids:
        run(["docker", "inspect", "--format", "{{.Name}} {{json .Mounts}}", *ids])
    print("\nPRIVATE inventory: contains IP addresses and disk identities. Keep outside Git. Inspect SFTPGo settings locally without exporting secrets.")


def health(state, cfg):
    problems = []
    for role in ("local", "incoming"):
        fs = cfg.get(role)
        if not fs:
            print(f"{role}: not configured (optional)")
            continue
        if role == "local" and not local_enabled(cfg):
            print("local: disabled and detached (disk need not be connected)")
            continue
        try:
            verify_fs(fs)
            if (Path(fs["path"]) / ".volume-id").read_text().strip() != fs["token"]:
                fail("Wrong disk marker")
            usage = shutil.disk_usage(fs["mount"])
            free = usage.free / usage.total
            print(f"{role}: UUID OK, free {usage.free/2**30:.2f} GiB ({free:.1%})")
            if free < 0.1 or usage.free < 2**30:
                problems.append(f"{role}: low disk space")
        except Exception as e:
            problems.append(f"{role}: {e}")
    for src in cfg["sources"]:
        try:
            verify_fs(src["fs"])
            if not Path(src["path"]).is_dir():
                fail("Source missing")
        except Exception as e:
            problems.append(str(e))
    if cfg.get("db_jobs"):
        try:
            if (state / "dumps/failed").exists() or time.time() - int((state / "dumps/completed").read_text()) > 7200:
                fail("Database dumps missing, failed or stale")
        except Exception as e:
            problems.append(str(e))
    compose(state, "ps")
    ids = output(["docker", "ps", "-q", "--filter", "label=com.docker.compose.project=mutual-offsite-backup"]).splitlines()
    if not ids:
        problems.append("Backrest container is not running")
    for container_id in ids:
        status = output(["docker", "inspect", "--format", "{{if .State.Health}}{{.State.Health.Status}}{{else}}missing-healthcheck{{end}}", container_id])
        if status != "healthy":
            problems.append("Backrest health: " + status)
    if problems:
        fail("; ".join(problems))
    print("Mount/space checks passed. Check job success/last snapshot and alerts separately in Backrest.")


def update(state, cfg):
    ensure_idle(state)
    verify_configuration(state, cfg)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = state / "upgrade" / stamp
    backup.mkdir(parents=True, mode=0o700)
    shutil.copytree(state / "config", backup / "config")
    shutil.copytree(state / "data", backup / "data")
    shutil.copy2(ROOT / "compose.yaml", backup / "compose.yaml")
    # No git pull/reset, no floating latest, no automatic version changes.
    compose(state, "config", "--quiet")
    compose(state, "pull")
    start(state, cfg)
    print(f"Stack recreated with the explicitly pinned image; previous Backrest config/data preserved at {backup}.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["install", "inventory", "start", "stop", "local", "peer", "health", "update", "dump", "authorize", "check-incoming", "publish-gui"])
    p.add_argument("action", nargs="?")
    p.add_argument("--databases", help="Audited database manifest; see config/databases.example.json")
    p.add_argument("--host")
    p.add_argument("--user")
    p.add_argument("--port", type=int, default=2022)
    p.add_argument("--fingerprint")
    p.add_argument("--public-key")
    p.add_argument("--remote-path", default="/repo/repository", help="Path inside the SFTP jail, not host path")
    p.add_argument("--initialize-empty", action="store_true")
    p.add_argument("--acl-reviewed", action="store_true")
    args = p.parse_args()
    os.umask(0o077)
    if args.command == "inventory":
        inventory(); return
    if args.command == "install":
        install(args); return
    require_root()
    state, cfg = load()
    if args.command == "start": start(state, cfg)
    elif args.command == "stop": compose(state, "stop", "-t", "60")
    elif args.command == "health": health(state, cfg)
    elif args.command == "local": local(state, cfg, args)
    elif args.command == "update": update(state, cfg)
    elif args.command == "dump": dump_databases(state, cfg)
    elif args.command == "check-incoming": check_incoming(cfg)
    elif args.command == "publish-gui": publish_gui(state, cfg, args)
    elif args.command == "authorize":
        if args.action != cfg.get("receiver", {}).get("user"):
            fail("Unauthorized account")
        check_incoming(cfg)
        sys.stdout.write((state / "peer_authorized_keys").read_text())
    elif args.command == "peer":
        if args.action == "send": setup_send(state, cfg, args)
        elif args.action == "receive":
            if not Path("/usr/sbin/sshd").exists(): fail("Install the existing OpenSSH server package first")
            setup_receive(state, cfg, args)
        elif args.action == "key": print((state / "ssh/id_ed25519.pub").read_text())
        else: fail("Use setup-peer.sh key|receive|send; see docs/SETUP.md")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
