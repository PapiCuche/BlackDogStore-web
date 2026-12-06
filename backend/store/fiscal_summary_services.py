"""
Armar, firmar, enviar y reconciliar un Resumen Diario de Boletas (RC).

DÓNDE ESTÁ LA FRONTERA (igual que en la factura)
------------------------------------------------
`store.fiscal.summary` no conoce Django: recibe datos planos y devuelve XML. Este
módulo traduce las boletas persistidas a ese XML, reserva el correlativo del
resumen, firma, envía y guarda lo que SUNAT responde. La red va SIEMPRE fuera de
transacción, y el correlativo se reserva bajo bloqueo con la restricción única de
respaldo (§16).

UN TICKET NO ES UNA ACEPTACIÓN (§6/§7). `sendSummary` devuelve un ticket que
prueba recepción para procesar; el veredicto llega con `getStatus(ticket)`. El
ticket se PERSISTE antes de consultar (§8): es la única referencia al proceso.

EL RESUMEN SE ACEPTA O SE RECHAZA ENTERO (§52). SUNAT no hace procesamiento
parcial de un RC. Un rechazo no anula las boletas: libera sus filas para que
puedan informarse en un resumen nuevo.
"""

from __future__ import annotations

import hashlib
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from lxml import etree

from .fiscal import packaging, signing
from .fiscal.provider import ProviderOutcome, SummaryOutcome, TicketStatus
from .fiscal.summary import (
    SummaryData, SummaryLine, build_summary_xml, validate_summary_structure,
)
from .fiscal_services import FiscalError, keep_unreadable_zip, record_cdr_evidence, refuse_other_environment
from .models import (
    FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument,
    FiscalDocumentStatus, FiscalDocumentType, FiscalSummaryStatus,
)

#: Cuántas líneas caben en un resumen (Anexo N.º 6): 500. Más de eso se reparte.
MAX_SUMMARY_LINES = 500

#: Un envío marcado «en curso» más viejo que esto ya no está en curso: el proceso murió
#: a mitad. NO se da por «no enviado»: pudo salir hacia SUNAT antes de morir, así que
#: pasa a resultado INCIERTO y no se reenvía nunca (revisión de #497).
STALE_SUBMISSION_MINUTES = 30

#: Lo que queda en el resumen (y en la bitácora) cuando un envío interrumpido pasa a incierto.
INTERRUPTED_SUBMISSION_MESSAGE = (
    'Envío interrumpido: un intento anterior empezó a enviar y nunca terminó. Pudo llegar a '
    'SUNAT; no se reenvía. Verificar en SUNAT antes de decidir.')

#: El veredicto del CDR, traducido al estado del resumen.
_CDR_OUTCOME_TO_STATUS = {
    ProviderOutcome.ACCEPTED: FiscalSummaryStatus.ACCEPTED,
    ProviderOutcome.ACCEPTED_WITH_OBSERVATION:
        FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION,
    ProviderOutcome.REJECTED: FiscalSummaryStatus.REJECTED,
}

#: Boletas que pueden entrar en un resumen: FIRMADAS. Una boleta que no llegó a
#: firmarse no tiene evidencia (XML/QR) y no debe informarse (REVIEW A/B).
_ELIGIBLE_BOLETA_STATES = (
    FiscalDocumentStatus.SIGNED,
)

#: Estados desde los que enviar un resumen es SEGURO. `SUBMISSION_UNKNOWN` NO está:
#: su resultado remoto es incierto y reenviar podría duplicar en SUNAT (§13/§14).
_SUBMITTABLE_STATES = (
    FiscalSummaryStatus.GENERATED,
    FiscalSummaryStatus.SIGNED,
    FiscalSummaryStatus.SUBMISSION_ERROR,
)


@dataclass(frozen=True)
class SummaryPollResult:
    summary: FiscalDailySummary
    action: str
    sunat_code: str = ''
    safe_message: str = ''


#: Los bytes del CDR y el ZIP del comprobante: un recorrido de líneas no los necesita.
_DOCUMENT_BLOBS = ('document__cdr_raw', 'document__cdr_zip')


#: FISCAL-ANNUL-01 PR-6: the two kinds of daily summary a run builds. A boleta's notes travel in their OWN
#: summary, never with the day's boletas (coordinator, 2026-12-06): SUNAT accepts or rejects a summary whole
#: (§52), so a rejection — or an uncertain send — caused by a note must never reject or strand the real boletas,
#: nor the reverse. Each kind is planned, sent, polled and blocked on its own. A boleta's baja (condition 3) is a
#: third, separate case (`create_void_summary`), sent only by its annulment request.
KIND_BOLETAS = 'boletas'
KIND_NOTES = 'notas'
KINDS = (KIND_BOLETAS, KIND_NOTES)
_NOTE_TYPES = (FiscalDocumentType.CREDIT_NOTE, FiscalDocumentType.DEBIT_NOTE)


def select_eligible_boletas(company, reference_date: date, environment: str
                            ) -> list[FiscalDocument]:
    """
    Las boletas de esa empresa/ambiente emitidas en `reference_date` que aún no
    fueron informadas. Orden ESTABLE por pk (§60), para que dos generaciones den
    el mismo reparto.

    «Emitidas en `reference_date`» se mide por la fecha de la fila (`issued_at`),
    que en el flujo normal —emitir al cobrar— coincide con la fecha legal del XML.
    Ya informadas = con una fila de inclusión NO superada (§13).
    """
    return list(
        _not_yet_informed(company, reference_date, environment)
        .filter(document_type=FiscalDocumentType.RECEIPT)
        # La evidencia de SUNAT no hace falta para armar un resumen (revisión de #179).
        .defer('cdr_raw', 'cdr_zip')
        .order_by('pk')
    )


