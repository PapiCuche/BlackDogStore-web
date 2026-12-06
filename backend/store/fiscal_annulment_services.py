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
    FiscalVoidStatus as VS,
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
TERMINAL = frozenset({S.ACCEPTED, S.REJECTED, S.NEEDS_INTERVENTION})


class AnnulmentError(FiscalError):
    """A request that cannot be accepted as asked (400)."""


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
    from .fiscal_void_services import void_deadline

    lima = timezone.get_default_timezone()
    today = today or timezone.localdate(timezone=lima)
    live = live_full_credit_note(document) if document.document_type == FiscalDocumentType.INVOICE else None
    return rules.Facts(
        document_type=document.document_type,
        series=document.series,
        environment=document.environment,
        state=state(document)['code'],
        intent=intent,
        issue_date=timezone.localtime(document.issued_at, lima).date(),
        today=today,
        void_deadline=void_deadline(document),
        granted=document.granted_at is not None,
        attested_not_granted=document.not_granted_at is not None,
        has_accepted_note=FiscalDocument.objects.filter(
            original_document=document, status__in=(DS.ACCEPTED, DS.ACCEPTED_WITH_OBSERVATION)).exists(),
        live_credit_note=live.document_id if live is not None else '',
        live_credit_note_unsigned=live is not None and live.status in _UNSIGNED_STATES,
        global_discount=(document.document_type == FiscalDocumentType.INVOICE
                         and _declares_global_discount(document)),
    )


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
    decision = rules.decide(facts)
    emits = ''
    if decision.mechanism == rules.MECHANISM_RA:
        emits = f'Comunicación de baja de {document.document_id}'
    elif decision.mechanism == rules.MECHANISM_CREDIT_NOTE:
        emits = (f'Nota de crédito motivo {decision.note_reason_code} por {document.currency} {document.total} '
                 f'sobre {document.document_id}')
    return {
        'document_id': document.pk,
        'identifier': document.document_id,
        'environment': document.environment,
        'intent': intent,
        'mechanism': decision.mechanism,
        'rule': decision.rule,
        'note_reason_code': decision.note_reason_code,
        'blocker_code': decision.blocker_code,
        'detail': decision.detail,
        'emits': emits,
        'void_deadline': facts.void_deadline.isoformat() if facts.void_deadline else None,
        'facts': facts.as_dict(),
        'consequences': consequences(document),
        'never': ['No devuelve dinero.', 'No repone stock ni mueve el Kardex.',
                  'No cambia la comisión ni cancela el pedido.', 'No borra el comprobante.'],
        'email_copy': 'Cuando SUNAT la acepte, sale la copia interna por correo (si la empresa la configuró).',
        'confirm_with': document.document_id,
        'matrix_version': rules.MATRIX_VERSION,
    }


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


def derived_status(req: FiscalAnnulmentRequest) -> str:
    """The status its artifact says. Without an artifact: what the request already is."""
    if req.void_communication_id:
        void = req.void_communication
        if void.status in (VS.SIGNED, VS.SUBMISSION_ERROR) and void.submitting_since and not void.ticket:
            return S.SENT
        return STATUS_FROM_VOID[void.status]
    if req.credit_note_id:
        return STATUS_FROM_NOTE[req.credit_note.status]
    return req.status


def sync(req: FiscalAnnulmentRequest, *, actor=None, request=None) -> FiscalAnnulmentRequest:
    """Reads the artifact again and moves the request to the status it says, with its event and audit."""
    with transaction.atomic():
        fresh = (FiscalAnnulmentRequest.objects.select_for_update(of=('self',))
                 .select_related('document', 'void_communication', 'credit_note').get(pk=req.pk))
        new = derived_status(fresh)
        artifact = fresh.void_communication or fresh.credit_note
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


