#!/usr/bin/env python3
"""Native Backrest push client for macOS and Linux. No Docker or data staging."""
import argparse
import base64
import csv
import datetime
import fnmatch
import json
import io
import os
from pathlib import Path
import plistlib
import re
import secrets
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request

import manage as m

LABEL = "io.mutual-backup.client"
DEFAULT_STATE = (Path.home() / "Library/Application Support/mutual-backup-client"
                 if sys.platform == "darwin" else Path("/var/lib/mutual-backup-client"))


def private_state(path):
    path = Path(path).absolute()
    if path.is_symlink() or ((m.ROOT / ".git").exists() and m.under(path, m.ROOT)):
        m.fail("Client state must be outside the Git checkout and not a symlink")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.stat()
    if st.st_uid != os.geteuid() or st.st_mode & 0o077:
        m.fail("Client state must be owned by the service user with mode 0700")
    return path


def key(state):
    directory = state / "ssh"
    directory.mkdir(mode=0o700, exist_ok=True)
    identity = directory / "id_ed25519"
    if not identity.exists():
        if identity.with_suffix(".pub").exists():
            m.fail("Public key exists without private key; recover instead of replacing it")
        m.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "mutual-backup-client", "-f", identity])
    print(f"Public key: {identity}.pub; private key preserved (not displayed)")


def config(state):
    return json.loads((state / "client.json").read_text())


def fs_identity(path):
    if sys.platform == "darwin":
        device = subprocess.check_output(["df", "-P", str(path)]).decode().splitlines()[-1].split()[0]
        info = plistlib.loads(subprocess.check_output(["diskutil", "info", "-plist", device]))
        return {"uuid": info["VolumeUUID"], "readonly": info.get("ReadOnlyVolume", False)}
    info = json.loads(m.output(["findmnt", "--json", "-T", path, "-o", "UUID,OPTIONS"]))["filesystems"][0]
    if not info.get("uuid"):
        m.fail("Cannot identify source filesystem UUID")
    return {"uuid": info["uuid"], "readonly": "ro" in info["options"].split(",")}


def guard(state, cfg):
    if sys.platform == "linux":
        current = fs_identity("/")
        if current["uuid"] != cfg["rootUuid"] or current["readonly"]:
            m.fail("Source root filesystem changed or is read-only; investigate before backup")
    refresh_gui_sources(state, cfg)
    for source in cfg["sources"]:
        path = Path(source["path"])
        if not path.is_dir() or fs_identity(path)["uuid"] != source["uuid"]:
            m.fail("Source directory missing or filesystem UUID changed")


def audit_selection(paths, jobs, excludes):
    audit = {"sources": [{"path": str(p)} for p in paths], "db_jobs": jobs, "raw_excludes": list(excludes)}
    if sys.platform == "linux" and shutil.which("docker"):
        m.audit_databases(audit)
        return audit["raw_excludes"]
    declared = {j["path"] for j in jobs if j["type"] == "sqlite"}
    def omitted(path):
        return any(fnmatch.fnmatch(str(path), pattern) or m.under(path, pattern)
                   for pattern in excludes)
    for root in paths:
        for directory, subdirs, files in os.walk(root, followlinks=False):
            subdirs[:] = [n for n in subdirs if n not in ("node_modules", ".cache", "Caches", ".venv", "venv", "__pycache__", ".git")
                          and not omitted(Path(directory) / n)]
            for name in files:
                path = Path(directory) / name
                if path.suffix.lower() not in (".db", ".sqlite", ".sqlite3") or path.is_symlink() or omitted(path):
                    continue
                with path.open("rb") as stream:
                    sqlite = stream.read(16) == b"SQLite format 3\x00"
                if sqlite and str(path) not in declared:
                    m.fail(f"SQLite file requires a consistent export: {path}")
    return list(excludes)


