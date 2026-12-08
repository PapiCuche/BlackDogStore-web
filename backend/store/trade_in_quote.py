"""
TRADE-IN VALUATION PRO · Phase 5a — the trade-in quote (docs/adr-trade-in-valuation.md §3.5, §5.3).

    assessment ──generate──▶ pending_approval ──approve──▶ approved ──issue──▶ issued ──accept/decline──▶ …
                         └──▶ approved (approved assessment, or nothing to approve)
    issued ──(valid_until passes)──▶ expired      the cron stamps it; every read derives it
    pending_approval|approved ──cancel──▶ cancelled
    approved|issued|accepted|declined|expired|rejected ──revise──▶ revision N+1 (N superseded)

GENERATING freezes the assessment («quoted») and copies its snapshot. ISSUING fixes `issued_at` and an ABSOLUTE
`valid_until` = issued_at + the company's hours (96 by default); the company's time zone only displays it. Approving
and issuing refuse a STALE snapshot (`calculation_stale`): the tariff or rule version used is no longer in force, the
device check is no longer clear, or the price of the device bought moved. Accepting refuses an expired quote even
before the cron passes. A REVISION recomputes from the assessment's answers with the tariff and rules in force now;
the previous revision keeps its own snapshot (nothing retroactive); revising an accepted quote needs a reason.

Approval follows the assessment's rules: somebody who took part in it (or generated or revised the quote) approves
only with `sales.tradein.approve_own` and a reason. Nothing here buys, receives, pays or credits (D1-D12).
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import timedelta
from decimal import Decimal

from django.db import connection, transaction
from django.utils import timezone

from . import document_legends as legends
from . import trade_in_assessment as assessments
from . import trade_in_eligibility as eligibility
from . import trade_in_rules as rules
from . import trade_in_tariff as tariff
from .models import AdminAuditLog, TradeInAssessment, TradeInDeviceCheck, TradeInQuote
from .tenancy import has_capability

CAP_VIEW = assessments.CAP_VIEW
CAP_VALUE = assessments.CAP_VALUE
CAP_APPROVE = assessments.CAP_APPROVE
CAP_APPROVE_OWN = assessments.CAP_APPROVE_OWN

TariffError = tariff.TariffError
TariffPermissionError = tariff.TariffPermissionError
TariffStateError = tariff.TariffStateError
TariffConflict = tariff.TariffConflict

MAX_NOTE = 300


def _require(actor, company, capability, message):
    if not has_capability(actor, company, capability):
        raise TariffPermissionError(message)


def _audit(*, actor, company, action, quote, request=None, **metadata):
    AdminAuditLog.log(actor=actor if getattr(actor, 'is_authenticated', False) else None, action=action,
                      target_type='trade_in_quote', target_id=quote.pk,
                      metadata={'company_id': company.pk, 'quote_id': quote.pk, 'number': quote.label,
                                'revision': quote.revision, 'status': quote.status, **metadata},
                      request=request, company=company)


def _note(raw, field, check, *, required=False, label='la nota') -> str:
    text = ' '.join(str(raw or '').split())
    if len(text) > MAX_NOTE:
        raise TariffError(f'{label[0].upper()}{label[1:]} admite hasta {MAX_NOTE} caracteres.', field=field)
    if required and not text:
        raise TariffError(f'Indica {label}.', code='reason_required', field=field)
    eligibility.refuse_identifiers(text, field, company_id=check.company_id,
                                   digests=(check.imei_digest, check.imei2_digest, check.serial_digest),
                                   last4s=(check.imei_last4, check.imei2_last4))
    return text


def _next_number(company) -> int:
    if connection.vendor == 'postgresql':
        key = int.from_bytes(hashlib.sha256(f'trade-in-quote-number|{company.pk}'.encode()).digest()[:8],
                             'big', signed=True)
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [key])
    last = TradeInQuote.objects.filter(company=company).order_by('-number').values_list('number', flat=True).first()
    return (last or 0) + 1


def _lock(quote) -> tuple[TradeInDeviceCheck, TradeInAssessment, TradeInQuote]:
    """The one lock order: device check → assessment → quote (as `trade_in_assessment._lock` and `close_check`)."""
    assessment = TradeInAssessment.objects.only('pk', 'device_check_id').get(pk=quote.assessment_id)
    check, locked_assessment = assessments._lock(assessment)
    locked = TradeInQuote.objects.select_for_update(of=('self',)).get(pk=quote.pk)
    return check, locked_assessment, locked


def _stale(actor, company, quote, check) -> list[str]:
    """Why a quote's snapshot is no longer what today's tariff, rules, device check and prices say (empty: it is)."""
    today = tariff.company_today(company)
    reasons = []
    current = tariff.effective_version(quote.assessment.tariff_entry, on=today)
    if current is None or current.pk != quote.tariff_version_id:
        reasons.append('tariff')
    rules_now = rules.effective_rule_set(company, on=today)
    if rules_now is None or rules_now.pk != quote.rule_set_version_id:
        reasons.append('rules')
    if check.status != TradeInDeviceCheck.STATUS_OPEN or eligibility.evaluate(check)['eligibility'] != eligibility.ELIGIBLE:
        reasons.append('security')
    if quote.assessment.purpose == TradeInAssessment.PURPOSE_TRADE_TOWARDS:
        try:
            price_now = assessments._target_price(actor, company, quote.assessment)
        except TariffError:
            price_now = None
        if price_now != quote.target_price:
            reasons.append('target_price')
    return reasons


def _refuse_stale(actor, company, quote, check) -> None:
    stale = _stale(actor, company, quote, check)
    if stale:
        raise TariffConflict('La tarifa, las reglas, la comprobación del equipo o el precio ya no son los de esta '
                             'cotización: revísala.', code='calculation_stale', extra={'reasons': stale})


def printable(eligibility_value, calculation) -> str:
    """What a document says: the verdict WITHOUT the approval flag (a quote is printed only once approved)."""
    if eligibility_value != assessments.REQUIRES_APPROVAL:
        return eligibility_value
    deductions = Decimal(str((calculation.get('totals') or {}).get('deductions') or '0'))
    return 'eligible_with_deductions' if deductions > 0 else 'eligible'


def colour_label(assessment) -> str:
    """TRADE-IN-TICKET-01 — the label of the colour chosen in «Configuración» (E1 `device_options`), or ''. Read when a
    revision is WRITTEN and frozen in it (`device_colour`); a paper never reads the live option."""
    from .models import VariantAttribute, VariantOption

    ids = [pk for pk in (assessment.device_options or []) if isinstance(pk, int)]
    if not ids:
        return ''
    return (VariantOption.objects.filter(company_id=assessment.company_id, pk__in=ids,
                                         attribute__role=VariantAttribute.ROLE_COLOR)
            .order_by('pk').values_list('label', flat=True).first()) or ''


def _snapshot_fields(company, *, assessment, tariff_version, rules_version, calculation, eligibility_value, computed,
                     offered, reason, price, difference) -> dict:
    policy = tariff.policy_of(company)
    return {
        'tariff_version': tariff_version, 'rule_set_version': rules_version, 'calculation': calculation,
        'eligibility': eligibility_value, 'printable_eligibility': printable(eligibility_value, calculation),
        'needs_approval': eligibility_value == assessments.REQUIRES_APPROVAL,
        'computed_value': computed, 'offered_value': offered,
        'adjustment_reason': reason, 'max_reception_value': tariff_version.max_reception_value,
        'currency': tariff_version.currency, 'target_price': price, 'difference': difference,
        'refurbishment_cost': tariff_version.refurbishment_cost, 'resale_value': tariff_version.resale_value,
        'target_margin': tariff_version.target_margin, 'conditions': policy.quote_conditions,
        'public_uid': secrets.token_hex(16),
        # E1: internal, copied with the offer (never printed, never public).
        'customer_asking_price': assessment.customer_asking_price,
        # TRADE-IN-TICKET-01: the colour's label as it reads now, frozen for every reprint of this revision.
        'device_colour': colour_label(assessment),
    }


def _quotable(eligibility_value) -> None:
    if eligibility_value == assessments.NOT_ELIGIBLE:
        raise TariffStateError('Un equipo no apto para recepción no se cotiza.', code='not_eligible')
    if eligibility_value == assessments.PENDING_VERIFICATION:
        raise TariffStateError('Hay una verificación pendiente: complétala antes de cotizar.',
                               code='pending_verification')


def generate(*, actor, company, assessment, request=None) -> TradeInQuote:
    """Revision 1 of a quote from a calculated (or approved) assessment, which becomes «quoted» and frozen."""
    _require(actor, company, CAP_VALUE, 'No tienes permiso para cotizar equipos usados.')
    if assessment.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    with transaction.atomic():
        check, assessment = assessments._lock(assessment)
        if assessment.status not in (TradeInAssessment.STATUS_CALCULATED, TradeInAssessment.STATUS_APPROVED):
            raise TariffStateError('Sólo se cotiza una evaluación calculada.', code='not_calculated')
        _quotable(assessment.eligibility)
        if check.status != TradeInDeviceCheck.STATUS_OPEN:
            raise TariffStateError('La comprobación del equipo está cerrada.', code='check_closed')
        stale = assessments._stale(company, assessment)
        if eligibility.evaluate(check)['eligibility'] != eligibility.ELIGIBLE:
            stale.append('security')
        if stale:
            raise TariffConflict('La evaluación ya no está al día: vuelve a calcularla.', code='calculation_stale',
                                 extra={'reasons': stale})
        approved = assessment.status == TradeInAssessment.STATUS_APPROVED
        if approved:
            # A self-approved assessment stays a self-approval on its quote (the flag is carried, never lost).
            kind = (TradeInQuote.APPROVAL_SELF if assessment.approval_kind == 'self'
                    else TradeInQuote.APPROVAL_ASSESSMENT)
            status = TradeInQuote.STATUS_APPROVED
        elif assessment.eligibility == assessments.REQUIRES_APPROVAL:
            status, kind = TradeInQuote.STATUS_PENDING_APPROVAL, ''
        else:
            status, kind = TradeInQuote.STATUS_APPROVED, TradeInQuote.APPROVAL_NOT_NEEDED
        quote = TradeInQuote.objects.create(
            company=company, branch=assessment.branch, assessment=assessment, number=_next_number(company),
            revision=1, origin='new', status=status, approval_kind=kind,
            approved_by=assessment.approved_by if approved else None,
            approved_at=assessment.approved_at if approved else None,
            created_by=actor if getattr(actor, 'is_authenticated', False) else None,
            **_snapshot_fields(company, assessment=assessment, tariff_version=assessment.tariff_version,
                               rules_version=assessment.rule_set_version, calculation=assessment.calculation,
                               eligibility_value=assessment.eligibility, computed=assessment.computed_value,
                               offered=assessment.offered_value, reason=assessment.adjustment_reason,
                               price=assessment.target_price, difference=assessment.difference))
        assessment.status = TradeInAssessment.STATUS_QUOTED
        assessment.save(update_fields=['status', 'updated_at'])
        _audit(actor=actor, company=company, action='trade_in_quote_generated', quote=quote, request=request,
               assessment=assessment.pk, offered=str(quote.offered_value), approval_kind=kind)
    return quote


def _authors(quote) -> set:
    authors = assessments._authors(quote.assessment)
    for revision in TradeInQuote.objects.filter(company_id=quote.company_id, number=quote.number):
        if revision.created_by_id:
            authors.add(revision.created_by_id)
    return authors


def approve(*, actor, company, quote, note='', request=None) -> TradeInQuote:
    _require(actor, company, CAP_APPROVE, 'No tienes permiso para aprobar cotizaciones de recepción.')
    if quote.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    with transaction.atomic():
        check, _assessment, quote = _lock(quote)
        note = _note(note, 'note', check)
        if quote.status != TradeInQuote.STATUS_PENDING_APPROVAL:
            raise TariffStateError('Esta cotización no está pendiente de aprobación.', code='not_pending')
        own = getattr(actor, 'pk', None) in _authors(quote)
        if own:
            if not has_capability(actor, company, CAP_APPROVE_OWN):
                raise TariffPermissionError('Otra persona con permiso de aprobación tiene que aprobarla.',
                                            code='own_change')
            if not note:
                raise TariffError('Indica el motivo para aprobar una cotización propia.', code='reason_required',
                                  field='note')
        _refuse_stale(actor, company, quote, check)
        quote.status = TradeInQuote.STATUS_APPROVED
        quote.approval_kind = TradeInQuote.APPROVAL_SELF if own else TradeInQuote.APPROVAL_APPROVER
        quote.approved_by, quote.approved_at, quote.approval_note = actor, timezone.now(), note
        quote.save(update_fields=['status', 'approval_kind', 'approved_by', 'approved_at', 'approval_note',
                                  'updated_at'])
        _audit(actor=actor, company=company, action='trade_in_quote_approved', quote=quote, request=request,
               self_approval=own, has_note=bool(note))
    return quote


def reject(*, actor, company, quote, note='', request=None) -> TradeInQuote:
    _require(actor, company, CAP_APPROVE, 'No tienes permiso para aprobar cotizaciones de recepción.')
    if quote.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    with transaction.atomic():
        check, _assessment, quote = _lock(quote)
        note = _note(note, 'note', check, required=True, label='el motivo')
        if quote.status != TradeInQuote.STATUS_PENDING_APPROVAL:
            raise TariffStateError('Esta cotización no está pendiente de aprobación.', code='not_pending')
        quote.status = TradeInQuote.STATUS_REJECTED
        quote.decided_by, quote.decided_at, quote.decision_note = actor, timezone.now(), note
        quote.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note', 'updated_at'])
        _audit(actor=actor, company=company, action='trade_in_quote_rejected', quote=quote, request=request,
               has_note=True)
    return quote


def issue(*, actor, company, quote, request=None, now=None) -> TradeInQuote:
    """Hand the quote to the customer: an exact instant of issue and of expiry (issued + the company's hours)."""
    _require(actor, company, CAP_VALUE, 'No tienes permiso para cotizar equipos usados.')
    if quote.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    with transaction.atomic():
        check, _assessment, quote = _lock(quote)
        if quote.status != TradeInQuote.STATUS_APPROVED:
            raise TariffStateError('Sólo se emite una cotización aprobada.', code='not_approved')
        _refuse_stale(actor, company, quote, check)
        issued = now or timezone.now()
        quote.status = TradeInQuote.STATUS_ISSUED
        quote.issued_by, quote.issued_at = actor, issued
        quote.valid_until = issued + timedelta(hours=tariff.policy_of(company).quote_validity_hours)
        # TRADE-IN-TICKET-01: the legend this paper prints, frozen with the instants (a later legend never reaches it).
        quote.legend_text = legends.TRADE_IN_RECEPTION_LEGEND
        quote.save(update_fields=['status', 'issued_by', 'issued_at', 'valid_until', 'legend_text', 'updated_at'])
        _audit(actor=actor, company=company, action='trade_in_quote_issued', quote=quote, request=request,
               valid_until=quote.valid_until.isoformat())
    return quote


#: TRADE-IN-TICKET-01 — what `auto_print_issued` answers, as the panel reads it.
PRINT_NONE, PRINT_PENDING, PRINT_PRINTED, PRINT_FAILED = 'none', 'pending', 'printed', 'failed'


def print_state(job) -> str:
    """A print job's status as the panel says it: en cola (pending, printing), impreso, falló (failed, cancelled)."""
    from .models import PrintJob

    if job.status == PrintJob.Status.PRINTED:
        return PRINT_PRINTED
    if job.status in (PrintJob.Status.PENDING, PrintJob.Status.PRINTING):
        return PRINT_PENDING
    return PRINT_FAILED


def _audit_skip(*, actor, company, quote, reason, printer=None, request=None) -> None:
    """TRADE-IN-TICKET-01 (review P2-2): a ticket that did not go out on issue leaves its reason. Never raises."""
    from .models import AdminAuditLog

    try:
        AdminAuditLog.log(actor=actor if getattr(actor, 'is_authenticated', False) else None,
                          action='trade_in_quote_auto_print_skipped', target_type='trade_in_quote',
                          target_id=quote.pk,
                          metadata={'company_id': company.pk, 'quote_id': quote.pk, 'number': quote.label,
                                    'reason': reason, 'printer_id': getattr(printer, 'pk', None)},
                          request=request, company=company)
    except Exception:       # noqa: BLE001 — the trace is best effort; the issue stands.
        logging.getLogger(__name__).exception('trade-in quote %s: the skipped ticket could not be audited', quote.pk)


def auto_print_issued(*, actor, company, quote, request=None) -> dict:
    """
    TRADE-IN-TICKET-01 — the ticket of a quote that was JUST ISSUED, on its branch's automatic ticket printer (active,
    `auto_print`) when the branch's print agent is connected and serves it (`printing.agent_online`). ONE job per
    revision: its key is the revision's (`auto:tradein:<pk>`), so a retried or repeated call finds the job it made.

    Never raises and never undoes the issue: called AFTER the issue committed. The answer says what happened:
    `{status: none|pending|printed|failed, job_id, reason, printer_name}`. Printing follows the manual print's
    permission (`sales.tradein.view`). Nothing but an issued revision prints by itself. No printer, an offline agent
    or a failing queue is audited as `trade_in_quote_auto_print_skipped` with its reason (nothing personal).
    """
    from .models import AdminAuditLog, PrintJob
    from .printing import services as printing

    outcome = {'status': PRINT_NONE, 'job_id': None, 'reason': '', 'printer_name': ''}
    printer = None
    try:
        if quote.status != TradeInQuote.STATUS_ISSUED or quote.company_id != company.pk:
            return {**outcome, 'reason': 'not_issued'}
        if not has_capability(actor, company, CAP_VIEW):
            return {**outcome, 'reason': 'no_permission'}
        printer = printing.auto_printer(quote.branch)
        if printer is None:
            _audit_skip(actor=actor, company=company, quote=quote, reason='no_printer', request=request)
            return {**outcome, 'reason': 'no_printer'}
        outcome['printer_name'] = printer.name
        if not printing.agent_online(quote.branch, printer=printer):
            _audit_skip(actor=actor, company=company, quote=quote, reason='agent_offline', printer=printer,
                        request=request)
            return {**outcome, 'status': PRINT_FAILED, 'reason': 'agent_offline'}
        key = printing.trade_in_auto_key(quote)
        # A savepoint: a database error here rolls back the ticket only, never a caller's transaction.
        with transaction.atomic():
            existed = PrintJob.objects.filter(company=company, idempotency_key=key).exists()
            job = printing.enqueue_trade_in_quote_auto(quote=quote, printer=printer, actor=actor)
            if not existed:
                AdminAuditLog.log(actor=actor if getattr(actor, 'is_authenticated', False) else None,
                                  action='trade_in_quote_print_requested', target_type='print_job', target_id=job.pk,
                                  metadata={'company_id': company.pk, 'quote_id': quote.pk, 'printer_id': printer.pk,
                                            'auto': True},
                                  request=request, company=company)
        return {**outcome, 'status': print_state(job), 'job_id': job.pk}
    except Exception:       # noqa: BLE001 — the quote is issued whatever the queue does; the answer says it failed.
        logging.getLogger(__name__).exception('trade-in quote %s: the automatic ticket could not be enqueued', quote.pk)
        _audit_skip(actor=actor, company=company, quote=quote, reason='enqueue_error', printer=printer,
                    request=request)
        return {**outcome, 'status': PRINT_FAILED, 'job_id': None, 'reason': 'enqueue_error'}


def _channel(raw, *, required: bool) -> str:
    """TRADE-IN-TICKET-01 — the channel of the customer's answer: one of `DECISION_CHANNEL_CHOICES`; required to
    accept."""
    value = str(raw or '').strip().lower()
    if not value:
        if required:
            raise TariffError('Indica por qué canal aceptó el cliente (presencial, WhatsApp, teléfono, correo u otro).',
                              code='channel_required', field='decision_channel')
        return ''
    if value not in dict(TradeInQuote.DECISION_CHANNEL_CHOICES):
        raise TariffError('Canal no reconocido: presencial, WhatsApp, teléfono, correo u otro.',
                          code='invalid_channel', field='decision_channel')
    return value


def decide(*, actor, company, quote, accepted: bool, note='', channel='', request=None) -> TradeInQuote:
    """The customer's answer, as staff recorded it, and the channel it came through (required to accept). An expired
    quote is refused even before the cron passes; the state is checked before the channel is asked."""
    _require(actor, company, CAP_VALUE, 'No tienes permiso para cotizar equipos usados.')
    if quote.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    with transaction.atomic():
        check, _assessment, quote = _lock(quote)
        note = _note(note, 'note', check)
        if quote.status != TradeInQuote.STATUS_ISSUED:
            raise TariffStateError('Sólo se responde una cotización emitida.', code='not_issued')
        if quote.is_expired:
            raise TariffStateError('La cotización venció: revísala para ofrecer otra.', code='expired')
        channel = _channel(channel, required=accepted)
        quote.status = TradeInQuote.STATUS_ACCEPTED if accepted else TradeInQuote.STATUS_DECLINED
        quote.decided_by, quote.decided_at, quote.decision_note = actor, timezone.now(), note
        quote.decision_channel = channel
        quote.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note', 'decision_channel',
                                  'updated_at'])
        _audit(actor=actor, company=company, action=f'trade_in_quote_{"accepted" if accepted else "declined"}',
               quote=quote, request=request, has_note=bool(note), channel=channel)
    return quote