def select_eligible_notes(company, reference_date: date, environment: str) -> list[FiscalDocument]:
    """
    FISCAL-ANNUL-01 PR-6 — las notas de boleta (07/08 serie B) firmadas en `reference_date` y no informadas, para
    SU PROPIO resumen del día, cada una en su línea con la boleta que modifica (`cac:BillingReference`).

    Sólo entra una nota cuya boleta YA está informada por un resumen ACEPTADO (si no, SUNAT rechaza el resumen:
    2989) y no tiene una baja (estado 3) viva o aceptada (2990). Si no, espera: la emisión ya lo exige, y esto lo
    vuelve a leer al armar.
    """
    from django.db.models import Exists, OuterRef

    original_settled = FiscalDailySummaryDocument.objects.filter(
        document_id=OuterRef('original_document_id'), superseded=False, condition_code__in=('1', '2'),
        summary__status__in=(FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION))
    original_voiding = FiscalDailySummaryDocument.objects.filter(
        document_id=OuterRef('original_document_id'), superseded=False, condition_code=CONDITION_VOID)
    return list(
        _not_yet_informed(company, reference_date, environment)
        .filter(document_type__in=_NOTE_TYPES, series__startswith='B',
                original_document__document_type=FiscalDocumentType.RECEIPT)
        .filter(Exists(original_settled)).exclude(Exists(original_voiding))
        .defer('cdr_raw', 'cdr_zip')
        .order_by('pk')
    )


def select_eligible(company, reference_date: date, environment: str, kind: str) -> list[FiscalDocument]:
    """The documents of `kind` (`KIND_BOLETAS` or `KIND_NOTES`) a summary of that day would carry."""
    if kind == KIND_NOTES:
        return select_eligible_notes(company, reference_date, environment)
    return select_eligible_boletas(company, reference_date, environment)


def _not_yet_informed(company, reference_date, environment):
    ya_informadas = FiscalDailySummaryDocument.objects.filter(
        superseded=False).values_list('document_id', flat=True)
    return FiscalDocument.objects.filter(
        company=company, environment=environment, status__in=_ELIGIBLE_BOLETA_STATES,
        issued_at__date=reference_date,
    ).exclude(pk__in=ya_informadas)


def summary_kind(summary) -> str:
    """`KIND_NOTES` for a summary that informs notes of a boleta, else `KIND_BOLETAS` (a baja summary included)."""
    return KIND_NOTES if summary.lines.filter(document__document_type__in=_NOTE_TYPES).exists() else KIND_BOLETAS


def of_kind(queryset, kind: str):
    """The summaries of `queryset` of that kind, in the database (the per-kind blocking of the summary runs)."""
    from django.db.models import Exists, OuterRef

    notes = Exists(FiscalDailySummaryDocument.objects.filter(
        summary=OuterRef('pk'), document__document_type__in=_NOTE_TYPES))
    return queryset.filter(notes) if kind == KIND_NOTES else queryset.exclude(notes)


def generate_and_sign_daily_summaries(company, reference_date: date, environment: str, *,
                                      key_pem: bytes, cert_pem: bytes, credentials_environment: str | None = None,
                                      kinds=KINDS) -> list[FiscalDailySummary]:
    """
    Arma y firma los resúmenes del día COMO UN SOLO ACTO. (FISCAL-PROD-02)

    Si la firma falla, se deshace todo: no queda un RC en GENERATED reteniendo sus
    boletas sin camino para firmarlo (revisión de #176), y su correlativo vuelve,
    porque se calcula sobre los RC existentes (`_create_summary`). Firmar es
    local —no hay red dentro de la transacción (ADR-9)—; enviar es otro paso.
    Primero el de las boletas y después, aparte, el de las notas de boleta (PR-6).
    """
    with transaction.atomic():
        summaries = generate_daily_summaries(company, reference_date, environment, kinds=kinds)
        return [sign_daily_summary(s, key_pem=key_pem, cert_pem=cert_pem,
                                   credentials_environment=credentials_environment) for s in summaries]


def generate_daily_summaries(company, reference_date: date, environment: str, *,
                             issue_date: date | None = None, kinds=KINDS
                             ) -> list[FiscalDailySummary]:
    """
    Arma uno o más resúmenes (bloques de 500, §61) con los documentos elegibles: los
    de las boletas y, aparte, los de las notas de boleta (PR-6). Nunca los mezcla.

    Determinista: el orden por pk hace que el reparto en bloques sea reproducible.
    El correlativo se reserva bajo bloqueo y la restricción única lo respalda ante
    concurrencia (§16); al re-seleccionar tras un conflicto, los documentos que otro
    proceso ya tomó quedan excluidos.
    """
    # `issue_date` es la fecha de GENERACIÓN del resumen (hoy), no la de las
    # boletas. `cbc:IssueDate` = generación; `cbc:ReferenceDate` = emisión de las
    # boletas. Se exige `issue_date >= reference_date` en `SummaryData.check`.
    issue_date = issue_date or timezone.localdate()
    summaries: list[FiscalDailySummary] = []
    for kind in kinds:
        # Se corta por FALTA DE PROGRESO, no por número total de iteraciones: un
        # volumen grande y legítimo (muchos bloques de 500) NO debe truncarse. Sólo
        # una racha de conflictos sin crear nada indica un problema real.
        sin_progreso = 0
        while sin_progreso < 20:
            eligible = select_eligible(company, reference_date, environment, kind)
            if not eligible:
                break
            chunk = eligible[:MAX_SUMMARY_LINES]
            try:
                summaries.append(_create_summary(
                    company, environment, reference_date, issue_date, chunk))
                sin_progreso = 0
            except IntegrityError:
                # Carrera: otro proceso tomó el correlativo o algún documento. Se
                # re-selecciona (excluye lo tomado) y se reintenta el bloque.
                sin_progreso += 1
                continue

    if not summaries:
        raise FiscalError(
            f'No hay boletas elegibles para el resumen del {reference_date}.')
    return summaries


