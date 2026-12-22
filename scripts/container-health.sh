#!/bin/sh
set -eu
/scripts/guard.sh all
for path in /data /repos/local /repos/hub; do
    [ -d "$path" ] || continue
    df -Pk "$path" | awk 'NR > 1 {if ($4 < 1048576 || ($4 / $2) < 0.10) exit 1}' || {
        echo "Low space on $path" >&2; exit 1;
    }
done
exec curl --fail --silent http://127.0.0.1:9898/readyz
