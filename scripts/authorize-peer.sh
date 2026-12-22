#!/bin/sh
set -eu
# Called by the dedicated sshd before authentication, outside the chroot.
base=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 "$base/manage.py" authorize "$@"