def _create_summary(company, environment, reference_date, issue_date, boletas, *, condition_code='1'):
    with transaction.atomic():
        # RC-ID-01: el id y el nombre del archivo llevan la fecha de GENERACIÓN
        # (regla 2346: la fecha del nombre = fecha de generación; regla 2220: el
        # cbc:ID = nombre). El correlativo es, por tanto, único por (RUC, ambiente,
        # fecha de generación): dos resúmenes generados el mismo día —aunque sean
        # de fechas de emisión distintas— no pueden compartir correlativo.
        existing = list(
            FiscalDailySummary.objects.select_for_update().filter(
                company=company, environment=environment,
                issue_date=issue_date,
            ).values_list('correlativo', flat=True))
        correlativo = (max(existing) + 1) if existing else 1
        summary = FiscalDailySummary.objects.create(
            company=company,
            identifier=packaging.summary_identifier(issue_date, correlativo),
            correlativo=correlativo, reference_date=reference_date,
            issue_date=issue_date, environment=environment,
            status=FiscalSummaryStatus.GENERATED)
        for line_id, doc in enumerate(boletas, 1):
            FiscalDailySummaryDocument.objects.create(
                summary=summary, document=doc, line_id=line_id,
                condition_code=condition_code)
        return summary


# --- baja de una boleta (FISCAL-ANNUL-01 PR-5) ------------------------------------------------------------------

#: Catálogo N.º 19: «Anulado».
CONDITION_VOID = '3'


def informing_line(document):
    """The boleta's live «informar» line (condition 1/2), with its summary, or None."""
    return (FiscalDailySummaryDocument.objects.select_related('summary')
            .filter(document=document, superseded=False, condition_code__in=('1', '2')).first())


def void_line(document):
    """The boleta's live «anulado» line (condition 3), with its summary, or None."""
    return (FiscalDailySummaryDocument.objects.select_related('summary')
            .filter(document=document, superseded=False, condition_code=CONDITION_VOID).first())


def is_void_summary(summary) -> bool:
    """A summary that voids boletas (condition 3). Only its annulment request sends it, never a summary run."""
    return summary.lines.filter(condition_code=CONDITION_VOID).exists()


def boleta_void_deadline(document):
    """
    The last day of a boleta's baja, or None when it is not provable: its issue date in Lima + 7, once an ACCEPTED
    summary informed it. RS 097-2012 art. 14.2 counts from the day after the summary's CDR (from 01-01-2027, from the
    generation), never before the issue: the issue date is the stricter clock, the one SUNAT's validation 2957 uses.
    """
    from . import fiscal_void_services

    informed = informing_line(document)
    if informed is None or not informed.summary.is_accepted:
        return None
    issued = timezone.localtime(document.issued_at, timezone.get_default_timezone()).date()
    return issued + timedelta(days=fiscal_void_services.VOID_PLAZO_DAYS)


