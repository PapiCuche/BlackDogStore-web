"""
FISCAL-ANNUL-01 — the engine behind «Facturación → Anulaciones y ajustes SUNAT» (docs/adr-fiscal-anulaciones-ajustes.md
§4–§7).

    preview   the facts, the decision (`fiscal_annulment_rules.decide`), what will be emitted and the commercial
              consequences that are NOT executed. Writes nothing.
    create    the confirmed request: decided again, FROZEN (facts and rule), persisted with its idempotency key, and —
              when there is a mechanism — prepared (artifact created and signed) through the EXISTING services.
    send      the prepared artifact goes to SUNAT through the existing senders.
    check     asks SUNAT about it (ticket of the RA, CDR of the note) or resumes a step that can be resumed safely.

REUSES, NEVER REBUILDS. The RA is `fiscal_void_services` (eligibility under the document's lock, two-clock deadline,
idempotent key, claim → network → finalize, ticket). The credit note is `fiscal_note_services` (full reversal 01/02/06,
one live note per original, key required) and the ordinary `submit_fiscal_document` / `reconcile_fiscal_document`.
Their own guards stay the authority: the decision here only chooses which one to call.

THE REQUEST'S STATUS IS DERIVED from its artifact (`STATUS_FROM_VOID`, `STATUS_FROM_NOTE`, exhaustive; a test fails
the day an enum gains a value nobody mapped). Only `aceptada` lets anybody say «annulled».

FISCAL ≠ MONEY ≠ STOCK. Nothing here refunds, restores stock, moves the Kardex, touches a serial or a commission, or
cancels the order. The preview lists those flows; a person runs each from its own screen, with its own authority.
The #499 outbox copies an accepted credit note and an accepted void communication by itself.
"""
from __future__ import annotations

import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import fiscal_annulment_rules as rules
from .fiscal_services import FiscalError
from .models import (
    FISCAL_ANNULMENT_OPEN_STATES, AdminAuditLog, FiscalAnnulmentEvent, FiscalAnnulmentRequest,
    FiscalAnnulmentStatus as S, FiscalDocument, FiscalDocumentStatus as DS, FiscalDocumentType,
    FiscalSummaryStatus as SS, FiscalVoidStatus as VS,
)

logger = logging.getLogger(__name__)

REASON_MIN, REASON_MAX = 3, 100

#: The artifact's status → the request's. EXHAUSTIVE (`test_fiscal_annulment_engine.StatusTableTest`).
STATUS_FROM_VOID = {
    VS.GENERATED: S.VALIDATION_PENDING,
    VS.SIGNED: S.READY_TO_SEND,
    VS.SUBMISSION_ERROR: S.READY_TO_SEND,         # provably not transmitted: the same RA is sent again
    VS.SUBMITTED: S.AWAITING_RESPONSE,
    VS.ACCEPTED: S.ACCEPTED,
    VS.ACCEPTED_WITH_OBSERVATION: S.ACCEPTED,
    VS.REJECTED: S.REJECTED,
    VS.SUBMISSION_UNKNOWN: S.UNCERTAIN,
}
STATUS_FROM_NOTE = {
    DS.PENDING: S.VALIDATION_PENDING,
    DS.GENERATED: S.VALIDATION_PENDING,
    DS.SIGNED: S.READY_TO_SEND,
    DS.SUBMISSION_ERROR: S.READY_TO_SEND,         # the same note, same number, is sent again
    DS.SUBMITTED: S.AWAITING_RESPONSE,
    DS.ACCEPTED: S.ACCEPTED,
    DS.ACCEPTED_WITH_OBSERVATION: S.ACCEPTED,
    DS.REJECTED: S.REJECTED,
    DS.SUBMISSION_UNKNOWN: S.UNCERTAIN,
}
#: PR-5: the boleta's baja summary (condition 3).
STATUS_FROM_SUMMARY = {
    SS.GENERATED: S.VALIDATION_PENDING,
    SS.SIGNED: S.READY_TO_SEND,
    SS.SUBMISSION_ERROR: S.READY_TO_SEND,         # provably not transmitted: the same summary is sent again
    SS.SUBMITTED: S.AWAITING_RESPONSE,
    SS.ACCEPTED: S.ACCEPTED,
    SS.ACCEPTED_WITH_OBSERVATION: S.ACCEPTED,
    SS.REJECTED: S.REJECTED,
    SS.SUBMISSION_UNKNOWN: S.UNCERTAIN,
}
TERMINAL = frozenset({S.ACCEPTED, S.REJECTED, S.NEEDS_INTERVENTION, S.DISCARDED})


class AnnulmentError(FiscalError):
    """A request that cannot be accepted as asked (400)."""


class DecisionChanged(FiscalError):
    """
    The decision the person confirmed is not the server's any more (review of #512): a deadline passed, an
    attestation or a delivery was recorded, the matrix changed. 409 with the fresh preview; nothing is created.
    """

    def __init__(self, message, *, preview: dict):
        super().__init__(message)
        self.preview = preview


#: What the confirmation must carry: the decision the person saw in the preview.
EXPECTATION_KEYS = ('mechanism', 'rule', 'matrix_version')


class AnnulmentConflict(FiscalError):
    """The key was used for another request, or the document already has an open one (409)."""

    def __init__(self, message, *, existing=None):
        super().__init__(message)
        self.existing = existing


# --- facts ----------------------------------------------------------------------------------------

def _declares_global_discount(document: FiscalDocument) -> bool:
    """A document-level discount (`cac:AllowanceCharge` under the root, charge false) in the signed XML."""
    if not document.signed_xml:
        return False
    from .fiscal.representation import NS
    from .fiscal.xmlsafe import parse_untrusted

    root = parse_untrusted(document.signed_xml.encode('utf-8'))
    for allowance in root.findall('cac:AllowanceCharge', NS):
        if (allowance.findtext('cbc:ChargeIndicator', '', NS) or '').strip().lower() == 'false':
            return True
    return False


