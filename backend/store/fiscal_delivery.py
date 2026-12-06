"""
FISCAL-ANNUL-01 · PR-4 — what happened to a fiscal paper, and when it counts as DELIVERED («otorgado»).

THE OWNER'S RULE (2026-12-05). DELIVERED means reliable evidence that the paper was made available to the customer or
actually handed over. Downloading, printing or viewing it inside the shop is not. Six events, kept apart, all in
`AdminAuditLog` with the company (no migration: the events ARE audit actions; the grant reuses the document's
`granted_*` fields and `FiscalGrantMethod`):

  DOCUMENT_GENERATED              issuing it (the existing `fiscal_document_*` actions of issuing and sending).
  DOCUMENT_DOWNLOADED_INTERNAL    PDF A4 / 80 mm, XML or CDR downloaded by staff or the accountant. Not a delivery.
  DOCUMENT_PRINTED                the ESC/POS ticket confirmed printed by the agent. Not a delivery by itself.
  DOCUMENT_DELIVERED_TO_CUSTOMER  the till confirms the ticket was handed over («Entregado al cliente»). GRANT.
  DOCUMENT_SENT_TO_CUSTOMER       the PDF e-mailed to the CUSTOMER'S OWN address and accepted by the mail service.
                                  GRANT through the electronic channel: the evidence says «accepted by SMTP», never
                                  «received» (`smtp_accepted: true`, `effective_delivery: false`).
  DOCUMENT_ACCESSED_BY_CUSTOMER   the authenticated customer downloaded it from their own account. GRANT. There is NO
                                  customer-facing download of fiscal documents today (checked 2026-12-05: the customer
                                  order endpoints serve no fiscal PDF), so nothing records it yet; the event and its
                                  grant are ready for when one exists.

Only the three customer events grant, and only they close the void (RA) gate. A copy to the company's own fiscal
mailbox (#499), to its notification address or to one of its staff is internal.

THE «NO OTORGADO» ATTESTATION. A person's signed word, audited. It can never hide evidence: with any customer event on
record it is refused (`attest_not_granted`), and an event that arrives AFTER it never erases it either — no automatic
signal supersedes a person's statement. The event is recorded, the contradiction is flagged for a person
(`DOCUMENT_DELIVERY_CONTRADICTION`, «requiere revisión»), and the void gate refuses: the evidence wins at the gate
while the attestation stays on record for the review.

NEVER BLOCKS. Printing, downloading or sending is what the person asked for: a failure to record is logged and the
action goes on.
"""
from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from .models import AdminAuditLog, FiscalDocument, FiscalGrantMethod

logger = logging.getLogger(__name__)

DOCUMENT_GENERATED = 'fiscal_document_generated'
DOCUMENT_DOWNLOADED_INTERNAL = 'fiscal_document_downloaded_internal'
DOCUMENT_PRINTED = 'fiscal_document_printed'
DOCUMENT_DELIVERED_TO_CUSTOMER = 'fiscal_document_delivered_to_customer'
DOCUMENT_SENT_TO_CUSTOMER = 'fiscal_document_sent_to_customer'
DOCUMENT_ACCESSED_BY_CUSTOMER = 'fiscal_document_accessed_by_customer'
#: Not delivery events: what the till said when the paper did NOT go to the customer, an e-mail to another address,
#: and an event that contradicts a «no otorgado» attestation or arrives while a void is in flight.
DOCUMENT_NOT_DELIVERED_REPORTED = 'fiscal_document_not_delivered_reported'
DOCUMENT_SENT_TO_OTHER_ADDRESS = 'fiscal_document_sent_to_other_address'
DOCUMENT_DELIVERY_CONTRADICTION = 'fiscal_document_delivery_contradiction'

#: The customer events that GRANT, and the channel each grants through.
GRANTING_EVENTS = {
    DOCUMENT_DELIVERED_TO_CUSTOMER: FiscalGrantMethod.POS_PRINT,
    DOCUMENT_SENT_TO_CUSTOMER: FiscalGrantMethod.EMAIL,
    DOCUMENT_ACCESSED_BY_CUSTOMER: FiscalGrantMethod.ECOMMERCE_PORTAL,
}