class FiscalVoidSummaryBlocked(FiscalError):
    """A baja summary may not be sent now; `code` says why (the annulment engine's intervention code)."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def void_summary_blocked_reason(summary, *, today=None):
    """
    `(code, detail)` when a baja summary (condition 3) may not be sent, or None. EVERY condition of the void, read on
    the boletas as they are now — the caller holds their row locks (review of #514): the request that owns the line
    is still open and not stopped for review, no delivery evidence, the «no otorgado» attestation, still informed by
    an accepted summary, within the deadline, and no live note. The same gate whoever sends it.
    """
    from .fiscal_delivery import has_customer_evidence
    from .fiscal_void_services import _live_note_against
    from .models import FISCAL_ANNULMENT_OPEN_STATES, FiscalAnnulmentRequest

    today = today or timezone.localdate(timezone=timezone.get_default_timezone())
    for line in summary.lines.filter(condition_code=CONDITION_VOID, superseded=False).select_related('document'):
        boleta = FiscalDocument.objects.defer('cdr_raw', 'cdr_zip').get(pk=line.document_id)
        owner = FiscalAnnulmentRequest.objects.filter(summary_line=line).first()
        if owner is None or owner.status not in FISCAL_ANNULMENT_OPEN_STATES:
            return 'request_not_open', (f'La baja de {boleta.document_id} no tiene una solicitud de anulación abierta '
                                        f'que la respalde: no se transmite. Se gestiona desde Anulaciones y ajustes.')
        if has_customer_evidence(boleta):
            return 'delivery_evidence', (f'{boleta.document_id} tiene evidencia de entrega al cliente: su baja no se '
                                         f'transmite. REQUIERE REVISIÓN; corresponde una nota de crédito.')
        if boleta.not_granted_at is None:
            return 'attestation_missing', (f'{boleta.document_id} ya no tiene la atestación firmada de que no se '
                                           f'entregó: su baja no se transmite. REQUIERE REVISIÓN.')
        limit = boleta_void_deadline(boleta)
        if limit is None:
            return 'state_uncertain', (f'{boleta.document_id} no está informada por un resumen aceptado: su baja no '
                                       f'se transmite. REQUIERE REVISIÓN.')
        if today > limit:
            return 'deadline_passed', (f'El plazo para dar de baja {boleta.document_id} venció el {limit.isoformat()}: '
                                       f'no se transmite. REQUIERE REVISIÓN; corresponde una nota de crédito.')
        note = _live_note_against(boleta)
        if note is not None:
            return 'note_in_flight', (f'{boleta.document_id} tiene la nota {note.document_id} en curso o aceptada: su '
                                      f'baja no se transmite. REQUIERE REVISIÓN.')
    return None


def create_void_summary(document, *, key_pem: bytes, cert_pem: bytes, credentials_environment: str | None = None,
                        issue_date: date | None = None) -> FiscalDailySummaryDocument:
    """
    The boleta's baja: a summary of its own with ONE line, condition 3 («anulado»), of the boleta's issue date
    (RS 097-2012 art. 14.2: «un resumen diario correspondiente al día de emisión»), generated AND signed as one act —
    the same builder, signature and correlativo reservation as any summary. Returns the line.

    Under the boleta's row lock: the boleta must be INFORMED by a live condition-1 line in an ACCEPTED summary, and
    have no live void line (the partial unique index backs that): a live one refuses, whoever made it (review of
    #514) — the engine only calls this for a request that has no line yet. Its own summary, never mixed with the day's
    condition-1 lines: a rejection of one never frees the other. Sending is `submit_daily_summary`, polling
    `poll_daily_summary`; the caller (the annulment engine) re-checks the void's conditions before each.
    """
    if document.document_type != FiscalDocumentType.RECEIPT:
        raise FiscalError('Sólo una boleta se da de baja por el resumen diario.')
    issue_date = issue_date or timezone.localdate()
    with transaction.atomic():
        boleta = (FiscalDocument.objects.select_for_update().defer('cdr_raw', 'cdr_zip')
                  .get(pk=document.pk))
        informed = informing_line(boleta)
        if informed is None or not informed.summary.is_accepted:
            raise FiscalError(
                f'{boleta.document_id} no está informada por un resumen diario ACEPTADO: no hay baja que comunicar '
                f'todavía (primero se informa).')
        existing = void_line(boleta)
        if existing is not None:
            raise FiscalError(
                f'{boleta.document_id} ya tiene una baja en curso ({existing.summary.identifier}): no se arma otra.')
        reference_date = timezone.localtime(boleta.issued_at, timezone.get_default_timezone()).date()
        summary = None
        for _attempt in range(2):
            try:
                summary = _create_summary(boleta.company, boleta.environment, reference_date, issue_date, [boleta],
                                          condition_code=CONDITION_VOID)
                break
            except IntegrityError:
                # Review of #514: another generation took the same summary number at once. Once retried; then said.
                continue
        if summary is None:
            raise FiscalError('Otro resumen tomó el mismo número a la vez: reintente en un momento.')
        sign_daily_summary(summary, key_pem=key_pem, cert_pem=cert_pem,
                           credentials_environment=credentials_environment)
        return summary.lines.get()


#: Catálogo N.º 06 código `0` («sin documento») y su equivalente vacío: en la
#: BOLETA el consumidor final va con tipo/número `0`, pero en el RESUMEN la Guía
#: exige el GUIÓN `-` cuando no se cuenta con la información (RC-ANON-01, §22).
_ANON_DOC_TYPES = frozenset({'0', ''})


def _summary_customer(doc_type: str, doc_number: str) -> dict:
    """Traduce el adquirente de la boleta a como debe ir en la LÍNEA del resumen.

    Consumidor final sin documento → `-`/`-` (no `0`/`0`). Un adquirente
    identificado (DNI/CE/RUC) se traslada tal cual.
    """
    if (doc_type or '') in _ANON_DOC_TYPES:
        return {'customer_doc_type': '-', 'customer_doc_number': '-'}
    return {'customer_doc_type': doc_type, 'customer_doc_number': doc_number or '-'}


def _summary_reference(document) -> dict:
    """PR-6: the boleta a note modifies, as its summary line names it; nothing for a boleta."""
    if document.document_type not in (FiscalDocumentType.CREDIT_NOTE, FiscalDocumentType.DEBIT_NOTE):
        return {}
    original = document.original_document
    return {'reference_id': original.document_id, 'reference_type': original.document_type}


def _line_percent(document) -> Decimal:
    """La tasa del IGV que firmó la boleta, en porcentaje (`tax_rate` 0.1800 → 18.00). RC-IGV-RATE-01."""
    return (Decimal(document.tax_rate) * 100).quantize(Decimal('0.01'))


def _build_summary_data(summary: FiscalDailySummary) -> SummaryData:
    rows = list(summary.lines.select_related('document__original_document')
                .defer(*_DOCUMENT_BLOBS, 'document__original_document__cdr_raw',
                       'document__original_document__cdr_zip', 'document__original_document__signed_xml')
                .order_by('line_id'))
    if not rows:
        raise FiscalError('El resumen no tiene boletas.')
    issuer = rows[0].document  # todas comparten emisor: es de UNA empresa
    # Defensa en profundidad: el invariante «un resumen, un emisor» se afirma, no
    # se supone. La creación ya lo garantiza (scope por empresa); si alguna vez no,
    # se falla cerrado en vez de emitir un resumen con emisores mezclados.
    if any(row.document.issuer_tax_id != issuer.issuer_tax_id for row in rows):
        raise FiscalError('Un resumen no puede mezclar emisores distintos.')
    lines = tuple(
        SummaryLine(
            line_id=row.line_id, document_type=row.document.document_type,
            document_id=row.document.document_id,
            **_summary_customer(row.document.customer_doc_type,
                                row.document.customer_doc_number),
            condition_code=row.condition_code,
            total=row.document.total,
            taxable_amount=row.document.taxable_amount,
            exempt_amount=Decimal('0.00'), unaffected_amount=Decimal('0.00'),
            tax_amount=row.document.tax_amount,
            tax_percent=_line_percent(row.document),
            **_summary_reference(row.document))
        for row in rows
    )
    return SummaryData(
        identifier=summary.identifier, issue_date=summary.issue_date,
        reference_date=summary.reference_date,
        supplier_ruc=issuer.issuer_tax_id,
        supplier_name=issuer.issuer_legal_name, lines=lines)


def sign_daily_summary(summary: FiscalDailySummary, *, key_pem: bytes,
                       cert_pem: bytes, credentials_environment: str | None = None) -> FiscalDailySummary:
    """
    Construye el XML del resumen desde sus boletas (inmutables) y lo firma.

    Idempotente: si ya está firmado, se devuelve. Tras firmar, el `signed_xml` es
    la evidencia y no se reconstruye (§51).
    """
    if summary.signed_xml:
        return summary
    # G6: only with credentials resolved for THIS summary's environment.
    from .fiscal_config import refuse_credentials_of_another_environment
    refuse_credentials_of_another_environment(credentials_environment, summary.environment)
    if summary.status not in (FiscalSummaryStatus.GENERATED,):
        raise FiscalError(
            f'Un resumen en estado «{summary.get_status_display()}» no se firma.')

    data = _build_summary_data(summary)
    xml = build_summary_xml(data)
    # Validación estructural local antes de firmar (RC-XSD-01): si el XML no
    # cumple la estructura del Resumen, falla aquí en microsegundos y no tras la
    # red. No sustituye al XSD oficial, lo complementa.
    validate_summary_structure(xml)
    signed = signing.sign_invoice(
        etree.fromstring(xml), key_pem=key_pem, cert_pem=cert_pem)
    signed_bytes = etree.tostring(signed, xml_declaration=True, encoding='UTF-8')

    summary.signed_xml = signed_bytes.decode('utf-8')
    summary.signed_xml_sha256 = hashlib.sha256(signed_bytes).hexdigest()
    summary.status = FiscalSummaryStatus.SIGNED
    summary.save(update_fields=[
        'signed_xml', 'signed_xml_sha256', 'status', 'updated_at'])
    return summary


#: FISCAL-SUMMARY-AUTO. First half of the PostgreSQL advisory lock that keeps ONE summary run per company at a
#: time — the scheduled one (`fiscal_daily_summary_auto`) and the operator's (`fiscal_daily_summary --apply`/
#: `--status`). The second half is the company's pk. «RCSD» in ASCII, inside a signed int4.
SUMMARY_RUN_LOCK_CLASS = 0x52435344

logger = logging.getLogger(__name__)


class FiscalSummaryRunBusy(FiscalError):
    """Another summary run (scheduled or manual) holds this company's lock. Nothing was done."""


@contextmanager
def summary_run_lock(company):
    """
    One summary run per company at a time, across processes: a SESSION advisory lock (it outlives the short
    transactions the services open and close inside the run). Busy → `FiscalSummaryRunBusy`, at once, without
    waiting. Released on the way out, whatever happened. Without PostgreSQL (the SQLite copy of the E2E pass)
    there is nothing to lock against and it does not lock.
    """
    if connection.vendor != 'postgresql':
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [SUMMARY_RUN_LOCK_CLASS, company.pk])
        acquired = cursor.fetchone()[0]
    if not acquired:
        raise FiscalSummaryRunBusy(
            f'Otra pasada del resumen diario de {company.slug} está en curso (programada o manual): ocupado. '
            f'No se hizo nada; repita cuando termine.')
    try:
        yield
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s, %s)', [SUMMARY_RUN_LOCK_CLASS, company.pk])
        except Exception:  # noqa: BLE001 — closing the session releases it anyway
            logger.warning('No se pudo soltar el candado del resumen diario de la empresa %s.', company.pk)


