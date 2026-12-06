"""
FISCAL-SUMMARY-OPS — the Resumen Diario de Boletas for operators. Runbook: docs/runbook-resumen-diario.md.

    python manage.py fiscal_daily_summary --company <slug> [--date YYYY-MM-DD]            # plan (default)
    python manage.py fiscal_daily_summary --company <slug> --date D --apply --actor <user> [--poll 6 --interval 10]
    python manage.py fiscal_daily_summary --company <slug> --status <summary id> --actor <user>

`--plan` writes nothing and never talks to SUNAT. `--apply` generates and signs ONE summary for the date (or picks
up the one signed and never claimed for sending, or proven not transmitted), sends it and polls its ticket a bounded
number of times.
`--status` polls a summary that already has a ticket. Both call the SAME service functions as the API views, with
the same audit entries, on behalf of `--actor` (an active user with `sales.fiscal.issue`, or a platform admin).

In production `--apply` needs `FISCAL_SUMMARY_ACK=resumen-diario-<slug>-<date>`, exactly; without it nothing is
written. An uncertain summary (SUBMISSION_UNKNOWN) of the company blocks `--apply` (rc 4) and is never resent.
A send claim (`submitting_since`) inside the 30-minute window is a send in progress from the panel: `--apply` and
`--status` answer rc 1, «espere», and write nothing. Older than the window it is an INTERRUPTED send — the process
died after claiming it, maybe after it left: rc 4, never resumed. The service turns such a stale claim into
SUBMISSION_UNKNOWN on the next send or poll, so the API and the panel never resend it either.

Exit codes: 0 done/accepted (or plan), 2 rejected, 3 still pending (also: an RC of the date still waits for its
CDR), 4 uncertain (stop and reconcile), 1 refused/usage, 75 busy (another summary run of the company — this one
or the scheduled `fiscal_daily_summary_auto` — holds its lock; nothing was done). The last line is `SUMMARY_DONE rc=… company=… date=…
summary=… status=… boletas=…`, also after an unexpected error (`status=error`: rc 4 if a send was attempted in
this run, else rc 1).
Never prints XML, credentials or a customer's document number.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from store import fiscal_config
from store.fiscal_preflight import RECEIPT_DEADLINE_DAYS
from store.fiscal_services import FiscalError
from store.fiscal_summary_services import (
    CLAIM_IN_PROGRESS, CLAIM_INTERRUPTED, MAX_SUMMARY_LINES, STALE_SUBMISSION_MINUTES, FiscalSummaryInProgress,
    FiscalSummaryInterrupted, FiscalSummaryRunBusy, _issuer_ruc, claim_state, summary_run_lock,
    generate_and_sign_daily_summaries,
    poll_daily_summary, select_eligible_boletas, submit_daily_summary,
)
from store.models import (
    AdminAuditLog, Company, FiscalDailySummary, FiscalDocument, FiscalDocumentStatus, FiscalDocumentType,
    FiscalEnvironment, FiscalSummaryStatus,
)
from store.tenancy import has_capability

logger = logging.getLogger(__name__)

CAP_FISCAL_ISSUE = 'sales.fiscal.issue'
ACK_VARIABLE = 'FISCAL_SUMMARY_ACK'
LIMA = ZoneInfo('America/Lima')

RC_DONE, RC_REFUSED, RC_REJECTED, RC_PENDING, RC_UNCERTAIN = 0, 1, 2, 3, 4
#: Another run (scheduled or manual) holds the company's lock; the same code `flock -n -E 75` gives.
RC_BUSY = 75

#: Boletas of the date that are NOT signed: a summary would leave them out.
_UNSIGNED = (FiscalDocumentStatus.PENDING, FiscalDocumentStatus.GENERATED)
#: Summaries of the date that `--apply` sends again instead of generating: signed and never sent, or proven NOT
#: transmitted — and in both cases WITHOUT a send claim (`submitting_since`). A claim that was never finalized
#: means the process died mid-send, perhaps after it left: that is uncertain (`_interrupted`), never resumed.
#: SUBMISSION_UNKNOWN is not here either: it is never resent.
_RESUMABLE = (FiscalSummaryStatus.SIGNED, FiscalSummaryStatus.SUBMISSION_ERROR)
#: Poll answers that keep a summary pending: ask again later.
_KEEP_POLLING = ('processing', 'transport_error', 'no_cdr')
#: Poll answers a person has to read: stop asking, do not resend.
_STOP_UNCERTAIN = ('unknown_response', 'cdr_inconclusive', 'cdr_unreadable', 'cdr_mismatch')
_AUDIT_VIA = 'fiscal_daily_summary'


def ack_for(company, reference_date: date) -> str:
    return f'resumen-diario-{company.slug}-{reference_date.isoformat()}'


def mask_document(doc_type: str, number: str) -> str:
    """A customer's document as `***12`: never the number. Anonymous (`0`/`-`/empty) is `-`."""
    number = (number or '').strip()
    if (doc_type or '') in ('', '0', '-') or number in ('', '0', '-'):
        return '-'
    return f'***{number[-2:]}' if len(number) > 4 else '***'


