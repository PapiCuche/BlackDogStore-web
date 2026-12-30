"""
SEC-OPEN-02: the encrypted off-site copy, run for real against stand-ins.

`deploy/offsite_backup.sh` encrypts last night's backup with `age` for public
keys only, uploads it with `rclone`, reads every file back and only then marks
it sent. `deploy/offsite_verify.sh` is the other end: with the private key it
checks a copy can be opened and is whole.

`rclone` is played by a script that keeps «remote:path» in a local folder and
notes every call. `age` is played by a reversible stand-in, so the scripts' own
decisions can be tested on any machine; one test also runs the real `age` with
a post-quantum key when this machine has it.
"""
import gzip
import hashlib
import io
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR).parent
OFFSITE = ROOT / 'deploy' / 'offsite_backup.sh'
VERIFY = ROOT / 'deploy' / 'offsite_verify.sh'
INSTALL = ROOT / 'deploy' / 'offsite_install_tools.sh'
CONFIGURE = ROOT / 'deploy' / 'offsite_configure.sh'
HEALTH = ROOT / 'deploy' / 'healthcheck.sh'

STAMP = '20261229-031500'
PQ_KEY = 'age1pq1' + 'q' * 60
CLASSIC_KEY = 'age1' + 'q' * 58

#: Plays rclone. «name:path» lives in $STUB_REMOTE/name/path. Every call goes to $STUB_LOG.
#: $STUB_RCLONE_FAIL: «copyto» refuses uploads, «copyto-evidence» only the evidence one; «corrupt» serves altered
#: bytes on `cat`. $STUB_LOCKED plays a bucket lock: an existing object is never overwritten.
RCLONE_STUB = r'''#!/bin/sh
echo "rclone $*" >> "$STUB_LOG"
if [ "$1" = "--config" ]; then shift 2; fi
cmd=$1; shift
local_path() { r=${1%%:*}; p=${1#*:}; printf '%s/%s/%s' "$STUB_REMOTE" "$r" "$p"; }
case "$cmd" in
  version) echo "rclone v0-stub" ;;
  copyto)
    [ "${STUB_RCLONE_FAIL:-}" = copyto ] && { echo "upload refused" >&2; exit 1; }
    case "$2" in *evidence*) [ "${STUB_RCLONE_FAIL:-}" = copyto-evidence ] && { echo "network error" >&2; exit 1; } ;; esac
    dst=$(local_path "$2")
    # A locked bucket: an object that exists can be neither overwritten nor deleted.
    [ -n "${STUB_LOCKED:-}" ] && [ -f "$dst" ] && { echo "object is locked" >&2; exit 1; }
    mkdir -p "$(dirname "$dst")"; cp "$1" "$dst" ;;
  cat)
    src=$(local_path "$1"); [ -f "$src" ] || exit 1
    if [ "${STUB_RCLONE_FAIL:-}" = corrupt ]; then printf 'x'; fi
    cat "$src" ;;
  copy)
    src=$(local_path "$1"); mkdir -p "$2"; cp "$src"/* "$2"/ ;;
  lsf)
    [ "$1" = "--dirs-only" ] && shift
    src=$(local_path "$1"); for d in "$src"/*/; do [ -d "$d" ] && basename "$d" | sed 's|$|/|'; done ;;
  *) echo "unexpected rclone $cmd" >&2; exit 9 ;;
esac
'''

#: Plays age. Encrypting writes a header naming the recipients file's first key, then the bytes reversed
#: (so the copy is not the plaintext); decrypting needs an identity file whose line is «STUB-IDENTITY <key>».
AGE_STUB = r'''#!/bin/sh
echo "age $*" >> "$STUB_LOG"
[ "$1" = "--version" ] && { echo "v0-stub"; exit 0; }
mode=$1; shift
case "$mode" in
  -e) [ "$1" = "-R" ] || exit 2; key=$(grep '^age1' "$2" | head -n 1); out=$4; in=$5
      { printf 'age-stub %s\n' "$key"; python3 -c 'import sys; sys.stdout.buffer.write(open(sys.argv[1],"rb").read()[::-1])' "$in"; } > "$out" ;;
  -d) [ "$1" = "-i" ] || exit 2; key=$(sed -n 's/^STUB-IDENTITY //p' "$2"); out=$4; in=$5
      head -n 1 "$in" | grep -qx "age-stub $key" || { echo "no identity matched" >&2; exit 1; }
      tail -n +2 "$in" > "$out.rev"
      python3 -c 'import sys; open(sys.argv[2],"wb").write(open(sys.argv[1],"rb").read()[::-1])' "$out.rev" "$out"
      rm -f "$out.rev" ;;
  *) exit 2 ;;
esac
'''


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dump() -> bytes:
    return gzip.compress(b'-- data\nINSERT secret customer row;\n--\n-- PostgreSQL database dump complete\n--\n')