def refresh_gui_sources(state, cfg):
    """Honor authenticated upstream GUI selections without bypassing guards."""
    config_path = state / "config/config.json"
    if not config_path.exists():
        return
    data = json.loads(config_path.read_text())
    plan = next((p for p in data.get("plans", []) if p["id"] == cfg["name"] + "-data"), None)
    if not plan:
        m.fail("The native client's guarded backup plan is missing")
    jobs = cfg.get("databaseJobs", [])
    managed = {str(state / "dumps" / (j["name"] + (".sqlite" if j["type"] == "sqlite" else ".pgdump"))) for j in jobs}
    if jobs:
        managed.add(str(state / "dumps/manifest.json"))
    if not managed.issubset(set(plan["paths"])):
        m.fail("Keep the configured consistent database exports in the backup plan")
    paths = [Path(p).resolve(strict=True) for p in plan["paths"] if p not in managed]
    if not paths and not jobs:
        m.fail("Select at least one source directory in the native Backrest plan")
    previous = {str(Path(s["path"]).resolve()): s for s in cfg["sources"]}
    selected = []
    for path in paths:
        if not path.is_dir() or str(path) in ("/", "/Users", "/home", "/var", "/var/lib", "/var/lib/docker"):
            m.fail("Choose explicit source folders in Backrest; whole OS/data hierarchies are not permitted")
        if path != (state / "fixture").resolve() and (m.under(path, state.resolve()) or m.under(state.resolve(), path)):
            m.fail("Backrest sources must not include deployment state, cache, secrets or repository data")
        identity = fs_identity(path)
        if str(path) in previous and previous[str(path)]["uuid"] != identity["uuid"]:
            m.fail("Selected source filesystem UUID changed")
        selected.append({"path": str(path), **identity})
    excludes = plan.get("excludes", [])
    raw_database_paths = []
    for job in jobs:
        if job["type"] == "sqlite":
            raw_database_paths.extend([job["path"], job["path"] + "-wal", job["path"] + "-shm"])
        else:
            raw_database_paths.extend(mount["path"] for mount in job["mounts"])
    if any(path not in excludes for path in raw_database_paths):
        m.fail("Keep the raw database exclusions in the plan; back up the consistent exports instead")
    for path in managed:
        if any(fnmatch.fnmatch(path, pattern) for pattern in excludes):
            m.fail("A configured database export would be excluded by the backup plan")
    audited = audit_selection(paths, jobs, excludes)
    if any(path not in excludes for path in audited):
        m.fail("Database storage layout changed; update the consistent export configuration first")
    if selected != cfg["sources"]:
        cfg["sources"] = selected
        m.save(state / "client.json", cfg)