def collect_facts(document: FiscalDocument, intent: str, *, today=None) -> rules.Facts:
    """What `decide` reads, from the database. Read-only."""
    from .accounting.fiscal_states import state
    from .fiscal_note_services import _UNSIGNED_STATES, live_full_credit_note
    from .fiscal_void_services import _live_note_against

    lima = timezone.get_default_timezone()
    today = today or timezone.localdate(timezone=lima)
    original = document.document_type in (FiscalDocumentType.INVOICE, FiscalDocumentType.RECEIPT)
    live = live_full_credit_note(document) if original else None
    return rules.Facts(
        document_type=document.document_type,
        series=document.series,
        environment=document.environment,
        state=state(document)['code'],
        intent=intent,
        issue_date=timezone.localtime(document.issued_at, lima).date(),
        today=today,
        void_deadline=deadline_for(document),
        granted=_customer_evidence(document),
        attested_not_granted=document.not_granted_at is not None,
        has_live_note=_live_note_against(document) is not None,
        live_credit_note=live.document_id if live is not None else '',
        live_credit_note_unsigned=live is not None and live.status in _UNSIGNED_STATES,
        global_discount=original and _declares_global_discount(document),
        note_series_ready=_note_series_ready(document),
    )


def _note_series_ready(document: FiscalDocument) -> bool:
    """
    PR-6: whether a boleta's credit note has its B series. Only a MISSING series answers False; anything else the
    configuration says (an environment that cannot be decided) is left to `prepare`, which stops the request with it.
    """
    from .fiscal_config import FiscalConfigError, FiscalNoteSeriesMissing, resolve_note_series

    if document.document_type != FiscalDocumentType.RECEIPT:
        return True
    try:
        resolve_note_series(document.company, branch=document.order.fulfillment_branch if document.order_id else None,
                            note_type=FiscalDocumentType.CREDIT_NOTE, original_type=document.document_type)
    except FiscalNoteSeriesMissing:
        return False
    except FiscalConfigError:
        pass
    return True


def note_by_summary(note) -> bool:
    """PR-6: a note of a boleta (B series): informed by the daily summary, never sent alone."""
    from .accounting.fiscal_states import travels_by_summary

    return note is not None and note.document_type in (FiscalDocumentType.CREDIT_NOTE, FiscalDocumentType.DEBIT_NOTE) \
        and travels_by_summary(note)


#: What the screen calls the mechanism. A boleta's credit note says how it reaches SUNAT (PR-6).
BOLETA_NOTE_LABEL = 'Nota de crédito de boleta (resumen diario)'


def mechanism_label(mechanism: str, document: FiscalDocument) -> str:
    if mechanism == rules.MECHANISM_CREDIT_NOTE and document.document_type == FiscalDocumentType.RECEIPT:
        return BOLETA_NOTE_LABEL
    return dict(FiscalAnnulmentRequest.MECHANISM_CHOICES).get(mechanism, mechanism)


def deadline_for(document: FiscalDocument):
    """
    The last day of the document's void, or None when it is not provable.

    - A factura or an F-series note: `fiscal_void_services.void_deadline` (issue date in Lima + 7 AND CDR + 7).
    - A boleta (PR-5): its issue date in Lima + 7, and only once an ACCEPTED summary informed it. RS 097-2012
      art. 14.2 counts from the day after the summary's CDR (or the generation, from 01-01-2027), which is never
      before the issue: the issue date is the stricter clock, and the one SUNAT's validation 2957 uses.
    """
    from .fiscal_summary_services import boleta_void_deadline
    from .fiscal_void_services import void_deadline

    if document.document_type != FiscalDocumentType.RECEIPT:
        return void_deadline(document)
    return boleta_void_deadline(document)


# --- preview --------------------------------------------------------------------------------------

def consequences(document: FiscalDocument) -> list[dict]:
    """
    The commercial flows an annulment may call for. LISTED, never executed: each one is a separate act with its
    own screen and authority (order_cancellation, order_returns, order_refunds).
    """
    order = document.order
    items = []
    if order is None:
        return items
    if getattr(order, 'paid', False):
        items.append({'code': 'refund', 'label': 'Reembolso al cliente',
                      'detail': 'Se registra aparte (pendiente y luego confirmado con evidencia). No se devuelve '
                                'dinero automáticamente.'})
    if order.items.exists():
        items.append({'code': 'stock', 'label': 'Stock y Kardex',
                      'detail': 'Si la mercadería vuelve, se recibe con la devolución o la cancelación del pedido. '
                                'El stock no se mueve automáticamente.'})
    if order.identified_units.exists():
        items.append({'code': 'serials', 'label': 'Equipos con IMEI o serie',
                      'detail': 'Cada equipo vuelve identificado al recibir la devolución. Nada cambia solo.'})
    if hasattr(order, 'sales_commission'):
        items.append({'code': 'commission', 'label': 'Comisión del vendedor',
                      'detail': 'Se anula o compensa al cancelar el pedido. No cambia sola.'})
    items.append({'code': 'reports', 'label': 'Reportes',
                  'detail': 'El centro contable refleja la anulación por lectura cuando SUNAT la acepte.'})
    return items


def preview(document: FiscalDocument, *, intent: str, today=None) -> dict:
    """The decision and everything the confirmation screen shows. Writes nothing."""
    facts = collect_facts(document, intent, today=today)
    return _preview_payload(document, facts, rules.decide(facts))


def expectation(document: FiscalDocument, intent: str, *, today=None) -> dict:
    """What a preview shows right now, as the confirmation carries it (`expected`)."""
    seen = preview(document, intent=intent, today=today)
    return {key: seen[key] for key in EXPECTATION_KEYS}


def _preview_payload(document: FiscalDocument, facts: rules.Facts, decision: rules.Decision) -> dict:
    intent = facts.intent
    emits = ''
    if decision.mechanism == rules.MECHANISM_RA:
        emits = f'Comunicación de baja de {document.document_id}'
    elif decision.mechanism == rules.MECHANISM_SUMMARY_VOID:
        emits = f'Resumen diario con {document.document_id} en estado «anulado» (3)'
    via_summary = False
    if decision.mechanism == rules.MECHANISM_CREDIT_NOTE:
        emits = (f'Nota de crédito motivo {decision.note_reason_code} por {document.currency} {document.total} '
                 f'sobre {document.document_id}')
        if document.document_type == FiscalDocumentType.RECEIPT:
            via_summary = True
            emits = (f'Nota de crédito de boleta (serie {_note_series_name(document)}) motivo '
                     f'{decision.note_reason_code} por {document.currency} {document.total} sobre '
                     f'{document.document_id}. Se informa a SUNAT en el resumen diario; no se envía sola.')
    return {
        'document_id': document.pk,
        'identifier': document.document_id,
        'environment': document.environment,
        'intent': intent,
        'mechanism': decision.mechanism,
        'mechanism_label': mechanism_label(decision.mechanism, document),
        'via_summary': via_summary,
        'rule': decision.rule,
        'note_reason_code': decision.note_reason_code,
        'blocker_code': decision.blocker_code,
        'detail': decision.detail,
        'emits': emits,
        'void_deadline': facts.void_deadline.isoformat() if facts.void_deadline else None,
        # The void would apply once a person attests it was NOT delivered (`not-granted/`); then preview again.
        'void_if_attested': rules.void_if_attested(facts),
        'facts': facts.as_dict(),
        'consequences': consequences(document),
        'never': ['No devuelve dinero.', 'No repone stock ni mueve el Kardex.',
                  'No cambia la comisión ni cancela el pedido.', 'No borra el comprobante.'],
        'email_copy': 'Cuando SUNAT la acepte, sale la copia interna por correo (si la empresa la configuró).',
        'confirm_with': document.document_id,
        'matrix_version': rules.MATRIX_VERSION,
    }