def _archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
        for name in ('private-media/companies/1/a.png', 'private-media/companies/1/b.png'):
            data = b'\x89PNG stand-in ' + name.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class _Offsite(SimpleTestCase):
    real_age = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.dest = self.work / 'backups'
        self.dest.mkdir(mode=0o700)
        self.remote = self.work / 'remote'
        self.log = self.work / 'calls.log'
        self.log.write_text('')
        (self.work / 'rclone.sh').write_text(RCLONE_STUB)
        (self.work / 'age.sh').write_text(AGE_STUB)
        self.conf = self.work / 'offsite.env'
        self.rconf = self.work / 'rclone.conf'
        self.recipients = self.work / 'recipients.txt'
        self.identity = self.work / 'identity.key'
        self.db = _dump()
        self.ev = _archive()

    def private(self, path, text):
        path.write_text(text)
        path.chmod(0o600)
        return path

    def configure(self, keys=(PQ_KEY,), remote='bds-offsite:bucket/prod-02'):
        self.private(self.conf, f'OFFSITE_REMOTE={remote}\nOFFSITE_RECIPIENTS={self.recipients}\n'
                                f'OFFSITE_RCLONE_CONFIG={self.rconf}\n')
        self.private(self.rconf, '[bds-offsite]\ntype = s3\n')
        self.recipients.write_text('# public keys\n' + ''.join(f'{k}\n' for k in keys))
        self.private(self.identity, f'STUB-IDENTITY {keys[0] if keys else ""}\n')

    def backup(self, stamp=STAMP):
        (self.dest / f'db-{stamp}.sql.gz').write_bytes(self.db)
        (self.dest / f'evidence-{stamp}.tar.gz').write_bytes(self.ev)
        (self.dest / 'LAST_OK').write_text(f'{stamp}\n')

    def env(self, **extra):
        env = {
            'PATH': os.environ['PATH'],
            'HOME': str(self.work / 'home'),
            'BACKUP_DIR': str(self.dest),
            'OFFSITE_ENV': str(self.conf),
            'RCLONE': f"sh {self.work / 'rclone.sh'}",
            'AGE': f"sh {self.work / 'age.sh'}",
            'STUB_REMOTE': str(self.remote),
            'STUB_LOG': str(self.log),
            'TMPDIR': str(self.work),
        }
        env.update(extra)
        return env

    def run_sh(self, script, *args, **extra):
        return subprocess.run(['sh', str(script), *args], cwd=ROOT, env=self.env(**extra),
                              capture_output=True, text=True, timeout=60)

    def uploaded(self, stamp=STAMP):
        folder = self.remote / 'bds-offsite' / 'bucket' / 'prod-02' / stamp
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def remote_file(self, name, stamp=STAMP):
        return (self.remote / 'bds-offsite' / 'bucket' / 'prod-02' / stamp / name).read_bytes()

    def calls(self):
        return self.log.read_text()