def cancel(*, actor, company, quote, reason, request=None) -> TradeInQuote:
    _require(actor, company, CAP_VALUE, 'No tienes permiso para cotizar equipos usados.')
    if quote.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    with transaction.atomic():
        check, _assessment, quote = _lock(quote)
        reason = _note(reason, 'reason', check, required=True, label='el motivo')
        if quote.status not in (TradeInQuote.STATUS_PENDING_APPROVAL, TradeInQuote.STATUS_APPROVED):
            raise TariffStateError('Sólo se anula una cotización que no se emitió.', code='not_cancellable')
        quote.status = TradeInQuote.STATUS_CANCELLED
        quote.decided_by, quote.decided_at, quote.decision_note = actor, timezone.now(), reason
        quote.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note', 'updated_at'])
        _audit(actor=actor, company=company, action='trade_in_quote_cancelled', quote=quote, request=request,
               has_reason=True)
        # No dead end: the assessment goes with its quote (same reason), so the device check may take a new one.
        _assessment.status = TradeInAssessment.STATUS_CANCELLED
        _assessment.cancelled_at, _assessment.cancel_reason = timezone.now(), reason
        _assessment.save(update_fields=['status', 'cancelled_at', 'cancel_reason', 'updated_at'])
        assessments._audit(actor=actor, company=company, action='trade_in_assessment_cancelled',
                           assessment=_assessment, request=request, because='quote_cancelled', quote=quote.pk,
                           has_reason=True)
    return quote


