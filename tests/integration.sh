#!/usr/bin/env bash
set -euo pipefail
# Real Restic tests, exclusively on generated temporary files. Requires restic
# and python3. Optional SFTP destination MUST be a new disposable subrepository.
command -v restic >/dev/null || { echo 'SKIP: upstream Restic is not installed' >&2; exit 77; }
command -v python3 >/dev/null
umask 077
work=$(mktemp -d "${TMPDIR:-/tmp}/mutual-backup-test.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/source" "$work/cache"
export RESTIC_CACHE_DIR="$work/cache"
python3 - "$work" <<'PY'
from pathlib import Path
import os, secrets, sys
p = Path(sys.argv[1])
for name in ('local', 'copy', 'offsite'):
    (p / (name + '.password')).write_text(secrets.token_urlsafe(48))
data = os.urandom(32 * 1024 * 1024)
(p / 'source/file.bin').write_bytes(data)
(p / 'source/duplicate.bin').write_bytes(data)
(p / 'source/deleted.txt').write_text('recover-this-exact-content\n')
PY
l() { restic -r "$work/local" --password-file "$work/local.password" "$@"; }
c() { restic -r "$work/copy" --password-file "$work/copy.password" "$@"; }
summary() {
  python3 -c 'import json,sys; print(json.dumps(next(x for x in map(json.loads,sys.stdin) if x.get("message_type")=="summary")))'
}
restic version
l init --repository-version 2
l backup --json "$work/source" | summary > "$work/first.json"
l backup --json "$work/source" | summary > "$work/unchanged.json"
python3 - "$work" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1]); first = json.loads((p/'first.json').read_text()); same = json.loads((p/'unchanged.json').read_text())
assert first['data_added'] < 40 * 1024 * 1024, first  # 64 MiB input, duplicated content stored once
assert same['data_blobs'] == 0, same
with (p/'source/file.bin').open('r+b') as f:
    f.seek(16*1024*1024); f.write(b'X'*4096)
PY
l backup --json "$work/source" | summary > "$work/partial.json"
python3 - "$work" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1]); s = json.loads((p/'partial.json').read_text())
assert 0 < s['data_added'] < 16 * 1024 * 1024, s
(p/'source/subdirectory').mkdir()
(p/'source/duplicate.bin').rename(p/'source/subdirectory/renamed.bin')
PY
l backup --json "$work/source" | summary > "$work/rename.json"
python3 - "$work/rename.json" <<'PY'
import json, sys
s = json.load(open(sys.argv[1])); assert s['data_blobs'] == 0, s
PY
rm -- "$work/source/deleted.txt"
l backup "$work/source"
snapshot=$(python3 - "$work/first.json" <<'PY'
import json,sys
print(json.load(open(sys.argv[1]))['snapshot_id'])
PY
)
l dump "$snapshot" "$work/source/deleted.txt" > "$work/recovered.txt"
python3 - "$work/recovered.txt" <<'PY'
import sys
assert open(sys.argv[1]).read() == 'recover-this-exact-content\n'
PY
l check --read-data
c init --from-repo "$work/local" --from-password-file "$work/local.password" --copy-chunker-params --repository-version 2
c copy --from-repo "$work/local" --from-password-file "$work/local.password"
c snapshots --json > "$work/copy-before.json"
c copy --from-repo "$work/local" --from-password-file "$work/local.password"
c snapshots --json > "$work/copy-after.json"
cmp "$work/copy-before.json" "$work/copy-after.json"
c check --read-data
# Prove recovery uses only Restic, repository, password and snapshot; no Backrest.
c restore latest --target "$work/restored"
python3 - "$work" <<'PY'
from pathlib import Path
import hashlib, sys
p=Path(sys.argv[1]); src=p/'source'; restored=p/'restored'/str(src).lstrip('/')
def manifest(root):
    return {str(f.relative_to(root)):hashlib.sha256(f.read_bytes()).hexdigest() for f in root.rglob('*') if f.is_file()}
assert manifest(src) == manifest(restored)
PY
printf 'deliberately-incorrect-password\n' > "$work/wrong.password"
if restic -r "$work/copy" --password-file "$work/wrong.password" snapshots > /dev/null 2>&1; then
  echo 'FAIL: repository opened with incorrect password' >&2; exit 1
fi
du -sk "$work/local" "$work/copy"
echo 'PASS: local backup, deduplication, partial modification, rename, delete/restore, native copy idempotence, checksum recovery and password rejection'
if [[ -n "${MOB_TEST_SFTP_REPO:-}" ]]; then
  [[ "$MOB_TEST_SFTP_REPO" == sftp:*mutual-backup-test-* ]] || { echo 'Use a NEW isolated SFTP subrepo named mutual-backup-test-<unique-id>' >&2; exit 1; }
  r() { restic -r "$MOB_TEST_SFTP_REPO" --password-file "$work/offsite.password" -o 'sftp.args=-oBatchMode=yes -oStrictHostKeyChecking=yes' "$@"; }
  r init --repository-version 2  # existing repo -> fail, never overwrite
  r backup "$work/source"
  r check --read-data
  r restore latest --target "$work/sftp-restored"
  python3 - "$work" <<'PY'
from pathlib import Path
import hashlib,sys
p=Path(sys.argv[1]); src=p/'source'; dst=p/'sftp-restored'/str(src).lstrip('/')
def files(root):
    return {str(f.relative_to(root)):hashlib.sha256(f.read_bytes()).hexdigest() for f in root.rglob('*') if f.is_file()}
assert files(src)==files(dst)
PY
  if r -o sftp.command=false snapshots > /dev/null 2>&1; then
    echo 'FAIL: simulated transport failure unexpectedly succeeded' >&2; exit 1
  fi
  r snapshots
  echo 'PASS: real SFTP backup/check/restore and simulated transport refusal'
  echo 'The disposable REMOTE repo is deliberately retained. Archive its password before this script exits if you want to keep it.'
else
  echo 'SKIP: real SFTP test (MOB_TEST_SFTP_REPO not set)'
fi
