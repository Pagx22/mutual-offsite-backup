#!/usr/bin/env python3
"""Single-disk receiver deployment. OpenSSH receives; upstream Backrest manages repos."""
import argparse
import base64
import datetime
import getpass
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import subprocess
import sys

import manage as m

PROJECT = "mutual-backup-hub"
ENV = m.ROOT / ".hub.env"
STATE = Path("/var/lib/mutual-backup-hub")
UNIT = "mutual-backup-hub"


def client_name(value):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,20}", value):
        m.fail("Client name: 1–21 lowercase letters/digits/hyphens, starting with a letter")
    return value


def public_key(value):
    fields = value.strip().split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519":
        m.fail("Provide one Ed25519 PUBLIC key without authorized_keys options")
    if "\n" in value.strip() or "\r" in value:
        m.fail("One public key only")
    try:
        blob = base64.b64decode(fields[1], validate=True)
    except ValueError:
        m.fail("Invalid public key encoding")
    if len(blob) != 51 or blob[:19] != b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20":
        m.fail("Invalid Ed25519 public key")
    return " ".join(fields[:2])


def load():
    m.trusted_root_path(ENV)
    values = dict(line.split("=", 1) for line in ENV.read_text().splitlines() if "=" in line)
    state = m.safe_path(values["STATE_DIR"])
    m.trusted_root_path(state)
    if state.stat().st_mode & 0o077:
        m.fail("Hub state must be root-owned 0700")
    return state, json.loads((state / "hub.json").read_text())


def verify(cfg):
    fs = m.verify_fs(cfg["disk"])
    path = Path(cfg["disk"]["path"])
    if path.is_symlink() or path.parent != Path(fs["mount"]) or not path.is_dir():
        m.fail("Hub directory moved or replaced")
    m.trusted_root_path(path)
    if (path / ".volume-id").read_text().strip() != cfg["disk"]["token"]:
        m.fail("Hub disk marker mismatch")
    if "rw" not in m.output(["findmnt", "-rn", "-T", path, "-o", "OPTIONS"]).split(","):
        m.fail("Backup disk is not writable; investigate its health before restarting")
    return fs


def create_volume(fs, name):
    m.verify_fs(fs)
    path = Path(fs["mount"]) / m.identifier(name)
    # Exclusive creation: never adopt, chmod, chown, or empty a preexisting path.
    path.mkdir(mode=0o700, exist_ok=False)
    token = secrets.token_hex(32)
    m.write(path / ".volume-id", token + "\n", 0o644)
    return dict(fs, path=str(path), token=token)


def compose(state, *args, **kw):
    return m.run(["docker", "compose", "--project-directory", m.ROOT, "--project-name", PROJECT,
                  "--env-file", state / "compose.env", "-f", m.ROOT / "compose.yaml",
                  "-f", state / "mounts.json", *args], **kw)


