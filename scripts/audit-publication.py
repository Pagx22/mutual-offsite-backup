#!/usr/bin/env python3
"""Audit only THIS independent repository, including all reachable Git history."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def main():
    if not (ROOT / ".git").exists():
        sys.exit("Initialize an independent repository in this directory first; NEVER publish the parent project.")
    if Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve() != ROOT.resolve():
        sys.exit("Wrong Git root")
    patterns = [
        re.compile(rb"-----BEGIN (?:OPENSSH|RSA|EC|DSA) PRIVATE KEY-----"),
        re.compile(rb"gh[pousr]_[A-Za-z0-9]{30,}"),
        re.compile(rb"github_pat_[A-Za-z0-9_]{40,}"),
        re.compile(rb"AKIA[0-9A-Z]{16}"),
        re.compile(rb"(?<![0-9])(?:192\.168\.[0-9]{1,3}\.[0-9]{1,3}|10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|172\.(?:1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3})(?![0-9])"),
        re.compile(rb"(?<![0-9])100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}(?![0-9])"),
    ]
    checked = 0
    errors = []

    def inspect(name, data):
        nonlocal checked
        checked += 1
        filename = name.split(":", 1)[-1]
        parts = Path(filename).parts
        if (Path(filename).name.startswith(".env") and Path(filename).name != ".env.example") or any(x in parts for x in (".runtime", "secrets", "private")) or name.endswith((".password", ".pem", ".key")):
            errors.append(name + ": forbidden path")
        # A network range is documentation, not a private endpoint identity.
        data = data.replace(b"100.64.0.0/10", b"TAILSCALE-CGNAT-RANGE")
        if any(p.search(data) for p in patterns):
            errors.append(name + ": possible secret/private address (value suppressed)")

    names = git("ls-files", "-z").decode().split("\0")
    for name in filter(None, names):
        path = ROOT / name
        if path.is_file(): inspect(name, path.read_bytes())
        inspect("INDEX:" + name, git("show", ":" + name))
    commits = git("rev-list", "--all").decode().splitlines()
    for commit in commits:
        for record in filter(None, git("ls-tree", "-rz", commit).split(b"\0")):
            metadata, name = record.split(b"\t", 1)
            mode, kind, oid = metadata.split()
            if kind == b"blob":
                inspect(commit[:12] + ":" + name.decode(), git("cat-file", "blob", oid.decode()))
        inspect(commit[:12] + ":COMMIT-MESSAGE", git("show", "-s", "--format=%B", commit))
    if errors:
        print("\n".join(sorted(set(errors))), file=sys.stderr)
        return 1
    print(f"PASS: {checked} working/index/history entries across {len(commits)} commits. Heuristic scan only; review file list and use an established secret scanner before public push.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
