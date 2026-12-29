"""
FISCAL-BOLETA-STATE — what the panel says about a boleta's way to SUNAT. READ ONLY.

A boleta stays `signed` for ever (ADR-26): SUNAT learns of it through the Resumen Diario that carries it, and only an
accepted CDR of that summary informs it. The panel showed «Firmado» and the owner read «pendiente, ¿la envío a
mano?». This derives one sentence from the document, its summary lines (`accounting.fiscal_states.state`, the same
derivation as view B) and the rules of the scheduled run (`fiscal_daily_summary_auto`, 23:30 Lima, production only,
docs/runbook-resumen-diario.md §7), and it never promises what that run will not do: past the 7-day deadline, a date
held by a rejected or uncertain summary, BETA, or an unsigned boleta of a sale the run will not sign.

Nothing here writes, sends or changes a status. A factura (sent on its own) gets nothing: its panel is unchanged.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Prefetch, prefetch_related_objects
from django.utils import timezone

from .accounting import fiscal_states
from .fiscal_preflight import RECEIPT_DEADLINE_DAYS
from .models import (
    FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalEnvironment,
    FiscalSummaryStatus, Order,
)

LIMA = ZoneInfo('America/Lima')
#: The crontab line of `fiscal_daily_summary_auto` (deploy/crontab.example).
RUN_AT = time(23, 30)

TONE_OK, TONE_INFO, TONE_WARN = 'ok', 'info', 'warn'

_EMPTY = {'daily_summary': None, 'sunat_state': None, 'sunat_state_label': None, 'sunat_state_tone': None}
#: The summary's evidence is not needed to name it.
_HEAVY = ('summary__signed_xml', 'summary__cdr_xml', 'summary__cdr_raw', 'summary__cdr_zip')
_NOTE_TYPES = (FiscalDocumentType.CREDIT_NOTE, FiscalDocumentType.DEBIT_NOTE)
_RESUMABLE = (FiscalSummaryStatus.SIGNED, FiscalSummaryStatus.SUBMISSION_ERROR)
_ACCEPTED = (FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION)


def _lima_now() -> datetime:
    return timezone.now().astimezone(LIMA)


def summary_state(document) -> dict:
    """
    `daily_summary` (the latest summary that informs it: identifier, status, its label, reference date; or None)
    and `sunat_state`, `sunat_state_label`, `sunat_state_tone` (`ok`, `info`, `warn`). All None for a document that
    is sent on its own.
    """
    if not fiscal_states.travels_by_summary(document):
        return dict(_EMPTY)
    prefetch_related_objects(
        [document],
        Prefetch('summary_inclusions',
                 queryset=FiscalDailySummaryDocument.objects.select_related('summary').defer(*_HEAVY)),
        'void_inclusions__void_communication',
    )
    code = fiscal_states.state(document)['code']
    informing = [row for row in document.summary_inclusions.all() if row.condition_code != '3']
    live = [row for row in informing if not row.superseded]
    line = live[0] if live else max(informing, key=lambda row: row.summary_id, default=None)
    summary = line.summary if line else None
    code, label, tone = _sentence(document, code, summary, _lima_now())
    return {
        'daily_summary': None if summary is None else {
            'identifier': summary.identifier,
            'status': summary.status,
            'status_label': summary.get_status_display(),
            'reference_date': summary.reference_date.isoformat(),
        },
        'sunat_state': code,
        'sunat_state_label': label,
        'sunat_state_tone': tone,
    }


def _sentence(document, code, summary, now):
    rc = summary.identifier if summary is not None else ''
    if code == 'reported_by_summary':
        how = 'aceptado con observaciones' if summary.status == FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION \
            else 'aceptado'
        return code, f'Informada a SUNAT (resumen {rc} {how})', TONE_OK
    if code == 'summary_sent':
        return code, f'En resumen {rc} enviado, esperando respuesta de SUNAT', TONE_INFO
    if code == 'summary_uncertain':
        return code, _uncertain(rc), TONE_WARN
    if code == 'pending_summary_after_rejection':
        return code, f'Resumen {rc} rechazado — necesita revisión', TONE_WARN
    if code == 'in_summary_not_sent':
        return _not_sent(document, summary, now)
    if code == 'pending_summary':
        return _no_summary(document, now)
    if code == 'generated_unsigned':
        return _unsigned(document, now)
    if code in ('voided', 'void_in_progress'):
        return code, fiscal_states.LABELS[code], TONE_INFO
    # A boleta never travels on its own; whatever else its status says is for a person to read.
    return code, fiscal_states.LABELS[code], TONE_WARN


def _uncertain(rc):
    return f'Resumen {rc} con envío incierto — necesita revisión (se consulta en SUNAT, no se reenvía)'


def _next_run(now):
    """The date of the next scheduled run, and how to say it."""
    if now.time() < RUN_AT:
        return now.date(), 'de esta noche (23:30)'
    return now.date() + timedelta(days=1), 'de mañana (23:30)'


def _past_deadline(document, run_day) -> bool:
    # The run informs dates from `today - 7` to today (fiscal_daily_summary_auto `first_day`).
    return (run_day - timezone.localdate(document.issued_at, LIMA)).days > RECEIPT_DEADLINE_DAYS


def _overdue():
    return ('summary_overdue',
            f'Firmada y sin informar: pasó el plazo de {RECEIPT_DEADLINE_DAYS} días del Resumen Diario y el '
            f'proceso automático ya no la envía — necesita revisión con el contador', TONE_WARN)


def _beta():
    return ('pending_summary_beta',
            'Firmada en BETA (pruebas): el Resumen Diario automático sólo informa comprobantes de producción',
            TONE_INFO)


def _is_note(document) -> bool:
    return document.document_type in _NOTE_TYPES


def _date_blocked(document, day, *, but=None) -> bool:
    """
    The scheduled run skips a whole date (of its kind: boletas or their notes) when a summary of that date is
    uncertain or interrupted, or when one of its signed documents was in a REJECTED summary: a person decides.
    """
    from .fiscal_summary_services import CLAIM_INTERRUPTED, claim_state

    notes = _is_note(document)
    same_kind = {'document__document_type__in': _NOTE_TYPES} if notes \
        else {'document__document_type': FiscalDocumentType.RECEIPT}
    informed = FiscalDailySummaryDocument.objects.filter(superseded=False).values('document_id')
    if FiscalDailySummaryDocument.objects.filter(
            superseded=True, summary__status=FiscalSummaryStatus.REJECTED,
            document__company_id=document.company_id, document__environment=document.environment,
            document__status=FiscalDocumentStatus.SIGNED, document__issued_at__date=day, **same_kind,
    ).exclude(document_id__in=informed).exclude(document_id=document.pk).exists():
        return True
    summaries = (FiscalDailySummary.objects
                 .filter(company_id=document.company_id, environment=document.environment, reference_date=day)
                 .exclude(lines__condition_code='3').exclude(pk=getattr(but, 'pk', None))
                 .filter(lines__document__document_type__in=_NOTE_TYPES if notes else (FiscalDocumentType.RECEIPT,))
                 .only('pk', 'status', 'submitting_since', 'ticket').distinct())
    for summary in summaries:
        if summary.status == FiscalSummaryStatus.SUBMISSION_UNKNOWN:
            return True
        if summary.status in _RESUMABLE and not summary.ticket and claim_state(summary) == CLAIM_INTERRUPTED:
            return True
    return False


def _blocked():
    return ('summary_date_blocked',
            'Firmada, pero el proceso automático no informa su fecha: otro resumen de ese día fue rechazado o '
            'quedó incierto — necesita revisión', TONE_WARN)


def _no_summary(document, now):
    if document.environment != FiscalEnvironment.PRODUCTION:
        return _beta()
    run_day, when = _next_run(now)
    if _past_deadline(document, run_day):
        return _overdue()
    if _is_note(document):
        original = document.original_document_id
        void = FiscalDailySummaryDocument.objects.filter(
            document_id=original, superseded=False, condition_code='3').exists()
        if void:
            return ('pending_summary_blocked',
                    'Su boleta tiene una baja en curso o aceptada: esta nota no se informa sola — necesita '
                    'revisión', TONE_WARN)
        settled = FiscalDailySummaryDocument.objects.filter(
            document_id=original, superseded=False, condition_code__in=('1', '2'),
            summary__status__in=_ACCEPTED).exists()
        if not settled:
            return ('pending_original',
                    'Firmada. Se informa en el Resumen Diario automático (cada noche, 23:30) cuando su boleta ya '
                    'esté informada a SUNAT', TONE_INFO)
    if _date_blocked(document, timezone.localdate(document.issued_at, LIMA)):
        return _blocked()
    return 'pending_summary', f'Firmada. Se informa a SUNAT en el Resumen Diario automático {when}.', TONE_INFO


def _not_sent(document, summary, now):
    from .fiscal_summary_services import CLAIM_IN_PROGRESS, CLAIM_INTERRUPTED, claim_state

    rc = summary.identifier
    claim = claim_state(summary) if summary.status in _RESUMABLE and not summary.ticket else ''
    if claim == CLAIM_INTERRUPTED:
        return 'summary_uncertain', _uncertain(rc), TONE_WARN
    if claim == CLAIM_IN_PROGRESS:
        return 'summary_sending', f'En resumen {rc}, enviándose ahora a SUNAT', TONE_INFO
    if summary.status not in _RESUMABLE:
        # Generated and never signed: the run neither signs nor sends it.
        return 'in_summary_not_sent', f'En resumen {rc} sin firmar — necesita revisión', TONE_WARN
    if document.environment != FiscalEnvironment.PRODUCTION:
        return ('in_summary_not_sent',
                f'En resumen {rc}, todavía sin enviar (BETA: el proceso automático sólo envía producción)', TONE_INFO)
    run_day, when = _next_run(now)
    if (run_day - summary.reference_date).days > RECEIPT_DEADLINE_DAYS:
        return ('summary_overdue',
                f'En resumen {rc} sin enviar y fuera del plazo de {RECEIPT_DEADLINE_DAYS} días — necesita revisión '
                f'con el contador', TONE_WARN)
    if _date_blocked(document, summary.reference_date, but=summary):
        return _blocked()
    return ('in_summary_not_sent',
            f'En resumen {rc}, todavía sin enviar: se envía en el proceso automático {when}.', TONE_INFO)


def _unsigned(document, now):
    """`fiscal_daily_summary_auto --sign-generated` signs a paid production boleta (not a note) inside the deadline."""
    if document.environment != FiscalEnvironment.PRODUCTION:
        return ('generated_unsigned', 'Sin firmar (BETA): fírmala desde aquí; el proceso automático sólo atiende '
                'producción', TONE_INFO)
    run_day, when = _next_run(now)
    if _past_deadline(document, run_day):
        return ('summary_overdue',
                f'Sin firmar y fuera del plazo de {RECEIPT_DEADLINE_DAYS} días del Resumen Diario — necesita '
                f'revisión con el contador', TONE_WARN)
    order = Order.objects.filter(pk=document.order_id).values('status', 'paid', 'paid_at').first()
    signs_it = (document.document_type == FiscalDocumentType.RECEIPT and order is not None
                and document.status == FiscalDocumentStatus.GENERATED
                and order['status'] == Order.Status.PAID and order['paid'] and order['paid_at'] is not None)
    if signs_it:
        return ('generated_unsigned',
                f'Sin firmar. El proceso automático {when} la firma y la informa en el Resumen Diario.', TONE_INFO)
    return ('generated_unsigned',
            'Sin firmar y el proceso automático no la firmará (la venta no figura pagada) — necesita revisión',
            TONE_WARN)