def configure(state, args):
    key(state)
    if (state / "client.json").exists():
        m.fail("Client is already configured; credentials preserved. Use sources/start or recover explicitly")
    bundle_path = Path(args.bundle)
    if bundle_path.stat().st_mode & 0o077:
        m.fail("Pairing bundle must have mode 0600")
    bundle = json.loads(bundle_path.read_text())
    name = bundle["name"]
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,20}", name):
        m.fail("Invalid client name")
    host = m.private_host(bundle["host"])
    port = int(bundle["port"])
    if not 1024 <= port <= 65535 or bundle["user"] != "mob-" + name:
        m.fail("Unexpected SFTP endpoint")
    from hub import public_key
    if public_key((state / "ssh/id_ed25519.pub").read_text()) != public_key(bundle["public_key"]):
        m.fail("Bundle belongs to another SSH key")
    host_key = public_key(bundle["host_key"])
    for directory in ("bin", "config", "data", "cache", "logs", "secrets", "fixture"):
        (state / directory).mkdir(mode=0o700, exist_ok=True)
    binary = Path(args.binary).resolve(strict=True)
    if "1.15.1" not in m.output([binary, "--version"]):
        m.fail("Expected the pinned upstream Backrest v1.15.1 binary")
    shutil.copy2(binary, state / "bin/backrest")
    os.chmod(state / "bin/backrest", 0o700)
    m.write(state / "ssh/known_hosts", f"[{host}]:{port} {host_key}\n")
    def quoted(path):
        return '"' + str(path).replace('"', '\\"') + '"'
    m.write(state / "ssh/config", f"""Host hub-backup
    HostName {host}
    Port {port}
    User {bundle['user']}
    IdentityFile {quoted(state / 'ssh/id_ed25519')}
    UserKnownHostsFile {quoted(state / 'ssh/known_hosts')}
    StrictHostKeyChecking yes
    IdentitiesOnly yes
    BatchMode yes
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    ConnectTimeout 15
    ServerAliveInterval 15
    ServerAliveCountMax 3
""")
    m.write(state / "secrets/repository.password", bundle["password"] + "\n")
    password = secrets.token_urlsafe(32)
    m.write(state / "secrets/gui.password", password + "\n")
    hashed = m.run(["htpasswd", "-niBC", "12", "admin"], input=password + "\n", text=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip().split(":", 1)[1]
    cfg = {"name": name, "host": host, "port": port, "guiPort": args.port,
           "rootUuid": fs_identity("/")["uuid"] if sys.platform == "linux" else None,
           "sources": [{"path": str(state / "fixture"), **fs_identity(state / "fixture")}],
           "repository": "sftp:hub-backup:/repo"}
    result = m.new_config({"instance": name}, "admin", hashed)
    result["repos"] = [{"id": name, "uri": cfg["repository"],
        "password": "${file:" + str(state / "secrets/repository.password") + "}",
        # The native wrapper supplies SSH argv. Backrest shell-splits flags;
        # embedding a command containing macOS path spaces here is unsafe.
        "flags": ["--retry-lock=10m"],
        "autoInitialize": False, "autoUnlock": False, "shared": False,
        "prunePolicy": {"schedule": {"disabled": True}},
        "checkPolicy": {"schedule": {"disabled": True}, "structureOnly": True}}]
    result["plans"] = [{"id": name + "-data", "repo": name,
        "paths": [str(state / "fixture")], "excludes": default_excludes(),
        "backup_flags": ["--one-file-system", "--compression=auto", "--read-concurrency=2"],
        "schedule": {"disabled": True}, "retention": m.RETENTION}]
    m.save(state / "config/config.json", result)
    m.save(state / "client.json", cfg)
    # Copy only this deployment's public code; running services never depend on a working tree.
    code = state / "code"
    code.mkdir(mode=0o700)
    for filename in ("client.py", "manage.py", "hub.py"):
        shutil.copy2(m.ROOT / "scripts" / filename, code / filename)
    wrapper = "#!/bin/sh\nexec " + shlex.join([sys.executable, str(code / "client.py"), "--state-dir", str(state), "restic"]) + ' "$@"\n'
    m.write(state / "bin/restic-guard", wrapper, 0o700)
    print(f"Native client configured; fixture only, all schedules disabled. Private state: {state}")


def ssh_command(state):
    return shlex.join(["/usr/bin/ssh", "-F", str(state / "ssh/config"), "hub-backup", "-s", "sftp"])


def environment(state, cfg):
    return dict(os.environ, BACKREST_CONFIG=str(state / "config/config.json"),
                BACKREST_DATA=str(state / "data"), BACKREST_PORT=f"127.0.0.1:{cfg['guiPort']}",
                XDG_CACHE_HOME=str(state / "cache"), GOMAXPROCS="2",
                BACKREST_MULTIHOST_HEARTBEAT_INTERVAL="30s")


def service(state, cfg, action):
    if sys.platform == "darwin":
        domain = f"gui/{os.getuid()}"
        path = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
        if action == "stop":
            m.run(["launchctl", "bootout", f"{domain}/{LABEL}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        if subprocess.run(["launchctl", "print", f"{domain}/{LABEL}"], capture_output=True).returncode == 0:
            m.fail("Client already running; stop before changing its configuration")
        variables = {k: v for k, v in environment(state, cfg).items() if k.startswith("BACKREST_") or k in ("XDG_CACHE_HOME", "GOMAXPROCS")}
        variables["BACKREST_RESTIC_COMMAND"] = str(state / "bin/restic-guard")
        variables["PATH"] = "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        payload = {"Label": LABEL, "ProgramArguments": [str(state / "bin/backrest")],
                   "EnvironmentVariables": variables, "RunAtLoad": True, "KeepAlive": True,
                   "ThrottleInterval": 15, "ProcessType": "Background",
                   "StandardOutPath": str(state / "logs/backrest.log"),
                   "StandardErrorPath": str(state / "logs/backrest-error.log")}
        m.write(path, plistlib.dumps(payload).decode(), 0o600)
        m.run(["launchctl", "bootstrap", domain, path])
    else:
        if os.geteuid() != 0:
            m.fail("Native Linux system service requires root")
        if action == "stop":
            m.run(["systemctl", "stop", "mutual-backup-client.service"])
            return
        variables = {k: v for k, v in environment(state, cfg).items() if k.startswith("BACKREST_") or k in ("XDG_CACHE_HOME", "GOMAXPROCS")}
        variables["BACKREST_RESTIC_COMMAND"] = str(state / "bin/restic-guard")
        lines = "\n".join('Environment="' + k + '=' + v.replace('"', '\\"') + '"' for k, v in variables.items())
        m.write("/etc/systemd/system/mutual-backup-client.service", f"""[Unit]
Description=Native Backrest push client
After=network-online.target tailscaled.service
Wants=network-online.target
[Service]
ExecStart={state}/bin/backrest
{lines}
Restart=on-failure
RestartSec=15
MemoryMax=600M
CPUQuota=150%
Nice=10
UMask=0077
[Install]
WantedBy=multi-user.target
""", 0o644)
        m.run(["systemctl", "daemon-reload"])
        m.run(["systemctl", "enable", "--now", "mutual-backup-client.service"])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{cfg['guiPort']}/readyz", timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(1)
    m.fail("Backrest did not become ready in 30 seconds; inspect its private service logs")


def find_restic(state):
    candidates = [state / "data/restic", state / "data/bin/restic"]
    candidates.extend((state / "data").glob("**/restic"))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    m.fail("Run install-deps before using the client")


def ensure_stopped():
    command = (["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"] if sys.platform == "darwin"
               else ["systemctl", "is-active", "--quiet", "mutual-backup-client.service"])
    if subprocess.run(command, capture_output=True).returncode == 0:
        m.fail("Stop the native backup client before editing configuration or updating code")


def restic(state, cfg, argv):
    actual_repo = cfg["repository"]
    previous = None
    for argument in argv:
        if previous in ("-r", "--repo"):
            actual_repo = argument
        if argument.startswith("--repo="):
            actual_repo = argument.split("=", 1)[1]
        if argument.startswith("-r") and not argument.startswith("--") and len(argument) > 2:
            actual_repo = argument[2:]
        if argument.startswith("--repository-file"):
            m.fail("This native client uses only its enrolled SFTP repository")
        previous = argument
    if actual_repo != cfg["repository"]:
        m.fail("This native client uses only its enrolled SFTP repository; do not replace its URI in the GUI")
    paths = backup_paths(find_restic(state), argv)
    if paths is not None:
        guard(state, cfg)
        dump_databases(state, cfg)
        validate_backup_paths(state, cfg, paths)
    env = dict(os.environ, RESTIC_REPOSITORY=cfg["repository"],
               RESTIC_PASSWORD_FILE=str(state / "secrets/repository.password"),
               RESTIC_CACHE_DIR=str(state / "cache/restic"), GOMAXPROCS="2")
    env.pop("RESTIC_REPOSITORY_FILE", None)
    os.execve(find_restic(state), [str(find_restic(state)), *transport_argv(state, argv)], env)


def backup_paths(binary, argv):
    """Use the pinned executable's help to distinguish paths from flag values."""
    help_text = m.output([binary, "backup", "--help"])
    flags = {}
    for line in help_text.splitlines():
        if not line.lstrip().startswith("-"):
            continue
        declaration = re.split(r"\s{2,}", line.strip(), maxsplit=1)[0]
        names = re.findall(r"(?<!\w)(--[\w-]+|-[A-Za-z])", declaration)
        if names:
            takes_value = bool(declaration.split(names[-1], 1)[1].strip())
            flags.update((name, takes_value) for name in names)
    command = None
    result = []
    index = 0
    while index < len(argv):
        argument = argv[index]
        if argument == "--":
            return result + argv[index + 1:] if command == "backup" else None
        if argument.startswith("-"):
            name, equal, _ = argument.partition("=")
            if name in ("--stdin", "--stdin-from-command") or name.startswith("--files-from"):
                m.fail("Choose explicit folders in the guarded Backrest plan; indirect stdin/files-from inputs are not supported")
            if name not in flags:
                if argument.startswith("-") and not argument.startswith("--") and all("-" + c in flags and not flags["-" + c] for c in argument[1:]):
                    index += 1
                    continue
                m.fail("Unsupported backup flag; use explicit long flags and separate values")
            index += 2 if flags[name] and not equal else 1
            continue
        if command is None:
            command = argument
            if command != "backup":
                return None
        else:
            result.append(argument)
        index += 1
    return result if command == "backup" else None


def validate_backup_paths(state, cfg, paths):
    if not paths:
        m.fail("No explicit backup source paths")
    state = state.resolve()
    approved = [Path(source["path"]).resolve() for source in cfg["sources"]]
    managed = {state / "dumps" / (j["name"] + (".sqlite" if j["type"] == "sqlite" else ".pgdump")) for j in cfg.get("databaseJobs", [])}
    if managed:
        managed.add(state / "dumps/manifest.json")
    for raw in paths:
        path = Path(raw).resolve(strict=True)
        if path in managed or m.under(path, state / "fixture"):
            continue
        if m.under(path, state) or m.under(state, path):
            m.fail("Actual Restic input would include deployment state or secrets")
        if not any(m.under(path, source) for source in approved):
            m.fail("Add source folders to the guarded client plan before backing them up")


def transport_argv(state, argv):
    # Backrest 1.15.1 inserts this default for SFTP repos. Its own transport
    # must yield to the dedicated, host-pinned command supplied by our wrapper.
    filtered = []
    index = 0
    while index < len(argv):
        value = argv[index]
        if value in ("-o", "--option") and index + 1 < len(argv) and argv[index + 1] == "sftp.args=-oBatchMode=yes":
            index += 2
            continue
        if value == "--option=sftp.args=-oBatchMode=yes":
            index += 1
            continue
        if "sftp.args=" in value or "sftp.command=" in value:
            m.fail("The native wrapper manages SFTP transport; remove custom SFTP flags from Backrest")
        filtered.append(value)
        index += 1
    option = io.StringIO()
    csv.writer(option, lineterminator="").writerow(["sftp.command=" + ssh_command(state)])
    return ["-o", option.getvalue(), *filtered]


def default_excludes():
    return ["**/node_modules", "**/.cache", "**/__pycache__", "**/.Trash", "**/.DS_Store",
            "**/Caches", "**/.venv", "**/venv", "**/DerivedData", "**/.next"]


def sources(state, cfg, paths, databases=None, excludes=None):
    ensure_stopped()
    state = state.resolve()
    resolved = [Path(p).resolve(strict=True) for p in paths]
    for p in resolved:
        if not p.is_dir() or str(p) in ("/", "/Users", "/home", "/var", "/var/lib", "/var/lib/docker"):
            m.fail("Select explicit source directories, not an entire OS/data hierarchy")
        if m.under(p, state) or m.under(state, p):
            m.fail("Sources must not contain or be inside deployment state/cache/secrets")
    omitted = [Path(p).resolve() for p in (excludes or [])]
    if any(not any(m.under(p, root) for root in resolved) for p in omitted):
        m.fail("Explicit exclusions must be inside the selected source directories")
    cfg["sources"] = [{"path": str(p), **fs_identity(p)} for p in resolved]
    jobs = json.loads(Path(databases).read_text())["jobs"] if databases else []
    raw = [str(p) for p in omitted]
    prepared = []
    for original in jobs:
        job = dict(original)
        m.identifier(job["name"])
        if any(j["name"] == job["name"] for j in prepared):
            m.fail("Duplicate database export name")
        if job["type"] == "sqlite":
            path = Path(job["path"]).resolve(strict=True)
            job["path"] = str(path)
            job["sourceUuid"] = fs_identity(path)["uuid"]
            raw.extend([str(path), str(path) + "-wal", str(path) + "-shm"])
        elif job["type"] == "postgres" and sys.platform == "linux":
            for name in ("container", "user", "database"):
                m.identifier(job[name])
            image = m.output(["docker", "inspect", "--format", "{{.Config.Image}}", job["container"]])
            if "postgres" not in image.lower():
                m.fail("PostgreSQL export must target an inventoried PostgreSQL container")
            mounts = json.loads(m.output(["docker", "inspect", "--format", "{{json .Mounts}}", job["container"]]))
            job["mounts"] = [{"path": item["Source"], "uuid": fs_identity(item["Source"])["uuid"]}
                             for item in mounts if item["Destination"].startswith("/var/lib/postgresql")]
            raw.extend(item["path"] for item in job["mounts"])
        else:
            m.fail("Native exports support SQLite and Linux Docker PostgreSQL; use an audited export for other active databases")
        prepared.append(job)
    cfg["databaseJobs"] = prepared
    cfg["rawExcludes"] = audit_selection(resolved, prepared, raw)
    data = json.loads((state / "config/config.json").read_text())
    data["plans"][0]["paths"] = [str(p) for p in resolved]
    data["plans"][0]["excludes"] = default_excludes() + cfg["rawExcludes"]
    if prepared:
        (state / "dumps").mkdir(mode=0o700, exist_ok=True)
        data["plans"][0]["paths"].extend(str(state / "dumps" / (j["name"] + (".sqlite" if j["type"] == "sqlite" else ".pgdump"))) for j in prepared)
        data["plans"][0]["paths"].append(str(state / "dumps/manifest.json"))
    data["plans"][0]["schedule"] = {"disabled": True}
    data["modno"] = data.get("modno", 0) + 1
    m.save(state / "client.json", cfg)
    m.save(state / "config/config.json", data)


def dump_databases(state, cfg):
    import fcntl
    if not cfg.get("databaseJobs"):
        return
    directory = state / "dumps"
    directory.mkdir(mode=0o700, exist_ok=True)
    with (state / "dump.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for job in cfg["databaseJobs"]:
            temporary = directory / (".in-progress-" + job["name"])
            if temporary.exists():
                temporary.unlink()
            try:
                if job["type"] == "sqlite":
                    if fs_identity(job["path"])["uuid"] != job["sourceUuid"]:
                        m.fail("SQLite source filesystem changed")
                    source = sqlite3.connect(Path(job["path"]).as_uri() + "?mode=ro", uri=True, timeout=30)
                    target = sqlite3.connect(temporary)
                    try:
                        source.backup(target, pages=256, sleep=0.1)
                        if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            m.fail("SQLite export integrity check failed")
                    finally:
                        target.close()
                        source.close()
                    suffix = ".sqlite"
                else:
                    for mount in job["mounts"]:
                        if fs_identity(mount["path"])["uuid"] != mount["uuid"]:
                            m.fail("PostgreSQL source filesystem changed")
                    with temporary.open("wb") as stream:
                        m.run(["docker", "exec", job["container"], "pg_dump", "-U", job["user"], "-d", job["database"], "-Fc"], stdout=stream, stderr=subprocess.PIPE)
                    with temporary.open("rb") as stream:
                        m.run(["docker", "exec", "-i", job["container"], "pg_restore", "--list"], stdin=stream, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                    suffix = ".pgdump"
                temporary.chmod(0o600)
                os.replace(temporary, directory / (job["name"] + suffix))
            finally:
                if temporary.exists():
                    temporary.unlink()
        m.save(directory / "manifest.json", {"createdUtc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "exports": [{"name": j["name"], "type": j["type"], "source": j.get("path", j.get("database"))} for j in cfg["databaseJobs"]]})


def public_identity(state, cfg, args):
    data = json.loads((state / "config/config.json").read_text())
    m.save(args.output, {"instanceId": cfg["name"], "keyId": data["sync"]["identity"]["keyId"]})
    print("Public sync identity saved; no private key exported")


def update(state, cfg, args):
    """Run while stopped. Preserve all source selections, identities and secrets."""
    ensure_stopped()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    previous = state / "upgrade" / stamp
    previous.mkdir(mode=0o700, parents=True)
    shutil.copytree(state / "config", previous / "config")
    shutil.copy2(state / "client.json", previous / "client.json")
    if args.binary:
        binary = Path(args.binary).resolve(strict=True)
        if "1.15.1" not in m.output([binary, "--version"]):
            m.fail("Expected pinned Backrest v1.15.1")
        shutil.copy2(binary, state / "bin/backrest")
    for filename in ("client.py", "manage.py", "hub.py"):
        shutil.copy2(m.ROOT / "scripts" / filename, state / "code" / filename)
    print("Client code updated; repositories, sources, credentials and schedules preserved")


def trust_server(state, cfg, args):
    ensure_stopped()
    peer = json.loads(Path(args.identity).read_text())
    if not re.fullmatch(r"ed25519\.[A-Za-z0-9_-]{43}", peer["keyId"]):
        m.fail("Invalid upstream sync key ID")
    if peer["instanceUrl"] != f"http://{cfg['host']}:9898":
        m.fail("Sync endpoint must match the pinned Tailscale backup server")
    data = json.loads((state / "config/config.json").read_text())
    existing = data.setdefault("sync", {}).get("knownHosts", [])
    if existing and any(p["keyId"] != peer["keyId"] for p in existing):
        m.fail("A different sync host is already trusted; refusing to overwrite it")
    scopes = ["repo:" + cfg["name"], "plan:" + cfg["name"] + "-data"]
    peer["permissions"] = [{"type": "PERMISSION_READ_OPERATIONS", "scopes": scopes},
                           {"type": "PERMISSION_READ_CONFIG", "scopes": scopes}]
    data["sync"]["knownHosts"] = [peer]
    data["modno"] = data.get("modno", 0) + 1
    m.save(state / "config/config.json", data)
    print("Pinned sync server can monitor operations/config only; shared repo push is disabled")


def rpc(state, cfg, method, payload):
    def post(path, body, token=None):
        headers = {"Content-Type": "application/json", "Connect-Protocol-Version": "1"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(f"http://127.0.0.1:{cfg['guiPort']}/" + path,
                                     data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=60) as response:
            return json.load(response)
    token = post("v1.Authentication/Login", {"username": "admin", "password": (state / "secrets/gui.password").read_text().strip()})["token"]
    return post("v1.Backrest/" + method, payload, token)


def export_recovery(state, cfg, output):
    destination = Path(output).absolute()
    if m.under(destination, m.ROOT) or m.under(destination, state):
        m.fail("Export to a new private directory outside the checkout and client state")
    destination.mkdir(mode=0o700, parents=False, exist_ok=False)
    for source, target in [(state / "secrets/repository.password", "repository.password"),
                           (state / "ssh/id_ed25519", "id_ed25519"),
                           (state / "ssh/known_hosts", "known_hosts")]:
        shutil.copyfile(source, destination / target)
        os.chmod(destination / target, 0o600)
    m.save(destination / "repository.json", {k: cfg[k] for k in ("name", "host", "port", "repository")})
    script = '''#!/usr/bin/env python3
"""Standalone recovery: Python standard library, OpenSSH and Restic only."""
import csv, io, json, os, shlex, sys
from pathlib import Path
root = Path(__file__).resolve().parent
cfg = json.loads((root / "repository.json").read_text())
ssh = ["ssh", "-F", "/dev/null", "-p", str(cfg["port"]), "-i", str(root / "id_ed25519"),
       "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
       "-o", 'UserKnownHostsFile="' + str(root / "known_hosts") + '"', "mob-" + cfg["name"] + "@" + cfg["host"], "-s", "sftp"]
env = dict(os.environ, RESTIC_PASSWORD_FILE=str(root / "repository.password"))
option = io.StringIO()
csv.writer(option, lineterminator="").writerow(["sftp.command=" + shlex.join(ssh)])
os.execvpe("restic", ["restic", "-r", cfg["repository"], "-o", option.getvalue(), *sys.argv[1:]], env)
'''
    m.write(destination / "restic-recovery.py", script, 0o700)
    m.write(destination / "restic-recovery.sh", '#!/bin/sh\nset -eu\nexec python3 "$(dirname -- "$0")/restic-recovery.py" "$@"\n', 0o700)
    m.write(destination / "README.txt", "PRIVATE RECOVERY KIT. Keep an encrypted offline copy.\nInstall Restic 0.20.0+ and Tailscale; authenticate into the original tailnet.\nThe original Backrest configuration is not needed. Keep the hub SFTP receiver available.\n./restic-recovery.sh snapshots\n./restic-recovery.sh restore latest --target /absolute/new/empty/directory\n./restic-recovery.sh check --read-data\nHost keys are pinned in known_hosts; verify changes through the server console.\n")
    print(f"Private recovery kit saved at {destination}; contents not displayed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("key")
    p = sub.add_parser("configure"); p.add_argument("--bundle", required=True); p.add_argument("--binary", required=True); p.add_argument("--port", type=int, default=9899)
    p = sub.add_parser("update"); p.add_argument("--binary")
    for name in ("start", "stop", "uninstall", "guard", "install-deps", "status", "backup"):
        sub.add_parser(name)
    p = sub.add_parser("restic"); p.add_argument("args", nargs=argparse.REMAINDER)
    p = sub.add_parser("sources"); p.add_argument("--databases"); p.add_argument("--exclude", action="append"); p.add_argument("paths", nargs="+")
    p = sub.add_parser("public-identity"); p.add_argument("--output", required=True)
    p = sub.add_parser("trust-server"); p.add_argument("--identity", required=True)
    p = sub.add_parser("export-recovery"); p.add_argument("--output", required=True)
    argv = sys.argv[1:]
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("--state-dir")
    probe.add_argument("command", nargs="?")
    preliminary, _ = probe.parse_known_args(argv)
    if preliminary.command == "restic":
        index = argv.index("restic")
        args = parser.parse_args(argv[:index + 1])
        args.args = argv[index + 1:]
        if args.args[:1] == ["--"]:
            args.args = args.args[1:]
    else:
        args = parser.parse_args(argv)
    try:
        state = private_state(args.state_dir)
        if args.command == "key": key(state); return
        if args.command == "configure": configure(state, args); return
        cfg = config(state)
        if args.command in ("start", "stop"): service(state, cfg, args.command)
        elif args.command == "guard": guard(state, cfg)
        elif args.command == "install-deps": m.run([state / "bin/backrest", "--install-deps-only"], env=environment(state, cfg))
        elif args.command == "restic": restic(state, cfg, args.args)
        elif args.command == "sources": sources(state, cfg, args.paths, args.databases, args.exclude)
        elif args.command == "uninstall":
            if sys.platform == "darwin":
                if subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"], capture_output=True).returncode == 0:
                    service(state, cfg, "stop")
                (Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")).unlink(missing_ok=True)
            else:
                m.run(["systemctl", "disable", "--now", "mutual-backup-client.service"])
            print("Autostart removed; private state, recovery material and all remote repositories preserved")
        elif args.command == "update": update(state, cfg, args)
        elif args.command == "public-identity": public_identity(state, cfg, args)
        elif args.command == "trust-server": trust_server(state, cfg, args)
        elif args.command == "export-recovery": export_recovery(state, cfg, args.output)
        elif args.command == "backup":
            guard(state, cfg)
            rpc(state, cfg, "Backup", {"value": cfg["name"] + "-data"})
            print("Backup completed successfully in upstream Backrest")
        elif args.command == "status":
            response = rpc(state, cfg, "GetOperations", {"selector": {"instanceId": cfg["name"]}, "lastN": "10"})
            for operation in response.get("operations", []):
                print(json.dumps({k: operation[k] for k in ("id", "instanceId", "planId", "snapshotId", "status") if k in operation}))
    except (RuntimeError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