@skipUnless(OFFSITE.exists(), 'deploy/ is not part of this checkout')
class OffsiteBackupTest(_Offsite):
    def test_without_its_settings_nothing_is_sent_and_it_says_why(self):
        self.backup()
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn('OFFSITE_FAIL no está configurada', result.stdout)
        self.assertEqual(self.calls(), '')

    def test_settings_other_users_can_read_are_refused(self):
        self.configure()
        self.backup()
        self.conf.chmod(0o644)
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn('lo pueden leer o escribir otros usuarios', result.stdout)
        self.assertEqual(self.uploaded(), [])

    def test_bucket_keys_other_users_can_read_are_refused(self):
        self.configure()
        self.backup()
        self.rconf.chmod(0o640)
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn('rclone.conf lo pueden leer o escribir otros usuarios', result.stdout)
        self.assertEqual(self.uploaded(), [])

    def test_a_classic_age_key_is_refused_even_next_to_a_post_quantum_one(self):
        self.configure(keys=(PQ_KEY, CLASSIC_KEY))
        self.backup()
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn('las clásicas age1… no se admiten', result.stdout)
        self.assertEqual(self.uploaded(), [])

    def test_no_public_key_at_all_is_refused(self):
        self.configure(keys=())
        self.backup()
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn('no tiene ninguna clave pública', result.stdout)

    def test_a_remote_with_shell_characters_is_refused(self):
        self.configure(remote='bds-offsite:bucket/$(id)')
        self.backup()
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn('caracteres no admitidos', result.stdout)
        self.assertEqual(self.uploaded(), [])

    def test_without_a_complete_backup_nothing_is_sent(self):
        self.configure()
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn('no hay ninguna copia completa', result.stdout)
        (self.dest / 'LAST_OK').write_text(f'{STAMP}\n')
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'falta {self.dest}/db-{STAMP}.sql.gz', result.stdout)
        self.assertEqual(self.uploaded(), [])

    def test_the_copy_goes_out_encrypted_with_its_manifest_and_is_marked_sent(self):
        self.configure()
        self.backup()
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'OFFSITE_DONE rc=0 stamp={STAMP} files=3', result.stdout)
        self.assertEqual(self.uploaded(), [f'db-{STAMP}.sql.gz.age', f'evidence-{STAMP}.tar.gz.age',
                                           f'manifest-{STAMP}.txt'])
        sent_db = self.remote_file(f'db-{STAMP}.sql.gz.age')
        self.assertNotIn(self.db, sent_db)
        self.assertTrue(sent_db.startswith(f'age-stub {PQ_KEY}\n'.encode()))
        manifest = self.remote_file(f'manifest-{STAMP}.txt').decode()
        self.assertIn(f'plain {_sha(self.db)} {len(self.db)} db-{STAMP}.sql.gz\n', manifest)
        self.assertIn(f'age {_sha(sent_db)} {len(sent_db)} db-{STAMP}.sql.gz.age\n', manifest)
        self.assertIn(f'plain {_sha(self.ev)} {len(self.ev)} evidence-{STAMP}.tar.gz\n', manifest)
        self.assertEqual((self.dest / 'OFFSITE_LAST_OK').read_text(), f'{STAMP}\n')
        self.assertEqual(stat.S_IMODE((self.dest / 'OFFSITE_LAST_OK').stat().st_mode), 0o600)
        self.assertTrue((self.dest / 'offsite' / f'SENT-{STAMP}').exists())
        self.assertEqual([p.name for p in (self.dest / 'offsite').iterdir() if p.name.startswith('.')], [])

    def test_the_manifest_is_uploaded_last_and_every_file_is_read_back(self):
        self.configure()
        self.backup()
        self.assertEqual(self.run_sh(OFFSITE).returncode, 0)
        lines = [line for line in self.calls().splitlines() if line.startswith('rclone ')]
        uploads = [line for line in lines if ' copyto ' in line]
        self.assertEqual(len(uploads), 3)
        self.assertIn(f'manifest-{STAMP}.txt', uploads[-1])
        after = lines[lines.index(uploads[-1]) + 1:]
        self.assertEqual(len([line for line in after if ' cat ' in line]), 3)

    def test_it_never_deletes_anything_at_the_destination(self):
        self.configure()
        self.backup()
        self.assertEqual(self.run_sh(OFFSITE).returncode, 0)
        for word in ('delete', 'purge', 'sync', 'move', 'rmdir', 'cleanup'):
            self.assertNotIn(f' {word}', self.calls())
        text = OFFSITE.read_text(encoding='utf-8')
        for word in ('deletefile', 'purge', ' sync ', 'rmdirs', ' move'):
            self.assertNotIn(word, text)

    def test_a_copy_already_sent_is_not_sent_again(self):
        self.configure()
        self.backup()
        self.assertEqual(self.run_sh(OFFSITE).returncode, 0)
        self.log.write_text('')
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 0)
        self.assertIn('already=yes', result.stdout)
        self.assertNotIn('copyto', self.calls())

    def test_a_refused_upload_is_a_failure_and_keeps_only_ciphertext_for_the_retry(self):
        self.configure()
        self.backup()
        result = self.run_sh(OFFSITE, STUB_RCLONE_FAIL='copyto')
        self.assertEqual(result.returncode, 1)
        self.assertIn('OFFSITE_FAIL no se pudo subir', result.stdout)
        self.assertFalse((self.dest / 'OFFSITE_LAST_OK').exists())
        self.assertFalse((self.dest / 'offsite' / f'SENT-{STAMP}').exists())
        staged = self.dest / 'offsite' / f'.staging-{STAMP}'
        self.assertEqual(sorted(p.name for p in staged.iterdir()),
                         [f'db-{STAMP}.sql.gz.age', f'evidence-{STAMP}.tar.gz.age', f'manifest-{STAMP}.txt'])
        self.assertNotIn(self.db, (staged / f'db-{STAMP}.sql.gz.age').read_bytes())

    def test_a_retry_on_a_locked_bucket_finishes_what_the_first_attempt_started(self):
        """
        Review of PR #571: age encrypts differently every time and a locked bucket refuses an overwrite. The retry
        must reuse the first attempt's ciphertext and only upload what is missing.
        """
        self.configure()
        self.backup()
        first = self.run_sh(OFFSITE, STUB_RCLONE_FAIL='copyto-evidence', STUB_LOCKED='1')
        self.assertEqual(first.returncode, 1)
        self.assertEqual(self.uploaded(), [f'db-{STAMP}.sql.gz.age'])
        sent_db = self.remote_file(f'db-{STAMP}.sql.gz.age')
        self.log.write_text('')
        retry = self.run_sh(OFFSITE, STUB_LOCKED='1')
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        self.assertIn('adopted=no', retry.stdout)
        uploads = [line for line in self.calls().splitlines() if ' copyto ' in line]
        self.assertEqual(len(uploads), 2)
        self.assertNotIn(f'db-{STAMP}', ''.join(uploads))
        self.assertEqual(self.remote_file(f'db-{STAMP}.sql.gz.age'), sent_db)
        self.assertEqual(len(self.uploaded()), 3)
        self.assertFalse((self.dest / 'offsite' / f'.staging-{STAMP}').exists())

    def test_a_whole_copy_already_at_the_destination_is_recognised_without_uploading(self):
        self.configure()
        self.backup()
        self.assertEqual(self.run_sh(OFFSITE).returncode, 0)
        (self.dest / 'offsite' / f'SENT-{STAMP}').unlink()
        (self.dest / 'OFFSITE_LAST_OK').unlink()
        self.log.write_text('')
        result = self.run_sh(OFFSITE, STUB_LOCKED='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('adopted=yes', result.stdout)
        self.assertNotIn('copyto', self.calls())
        self.assertEqual((self.dest / 'OFFSITE_LAST_OK').read_text(), f'{STAMP}\n')

    def test_a_different_copy_under_the_same_date_is_never_taken_for_tonights(self):
        self.configure()
        self.backup()
        self.assertEqual(self.run_sh(OFFSITE).returncode, 0)
        (self.dest / 'offsite' / f'SENT-{STAMP}').unlink()
        (self.dest / 'OFFSITE_LAST_OK').unlink()
        (self.dest / f'db-{STAMP}.sql.gz').write_bytes(gzip.compress(b'other night\n'))
        result = self.run_sh(OFFSITE, STUB_LOCKED='1')
        self.assertEqual(result.returncode, 1)
        self.assertIn('NO es la de esta noche', result.stdout)
        self.assertFalse((self.dest / 'OFFSITE_LAST_OK').exists())

    def test_the_done_line_names_the_manifest_sha256(self):
        self.configure()
        self.backup()
        result = self.run_sh(OFFSITE)
        self.assertIn(f'manifest_sha256={_sha(self.remote_file(f"manifest-{STAMP}.txt"))} ', result.stdout)

    def test_a_copy_that_reads_back_different_is_a_failure(self):
        self.configure()
        self.backup()
        result = self.run_sh(OFFSITE, STUB_RCLONE_FAIL='corrupt')
        self.assertEqual(result.returncode, 1)
        self.assertIn('no coincide con lo que se subió', result.stdout)
        self.assertFalse((self.dest / 'OFFSITE_LAST_OK').exists())
        self.assertFalse((self.dest / 'offsite' / f'SENT-{STAMP}').exists())

    def test_the_next_nights_copy_is_sent_after_the_previous_one(self):
        self.configure()
        self.backup()
        self.assertEqual(self.run_sh(OFFSITE).returncode, 0)
        self.backup('20261230-031500')
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(len(self.uploaded('20261230-031500')), 3)
        self.assertEqual((self.dest / 'OFFSITE_LAST_OK').read_text(), '20261230-031500\n')


@skipUnless(VERIFY.exists(), 'deploy/ is not part of this checkout')
class OffsiteVerifyTest(_Offsite):
    def sent(self):
        self.configure()
        self.backup()
        result = self.run_sh(OFFSITE)
        self.assertEqual(result.returncode, 0, result.stdout)
        return self.remote / 'bds-offsite' / 'bucket' / 'prod-02' / STAMP

    def test_a_downloaded_copy_opens_and_is_whole(self):
        folder = self.sent()
        result = self.run_sh(VERIFY, '--identity', str(self.identity), str(folder))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'OFFSITE_VERIFY_OK stamp={STAMP} db_bytes={len(self.db)} evidence_files=2', result.stdout)
        self.assertEqual([p.name for p in self.work.iterdir() if p.name.startswith('bds-offsite-verify')], [])

    def test_the_latest_copy_is_taken_straight_from_the_remote(self):
        self.sent()
        self.backup('20261230-031500')
        self.assertEqual(self.run_sh(OFFSITE).returncode, 0)
        result = self.run_sh(VERIFY, '--identity', str(self.identity), 'bds-offsite:bucket/prod-02')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('stamp=20261230-031500', result.stdout)

    def test_keep_leaves_the_decrypted_files_ready_for_restore(self):
        folder = self.sent()
        keep = self.work / 'restore'
        result = self.run_sh(VERIFY, '--identity', str(self.identity), str(folder), '--keep', str(keep))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual((keep / f'db-{STAMP}.sql.gz').read_bytes(), self.db)
        self.assertEqual((keep / f'evidence-{STAMP}.tar.gz').read_bytes(), self.ev)

    def test_an_altered_encrypted_file_is_caught(self):
        folder = self.sent()
        target = folder / f'evidence-{STAMP}.tar.gz.age'
        target.write_bytes(target.read_bytes() + b'x')
        result = self.run_sh(VERIFY, '--identity', str(self.identity), str(folder))
        self.assertEqual(result.returncode, 1)
        self.assertIn('no coincide con el manifiesto', result.stdout)

    def test_the_wrong_key_does_not_open_it(self):
        folder = self.sent()
        self.private(self.identity, 'STUB-IDENTITY age1pq1another\n')
        result = self.run_sh(VERIFY, '--identity', str(self.identity), str(folder))
        self.assertEqual(result.returncode, 1)
        self.assertIn('no se descifra con esta clave', result.stdout)

    def test_a_dump_cut_short_is_caught_even_when_the_manifest_agrees(self):
        self.db = gzip.compress(b'-- data\nINSERT row;\n')
        folder = self.sent()
        result = self.run_sh(VERIFY, '--identity', str(self.identity), str(folder))
        self.assertEqual(result.returncode, 1)
        self.assertIn('no termina como un volcado completo', result.stdout)

    def test_a_private_key_other_users_can_read_is_refused(self):
        folder = self.sent()
        self.identity.chmod(0o644)
        result = self.run_sh(VERIFY, '--identity', str(self.identity), str(folder))
        self.assertEqual(result.returncode, 1)
        self.assertIn('la pueden leer otros usuarios', result.stdout)


