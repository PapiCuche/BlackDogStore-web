"""
The backup and restore scripts, run for real against a stand-in for Docker.

`deploy/backup.sh` and `deploy/restore.sh` take the command they drive from the
`COMPOSE` variable (the rehearsal uses that to point them at its own project).
Here it points at a small script that plays PostgreSQL and the backend container,
so the scripts' own decisions can be tested: what they keep, what they refuse,
and in which order.

The full path — a real database dropped and restored, real files deleted and
brought back — is `sh deploy/rehearsal.sh`, steps 18 and 19.
"""
import gzip
import io
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR).parent
BACKUP = ROOT / 'deploy' / 'backup.sh'
RESTORE = ROOT / 'deploy' / 'restore.sh'
HEALTH = ROOT / 'deploy' / 'healthcheck.sh'
COMPOSE_FILE = ROOT / 'docker-compose.prod.yml'
FRONTEND_DOCKERFILE = ROOT / 'frontend' / 'Dockerfile.prod'

#: Plays `docker compose`. Every call is appended to $STUB_LOG. The dump is a
#: complete one; the archive of stored files is whatever $STUB_FILES says.
STUB = r'''#!/bin/sh
echo "$*" >> "$STUB_LOG"
case "$*" in
  *"postgres sh -c"*pg_dump*)
    printf -- '-- data\n--\n-- PostgreSQL database dump complete\n--\n'
    n=0; while [ "$n" -lt "${STUB_TRAILER:-0}" ]; do printf '\\unrestrict x\n'; n=$((n + 1)); done ;;
  *"ps --format"*)
    printf 'postgres running healthy\nbackend running %s\nfrontend running healthy\ncaddy running \n' "${STUB_BACKEND:-healthy}" ;;
  *pg_isready*)
    exit "${STUB_DB:-0}" ;;
  *"manage.py ops_status"*)
    printf '%s\n' "${STUB_OPS:-OK    pagos: sin notificaciones rechazadas ni pagos esperando}"
    exit "${STUB_OPS_RC:-0}" ;;
  *"backend tar -czf"*)
    case "$STUB_FILES" in
      ok)      cat "$STUB_ARCHIVE" ;;
      cut)     head -c 40 "$STUB_ARCHIVE"; exit 1 ;;
      garbage) printf 'this is not an archive' ;;
      # Stopped half-way, as a `kill` or a reboot would: the script gets TERM.
      term)    head -c 40 "$STUB_ARCHIVE"; kill -TERM "$PPID" ;;
    esac ;;
esac
exit 0
'''


CURL_STUB = r'''#!/bin/sh
for last; do :; done
echo "$last" >> "$STUB_CURL_LOG"
case "$last" in
  */v4) printf '%s' "${STUB_HTTP_V4:-$STUB_HTTP}" ;;
  */) printf '%s' "${STUB_HTTP_ROOT:-$STUB_HTTP}" ;;
  *) printf '%s' "$STUB_HTTP" ;;
esac
'''