def _note_series_name(document: FiscalDocument) -> str:
    from .fiscal_config import FiscalConfigError, resolve_note_series

    try:
        return resolve_note_series(document.company, branch=document.order.fulfillment_branch if document.order_id
                                   else None, note_type=FiscalDocumentType.CREDIT_NOTE,
                                   original_type=document.document_type).series
    except FiscalConfigError:
        return 'B'


# --- events and status ----------------------------------------------------------------------------

def _actor_name(actor) -> str:
    if actor is None or not getattr(actor, 'pk', None):
        return ''
    return (actor.get_full_name() or actor.get_username())[:150]


def _event(req, from_status, to_status, *, actor=None, detail=None):
    sequence = (req.events.order_by('-sequence').values_list('sequence', flat=True).first() or 0) + 1
    FiscalAnnulmentEvent.objects.create(
        request=req, sequence=sequence, from_status=from_status or '', to_status=to_status,
        actor=actor if getattr(actor, 'pk', None) else None, actor_name=_actor_name(actor), detail=detail or {})


def _audit(req, action, *, actor=None, request=None, **metadata):
    AdminAuditLog.log(
        actor=actor if getattr(actor, 'pk', None) else None, action=action,
        target_type='fiscal_annulment_request', target_id=req.pk,
        metadata={'identifier': req.document.document_id, 'mechanism': req.mechanism, 'status': req.status,
                  **metadata},
        request=request, company=req.company)


def _artifact(req):
    """What the request created: the RA, the credit note or the baja summary (PR-5); None before it exists."""
    if req.void_communication_id:
        return req.void_communication
    if req.credit_note_id:
        return req.credit_note
    if req.summary_line_id:
        return req.summary_line.summary
    return None


def derived_status(req: FiscalAnnulmentRequest) -> str:
    """The status its artifact says. Without an artifact: what the request already is."""
    if req.summary_line_id:
        summary = req.summary_line.summary
        if summary.status in (SS.SIGNED, SS.SUBMISSION_ERROR) and summary.submitting_since and not summary.ticket:
            return S.SENT
        return STATUS_FROM_SUMMARY[summary.status]
    if req.void_communication_id:
        void = req.void_communication
        if void.status in (VS.SIGNED, VS.SUBMISSION_ERROR) and void.submitting_since and not void.ticket:
            return S.SENT
        return STATUS_FROM_VOID[void.status]
    if req.credit_note_id:
        note = req.credit_note
        if note_by_summary(note):
            return _summary_note_status(note)
        return STATUS_FROM_NOTE[note.status]
    return req.status


def _summary_note_status(note) -> str:
    """
    PR-6 — a boleta's note follows the daily summary that carries it, never its own status (it stays «firmada»):
    unsigned → validation pending; signed and waiting for the summary → ready (the scheduled run sends it); then the
    summary's status. A summary REJECTED released its line: the request is «rechazada» with SUNAT's code until a
    person informs the note again (the machine never resends it), and then it follows the new summary.
    """
    if note.status in (DS.PENDING, DS.GENERATED):
        return S.VALIDATION_PENDING
    if note.status == DS.REJECTED:
        return S.REJECTED
    live, rejected = _note_lines(note)
    if live is None:
        return S.REJECTED if rejected is not None else S.READY_TO_SEND
    summary = live.summary
    if summary.status in (SS.SIGNED, SS.SUBMISSION_ERROR) and summary.submitting_since and not summary.ticket:
        return S.SENT
    if summary.status == SS.GENERATED:
        return S.READY_TO_SEND
    return STATUS_FROM_SUMMARY[summary.status]


def _note_lines(note):
    """
    `(live, last_rejected)` summary lines of a boleta's note. Reads `summary_inclusions` (with their summary), so a
    list that prefetched them asks nothing per row.
    """
    rows = sorted(note.summary_inclusions.all(), key=lambda row: row.pk)
    live = next((row for row in rows if not row.superseded and row.condition_code in ('1', '2')), None)
    rejected = next((row for row in reversed(rows) if row.superseded and row.summary.status == SS.REJECTED), None)
    return live, rejected


def _carrying_summary(note):
    """The summary that carries (or last carried) a boleta's note: its live line's, else the last rejected one."""
    live, rejected = _note_lines(note)
    line = live or rejected
    return line.summary if line is not None else None


#: Statuses a person set (a stop for review, a withdrawal): the artifact never moves them back.
STICKY = frozenset({S.NEEDS_INTERVENTION, S.DISCARDED})


def sync(req: FiscalAnnulmentRequest, *, actor=None, request=None) -> FiscalAnnulmentRequest:
    """Reads the artifact again and moves the request to the status it says, with its event and audit."""
    with transaction.atomic():
        fresh = (FiscalAnnulmentRequest.objects.select_for_update(of=('self',))
                 .select_related('document', 'void_communication', 'credit_note', 'summary_line__summary')
                 .get(pk=req.pk))
        new = derived_status(fresh)
        # A stop for review (or a withdrawal) sticks while the artifact is NOT terminal. SUNAT's final verdict on
        # the artifact always shows (re-review of #507); the intervention code stays on the request and in its
        # events.
        if fresh.status in STICKY and new not in (S.ACCEPTED, S.REJECTED):
            return fresh
        artifact = _artifact(fresh)
        if note_by_summary(fresh.credit_note):
            artifact = _carrying_summary(fresh.credit_note)        # PR-6: SUNAT answers on the summary
        code = getattr(artifact, 'sunat_response_code', '') or ''
        message = getattr(artifact, 'sunat_response_message', '') or ''
        if new == fresh.status and (code, message[:500]) == (fresh.sunat_code, fresh.sunat_message):
            return fresh
        old = fresh.status
        fresh.status = new
        fresh.sunat_code = code[:10]
        fresh.sunat_message = message[:500]
        if new in TERMINAL and fresh.closed_at is None:
            fresh.closed_at = timezone.now()
        fresh.save(update_fields=['status', 'sunat_code', 'sunat_message', 'closed_at', 'updated_at'])
        if new != old:
            _event(fresh, old, new, actor=actor, detail={'sunat_code': fresh.sunat_code})
            _audit(fresh, f'fiscal_annulment_{new}', actor=actor, request=request, sunat_code=fresh.sunat_code)
        return fresh