class FiscalSummaryInProgress(FiscalError):
    """Ya hay un envío en curso para este resumen. No se llama otra vez."""


class FiscalSummaryInterrupted(FiscalError):
    """Un envío anterior empezó y nunca terminó: el resumen pasó a incierto. No se envía."""


def submit_daily_summary(summary: FiscalDailySummary, provider, *, actor=None
                         ) -> FiscalDailySummary:
    """
    Envía el resumen con `sendSummary` y PERSISTE el ticket antes de nada (§8).

    Claim → red → finalize (§48/§50): se marca «en curso» bajo bloqueo, se suelta
    el bloqueo, se llama a SUNAT, y se guarda el ticket bajo bloqueo. Dos envíos
    simultáneos NO crean dos tickets: el segundo ve la marca y se retira. Un fallo
    de red deja el resumen reintentable, sin ticket inventado (§49).

    Una marca «en curso» que nunca se cerró es un proceso que murió a mitad del envío,
    quizá DESPUÉS de transmitir. Dentro de la ventana se responde «espere»; pasada, el
    resumen pasa a SUBMISSION_UNKNOWN bajo bloqueo, queda en la bitácora (a nombre de
    `actor`, si lo hay) y se niega con `FiscalSummaryInterrupted`. Reenviarlo podría
    duplicar el RC, y el rechazo por duplicado liberaría las boletas para otro resumen.
    """
    refuse_other_environment(summary, provider)
    if not summary.signed_xml:
        raise FiscalError('El resumen no está firmado.')
    if summary.is_accepted:
        return summary

    # CLAIM bajo bloqueo.
    limite = timezone.now() - timedelta(minutes=STALE_SUBMISSION_MINUTES)
    voids = list(summary.lines.filter(condition_code=CONDITION_VOID).order_by('document_id')
                 .values_list('document_id', flat=True))
    with transaction.atomic():
        if voids:
            # FISCAL-ANNUL-01 PR-5, review of #514: a baja summary (condition 3) goes out only through the void's
            # gate, whoever sends it. Its boletas are locked FIRST, in pk order, then the summary — the order of the
            # RA and of a delivery being recorded — and the gate is read under those locks, in the same scope as the
            # claim: a delivery being recorded makes the send wait; one already recorded refuses it.
            list(FiscalDocument.objects.select_for_update().filter(pk__in=voids).order_by('pk').only('pk'))
        fresh = FiscalDailySummary.objects.select_for_update().get(pk=summary.pk)
        if voids and not fresh.ticket and not fresh.is_accepted:
            blocked = void_summary_blocked_reason(fresh)
            if blocked is not None:
                raise FiscalVoidSummaryBlocked(*blocked)
        if fresh.is_accepted:
            return fresh
        if fresh.ticket:
            # Ya tiene ticket: está en la cola de SUNAT. No se reenvía; se consulta.
            return fresh
        if not fresh.lines.filter(superseded=False).exists():
            # FISCAL-ANNUL-01 PR-5: una baja retirada (o un resumen rechazado) ya no informa nada. Se relee bajo
            # el bloqueo del resumen, el mismo que toma el retiro, antes de marcar el envío.
            raise FiscalError(f'{fresh.identifier} fue retirado o rechazado: no se transmite. Su número queda gastado.')
        # RC-TIMEOUT-01 (§12/§13): un envío con resultado INCIERTO NO se reenvía
        # por el flujo normal —podría duplicar en SUNAT—. Exige revisión manual.
        if fresh.status == FiscalSummaryStatus.SUBMISSION_UNKNOWN:
            raise FiscalError(
                f'El envío de {fresh.identifier} quedó con resultado INCIERTO: '
                f'puede existir un ticket que no recibimos. No se reenvía a ciegas; '
                f'requiere verificar en SUNAT y decidir la retransmisión de forma '
                f'explícita (RC-TIMEOUT-01).')
        if fresh.status not in _SUBMITTABLE_STATES:
            raise FiscalError(
                f'Un resumen en estado «{fresh.get_status_display()}» no se envía.')
        if fresh.submitting_since and fresh.submitting_since >= limite:
            raise FiscalSummaryInProgress(
                f'Ya hay un envío en curso para {fresh.identifier}. Espere.')
        interrupted = fresh.submitting_since is not None
        if interrupted:
            mark_interrupted(fresh, unknown_status=FiscalSummaryStatus.SUBMISSION_UNKNOWN,
                             action=_SUMMARY_INTERRUPTED_ACTION, target_type='fiscal_daily_summary', actor=actor)
        else:
            fresh.submitting_since = timezone.now()
            fresh.save(update_fields=['submitting_since', 'updated_at'])
    if interrupted:
        raise FiscalSummaryInterrupted(interrupted_message(fresh.identifier))

    # RC-ID-01: el nombre del archivo lleva la fecha de GENERACIÓN (regla 2346) y
    # coincide con el cbc:ID (regla 2220).
    name = packaging.summary_name(
        _issuer_ruc(fresh), fresh.issue_date, fresh.correlativo)
    zip_bytes = packaging.build_zip(name, fresh.signed_xml.encode('utf-8'))

    result = provider.send_summary(filename=f'{name}.ZIP', zip_bytes=zip_bytes)

    # FINALIZE bajo bloqueo.
    with transaction.atomic():
        fresh = FiscalDailySummary.objects.select_for_update().get(pk=summary.pk)
        fresh.submitting_since = None
        if fresh.ticket:  # otro envío ganó la carrera
            fresh.save(update_fields=['submitting_since', 'updated_at'])
            return fresh
        if result.outcome == SummaryOutcome.TICKET:
            fresh.ticket = result.ticket
            fresh.status = FiscalSummaryStatus.SUBMITTED
        elif result.outcome == SummaryOutcome.TRANSPORT_ERROR:
            # Demostrablemente NO transmitido (fallo de conexión): seguro reintentar.
            fresh.status = FiscalSummaryStatus.SUBMISSION_ERROR
            fresh.sunat_response_code = result.status_code
            fresh.sunat_response_message = result.safe_message
        else:
            # TRANSPORT_UNKNOWN / respuesta sin ticket: se transmitió pero el
            # resultado es INCIERTO. NO reintentable por el flujo normal (§14).
            fresh.status = FiscalSummaryStatus.SUBMISSION_UNKNOWN
            fresh.sunat_response_code = result.status_code
            fresh.sunat_response_message = result.safe_message
        fresh.save(update_fields=[
            'submitting_since', 'ticket', 'status', 'sunat_response_code',
            'sunat_response_message', 'updated_at'])
    return fresh