def _actor(actor):
    return actor if getattr(actor, 'pk', None) else None


def _audit(document, action, *, actor=None, request=None, **metadata):
    AdminAuditLog.log(
        actor=_actor(actor), action=action, target_type='fiscal_document', target_id=document.pk,
        metadata={'identifier': document.document_id, **metadata}, request=request, company=document.company)


def log_event(document, event: str, *, actor=None, request=None, **evidence) -> None:
    """An internal event (download, print, other address): audited, never a grant. Never raises."""
    try:
        _audit(document, event, actor=actor, request=request, **evidence)
    except Exception:
        logger.exception('No se pudo registrar %s de %s', event, getattr(document, 'pk', None))


def has_customer_evidence(document) -> bool:
    """A grant on the document, or any customer event on record. What the void gate and the attestation read."""
    if document.granted_at is not None:
        return True
    return AdminAuditLog.objects.filter(
        target_type='fiscal_document', target_id=str(document.pk), action__in=tuple(GRANTING_EVENTS)).exists()


def record_customer_event(document, event: str, *, actor=None, request=None, evidence: dict | None = None) -> bool:
    """
    A customer event (delivered, sent, accessed): audited and, when nothing contradicts it, the document's grant.
    Returns whether it granted now. Never raises.

    - FIRST GRANT WINS: an already granted document keeps its date and channel; the event is still audited.
    - A «NO OTORGADO» ATTESTATION IS NEVER ERASED: the event is audited, the contradiction flagged for review, no
      grant written. `has_customer_evidence` still sees the event, so the void gate refuses.
    - DURING A VOID: an event on a document with a live void communication is flagged for review too.
    """
    if event not in GRANTING_EVENTS:
        raise ValueError(f'{event!r} no es un evento de entrega al cliente.')
    try:
        with transaction.atomic():
            return _write(document, event, actor=actor, request=request, evidence=evidence or {})
    except Exception:
        logger.exception('No se pudo registrar %s de %s', event, getattr(document, 'pk', None))
        return False


def _write(document, event, *, actor, request, evidence) -> bool:
    fresh = (FiscalDocument.objects.select_for_update()
             .defer('cdr_raw', 'cdr_zip', 'signed_xml').get(pk=document.pk))
    method = GRANTING_EVENTS[event]
    _audit(fresh, event, actor=actor, request=request, method=method, **evidence)

    in_void = fresh.void_inclusions.filter(superseded=False).exists()
    if fresh.not_granted_at is not None or in_void:
        _audit(fresh, DOCUMENT_DELIVERY_CONTRADICTION, actor=actor, request=request, event=event,
               attested_not_granted=fresh.not_granted_at is not None, void_in_flight=in_void,
               review='requiere revisión')
    if fresh.granted_at is not None or fresh.not_granted_at is not None:
        return False
    fresh.granted_at = timezone.now()
    fresh.granted_method = method
    fresh.granted_by = _actor(actor)
    fresh.granted_evidence = {'event': event, **evidence}
    fresh.save(update_fields=['granted_at', 'granted_method', 'granted_by', 'granted_evidence', 'updated_at'])
    return True


def company_own_addresses(company) -> set[str]:
    """The company's own mailboxes: an e-mail to one of them is internal, never a delivery to the customer."""
    from .models import CompanySettings, Membership

    own = set()
    row = CompanySettings.objects.filter(company=company).values(
        'fiscal_copy_email', 'order_notification_email').first() or {}
    own.update(value for value in row.values() if value)
    own.update(Membership.objects.filter(company=company).exclude(user__email='')
               .values_list('user__email', flat=True))
    return {address.strip().lower() for address in own}


def is_customer_address(order, recipient: str) -> bool:
    """The address is the customer's own (the order's), and not one of the company's mailboxes."""
    customer = (getattr(order, 'customer_email', '') or '').strip().lower()
    address = (recipient or '').strip().lower()
    return bool(customer) and address == customer and address not in company_own_addresses(order.company)