def idle():
    if m.output(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"]):
        m.fail("Stop the hub first: sudo python3 scripts/hub.py stop")
    active = subprocess.run(["systemctl", "is-active", "--quiet", UNIT + "-sftp.service"])
    if active.returncode == 0:
        m.fail("Stop the hub SFTP receiver before changing clients")


def overlay(cfg):
    return {"services": {"backrest": {
        # Maintenance must also write subdirectories owned by the SFTP clients.
        # The only disk content exposed is our newly created reserved directory.
        "cap_add": ["DAC_OVERRIDE"],
        "environment": {"MOB_MODE": "hub"},
        # Tailscale transport + upstream GUI authentication. No public/LAN bind.
        # Sync has separate identity authentication; SFTP keys do not grant GUI access.
        "ports": [f"{cfg['host']}:9898:9898"],
        "volumes": [{"type": "bind", "source": cfg["disk"]["path"], "target": "/repos/hub",
                     "bind": {"create_host_path": False}}]}}}


def guards(state, cfg):
    fs = verify(cfg)
    m.write(state / "guards.tsv", "\t".join([
        "hub", fs["mount_id"], fs["device"], fs["mount"], "/repos/hub/.volume-id", cfg["disk"]["token"]]) + "\n")


def sshd_config(state, cfg):
    users = " ".join(c["user"] for c in cfg["clients"].values()) or "mob-no-clients-configured"
    return f"""Port {cfg['port']}
ListenAddress {cfg['host']}
HostKey {state}/receiver/host_ed25519
PidFile /run/{UNIT}-sftp.pid
Subsystem sftp internal-sftp
AllowUsers {users}
PermitRootLogin no
PubkeyAuthentication yes
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
AuthorizedKeysFile none
AuthorizedKeysCommand /usr/bin/python3 {m.ROOT}/scripts/hub.py authorize %u
AuthorizedKeysCommandUser root
StrictModes yes
DisableForwarding yes
PermitTunnel no
PermitTTY no
PermitUserRC no
PermitUserEnvironment no
X11Forwarding no
ChrootDirectory {state}/jails/%u
ForceCommand internal-sftp -d /repo -u 077 -P symlink,hardlink
LogLevel VERBOSE
"""


def units(state, cfg):
    mount_unit = m.output(["systemd-escape", "--path", "--suffix=mount", cfg["disk"]["mount"]])
    common = f"RequiresMountsFor={cfg['disk']['mount']}\nBindsTo={mount_unit}\nAfter={mount_unit}\n"
    m.write(f"/etc/systemd/system/{UNIT}.service", f"""[Unit]
Description=Backrest single-disk receiver GUI
Requires=docker.service
Wants={UNIT}-awake.service
After=docker.service tailscaled.service
{common}
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/python3 {m.ROOT}/scripts/hub.py start --gui-only
ExecStop=/usr/bin/python3 {m.ROOT}/scripts/hub.py stop --gui-only
TimeoutStartSec=180

[Install]
WantedBy=multi-user.target
""", 0o644)
    m.write(f"/etc/systemd/system/{UNIT}-awake.service", f"""[Unit]
Description=Keep backup receiver awake only while its stack is active
PartOf={UNIT}.service
After=systemd-logind.service
[Service]
Type=simple
ExecStart=/usr/bin/systemd-inhibit --what=sleep:idle:handle-lid-switch --who=Backrest --why=Backup-receiver-active --mode=block /usr/bin/sleep infinity
Restart=on-failure
""", 0o644)
    binds = "".join(f"BindPaths={c['repository']}:{state}/jails/{c['user']}/repo\n"
                    for c in cfg["clients"].values())
    m.write(f"/etc/systemd/system/{UNIT}-sftp.service", f"""[Unit]
Description=SFTP-only receiver for dedicated backup clients
After=tailscaled.service network-online.target
Wants=network-online.target
{common}
[Service]
Type=simple
ExecStartPre=/usr/bin/python3 {m.ROOT}/scripts/hub.py verify
ExecStart=/usr/sbin/sshd -D -e -f {state}/sshd_config
KillMode=control-group
Restart=on-failure
RestartSec=15
PrivateTmp=yes
{binds}
[Install]
WantedBy=multi-user.target
""", 0o644)
    m.write(state / "sshd_config", sshd_config(state, cfg), 0o600)
    Path("/run/sshd").mkdir(mode=0o755, exist_ok=True)
    m.run(["/usr/sbin/sshd", "-t", "-f", state / "sshd_config"])
    m.run(["systemctl", "daemon-reload"])
    m.run(["systemctl", "enable", UNIT + ".service"])
    if cfg["clients"]:
        m.run(["systemctl", "enable", UNIT + "-sftp.service"])


def install(args):
    m.dependencies("useradd", "getent", "systemd-escape")
    if not Path("/usr/sbin/sshd").exists():
        m.fail("Install the distribution's openssh-server package first; admin SSH configuration is preserved")
    m.trusted_root_path(m.ROOT / "scripts/hub.py")
    if ENV.exists():
        state, cfg = load()
        verify(cfg)
        print("Existing hub configuration and credentials preserved. Use start to resume.")
        return
    if STATE.exists() and (STATE.is_symlink() or any(STATE.iterdir())):
        m.fail("Hub state already exists without its deployment pointer; recover it instead of overwriting")
    disk = (m.filesystem(m.safe_path(args.mount)) if args.mount else
            m.pick_disk("ONE disk for backups pushed by your own devices", optional=False))
    if disk["mount"] == "/":
        m.fail("The OS filesystem cannot be a backup destination")
    if set(m.filesystem("/")["physical"]) & set(disk["physical"]):
        m.fail("Backup disk must differ physically from the server OS disk")
    m.trusted_root_path(disk["mount"])
    folder = m.identifier(args.folder or input("NEW backup folder name [mutual-backup-hub]: ").strip() or "mutual-backup-hub")
    if (Path(disk["mount"]) / folder).exists() or (Path(disk["mount"]) / folder).is_symlink():
        m.fail("That folder already exists. Nothing changed; choose another NEW folder")
    host = m.private_host(m.output(["tailscale", "ip", "-4"]).splitlines()[0])
    port = args.port
    if not 1024 <= port <= 65535:
        m.fail("SFTP port must be 1024–65535")
    username = m.identifier(args.username or input("Backrest GUI username [admin]: ").strip() or "admin")
    password = secrets.token_urlsafe(32) if args.generate_password else getpass.getpass("GUI password (16+ characters): ")
    if len(password) < 16 or len(password.encode()) > 72 or (not args.generate_password and password != getpass.getpass("Repeat password: ")):
        m.fail("Passwords differ or length is outside 16 characters / 72 bytes")
    print(f"Create ONLY {Path(disk['mount']) / folder}; existing disk contents remain outside this deployment.")
    print(f"GUI: loopback and Tailscale:9898; dedicated SFTP: {host}:{port}. No peer/offsite disk.")
    if not args.yes and input("Type INSTALL to create this deployment: ") != "INSTALL":
        m.fail("Cancelled")
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    m.trusted_root_path(STATE)
    if STATE.stat().st_mode & 0o077:
        m.fail("Hub state must have mode 0700")
    for folder_name in ("config", "data", "cache", "secrets", "ssh", "receiver", "jails"):
        (STATE / folder_name).mkdir(mode=0o700)
    cfg = {"instance": "backup-hub", "host": host, "port": port,
           "disk": create_volume(disk, folder), "clients": {}}
    if args.generate_password:
        m.write(STATE / "secrets/gui.password", password + "\n")
    hashed = m.run(["htpasswd", "-niBC", "12", username], input=password + "\n", text=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip().split(":", 1)[1]
    m.save(STATE / "config/config.json", m.new_config({"instance": cfg["instance"]}, username, hashed))
    m.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "backup-hub-host",
           "-f", STATE / "receiver/host_ed25519"])
    m.save(STATE / "hub.json", cfg)
    m.save(STATE / "mounts.json", overlay(cfg))
    m.write(STATE / "compose.env", f"STATE_DIR={STATE}\nGUI_BIND=127.0.0.1\nGUI_PORT=9898\nTZ=Europe/Rome\n")
    m.write(ENV, f"STATE_DIR={STATE}\n")
    guards(STATE, cfg)
    units(STATE, cfg)
    compose(STATE, "config", "--quiet")
    compose(STATE, "pull")
    m.run(["systemctl", "start", UNIT + ".service"])
    print("Hub GUI ready on loopback and Tailscale:9898; authentication required.")
    if args.generate_password:
        print(f"GUI username: {username}; generated password: {STATE}/secrets/gui.password (not displayed).")
    print("Next: client.py key on each source, then hub.py add-client. No real data selected yet.")