def _intervene(req, detail: str, *, actor=None, request=None):
    with transaction.atomic():
        fresh = FiscalAnnulmentRequest.objects.select_for_update().get(pk=req.pk)
        old = fresh.status
        fresh.status = S.NEEDS_INTERVENTION
        fresh.blocker_detail = detail[:500]
        fresh.closed_at = fresh.closed_at or timezone.now()
        fresh.save(update_fields=['status', 'blocker_detail', 'closed_at', 'updated_at'])
        _event(fresh, old, fresh.status, actor=actor, detail={'refused': detail[:300]})
        _audit(fresh, 'fiscal_annulment_requiere_intervencion', actor=actor, request=request, refused=detail[:300])
    return fresh


# --- create ---------------------------------------------------------------------------------------

def clean_reason(value) -> str:
    text = ' '.join(str(value or '').split())
    if not REASON_MIN <= len(text) <= REASON_MAX:
        raise AnnulmentError(f'El motivo es obligatorio: entre {REASON_MIN} y {REASON_MAX} caracteres.')
    return text


def create_request(document: FiscalDocument, *, intent: str, reason: str, request_key: str, confirm: str,
                   actor, request=None, today=None) -> tuple[FiscalAnnulmentRequest, bool]:
    """
    The confirmed request: decided, frozen and persisted. Idempotent by `request_key`.

    CONFIRMATION: `confirm` must be the document's identifier, typed by the person (ADR §9).
    NO DOUBLE ANNULMENT: one open request per document (database constraint), and the decision blocks a document
    already voided, already credited or with a void in flight.
    """
    request_key = str(request_key or '').strip()[:64]
    if not request_key:
        raise AnnulmentError('Falta la clave de idempotencia (request_key).')
    if intent not in rules.INTENTS:
        raise AnnulmentError('Indique qué pasó con la venta: la intención no es válida.')
    reason = clean_reason(reason)

    existing = FiscalAnnulmentRequest.objects.filter(
        company=document.company, environment=document.environment, request_key=request_key).first()
    if existing is not None:
        if existing.document_id != document.pk or existing.intent != intent:
            raise AnnulmentConflict(
                f'La clave {request_key!r} ya se usó para otra solicitud ({existing.document.document_id}). '
                f'Use una clave nueva.', existing=existing)
        return existing, False

    if str(confirm or '').strip().upper() != document.document_id.upper():
        raise AnnulmentError(f'Para confirmar, escriba el número del comprobante: {document.document_id}.')

    facts = collect_facts(document, intent, today=today)
    decision = rules.decide(facts)
    blocked = decision.blocked
    try:
        with transaction.atomic():
            # Serialised with the services that also take this row (credit notes, voids).
            FiscalDocument.objects.select_for_update().filter(pk=document.pk).only('pk').first()
            open_one = FiscalAnnulmentRequest.objects.filter(
                document=document, status__in=FISCAL_ANNULMENT_OPEN_STATES).first()
            if open_one is not None:
                raise AnnulmentConflict(
                    f'{document.document_id} ya tiene una solicitud abierta '
                    f'({open_one.get_status_display().lower()}): no se pide dos veces.', existing=open_one)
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
        # The same key won a race: that request is this one.
        again = FiscalAnnulmentRequest.objects.filter(
            company=document.company, environment=document.environment, request_key=request_key).first()
        if again is not None and again.document_id == document.pk and again.intent == intent:
            return again, False
        raise AnnulmentConflict(f'{document.document_id} ya tiene una solicitud abierta.')
    return req, True


# --- execution ------------------------------------------------------------------------------------

def artifact_key(req: FiscalAnnulmentRequest) -> str:
    """The idempotency key of the RA or the note: derived from the request, so a retry finds the same one."""
    return f'annul-{req.pk}'


