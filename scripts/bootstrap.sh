#!/usr/bin/env bash
set -euo pipefail
# Downloaded entry point. The interactive installer reads from the controlling
# terminal so curl | sudo bash does not consume answers from the download pipe.
readonly release_ref='v0.2.0-alpha.2'
readonly release_version='0.2.0-alpha.2'
readonly repository_url='https://github.com/Pagx22/mutual-offsite-backup.git'
readonly install_dir='/opt/mutual-offsite-backup'
die() { printf '%s\n' "ERROR: $*" >&2; exit 1; }
[[ $(uname -s) == Linux ]] || die 'Run this server/endpoint bootstrap on Linux; use client.py for native macOS.'
[[ $EUID -eq 0 ]] || die 'Run with sudo: curl ... | sudo bash'
for dependency in git python3 docker tailscale findmnt lsblk htpasswd ssh-keygen ssh-keyscan systemctl; do
    command -v "$dependency" >/dev/null || die "Missing $dependency. Install prerequisites from the README first."
done
[[ -r /dev/tty && -w /dev/tty ]] || die 'An interactive terminal is required (ssh -t when connecting remotely).'
umask 077
# Protect root execution from an existing checkout writable by another user.
python3 - "$install_dir" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
if p.is_symlink():
    sys.exit('Refusing symlink at installation path')
for ancestor in (p, *p.parents):
    if ancestor.exists():
        st = ancestor.stat()
        if st.st_uid != 0 or st.st_mode & 0o022:
            sys.exit('Installation path/ancestors must be root-owned and not group/world writable')
PY
if [[ -e "$install_dir" ]]; then
    [[ -d "$install_dir/.git" ]] || die 'Installation path exists but is not this checkout; preserved unchanged.'
    [[ $(git -C "$install_dir" config --get remote.origin.url) == "$repository_url" ]] || die 'Existing checkout has another origin; preserved unchanged.'
    [[ -f "$install_dir/VERSION" && $(cat "$install_dir/VERSION") == "$release_version" ]] || die 'Existing installation has another version. Review the documented update procedure.'
    [[ -z $(git -C "$install_dir" status --porcelain --untracked-files=no) ]] || die 'Existing tracked files were modified; preserved unchanged.'
else
    git clone --branch "$release_ref" --single-branch "$repository_url" "$install_dir"
fi
[[ $(git -C "$install_dir" rev-parse HEAD) == $(git -C "$install_dir" rev-parse "$release_ref^{commit}") ]] || die 'Checkout does not match the requested release.'
[[ $(cat "$install_dir/VERSION") == "$release_version" ]] || die 'Release version mismatch.'
printf 'mutual-offsite-backup %s — interactive setup\n' "$release_version"
if [[ ${1:-} == --hub ]]; then
    shift
    exec python3 "$install_dir/scripts/hub.py" install "$@" </dev/tty
fi
exec bash "$install_dir/scripts/install.sh" "$@" </dev/tty
