"""
TRADE-IN V2 · PR B — the owner's stages of a trade-in, DERIVED (docs/adr-trade-in-v2-cotizador.md §3.8).

The owner reads one stage per device (BORRADOR … CANCELADO). The data already says it, spread over the assessment
and its quote's latest revision; nothing new is stored and no state machine changes. Pure: plain values in, a
(stage, detail) pair out. Eligibility is NOT a stage: it travels apart (APTA / NO APTA …), so «valorado» covers a
device valued as not eligible too.

Precedence (first match wins):
  1. the assessment is cancelled                                   → CANCELADO
  2. it has a quote (its latest, non-superseded revision):
       cancelled → CANCELADO; expired, or issued past its instant → VENCIDO; rejected by the shop or declined by the
       customer → RECHAZADO; pending approval → PENDIENTE DE APROBACIÓN; approved, issued or accepted → APROBADO
  3. the assessment is approved                                    → APROBADO
  4. calculated: needs an approver → PENDIENTE DE APROBACIÓN; the device is still to be verified → PENDIENTE DE
     INSPECCIÓN; otherwise → VALORADO
  5. draft with at least one answer → PENDIENTE DE INSPECCIÓN; with none → BORRADOR

Departure from the ADR's first table (§3.8, decided in the review of PR #503): a calculated assessment whose device is
still PENDING VERIFICATION is «PENDIENTE DE INSPECCIÓN», not «VALORADO» — it cannot be quoted until it is verified.
"""
from __future__ import annotations

from django.utils import timezone

DRAFT = 'draft'
PENDING_INSPECTION = 'pending_inspection'
VALUED = 'valued'
PENDING_APPROVAL = 'pending_approval'
APPROVED = 'approved'
REJECTED = 'rejected'
EXPIRED = 'expired'
CANCELLED = 'cancelled'

LABELS = {
    DRAFT: 'BORRADOR',
    PENDING_INSPECTION: 'PENDIENTE DE INSPECCIÓN',
    VALUED: 'VALORADO',
    PENDING_APPROVAL: 'PENDIENTE DE APROBACIÓN',
    APPROVED: 'APROBADO',
    REJECTED: 'RECHAZADO',
    EXPIRED: 'VENCIDO',
    CANCELLED: 'CANCELADO',
}

#: What a stage's second line says, when it has one.
DETAIL_LABELS = {
    'verification': 'Falta verificar el equipo',
    'assessment': 'Valorización aprobada, sin cotizar',
    'not_issued': 'Sin emitir',
    'issued': 'Emitida',
    'accepted': 'Aceptada por el cliente',
    'by_shop': 'No aprobada por la tienda',
    'by_customer': 'No aceptada por el cliente',
}


def stage_of(*, assessment_status: str, eligibility: str = '', answered: int = 0, quote_status: str | None = None,
             quote_valid_until=None, now=None) -> tuple[str, str]:
    """(stage, detail code) — see the module docstring. `quote_status` is the latest non-superseded revision's."""
    if assessment_status == 'cancelled':
        return CANCELLED, ''
    if quote_status:
        now = now or timezone.now()
        if quote_status == 'cancelled':
            return CANCELLED, ''
        if quote_status == 'expired' or (quote_status == 'issued' and quote_valid_until is not None
                                         and now >= quote_valid_until):
            return EXPIRED, ''
        if quote_status == 'rejected':
            return REJECTED, 'by_shop'
        if quote_status == 'declined':
            return REJECTED, 'by_customer'
        if quote_status == 'pending_approval':
            return PENDING_APPROVAL, ''
        if quote_status == 'approved':
            return APPROVED, 'not_issued'
        if quote_status in ('issued', 'accepted'):
            return APPROVED, quote_status
    if assessment_status == 'approved':
        return APPROVED, 'assessment'
    if assessment_status in ('calculated', 'quoted'):
        if eligibility == 'requires_approval':
            return PENDING_APPROVAL, ''
        if eligibility == 'pending_verification':
            return PENDING_INSPECTION, 'verification'
        return VALUED, ''
    return (PENDING_INSPECTION if answered else DRAFT), ''


def payload(stage_and_detail: tuple[str, str]) -> dict:
    code, detail = stage_and_detail
    return {'stage': code, 'stage_label': LABELS[code], 'stage_detail': DETAIL_LABELS.get(detail, '')}
