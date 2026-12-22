#!/bin/sh
set -eu
# A thin safety wrapper only; backup/storage/encryption remain entirely Restic.
repo=${RESTIC_REPOSITORY:-}
previous=''
backup=false
check=false
has_read_flag=false
for arg do
    case "$previous" in -r|--repo) repo=$arg ;; esac
    case "$arg" in --repo=*) repo=${arg#--repo=} ;; -r?*) repo=${arg#-r} ;; backup) backup=true ;; check) check=true ;; --read-data*) has_read_flag=true ;; esac
    if [ "${MOB_MODE:-}" = hub ]; then
        case "$arg" in --repository-file*) echo 'Hub requires an explicit guarded repository path' >&2; exit 72 ;; esac
    fi
    previous=$arg
done
if [ "${MOB_MODE:-}" = hub ]; then
    case "$repo" in
        '') ;; # Restic version/help probes do not open a repository.
        /repos/hub/*/repository)
            name=${repo#/repos/hub/}
            name=${name%/repository}
            case "$name" in ''|*[!a-z0-9-]*) echo 'Invalid hub repository path' >&2; exit 72 ;; esac
            ;;
        *) echo 'Hub permits only its guarded external repositories' >&2; exit 72 ;;
    esac
fi
case "$repo" in
    /repos/local|/repos/local/*) /scripts/guard.sh local ;;
    /repos/hub|/repos/hub/*) /scripts/guard.sh hub ;;
esac
if "$backup"; then
    /scripts/guard.sh backup
    if [ -f /sources/db-dumps/required ]; then
        test ! -f /sources/db-dumps/failed || { echo 'Database dump failed' >&2; exit 73; }
        test -f /sources/db-dumps/completed || { echo 'Missing database dumps' >&2; exit 73; }
        stamp=$(cat /sources/db-dumps/completed)
        case "$stamp" in ''|*[!0-9]*) exit 73 ;; esac
        age=$(( $(date +%s) - stamp ))
        test "$age" -ge 0 && test "$age" -le 7200 || { echo 'Database dumps older than 2 hours' >&2; exit 73; }
    fi
fi
# Upgrade the weekly structural check to a complete read in the first week of
# each month. Explicit GUI read-data/subset flags take precedence.
if "$check" && ! "$has_read_flag" && [ "$(date +%d | sed 's/^0//')" -le 7 ]; then
    set -- "$@" --read-data
fi
exec /bin/restic "$@"
