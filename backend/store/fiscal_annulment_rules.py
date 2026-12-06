"""
FISCAL-ANNUL-01 — which SUNAT mechanism annuls or adjusts an issued document (docs/adr-fiscal-anulaciones-ajustes.md §3).

PURE. No ORM, no network, no clock: `decide(facts)` reads a `Facts` built by `fiscal_annulment_services.collect_facts`
and returns a `Decision`. The first rule that applies wins. Every «blocked» names its code and what to do.

THE MECHANISMS
  ra            Comunicación de Baja (RS 097-2012 art. 14, text of RS 114-2019): only a factura or one of its F-series
                notes, accepted, NOT delivered («no otorgado», attested and with no delivery recorded), within the
                void deadline (`fiscal_void_services.void_deadline`: issue date + 7 in Lima AND CDR + 7), with no note
                against it.
  credit_note   A FULL-REVERSAL credit note (Catálogo 09: 01 anulación de la operación, 02 error en el RUC, 06
                devolución total) on an accepted factura, when the void is not possible: delivered or delivery unknown
                (owner, 2026-12-05: a ticket or a PDF handed over is DELIVERED), past the deadline, or no provable
                deadline. PR-6: also on a boleta INFORMED by an accepted summary when its baja is not possible (M16);
                that note has a B series and is informed by the daily summary, never sent alone.
  rc_void       PR-5: a boleta's baja by the daily summary with condition 3 (M15).
  blocked       No valid automatic route: the reason says what to do. Nothing is sent and no number is spent.

NOT HERE YET (blocked with their own code): the reversal of a B-series note itself (M17), partial credit notes
(PR-7), credit terms (code 13: the system only sells cash). A debit note never annuls anything.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import date

INVOICE, RECEIPT, CREDIT_NOTE, DEBIT_NOTE = '01', '03', '07', '08'

#: What the person says happened. The only thing they choose, together with the reason text.
INTENT_ANNUL = 'anular_operacion'
INTENT_WRONG_RUC = 'error_ruc'
INTENT_FULL_RETURN = 'devolucion_total'
INTENT_PARTIAL_RETURN = 'devolucion_parcial'
INTENT_LATER_DISCOUNT = 'descuento_posterior'
INTENT_WRONG_DESCRIPTION = 'error_descripcion'
INTENT_CREDIT_TERMS = 'corregir_credito'
INTENT_OTHER = 'otro'

INTENTS = {
    INTENT_ANNUL: 'Anular la operación (se emitió por error o la venta no se realizó)',
    INTENT_WRONG_RUC: 'El RUC del cliente está equivocado',
    INTENT_FULL_RETURN: 'El cliente devolvió todo',
    INTENT_PARTIAL_RETURN: 'El cliente devolvió una parte',
    INTENT_LATER_DISCOUNT: 'Descuento posterior a la venta',
    INTENT_WRONG_DESCRIPTION: 'La descripción está equivocada',
    INTENT_CREDIT_TERMS: 'Corregir las cuotas o el monto pendiente de una venta al crédito',
    INTENT_OTHER: 'Otro ajuste',
}

#: A full reversal, and the Catálogo 09 reason that says it.
FULL_REVERSAL_REASON = {INTENT_ANNUL: '01', INTENT_WRONG_RUC: '02', INTENT_FULL_RETURN: '06'}
PARTIAL_INTENTS = frozenset({INTENT_PARTIAL_RETURN, INTENT_LATER_DISCOUNT, INTENT_WRONG_DESCRIPTION, INTENT_OTHER})

#: `accounting.fiscal_states` codes.
ACCEPTED_STATES = frozenset({'accepted', 'accepted_observed'})
UNCERTAIN_STATES = frozenset({'submission_uncertain', 'sent_no_cdr', 'summary_sent', 'summary_uncertain'})
NOT_SENT_STATES = frozenset({'generated_unsigned', 'signed_not_sent', 'submission_error'})

MECHANISM_RA, MECHANISM_CREDIT_NOTE, MECHANISM_BLOCKED = 'ra', 'credit_note', 'blocked'
#: PR-5: a boleta voided by the daily summary, condition 3 (RS 097-2012 art. 14.2).
MECHANISM_SUMMARY_VOID = 'rc_void'

#: A boleta not yet informed by an accepted summary: it is informed first (V6 of the ADR).
BOLETA_NOT_INFORMED_STATES = frozenset({'pending_summary', 'pending_summary_after_rejection', 'in_summary_not_sent'})

#: Bump when a rule changes: it is frozen with every decision.
MATRIX_VERSION = '2026-12-06.2'


@dataclass(frozen=True)
class Facts:
    document_type: str
    series: str
    environment: str
    #: `accounting.fiscal_states.state(document)['code']`.
    state: str
    intent: str
    issue_date: date
    today: date
    #: Last day of the void (`void_deadline`), or None when not provable.
    void_deadline: date | None
    #: Evidence of delivery to the customer: the grant, or (with PR-4) any customer event on record. Its ABSENCE
    #: proves nothing: a void also needs `attested_not_granted`.
    granted: bool
    #: A person attested it was NOT delivered (`not_granted_at`).
    attested_not_granted: bool
    #: Any note against it that is LIVE: not rejected and not voided — in flight or accepted (a void then refuses).
    has_live_note: bool
    #: The identifier of a live full credit note against it, or ''.
    live_credit_note: str = ''
    #: The live credit note is generated and not signed yet: it is resumed with its own key.
    live_credit_note_unsigned: bool = False
    #: The original declares a document-level discount (coupon, `02`): the credit note cannot mirror it yet.
    global_discount: bool = False
    #: PR-6: a boleta's credit note has an active B series to be numbered in (`fiscal_config.resolve_note_series`).
    #: Only read on a boleta; a factura's missing series still stops its request when it is prepared.
    note_series_ready: bool = True

    def as_dict(self) -> dict:
        data = asdict(self)
        for key in ('issue_date', 'today', 'void_deadline'):
            data[key] = data[key].isoformat() if data[key] else None
        return data


@dataclass(frozen=True)
class Decision:
    mechanism: str
    rule: str
    note_reason_code: str = ''
    blocker_code: str = ''
    detail: str = ''

    @property
    def blocked(self) -> bool:
        return self.mechanism == MECHANISM_BLOCKED


def _blocked(rule: str, code: str, detail: str) -> Decision:
    return Decision(MECHANISM_BLOCKED, rule, blocker_code=code, detail=detail)


def _is_f_note(facts: Facts) -> bool:
    return facts.document_type in (CREDIT_NOTE, DEBIT_NOTE) and facts.series.startswith('F')


def _void_possible(facts: Facts) -> bool:
    return (facts.void_deadline is not None and facts.today <= facts.void_deadline
            and not facts.granted and facts.attested_not_granted and not facts.has_live_note)


def _why_not_void(facts: Facts) -> str:
    if facts.granted:
        return 'fue entregado al cliente (otorgado)'
    if facts.void_deadline is None:
        return 'no hay plazo de baja demostrable'
    if facts.today > facts.void_deadline:
        return f'el plazo de la baja venció el {facts.void_deadline.isoformat()}'
    if not facts.attested_not_granted:
        return 'no consta que no se haya entregado al cliente'
    return 'tiene una nota en curso o aceptada en su contra'


def _decide_boleta(facts: Facts) -> Decision:
    """
    PR-5 — a boleta is voided by the daily summary with condition 3 only when it was INFORMED by an accepted summary,
    is not delivered (attested, no evidence), is within the deadline (issue date in Lima + 7: the stricter clock — the
    norm counts from the summary's CDR, which never comes before the issue) and has no live note.

    PR-6 — otherwise its annulment is the boleta's own full-reversal credit note (M16; the summary guide: «de lo
    contrario la anulación de la operación deberá sustentarse mediante Nota de Crédito»). It has a B series and is
    informed by the daily summary, with the boleta it modifies. The usual case at the counter: a boleta is delivered
    when it is born. Blocked only for what blocks a factura's note too, or for a missing B series.
    """
    if facts.state in BOLETA_NOT_INFORMED_STATES:
        return _blocked('M14', 'inform_first',
                        'La boleta todavía no fue informada a SUNAT por un resumen diario aceptado. Primero se '
                        'informa (resumen diario del día) y luego se vuelve a pedir la baja.')
    if facts.state != 'reported_by_summary':
        return _blocked('M18', 'no_valid_route', f'No hay una ruta automática para el estado «{facts.state}».')
    if facts.intent == INTENT_CREDIT_TERMS:
        return _blocked('M11', 'credit_terms_not_applicable',
                        'La nota de crédito 13 corrige ventas al crédito, y este sistema sólo emite al contado.')
    if facts.intent in PARTIAL_INTENTS:
        return _blocked('M10', 'partial_credit_note_pending',
                        'Un ajuste parcial necesita una nota de crédito parcial, que todavía no está disponible.')
    if facts.live_credit_note:
        if facts.live_credit_note_unsigned:
            return _blocked('M16', 'credit_note_pending_signature',
                            f'Hay una nota de crédito generada sin firmar ({facts.live_credit_note}). Reintenta con '
                            f'su misma clave para firmarla.')
        return _blocked('M16', 'already_credited',
                        f'La boleta ya tiene la nota de crédito {facts.live_credit_note}, que la anula por completo.')
    if _void_possible(facts):
        return Decision(MECHANISM_SUMMARY_VOID, 'M15')
    if facts.global_discount:
        return _blocked('M16', 'nc_global_discount_pending',
                        'La boleta tiene un descuento global (cupón): su nota de crédito todavía no se puede '
                        'reflejar. Requiere revisión del contador.')
    if not facts.note_series_ready:
        return _blocked('M16', 'boleta_note_series_missing',
                        'Serie de nota de crédito de boleta no configurada: la nota necesita una serie propia que '
                        'empiece por B (por ejemplo BC01). La crea el MASTER en Facturación › Series; después se '
                        'vuelve a pedir.')
    return Decision(MECHANISM_CREDIT_NOTE, 'M16', note_reason_code=FULL_REVERSAL_REASON[facts.intent],
                    detail=f'No procede la baja por resumen diario: {_why_not_void(facts)}. La nota de crédito se '
                           f'informa a SUNAT en el resumen diario, no se envía sola.')


def decide(facts: Facts) -> Decision:
    """The mechanism for `facts`, or the block that explains why there is none. First rule wins."""
    if facts.intent not in INTENTS:
        return _blocked('M0', 'unknown_intent', 'Indique qué pasó con la venta: la intención no es válida.')
    if facts.document_type not in (INVOICE, RECEIPT, CREDIT_NOTE, DEBIT_NOTE):
        return _blocked('M0', 'unsupported_type', 'Este tipo de comprobante no se anula desde aquí.')
    if facts.state == 'voided':
        return _blocked('M3', 'already_voided',
                        'El comprobante ya está dado de baja: SUNAT aceptó su comunicación de baja.')
    if facts.state == 'void_in_progress':
        return _blocked('M2', 'void_in_progress',
                        'El comprobante ya tiene una comunicación de baja en curso: consulte su estado.')
    if facts.state in UNCERTAIN_STATES:
        return _blocked('M4', 'state_uncertain',
                        'El estado del comprobante ante SUNAT es incierto. Primero consulte la constancia; nunca '
                        'se decide sobre un estado incierto.')
    if facts.state == 'rejected':
        return _blocked('M5', 'rejected_needs_nothing',
                        'SUNAT rechazó este comprobante: no tiene validez y no hay nada que anular ante SUNAT. '
                        'Sólo quedan los pasos comerciales (reembolso, stock).')
    if facts.document_type in (CREDIT_NOTE, DEBIT_NOTE) and not facts.series.startswith('F'):
        return _blocked('M17', 'boleta_note_pending',
                        'Anular una nota de boleta todavía no está disponible (va por el resumen diario con sus '
                        'notas). Requiere revisión del contador.')
    if facts.document_type == RECEIPT and facts.state != 'generated_unsigned':
        return _decide_boleta(facts)
    if facts.state in NOT_SENT_STATES:
        return _blocked('M6', 'not_sent_yet',
                        'El comprobante todavía no fue aceptado por SUNAT. Primero envíelo (es el mismo '
                        'documento) y luego vuelva a pedir la anulación.')
    if facts.state not in ACCEPTED_STATES:
        return _blocked('M18', 'no_valid_route', f'No hay una ruta automática para el estado «{facts.state}».')

    if facts.intent == INTENT_CREDIT_TERMS:
        return _blocked('M11', 'credit_terms_not_applicable',
                        'La nota de crédito 13 corrige ventas al crédito, y este sistema sólo emite al contado.')
    if facts.intent in PARTIAL_INTENTS:
        return _blocked('M10', 'partial_credit_note_pending',
                        'Un ajuste parcial (devolución de una parte, descuento, corrección de la descripción) '
                        'necesita una nota de crédito parcial, que todavía no está disponible.')

    if _is_f_note(facts):
        if facts.intent == INTENT_ANNUL and _void_possible(facts):
            return Decision(MECHANISM_RA, 'M12')
        return _blocked('M13', 'note_reversal_needs_accountant',
                        f'Una nota ya aceptada sólo se da de baja si no se entregó y está en plazo; aquí '
                        f'{_why_not_void(facts)}. Revertirla de otra forma lo decide el contador.')

    # A factura (01), accepted, with a full-reversal intent.
    if facts.live_credit_note:
        if facts.live_credit_note_unsigned:
            return _blocked('M8', 'credit_note_pending_signature',
                            f'Hay una nota de crédito generada sin firmar ({facts.live_credit_note}). Reintenta con '
                            f'su misma clave para firmarla.')
        return _blocked('M8', 'already_credited',
                        f'El comprobante ya tiene la nota de crédito {facts.live_credit_note}, que lo anula por '
                        f'completo.')
    if _void_possible(facts):
        return Decision(MECHANISM_RA, 'M7')
    if facts.global_discount:
        return _blocked('M8', 'nc_global_discount_pending',
                        'La factura tiene un descuento global (cupón): su nota de crédito todavía no se puede '
                        'reflejar. Requiere revisión del contador.')
    return Decision(MECHANISM_CREDIT_NOTE, 'M8', note_reason_code=FULL_REVERSAL_REASON[facts.intent],
                    detail=f'No procede la comunicación de baja: {_why_not_void(facts)}.')


def void_if_attested(facts: Facts) -> bool:
    """
    Whether the ONLY thing between this document and a void (RA or rc_void) is the «no otorgado» attestation: `decide` again
    with it, nothing else changed. Never with delivery evidence (an attestation never hides it), and never when the
    void is already possible. The screen offers the attestation step on it; the endpoint re-checks the evidence.
    """
    if facts.attested_not_granted or facts.granted:
        return False
    # A factura's RA, or (PR-5/PR-6) a boleta's baja by the daily summary.
    return decide(replace(facts, attested_not_granted=True)).mechanism in (MECHANISM_RA, MECHANISM_SUMMARY_VOID)
