#!/bin/sh
set -eu
# Every restic invocation rechecks the host mount namespace, including after boot.
/scripts/guard.sh all
exec /backrest