def is_resumable(summary) -> bool:
    """
    Signed (or proven not transmitted) and never claimed: a summary run may send it. NOT a boleta's baja
    (condition 3, FISCAL-ANNUL-01 PR-5): only its annulment request sends it, after re-checking the void's conditions
    under the boleta's lock — a summary run never would.
    """
    from store.fiscal_summary_services import is_void_summary

    return summary.status in _RESUMABLE and summary.submitting_since is None and not is_void_summary(summary)


def is_interrupted(summary) -> bool:
    """A send claim older than the window that never finalized: the attempt died, perhaps after it left."""
    return summary.status in _RESUMABLE and claim_state(summary) == CLAIM_INTERRUPTED


def is_in_progress(summary) -> bool:
    """A send claim inside the window: somebody (the panel) is sending it right now."""
    return summary.status in _RESUMABLE and claim_state(summary) == CLAIM_IN_PROGRESS


IN_PROGRESS_MESSAGE = 'envío en curso desde el panel, espere y vuelva a consultar'


def rc_for_status(status: str) -> int:
    if status in (FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION):
        return RC_DONE
    if status == FiscalSummaryStatus.REJECTED:
        return RC_REJECTED
    if status == FiscalSummaryStatus.SUBMISSION_UNKNOWN:
        return RC_UNCERTAIN
    if status == FiscalSummaryStatus.SUBMITTED:
        return RC_PENDING
    return RC_REFUSED


class _Stop(Exception):
    """Ends the run with `rc` after printing `message` (and the SUMMARY_DONE line)."""

    def __init__(self, rc: int, message: str):
        super().__init__(message)
        self.rc = rc