def _archive() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
        data = b'\x89PNG stand-in'
        info = tarfile.TarInfo('private-media/companies/1/storefront/a.png')
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class _Scripts(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.dest = self.work / 'backups'
        self.log = self.work / 'calls.log'
        self.log.write_text('')
        (self.work / 'stub.sh').write_text(STUB)
        (self.work / 'archive.tar.gz').write_bytes(_archive())
        # Plays curl: answers by the URL it is asked (its last argument) and notes it in $STUB_CURL_LOG.
        # `$STUB_HTTP` answers everything; `$STUB_HTTP_ROOT` (the home page) and `$STUB_HTTP_V4` (`/v4`)
        # override it. An answer is what `-w '%{http_code} %{redirect_url}'` prints.
        (self.work / 'curl.sh').write_text(CURL_STUB)
        self.curl_log = self.work / 'curl.log'
        self.curl_log.write_text('')

    def run_script(self, script, *args, files='ok', stdin='', **extra):
        env = {
            'PATH': os.environ['PATH'],
            'COMPOSE': f"sh {self.work / 'stub.sh'}",
            'BACKUP_DIR': str(self.dest),
            'STUB_LOG': str(self.log),
            'STUB_FILES': files,
            'STUB_ARCHIVE': str(self.work / 'archive.tar.gz'),
            # healthcheck.sh: the site is asked through this instead of curl.
            'HEALTH_CURL': f"sh {self.work / 'curl.sh'}",
            'SITE_DOMAIN': 'tienda.example',
            'STUB_HTTP': '200',
            'STUB_CURL_LOG': str(self.curl_log),
            # The disk of the machine running the tests is not what these tests are about: a developer's full disk
            # must not fail «everything is up». The disk check itself is pinned by its own test below.
            'DISK_MAX_PERCENT': '101',
            # SEC-OPEN-02: a developer's own deploy/offsite.env must not change what these tests see.
            'OFFSITE_ENV': str(self.work / 'offsite.env'),
        }
        env.update(extra)
        return subprocess.run(
            ['sh', str(script), *args], cwd=ROOT, env=env, input=stdin,
            capture_output=True, text=True, timeout=60,
        )

    def kept(self, pattern):
        return sorted(p.name for p in self.dest.glob(pattern)) if self.dest.exists() else []

    def calls(self):
        return self.log.read_text()


@skipUnless(BACKUP.exists(), 'deploy/ is not part of this checkout')
class DeployScriptsTest(_Scripts):
    # -- backup ---------------------------------------------------------------

    def test_a_complete_backup_keeps_both_files_and_says_when(self):
        result = self.run_script(BACKUP)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.kept('db-*.sql.gz')), 1)
        self.assertEqual(len(self.kept('evidence-*.tar.gz')), 1)
        with tarfile.open(self.dest / self.kept('evidence-*.tar.gz')[0]) as tar:
            self.assertEqual(tar.getnames(), ['private-media/companies/1/storefront/a.png'])
        # What a monitor reads to know the last good backup: its time, nothing else.
        marker = self.dest / 'LAST_OK'
        self.assertTrue(marker.exists(), 'a successful backup must leave backups/LAST_OK')
        self.assertRegex(marker.read_text().strip(), r'^\d{8}-\d{6}$')

    def test_a_dump_with_a_longer_trailer_is_still_a_complete_dump(self):
        """
        pg_dump ends with its "dump complete" mark and then some lines of its
        own; how many depends on the version. Looking only at the very last ones
        would throw away every good dump the day a version adds one.
        """
        result = self.run_script(BACKUP, STUB_TRAILER='12')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.kept('db-*.sql.gz')), 1)

    def test_an_archive_of_files_that_was_cut_short_is_not_kept(self):
        result = self.run_script(BACKUP, files='cut')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.kept('evidence-*.tar.gz'), [], 'a truncated archive was left looking like a backup')
        self.assertFalse((self.dest / 'LAST_OK').exists())
        self.assertIn('ERROR', result.stderr)

    def test_an_archive_that_is_not_one_is_not_kept_either(self):
        result = self.run_script(BACKUP, files='garbage')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.kept('evidence-*.tar.gz'), [])
        self.assertFalse((self.dest / 'LAST_OK').exists())

    def test_a_failed_backup_does_not_erase_the_time_of_the_last_good_one(self):
        self.assertEqual(self.run_script(BACKUP).returncode, 0)
        first = (self.dest / 'LAST_OK').read_text()
        self.assertNotEqual(self.run_script(BACKUP, files='cut').returncode, 0)
        self.assertEqual((self.dest / 'LAST_OK').read_text(), first)

    # -- SEC-INFRA-01: permissions and leftovers --------------------------------

    def test_a_backup_folder_it_creates_is_private_and_so_are_its_files(self):
        result = self.run_script(BACKUP)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o700)
        for name in (*self.kept('db-*.sql.gz'), *self.kept('evidence-*.tar.gz'), 'LAST_OK'):
            self.assertEqual((self.dest / name).stat().st_mode & 0o777, 0o600, name)

    def test_a_backup_stopped_half_way_leaves_no_partial_file(self):
        result = self.run_script(BACKUP, files='term')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.kept('.*.partial'), [], 'a stopped backup left its temporary file behind')
        self.assertEqual(self.kept('evidence-*.tar.gz'), [])
        self.assertFalse((self.dest / 'LAST_OK').exists())

    def test_old_partial_files_are_swept_and_recent_ones_are_left_alone(self):
        self.dest.mkdir()
        old = self.dest / '.db-20200101-000000.sql.gz.partial'
        recent = self.dest / '.evidence-20200101-000001.tar.gz.partial'
        for path in (old, recent):
            path.write_bytes(b'x')
        two_days_ago = old.stat().st_mtime - 48 * 3600
        os.utime(old, (two_days_ago, two_days_ago))
        result = self.run_script(BACKUP)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(old.exists(), 'a partial file older than a day was kept')
        # Another backup may be writing it right now.
        self.assertTrue(recent.exists())

    # -- restore --------------------------------------------------------------

    def _dump(self):
        path = self.work / 'db-20260101-000000.sql.gz'
        path.write_bytes(gzip.compress(b'-- PostgreSQL database dump complete\n'))
        return path

    def test_a_restore_that_names_a_missing_archive_touches_nothing(self):
        """
        The archive used to be looked for AFTER the database had been dropped and
        replaced: a mistyped second argument left the shop stopped, with the old
        data gone and the files not restored.
        """
        result = self.run_script(RESTORE, str(self._dump()), str(self.work / 'no-existe.tar.gz'), stdin='RESTAURAR\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), '', 'the restore started before checking its inputs')

    def test_a_restore_that_names_a_damaged_archive_touches_nothing(self):
        damaged = self.work / 'evidence-x.tar.gz'
        damaged.write_bytes(b'not gzip')
        result = self.run_script(RESTORE, str(self._dump()), str(damaged), stdin='RESTAURAR\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), '')

    def test_a_restore_without_the_word_changes_nothing(self):
        result = self.run_script(RESTORE, str(self._dump()), str(self.work / 'archive.tar.gz'), stdin='si\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), '')

    def test_a_confirmed_restore_backs_up_first_then_replaces_database_and_files(self):
        result = self.run_script(RESTORE, str(self._dump()), str(self.work / 'archive.tar.gz'), stdin='RESTAURAR\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        order = [calls.index(marker) for marker in ('pg_dump', 'stop caddy frontend backend', 'DROP DATABASE', 'tar -xzf', 'up -d')]
        self.assertEqual(order, sorted(order), calls)


@skipUnless(BACKUP.exists(), 'deploy/ is not part of this checkout')
class HealthCheckTest(_Scripts):
    """
    `deploy/healthcheck.sh`: one pass over what can go wrong without anybody
    noticing. It prints one line per check and exits non-zero when any needs a
    person, so a scheduler can send what it prints.
    """

    def healthy(self, **extra):
        self.assertEqual(self.run_script(BACKUP).returncode, 0)
        return self.run_script(HEALTH, **extra)

    def test_everything_up_and_a_backup_from_today_is_all_right(self):
        result = self.healthy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('ATENCIÓN', result.stdout)
        for line in ('contenedor backend', 'contenedor caddy', 'https://tienda.example/api/categories',
                     'base de datos', 'pagos', 'copia de seguridad', 'disco'):
            self.assertIn(line, result.stdout)

    def test_a_disk_over_the_threshold_is_reported(self):
        result = self.healthy(DISK_MAX_PERCENT='0')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN disco', result.stdout)

    def test_a_container_that_is_not_healthy_is_reported(self):
        result = self.healthy(STUB_BACKEND='unhealthy')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN contenedor backend', result.stdout)

    def test_a_site_that_does_not_answer_200_is_reported(self):
        result = self.healthy(STUB_HTTP='502')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN https://tienda.example/ responde 502', result.stdout)

    # -- P2 · F5a: a shop in the V4 design answers its home page with 307 → /v4 -------------------------

    def test_the_home_page_redirecting_to_v4_is_followed_once_and_is_all_right(self):
        for location in ('https://tienda.example/v4', '/v4'):
            with self.subTest(location=location):
                self.curl_log.write_text('')
                # The disk of the machine running the tests is not what this test is about.
                result = self.healthy(STUB_HTTP_ROOT=f'307 {location}', DISK_MAX_PERCENT='101')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn('ATENCIÓN', result.stdout)
                self.assertIn('OK    https://tienda.example/ → https://tienda.example/v4', result.stdout)
                self.assertEqual(self.curl_log.read_text().splitlines().count('https://tienda.example/v4'), 1)

    def test_a_v4_page_that_does_not_answer_200_is_reported(self):
        result = self.healthy(STUB_HTTP_ROOT='307 https://tienda.example/v4', STUB_HTTP_V4='502')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN https://tienda.example/v4 responde 502', result.stdout)

    def test_a_home_page_redirecting_anywhere_else_is_reported(self):
        for answer in ('307 https://otra.example/v4', '307 https://tienda.example/v4/x',
                       '307 https://tienda.example/', '302 https://tienda.example/v4',
                       '308 https://tienda.example/v4', '301 /v4'):
            with self.subTest(answer=answer):
                self.curl_log.write_text('')
                result = self.healthy(STUB_HTTP_ROOT=answer)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(f'ATENCIÓN https://tienda.example/ responde {answer.split()[0]}', result.stdout)
                self.assertNotIn('/v4\n', self.curl_log.read_text().replace('https://tienda.example/v4\n', ''))

    def test_every_other_path_must_still_answer_200(self):
        result = self.healthy(STUB_HTTP='307 https://tienda.example/v4', STUB_HTTP_ROOT='200')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN https://tienda.example/api/categories responde 307', result.stdout)

    def test_a_database_that_does_not_answer_is_reported(self):
        result = self.healthy(STUB_DB='1')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN la base de datos no responde', result.stdout)

    def test_what_the_application_reports_is_passed_on(self):
        result = self.healthy(STUB_OPS='ATENCIÓN pagos: 1 pago sin respuesta de la pasarela', STUB_OPS_RC='1')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN pagos: 1 pago sin respuesta de la pasarela', result.stdout)

    def test_an_application_that_cannot_be_asked_is_reported(self):
        result = self.healthy(STUB_OPS='Traceback (most recent call last):', STUB_OPS_RC='1')
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN la aplicación no pudo informar de su estado', result.stdout)

    def test_the_domain_is_read_from_the_environment_file_whatever_its_quotes(self):
        env_file = self.work / 'env.production'
        for line in ('SITE_DOMAIN="tienda.example"', "SITE_DOMAIN='tienda.example'", 'SITE_DOMAIN=tienda.example\r'):
            env_file.write_text(f'POSTGRES_USER=x\n{line}\n')
            result = self.healthy(SITE_DOMAIN='', ENV_FILE=str(env_file))
            self.assertIn('OK    https://tienda.example/api/categories', result.stdout, line)

    def test_no_backup_at_all_is_reported(self):
        result = self.run_script(HEALTH)
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN copia de seguridad: no hay ninguna copia completa', result.stdout)

    def test_a_backup_that_stopped_happening_is_reported(self):
        self.assertEqual(self.run_script(BACKUP).returncode, 0)
        marker = self.dest / 'LAST_OK'
        two_days_ago = marker.stat().st_mtime - 48 * 3600
        os.utime(marker, (two_days_ago, two_days_ago))
        result = self.run_script(HEALTH)
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN copia de seguridad: la última copia completa tiene más de 26 horas', result.stdout)

    # -- SALES-QUOTE-01: the hourly `expire_sales_quotes` pass, watched once its crontab line writes its log ------

    def quote_log(self, text, *, minutes_ago=0):
        self.dest.mkdir(parents=True, exist_ok=True)
        log = self.dest / 'expire_sales_quotes.log'
        log.write_text(text)
        if minutes_ago:
            then = log.stat().st_mtime - minutes_ago * 60
            os.utime(log, (then, then))
        return log

    def test_the_quote_pass_is_not_watched_until_its_log_exists(self):
        result = self.healthy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('cotizaciones', result.stdout)

    def test_a_recent_successful_quote_pass_is_all_right(self):
        self.assertEqual(self.run_script(BACKUP).returncode, 0)
        self.quote_log('Cotizaciones vencidas: 2\nCotizaciones vencidas: 0\n', minutes_ago=50)
        result = self.run_script(HEALTH)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('OK    cotizaciones vencidas: pasada horaria al día (Cotizaciones vencidas: 0)', result.stdout)

    def test_a_quote_pass_that_stopped_is_reported(self):
        self.assertEqual(self.run_script(BACKUP).returncode, 0)
        self.quote_log('Cotizaciones vencidas: 0\n', minutes_ago=180)
        result = self.run_script(HEALTH)
        self.assertEqual(result.returncode, 1)
        self.assertIn('ATENCIÓN cotizaciones vencidas: ninguna pasada en más de 120 minutos', result.stdout)

    def test_a_quote_pass_that_failed_is_reported_even_after_earlier_successes(self):
        failures = (
            'Traceback (most recent call last):\n  File "manage.py"\ndjango.db.utils.OperationalError: x\n',
            'CommandError: Empresa no encontrada.\n',
            'service "backend" is not running\n',
        )
        for failure in failures:
            with self.subTest(failure=failure):
                self.assertEqual(self.run_script(BACKUP).returncode, 0)
                self.quote_log('Cotizaciones vencidas: 3\n' + failure)
                result = self.run_script(HEALTH)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn('ATENCIÓN cotizaciones vencidas: la última pasada falló', result.stdout)
        with self.subTest(failure='an empty log'):
            self.quote_log('')
            result = self.run_script(HEALTH)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn('ATENCIÓN cotizaciones vencidas: la última pasada falló', result.stdout)


@skipUnless(COMPOSE_FILE.exists(), 'docker-compose.prod.yml is not part of this checkout')
class ComposeFileTest(SimpleTestCase):
    def test_no_container_can_fill_the_disk_with_its_own_log(self):
        """
        LOG-ROTATION. Docker keeps what a container prints in one file that
        grows without limit. The backend prints a line per request and one per
        health check: left alone, the log is what fills the disk, and a full
        disk is a database that stops.
        """
        import re

        text = COMPOSE_FILE.read_text(encoding='utf-8')
        anchor = re.search(r'x-logging: &([\w-]+)\n((?:  .*\n)+)', text)
        self.assertIsNotNone(anchor, 'the compose file declares no shared log settings')
        self.assertRegex(anchor.group(2), r'max-size: "\d+m"')
        self.assertRegex(anchor.group(2), r'max-file: "\d+"')
        services = re.search(r'\nservices:\n(.*?)\nvolumes:\n', text, re.S).group(1)
        names = re.findall(r'(?m)^  (\w+):\n', services)
        self.assertEqual(sorted(names), ['backend', 'caddy', 'frontend', 'postgres'])
        self.assertEqual(services.count(f'logging: *{anchor.group(1)}'), len(names))


@skipUnless(FRONTEND_DOCKERFILE.exists(), 'frontend/Dockerfile.prod is not part of this checkout')
class FrontendRuntimeImageTest(SimpleTestCase):
    """
    FE-RUNTIME-PRUNE-01. The frontend image is built in one stage and served
    from another. The build needs the devDependencies (TypeScript, Tailwind,
    ESLint, Jest, Playwright...); `next start` needs only `dependencies`. A
    `node_modules` copied as the build left it ships every dev-only package,
    and every advisory against them, into production.
    """

    def _stages(self):
        import re

        text = FRONTEND_DOCKERFILE.read_text(encoding='utf-8')
        # Comments say what the file does; only instructions count here, each
        # one on a single line however many it spans in the file.
        lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
        lines = re.sub(r'\\\n\s*', ' ', '\n'.join(lines)).splitlines()
        stages, current = [], None
        for line in lines:
            match = re.match(r'FROM\s+\S+(?:\s+AS\s+(\S+))?\s*$', line, re.I)
            if match:
                current = {'name': match.group(1), 'lines': []}
                stages.append(current)
            elif current is not None:
                current['lines'].append(line)
        return stages

    def test_the_runtime_stage_copies_node_modules_without_dev_dependencies(self):
        import re

        stages = self._stages()
        self.assertGreaterEqual(len(stages), 2, 'the production image is no longer built in stages')
        runtime = stages[-1]
        copies = [line for line in runtime['lines']
                  if line.startswith('COPY') and re.search(r'\bnode_modules\b', line)]
        self.assertEqual(len(copies), 1, f'the runtime stage should copy node_modules exactly once: {copies}')
        source = re.search(r'--from=(\S+)', copies[0])
        self.assertIsNotNone(source, 'node_modules must come from an earlier stage')
        named = {stage['name']: stage for stage in stages[:-1] if stage['name']}
        self.assertIn(source.group(1), named)
        steps = [line for line in named[source.group(1)]['lines'] if line.startswith('RUN')]

        def last(pattern):
            found = [i for i, line in enumerate(steps) if re.search(pattern, line)]
            return found[-1] if found else -1

        omit_dev = last(r'npm (?:ci|prune|install)\b.*--omit[= ]dev')
        self.assertGreaterEqual(
            omit_dev, 0,
            f'stage {source.group(1)!r} never drops the devDependencies before its node_modules is shipped',
        )
        # Whatever the stage does after dropping them must not bring them back.
        self.assertLess(last(r'npm (?:ci|install)\b(?!.*--omit[= ]dev)'), omit_dev)
        self.assertLess(last(r'npm run build'), omit_dev, 'the build needs the devDependencies: drop them after it')
        # npm keeps `@playwright/test` (dev for us, an optional peer of Next):
        # the stage removes it by hand and then refuses to go on if any
        # devDependency of package.json is still there.
        self.assertIn('rm -rf node_modules/@playwright node_modules/playwright node_modules/playwright-core', steps[omit_dev])
        self.assertGreaterEqual(last(r'devDependencies.*process\.exit\(1\)'), omit_dev)
        # The image's npm may be older than the one that wrote the lockfile; a
        # prune that saves rewrites it, and the runtime stage ships that copy.
        self.assertRegex(steps[omit_dev], r'npm prune\b.*--no-save')
        # Nor may the runtime stage install anything of its own afterwards.
        installs = [line for line in runtime['lines']
                    if line.startswith('RUN') and re.search(r'npm (?:ci|install|i)\b', line)
                    and not re.search(r'--omit[= ]dev', line)]
        self.assertEqual(installs, [], 'the runtime stage installs packages, devDependencies included')

    def test_the_runtime_stage_still_starts_next_from_its_own_node_modules(self):
        runtime = self._stages()[-1]
        self.assertIn('CMD ["node_modules/.bin/next", "start", "-p", "3000"]', runtime['lines'])
        self.assertIn('USER node', runtime['lines'])


@skipUnless(BACKUP.exists(), 'deploy/ is not part of this checkout')
class CrontabExampleTest(SimpleTestCase):
    def test_every_job_can_write_its_log_on_a_server_that_never_ran_a_backup(self):
        """
        The shell opens a job's log before it runs the job. On a new server
        `backups/` does not exist until the first backup: every job failed on
        its redirect, the health check that would have said so included.
        """
        lines = [line for line in (ROOT / 'deploy' / 'crontab.example').read_text(encoding='utf-8').splitlines()
                 if line and not line.startswith('#') and 'cd $REPO' in line]
        # backup, sessions, images, WhatsApp, conversions, payments, device holds (DC2),
        # supplier offers (DC3), fixed-payment periods (FIN-B1), finance pass + reminders (FIN-REMIND-01),
        # expired receipt drafts (INV-DRAFT-01), expired sales quotes (SALES-QUOTE-01), health
        self.assertEqual(len(lines), 13)
        self.assertTrue(any('expire_sales_quotes' in line for line in lines))
        self.assertTrue(any('purge_receipt_drafts' in line for line in lines))
        self.assertTrue(any('expire_supplier_offers' in line for line in lines))
        self.assertTrue(any('generate_finance_obligations' in line for line in lines))
        self.assertTrue(any('run_finance_schedule' in line for line in lines))
        for line in lines:
            self.assertIn('cd $REPO && mkdir -p backups && ', line)
            self.assertNotIn('%', line, 'cron reads % as a newline')

    def _all_job_lines(self):
        """Installed and prepared lines alike: a prepared one is installed by removing its `# `."""
        import re

        text = (ROOT / 'deploy' / 'crontab.example').read_text(encoding='utf-8')
        return [re.sub(r'^# ', '', line) for line in text.splitlines() if 'cd $REPO' in line]

    def test_no_job_keeps_its_lock_in_a_folder_every_user_can_write(self):
        """
        SEC-INFRA-01. `/tmp` is everybody's: another user could create the lock
        file first and the job would never run. Locks live in backups/.locks,
        and every line that takes one creates that folder first.
        """
        locking = [line for line in self._all_job_lines() if 'flock' in line]
        self.assertGreaterEqual(len(locking), 3)
        for line in locking:
            self.assertNotIn('/tmp/', line)
            self.assertRegex(line, r'flock -n (?:-E 75 )?\$REPO/backups/\.locks/bds-[\w-]+\.lock ')
            self.assertLess(line.index('mkdir -p backups/.locks'), line.index('flock'))


@skipUnless(BACKUP.exists(), 'deploy/ is not part of this checkout')
class LogrotateExampleTest(SimpleTestCase):
    """SEC-INFRA-01. deploy/logrotate.blackdogstore: an example the owner installs on the server."""

    #: Logs whose LAST LINE something reads (deploy/healthcheck.sh, or an alert line of the crontab).
    #: `copytruncate` empties them, and the alert would read an empty «last pass» as a failure.
    WATCHED = {'expire_sales_quotes.log', 'send_fiscal_copies.log', 'fiscal_daily_summary.log',
               'reconcile_payments.log'}

    def setUp(self):
        import re

        self.text = (ROOT / 'deploy' / 'logrotate.blackdogstore').read_text(encoding='utf-8')
        self.rotated = set(re.findall(r'(?m)^/ruta/al/repositorio/backups/([\w.-]+\.log)$', self.text))
        body = re.search(r'(?ms)^\{\n(.*?)^\}', self.text)
        self.assertIsNotNone(body, 'the file declares no block')
        self.directives = {line.strip() for line in body.group(1).splitlines()
                           if line.strip() and not line.strip().startswith('#')}

    def test_it_rotates_weekly_keeps_eight_and_compresses(self):
        self.assertEqual(self.directives, {
            'weekly', 'rotate 8', 'compress', 'delaycompress', 'missingok', 'notifempty',
            'copytruncate', 'create 0600',
        })

    def test_every_log_a_job_writes_is_rotated_unless_something_reads_its_last_line(self):
        import re

        text = (ROOT / 'deploy' / 'crontab.example').read_text(encoding='utf-8')
        written = set(re.findall(r'>> backups/([\w.-]+\.log)', text))
        self.assertTrue(self.WATCHED <= written | {'reconcile_payments.log'})
        self.assertEqual(self.rotated & self.WATCHED, set(), 'a watched log would be emptied by the rotation')
        self.assertEqual(written - self.WATCHED - self.rotated, set(), 'a job log is never rotated')
