#!/usr/bin/env python3
"""Verify two enrolled SFTP identities; no source-machine backup is implied."""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import client


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", default=str(client.DEFAULT_STATE))
    parser.add_argument("--other-bundle", required=True)
    parser.add_argument("--other-key", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    state = Path(args.state_dir)
    cfg = client.config(state)
    other = json.loads(Path(args.other_bundle).read_text())
    assert cfg["host"] == other["host"] and cfg["port"] == other["port"]
    assert cfg["name"] != other["name"]
    first_ssh = ["ssh", "-F", str(state / "ssh/config")]
    shared = ["-F", "/dev/null", "-i", args.other_key, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
              "-o", "StrictHostKeyChecking=yes", "-o", 'UserKnownHostsFile="' + str(state / "ssh/known_hosts") + '"', "-o", "ConnectTimeout=10"]
    second_ssh = ["ssh", *shared, "-p", str(other["port"])]
    first_sftp = ["sftp", "-F", str(state / "ssh/config"), "-b", "-", "hub-backup"]
    second_sftp = ["sftp", *shared, "-P", str(other["port"]), "-b", "-", other["user"] + "@" + other["host"]]
    report = {}

    def run(command, input=""):
        return subprocess.run(command, input=input, text=True, capture_output=True, timeout=20)

    with tempfile.TemporaryDirectory(prefix="mob-isolation-") as temporary:
        root = Path(temporary)
        for label, command in (("first", first_sftp), ("second", second_sftp)):
            allowed = run(command, f"get /repo/config {root / (label + '.config')}\n")
            assert allowed.returncode == 0, f"{label}: own repository not accessible"
            for path in ("/etc/passwd", "/repo/../../etc/passwd", "/mnt/mutual-backup", "/repo/../other/repository/config"):
                denied = run(command, f"get {path} {root / 'forbidden'}\n")
                assert denied.returncode != 0 and not (root / "forbidden").exists(), f"{label}: jail escape accepted"
            report[label + "OwnRepositoryAndChroot"] = "passed"
        cross = run([*first_ssh, "-l", other["user"], "hub-backup", "-s", "sftp"])
        assert cross.returncode != 0 and "Permission denied" in cross.stderr
        reverse = run([*second_ssh, "-l", "mob-" + cfg["name"], cfg["host"], "-s", "sftp"])
        assert reverse.returncode != 0 and "Permission denied" in reverse.stderr
        report["CrossClientKeysRejected"] = "passed"
        shell = run([*first_ssh, "hub-backup", "printf MOB_SHELL_ALLOWED"])
        assert "MOB_SHELL_ALLOWED" not in shell.stdout
        forward = run([*first_ssh, "-W", "127.0.0.1:22", "hub-backup"])
        assert forward.returncode != 0 and "administratively prohibited" in forward.stderr.lower()
        report["ShellAndForwardingDenied"] = "passed"
        for linktype in ("ln -s", "ln"):
            destination = "/repo/.mob-link-test-" + secrets.token_hex(8)
            result = run(first_sftp, f"{linktype} /repo/config {destination}\n")
            if result.returncode == 0:
                run(first_sftp, f"rm {destination}\n")
                raise RuntimeError("SFTP must not permit symlinks/hardlinks into server-maintained repositories")
        report["SymlinkAndHardlinkCreationDenied"] = "passed"
        wrong = root / "wrong-host"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(wrong)], check=True)
        public = wrong.with_suffix(".pub").read_text().strip()
        known = root / "wrong-known-hosts"
        known.write_text(f"[{cfg['host']}]:{cfg['port']} {public}\n")
        mismatch = run([*first_ssh, "-o", "UserKnownHostsFile=" + str(known), "hub-backup", "-s", "sftp"])
        assert mismatch.returncode != 0 and "Host key verification failed" in mismatch.stderr
        report["WrongHostKeyRejected"] = "passed"
    client.m.save(args.report, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__": main()