def intervene(req, code: str, detail: str, *, actor=None, request=None):
    """Stops the request for a person, with a code and the reason. Never sends, never changes the mechanism."""
    with transaction.atomic():
        fresh = FiscalAnnulmentRequest.objects.select_for_update().get(pk=req.pk)
        if fresh.status in STICKY or fresh.status in (S.ACCEPTED, S.REJECTED):
            return fresh
        old = fresh.status
        fresh.status = S.NEEDS_INTERVENTION
        fresh.intervention_code = code
        fresh.blocker_detail = detail[:500]
        fresh.closed_at = fresh.closed_at or timezone.now()
        fresh.save(update_fields=['status', 'intervention_code', 'blocker_detail', 'closed_at', 'updated_at'])
        _event(fresh, old, fresh.status, actor=actor, detail={'code': code, 'refused': detail[:300]})
        _audit(fresh, 'fiscal_annulment_requiere_intervencion', actor=actor, request=request, code=code,
               refused=detail[:300])
    return fresh


# --- create ---------------------------------------------------------------------------------------

def clean_reason(value) -> str:
    text = ' '.join(str(value or '').split())
    if not REASON_MIN <= len(text) <= REASON_MAX:
        raise AnnulmentError(f'El motivo es obligatorio: entre {REASON_MIN} y {REASON_MAX} caracteres.')
    return text


def _same_key(document, request_key, intent):
    """The request this key already made, if it is the same request; a conflict if it is another one."""
    existing = FiscalAnnulmentRequest.objects.filter(
        company=document.company, environment=document.environment, request_key=request_key).first()
    if existing is not None and (existing.document_id != document.pk or existing.intent != intent):
        raise AnnulmentConflict(
            f'La clave {request_key!r} ya se usó para otra solicitud ({existing.document.document_id}). '
            f'Use una clave nueva.', existing=existing)
    return existing


def _clean_expectation(expected) -> dict:
    if not isinstance(expected, dict) or any(not str(expected.get(key) or '').strip() for key in EXPECTATION_KEYS):
        raise AnnulmentError('Falta la decisión que se confirmó (mecanismo, regla y versión de la matriz): vuelva a '
                             'pedir la vista previa y confirme sobre ella.')
    return {key: str(expected[key]).strip() for key in EXPECTATION_KEYS}


def create_request(document: FiscalDocument, *, intent: str, reason: str, request_key: str, confirm: str,
                   actor, expected=None, request=None, today=None) -> tuple[FiscalAnnulmentRequest, bool]:
    """
    The confirmed request: decided, frozen and persisted. Idempotent by `request_key`.

    CONFIRMATION: `confirm` must be the document's identifier, typed by the person (ADR §9).
    WHAT WAS CONFIRMED IS WHAT HAPPENS (review of #512): `expected` is the decision the person saw (mechanism, rule,
    matrix version). It is decided again under the document's lock; a different decision raises `DecisionChanged`
    with the fresh preview, and nothing is created.
    NO DOUBLE ANNULMENT: one open request per document (database constraint), and the decision blocks a document
    already voided, already credited or with a void in flight. A double click with the same key waits on the
    document's lock and gets the request the first click made.
    """
    request_key = str(request_key or '').strip()[:64]
    if not request_key:
        raise AnnulmentError('Falta la clave de idempotencia (request_key).')
    if intent not in rules.INTENTS:
        raise AnnulmentError('Indique qué pasó con la venta: la intención no es válida.')
    reason = clean_reason(reason)
    expected = _clean_expectation(expected)

    existing = _same_key(document, request_key, intent)
    if existing is not None:
        return existing, False
    if str(confirm or '').strip().upper() != document.document_id.upper():
        raise AnnulmentError(f'Para confirmar, escriba el número del comprobante: {document.document_id}.')

    try:
        with transaction.atomic():
            # Serialised with the services that also take this row (credit notes, voids, deliveries).
            FiscalDocument.objects.select_for_update().filter(pk=document.pk).only('pk').first()
            existing = _same_key(document, request_key, intent)
            if existing is not None:
                return existing, False
            open_one = FiscalAnnulmentRequest.objects.filter(
                document=document, status__in=FISCAL_ANNULMENT_OPEN_STATES).first()
            if open_one is not None:
                raise AnnulmentConflict(
                    f'{document.document_id} ya tiene una solicitud abierta '
                    f'({open_one.get_status_display().lower()}): no se pide dos veces.', existing=open_one)
            current = FiscalDocument.objects.get(pk=document.pk)
            facts = collect_facts(current, intent, today=today)
            decision = rules.decide(facts)
            fresh = {'mechanism': decision.mechanism, 'rule': decision.rule, 'matrix_version': rules.MATRIX_VERSION}
            if fresh != expected:
                label = dict(FiscalAnnulmentRequest.MECHANISM_CHOICES).get(decision.mechanism, decision.mechanism)
                raise DecisionChanged(
                    f'La decisión cambió desde la vista previa: ahora corresponde «{label}» '
                    f'(regla {decision.rule}). No se emitió nada; revise y confirme de nuevo.',
                    preview=_preview_payload(current, facts, decision))
            blocked = decision.blocked
            req = FiscalAnnulmentRequest.objects.create(
                company=document.company, branch=getattr(document.order, 'fulfillment_branch', None),
                document=document, environment=document.environment, intent=intent, reason_text=reason,
                request_key=request_key, mechanism=decision.mechanism, decision_rule=decision.rule,
                decision_inputs={**facts.as_dict(), 'matrix_version': rules.MATRIX_VERSION},
                note_reason_code=decision.note_reason_code, blocker_code=decision.blocker_code,
                blocker_detail=decision.detail[:500] if blocked else '',
                status=S.NEEDS_INTERVENTION if blocked else S.REQUESTED,
                closed_at=timezone.now() if blocked else None,
                requested_by=actor if getattr(actor, 'pk', None) else None,
                requested_by_name=_actor_name(actor) or 'sistema')
            _event(req, '', req.status, actor=actor,
                   detail={'mechanism': req.mechanism, 'rule': req.decision_rule, 'blocker': req.blocker_code})
            _audit(req, 'fiscal_annulment_requested', actor=actor, request=request, rule=req.decision_rule,
                   intent=intent, reason=reason, blocker=req.blocker_code)
    except IntegrityError:
        again = _same_key(document, request_key, intent)
        if again is not None:
            return again, False
        raise AnnulmentConflict(f'{document.document_id} ya tiene una solicitud abierta.')
    return req, True