_SUMMARY_INTERRUPTED_ACTION = 'fiscal_summary_submission_interrupted'

#: `claim_state` answers.
CLAIM_IN_PROGRESS = 'in_progress'
CLAIM_INTERRUPTED = 'interrupted'


def claim_state(record, now=None) -> str:
    """
    The send mark of an RC or an RA: '' (none), `CLAIM_IN_PROGRESS` (inside the window: somebody is sending
    it right now) or `CLAIM_INTERRUPTED` (older than the window: the attempt died, perhaps after it left).
    """
    since = getattr(record, 'submitting_since', None)
    if since is None:
        return ''
    limit = (now or timezone.now()) - timedelta(minutes=STALE_SUBMISSION_MINUTES)
    return CLAIM_IN_PROGRESS if since >= limit else CLAIM_INTERRUPTED


def interrupted_message(identifier: str) -> str:
    return (f'{identifier}: un envío anterior empezó y nunca terminó. Pudo llegar a SUNAT, así que queda con '
            f'resultado INCIERTO y no se reenvía. Verificar en SUNAT antes de decidir.')


def mark_interrupted(fresh, *, unknown_status: str, action: str, target_type: str, actor) -> None:
    """
    Turn an interrupted claim into SUBMISSION_UNKNOWN and audit it. The caller holds the row lock.
    Shared by the RC and the RA, by their send and by their poll. No secret in the audit.
    """
    from .models import AdminAuditLog

    claimed_at = fresh.submitting_since
    fresh.status = unknown_status
    fresh.submitting_since = None
    fresh.sunat_response_code = ''
    fresh.sunat_response_message = INTERRUPTED_SUBMISSION_MESSAGE
    fresh.save(update_fields=['status', 'submitting_since', 'sunat_response_code',
                              'sunat_response_message', 'updated_at'])
    AdminAuditLog.log(
        actor=actor, action=action, target_type=target_type, target_id=fresh.pk, company=fresh.company,
        metadata={'identifier': fresh.identifier, 'reason': 'interrupted_claim', 'status': fresh.status,
                  'claimed_at': claimed_at.isoformat() if claimed_at else '',
                  'stale_minutes': STALE_SUBMISSION_MINUTES, 'signed_xml_sha256': fresh.signed_xml_sha256})