class Command(BaseCommand):
    help = ('Resumen Diario de Boletas para operadores. Por defecto sólo planifica (no escribe, no llama a SUNAT); '
            '--apply genera, firma, envía y consulta UN resumen; --status consulta uno enviado. '
            'Códigos de salida: 0 hecho/aceptado, 2 rechazado, 3 pendiente, 4 incierto, 1 negado/uso.')

    def create_parser(self, prog_name, subcommand, **kwargs):
        # argparse exits with 2 on a usage error, and 2 means «rejected» here: usage is 1.
        parser = super().create_parser(prog_name, subcommand, **kwargs)

        def error(message):
            if getattr(parser, 'called_from_command_line', False):
                parser.print_usage(sys.stderr)
                sys.stderr.write(f'error: {message}\n')
                sys.exit(RC_REFUSED)
            raise CommandError(f'Error: {message}', returncode=RC_REFUSED)

        parser.error = error
        return parser

    def add_arguments(self, parser):
        parser.add_argument('--company', help='El slug de la empresa (obligatorio).')
        parser.add_argument('--date', help='Fecha de emisión de las boletas, AAAA-MM-DD. Por defecto, ayer en Lima.')
        parser.add_argument('--plan', action='store_true', help='Sólo planificar (por defecto).')
        parser.add_argument('--apply', action='store_true', help='Generar, firmar, enviar y consultar UN resumen.')
        parser.add_argument('--status', help='Consultar el ticket del resumen con este id.')
        parser.add_argument('--actor', help='Usuario activo con sales.fiscal.issue (obligatorio con --apply/--status).')
        parser.add_argument('--poll', default='6', help='Cuántas veces consultar el ticket (por defecto 6).')
        parser.add_argument('--interval', default='10', help='Segundos entre consultas (por defecto 10).')

    # -- entry point -----------------------------------------------------------

    def handle(self, *args, **options):
        self._company_slug = options.get('company') or '-'
        self._date = None
        self._summary = None
        self._boletas = 0
        self._status = 'refused'
        self._send_attempted = False
        unexpected = None
        try:
            rc = self._run(options)
        except _Stop as stop:
            self._say(str(stop), error=stop.rc != RC_DONE)
            rc = stop.rc
        except BaseException as exc:  # noqa: BLE001 — SUMMARY_DONE is printed whatever happened
            # Only the type: the text of an arbitrary exception may carry data. If a send was attempted in
            # this run the summary may be at SUNAT: uncertain (4). Otherwise nothing left: refused (1).
            unexpected = exc
            rc = RC_UNCERTAIN if self._send_attempted else RC_REFUSED
            self._status = 'error'
            logger.error('fiscal_daily_summary terminó por un error inesperado (%s).', type(exc).__name__)
            self._say(f'Error inesperado ({type(exc).__name__}).'
                      + (' Pudo haberse transmitido: conciliar antes de repetir '
                         '(docs/runbook-resumen-diario.md).' if rc == RC_UNCERTAIN else ' No se envió nada.'),
                      error=True)
        self.stdout.write(
            f'SUMMARY_DONE rc={rc} company={self._company_slug} '
            f'date={self._date.isoformat() if self._date else "-"} '
            f'summary={self._summary.identifier if self._summary else "-"} '
            f'status={self._status} boletas={self._boletas}')
        if unexpected is not None:
            raise CommandError(f'Resumen diario: error inesperado ({type(unexpected).__name__}), código {rc}.',
                               returncode=rc) from None
        if rc != RC_DONE:
            raise CommandError(f'Resumen diario: código de salida {rc}.', returncode=rc)

    def _run(self, options) -> int:
        modes = [m for m in ('plan', 'apply') if options.get(m)] + (['status'] if options.get('status') else [])
        if len(modes) > 1:
            raise _Stop(RC_REFUSED, 'Indique un solo modo: --plan, --apply o --status.')
        mode = modes[0] if modes else 'plan'
        if not options.get('company'):
            raise _Stop(RC_REFUSED, 'Falta --company <slug>.')
        company = Company.objects.filter(slug=options['company']).first()
        if company is None:
            raise _Stop(RC_REFUSED, f'No existe la empresa «{options["company"]}».')
        polls, interval = self._bounds(options)

        if mode == 'status':
            if options.get('date'):
                raise _Stop(RC_REFUSED, '--status no lleva --date: la fecha es la del resumen.')
            actor = self._actor(company, options.get('actor'))
            with self._run_lock(company):
                return self._status_mode(company, actor, options['status'], polls, interval)

        self._date = self._reference_date(options.get('date'))
        environment = self._environment(company)
        if mode == 'plan':
            return self._plan(company, environment)
        actor = self._actor(company, options.get('actor'))
        with self._run_lock(company):
            return self._apply(company, actor, environment, polls, interval)

    @staticmethod
    @contextmanager
    def _run_lock(company):
        """The company's summary lock, shared with the scheduled run (FISCAL-SUMMARY-AUTO). Busy: rc 75."""
        try:
            with summary_run_lock(company):
                yield
        except FiscalSummaryRunBusy as exc:
            raise _Stop(RC_BUSY, str(exc)) from None

    # -- argument checks -------------------------------------------------------

    @staticmethod
    def _bounds(options):
        try:
            polls, interval = int(options['poll']), float(options['interval'])
        except (TypeError, ValueError):
            raise _Stop(RC_REFUSED, '--poll y --interval deben ser números.') from None
        if not 1 <= polls <= 60 or not 0 <= interval <= 300:
            raise _Stop(RC_REFUSED, '--poll va de 1 a 60 y --interval de 0 a 300 segundos.')
        return polls, interval

    @staticmethod
    def _reference_date(raw) -> date:
        if not raw:
            return datetime.now(LIMA).date() - timedelta(days=1)
        try:
            return date.fromisoformat(str(raw))
        except ValueError:
            raise _Stop(RC_REFUSED, 'La fecha debe ser AAAA-MM-DD.') from None

    @staticmethod
    def _environment(company) -> str:
        try:
            return fiscal_config.resolve_environment(company)
        except fiscal_config.FiscalConfigError as exc:
            raise _Stop(RC_REFUSED, f'No se puede decidir el ambiente fiscal: {exc}') from None

    @staticmethod
    def _actor(company, username):
        if not username:
            raise _Stop(RC_REFUSED, 'Falta --actor <usuario>: toda escritura fiscal queda a nombre de una persona.')
        user = get_user_model().objects.filter(username=username).first()
        if user is None or not user.is_active:
            raise _Stop(RC_REFUSED, f'El usuario «{username}» no existe o no está activo.')
        if not has_capability(user, company, CAP_FISCAL_ISSUE):
            raise _Stop(RC_REFUSED, f'El usuario «{username}» no tiene «{CAP_FISCAL_ISSUE}» en {company.slug}.')
        return user

    # -- plan ------------------------------------------------------------------

    def _plan(self, company, environment) -> int:
        reference_date = self._date
        eligible = select_eligible_boletas(company, reference_date, environment)
        unsigned = list(
            FiscalDocument.objects.filter(
                company=company, environment=environment, document_type=FiscalDocumentType.RECEIPT,
                status__in=_UNSIGNED, issued_at__date=reference_date)
            .defer('cdr_raw', 'cdr_zip').order_by('pk'))
        summaries = list(self._summaries_of_date(company, environment, reference_date))
        uncertain = list(self._uncertain(company, environment))
        deadline = reference_date + timedelta(days=RECEIPT_DEADLINE_DAYS)
        days_left = (deadline - datetime.now(LIMA).date()).days

        self._say(f'Empresa {company.slug} · fecha de las boletas {reference_date.isoformat()} · ambiente {environment}')
        self._say(f'Plazo: hasta el {deadline.isoformat()} ({RECEIPT_DEADLINE_DAYS} días calendario)'
                  + (f' · quedan {days_left} día(s)' if days_left >= 0 else ' · VENCIDO'))
        self._say(f'Boletas y notas de boleta firmadas sin resumen: {len(eligible)}')
        for document in eligible:
            self._say(f'  {document.document_id}  total {document.total} {document.currency}  '
                      f'cliente {mask_document(document.customer_doc_type, document.customer_doc_number)}')
        if len(eligible) > MAX_SUMMARY_LINES:
            self._say(f'AVISO: más de {MAX_SUMMARY_LINES} boletas: este comando envía un solo resumen; '
                      f'--apply se negará. Use el panel o la API.', error=True)
        if unsigned:
            self._say(f'¡ATENCIÓN! {len(unsigned)} boleta(s) SIN FIRMAR de esa fecha quedarían FUERA del resumen. '
                      f'Firmarlas es otra operación; este comando no las firma:', error=True)
            for document in unsigned:
                self._say(f'  {document.document_id}  ({document.get_status_display()})', error=True)
        self._say(f'Resúmenes de esa fecha: {len(summaries)}')
        for summary in summaries:
            self._say(f'  id {summary.pk}  {summary.identifier}  {summary.get_status_display()}  '
                      f'{summary.lines.count()} boleta(s)  ticket {"sí" if summary.ticket else "no"}'
                      + (f'  SUNAT {summary.sunat_response_code}' if summary.sunat_response_code else '')
                      + ('  ¡envío interrumpido: incierto, conciliar!' if is_interrupted(summary) else '')
                      + (f'  {IN_PROGRESS_MESSAGE}' if is_in_progress(summary) else ''))
        if uncertain:
            ids = ', '.join(f'{s.pk} ({s.identifier})' for s in uncertain)
            self._say(f'¡ATENCIÓN! Resumen(es) con envío INCIERTO en {environment}: {ids}. --apply se negará: '
                      f'conciliar antes, no se reenvía a ciegas.', error=True)
        interrupted = list(self._interrupted(company, environment))
        if interrupted:
            ids = ', '.join(f'{s.pk} ({s.identifier})' for s in interrupted)
            self._say(f'¡ATENCIÓN! Resumen(es) con envío interrumpido: incierto, conciliar: {ids}. Pudo salir hacia '
                      f'SUNAT; --apply se negará y no lo reenvía nunca.', error=True)
        in_progress = list(self._in_progress(company, environment))
        if in_progress:
            ids = ', '.join(f'{s.pk} ({s.identifier})' for s in in_progress)
            self._say(f'Resumen(es) con {IN_PROGRESS_MESSAGE}: {ids}. --apply esperará a que termine.')

        resumable = [s for s in summaries if is_resumable(s)]
        if resumable:
            self._say(f'--apply enviaría el resumen ya firmado {resumable[0].identifier} (id {resumable[0].pk}).')
        elif eligible:
            self._say(f'--apply generaría, firmaría y enviaría un resumen con {len(eligible)} boleta(s).')
        else:
            self._say('--apply no tendría nada que enviar.')
        if environment == FiscalEnvironment.PRODUCTION:
            self._say(f'PRODUCCIÓN: --apply exige {ACK_VARIABLE}={ack_for(company, reference_date)}')
        self._boletas = len(eligible)
        self._status = 'plan'
        return RC_DONE

    # -- apply -----------------------------------------------------------------

    def _apply(self, company, actor, environment, polls, interval) -> int:
        reference_date = self._date
        # 1. Production needs the exact acknowledgement. Nothing is written without it.
        if environment == FiscalEnvironment.PRODUCTION:
            expected = ack_for(company, reference_date)
            if os.environ.get(ACK_VARIABLE, '') != expected:
                raise _Stop(RC_REFUSED, f'SUNAT PRODUCCIÓN: falta la confirmación. Exporte '
                                        f'{ACK_VARIABLE}={expected} y repita. No se escribió nada.')
        # 2. An uncertain summary blocks everything: it may exist at SUNAT.
        uncertain = list(self._uncertain(company, environment))
        if uncertain:
            ids = ', '.join(f'{s.pk} ({s.identifier})' for s in uncertain)
            raise _Stop(RC_UNCERTAIN, f'Hay resumen(es) con envío INCIERTO: {ids}. Hay que conciliar antes, no se '
                                    f'reenvía a ciegas. Vea docs/runbook-resumen-diario.md. No se escribió nada.')
        interrupted = list(self._interrupted(company, environment))
        if interrupted:
            ids = ', '.join(f'{s.pk} ({s.identifier})' for s in interrupted)
            raise _Stop(RC_UNCERTAIN, f'Hay resumen(es) con envío interrumpido: {ids}. El proceso murió a mitad del '
                                      f'envío y pudo llegar a SUNAT: incierto, conciliar antes, no se reenvía a '
                                      f'ciegas. Vea docs/runbook-resumen-diario.md. No se escribió nada.')
        # 3. A send in progress (a claim inside the window) is somebody else's: wait for it.
        in_progress = list(self._in_progress(company, environment))
        if in_progress:
            ids = ', '.join(f'{s.pk} ({s.identifier})' for s in in_progress)
            raise _Stop(RC_REFUSED, f'Resumen(es) {ids}: {IN_PROGRESS_MESSAGE} (--status cuando termine). '
                                    f'No se escribió nada.')

        unsigned = FiscalDocument.objects.filter(
            company=company, environment=environment, document_type=FiscalDocumentType.RECEIPT,
            status__in=_UNSIGNED, issued_at__date=reference_date).count()
        if unsigned:
            self._say(f'¡ATENCIÓN! {unsigned} boleta(s) SIN FIRMAR de esa fecha quedan FUERA de este resumen.',
                      error=True)

        of_date = list(self._summaries_of_date(company, environment, reference_date))
        summary = next((s for s in of_date if is_resumable(s)), None)
        if summary is None:
            summary = self._generate(company, actor, environment)
            if summary is None:
                waiting = [s for s in of_date if s.status == FiscalSummaryStatus.SUBMITTED]
                if waiting:
                    self._summary, self._status = waiting[0], waiting[0].status
                    self._boletas = waiting[0].lines.count()
                    ids = ', '.join(f'--status {s.pk}' for s in waiting)
                    raise _Stop(RC_PENDING, f'Nada nuevo que enviar, pero {waiting[0].identifier} de esa fecha sigue '
                                            f'esperando su CDR. Consulte con {ids}.')
                self._status = 'nada'
                self._say(f'No hay boletas firmadas sin resumen del {reference_date.isoformat()}. Nada que enviar.')
                return RC_DONE
        else:
            self._say(f'Se retoma el resumen {summary.identifier} (id {summary.pk}, '
                      f'{summary.get_status_display()}).')
        self._summary = summary
        self._boletas = summary.lines.count()

        provider = self._provider(company, actor, summary)
        self._send_attempted = True
        try:
            summary = submit_daily_summary(summary, provider, actor=actor)
        except FiscalSummaryInProgress as exc:
            raise _Stop(RC_REFUSED, str(exc)) from None
        except FiscalSummaryInterrupted as exc:
            self._status = FiscalSummaryStatus.SUBMISSION_UNKNOWN
            raise _Stop(RC_UNCERTAIN, f'{exc} (docs/runbook-resumen-diario.md)') from None
        except FiscalError as exc:
            raise _Stop(RC_REFUSED, str(exc)) from None
        self._summary, self._status = summary, summary.status
        AdminAuditLog.log(
            actor=actor, action='fiscal_summary_submitted', target_type='fiscal_daily_summary',
            target_id=summary.pk, company=company,
            metadata={'identifier': summary.identifier, 'status': summary.status, 'ticket': summary.ticket,
                      'response_code': summary.sunat_response_code,
                      'safe_message': summary.sunat_response_message,
                      'reference_date': str(summary.reference_date),
                      'signed_xml_sha256': summary.signed_xml_sha256, 'via': _AUDIT_VIA})
        self._say(f'Envío de {summary.identifier}: {summary.get_status_display()}'
                  + (f' · ticket {summary.ticket}' if summary.ticket else ''))

        if summary.status == FiscalSummaryStatus.SUBMISSION_UNKNOWN:
            raise _Stop(RC_UNCERTAIN, f'El envío de {summary.identifier} quedó INCIERTO: no se reenvía. Conciliar '
                                      f'antes (docs/runbook-resumen-diario.md).')
        if summary.status == FiscalSummaryStatus.SUBMISSION_ERROR:
            raise _Stop(RC_REFUSED, f'{summary.identifier} NO se transmitió ({summary.sunat_response_message}). '
                                    f'Es seguro repetir --apply más tarde.')
        if summary.status != FiscalSummaryStatus.SUBMITTED:
            return self._finish(summary)
        return self._poll(company, actor, summary, provider, polls, interval)

    def _generate(self, company, actor, environment):
        """The view's POST: credentials BEFORE generating; generate and sign as one act; audit each RC."""
        eligible = len(select_eligible_boletas(company, self._date, environment))
        if eligible > MAX_SUMMARY_LINES:
            raise _Stop(RC_REFUSED, f'Más de {MAX_SUMMARY_LINES} boletas: este comando envía un solo resumen. '
                                    f'Use el panel o la API. No se escribió nada.')
        if not eligible:
            return None
        try:
            credentials = fiscal_config.resolve_credentials(company, signing=True)
        except fiscal_config.FiscalConfigError as exc:
            from store.fiscal_views import config_code

            self._audit_refusal(company, actor, 'fiscal_issue_refused', exc, reason=config_code(company, exc))
            raise _Stop(RC_REFUSED, f'No se puede firmar: {exc}') from None
        try:
            signed = generate_and_sign_daily_summaries(
                company, self._date, environment, key_pem=credentials['key_pem'], cert_pem=credentials['cert_pem'],
                credentials_environment=credentials.get('environment'))
        except fiscal_config.FiscalConfigError as exc:
            raise _Stop(RC_REFUSED, str(exc)) from None
        except FiscalError as exc:
            raise _Stop(RC_REFUSED, str(exc)) from None
        except Exception as exc:  # noqa: BLE001 — the signing undid everything; say so, without the text
            logger.error('La firma del resumen falló (%s); no se creó ningún RC.', type(exc).__name__)
            raise _Stop(RC_REFUSED, 'No se pudo firmar el resumen. No se creó ningún resumen y las boletas siguen '
                                    'disponibles.') from None
        for summary in signed:
            AdminAuditLog.log(
                actor=actor, action='fiscal_summary_generated', target_type='fiscal_daily_summary',
                target_id=summary.pk, company=company,
                metadata={'identifier': summary.identifier, 'lines': summary.lines.count(),
                          'reference_date': str(summary.reference_date), 'via': _AUDIT_VIA})
        self._say(f'Generado y firmado {signed[0].identifier} (id {signed[0].pk}) con '
                  f'{signed[0].lines.count()} boleta(s).')
        return signed[0]

    # -- status ----------------------------------------------------------------

    def _status_mode(self, company, actor, raw_id, polls, interval) -> int:
        try:
            pk = int(raw_id)
        except (TypeError, ValueError):
            raise _Stop(RC_REFUSED, '--status lleva el id numérico del resumen.') from None
        summary = FiscalDailySummary.objects.filter(company=company, pk=pk).defer('cdr_raw', 'cdr_zip').first()
        if summary is None:
            raise _Stop(RC_REFUSED, 'No se encontró el resumen en esa empresa.')
        self._summary, self._date = summary, summary.reference_date
        self._boletas, self._status = summary.lines.count(), summary.status
        if summary.status == FiscalSummaryStatus.SUBMISSION_UNKNOWN:
            raise _Stop(RC_UNCERTAIN, f'{summary.identifier} tiene un envío INCIERTO y no tiene ticket: no hay nada '
                                      f'que consultar ni se reenvía. Conciliar antes (docs/runbook-resumen-diario.md).')
        if is_in_progress(summary):
            raise _Stop(RC_REFUSED, f'{summary.identifier}: {IN_PROGRESS_MESSAGE}.')
        if is_interrupted(summary):
            raise _Stop(RC_UNCERTAIN, f'{summary.identifier}: envío interrumpido, sin ticket. Pudo llegar a SUNAT: '
                                      f'incierto, conciliar antes (docs/runbook-resumen-diario.md). No se reenvía.')
        if summary.status != FiscalSummaryStatus.SUBMITTED:
            if summary.status in (FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION,
                                  FiscalSummaryStatus.REJECTED):
                return self._finish(summary)
            raise _Stop(RC_REFUSED, f'{summary.identifier} está «{summary.get_status_display()}»: no tiene ticket '
                                    f'que consultar.')
        provider = self._provider(company, actor, summary)
        return self._poll(company, actor, summary, provider, polls, interval)

    # -- shared ----------------------------------------------------------------

    def _provider(self, company, actor, summary):
        """The views' `provider_or_refusal`: compared with the summary's RUC and environment, refusal audited."""
        try:
            issuer = _issuer_ruc(summary)
        except FiscalError:
            issuer = ''
        try:
            return fiscal_config.resolve_provider(company, issuer_tax_id=issuer or None,
                                                  environment=summary.environment)
        except fiscal_config.FiscalConfigError as exc:
            self._audit_refusal(company, actor, 'fiscal_submit_refused', exc, target_id=summary.pk)
            raise _Stop(RC_REFUSED, f'No se puede hablar con SUNAT: {exc}') from None

    def _poll(self, company, actor, summary, provider, polls, interval) -> int:
        for attempt in range(1, polls + 1):
            if interval:
                time.sleep(interval)
            try:
                outcome = poll_daily_summary(summary, provider, actor=actor)
            except FiscalSummaryInterrupted as exc:
                raise _Stop(RC_UNCERTAIN, str(exc)) from None
            except FiscalError as exc:
                raise _Stop(RC_REFUSED, str(exc)) from None
            summary = outcome.summary
            self._summary, self._status = summary, summary.status
            AdminAuditLog.log(
                actor=actor, action='fiscal_summary_polled', target_type='fiscal_daily_summary',
                target_id=summary.pk, company=company,
                metadata={'identifier': summary.identifier, 'poll_action': outcome.action,
                          'status': summary.status, 'response_code': outcome.sunat_code, 'via': _AUDIT_VIA})
            self._say(f'Consulta {attempt}/{polls}: {outcome.action}'
                      + (f' · código {outcome.sunat_code}' if outcome.sunat_code else '')
                      + (f' · {outcome.safe_message}' if outcome.safe_message else ''))
            if outcome.action in _STOP_UNCERTAIN:
                raise _Stop(RC_UNCERTAIN, f'SUNAT respondió algo que no es un veredicto para {summary.identifier}. '
                                          f'Queda abierto, con su ticket y sus boletas; no se reenvía. Revisar a '
                                          f'mano (docs/runbook-resumen-diario.md).')
            if outcome.action not in _KEEP_POLLING:
                return self._finish(summary)
        self._say(f'{summary.identifier} sigue en proceso tras {polls} consulta(s). Repita con --status {summary.pk}.')
        return RC_PENDING

    def _finish(self, summary) -> int:
        self._summary, self._status = summary, summary.status
        rc = rc_for_status(summary.status)
        message = f'{summary.identifier}: {summary.get_status_display()}'
        if summary.sunat_response_code:
            message += f' · SUNAT {summary.sunat_response_code} {summary.sunat_response_message}'.rstrip()
        if rc == RC_REJECTED:
            message += ' · sus boletas quedan libres para un resumen nuevo.'
        self._say(message, error=rc not in (RC_DONE, RC_PENDING))
        return rc

    @staticmethod
    def _summaries_of_date(company, environment, reference_date):
        return (FiscalDailySummary.objects.filter(company=company, environment=environment,
                                                  reference_date=reference_date)
                .defer('cdr_raw', 'cdr_zip').order_by('pk'))

    @staticmethod
    def _uncertain(company, environment):
        return (FiscalDailySummary.objects.filter(company=company, environment=environment,
                                                  status=FiscalSummaryStatus.SUBMISSION_UNKNOWN)
                .exclude(lines__condition_code='3')     # a boleta's baja is its request's: never blocks a run
                .defer('cdr_raw', 'cdr_zip').order_by('pk'))

    @staticmethod
    def _stale_limit():
        return timezone.now() - timedelta(minutes=STALE_SUBMISSION_MINUTES)

    @classmethod
    def _interrupted(cls, company, environment):
        """Claims older than the window that never finalized (the same rule as `claim_state`)."""
        return (FiscalDailySummary.objects.filter(company=company, environment=environment, status__in=_RESUMABLE,
                                                  ticket='', submitting_since__lt=cls._stale_limit())
                .exclude(lines__condition_code='3')     # a boleta's baja is its request's: never blocks a run
                .defer('cdr_raw', 'cdr_zip').order_by('pk'))

    @classmethod
    def _in_progress(cls, company, environment):
        """Claims inside the window: a send somebody else is making right now."""
        return (FiscalDailySummary.objects.filter(company=company, environment=environment, status__in=_RESUMABLE,
                                                  ticket='', submitting_since__gte=cls._stale_limit())
                .exclude(lines__condition_code='3')     # a boleta's baja is its request's: never blocks a run
                .defer('cdr_raw', 'cdr_zip').order_by('pk'))

    @staticmethod
    def _audit_refusal(company, actor, action, exc, target_id='', reason='issuing_unavailable'):
        """`fiscal_views.audit_refusal` without a request. The message of a FiscalConfigError carries no secret."""
        AdminAuditLog.log(
            actor=actor, action=action, target_type='fiscal_daily_summary' if target_id else 'fiscal',
            target_id=target_id, company=company,
            metadata={'reason': reason, 'endpoint': 'fiscal_summary', 'detail': str(exc)[:300],
                      'via': _AUDIT_VIA})

    def _say(self, message: str, *, error: bool = False):
        (self.stderr if error else self.stdout).write(message)