# --- re-checking a void ---------------------------------------------------------------------------

def _customer_evidence(document) -> bool:
    """Evidence that the paper reached the customer (#506, `fiscal_delivery`). Its ABSENCE proves nothing."""
    from .fiscal_delivery import has_customer_evidence

    return has_customer_evidence(document)


def void_refusal(req: FiscalAnnulmentRequest, *, today=None):
    """
    `(code, detail)` when the void can no longer go ahead, or None. EVERY condition of a void, read again on the
    document's row as it is now. The caller holds that row's lock (owner, 2026-12-05: «revalidar antes de firmar o
    enviar»).
    """
    from .fiscal_summary_services import informing_line
    from .fiscal_void_services import _live_note_against

    document = FiscalDocument.objects.defer('cdr_raw', 'cdr_zip').get(pk=req.document_id)
    today = today or timezone.localdate(timezone=timezone.get_default_timezone())
    if _customer_evidence(document):
        return 'delivery_evidence', (f'{document.document_id} tiene evidencia de entrega al cliente: no se da de '
                                     f'baja. REQUIERE REVISIÓN; corresponde una nota de crédito.')
    if document.not_granted_at is None:
        return 'attestation_missing', (f'{document.document_id} ya no tiene la atestación firmada de que no se '
                                       f'entregó. REQUIERE REVISIÓN.')
    if document.document_type == FiscalDocumentType.RECEIPT:
        informed = informing_line(document)
        if informed is None or not informed.summary.is_accepted:
            return 'state_uncertain', (f'{document.document_id} no está informada por un resumen diario aceptado. '
                                       f'REQUIERE REVISIÓN.')
    elif not document.is_accepted:
        return 'state_uncertain', (f'{document.document_id} no está aceptado ante SUNAT («{document.status}»). '
                                   f'REQUIERE REVISIÓN.')
    limit = deadline_for(document)
    if limit is None or today > limit:
        return 'deadline_passed', (f'El plazo para dar de baja {document.document_id} '
                                   f'{"venció el " + limit.isoformat() if limit else "no es demostrable"}. '
                                   f'REQUIERE REVISIÓN; corresponde una nota de crédito.')
    note = _live_note_against(document)
    if note is not None:
        return 'note_in_flight', (f'{document.document_id} tiene la nota {note.document_id} en curso o aceptada: '
                                  f'no se da de baja. REQUIERE REVISIÓN.')
    return None


def _locked_void_check(req, *, actor, request) -> bool:
    """Locks the document row and re-checks the void. False (and the request stopped) if it cannot go ahead."""
    with transaction.atomic():
        FiscalDocument.objects.select_for_update().filter(pk=req.document_id).only('pk').first()
        refusal = void_refusal(req)
        if refusal is None:
            return True
        intervene(req, *refusal, actor=actor, request=request)
        return False


# --- execution ------------------------------------------------------------------------------------

def artifact_key(req: FiscalAnnulmentRequest) -> str:
    """The idempotency key of the RA or the note: derived from the request, so a retry finds the same one."""
    return f'annul-{req.pk}'


def _code_for(exc) -> str:
    text = str(exc).lower()
    if 'plazo' in text:
        return 'deadline_passed'
    if 'otorgad' in text or 'entrega' in text:
        return 'delivery_evidence'
    return 'service_refused'


def prepare(req: FiscalAnnulmentRequest, *, credentials: dict, actor=None, request=None) -> FiscalAnnulmentRequest:
    """
    Creates and signs the artifact through the existing services. IDEMPOTENT: the artifact's key derives from the
    request, so calling it again finds the same RA or note and only signs what is not signed yet.

    A VOID IS RE-CHECKED UNDER THE DOCUMENT'S LOCK RIGHT BEFORE SIGNING, and signed inside that lock (signing is
    local, no network). Any refusal — delivery evidence, deadline, credentials, a service saying no — stops the
    request in `requiere_intervencion` with its code: it never stays open and the mechanism is never changed.
    """
    from .fiscal_config import FiscalConfigError, FiscalNoteSeriesMissing
    from .fiscal_summary_services import FiscalSummaryRunBusy

    req = FiscalAnnulmentRequest.objects.select_related(
        'document', 'void_communication', 'credit_note', 'summary_line__summary').get(pk=req.pk)
    if req.mechanism == rules.MECHANISM_BLOCKED or req.status in TERMINAL or req.status in STICKY:
        return req
    document = req.document
    try:
        if req.mechanism == rules.MECHANISM_SUMMARY_VOID:
            if req.summary_line_id is None:
                _prepare_summary_void(req, credentials, actor=actor, request=request)
        elif req.mechanism == rules.MECHANISM_RA:
            from .fiscal_void_services import create_void_communication, sign_void_communication

            void = req.void_communication or create_void_communication(
                document.company, targets=[(document, req.reason_text)], environment=document.environment,
                request_key=artifact_key(req))
            if req.void_communication_id is None:
                FiscalAnnulmentRequest.objects.filter(pk=req.pk).update(void_communication=void)
            if not void.signed_xml:
                with transaction.atomic():
                    FiscalDocument.objects.select_for_update().filter(pk=document.pk).only('pk').first()
                    refusal = void_refusal(req)
                    if refusal is not None:
                        return intervene(req, *refusal, actor=actor, request=request)
                    sign_void_communication(void, key_pem=credentials['key_pem'], cert_pem=credentials['cert_pem'],
                                            credentials_environment=credentials.get('environment'))
        else:
            from .fiscal_note_services import create_fiscal_note, sign_fiscal_note

            note = req.credit_note
            if note is None:
                note, _created = create_fiscal_note(
                    document, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code=req.note_reason_code,
                    reason_description=req.reason_text, request_key=artifact_key(req),
                    credentials_environment=credentials.get('environment'))
                FiscalAnnulmentRequest.objects.filter(pk=req.pk).update(credit_note=note)
            if not note.signed_xml:
                sign_fiscal_note(note, key_pem=credentials['key_pem'], cert_pem=credentials['cert_pem'],
                                 credentials_environment=credentials.get('environment'))
    except FiscalSummaryRunBusy:
        # PR-5: another summary run (scheduled or manual) holds the company's lock. Nothing was built; the request
        # stays as it is and `check` tries again.
        return FiscalAnnulmentRequest.objects.get(pk=req.pk)
    except FiscalNoteSeriesMissing as exc:
        # PR-6: the B series was removed after the decision. Nothing was numbered.
        return intervene(req, exc.code, str(exc), actor=actor, request=request)
    except FiscalConfigError as exc:
        return intervene(req, 'credentials_refused', str(exc), actor=actor, request=request)
    except FiscalError as exc:
        return intervene(req, _code_for(exc), str(exc), actor=actor, request=request)
    return sync(req, actor=actor, request=request)