def prepare(req: FiscalAnnulmentRequest, *, credentials: dict, actor=None, request=None) -> FiscalAnnulmentRequest:
    """
    Creates and signs the artifact through the existing services. IDEMPOTENT: the artifact's key derives from the
    request, so calling it again finds the same RA or note and only signs what is not signed yet. A refusal of the
    services (eligibility changed, deadline passed meanwhile) leaves the request in `requiere_intervencion`: the
    mechanism is never changed silently.
    """
    from .fiscal_config import FiscalConfigError

    req = FiscalAnnulmentRequest.objects.select_related('document').get(pk=req.pk)
    if req.mechanism == rules.MECHANISM_BLOCKED or req.status in TERMINAL:
        return req
    document = req.document
    try:
        if req.mechanism == rules.MECHANISM_RA:
            from .fiscal_void_services import create_void_communication, sign_void_communication

            void = req.void_communication or create_void_communication(
                document.company, targets=[(document, req.reason_text)], environment=document.environment,
                request_key=artifact_key(req))
            if req.void_communication_id is None:
                FiscalAnnulmentRequest.objects.filter(pk=req.pk).update(void_communication=void)
            if not void.signed_xml:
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
    except FiscalConfigError:
        raise
    except FiscalError as exc:
        req.refresh_from_db()
        if req.void_communication_id is None and req.credit_note_id is None:
            return _intervene(req, str(exc), actor=actor, request=request)
        raise
    return sync(req, actor=actor, request=request)


def send(req: FiscalAnnulmentRequest, provider, *, actor=None, request=None) -> FiscalAnnulmentRequest:
    """Sends a prepared artifact with the existing senders (claim → network → finalize). Never twice blindly."""
    req = FiscalAnnulmentRequest.objects.select_related('void_communication', 'credit_note').get(pk=req.pk)
    if req.status != S.READY_TO_SEND:
        return req
    if req.void_communication_id:
        from .fiscal_void_services import submit_void_communication

        submit_void_communication(req.void_communication, provider, actor=actor)
    elif req.credit_note_id:
        from .fiscal_services import submit_fiscal_document

        submit_fiscal_document(req.credit_note, provider)
    return sync(req, actor=actor, request=request)


def poll(req: FiscalAnnulmentRequest, provider, *, actor=None, request=None) -> FiscalAnnulmentRequest:
    """
    Asks SUNAT what happened: the RA's ticket (`getStatus`), or the note's CDR (`getStatusCdr`, reconciliation).
    Never resends: an uncertain send is reconciled, not repeated.
    """
    req = FiscalAnnulmentRequest.objects.select_related('void_communication', 'credit_note').get(pk=req.pk)
    if req.void_communication_id and req.void_communication.ticket:
        from .fiscal_void_services import poll_void_communication

        poll_void_communication(req.void_communication, provider, actor=actor)
    elif req.credit_note_id and req.status in (S.AWAITING_RESPONSE, S.UNCERTAIN):
        from .fiscal_services import reconcile_fiscal_document

        reconcile_fiscal_document(req.credit_note, provider)
    return sync(req, actor=actor, request=request)


def payload(req: FiscalAnnulmentRequest) -> dict:
    artifact = None
    if req.void_communication_id:
        artifact = {'type': 'ra', 'id': req.void_communication_id,
                    'identifier': req.void_communication.identifier,
                    'status': req.void_communication.status, 'ticket': req.void_communication.ticket}
    elif req.credit_note_id:
        artifact = {'type': 'credit_note', 'id': req.credit_note_id,
                    'identifier': req.credit_note.document_id, 'status': req.credit_note.status}
    return {
        'id': req.pk,
        'document_id': req.document_id,
        'identifier': req.document.document_id,
        'environment': req.environment,
        'intent': req.intent,
        'reason': req.reason_text,
        'request_key': req.request_key,
        'mechanism': req.mechanism,
        'mechanism_label': req.get_mechanism_display(),
        'rule': req.decision_rule,
        'note_reason_code': req.note_reason_code,
        'blocker_code': req.blocker_code,
        'blocker_detail': req.blocker_detail,
        'status': req.status,
        'status_label': req.get_status_display(),
        'is_annulled': req.status == S.ACCEPTED,
        'sunat_code': req.sunat_code,
        'sunat_message': req.sunat_message,
        'artifact': artifact,
        'requested_by': req.requested_by_name,
        'created_at': req.created_at,
        'closed_at': req.closed_at,
        'events': [{'sequence': e.sequence, 'from': e.from_status, 'to': e.to_status, 'by': e.actor_name,
                    'at': e.created_at, 'detail': e.detail} for e in req.events.all()],
    }
