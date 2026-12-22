#!/usr/bin/env bash
set -euo pipefail
# Standalone: intentionally independent of manage.py/Backrest/state directory.
usage() {
  echo "Usage: $0 --repo REPO --password-file FILE [--ssh-config FILE] snapshots|check|restore|dump [restic arguments...]" >&2
  exit 2
}
repo='' password='' ssh_config=''
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) [[ $# -ge 2 ]] || usage; repo=$2; shift 2 ;;
    --password-file) [[ $# -ge 2 ]] || usage; password=$2; shift 2 ;;
    --ssh-config) [[ $# -ge 2 ]] || usage; ssh_config=$2; shift 2 ;;
    *) break ;;
  esac
done
[[ -n "$repo" && -r "$password" && $# -gt 0 ]] || usage
command -v restic >/dev/null || { echo 'Install upstream Restic (0.20.0 recommended)' >&2; exit 1; }
export RESTIC_REPOSITORY="$repo" RESTIC_PASSWORD_FILE="$password"
args=()
if [[ -n "$ssh_config" ]]; then
  # Restic parses sftp.command itself; reject quotes and metacharacters.
  [[ "$ssh_config" =~ ^/[a-zA-Z0-9_./:+-]+$ && -r "$ssh_config" ]] || usage
  args+=(-o "sftp.command=ssh -F $ssh_config -oBatchMode=yes -oStrictHostKeyChecking=yes backup-peer -s sftp")
fi
case "$1" in
  snapshots|check|restore|dump) exec restic "${args[@]}" "$@" ;;
  *) usage ;;
esac