def _prepare_summary_void(req, credentials, *, actor, request) -> None:
    """
    PR-5 — the boleta's baja summary, generated AND signed at once, through the summary service, inside the
    company's summary-run lock (the scheduled `fiscal_daily_summary_auto` and the manual command take the same one:
    the two never build summaries at the same time) and under the boleta's row lock, right after re-checking every
    condition of the void. DECIDED: the engine builds its own summary now, instead of leaving a queued line for the
    23:30 run — the request reaches «aceptada» only when THAT summary is accepted, the scheduled run never sends a
    baja summary (`fiscal_daily_summary.is_resumable`), and the void's conditions are re-read by its own request right
    before sending. A busy lock leaves the request as it is; `check` tries again.
    """
    from .fiscal_summary_services import create_void_summary, summary_run_lock

    with summary_run_lock(req.company):
        with transaction.atomic():
            FiscalDocument.objects.select_for_update().filter(pk=req.document_id).only('pk').first()
            # Review of #514: the request itself, under the boleta's lock (the order a withdrawal takes too). A
            # request withdrawn — or prepared by another call — meanwhile gets nothing built.
            current = FiscalAnnulmentRequest.objects.select_for_update().get(pk=req.pk)
            if current.status not in (S.REQUESTED, S.VALIDATION_PENDING) or current.summary_line_id:
                return
            refusal = void_refusal(req)
            if refusal is not None:
                intervene(req, *refusal, actor=actor, request=request)
                return
            line = create_void_summary(
                FiscalDocument.objects.get(pk=req.document_id), key_pem=credentials['key_pem'],
                cert_pem=credentials['cert_pem'], credentials_environment=credentials.get('environment'))
            FiscalAnnulmentRequest.objects.filter(pk=req.pk).update(summary_line=line)
            _audit(req, 'fiscal_annulment_summary_void_created', actor=actor, request=request,
                   summary=line.summary.identifier)


def send(req: FiscalAnnulmentRequest, provider, *, actor=None, request=None) -> FiscalAnnulmentRequest:
    """
    Sends a prepared artifact with the existing senders (claim → network → finalize). Never twice blindly.

    A VOID IS RE-CHECKED UNDER THE DOCUMENT'S LOCK RIGHT BEFORE IT IS HANDED TO THE SENDER: a delivery being
    recorded makes the send wait, and one already recorded stops it for review. (With PR-4 the sender re-reads the
    delivery under the same lock inside its own claim, which closes the last gap.)
    """
    from .fiscal_services import FiscalSubmissionInProgress, FiscalSubmissionUncertain
    from .fiscal_summary_services import FiscalSummaryInProgress, FiscalSummaryInterrupted
    from .fiscal_void_services import FiscalVoidInProgress, FiscalVoidInterrupted

    req = FiscalAnnulmentRequest.objects.select_related(
        'void_communication', 'credit_note', 'summary_line__summary').get(pk=req.pk)
    if req.status != S.READY_TO_SEND:
        return req
    try:
        if req.summary_line_id:
            from .fiscal_summary_services import FiscalVoidSummaryBlocked, submit_daily_summary

            # Review of #514: the void's gate runs INSIDE the send's claim, under the boleta and summary locks
            # (`submit_daily_summary`): one lock scope for the checks and the claim.
            try:
                submit_daily_summary(req.summary_line.summary, provider, actor=actor)
            except FiscalVoidSummaryBlocked as exc:
                return intervene(req, exc.code, str(exc), actor=actor, request=request)
        elif req.void_communication_id:
            from .fiscal_void_services import submit_void_communication

            if not _locked_void_check(req, actor=actor, request=request):
                return FiscalAnnulmentRequest.objects.get(pk=req.pk)
            submit_void_communication(req.void_communication, provider, actor=actor)
        elif req.credit_note_id and note_by_summary(req.credit_note):
            pass                    # PR-6: the daily summary informs it (`fiscal_daily_summary_auto`); never alone
        elif req.credit_note_id:
            from .fiscal_services import submit_fiscal_document

            submit_fiscal_document(req.credit_note, provider)
    except (FiscalVoidInProgress, FiscalSubmissionInProgress, FiscalSummaryInProgress):
        pass                                   # another send holds it: read it as it is
    except (FiscalVoidInterrupted, FiscalSubmissionUncertain, FiscalSummaryInterrupted):
        pass                                   # now uncertain: `sync` says so, nothing is resent
    except FiscalError as exc:
        return intervene(req, _code_for(exc), str(exc), actor=actor, request=request)
    return sync(req, actor=actor, request=request)


