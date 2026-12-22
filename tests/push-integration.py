#!/usr/bin/env python3
"""Opt-in real SFTP fixture validation for an ALREADY paired native client.

Creates only a uniquely named fixture and restore directory in private client
state. Keeps its snapshots for inspection; never prunes or deletes a repository.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import client


def manifest(directory):
    result = {}
    for path in directory.rglob("*"):
        relative = str(path.relative_to(directory))
        if path.is_symlink():
            result[relative] = "symlink:" + os.readlink(path)
        elif path.is_file():
            result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", default=str(client.DEFAULT_STATE))
    parser.add_argument("--report", required=True)
    args = parser.parse_args()
    state = Path(args.state_dir).resolve()
    cfg = client.config(state)
    client.guard(state, cfg)
    runid = "validation-" + time.strftime("%Y%m%d-%H%M%S")
    fixture = state / "fixture" / runid
    fixture.mkdir(mode=0o700)
    (fixture / "payload.bin").write_bytes(os.urandom(16 * 1024 * 1024))
    (fixture / "original.txt").write_text("First recoverable version\n")
    (fixture / "deleted.txt").write_text("This deleted file must be recoverable\n")
    (fixture / "unicode-caffè.txt").write_text("Metadata and UTF-8 test\n")
    (fixture / "link").symlink_to("original.txt")
    os.chmod(fixture / "original.txt", 0o640)
    xattr = "com.apple.metadata.mutual-backup-test" if sys.platform == "darwin" else "user.mutual-backup-test"
    try:
        if sys.platform == "darwin":
            subprocess.run(["xattr", "-w", xattr, "fixture-xattr", str(fixture / "original.txt")], check=True, capture_output=True)
        else:
            os.setxattr(fixture / "original.txt", xattr, b"fixture-xattr")
        xattr_supported = True
    except OSError:
        xattr_supported = False
    expected = manifest(fixture)
    report = {"client": cfg["name"], "fixtureBytes": 16 * 1024 * 1024,
              "tests": {}, "backups": [], "startedUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    base = [sys.executable, str(client.m.ROOT / "scripts/client.py"), "--state-dir", str(state), "restic"]

    def run(*argv, check=True):
        started = time.monotonic()
        result = subprocess.run([*base, *argv], capture_output=True, text=True, timeout=180)
        if check and result.returncode:
            # Never include arbitrary service logs or credentials in the report.
            raise RuntimeError(f"Restic {argv[0]} failed with exit {result.returncode}; inspect local logs")
        return result, round(time.monotonic() - started, 3)

    def backup():
        result, elapsed = run("backup", "--json", "--host", cfg["name"], "--tag", runid, str(fixture))
        summary = next(json.loads(line) for line in result.stdout.splitlines()
                       if line.startswith("{") and json.loads(line).get("message_type") == "summary")
        report["backups"].append({k: summary[k] for k in ("snapshot_id", "data_added", "data_added_packed", "total_bytes_processed", "total_files_processed") if k in summary} | {"seconds": elapsed})
        return summary

    first = backup()
    second = backup()
    assert second["data_added"] < first["data_added"] // 100, "Unchanged backup did not deduplicate"
    report["tests"]["pushAndUnchangedDeduplication"] = "passed"
    with (fixture / "payload.bin").open("r+b") as stream:
        stream.seek(8 * 1024 * 1024)
        stream.write(b"partial-edit-fixture" * 50)
    (fixture / "original.txt").rename(fixture / "renamed.txt")
    (fixture / "moved").mkdir()
    (fixture / "unicode-caffè.txt").rename(fixture / "moved/unicode-caffè.txt")
    (fixture / "deleted.txt").unlink()
    changed = backup()
    assert changed["data_added"] < first["data_added"], "Partial edit resent all data"
    report["tests"]["partialModificationRenameMoveDelete"] = "passed"
    restore = state / "restore-validation" / runid
    run("restore", first["snapshot_id"], "--target", str(restore))
    recovered = restore / str(fixture).lstrip("/")
    assert manifest(recovered) == expected, "Restored files differ from original SHA-256 manifest"
    assert (recovered / "original.txt").stat().st_mode & 0o777 == 0o640
    if xattr_supported:
        restored_xattr = (subprocess.check_output(["xattr", "-p", xattr, str(recovered / "original.txt")]).rstrip(b"\n")
                          if sys.platform == "darwin" else os.getxattr(recovered / "original.txt", xattr))
        assert restored_xattr == b"fixture-xattr"
    report["tests"]["restoreChecksumsDeletedFileSymlinkModeXattr"] = "passed" if xattr_supported else "passed; xattr unsupported on source"
    wrong = state / "secrets" / (runid + "-wrong.password")
    wrong.write_text("incorrect-disposable-fixture-password\n")
    wrong.chmod(0o600)
    try:
        result, _ = run("--password-file", str(wrong), "snapshots", "--json", check=False)
        assert result.returncode != 0 and any(message in result.stderr.lower() for message in
            ("wrong password", "no key found")), "Expected an actual Restic wrong-password rejection"
    finally:
        wrong.unlink()
    report["tests"]["wrongRepositoryPasswordRejected"] = "passed"
    # A new random file guarantees an upload rather than a metadata-only backup.
    (fixture / "interruption.bin").write_bytes(os.urandom(8 * 1024 * 1024))
    process = subprocess.Popen([*base, "--limit-upload", "128", "backup", "--host", cfg["name"],
                                "--tag", runid + "-interrupted", str(fixture)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(5)
    if process.poll() is not None:
        raise RuntimeError("Throttled interruption fixture finished before it could be interrupted")
    os.killpg(process.pid, signal.SIGINT)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)
        # Plain unlock removes stale locks only, preserving active operations.
        run("unlock")
    assert process.returncode != 0
    backup()
    report["tests"]["controlledInterruptionAndRetry"] = "passed"
    run("check", "--read-data")
    report["tests"]["completeRepositoryDataRead"] = "passed"
    stats, _ = run("stats", "--json", "--mode", "raw-data")
    report["repositoryStats"] = json.loads(stats.stdout)
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    report["childPeakRssBytes"] = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    report["childCpuSeconds"] = round(usage.ru_utime + usage.ru_stime, 3)
    report["finishedUtc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    client.m.save(args.report, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__": main()
