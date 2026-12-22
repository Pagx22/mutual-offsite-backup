#!/usr/bin/env python3
"""Opt-in Linux hub test: briefly stop ONLY this stack and unmount its disk.

No formatting, forced unmount, filesystem repair, pruning or repository removal.
Run only with idle clients and no other users of the dedicated backup mount.
Disk-full simulation uses a 4 MiB tmpfs, never the real backup disk.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import hub
import manage as m


def must_reject(cfg):
    try:
        hub.verify(cfg)
    except (RuntimeError, OSError, KeyError):
        return
    raise RuntimeError("Wrong/absent disk was accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients-idle", action="store_true", required=True)
    args = parser.parse_args()
    m.require_root()
    state, cfg = hub.load()
    original_mount = hub.verify(cfg)["mount_id"]
    if not cfg["clients"]:
        m.fail("Register and validate a disposable client fixture first")
    mount = Path(cfg["disk"]["mount"])
    before = {name: hashlib.sha256((Path(c["repository"]) / "config").read_bytes()).hexdigest()
              for name, c in cfg["clients"].items()}
    report = {"absentDisk": False, "replacementMount": False, "staleMountId": False,
              "noOsFilesystemWrites": False, "repositoryConfigPreserved": False,
              "limitedFullFilesystem": False, "stackRestart": False}
    m.run(["systemctl", "stop", hub.UNIT + ".service"])
    m.run(["systemctl", "stop", hub.UNIT + "-sftp.service"])
    hub.compose(state, "stop", "-t", "60")
    hub.idle()
    fake = False
    unmounted = False
    try:
        m.run(["umount", "--", mount])
        unmounted = True
        if any(mount.iterdir()):
            m.fail("Underlying OS mountpoint contains preexisting files; stopped for investigation")
        os.chmod(mount, 0o555)
        must_reject(cfg)
        try:
            hub.start(state, cfg)
        except (RuntimeError, OSError, KeyError):
            pass
        else:
            m.fail("Hub startup accepted the absent disk")
        report["absentDisk"] = True
        report["noOsFilesystemWrites"] = not any(mount.iterdir())
        assert report["noOsFilesystemWrites"]
        m.run(["mount", "-t", "tmpfs", "-o", "size=1m,mode=0555", "mob-replacement-fixture", mount])
        fake = True
        must_reject(cfg)
        assert not any(mount.iterdir())
        report["replacementMount"] = True
        m.run(["umount", "--", mount])
        fake = False
        assert not any(mount.iterdir())
        m.run(["mount", "--", mount])
        unmounted = False
        current_mount = hub.verify(cfg)["mount_id"]
        report["remountMountIdChanged"] = original_mount != current_mount
        # Linux may reuse a freed mount ID immediately. In that case the same
        # verified UUID/device/marker is valid; explicitly inject a stale ID to
        # test the in-container fail-closed check deterministically.
        if original_mount == current_mount:
            rows = (state / "guards.tsv").read_text().splitlines()
            stale = []
            for row in rows:
                fields = row.split("\t")
                fields[1] = "2147483647"
                stale.append("\t".join(fields))
            m.write(state / "guards.tsv", "\n".join(stale) + "\n")
        probe = hub.compose(state, "run", "--interactive=false", "-T", "--rm", "--no-deps", "--entrypoint",
                            "/scripts/restic-guard.sh", "backrest", "--repo",
                            "/repos/hub/" + next(iter(cfg["clients"])) + "/repository",
                            "snapshots", check=False, capture_output=True, text=True)
        combined = probe.stdout + probe.stderr
        if probe.returncode != 72 or "Mount missing or replaced" not in combined:
            m.fail(f"Stale-mount probe returned {probe.returncode}: {combined[-800:]}")
        report["staleMountId"] = True
        after = {name: hashlib.sha256((Path(c["repository"]) / "config").read_bytes()).hexdigest()
                 for name, c in cfg["clients"].items()}
        assert before == after
        report["repositoryConfigPreserved"] = True
    finally:
        if fake:
            m.run(["umount", "--", mount])
        if unmounted:
            m.run(["mount", "--", mount])
        hub.verify(cfg)
        m.run(["systemctl", "start", hub.UNIT + ".service"])
        m.run(["systemctl", "start", hub.UNIT + "-sftp.service"])
    report["stackRestart"] = True
    with tempfile.TemporaryDirectory(prefix="mob-full-fixture-") as temporary:
        root = Path(temporary)
        full = root / "limited"
        full.mkdir()
        (root / "payload.bin").write_bytes(os.urandom(16 * 1024 * 1024))
        m.write(root / "password", secrets.token_urlsafe(32))
        container = m.output(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={hub.PROJECT}"])
        m.run(["docker", "cp", container + ":/bin/restic", root / "restic"], stdout=subprocess.DEVNULL)
        os.chmod(root / "restic", 0o700)
        m.run(["mount", "-t", "tmpfs", "-o", "size=4m,mode=0700", "mob-full-fixture", full])
        try:
            command = [root / "restic", "--no-cache", "-r", full / "repository", "--password-file", root / "password"]
            m.run([*command, "init"], stdout=subprocess.DEVNULL)
            failed = subprocess.run([str(x) for x in [*command, "backup", root / "payload.bin"]], capture_output=True, text=True)
            assert failed.returncode != 0 and "no space left on device" in failed.stderr.lower(), "Expected actual ENOSPC on the limited fixture"
            snapshots = json.loads(m.output([*command, "snapshots", "--json"]))
            assert not snapshots, "A failed full-disk backup must not commit a snapshot"
            report["limitedFullFilesystem"] = True
        finally:
            m.run(["umount", "--", full])
    m.save(state / "storage-validation.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__": main()
