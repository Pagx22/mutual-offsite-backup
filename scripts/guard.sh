#!/bin/sh
set -eu
# TSV: role, host mount ID, major:minor, mountpoint, marker file, marker value.
# No writable marker on sources. Paths containing whitespace are rejected at setup.
mode=${1:-all}
info=${MOB_MOUNTINFO:-/host-mountinfo}
guards=${MOB_GUARDS:-/guards.tsv}
test -r "$info" && test -s "$guards" || { echo 'Missing mount guards' >&2; exit 72; }
tab=$(printf '\t')
matched=0
while IFS="$tab" read -r role mountid device mountpoint marker token; do
    case "$mode:$role" in all:*|backup:source|local:local|hub:hub) ;; *) continue ;; esac
    matched=1
    awk -v id="$mountid" -v dev="$device" -v point="$mountpoint" \
      '$1 == id && $3 == dev && $5 == point {ok=1} END {exit !ok}' "$info" || {
        echo "Mount missing or replaced: $role ($mountpoint). Restart through manage.py start after checking UUID." >&2
        exit 72
    }
    if [ "$marker" != '-' ]; then
        test -f "$marker" && test "$(cat "$marker")" = "$token" || {
            echo "Wrong disk marker: $role" >&2; exit 72;
        }
    fi
done < "$guards"
test "$matched" = 1 || { echo "No authorized disk for operation: $mode" >&2; exit 72; }