def add_client(state, cfg, args):
    idle()
    verify(cfg)
    name = client_name(args.name)
    key = public_key(Path(args.public_key).read_text())
    if name in cfg["clients"]:
        if cfg["clients"][name]["public_key"] != key:
            m.fail("Client exists with another key; credentials preserved")
        if not (Path(cfg["clients"][name]["repository"]) / "config").is_file():
            m.fail("Client registration is incomplete; recover its existing repository/password, never reinitialize blindly")
        print("Client already registered; repository and credentials preserved")
        return
    user = "mob-" + name
    config = json.loads((state / "config/config.json").read_text())
    if any(r["id"] == name for r in config.get("repos", [])):
        m.fail("GUI already has this repository ID; reconcile before continuing")
    if subprocess.run(["getent", "passwd", user], capture_output=True).returncode == 0:
        m.fail("OS account already exists outside this deployment; refusing to adopt it")
    repository = Path(cfg["disk"]["path"]) / name / "repository"
    repository.parent.mkdir(mode=0o700, exist_ok=False)
    repository.mkdir(mode=0o700)
    m.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/repo",
           "--shell", "/usr/sbin/nologin", "--password", "*", user])
    account = pwd.getpwnam(user)
    os.chown(repository, account.pw_uid, account.pw_gid)
    jail = state / "jails" / user
    jail.mkdir(mode=0o755)
    (jail / "repo").mkdir(mode=0o755)
    m.password_file(state, name)
    cfg["clients"][name] = {"user": user, "public_key": key, "repository": str(repository), "uid": account.pw_uid}
    config.setdefault("repos", []).append({"id": name, "uri": f"/repos/hub/{name}/repository",
        "password": "${file:/secrets/" + name + ".password}", "autoInitialize": False, "autoUnlock": False,
        "flags": ["--retry-lock=10m"], "shared": False,
        "prunePolicy": {"schedule": {"disabled": True}},
        "checkPolicy": {"schedule": {"disabled": True}, "structureOnly": True}})
    # Preserve the client's identity in the manifest even if a later init fails.
    # No automatic deletion or password regeneration after a partial operation.
    m.save(state / "hub.json", cfg)
    m.save(state / "config/config.json", config)
    guards(state, cfg)
    compose(state, "run", "--interactive=false", "--rm", "--no-deps", "--entrypoint", "/scripts/restic-guard.sh", "backrest",
            "--repo", f"/repos/hub/{name}/repository", "--password-file", f"/secrets/{name}.password",
            "init", "--repository-version", "2")
    # Initial Restic init runs as root; only NEW repository files belong to this client.
    for parent, directories, files in os.walk(repository):
        os.chown(parent, account.pw_uid, account.pw_gid)
        for filename in files:
            os.chown(Path(parent) / filename, account.pw_uid, account.pw_gid)
    units(state, cfg)
    print(f"Client {name} created. Export its private pairing bundle, then start the hub.")