def settle_interrupted_claim(model, pk, *, submittable, unknown_status: str, action: str, target_type: str,
                             actor=None):
    """
    Outside a send: if the row (no ticket, still sendable) carries a STALE claim, turn it uncertain under the
    lock and return it; otherwise return None and change nothing. So the poll path surfaces it in the ordinary
    uncertain handling instead of leaving it «signed» with no way forward (review of #497).
    """
    with transaction.atomic():
        fresh = model.objects.select_for_update().get(pk=pk)
        if fresh.ticket or fresh.status not in submittable or claim_state(fresh) != CLAIM_INTERRUPTED:
            return None
        mark_interrupted(fresh, unknown_status=unknown_status, action=action, target_type=target_type,
                         actor=actor)
        return fresh


def _issuer_ruc(summary: FiscalDailySummary) -> str:
    row = summary.lines.select_related('document').defer(*_DOCUMENT_BLOBS).order_by('line_id').first()
    if row is None:
        raise FiscalError('El resumen no tiene boletas.')
    return row.document.issuer_tax_id


def _fault_code(raw: str) -> str:
    """`soap-env:Client.0127` → `0127`, `soap-env:Server` → `Server`: the last segment, within the column."""
    code = (raw or '').strip().replace(':', '.').rsplit('.', 1)[-1]
    return code[:FiscalDailySummary._meta.get_field('sunat_response_code').max_length]