def revise(*, actor, company, quote, data=None, request=None) -> TradeInQuote:
    """
    Revision N+1: recomputed from the assessment's answers with the tariff and rules in force now (the offer may be
    adjusted again, with a reason); revision N is superseded and keeps its snapshot. An accepted quote needs a
    reason to be revised.
    """
    _require(actor, company, CAP_VALUE, 'No tienes permiso para cotizar equipos usados.')
    data = data or {}
    if quote.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    today = tariff.company_today(company)
    with transaction.atomic():
        check, assessment, quote = _lock(quote)
        if quote.status not in TradeInQuote.REVISABLE:
            raise TariffStateError('Esta cotización no se revisa.', code='not_revisable')
        reason = _note(data.get('revision_reason'), 'revision_reason', check,
                       required=quote.status == TradeInQuote.STATUS_ACCEPTED, label='el motivo de la revisión')
        if check.status != TradeInDeviceCheck.STATUS_OPEN:
            raise TariffStateError('La comprobación del equipo está cerrada.', code='check_closed')
        done = assessments.compute(actor=actor, company=company, assessment=assessment, check=check, data=data,
                                   today=today)
        _quotable(done['eligibility'])
        needs = done['eligibility'] == assessments.REQUIRES_APPROVAL
        previous_status = quote.status
        quote.status = TradeInQuote.STATUS_SUPERSEDED
        quote.superseded_at = timezone.now()
        quote.save(update_fields=['status', 'superseded_at', 'updated_at'])
        revision = TradeInQuote.objects.create(
            company=company, branch=quote.branch, assessment=assessment, number=quote.number,
            revision=quote.revision + 1, origin='revision', source_quote=quote, revision_reason=reason,
            status=TradeInQuote.STATUS_PENDING_APPROVAL if needs else TradeInQuote.STATUS_APPROVED,
            approval_kind='' if needs else TradeInQuote.APPROVAL_NOT_NEEDED,
            created_by=actor if getattr(actor, 'is_authenticated', False) else None,
            **_snapshot_fields(company, assessment=assessment, tariff_version=done['tariff_version'],
                               rules_version=done['rules_version'], calculation=done['calculation'],
                               eligibility_value=done['eligibility'], computed=done['computed'],
                               offered=done['offered'], reason=done['reason'], price=done['price'],
                               difference=done['difference']))
        _audit(actor=actor, company=company, action='trade_in_quote_revised', quote=revision, request=request,
               previous=quote.pk, previous_status=previous_status, offered=str(revision.offered_value),
               has_reason=bool(reason))
    return revision