def export_client(state, cfg, args):
    name = client_name(args.name)
    client = cfg["clients"][name]
    destination = Path(args.output).absolute()
    if destination.exists() or destination.is_symlink() or m.under(destination, m.ROOT):
        m.fail("Export to a NEW private file outside the Git checkout")
    bundle = {"version": 1, "name": name, "host": cfg["host"], "port": cfg["port"], "user": client["user"],
              "public_key": client["public_key"], "host_key": public_key((state / "receiver/host_ed25519.pub").read_text()),
              "password": (state / "secrets" / (name + ".password")).read_text().strip()}
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(bundle, stream, indent=2)
        stream.write("\n")
    if "SUDO_UID" in os.environ:
        os.chown(destination, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
    print(f"Private pairing bundle saved: {destination}. Transfer through owner-authenticated SSH; NEVER publish it.")


def authorize(cfg, user):
    verify(cfg)
    for client in cfg["clients"].values():
        if user == client["user"] and pwd.getpwnam(user).pw_uid == client["uid"]:
            print("restrict " + public_key(client["public_key"]))
            return
    m.fail("Unknown backup account")


def start(state, cfg, gui_only=False):
    guards(state, cfg)
    if not gui_only:
        m.run(["systemctl", "start", UNIT + ".service"])
        if cfg["clients"]:
            m.run(["systemctl", "start", UNIT + "-sftp.service"])
        return
    try:
        compose(state, "up", "-d", "--force-recreate", "--wait", "--wait-timeout", "120")
    except subprocess.SubprocessError:
        compose(state, "stop", "-t", "60")
        raise


def public_identity(state, cfg, args):
    config = json.loads((state / "config/config.json").read_text())
    key = config["sync"]["identity"]["keyId"]
    data = {"instanceId": cfg["instance"], "keyId": key,
            "instanceUrl": f"http://{cfg['host']}:9898"}
    m.save(args.output, data)
    print("Public sync identity saved; no private key exported")


def trust_client(state, cfg, args):
    idle()
    identity = json.loads(Path(args.identity).read_text())
    name = client_name(identity["instanceId"])
    if name not in cfg["clients"]:
        m.fail("Register the SFTP client before authorizing its sync identity")
    if not re.fullmatch(r"ed25519\.[A-Za-z0-9_-]{43}", identity["keyId"]):
        m.fail("Invalid upstream sync key ID")
    config = json.loads((state / "config/config.json").read_text())
    peers = config.setdefault("sync", {}).setdefault("authorizedClients", [])
    prior = [p for p in peers if p["instanceId"] == name]
    if prior and prior[0]["keyId"] != identity["keyId"]:
        m.fail("Sync identity changed; investigate before replacing trust")
    if not prior:
        peers.append({"instanceId": name, "keyId": identity["keyId"], "permissions": []})
    config["modno"] = config.get("modno", 0) + 1
    m.save(state / "config/config.json", config)
    print("Client sync identity authorized without access to server repos or configuration")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("install"); p.add_argument("--port", type=int, default=2022)
    p.add_argument("--mount"); p.add_argument("--folder"); p.add_argument("--username")
    p.add_argument("--generate-password", action="store_true"); p.add_argument("--yes", action="store_true")
    for command in ("start", "stop"):
        p = sub.add_parser(command); p.add_argument("--gui-only", action="store_true")
    sub.add_parser("verify")
    sub.add_parser("status")
    sub.add_parser("update")
    sub.add_parser("uninstall")
    p = sub.add_parser("public-identity"); p.add_argument("--output", required=True)
    p = sub.add_parser("trust-client"); p.add_argument("--identity", required=True)
    p = sub.add_parser("authorize"); p.add_argument("user")
    p = sub.add_parser("add-client"); p.add_argument("--name", required=True); p.add_argument("--public-key", required=True)
    p = sub.add_parser("export-client"); p.add_argument("--name", required=True); p.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        m.require_root()
        if args.command == "install":
            install(args)
            return
        state, cfg = load()
        if args.command == "verify": verify(cfg)
        elif args.command == "status":
            verify(cfg)
            compose(state, "ps")
            print("Disk UUID verified; registered clients: " + ", ".join(cfg["clients"]))
        elif args.command == "update":
            idle()
            verify(cfg)
            previous = state / "upgrade" / datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            previous.mkdir(mode=0o700, parents=True)
            for name in ("config", "data"):
                shutil.copytree(state / name, previous / name)
            shutil.copy2(state / "hub.json", previous / "hub.json")
            m.save(state / "mounts.json", overlay(cfg))
            units(state, cfg)
            compose(state, "pull")
            start(state, cfg)
        elif args.command == "uninstall":
            m.run(["systemctl", "disable", "--now", UNIT + "-sftp.service", UNIT + ".service"])
            compose(state, "stop", "-t", "60")
            print("Receiver disabled; repository data, private state, host keys and client accounts preserved")
        elif args.command == "public-identity": public_identity(state, cfg, args)
        elif args.command == "trust-client": trust_client(state, cfg, args)
        elif args.command == "authorize": authorize(cfg, args.user)
        elif args.command == "add-client": add_client(state, cfg, args)
        elif args.command == "export-client": export_client(state, cfg, args)
        elif args.command == "start": start(state, cfg, args.gui_only)
        elif args.command == "stop":
            if not args.gui_only:
                m.run(["systemctl", "stop", UNIT + "-sftp.service"])
                m.run(["systemctl", "stop", UNIT + ".service"])
            compose(state, "stop", "-t", "60")
    except (RuntimeError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
