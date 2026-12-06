"""
FISCAL-SUMMARY-AUTO — the Resumen Diario, unattended. Scheduled at 23:30 Lima (deploy/crontab.example, requires
«GO alta programador resumen diario prod-02»). Runbook: docs/runbook-resumen-diario.md.

    FISCAL_SUMMARY_AUTO_ACK=resumen-diario-automatico-<slug> python manage.py fiscal_daily_summary_auto \\
        [--sign-generated] [--company <slug>] [--include-beta] [--poll 6 --interval 10]

For every active company whose server-resolved environment is PRODUCTION (BETA too with `--include-beta`, for
rehearsals), under the company's advisory lock (shared with `fiscal_daily_summary`, so a manual and a scheduled run
never overlap):

  1. polls every summary already waiting at SUNAT (SUBMITTED);
  2. reports, and never resends, an uncertain summary (SUBMISSION_UNKNOWN) or an interrupted send (a stale claim),
     and leaves a send in progress from the panel (a fresh claim) alone: each blocks ONLY its own date;
  3. alerts for boletas past the 7-day deadline that were never informed — it does not send them;
  4. with `--sign-generated`, signs the paid boletas left GENERATED inside the deadline (the panel's «Firmar» service,
     audited, WITHOUT queueing the store's automatic ticket print), deciding under the order and document locks:
     a cancelled or refunded sale, or one without a payment date, is reported and not signed; without the flag it
     only reports them;
  5. for each date inside the deadline, oldest first: sends the summary already signed and never claimed (or proven
     not transmitted), then generates, signs and sends the eligible boletas (500-line split). Boletas that were in a
     REJECTED summary are not sent again by the machine: they need a person;
  6. polls what it sent a bounded number of times.

Production needs `FISCAL_SUMMARY_AUTO_ACK=resumen-diario-automatico-<slug>` (in the crontab line installed with the
GO); without it that company is refused and nothing is written. Audits carry no actor and
`via: fiscal_daily_summary_auto`, like the other scheduled jobs. Boletas are informed only by an accepted CDR — that
is the services' rule, not this command's.

Exit code (the worst of the run): 4 uncertain, 1 refused or needs review (missing ACK, configuration, not transmitted,
a boleta skipped by --sign-generated), 5 boletas past
the deadline, 2 rejected, 75 busy (another run holds the lock), 3 still pending at SUNAT, 0 all accepted or nothing to
do. The last line is always `SUMMARY_AUTO_DONE rc=… companies=… summaries=… accepted=… pending=… uncertain=…
rejected=… overdue=… signed=… skipped=…`. Never prints XML, credentials or a customer's document number.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from store import fiscal_config
from store.fiscal_preflight import RECEIPT_DEADLINE_DAYS, SUMMARY_REACHED_SUNAT
from store.fiscal_services import FiscalError, _locked_paid_order, sign_fiscal_document
from store.fiscal_summary_services import (
    KIND_NOTES, KINDS, FiscalSummaryInProgress, FiscalSummaryInterrupted, FiscalSummaryRunBusy, _issuer_ruc,
    generate_and_sign_daily_summaries, poll_daily_summary, select_eligible, submit_daily_summary, summary_kind,
    summary_run_lock,
)
from store.management.commands.fiscal_daily_summary import (
    LIMA, _KEEP_POLLING, _RESUMABLE, _STOP_UNCERTAIN, _UNSIGNED, is_in_progress, is_interrupted, is_resumable,
)
from store.models import (
    AdminAuditLog, Company, FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument, FiscalDocumentStatus,
    FiscalDocumentType, FiscalEnvironment, FiscalSummaryStatus, Order,
)

logger = logging.getLogger(__name__)

ACK_VARIABLE = 'FISCAL_SUMMARY_AUTO_ACK'
VIA = 'fiscal_daily_summary_auto'

RC_DONE, RC_REFUSED, RC_REJECTED, RC_PENDING, RC_UNCERTAIN, RC_OVERDUE, RC_BUSY = 0, 1, 2, 3, 4, 5, 75
#: Worst first: the exit code of the run is the first of these that happened. Uncertain leads: something may be at
#: SUNAT that we do not know about, and that is the story the exit code has to tell, even if a refusal also happened.
_SEVERITY = (RC_UNCERTAIN, RC_REFUSED, RC_OVERDUE, RC_REJECTED, RC_BUSY, RC_PENDING)
_CATEGORY_RC = {'pending': RC_PENDING, 'uncertain': RC_UNCERTAIN, 'rejected': RC_REJECTED}
#: Overdue boletas listed by id (never more: the count says the rest).
_LISTED = 20
#: How each kind of summary is named in the run's messages (PR-6).
_KIND_NOUN = {'boletas': 'las boletas', KIND_NOTES: 'las notas de boleta'}


def auto_ack_for(company) -> str:
    return f'resumen-diario-automatico-{company.slug}'


class Command(BaseCommand):
    help = ('Resumen diario programado (23:30 Lima): consulta lo pendiente, informa cada fecha dentro del plazo y '
            'avisa de lo incierto y de lo vencido. Producción exige FISCAL_SUMMARY_AUTO_ACK. Códigos: 0 bien, '
            '3 pendiente, 2 rechazado, 5 vencido, 4 incierto, 1 negado, 75 ocupado.')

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
        parser.add_argument('--company', help='Sólo esta empresa (slug). Sin él, todas las activas.')
        parser.add_argument('--include-beta', action='store_true',
                            help='También las empresas en BETA (ensayos). Sin él, sólo producción.')
        parser.add_argument('--sign-generated', action='store_true',
                            help='Firmar antes las boletas pagadas que quedaron generadas sin firmar.')
        parser.add_argument('--poll', default='6', help='Consultas de cada ticket enviado (por defecto 6).')
        parser.add_argument('--interval', default='10', help='Segundos entre consultas (por defecto 10).')

    # -- entry point -----------------------------------------------------------

    def handle(self, *args, **options):
        self.counts = dict(companies=0, summaries=0, accepted=0, pending=0, uncertain=0, rejected=0, overdue=0,
                           signed=0, skipped=0)
        self.codes = set()
        self.send_attempted = False
        unexpected = None
        try:
            self._run(options)
        except BaseException as exc:  # noqa: BLE001 — SUMMARY_AUTO_DONE is printed whatever happened
            unexpected = exc
            self.codes.add(RC_UNCERTAIN if self.send_attempted else RC_REFUSED)
            logger.error('fiscal_daily_summary_auto terminó por un error inesperado (%s).', type(exc).__name__)
            self._say(f'ATENCIÓN resumen diario: error inesperado ({type(exc).__name__}).'
                      + (' Pudo haberse transmitido algo: conciliar antes de repetir.' if self.send_attempted
                         else ' No se envió nada.'), error=True)
        rc = next((code for code in _SEVERITY if code in self.codes), RC_DONE)
        self.stdout.write('SUMMARY_AUTO_DONE rc={} {}'.format(
            rc, ' '.join(f'{key}={value}' for key, value in self.counts.items())))
        if unexpected is not None:
            raise CommandError(f'Resumen diario automático: error inesperado ({type(unexpected).__name__}), '
                               f'código {rc}.', returncode=rc) from None
        if rc != RC_DONE:
            raise CommandError(f'Resumen diario automático: código de salida {rc}.', returncode=rc)

    def _run(self, options):
        try:
            self.polls, self.interval = int(options['poll']), float(options['interval'])
        except (TypeError, ValueError):
            self._refuse('--poll y --interval deben ser números.')
            return
        if not 1 <= self.polls <= 60 or not 0 <= self.interval <= 300:
            self._refuse('--poll va de 1 a 60 y --interval de 0 a 300 segundos.')
            return
        companies = Company.objects.filter(is_active=True).order_by('pk')
        if options.get('company'):
            companies = companies.filter(slug=options['company'])
            if not companies.exists():
                self._refuse(f'No existe la empresa activa «{options["company"]}».')
                return
        for company in companies:
            environment = self._environment(company)
            if environment is None:
                continue
            if environment != FiscalEnvironment.PRODUCTION and not options['include_beta']:
                continue
            self.counts['companies'] += 1
            self._company(company, environment, sign_generated=options['sign_generated'])

    # -- one company -----------------------------------------------------------

    def _environment(self, company):
        try:
            return fiscal_config.resolve_environment(company)
        except fiscal_config.FiscalConfigError as exc:
            # Most companies simply do not issue. One that already issued in PRODUCTION and cannot resolve it now
            # is a problem somebody has to see: its boletas would silently stop being informed.
            if FiscalDocument.objects.filter(company=company, environment=FiscalEnvironment.PRODUCTION).exists():
                self._refuse(f'{company.slug}: no se puede decidir el ambiente fiscal ({exc}). No se informó nada.')
            return None

    def _company(self, company, environment, *, sign_generated):
        self._say(f'== {company.slug} · ambiente {environment}')
        if environment == FiscalEnvironment.PRODUCTION and os.environ.get(ACK_VARIABLE, '') != auto_ack_for(company):
            self._refuse(f'{company.slug}: SUNAT PRODUCCIÓN sin confirmación. La línea programada debe llevar '
                         f'{ACK_VARIABLE}={auto_ack_for(company)}. No se escribió nada.')
            return
        try:
            with summary_run_lock(company):
                _CompanyPass(self, company, environment, sign_generated=sign_generated).run()
        except FiscalSummaryRunBusy as exc:
            self.codes.add(RC_BUSY)
            self._say(f'{exc}', error=True)

    # -- shared ----------------------------------------------------------------

    def _refuse(self, message):
        self.codes.add(RC_REFUSED)
        self._say(f'ATENCIÓN resumen diario: {message}', error=True)

    def _say(self, message: str, *, error: bool = False):
        (self.stderr if error else self.stdout).write(message)


class _CompanyPass:
    """One company, under its lock. Every write goes through the same services as the API, audited without actor."""

    def __init__(self, command, company, environment, *, sign_generated):
        self.cmd, self.company, self.environment = command, company, environment
        self.sign_generated = sign_generated
        self.today = datetime.now(LIMA).date()
        self.first_day = self.today - timedelta(days=RECEIPT_DEADLINE_DAYS)
        self.final = {}  # summary pk → (category, summary)
        self.waiting = []  # summaries with a ticket still to poll
        self.blocked = {}  # (reference date, kind) → why. PR-6: boletas and their notes block apart.
        self._credentials = None

    def run(self):
        for summary in self._summaries(status=FiscalSummaryStatus.SUBMITTED):
            self._poll_once(summary)
        self._blocking_summaries()
        self._overdue()
        self._unsigned()
        for offset in range(RECEIPT_DEADLINE_DAYS, -1, -1):
            self._date(self.today - timedelta(days=offset))
        self._poll_waiting()
        self._tally()

    # -- what is already there -------------------------------------------------

    def _summaries(self, **filters):
        return (FiscalDailySummary.objects.filter(company=self.company, environment=self.environment, **filters)
                .defer('cdr_raw', 'cdr_zip').order_by('reference_date', 'pk'))

    def _blocking_summaries(self):
        # A boleta's baja (condition 3) belongs to its annulment request: it never blocks the day's summaries.
        for summary in self._summaries(status=FiscalSummaryStatus.SUBMISSION_UNKNOWN).exclude(lines__condition_code='3'):
            self._block(summary, 'uncertain', 'envío INCIERTO: conciliar antes, no se reenvía a ciegas')
        for summary in self._summaries(status__in=_RESUMABLE, submitting_since__isnull=False,
                                       ticket='').exclude(lines__condition_code='3'):
            if is_interrupted(summary):
                self._block(summary, 'uncertain', 'envío interrumpido: incierto, conciliar, no se reenvía')
            elif is_in_progress(summary):
                self._block(summary, 'pending', 'envío en curso desde el panel: se deja terminar')

    def _block(self, summary, category, why):
        kind = summary_kind(summary)
        self.final[summary.pk] = (category, summary)
        self.blocked.setdefault((summary.reference_date, kind), why)
        level = 'ATENCIÓN resumen diario: ' if category == 'uncertain' else ''
        self.cmd._say(f'{level}{summary.identifier} (id {summary.pk}, fecha {summary.reference_date}): {why}. '
                      f'{_KIND_NOUN[kind].capitalize()} de esa fecha quedan bloqueadas.', error=category == 'uncertain')

    def _overdue(self):
        reached = FiscalDailySummaryDocument.objects.filter(
            superseded=False, summary__status__in=SUMMARY_REACHED_SUNAT).values('document_id')
        # A boleta, or a boleta's note (PR-6: 07/08 series B, informed by the same summary within the same days).
        overdue = list(
            FiscalDocument.objects.filter(
                company=self.company, environment=self.environment,
                status__in=(*_UNSIGNED, FiscalDocumentStatus.SIGNED), issued_at__date__lt=self.first_day)
            .filter(Q(document_type=FiscalDocumentType.RECEIPT)
                    | Q(document_type__in=(FiscalDocumentType.CREDIT_NOTE, FiscalDocumentType.DEBIT_NOTE),
                        series__startswith='B'))
            .exclude(pk__in=reached).defer('cdr_raw', 'cdr_zip').order_by('issued_at', 'pk'))
        if not overdue:
            return
        self.cmd.counts['overdue'] += len(overdue)
        self.cmd.codes.add(RC_OVERDUE)
        ids = ', '.join(document.document_id for document in overdue[:_LISTED])
        more = f' y {len(overdue) - _LISTED} más' if len(overdue) > _LISTED else ''
        self.cmd._say(f'ATENCIÓN resumen diario: {len(overdue)} boleta(s) FUERA DE PLAZO ({RECEIPT_DEADLINE_DAYS} '
                      f'días) sin informar: {ids}{more}. No se envían solas: decidir con el contador '
                      f'(docs/runbook-resumen-diario.md).', error=True)

    def _unsigned(self):
        unsigned = list(
            FiscalDocument.objects.filter(
                company=self.company, environment=self.environment, document_type=FiscalDocumentType.RECEIPT,
                status__in=_UNSIGNED, issued_at__date__gte=self.first_day, issued_at__date__lte=self.today)
            .select_related('order').defer('cdr_raw', 'cdr_zip').order_by('issued_at', 'pk'))
        # A first cut only; the decision is taken again under the order and document locks (`_sign_one`).
        to_sign = [document for document in unsigned if self.sign_generated
                   and document.status == FiscalDocumentStatus.GENERATED]
        left = [document for document in unsigned if document not in to_sign]
        if left:
            self.cmd._say(f'ATENCIÓN resumen diario: {len(left)} boleta(s) SIN FIRMAR quedan fuera: '
                          + ', '.join(document.document_id for document in left[:_LISTED])
                          + ('' if self.sign_generated else '. Con --sign-generated se firman las pagadas.'),
                          error=True)
        if not to_sign:
            return
        credentials = self._signing_credentials()
        if credentials is None:
            return
        for document in to_sign:
            try:
                signed = self._sign_one(document, credentials)
            except (fiscal_config.FiscalConfigError, FiscalError) as exc:
                self.cmd._refuse(f'{document.document_id}: no se pudo firmar ({exc}).')
                continue
            except Exception as exc:  # noqa: BLE001 — one boleta never stops the pass; only the type
                logger.error('La firma automática de %s falló (%s).', document.pk, type(exc).__name__)
                self.cmd._refuse(f'{document.document_id}: no se pudo firmar ({type(exc).__name__}).')
                continue
            if signed:
                self.cmd.counts['signed'] += 1
                self.cmd._say(f'Firmada {document.document_id} (generada sin firmar).')

    def _skip(self, message):
        """A boleta the machine will not sign: it needs a person, so the run is not «all right» (rc ≥ 1)."""
        self.cmd.counts['skipped'] += 1
        self.cmd.codes.add(RC_REFUSED)
        self.cmd._say(f'ATENCIÓN resumen diario: {message} Requiere revisión.', error=True)

    def _sign_one(self, document, credentials) -> bool:
        """
        Sign ONE forgotten boleta, deciding under the same locks the panel's emission takes: the order row
        (`_locked_paid_order`, the guard of `get_or_create_fiscal_document`: a cancelled or refunded sale keeps
        `paid=True`, its status says the truth), then the document row, re-checked GENERATED. True if signed here.
        """
        with transaction.atomic():
            try:
                _locked_paid_order(document.order)
            except FiscalError:
                status = Order.objects.filter(pk=document.order_id).values_list('status', flat=True).first()
                why = ('anulada antes de firmar: requiere revisión'
                       if status in (Order.Status.CANCELLED, Order.Status.REFUNDED)
                       else 'la venta no está pagada: requiere revisión')
                self._skip(f'{document.document_id}: {why}. No se firma ni se informa.')
                return False
            paid_at = Order.objects.filter(pk=document.order_id).values_list('paid_at', flat=True).first()
            if paid_at is None:
                # The XML's issue date comes from `paid_at`; without it, it would be tonight's date.
                self._skip(f'{document.document_id}: venta sin fecha de pago; no se firma automáticamente (la fecha '
                           f'del comprobante sería la de la firma). Firmarla desde el panel tras revisarla.')
                return False
            fresh = FiscalDocument.objects.select_for_update(of=('self',)).select_related('order').get(pk=document.pk)
            if fresh.status != FiscalDocumentStatus.GENERATED or fresh.signed_xml:
                return False  # somebody (the panel) signed it meanwhile: theirs stands
            signed = sign_fiscal_document(fresh, key_pem=credentials['key_pem'], cert_pem=credentials['cert_pem'],
                                          credentials_environment=credentials.get('environment'),
                                          queue_print=False)  # no ticket out of a store printer at night
            if signed is not fresh:
                return False  # the service kept another signer's XML (compare-and-set)
            AdminAuditLog.log(
                actor=None, action='fiscal_document_signed', target_type='fiscal_document', target_id=signed.pk,
                company=self.company,
                metadata={'identifier': signed.document_id, 'xml_sha256': signed.signed_xml_sha256, 'via': VIA})
            return True

    # -- one date --------------------------------------------------------------

    def _date(self, day):
        for kind in KINDS:
            self._date_kind(day, kind)

    def _date_kind(self, day, kind):
        """One date, one kind: the boletas' summary, then (PR-6) the summary of their notes, each on its own."""
        noun = _KIND_NOUN[kind]
        if (day, kind) in self.blocked:
            if select_eligible(self.company, day, self.environment, kind):
                self.cmd._say(f'Fecha {day}: {noun} bloqueadas ({self.blocked[(day, kind)]}). Esperan.')
            return
        for summary in self._summaries(reference_date=day, status__in=_RESUMABLE):
            if is_resumable(summary) and summary_kind(summary) == kind:
                self._send(summary)
        eligible = select_eligible(self.company, day, self.environment, kind)
        if not eligible:
            return
        rejected_before = FiscalDailySummaryDocument.objects.filter(
            document__in=eligible, superseded=True, summary__status=FiscalSummaryStatus.REJECTED).exists()
        if rejected_before:
            self.cmd.codes.add(RC_REJECTED)
            self.cmd._say(f'ATENCIÓN resumen diario: fecha {day}: hay {noun} de un resumen RECHAZADO. No se reenvían '
                          f'solas: corregir la causa y enviarlas con fiscal_daily_summary --apply.', error=True)
            return
        credentials = self._signing_credentials()
        if credentials is None:
            return
        try:
            summaries = generate_and_sign_daily_summaries(
                self.company, day, self.environment, key_pem=credentials['key_pem'],
                cert_pem=credentials['cert_pem'], credentials_environment=credentials.get('environment'),
                kinds=(kind,))
        except (fiscal_config.FiscalConfigError, FiscalError) as exc:
            self.cmd._refuse(f'fecha {day}: no se generó el resumen ({exc}).')
            return
        except Exception as exc:  # noqa: BLE001 — the signing undid everything; only the type
            logger.error('La firma del resumen falló (%s); no se creó ningún RC.', type(exc).__name__)
            self.cmd._refuse(f'fecha {day}: no se pudo firmar el resumen ({type(exc).__name__}); no se creó ninguno.')
            return
        for summary in summaries:
            AdminAuditLog.log(
                actor=None, action='fiscal_summary_generated', target_type='fiscal_daily_summary',
                target_id=summary.pk, company=self.company,
                metadata={'identifier': summary.identifier, 'lines': summary.lines.count(),
                          'reference_date': str(summary.reference_date), 'via': VIA})
            self._send(summary)

    def _signing_credentials(self):
        if self._credentials is None:
            try:
                self._credentials = fiscal_config.resolve_credentials(self.company, signing=True)
            except fiscal_config.FiscalConfigError as exc:
                from store.fiscal_views import config_code

                AdminAuditLog.log(
                    actor=None, action='fiscal_issue_refused', target_type='fiscal', company=self.company,
                    metadata={'reason': config_code(self.company, exc), 'endpoint': 'fiscal_summary',
                              'detail': str(exc)[:300], 'via': VIA})
                self.cmd._refuse(f'{self.company.slug}: no se puede firmar ({exc}).')
                self._credentials = False
        return self._credentials or None

    # -- send and poll ---------------------------------------------------------

    def _provider(self, summary):
        try:
            issuer = _issuer_ruc(summary)
        except FiscalError:
            issuer = ''
        try:
            return fiscal_config.resolve_provider(self.company, issuer_tax_id=issuer or None,
                                                  environment=summary.environment)
        except fiscal_config.FiscalConfigError as exc:
            AdminAuditLog.log(
                actor=None, action='fiscal_submit_refused', target_type='fiscal_daily_summary',
                target_id=summary.pk, company=self.company,
                metadata={'reason': 'issuing_unavailable', 'endpoint': 'fiscal_summary', 'detail': str(exc)[:300],
                          'via': VIA})
            self.cmd._refuse(f'{summary.identifier}: no se puede hablar con SUNAT ({exc}).')
            return None

    def _send(self, summary):
        provider = self._provider(summary)
        if provider is None:
            return
        self.cmd.send_attempted = True
        try:
            summary = submit_daily_summary(summary, provider)
        except FiscalSummaryInProgress:
            self.final[summary.pk] = ('pending', summary)
            return
        except FiscalSummaryInterrupted as exc:
            summary.refresh_from_db()
            self.final[summary.pk] = ('uncertain', summary)
            self.cmd._say(f'ATENCIÓN resumen diario: {exc}', error=True)
            return
        except FiscalError as exc:
            self.cmd._refuse(f'{summary.identifier}: {exc}')
            return
        self.cmd.counts['summaries'] += 1
        AdminAuditLog.log(
            actor=None, action='fiscal_summary_submitted', target_type='fiscal_daily_summary', target_id=summary.pk,
            company=self.company,
            metadata={'identifier': summary.identifier, 'status': summary.status, 'ticket': summary.ticket,
                      'response_code': summary.sunat_response_code, 'safe_message': summary.sunat_response_message,
                      'reference_date': str(summary.reference_date), 'signed_xml_sha256': summary.signed_xml_sha256,
                      'via': VIA})
        if summary.status == FiscalSummaryStatus.SUBMITTED:
            self.final[summary.pk] = ('pending', summary)
            self.waiting.append(summary)
        elif summary.status == FiscalSummaryStatus.SUBMISSION_UNKNOWN:
            self.final[summary.pk] = ('uncertain', summary)
            self.cmd._say(f'ATENCIÓN resumen diario: el envío de {summary.identifier} quedó INCIERTO: no se reenvía; '
                          f'conciliar antes.', error=True)
        elif summary.status == FiscalSummaryStatus.SUBMISSION_ERROR:
            self.cmd._refuse(f'{summary.identifier} NO se transmitió ({summary.sunat_response_message}); la próxima '
                             f'pasada lo reintenta.')
        elif summary.is_accepted:
            self.final[summary.pk] = ('accepted', summary)

    def _poll_once(self, summary):
        provider = self._provider(summary)
        if provider is None:
            return
        try:
            outcome = poll_daily_summary(summary, provider)
        except FiscalSummaryInterrupted as exc:
            summary.refresh_from_db()
            self.final[summary.pk] = ('uncertain', summary)
            self.cmd._say(f'ATENCIÓN resumen diario: {exc}', error=True)
            return
        except FiscalError as exc:
            self.cmd._refuse(f'{summary.identifier}: {exc}')
            return
        summary = outcome.summary
        AdminAuditLog.log(
            actor=None, action='fiscal_summary_polled', target_type='fiscal_daily_summary', target_id=summary.pk,
            company=self.company,
            metadata={'identifier': summary.identifier, 'poll_action': outcome.action, 'status': summary.status,
                      'response_code': outcome.sunat_code, 'via': VIA})
        if outcome.action in _STOP_UNCERTAIN:
            category = 'uncertain'
            self.cmd._say(f'ATENCIÓN resumen diario: {summary.identifier}: SUNAT respondió algo que no es un '
                          f'veredicto ({outcome.action} {outcome.sunat_code}). Sigue abierto con su ticket; revisar '
                          f'con fiscal_daily_summary --status {summary.pk}.', error=True)
        elif summary.is_accepted:
            category = 'accepted'
        elif summary.status == FiscalSummaryStatus.REJECTED:
            category = 'rejected'
        else:
            category = 'pending'
        self.final[summary.pk] = (category, summary)
        if category == 'pending' and summary not in self.waiting:
            self.waiting.append(summary)
        elif category != 'pending' and summary in self.waiting:
            self.waiting.remove(summary)

    def _poll_waiting(self):
        for _attempt in range(self.cmd.polls):
            if not self.waiting:
                return
            if self.cmd.interval:
                time.sleep(self.cmd.interval)
            for summary in list(self.waiting):
                self._poll_once(summary)

    def _tally(self):
        for category, summary in self.final.values():
            self.cmd.counts[category] += 1
            if category in _CATEGORY_RC:
                self.cmd.codes.add(_CATEGORY_RC[category])
            noun = 'nota(s) de boleta' if summary_kind(summary) == KIND_NOTES else 'boleta(s)'
            line = (f'  {summary.identifier}  id {summary.pk}  fecha {summary.reference_date}  '
                    f'{summary.get_status_display()}  {summary.lines.count()} {noun}')
            if summary.sunat_response_code:
                line += f'  SUNAT {summary.sunat_response_code}'
            self.cmd._say(line, error=category in ('uncertain', 'rejected'))
