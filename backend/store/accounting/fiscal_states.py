"""
THE STATE OF A FISCAL DOCUMENT, AS VIEW B SAYS IT (ADR §5).

DERIVED, NEVER READ FROM ONE COLUMN. A boleta stays `signed` for ever: whether
SUNAT knows about it is the state of the daily summary that carries it
(ADR-26 of `adr-fiscal-c22a1.md`). An invoice that was voided keeps its own
status too: the void is a separate communication (RA). So the state shown is a
function of the document, its live summary inclusion and its live void
inclusion.

EXHAUSTIVE ON PURPOSE. Each status enum has its own table, and a test fails the
day FISCAL-PROD-01 adds a value nobody mapped here: a status without a name
would otherwise fall through to a guess.

WHAT IS NEVER SAID. «Declarado», «presentado», «conciliado». Having an XML or a
CDR is not a filed declaration, and reconciliation with SUNAT does not exist
yet (ADR §10). A test reads every label for those words.
"""
from __future__ import annotations

from store.models import (
    FiscalDocumentStatus as DS, FiscalDocumentType, FiscalSummaryStatus as SS,
    FiscalVoidStatus as VS,
)

LABELS = {
    'generated_unsigned': 'Generado, sin firmar',
    'signed_not_sent': 'Firmado, no enviado',
    'sent_no_cdr': 'Enviado, sin constancia (pendiente de consultar)',
    'submission_error': 'Error de envío: se reintenta el mismo documento',
    'submission_uncertain': 'Envío incierto: se consulta la constancia, no se reenvía',
    'accepted': 'Aceptado por SUNAT (con CDR)',
    'accepted_observed': 'Aceptado con observaciones',
    'rejected': 'Rechazado por SUNAT',
    'pending_summary': 'Firmada, pendiente de resumen diario',
    'pending_summary_after_rejection': 'Pendiente de resumen (el anterior fue rechazado)',
    'in_summary_not_sent': 'En un resumen todavía no enviado',
    'summary_sent': 'Resumen enviado (ticket), sin veredicto',
    'summary_uncertain': 'Resumen con envío incierto: consultar el ticket',
    'reported_by_summary': 'Informada por un resumen aceptado',
    'void_in_progress': 'Comunicación de baja en curso',
    'voided': 'Dado de baja (comunicación aceptada)',
}

#: Final states in which the document STANDS: accepted, or reported by an
#: accepted summary. A voided document is final too, but it no longer stands —
#: it settles nothing (a voided credit note does not cover a refund), so it is
#: NOT here; callers that need «final» ask for `voided` explicitly.
SETTLED = frozenset({'accepted', 'accepted_observed', 'reported_by_summary'})

#: A document's own status → state, when it travels on its own (`sendBill`).
DOCUMENT_STATUS = {
    DS.PENDING: 'generated_unsigned',
    DS.GENERATED: 'generated_unsigned',
    DS.SIGNED: 'signed_not_sent',
    DS.SUBMITTED: 'sent_no_cdr',
    DS.ACCEPTED: 'accepted',
    DS.ACCEPTED_WITH_OBSERVATION: 'accepted_observed',
    DS.REJECTED: 'rejected',
    DS.SUBMISSION_ERROR: 'submission_error',
    DS.SUBMISSION_UNKNOWN: 'submission_uncertain',
}

#: A live summary inclusion → the boleta's state. A REJECTED summary releases its
#: lines (`superseded`); one still live in a rejected summary is read the same way.
SUMMARY_STATUS = {
    SS.GENERATED: 'in_summary_not_sent',
    SS.SIGNED: 'in_summary_not_sent',
    SS.SUBMISSION_ERROR: 'in_summary_not_sent',
    SS.SUBMITTED: 'summary_sent',
    SS.SUBMISSION_UNKNOWN: 'summary_uncertain',
    SS.ACCEPTED: 'reported_by_summary',
    SS.ACCEPTED_WITH_OBSERVATION: 'reported_by_summary',
    SS.REJECTED: 'pending_summary_after_rejection',
}

#: A live void inclusion → state. `None`: the void does not change anything.
VOID_STATUS = {
    VS.GENERATED: 'void_in_progress',
    VS.SIGNED: 'void_in_progress',
    VS.SUBMITTED: 'void_in_progress',
    VS.SUBMISSION_ERROR: 'void_in_progress',
    VS.SUBMISSION_UNKNOWN: 'void_in_progress',
    VS.ACCEPTED: 'voided',
    VS.ACCEPTED_WITH_OBSERVATION: 'voided',
    VS.REJECTED: None,
}

#: PR-5: a live condition-3 line → the boleta's state. A rejected summary superseded its line (never read here).
SUMMARY_VOID_STATUS = {
    SS.GENERATED: 'void_in_progress',
    SS.SIGNED: 'void_in_progress',
    SS.SUBMISSION_ERROR: 'void_in_progress',
    SS.SUBMITTED: 'void_in_progress',
    SS.SUBMISSION_UNKNOWN: 'void_in_progress',
    SS.ACCEPTED: 'voided',
    SS.ACCEPTED_WITH_OBSERVATION: 'voided',
    SS.REJECTED: 'void_in_progress',
}

assert set(DOCUMENT_STATUS.values()) | set(SUMMARY_STATUS.values()) | {
    v for v in VOID_STATUS.values() if v} <= set(LABELS), 'un estado sin etiqueta'


def travels_by_summary(document) -> bool:
    """A boleta, or a note on a boleta (series B), is reported by the daily summary."""
    if document.document_type == FiscalDocumentType.RECEIPT:
        return True
    return document.document_type in ('07', '08') and (document.series or '').startswith('B')


def live(rows):
    return [row for row in rows if not row.superseded]


def state(document) -> dict:
    """
    `{code, label}` for `document`. Expects `summary_inclusions` and
    `void_inclusions` prefetched (every row; the live ones are picked here) with
    their headers, so a list never asks the database per document.
    """
    code = None
    voids = live(document.void_inclusions.all())
    if voids:
        code = VOID_STATUS[voids[0].void_communication.status]
    # FISCAL-ANNUL-01 PR-5: a boleta's baja by the daily summary (condition 3). Voided only once that summary is
    # ACCEPTED; while it travels, «baja en curso»; a rejected one was superseded and says nothing.
    inclusions = list(document.summary_inclusions.all())
    summary_voids = [row for row in live(inclusions) if row.condition_code == '3']
    if code is None and summary_voids:
        code = SUMMARY_VOID_STATUS[summary_voids[0].summary.status]
    if code is None:
        if document.status == DS.REJECTED or not travels_by_summary(document):
            code = DOCUMENT_STATUS[document.status]
        elif document.status in (DS.PENDING, DS.GENERATED):
            code = DOCUMENT_STATUS[document.status]
        else:
            informing = [row for row in inclusions if row.condition_code != '3']
            current = live(informing)
            inclusions = informing
            if current:
                code = SUMMARY_STATUS[current[0].summary.status]
            elif inclusions:
                code = 'pending_summary_after_rejection'
            else:
                code = 'pending_summary'
    return {'code': code, 'label': LABELS[code], 'settled': code in SETTLED}