def expire_due(*, company=None, now=None, dry_run: bool = False) -> int:
    """Stamp `expired` on every issued quote past its instant. Idempotent, cron-friendly; reads never write."""
    now = now or timezone.now()
    due = TradeInQuote.objects.filter(status=TradeInQuote.STATUS_ISSUED, valid_until__lte=now)
    if company is not None:
        due = due.filter(company=company)
    if dry_run:
        return due.count()
    count = 0
    for quote_id in list(due.values_list('pk', flat=True)):
        with transaction.atomic():
            locked = TradeInQuote.objects.select_for_update(of=('self',)).filter(pk=quote_id).first()
            if locked is None or locked.status != TradeInQuote.STATUS_ISSUED or locked.valid_until > now:
                continue
            locked.status = TradeInQuote.STATUS_EXPIRED
            locked.expired_at = now
            locked.save(update_fields=['status', 'expired_at', 'updated_at'])
            _audit(actor=None, company=locked.company, action='trade_in_quote_expired', quote=locked,
                   valid_until=locked.valid_until.isoformat())
            count += 1
    return count


def display_valid_until(company, quote) -> str:
    """The expiry instant as the company reads it («01/12/2026 18:30»)."""
    if quote.valid_until is None:
        return ''
    return timezone.localtime(quote.valid_until, tariff.company_timezone(company)).strftime('%d/%m/%Y %H:%M')