def _age_with_pq():
    age, keygen = shutil.which('age'), shutil.which('age-keygen')
    if not (age and keygen):
        return False
    probe = subprocess.run([keygen, '-pq'], capture_output=True, text=True)
    return probe.returncode == 0


@skipUnless(OFFSITE.exists() and _age_with_pq(), 'needs the real age with post-quantum keys (age ≥ 1.3)')
class OffsiteRealAgeTest(_Offsite):
    def test_a_real_post_quantum_round_trip(self):
        identity = self.work / 'real.key'
        subprocess.run(['age-keygen', '-pq', '-o', str(identity)], check=True, capture_output=True)
        identity.chmod(0o600)
        public = subprocess.run(['age-keygen', '-y', str(identity)], check=True, capture_output=True,
                                text=True).stdout.strip()
        self.assertTrue(public.startswith('age1pq1'))
        self.configure(keys=(public,))
        self.backup()
        result = self.run_sh(OFFSITE, AGE='age')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        folder = self.remote / 'bds-offsite' / 'bucket' / 'prod-02' / STAMP
        result = self.run_sh(VERIFY, '--identity', str(identity), str(folder), AGE='age')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('OFFSITE_VERIFY_OK', result.stdout)


@skipUnless(INSTALL.exists(), 'deploy/ is not part of this checkout')
class OffsiteToolsAndConfigureTest(SimpleTestCase):
    def test_every_tool_is_pinned_by_version_and_sha256_for_both_architectures(self):
        import re

        text = INSTALL.read_text(encoding='utf-8')
        self.assertRegex(text, r'(?m)^AGE_VERSION=v\d+\.\d+\.\d+$')
        self.assertRegex(text, r'(?m)^RCLONE_VERSION=v\d+\.\d+\.\d+$')
        for name in ('AGE_SHA256_amd64', 'AGE_SHA256_arm64', 'RCLONE_SHA256_amd64', 'RCLONE_SHA256_arm64'):
            self.assertRegex(text, rf'(?m)^{name}=[0-9a-f]{{64}}$')
        self.assertNotIn('sudo', ''.join(line for line in text.splitlines(True) if not line.startswith('#')))
        self.assertIn("--proto '=https'", text)
        self.assertEqual(len(set(re.findall(r'=([0-9a-f]{64})$', text, re.M))), 4)

    def test_the_bucket_secret_never_reaches_a_command_line_or_the_screen(self):
        lines = [line.strip() for line in CONFIGURE.read_text(encoding='utf-8').splitlines()
                 if 'KEY_SECRET' in line and not line.strip().startswith('#')]
        self.assertTrue(lines)
        for line in lines:
            self.assertTrue(
                line.startswith(('KEY_SECRET=', '[ -n "$KEY_SECRET" ]', 'case "$KEY_SECRET"',
                                 "printf 'secret_access_key = %s\\n' \"$KEY_SECRET\"")),
                line,
            )
        self.assertIn('stty -echo', CONFIGURE.read_text(encoding='utf-8'))

    def test_the_configuration_with_keys_never_enters_the_repository(self):
        ignored = subprocess.run(
            ['git', 'check-ignore', 'deploy/rclone.conf', 'deploy/offsite.env', 'deploy/offsite-recipients.txt',
             'backups/db-x.sql.gz.age'],
            cwd=ROOT, capture_output=True, text=True,
        )
        if ignored.returncode == 128:
            self.skipTest('not a git checkout')
        self.assertEqual(len(ignored.stdout.split()), 4, ignored.stdout + ignored.stderr)