def settle_stale_send(req: FiscalAnnulmentRequest, *, actor=None, request=None) -> FiscalAnnulmentRequest:
    """
    A send that started and never finished (`enviada` past the window) may have reached SUNAT: it becomes uncertain
    through #497's helper, and from there it is reconciled, never resent.
    """
    from .fiscal_summary_services import CLAIM_INTERRUPTED, claim_state, settle_interrupted_claim
    from .fiscal_void_services import _SUBMITTABLE_STATES, _VOID_INTERRUPTED_ACTION
    from .models import FiscalVoidCommunication

    req = FiscalAnnulmentRequest.objects.select_related('void_communication', 'summary_line__summary').get(pk=req.pk)
    void = req.void_communication
    if req.summary_line_id and claim_state(req.summary_line.summary) == CLAIM_INTERRUPTED:
        from .fiscal_summary_services import _SUBMITTABLE_STATES as SUMMARY_SUBMITTABLE
        from .fiscal_summary_services import _SUMMARY_INTERRUPTED_ACTION
        from .models import FiscalDailySummary

        settle_interrupted_claim(
            FiscalDailySummary, req.summary_line.summary_id, submittable=SUMMARY_SUBMITTABLE,
            unknown_status=SS.SUBMISSION_UNKNOWN, action=_SUMMARY_INTERRUPTED_ACTION,
            target_type='fiscal_daily_summary', actor=actor)
    if void is not None and claim_state(void) == CLAIM_INTERRUPTED:
        settle_interrupted_claim(
            FiscalVoidCommunication, void.pk, submittable=_SUBMITTABLE_STATES,
            unknown_status=VS.SUBMISSION_UNKNOWN, action=_VOID_INTERRUPTED_ACTION,
            target_type='fiscal_void_communication', actor=actor)
    return sync(req, actor=actor, request=request)


def poll(req: FiscalAnnulmentRequest, provider, *, actor=None, request=None) -> FiscalAnnulmentRequest:
    """
    Asks SUNAT what happened: the RA's ticket (`getStatus`), or the note's CDR (`getStatusCdr`, reconciliation).
    Never resends: an uncertain send is reconciled, not repeated.
    """
    req = FiscalAnnulmentRequest.objects.select_related(
        'void_communication', 'credit_note', 'summary_line__summary').get(pk=req.pk)
    if req.summary_line_id and req.summary_line.summary.ticket:
        from .fiscal_summary_services import poll_daily_summary

        poll_daily_summary(req.summary_line.summary, provider, actor=actor)
    elif req.void_communication_id and req.void_communication.ticket:
        from .fiscal_void_services import poll_void_communication

        poll_void_communication(req.void_communication, provider, actor=actor)
    elif req.credit_note_id and note_by_summary(req.credit_note):
        # PR-6: the ticket of the summary that carries the note (`getStatus`, never a resend).
        summary = _carrying_summary(req.credit_note)
        if summary is not None and summary.ticket and summary.status == SS.SUBMITTED:
            from .fiscal_summary_services import poll_daily_summary

            poll_daily_summary(summary, provider, actor=actor)
    elif req.credit_note_id and derived_status(req) in (S.AWAITING_RESPONSE, S.UNCERTAIN):
        from .fiscal_services import reconcile_fiscal_document

        reconcile_fiscal_document(req.credit_note, provider)
    return sync(req, actor=actor, request=request)


# --- withdraw -------------------------------------------------------------------------------------

_UNSET = object()


def withdraw_refusal(req: FiscalAnnulmentRequest, *, void=_UNSET, note=_UNSET, summary=_UNSET) -> str | None:
    """
    Why this request cannot be withdrawn, or None. ONE rule for the withdrawal itself (under its locks, with the rows
    it locked) and for the `can_withdraw` the screen reads: what may have reached SUNAT is reconciled, never withdrawn.
    """
    if req.status in (S.ACCEPTED, S.REJECTED, S.DISCARDED):
        return f'La solicitud ya está «{req.get_status_display().lower()}».'
    if (req.status == S.NEEDS_INTERVENTION and not req.void_communication_id and not req.credit_note_id
            and not req.summary_line_id):
        # Closed when it stopped (a block, or a refusal before any artifact existed): nothing binds the document.
        return ('La solicitud ya está cerrada y no tiene documento enlazado: no hay nada que retirar. Cuando se '
                'resuelva lo indicado, se pide una nueva.')
    void = req.void_communication if void is _UNSET else void
    note = req.credit_note if note is _UNSET else note
    if void is not None and (void.ticket or void.submitting_since
                             or void.status not in (VS.GENERATED, VS.SIGNED, VS.SUBMISSION_ERROR)):
        return f'La comunicación {void.identifier} pudo llegar a SUNAT: no se retira, se consulta.'
    if note is not None and note.status not in (DS.PENDING, DS.GENERATED):
        return f'La nota {note.document_id} ya está firmada: se envía o la decide el contador, no se retira.'
    if summary is _UNSET:
        summary = req.summary_line.summary if req.summary_line_id else None
    if summary is not None and (summary.ticket or summary.submitting_since
                                or summary.status not in (SS.GENERATED, SS.SIGNED, SS.SUBMISSION_ERROR)):
        return f'El resumen {summary.identifier} pudo llegar a SUNAT: no se retira, se consulta.'
    return None


def allowed_actions(req: FiscalAnnulmentRequest) -> dict:
    """
    What the screen may offer (ADR §9.3): the same conditions the endpoints apply, never a second opinion.

    `can_check` — `check/` would do something: resume a safe step of an open request (sign, send what was never
    transmitted, settle a stale send) or ask SUNAT about a sent artifact, also after a stop for review. A blocked
    decision has nothing to check. `can_withdraw` — `withdraw/` would accept it (`withdraw_refusal`).
    The capability (`sales.fiscal.annul`) is still the caller's, checked by each endpoint.
    """
    can_check = req.mechanism != rules.MECHANISM_BLOCKED and (
        req.status in FISCAL_ANNULMENT_OPEN_STATES
        or (req.status == S.NEEDS_INTERVENTION and derived_status(req) in (S.AWAITING_RESPONSE, S.UNCERTAIN)))
    return {'can_check': bool(can_check), 'can_withdraw': withdraw_refusal(req) is None}


