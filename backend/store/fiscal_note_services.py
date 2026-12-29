"""
Emitir una Nota de Crédito (07) o de Débito (08) sobre un comprobante original.

QUÉ ES UNA NOTA AQUÍ
--------------------
Un `FiscalDocument` más (tipo 07/08) que APUNTA al original (`original_document`)
con su motivo (Catálogo 09/10). Reutiliza toda la tubería de un comprobante:
serie, correlativo, firma, XSD, envío, CDR, reconciliación. Lo propio es la
relación con el original y el motivo.

EL ORIGINAL ES INMUTABLE (§15)
------------------------------
Emitir una nota NO toca el `signed_xml`, el CDR ni los totales del original. La
nota es un documento nuevo. Para una ANULACIÓN TOTAL (Catálogo 09 código 01 ó 06)
la nota refleja los MISMOS importes y líneas del original, que se leen de su XML
firmado —no de la Order, que pudo cambiar—.

FISCAL ≠ DINERO ≠ STOCK (§42/§43/§44)
-------------------------------------
Emitir una nota no devuelve dinero, no mueve stock, no cancela la Order ni el
Payment. Esos dominios se integran, explícitamente, en otra fase.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from lxml import etree

from .fiscal import builder, rules, schema, signing
from .fiscal.data import ALLOWANCE_LINE_TAXABLE, Line, NoteData, Party
from .fiscal.representation import NS as _REP_NS
from .fiscal.representation import parse_signed_invoice_for_representation
from .fiscal.rounding import unit_value
from .fiscal.xmlsafe import parse_untrusted
from .fiscal_services import FiscalError, _amount_in_words, _reserve
from .models import (
    FISCAL_NOTE_TYPES, FISCAL_ORIGINAL_TYPES, FiscalDocument,
    FiscalDocumentStatus, FiscalDocumentType,
)

#: Los motivos del Catálogo N.º 09 que SIGNIFICAN una reversión total: 01 anulación
#: de la operación, 02 anulación por error en el RUC y 06 devolución total. La nota de
#: crédito de este módulo SIEMPRE refleja el original entero, así que son los únicos
#: que admite (FISCAL-ANNUL-01, H2). Los demás (03 corrección de la descripción, 04/05
#: descuentos, 07 devolución por ítem, 08 bonificación, 09 disminución en el valor, 10
#: otros, 11/12 ajustes, 13 cuotas del crédito) piden importes propios —una NC
#: parcial, que todavía no existe— y con el importe total declararían algo falso.
FULL_REVERSAL_CREDIT_REASONS = ('01', '02', '06')


def _refuse_partial_credit_reason(note_type: str, reason_code: str) -> None:
    """
    Niega un motivo de NC que no es una reversión total (H2). Antes de reservar nada.

    También se llama al FIRMAR: una nota GENERADA antes de esta puerta con otro motivo
    no se firma (defensa en profundidad).
    """
    if note_type != FiscalDocumentType.CREDIT_NOTE or reason_code in FULL_REVERSAL_CREDIT_REASONS:
        return
    extra = ''
    if reason_code == '13':
        extra = (' El motivo 13 corrige el monto pendiente o las cuotas de una factura AL CRÉDITO, con '
                 'importe total 0 (validaciones 3260 y 3315 de SUNAT); este sistema sólo emite al contado.')
    raise FiscalError(
        f'Motivo {reason_code} del Catálogo N.º 09 no admitido: esta nota de crédito anula siempre el '
        f'comprobante completo, así que sólo acepta los motivos 01, 02 y 06 (anulación de la operación, '
        f'anulación por error en el RUC y devolución total).{extra} La nota de crédito parcial todavía no '
        f'existe; no se gastó ningún número.')


#: Una nota GENERADA sin clave de idempotencia y más vieja que esto se da por
#: ABANDONADA: nadie puede reanudarla (reanudar es repetir la clave) y su firma ya no
#: ocurrirá en la petición que la creó. El mismo margen que un envío en curso.
ABANDONED_KEYLESS_NOTE_MINUTES = 30

#: Estados en los que una nota no se firmó todavía.
_UNSIGNED_STATES = (FiscalDocumentStatus.PENDING, FiscalDocumentStatus.GENERATED)


class FiscalNoteConflict(FiscalError):
    """La clave de idempotencia ya atendió OTRA petición sobre este original (409)."""


class FullCreditNoteExists(FiscalError):
    """
    El original ya tiene una NC total VIVA (H4), y se dice CUÁL.

    Si esa nota está GENERADA SIN FIRMAR (`pending_signature`), la petición nueva no es
    una segunda nota: es casi siempre la misma, reintentada con otra clave porque el
    cliente perdió la suya tras un fallo al firmar. No se firma aquí —una petición con
    otra clave no reanuda nada en silencio—: se devuelven la nota y su clave para que el
    cliente la reanude EXPLÍCITAMENTE con esa misma clave. Sin esto la nota bloquearía
    para siempre la NC y la baja del comprobante.
    """

    def __init__(self, original: FiscalDocument, note: FiscalDocument, *, for_void: bool = False):
        self.note = note
        self.pending_signature = note.status in _UNSIGNED_STATES
        if self.pending_signature:
            tail = ('No se da de baja mientras esa nota exista.' if for_void
                    else 'No se emite una segunda.')
            message = (f'Hay una nota de crédito generada sin firmar ({note.document_id}) sobre '
                       f'{original.document_id}. Reintenta con su misma clave para firmarla. {tail}')
        elif for_void:
            message = (f'{original.document_id} tiene la nota de crédito {note.document_id} '
                       f'({note.get_status_display().lower()}) que lo anula por completo: no se da de baja.')
        else:
            message = (f'{original.document_id} ya tiene la nota de crédito {note.document_id} '
                       f'({note.get_status_display().lower()}), que lo anula por completo: no se emite una '
                       f'segunda. Sólo si SUNAT la rechaza o se da de baja se puede emitir otra.')
        super().__init__(message)

    @property
    def code(self) -> str:
        return 'credit_note_pending_signature' if self.pending_signature else 'credit_note_exists'

    def note_payload(self) -> dict:
        """Lo que el cliente necesita para reanudarla. La clave no es secreta: es la suya."""
        return {'id': self.note.pk, 'identifier': self.note.document_id, 'status': self.note.status,
                'request_key': self.note.note_request_key, 'note_reason_code': self.note.note_reason_code}


def _dead_unsigned_note_q():
    """
    Las notas sin firmar que YA NO pueden firmarse ni reanudarse, y por eso no
    bloquean el original (revisión de #502, hallazgo 1):

    - una NC GENERADA con un motivo fuera de 01/02/06 —creada antes de la puerta H2—:
      `sign_fiscal_note` la rechaza para siempre;
    - una nota GENERADA SIN CLAVE con más de `ABANDONED_KEYLESS_NOTE_MINUTES`: la clave
      es ahora obligatoria en la NC, y sin ella nadie puede volver a pedirla.

    SU NÚMERO QUEDA GASTADO Y SIN ENVIAR. Nunca se borra ni se recicla: el correlativo
    tiene un hueco que SUNAT no conoce, y qué se hace con él (dejarlo documentado,
    explicarlo en una fiscalización) lo decide el contador, no este módulo. Hasta esta
    puerta, el único camino que creaba notas era `create_fiscal_note` —desde
    `POST …/credit-notes|debit-notes/` y `fiscal_beta_smoke`—, que aceptaba cualquier
    motivo del Catálogo 09 y una clave vacía.
    """
    from datetime import timedelta

    from django.db.models import Q

    from django.db.models import Exists, OuterRef

    from .models import FiscalAnnulmentRequest

    limite = timezone.now() - timedelta(minutes=ABANDONED_KEYLESS_NOTE_MINUTES)
    # FISCAL-ANNUL-01: a note its annulment request WITHDREW (`descartada`) before signing it.
    withdrawn = FiscalAnnulmentRequest.objects.filter(credit_note=OuterRef('pk'), status='descartada')
    return Q(status__in=_UNSIGNED_STATES) & (
        ~Q(note_reason_code__in=FULL_REVERSAL_CREDIT_REASONS)
        | (Q(note_request_key='') & Q(created_at__lt=limite))
        | Q(Exists(withdrawn)))


def live_full_credit_note(original: FiscalDocument, *, exclude_pk=None) -> FiscalDocument | None:
    """
    La nota de crédito VIVA que ya anula `original` por completo, o `None` (H4).

    Toda NC de este módulo es una reversión total, así que cualquiera cuenta, sea cual
    sea su motivo. VIVA = todo lo que no sea rechazado por SUNAT ni dado de baja por
    una RA ACEPTADA: generada (y reanudable por su clave), firmada, enviada, con error
    de envío (se reintenta la misma), incierta y aceptada. Una RA todavía en vuelo no la
    libera —falla cerrado: si SUNAT rechaza la baja, la nota sigue en pie—, y una RA
    rechazada ya marcó su línea como superada. Las generadas que ya no pueden firmarse
    no cuentan (`_dead_unsigned_note_q`).
    """
    from django.db.models import Exists, OuterRef

    from .models import FiscalVoidCommunicationDocument, FiscalVoidStatus

    dada_de_baja = FiscalVoidCommunicationDocument.objects.filter(
        document=OuterRef('pk'), superseded=False,
        void_communication__status__in=(FiscalVoidStatus.ACCEPTED,
                                        FiscalVoidStatus.ACCEPTED_WITH_OBSERVATION))
    qs = (FiscalDocument.objects
          .filter(original_document=original, document_type=FiscalDocumentType.CREDIT_NOTE)
          .exclude(status=FiscalDocumentStatus.REJECTED)
          .exclude(Exists(dada_de_baja))
          .exclude(_dead_unsigned_note_q()))
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.defer('cdr_raw', 'cdr_zip', 'signed_xml').order_by('pk').first()


def _refuse_second_full_credit_note(original: FiscalDocument, *, exclude_pk=None) -> None:
    live = live_full_credit_note(original, exclude_pk=exclude_pk)
    if live is not None:
        raise FullCreditNoteExists(original, live)


def _original_is_eligible(original: FiscalDocument) -> None:
    """El original debe existir y estar en un estado que admita una nota (§10)."""
    if original.document_type not in FISCAL_ORIGINAL_TYPES:
        raise FiscalError('Sólo una factura o una boleta admiten notas.')
    if not original.signed_xml:
        raise FiscalError('El comprobante original no está firmado.')

    # UNA NOTA Y UNA BAJA SON EXCLUYENTES, Y LA EXCLUSIÓN VA EN LAS DOS DIRECCIONES.
    #
    # La baja ya se niega cuando hay una nota aceptada en contra del original
    # (ERP-FISCAL-5B). Faltaba lo simétrico: emitir una nota sobre una numeración que
    # está dada de baja —o en camino de estarlo— afirmaría corregir un comprobante
    # que ante SUNAT dejó de estar vigente. Se mira `superseded=False`, el mismo
    # predicado que usa el lado de la baja: una comunicación RECHAZADA libera sus
    # filas, así que lo que queda vivo es lo aceptado y lo que está en vuelo. Ante
    # una baja en vuelo se falla CERRADO: si luego se acepta, la nota sobraría.
    from .models import FiscalVoidCommunicationDocument

    if FiscalVoidCommunicationDocument.objects.filter(
            document=original, superseded=False).exists():
        raise FiscalError(
            f'{original.document_id} está incluido en una comunicación de baja viva '
            f'o aceptada: no se le emite una nota. Corregir con una nota y dar de '
            f'baja la numeración son caminos excluyentes.')
    if original.document_type == FiscalDocumentType.INVOICE:
        # Una factura debe estar ACEPTADA por SUNAT (tiene CDR): sobre una que no
        # existe para SUNAT no se emite una nota. SIGNED no basta (§10).
        if not original.is_accepted:
            raise FiscalError(
                'La factura original aún no está aceptada por SUNAT; no se le '
                'puede emitir una nota.')
    else:  # boleta
        # NC-BOL / ND-BOL (FISCAL-ANNUL-01 PR-6). La nota de una boleta lleva serie B (2399) y se informa por el
        # Resumen Diario, en su propia línea con la boleta que modifica (`fiscal_summary_services`); nunca por
        # `sendBill`. SUNAT la rechaza si la boleta no está informada (2989) o está anulada (2990): sólo se emite
        # sobre una boleta INFORMADA por un resumen ACEPTADO y sin una baja (estado 3) viva o aceptada. Se mira bajo
        # el bloqueo de la boleta, el mismo que toma su baja: una nota y una baja nunca pasan las dos.
        from .fiscal_summary_services import informing_line, void_line

        informed = informing_line(original)
        if informed is None or not informed.summary.is_accepted:
            raise FiscalError(
                f'La boleta {original.document_id} todavía no está informada por un resumen diario aceptado: '
                f'no se le emite una nota (SUNAT la rechazaría, 2989). Primero se informa la boleta.')
        if void_line(original) is not None:
            raise FiscalError(
                f'{original.document_id} tiene una baja por resumen diario viva o aceptada: no se le emite una '
                f'nota. Corregir con una nota y dar de baja son caminos excluyentes.')


_CENT = Decimal('0.01')


def check_debit_amounts(taxable, tax, *, rate=None) -> None:
    """
    The charge of a debit note, judged before any number is reserved (SEC-MONEY-01).

    Base and IGV are finite amounts greater than zero with at most two decimals (céntimos: nothing rounds them
    silently later), and the IGV is the original's rate applied to the base, within the céntimo SUNAT tolerates
    (rule 3291, the one `rules.validate` applies to an invoice). The note's line derives its percentage from these
    two figures, so without this a charge of any ratio would pass as «gravada».
    """
    for label, value in (('La base', taxable), ('El IGV', tax)):
        if not isinstance(value, Decimal) or not value.is_finite():
            raise FiscalError(f'{label} de la nota de débito no es un importe válido. No se gastó ningún número.')
        if value <= 0:
            raise FiscalError(f'{label} de la nota de débito debe ser mayor que cero. No se gastó ningún número.')
        if value != value.quantize(_CENT):
            raise FiscalError(f'{label} de la nota de débito admite como máximo dos decimales. '
                              f'No se gastó ningún número.')
    if rate is not None and rate > 0:
        from decimal import ROUND_HALF_UP

        expected = (taxable * rate).quantize(_CENT, rounding=ROUND_HALF_UP)
        if abs(expected - tax) > _CENT:
            percent = (rate * 100).quantize(_CENT)
            raise FiscalError(f'El IGV de la nota de débito ({tax}) no corresponde al {percent} % de la base '
                              f'({taxable}): debería ser {expected}. No se gastó ningún número.')


def create_fiscal_note(original: FiscalDocument, *, note_type: str,
                       reason_code: str, reason_description: str,
                       request_key: str = '',
                       taxable_amount: Decimal | None = None,
                       tax_amount: Decimal | None = None,
                       credentials_environment: str | None = None) -> tuple[FiscalDocument, bool]:
    """
    Crea (sin firmar) una nota sobre `original`. Idempotente por `request_key`.

    Sin `taxable_amount`/`tax_amount`, la nota es una ANULACIÓN TOTAL: refleja los
    importes del original. Con importes explícitos (p. ej. una ND que aumenta el
    valor), la nota los usa. La red no entra aquí (igual que en la factura).
    """
    if note_type not in FISCAL_NOTE_TYPES:
        raise FiscalError(f'Tipo de nota no soportado: {note_type!r}.')
    # SEC-MONEY-01 — the reason goes into the XML as it is: a character the XML cannot hold is refused here,
    # before any number, and not at signing (`rules.validate_note` says it again, inside the reservation).
    problem = rules.xml_text_problem(str(reason_description or ''))
    if problem:
        raise FiscalError(f'El motivo de la nota {problem}. No se gastó ningún número.')

    # El MOTIVO se comprueba contra su catálogo AQUÍ, antes de reservar nada. Si se
    # dejara para la firma —como estaba—, un motivo inventado gastaba un correlativo
    # que no vuelve antes de que nadie lo rechazara (§ reserva no ocurre en un
    # camino que falla). El catálogo depende del tipo: 09 para la NC, 10 para la ND.
    catalog = rules.CATALOG_09 if note_type == FiscalDocumentType.CREDIT_NOTE \
        else rules.CATALOG_10
    which = '09' if note_type == FiscalDocumentType.CREDIT_NOTE else '10'
    if reason_code not in catalog:
        raise FiscalError(
            f'Motivo {reason_code!r} no está en el Catálogo N.º {which}.')
    # H2: y en la NC, sólo los motivos de una reversión total. Antes de reservar nada.
    _refuse_partial_credit_reason(note_type, reason_code)
    # Y con CLAVE (revisión de #502): una NC sin clave que quedara GENERADA —la firma
    # falló después del número— no se podría reanudar y bloquearía el original.
    if note_type == FiscalDocumentType.CREDIT_NOTE and not request_key:
        raise FiscalError(
            'Una nota de crédito exige una clave de idempotencia (request_key): sin ella, un reintento '
            'no puede reanudar la nota ya numerada. No se gastó ningún número.')

    _original_is_eligible(original)

    # Idempotencia: una misma clave sobre el mismo original da la MISMA nota, si es la
    # MISMA petición; si no, `FiscalNoteConflict`.
    asked = dict(note_type=note_type, reason_code=reason_code,
                 taxable_amount=taxable_amount, tax_amount=tax_amount)
    if request_key:
        existing = _same_request(original, request_key, **asked)
        if existing is not None:
            return existing, False

    # H4: una sola NC total viva por original. Aquí, la negativa rápida; la que manda
    # es la de abajo, bajo el bloqueo de la fila del original.
    if note_type == FiscalDocumentType.CREDIT_NOTE:
        _refuse_second_full_credit_note(original)

    # Importes por TIPO, no por lo que traiga el cuerpo:
    #
    # - NOTA DE CRÉDITO: en esta fase es SIEMPRE una anulación total, así que
    #   refleja los importes del original. Un `taxable_amount`/`tax_amount` del
    #   cuerpo se IGNORA: dejar que el cliente fijara el importe de una NC de
    #   anulación abriría la puerta a una nota que no cuadra con lo que anula, y una
    #   NC parcial (con AllowanceCharge) es otra fase (§24). La vista tampoco los
    #   reenvía para una NC; esto es la defensa en profundidad.
    # - NOTA DE DÉBITO: es un cargo NUEVO; toma su base e IGV de quien la pide. Sin
    #   importe explícito, no hay cargo que declarar.
    if note_type == FiscalDocumentType.CREDIT_NOTE:
        taxable = original.taxable_amount
        tax = original.tax_amount
        total = original.total
    else:
        if taxable_amount is None or tax_amount is None:
            raise FiscalError(
                'Una nota de débito necesita el importe del cargo (base e IGV).')
        check_debit_amounts(taxable_amount, tax_amount, rate=original.tax_rate)
        taxable = taxable_amount
        tax = tax_amount
        total = taxable + tax

    from . import fiscal_config
    from .fiscal_services import (
        FiscalEnvironmentChanged, FiscalEnvironmentUnavailable, FiscalIssuingStopped, _environment_still,
        issuing_still_running,
    )

    # C3: en pausa no nace ninguna nota nueva. Antes de la serie y del número (y otra vez bajo el candado).
    if fiscal_config.new_documents_paused():
        raise FiscalIssuingStopped(fiscal_config.PAUSED, code='issuing_paused')
    had_console = fiscal_config._console_row() is not None
    try:
        series = fiscal_config.resolve_note_series(
            original.company, branch=original.order.fulfillment_branch,
            note_type=note_type, original_type=original.document_type)
    except fiscal_config.FiscalConfigError as exc:
        try:
            fiscal_config.resolve_environment(original.company)
        except fiscal_config.FiscalConfigError:
            raise FiscalEnvironmentUnavailable(str(exc)) from None     # C3b: its own code, never BETA instead
        raise
    if credentials_environment and credentials_environment != series.environment:
        # C3b + G6: the credentials were resolved and vetted for another environment than the series the note would
        # be numbered in. Refused before the number: none is spent.
        raise FiscalEnvironmentChanged(credentials_environment, series.environment)
    if series.environment != original.environment:
        # C3: una nota modifica un comprobante DE SU AMBIENTE. Una nota de producción
        # sobre una factura de BETA citaría un número que SUNAT no conoce.
        raise FiscalError(
            f'El comprobante {original.document_id} es del ambiente «{original.environment}» y la nota '
            f'se emitiría en «{series.environment}»: los ambientes no se mezclan.')

    try:
        with transaction.atomic():
            # C3b (before merging #476): a note is numbered under the same environment lock as an invoice or a
            # receipt. A pause or switch-off committed after the check above refuses here and nothing is reserved;
            # a console switched to another environment meanwhile is `environment_changed`.
            fiscal_config.lock_environment(exclusive=False)
            issuing_still_running(had_console=had_console)
            # BAJO EL BLOQUEO DE LA FILA DEL ORIGINAL, antes del número. Dos notas con
            # claves distintas, o una nota y una baja (`create_void_communication` toma el
            # mismo bloqueo), llegan a la vez: la fila las pone en cola y la segunda relee
            # lo que la primera ya confirmó. Una negativa aquí no gasta nada.
            locked = (FiscalDocument.objects.select_for_update()
                      .defer('cdr_raw', 'cdr_zip').get(pk=original.pk))
            _original_is_eligible(locked)
            if request_key:
                existing = _same_request(original, request_key, **asked)
                if existing is not None:
                    return existing, False
            if note_type == FiscalDocumentType.CREDIT_NOTE:
                _refuse_second_full_credit_note(original)        # H4
            number = _reserve(series)
            _environment_still(original.company, series, None)
            note = FiscalDocument.objects.create(
                order=original.order, company=original.company, series_ref=series,
                document_type=note_type, series=series.series, number=number,
                issued_at=timezone.now(), environment=series.environment,
                issuer_tax_id=original.issuer_tax_id,
                issuer_legal_name=original.issuer_legal_name,
                issuer_trade_name=original.issuer_trade_name,
                issuer_address=original.issuer_address,
                # La identidad del emisor es la del comprobante que se modifica,
                # logotipo incluido.
                logo_storage_key=original.logo_storage_key,
                logo_sha256=original.logo_sha256,
                customer_doc_type=original.customer_doc_type,
                customer_doc_number=original.customer_doc_number,
                customer_legal_name=original.customer_legal_name,
                currency=original.currency,
                taxable_amount=taxable, tax_amount=tax, total=total,
                tax_rate=original.tax_rate, status=FiscalDocumentStatus.GENERATED,
                original_document=original, note_reason_code=reason_code,
                note_reason_description=reason_description,
                note_request_key=request_key)
            # UNA NOTA QUE NO PASA LAS REGLAS NO GASTA NADA (CN-PROMO-LINES). Las reglas
            # locales se comprueban AQUÍ, con la fila y el número recién reservados y aún
            # dentro de la transacción: si fallan, el `FiscalError` deshace las dos cosas.
            # Antes sólo se comprobaban al firmar, cuando la fila y su correlativo ya estaban
            # confirmados: una nota imposible dejaba un número gastado y una nota GENERADA
            # que nunca se podría firmar. La firma vuelve a validar (defensa en profundidad).
            try:
                rules.validate_note(_note_to_data(note))
            except rules.FiscalRuleError as exc:
                raise FiscalError(str(exc)) from exc
    except IntegrityError:
        # Carrera de idempotencia: otra petición con la misma clave ganó.
        if request_key:
            existing = _same_request(original, request_key, **asked)
            if existing is not None:
                return existing, False
        raise
    return note, True


def _same_request(original: FiscalDocument, request_key: str, *, note_type: str, reason_code: str,
                  taxable_amount: Decimal | None, tax_amount: Decimal | None) -> FiscalDocument | None:
    """
    La nota que ya atendió esta clave sobre este original (no rechazada), si la hay.

    Y COMPRUEBA QUE SEA LA MISMA PETICIÓN (revisión de #502, hallazgo 2). La clave es
    única por original sin mirar el tipo (`fiscal_note_idempotent_per_original`), así
    que devolver lo que haya bajo ella daría un «listo» sobre una nota distinta de la
    pedida: otro tipo, otro motivo u otro cargo. Ante ese choque, `FiscalNoteConflict`.
    """
    existing = FiscalDocument.objects.filter(
        original_document=original, note_request_key=request_key,
    ).exclude(status=FiscalDocumentStatus.REJECTED).defer('cdr_raw', 'cdr_zip').order_by('-pk').first()
    if existing is None:
        return None
    differs = []
    if existing.document_type != note_type:
        differs.append('el tipo de nota')
    if existing.note_reason_code != reason_code:
        differs.append('el motivo')
    if (note_type == FiscalDocumentType.DEBIT_NOTE and existing.document_type == note_type
            and (existing.taxable_amount, existing.tax_amount) != (taxable_amount, tax_amount)):
        differs.append('el importe')
    if differs:
        raise FiscalNoteConflict(
            f'La clave de idempotencia {request_key!r} ya se usó para {existing.document_id} sobre '
            f'{original.document_id} con otro contenido ({", ".join(differs)}). Use una clave nueva para '
            f'otra petición: reutilizarla daría por hecha una nota que no se pidió.')
    return existing


def _discounted_original_lines(signed_xml) -> list[bool]:
    """
    Per line of the ORIGINAL (in order), whether its signed XML declares a line discount.

    A promotion is declared on the factura line it lowered (ERP-FISCAL-6): `cac:AllowanceCharge` with
    `ChargeIndicator=false` and code `00` (Catálogo N.º 53). That is the only line allowance this system
    emits; anything else on an original line (a charge, another code) cannot be mirrored by a note and
    fails CLOSED instead of producing a note SUNAT would recompute.
    """
    if isinstance(signed_xml, str):
        signed_xml = signed_xml.encode('utf-8')
    flags = []
    for line in parse_untrusted(signed_xml).findall('cac:InvoiceLine', _REP_NS):
        allowances = line.findall('cac:AllowanceCharge', _REP_NS)
        for allowance in allowances:
            charge = (allowance.findtext('cbc:ChargeIndicator', '', _REP_NS) or '').strip().lower()
            code = (allowance.findtext('cbc:AllowanceChargeReasonCode', '', _REP_NS) or '').strip()
            if charge != 'false' or code != ALLOWANCE_LINE_TAXABLE:
                raise FiscalError(
                    f'La línea {len(flags) + 1} del comprobante original declara un cargo o descuento '
                    f'(indicador {charge!r}, código {code!r}) que una nota de crédito no sabe reflejar.')
        flags.append(bool(allowances))
    return flags


def _note_lines(note: FiscalDocument) -> tuple[Line, ...]:
    """
    Las líneas de la nota, elegidas por el TIPO —la intención—, no por si los
    importes coinciden con los del original:

    - NOTA DE CRÉDITO (anulación total): las líneas del ORIGINAL, leídas de su XML
      firmado (inmutable), incluida su TASA declarada (`cbc:Percent`). Reflejar el
      original al pie de la letra exige tomar su porcentaje tal cual (18.00), no
      recomputarlo desde impuesto/base —eso produciría 18.06 en un precio no
      redondo y contradiría la línea que la nota debe espejar (REVIEW 5A)—.
    - NOTA DE DÉBITO (cargo explícito): una sola línea gravada por el importe dado.

    Antes se decidía por igualdad de importes, lo que confundía una ND cuyo importe
    casualmente igualaba al original con una anulación total (REVIEW 5A).
    """
    if note.document_type == FiscalDocumentType.CREDIT_NOTE:
        signed_xml = note.original_document.signed_xml
        rep = parse_signed_invoice_for_representation(signed_xml)
        discounted = _discounted_original_lines(signed_xml)
        lines = []
        for rl, has_discount in zip(rep.lines, discounted, strict=True):
            # La tasa del original, verbatim. Si el original no la declarara
            # (documento antiguo o ilegible), se cae al cálculo como último recurso.
            percent = rl.tax_percent if rl.tax_percent > 0 else (
                Decimal('0') if rl.line_amount == 0
                else (rl.tax_amount / rl.line_amount * 100).quantize(Decimal('0.01')))
            # CN-PROMO-LINES. Una línea con descuento `00` en el original se refleja con sus
            # importes DESPUÉS del descuento. La Nota de Crédito no tiene «cargos y descuentos por
            # ítem» (hoja `NotaCredito2_0` de las reglas de validación, campos 22–36) y su regla
            # 3271 (fila 254) es «valor de venta = valor unitario × cantidad», sin descuento: el
            # valor unitario de antes del descuento que lleva la factura no cuadraría. Se declara
            # el valor de venta por unidad (n(12,10), la misma aritmética de la factura); cantidad,
            # valor de venta, IGV, tasa y precio unitario son los del original, tal cual. Sin
            # descuento, la línea se copia como siempre, byte a byte.
            unit_price = (unit_value(rl.line_amount, rl.quantity) if has_discount
                          else rl.unit_price)
            lines.append(Line(
                # POS-CUSTOM-01: the original's own unit (`ZZ` for a service line); `NIU` when it said none.
                description=rl.description, quantity=rl.quantity, unit_code=rl.unit_code or 'NIU',
                unit_price=unit_price, unit_price_with_tax=rl.unit_price_with_tax,
                line_amount=rl.line_amount, tax_amount=rl.tax_amount,
                tax_percent=percent))
        if lines:
            return tuple(lines)

    # Nota de débito (o una NC sin líneas legibles en el original): una línea
    # gravada por el importe de la nota.
    unit = (note.taxable_amount).quantize(Decimal('0.0000000001'))
    percent = (Decimal('0') if note.taxable_amount == 0
               else (note.tax_amount / note.taxable_amount * 100).quantize(
                   Decimal('0.01')))
    return (Line(
        description=note.note_reason_description[:250] or 'AJUSTE',
        quantity=Decimal('1'), unit_code='NIU', unit_price=unit,
        unit_price_with_tax=note.total, line_amount=note.taxable_amount,
        tax_amount=note.tax_amount, tax_percent=percent),)


def _note_to_data(note: FiscalDocument) -> NoteData:
    issued = timezone.localtime(note.issued_at)
    return NoteData(
        document_type=note.document_type, serie=note.series,
        correlativo=note.number, issue_date=issued.date(),
        issue_time=issued.time().replace(microsecond=0),
        currency=note.currency,
        supplier=Party(doc_type='6', doc_number=note.issuer_tax_id,
                       legal_name=note.issuer_legal_name,
                       trade_name=note.issuer_trade_name,
                       address_line=note.issuer_address),
        customer=Party(doc_type=note.customer_doc_type,
                       doc_number=note.customer_doc_number,
                       legal_name=note.customer_legal_name),
        lines=_note_lines(note),
        taxable_amount=note.taxable_amount, tax_amount=note.tax_amount,
        total=note.total,
        amount_in_words=_amount_in_words(note.total, note.currency),
        original_id=note.original_document.document_id,
        original_type=note.original_document.document_type,
        reason_code=note.note_reason_code,
        reason_description=note.note_reason_description)


def sign_fiscal_note(note: FiscalDocument, *, key_pem: bytes,
                     cert_pem: bytes, credentials_environment: str | None = None) -> FiscalDocument:
    """Construye el XML de la nota, lo firma, lo valida y lo guarda."""
    if note.signed_xml:
        return note
    from .fiscal_services import refuse_signing_in_another_environment
    refuse_signing_in_another_environment(note)
    # G6: and only with credentials resolved for THIS note's environment.
    from .fiscal_config import refuse_credentials_of_another_environment
    refuse_credentials_of_another_environment(credentials_environment, note.environment)
    # H2, defensa en profundidad: una nota generada antes de la puerta con otro motivo.
    _refuse_partial_credit_reason(note.document_type, note.note_reason_code)
    # FISCAL-ANNUL-01: una nota que su solicitud de anulación retiró no se firma nunca.
    from .models import FiscalAnnulmentRequest

    if FiscalAnnulmentRequest.objects.filter(credit_note=note, status='descartada').exists():
        raise FiscalError(
            f'{note.document_id} pertenece a una solicitud de anulación retirada: no se firma. Su número '
            f'queda gastado y sin enviar.')
    # H4 al firmar: una NC generada que dejó de contar (abandonada) no se resucita si
    # entretanto otra NC total ocupó su lugar.
    if note.document_type == FiscalDocumentType.CREDIT_NOTE:
        _refuse_second_full_credit_note(note.original_document, exclude_pk=note.pk)

    data = _note_to_data(note)
    try:
        rules.validate_note(data)
    except rules.FiscalRuleError as exc:
        raise FiscalError(str(exc)) from exc

    root = etree.fromstring(builder.build_note_xml(data))
    signed = signing.sign_invoice(root, key_pem=key_pem, cert_pem=cert_pem)
    xml = etree.tostring(signed, xml_declaration=True, encoding='UTF-8')

    validate = (schema.validate_credit_note
                if note.document_type == FiscalDocumentType.CREDIT_NOTE
                else schema.validate_debit_note)
    try:
        validate(xml)
    except schema.SchemaError as exc:
        raise FiscalError(str(exc)) from exc

    note.signed_xml = xml.decode('utf-8')
    note.signed_xml_sha256 = hashlib.sha256(xml).hexdigest()
    note.digest_value = signing.digest_value(signed)
    note.status = FiscalDocumentStatus.SIGNED
    note.save(update_fields=[
        'signed_xml', 'signed_xml_sha256', 'digest_value', 'status', 'updated_at'])
    return note