@skipUnless(HEALTH.exists(), 'deploy/ is not part of this checkout')
class OffsiteHealthTest(_Offsite):
    def health(self):
        self.backup()
        return subprocess.run(
            ['sh', str(HEALTH)], cwd=ROOT, capture_output=True, text=True, timeout=60,
            env=self.env(COMPOSE='true', HEALTH_CURL="printf 200", SITE_DOMAIN='tienda.example',
                         DISK_MAX_PERCENT='101'),
        )

    def lines(self, result):
        return [line for line in result.stdout.splitlines() if 'copia externa' in line]

    def test_not_configured_is_a_note_not_a_warning(self):
        self.assertEqual(self.lines(self.health()),
                         ['NOTA  copia externa: no configurada (docs/copia-externa.md)'])

    def test_configured_but_never_sent_is_reported(self):
        self.configure()
        self.assertIn('ATENCIÓN copia externa: configurada, pero ninguna subida comprobada',
                      '\n'.join(self.lines(self.health())))

    def test_a_copy_sent_tonight_is_all_right(self):
        self.configure()
        (self.dest / 'OFFSITE_LAST_OK').write_text(f'{STAMP}\n')
        self.assertEqual(self.lines(self.health()), [f'OK    copia externa ({STAMP})'])

    def test_a_copy_that_stopped_going_out_is_reported(self):
        self.configure()
        marker = self.dest / 'OFFSITE_LAST_OK'
        marker.write_text(f'{STAMP}\n')
        then = marker.stat().st_mtime - 31 * 3600
        os.utime(marker, (then, then))
        self.assertIn('ATENCIÓN copia externa: la última subida comprobada tiene más de 30 horas',
                      '\n'.join(self.lines(self.health())))