def poll_daily_summary(summary: FiscalDailySummary, provider, *, actor=None) -> SummaryPollResult:
    """
    Consulta el ticket (`getStatus`) y aplica el CDR si el proceso terminó.

    `98` (en proceso) deja el resumen SUBMITTED (hay que volver a consultar). Un
    fallo de red NO pierde el ticket: se queda SUBMITTED, reintentable (§25). El
    CDR se aplica al RESUMEN entero (§52): un rechazo libera sus boletas para un
    resumen nuevo; una aceptación no cambia el estado individual de las boletas
    (su condición de «informada en resumen aceptado» la lleva la fila de inclusión).
    """
    refuse_other_environment(summary, provider)
    if not summary.ticket:
        # Sin ticket y con una marca de envío vieja: un envío murió a mitad. Se vuelve
        # incierto aquí también (sin llamar a SUNAT), para que no quede «firmado» sin salida.
        if settle_interrupted_claim(
                FiscalDailySummary, summary.pk, submittable=_SUBMITTABLE_STATES,
                unknown_status=FiscalSummaryStatus.SUBMISSION_UNKNOWN, action=_SUMMARY_INTERRUPTED_ACTION,
                target_type='fiscal_daily_summary', actor=actor):
            raise FiscalSummaryInterrupted(interrupted_message(summary.identifier))
        raise FiscalError(
            'El resumen no tiene ticket: no se ha enviado o el envío quedó '
            'incierto. Envíelo antes de consultar.')
    if summary.is_accepted or summary.status == FiscalSummaryStatus.REJECTED:
        return SummaryPollResult(summary, 'already_terminal',
                                 sunat_code=summary.sunat_response_code)

    result = provider.get_ticket_status(ticket=summary.ticket)

    if result.status == TicketStatus.PROCESSING:
        return SummaryPollResult(summary, 'processing', sunat_code=result.status_code)
    if result.status == TicketStatus.UNKNOWN_RESPONSE:
        # SUNAT contestó algo que no es un veredicto (p. ej. un fault 0127 «El ticket no
        # existe»). NO es un fallo de red que se reintenta en bucle: se GUARDA para que se
        # vea en el panel y en la bitácora. Tampoco es un rechazo: el resumen sigue abierto
        # (SUBMITTED, con su ticket) y sus boletas siguen en él. Lo resuelve una persona.
        with transaction.atomic():
            fresh = FiscalDailySummary.objects.select_for_update().get(pk=summary.pk)
            if fresh.is_accepted or fresh.status == FiscalSummaryStatus.REJECTED:
                return SummaryPollResult(fresh, 'already_terminal',
                                         sunat_code=fresh.sunat_response_code)
            fresh.sunat_response_code = _fault_code(result.status_code)
            fresh.sunat_response_message = (result.safe_message or '')[:500]
            fresh.save(update_fields=['sunat_response_code', 'sunat_response_message', 'updated_at'])
        return SummaryPollResult(fresh, result.status.value,
                                 sunat_code=result.status_code,
                                 safe_message=result.safe_message)
    if result.status == TicketStatus.TRANSPORT_ERROR:
        # No terminal: el ticket sigue vivo, se reintenta luego. No se pierde.
        return SummaryPollResult(summary, result.status.value,
                                 sunat_code=result.status_code,
                                 safe_message=result.safe_message)

    # COMPLETED / ERROR: debe traer un CDR. Sin él, no se concluye.
    cdr = result.cdr
    if cdr is None or not cdr.cdr_xml:
        keep_unreadable_zip(FiscalDailySummary, summary.pk, cdr)
        return SummaryPollResult(summary, 'no_cdr', sunat_code=result.status_code)
    return _apply_summary_cdr(summary, cdr)


def _apply_summary_cdr(summary: FiscalDailySummary, cdr) -> SummaryPollResult:
    from .fiscal.cdr import CdrParseError, cdr_matches_document, parse_cdr

    if cdr.outcome not in _CDR_OUTCOME_TO_STATUS:
        # Llegó un CDR pero su código no resuelve a terminal: no terminal.
        return SummaryPollResult(summary, 'cdr_inconclusive',
                                 sunat_code=cdr.response_code)
    # BINDING (§42): el CDR debe corresponder a ESTE resumen (su ReferenceID es el
    # RC, no una boleta). Uno de otro resumen no se aplica.
    try:
        rep = parse_cdr(cdr.cdr_xml)
    except CdrParseError:
        return SummaryPollResult(summary, 'cdr_unreadable',
                                 sunat_code=cdr.response_code)
    if not cdr_matches_document(
            rep, document_id=summary.identifier,
            issuer_tax_id=_issuer_ruc(summary)):
        return SummaryPollResult(summary, 'cdr_mismatch',
                                 sunat_code=cdr.response_code)

    new_status = _CDR_OUTCOME_TO_STATUS[cdr.outcome]

    with transaction.atomic():
        fresh = FiscalDailySummary.objects.select_for_update().get(pk=summary.pk)
        if fresh.is_accepted or fresh.status == FiscalSummaryStatus.REJECTED:
            return SummaryPollResult(fresh, 'already_terminal',
                                     sunat_code=fresh.sunat_response_code)
        fresh.status = new_status
        fresh.sunat_response_code = cdr.response_code
        fresh.sunat_response_message = cdr.safe_message
        fresh.save(update_fields=[
            'status', 'sunat_response_code', 'sunat_response_message', 'updated_at',
            *record_cdr_evidence(fresh, cdr)])
        if new_status == FiscalSummaryStatus.REJECTED:
            # El rechazo es del RESUMEN entero (§52). Se liberan sus boletas para
            # poder informarlas en un resumen nuevo; NO se anulan las boletas. Una baja
            # rechazada (estado 3) libera igual: la boleta sigue informada y viva.
            fresh.lines.update(superseded=True)
        elif fresh.is_accepted:
            # FISCAL-MAIL-COPY: cada boleta informada («adicionar») queda liquidada ahora. Aquí sólo se
            # ENCOLA su copia (savepoint propio, nunca rompe esta transacción): hasta 500 boletas no se
            # dibujan ni se envían dentro de la consulta; las envía `send_fiscal_copies`.
            from .fiscal_mail_copy import enqueue as enqueue_fiscal_copy

            enqueue_fiscal_copy(list(fresh.lines.filter(superseded=False, condition_code='1')
                                     .values_list('document_id', flat=True)), send=False)

    # FISCAL-ANNUL-01 (PR-5/PR-6): the annulment requests whose baja line or boleta note this summary carried follow
    # SUNAT's verdict now. The summary's own result is already committed: a failure here is logged and «Consultar»
    # syncs the request later; it never undoes the verdict.
    try:
        from .fiscal_annulment_services import sync_for_summary

        sync_for_summary(fresh)
    except Exception:  # noqa: BLE001 — the verdict stands; the request is synced on its next check
        logger.exception('No se pudo actualizar las solicitudes de anulación del resumen %s.', fresh.pk)

    return SummaryPollResult(
        fresh, 'reconciled', sunat_code=cdr.response_code,
        safe_message=cdr.safe_message)
