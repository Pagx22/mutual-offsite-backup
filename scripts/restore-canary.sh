#!/bin/sh
set -eu
# Backrest repo CHECK_SUCCESS hook: first weekly check of month also proves a
# selective restore with only repository+password. No original Backrest DB used.
[ "$(date +%d | sed 's/^0//')" -le 7 ] || exit 0
case "${1:-}" in
    local|offsite) repo=${2:?Repository URI required} ;;
    *) exit 2 ;;
esac
temporary=$(mktemp /tmp/restore-canary.XXXXXX)
trap 'rm -f "$temporary"' EXIT HUP INT TERM
/scripts/restic-guard.sh -r "$repo" --password-file "/secrets/$1.password" \
    dump latest /sources/restore-canary/known.txt > "$temporary"
cmp /sources/restore-canary/known.txt "$temporary"
echo 'Monthly selective restore: exact byte comparison passed'
