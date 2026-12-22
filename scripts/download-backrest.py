#!/usr/bin/env python3
"""Download the pinned native upstream binary; verify before extracting one file."""
import argparse
import hashlib
from pathlib import Path
import platform
import subprocess
import tarfile

VERSION = "1.15.1"
# Published SHA-256 digests of the exact upstream release assets.
ASSETS = {
    ("Darwin", "arm64"): ("Darwin_arm64", "38c391304692ac67dbbe7bbaebf7a21236357c20ebbdd9cd9f767ebeaf13d10c"),
    ("Darwin", "x86_64"): ("Darwin_x86_64", "67166747442d2263dac7d44529da40fd7844e632a7acda505d6b97ac4c097ad3"),
    ("Linux", "aarch64"): ("Linux_arm64", "fec8e8d6165c39c85be634ae9405c6d8ccf954af77cf2193572911e9a0b54eac"),
    ("Linux", "arm64"): ("Linux_arm64", "fec8e8d6165c39c85be634ae9405c6d8ccf954af77cf2193572911e9a0b54eac"),
    ("Linux", "x86_64"): ("Linux_x86_64", "d1e651847794bcea746638915a7072b9f2b1284758c3dcbbc5d2e9572a20a565"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="NEW empty directory, outside Git")
    args = parser.parse_args()
    asset, expected = ASSETS[(platform.system(), platform.machine())]
    directory = Path(args.output).absolute()
    directory.mkdir(mode=0o700, exist_ok=False)
    archive = directory / "backrest.tar.gz"
    url = f"https://github.com/garethgeorge/backrest/releases/download/v{VERSION}/backrest_{asset}.tar.gz"
    subprocess.run(["curl", "-fsSL", "--retry", "2", "-o", str(archive), url], check=True)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise SystemExit("Release checksum mismatch; nothing installed")
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.getmember("backrest")
        if not member.isfile():
            raise SystemExit("Expected a regular upstream executable")
        with tar.extractfile(member) as source, (directory / "backrest").open("xb") as target:
            target.write(source.read())
    (directory / "backrest").chmod(0o700)
    subprocess.run([str(directory / "backrest"), "--version"], check=True)
    print(f"Verified native binary: {directory / 'backrest'}")


if __name__ == "__main__": main()