def withdraw(req: FiscalAnnulmentRequest, *, reason: str, actor, request=None) -> FiscalAnnulmentRequest:
    """
    A person withdraws a request that NOTHING sent to SUNAT, with a reason (ADR §5, `descartada`), and the document
    is free for a new request — which may then choose the credit note.

    - A void that was never transmitted (no ticket; generated, signed or provably not sent) has its lines
      superseded, as a rejected one: it no longer binds the document and can never be sent. ITS RA NUMBER STAYS
      SPENT, documented in the event and the audit.
    - A credit note still GENERATED (never signed) becomes dead (`fiscal_note_services._dead_unsigned_note_q`): it
      blocks nothing and is never signed. Its number stays spent and unsent; the accountant decides what to record.
    - Anything that may have reached SUNAT (a ticket, an uncertain send, a signed note) is refused: it is
      reconciled, never withdrawn.
    """
    from .models import FiscalVoidCommunicationDocument

    from .models import FiscalVoidCommunication

    reason = clean_reason(reason)
    with transaction.atomic():
        FiscalDocument.objects.select_for_update().filter(pk=req.document_id).only('pk').first()
        fresh = (FiscalAnnulmentRequest.objects.select_for_update(of=('self',))
                 .select_related('void_communication', 'credit_note', 'document', 'summary_line').get(pk=req.pk))
        detail = {'reason': reason}
        note = fresh.credit_note
        # The RA row itself, under the lock its sender's claim takes: a send that already claimed it (or got a
        # ticket) wins and the withdrawal is refused; once superseded here, the sender re-reads it and refuses.
        void = (FiscalVoidCommunication.objects.select_for_update().get(pk=fresh.void_communication_id)
                if fresh.void_communication_id else None)
        summary = None
        if fresh.summary_line_id:
            # PR-5: the baja summary row, under the lock its sender's claim takes (as the RA above).
            from .models import FiscalDailySummary

            summary = FiscalDailySummary.objects.select_for_update().get(pk=fresh.summary_line.summary_id)
        refusal = withdraw_refusal(fresh, void=void, note=note, summary=summary)
        if refusal is not None:
            raise AnnulmentConflict(refusal)
        if summary is not None:
            from .models import FiscalDailySummaryDocument

            FiscalDailySummaryDocument.objects.filter(summary=summary).update(superseded=True)
            detail.update(summary=summary.identifier, spent_number=True)
        if void is not None:
            FiscalVoidCommunicationDocument.objects.filter(void_communication=void).update(superseded=True)
            detail.update(void=void.identifier, spent_number=True)
        if note is not None:
            detail.update(credit_note=note.document_id, spent_number=True)
        old = fresh.status
        fresh.status = S.DISCARDED
        fresh.closed_at = timezone.now()
        fresh.save(update_fields=['status', 'closed_at', 'updated_at'])
        _event(fresh, old, fresh.status, actor=actor, detail=detail)
        _audit(fresh, 'fiscal_annulment_withdrawn', actor=actor, request=request, **detail)
    return fresh


def _original(document: FiscalDocument) -> dict:
    """The document the request is about, as it stands now: what the screen shows, nothing it must compute."""
    from .accounting.fiscal_states import state

    sunat = state(document)
    return {
        'id': document.pk,
        'order_id': document.order_id,
        'identifier': document.document_id,
        'document_type_label': document.get_document_type_display(),
        'customer_legal_name': document.customer_legal_name,
        'currency': document.currency,
        'total': str(document.total),
        'issued_at': document.issued_at,
        'sunat_state': {'code': sunat['code'], 'label': sunat['label']},
        'has_xml': bool(document.signed_xml),
        'has_cdr': bool(document.cdr_xml),
    }


def payload(req: FiscalAnnulmentRequest) -> dict:
    artifact = None
    if req.void_communication_id:
        void = req.void_communication
        artifact = {'type': 'ra', 'id': req.void_communication_id, 'identifier': void.identifier,
                    'status': void.status, 'status_label': void.get_status_display(), 'ticket': void.ticket,
                    'has_xml': bool(void.signed_xml), 'has_cdr': bool(void.cdr_xml)}
    elif req.credit_note_id:
        note = req.credit_note
        artifact = {'type': 'credit_note', 'id': req.credit_note_id, 'identifier': note.document_id,
                    'status': note.status, 'status_label': note.get_status_display(),
                    'has_xml': bool(note.signed_xml), 'has_cdr': bool(note.cdr_xml)}
        if note_by_summary(note):
            # PR-6: the summary that carries it (or last carried it), which is what SUNAT answers.
            summary = _carrying_summary(note)
            artifact['summary'] = None if summary is None else {
                'id': summary.pk, 'identifier': summary.identifier, 'status': summary.status,
                'status_label': summary.get_status_display(), 'ticket': summary.ticket}
    elif req.summary_line_id:
        summary = req.summary_line.summary
        artifact = {'type': 'rc_void', 'id': summary.pk, 'identifier': summary.identifier,
                    'status': summary.status, 'status_label': summary.get_status_display(), 'ticket': summary.ticket,
                    'condition_code': '3', 'has_xml': bool(summary.signed_xml), 'has_cdr': bool(summary.cdr_xml)}
    return {
        'id': req.pk,
        'document_id': req.document_id,
        'identifier': req.document.document_id,
        'document': _original(req.document),
        'environment': req.environment,
        'intent': req.intent,
        'intent_label': rules.INTENTS.get(req.intent, req.intent),
        'reason': req.reason_text,
        'request_key': req.request_key,
        'mechanism': req.mechanism,
        'mechanism_label': mechanism_label(req.mechanism, req.document),
        'rule': req.decision_rule,
        'note_reason_code': req.note_reason_code,
        'blocker_code': req.blocker_code,
        'blocker_detail': req.blocker_detail,
        'intervention_code': req.intervention_code,
        'status': req.status,
        'status_label': req.get_status_display(),
        'is_annulled': req.status == S.ACCEPTED,
        'sunat_code': req.sunat_code,
        'sunat_message': req.sunat_message,
        'artifact': artifact,
        'actions': allowed_actions(req),
        'requested_by': req.requested_by_name,
        'created_at': req.created_at,
        'closed_at': req.closed_at,
        'events': [{'sequence': e.sequence, 'from': e.from_status, 'to': e.to_status, 'by': e.actor_name,
                    'at': e.created_at, 'detail': e.detail} for e in req.events.all()],
    }


def sync_for_summary(summary) -> None:
    """
    After SUNAT's verdict on a summary: every request whose artifact it carried (a boleta's note, PR-6, or a baja
    line, PR-5) follows it at once, without waiting for a person to press «Consultar». Called by
    `fiscal_summary_services._apply_summary_cdr` once its transaction committed.
    """
    from .models import FiscalDailySummaryDocument

    lines = FiscalDailySummaryDocument.objects.filter(summary=summary)
    pks = set(FiscalAnnulmentRequest.objects.filter(credit_note__in=lines.values('document_id'))
              .values_list('pk', flat=True))
    pks |= set(FiscalAnnulmentRequest.objects.filter(summary_line__in=lines).values_list('pk', flat=True))
    for pk in sorted(pks):
        sync(FiscalAnnulmentRequest(pk=pk))
