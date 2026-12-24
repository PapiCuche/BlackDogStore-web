"""
Emitir un comprobante electrónico a partir de una venta.

DÓNDE ESTÁ LA FRONTERA
----------------------
`store.fiscal` no conoce Django. Este módulo sí: es el que traduce un `Order` a
los datos planos que aquel espera, reserva el correlativo y guarda el resultado.
La separación permite probar el XML contra el esquema de SUNAT sin base de
datos, y evita que el generador pueda «arreglar» un importe consultando algo.

LA REGLA QUE ORDENA EL FLUJO: NADA DE RED DENTRO DE LA TRANSACCIÓN
------------------------------------------------------------------
    transacción:  crear documento, reservar correlativo, congelar snapshot
    commit
    después:      generar, firmar, enviar, registrar el resultado

Mantener abierta una transacción esperando a SUNAT bloquearía la fila del
contador durante segundos de red, y un fallo de SUNAT podría deshacer una venta
que ya se cobró. Lo que SUNAT diga se registra en un segundo paso, sobre un
documento que ya existe.

EL DINERO VIENE DE C2.1
-----------------------
`Order.taxable_amount`, `tax_amount`, `tax_rate` y `total` son el snapshot que la
venta congeló. Aquí se COPIAN. No se recalcula nada, y menos aún se vuelve a
dividir entre 1,18.

UN DESCUENTO SE DECLARA CON LO QUE LA VENTA CONGELÓ (ERP-FISCAL-6)
------------------------------------------------------------------
La venta ya rebajada tiene su desglose; lo que el comprobante necesita además es
el estado de ANTES de rebajar, y sale de `subtotal_amount` con la misma
autoridad de cálculo que hizo el resto del snapshot. Cupón y descuento manual se
declaran como un descuento GLOBAL; una promoción automática, en las líneas que
la recibieron, con la atribución que `promotion_services` congeló en la venta.
Nada de esto cambia un céntimo de lo cobrado: representa; no recalcula.
"""

from __future__ import annotations

import logging

import hashlib
from dataclasses import dataclass
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from lxml import etree

from . import fiscal_logo
from .fiscal_config import FiscalConfigError
from .fiscal import builder, packaging, rules, schema, signing
from .fiscal.data import (
    ALLOWANCE_GLOBAL_TAXABLE, ALLOWANCE_LINE_TAXABLE, Allowance, InvoiceData, Line,
    Party,
)
from .fiscal.provider import ProviderOutcome, ProviderResult
from .models import (
    FISCAL_NOTE_TYPES, FISCAL_ORIGINAL_TYPES, DiscountSource,
    FiscalDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalEnvironment, FiscalSeries,
    FiscalSubmissionAttempt, Order,
)

logger = logging.getLogger(__name__)

#: Los estados de `ProviderOutcome` traducidos al dominio. Se escribe el mapa en
#: vez de encadenar `if`: así se ve de un vistazo que TRANSPORT_ERROR y
#: UNKNOWN_RESPONSE NO caen en `REJECTED`, que es la distinción que importa.
OUTCOME_TO_STATUS = {
    ProviderOutcome.ACCEPTED: FiscalDocumentStatus.ACCEPTED,
    ProviderOutcome.ACCEPTED_WITH_OBSERVATION:
        FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION,
    ProviderOutcome.REJECTED: FiscalDocumentStatus.REJECTED,
    # «No informado»: no llegó a SUNAT y se reintenta el mismo documento.
    ProviderOutcome.TRANSPORT_ERROR: FiscalDocumentStatus.SUBMISSION_ERROR,
    # G5. Transmitido sin veredicto utilizable: SUNAT pudo registrarlo. Sólo se
    # reconcilia por su CDR; nunca se reenvía a ciegas.
    ProviderOutcome.TRANSPORT_UNKNOWN: FiscalDocumentStatus.SUBMISSION_UNKNOWN,
    ProviderOutcome.UNKNOWN_RESPONSE: FiscalDocumentStatus.SUBMISSION_UNKNOWN,
}

#: El `result` del intento cuando el adaptador falla fuera del transporte (H-03).
PROVIDER_EXCEPTION_RESULT = 'provider_exception'

#: El `result` del intento cuando `sendBill` devolvió un CDR que NO responde por
#: este comprobante (H-06): otro identificador, otro RUC, otro tipo, o un código
#: que no cuadra entre las dos lecturas. No se aplica; queda incierto.
CDR_MISMATCH_RESULT = 'cdr_mismatch'

#: Intentos cuyo final NO dice si SUNAT recibió el comprobante (FISCAL-PROD-02,
#: H-03/H-04). Tras uno de éstos no se transmite otra vez: se pregunta por el CDR.
#:
#: G5 (0200): el documento lo dice con su propio estado, `SUBMISSION_UNKNOWN`. El
#: último intento se sigue leyendo para las filas que la versión anterior dejó en
#: `SUBMISSION_ERROR` y para un intento abandonado (el proceso murió sin escribir
#: nada): en cuanto alguien pide enviar, el documento pasa a `SUBMISSION_UNKNOWN`,
#: y `manage.py fiscal_submission_unknown --mark --apply` lo hace con todas a la vez
#: (la migración 0200 no reescribe filas: la versión anterior no lee ese estado).
#: Un `transport_error` anterior a FISCAL-PROD-02 pudo ser un timeout de lectura
#: (antes se clasificaban juntos): se deja como estaba, sin reinterpretar el
#: historial.
UNCERTAIN_ATTEMPT_RESULTS = frozenset({
    ProviderOutcome.TRANSPORT_UNKNOWN.value,
    ProviderOutcome.UNKNOWN_RESPONSE.value,
    PROVIDER_EXCEPTION_RESULT,
    CDR_MISMATCH_RESULT,
})


class FiscalError(Exception):
    """Una venta que no puede convertirse en comprobante. Las vistas dan 400."""


def environment_word(value) -> str:
    """A client-supplied environment, as it may be echoed or audited: one of the known names, or «?»."""
    return value if value in (FiscalEnvironment.BETA, FiscalEnvironment.PRODUCTION) else '?'


class FiscalEnvironmentChanged(FiscalError):
    """
    C3b: la serie que tocaría es de otro ambiente de SUNAT que el fijado al empezar el cobro (la consola cambió
    entre medias, en cualquier sentido). No se reserva número ni se crea nada. La caja y la conversión de
    cotizaciones lo responden 409 `environment_changed`; quien no lo distingue lo trata como `FiscalError` (400).
    """

    def __init__(self, expected: str, current: str):
        super().__init__(
            f'El ambiente de SUNAT cambió («{expected}» → «{current}»): no se emite. Vuelve a cargar la pantalla.')
        self.expected, self.current = expected, current


class FiscalEnvironmentUnavailable(FiscalError, FiscalConfigError):
    """
    C3b: the environment cannot be decided any more (production chosen and not usable) while resolving the series,
    reserving the number or signing. Nothing is issued, never in BETA instead: `environment_unavailable` (400 at the
    till, 503 in «Emitir»). Also a `FiscalConfigError`, so the callers that answer one with a 503 keep doing so.
    """


class FiscalIssuingStopped(FiscalError):
    """
    C3b (re-review of #476): the console was PAUSED (`issuing_paused`) or switched OFF (`issuing_unavailable`), also
    when it happened after the checks made before the transaction: read again under the environment lock, so a
    document is never born after an emergency pause or switch-off that committed in between.
    """

    def __init__(self, message: str, *, code: str):
        super().__init__(message)
        self.code = code


def issuing_still_running(*, had_console: bool) -> None:
    """
    Raises `FiscalIssuingStopped` if the console was switched off or paused. Only the console can change while a
    request runs: without a console row the server's settings decide, they were checked before and do not move —
    unless the console was there when the emission started and has DISAPPEARED (revoked) since: then the settings
    decide again, and issuing off in them stops the emission (its absence is never read as «carry on»).
    """
    from . import fiscal_config

    active = fiscal_config._console_row()
    if active is None:
        if had_console and not fiscal_config.fiscal_enabled():
            raise FiscalIssuingStopped('La emisión electrónica no está habilitada en este servidor.',
                                       code='issuing_unavailable')
        return
    if not active.enabled:
        raise FiscalIssuingStopped('La emisión electrónica no está habilitada en este servidor.',
                                   code='issuing_unavailable')
    if active.paused:
        raise FiscalIssuingStopped(fiscal_config.PAUSED, code='issuing_paused')


def _environment_still(company, series: FiscalSeries, expected_environment: str | None) -> None:
    """
    C3b: the environment the server operates NOW is still the series' one. Raises `FiscalEnvironmentChanged`
    (409 for the callers that know it) or, if it cannot be decided any more, `FiscalEnvironmentUnavailable`. Looked
    up on the module, like `resolve_series`, so the pin and this check are decided by the same resolver.
    """
    from . import fiscal_config

    try:
        now = fiscal_config.resolve_environment(company)
    except fiscal_config.FiscalConfigError as exc:
        raise FiscalEnvironmentUnavailable(str(exc)) from None
    if now != series.environment:
        shown = environment_word(expected_environment) if expected_environment else series.environment
        raise FiscalEnvironmentChanged(shown, now)


def _same_environment(document: FiscalDocument, expected_environment: str | None) -> None:
    """C3b: an existing document is handed to a request that confirmed an environment only if it is of that one."""
    if expected_environment is not None and document.environment != expected_environment:
        raise FiscalEnvironmentChanged(environment_word(expected_environment), document.environment)


def keep_unreadable_zip(model, pk, result) -> bool:
    """
    Guarda el ZIP que SUNAT mandó y no se pudo abrir, con su hash. Nada más. (#179)

    Es evidencia de que SUNAT contestó algo, no una constancia: no toca `cdr_xml`,
    `cdr_raw`, `cdr_sha256` ni el estado.

    SÓLO DONDE NO HAY NINGUNA EVIDENCIA (decisión del propietario sobre #179): ni
    los bytes de un CDR (`cdr_raw`), ni el texto de un CDR histórico (`cdr_xml`,
    anterior a H-02), ni un ZIP ilegible archivado antes (`cdr_zip`). El primero
    que llega se queda; ninguno lo reemplaza. En los tres modelos `cdr_xml` es NOT
    NULL y su vacío es `''` (0081, 0085, 0090); `cdr_raw` y `cdr_zip` son nulos
    cuando no hay nada (0153).

    UN SOLO `UPDATE` CONDICIONADO, sin leer antes. Dos respuestas simultáneas: la
    segunda espera el bloqueo de fila de la primera y PostgreSQL vuelve a evaluar
    la condición sobre la fila ya escrita, así que no actualiza nada.
    """
    if result is None or result.cdr_xml or not result.cdr_zip:
        return False
    return bool(model.objects.filter(
        pk=pk, cdr_raw__isnull=True, cdr_xml='', cdr_zip__isnull=True,
    ).update(cdr_zip=result.cdr_zip, cdr_zip_sha256=hashlib.sha256(result.cdr_zip).hexdigest()))


def record_cdr_evidence(row, result) -> list[str]:
    """
    Guarda la constancia de SUNAT tal cual llegó. Devuelve los campos tocados. (H-02)

    Sirve a comprobantes, resúmenes y bajas, que guardan su CDR igual. Antes sólo
    quedaba el texto decodificado con 'replace' —un CDR que no es UTF-8 perdía
    bytes y su texto ya no reproducía `cdr_sha256`— y el ZIP de SUNAT se tiraba.
    Ahora quedan los bytes exactos (`cdr_raw`, cuyo hash es `cdr_sha256`) y el ZIP
    con el suyo. `cdr_xml` sigue siendo la lectura para pantallas y análisis.
    """
    raw = result.cdr_xml
    row.cdr_raw = raw
    row.cdr_sha256 = hashlib.sha256(raw).hexdigest()
    row.cdr_xml = raw.decode('utf-8', 'replace')
    row.cdr_zip = result.cdr_zip
    row.cdr_zip_sha256 = hashlib.sha256(result.cdr_zip).hexdigest() if result.cdr_zip else ''
    return ['cdr_xml', 'cdr_sha256', 'cdr_raw', 'cdr_zip', 'cdr_zip_sha256']


def _amount_in_words(total: Decimal, currency: str) -> str:
    """
    El importe en letras, que es un dato obligatorio del comprobante.

    La regla vive en `document_style`, que es de donde la leen también los
    documentos internos: un mismo importe se escribe igual en todos los papeles.
    """
    from .document_style import amount_in_words

    return amount_in_words(total, currency)


#: `Order.DocumentType` → Catálogo N.º 06 de SUNAT.
#:
#: Se traduce en vez de fijar `'6'` a mano. Escribirlo a mano hacía que el XML
#: afirmara «esto es un RUC» aunque la venta dijera DNI: el número viajaba tal
#: cual con la etiqueta equivocada, y SUNAT recibía una declaración falsa sobre
#: qué documento identifica al adquirente.
DOC_TYPE_TO_SUNAT = {
    'ruc': '6',
    'dni': '1',
    'ce': '4',   # carné de extranjería
}

#: Catálogo N.º 06, código `0`: «DOC.TRIB.NO.DOM.SIN.RUC». Es lo que lleva una
#: boleta a consumidor final sin identificación.
DOC_SIN_DOCUMENTO = '0'

#: Qué tipo de comprobante del Catálogo N.º 01 pide cada venta. Se RESUELVE por
#: tipo (ERP-FISCAL-4 §21): no se abre a «todo receipt_type», ni se copia el flujo
#: de factura a ciegas. Lo que no esté aquí falla cerrado.
RECEIPT_TYPE_TO_DOCUMENT_TYPE = {
    Order.ReceiptType.FACTURA: FiscalDocumentType.INVOICE,
    Order.ReceiptType.BOLETA: FiscalDocumentType.RECEIPT,
}

#: Reglamento de Comprobantes de Pago, Art. 8 num. 3.10: una boleta cuyo importe
#: total SUPERE S/ 700 debe identificar al adquirente (tipo y número de
#: documento). «Supere» es estrictamente mayor: 700,00 exacto no lo exige.
BOLETA_ID_THRESHOLD = Decimal('700.00')


def _customer_party(order: Order, document_type: str) -> Party:
    """
    El adquirente, según el tipo de comprobante (ERP-FISCAL-4 §24).

    La regla del receptor NO es la misma para factura y boleta:

    - FACTURA: exige RUC. `rules.validate` lo comprueba; aquí se traslada la
      identidad tal cual, sin cambiar el comportamiento previo.
    - BOLETA: admite DNI/CE/RUC, y admite consumidor final SIN documento
      (Catálogo N.º 06 código `0`, número `0`) cuando el total no supera el
      umbral. Si el total SUPERA S/ 700 y no hay documento, se FALLA CERRADO: la
      norma exige identificar al adquirente y emitir sin hacerlo sería declarar
      una venta que no cumple el Reglamento (§26). La guarda vive en el backend,
      no en una pantalla.

    El nombre de un consumidor final sin documento es una convención, no un
    literal que fije la norma: se usa el nombre de la venta si lo hay, y «VARIOS»
    sólo como relleno del campo obligatorio.
    """
    doc_type = DOC_TYPE_TO_SUNAT.get(order.document_type or '', '')
    number = (order.document_number or '').strip()
    name = (order.customer_name or '').strip()

    if document_type != FiscalDocumentType.RECEIPT:
        # Factura (y cualquier otro tipo): identidad tal cual, como antes.
        return Party(doc_type=doc_type, doc_number=number, legal_name=name)

    identified = bool(doc_type and number)
    # Sin identificar: sólo se permite si consta que el total NO supera el umbral.
    # Un total desconocido no puede darse por «≤ 700»: se falla cerrado (L2).
    if not identified and (order.total is None
                           or order.total > BOLETA_ID_THRESHOLD):
        raise FiscalError(
            f'Una boleta cuyo total ({order.total}) supera S/ {BOLETA_ID_THRESHOLD} '
            f'debe identificar al adquirente con su tipo y número de documento '
            f'(Reglamento de Comprobantes de Pago, Art. 8). Emitirla sin '
            f'identificación declararía una venta que no cumple la norma.'
        )
    if identified:
        return Party(doc_type=doc_type, doc_number=number,
                     legal_name=name or 'CLIENTE')
    # Consumidor final sin documento (total ≤ umbral).
    return Party(doc_type=DOC_SIN_DOCUMENTO, doc_number='0',
                 legal_name=name or 'VARIOS')


def _order_to_invoice_data(order: Order, series: FiscalSeries,
                           number: int) -> InvoiceData:
    """
    Traduce la venta a datos planos. NO calcula dinero: lo copia.

    Se valida que el snapshot de C2.1 esté completo antes de tocar nada: una
    venta sin desglose congelado no puede producir un comprobante, y decirlo aquí
    es más útil que un `TypeError` a mitad de la generación.
    """
    from .company_settings import order_identity
    from .tax_services import TaxTreatment

    if order.taxable_amount is None or order.tax_amount is None:
        raise FiscalError(
            'La venta no tiene desglose tributario congelado. Un comprobante no '
            'puede declarar importes que nadie calculó en el momento de vender.'
        )

    identity = order_identity(order)
    if not identity.tax_id:
        raise FiscalError('La empresa emisora no tiene RUC configurado.')

    # SÓLO GRAVADO, explícitamente (§18). Esta fase modela únicamente la
    # operación gravada; el generador escribe la afectación `10` en cada línea.
    # Emitir una venta exonerada/inafecta reutilizando ese código declararía ante
    # SUNAT una operación que no es. Se falla cerrado en vez de apoyarse en que
    # «hoy el catálogo es todo gravado» — exonerado/inafecto son fases futuras.
    if (order.tax_treatment or TaxTreatment.TAXED) != TaxTreatment.TAXED:
        raise FiscalError(
            'La factura electrónica todavía sólo sabe declarar operaciones '
            f'gravadas; esta venta es «{order.tax_treatment}». Emitirla '
            'declararía ante SUNAT una afectación que no corresponde.'
        )

    # VEN-02A. La AUTORIDAD es el snapshot (order.taxable_amount/tax_amount): las
    # líneas se reconstruyen para SUMAR ese snapshot, no una segunda cuenta que
    # redondea por su lado. El bruto de línea G_i = precio_con_igv × cantidad (2dp
    # exacto para cantidad entera) suma `total`; `allocate_line_bases` reparte la
    # base declarada entre las líneas de forma determinista, y el impuesto de
    # línea es G_i − base_i (así Σ impuesto = total − taxable = tax por
    # construcción). El valor unitario sin impuesto se deriva de la base
    # reconciliada, a 10 decimales, para que cantidad×unitario devuelva la línea.
    from .fiscal.rounding import (
        ReconciliationError, allocate_line_bases, allocate_proportionally, money,
        unit_value,
    )

    items = list(order.items.select_related('product').order_by('pk'))
    grosses = [money(Decimal(str(item.price)) * item.quantity) for item in items]
    discount = money(order.discount_amount or Decimal('0'))

    # ERP-FISCAL-6. Con descuento hay DOS estados que declarar: el de antes de
    # rebajar y el de después. La venta congeló el de después; el de antes sale
    # de `subtotal_amount` con la misma autoridad de cálculo y la misma tasa.
    #
    #   global (cupón, manual): las líneas van SIN rebajar y suman la base
    #       previa; un `AllowanceCharge` `02` en el documento, con el descuento
    #       NETO (base previa − base de la venta) y la base previa como base.
    #   línea (promoción): cada línea que la promoción rebajó lleva su
    #       `AllowanceCharge` `00`. Las bases se reconcilian una sola vez contra
    #       la base de la venta, sobre los brutos ya rebajados; el descuento
    #       neto del documento se reparte entre esas líneas en proporción a su
    #       rebaja bruta, y la base «de antes» de cada línea es base + reparto.
    #       Dos reconciliaciones independientes (antes y después) no valdrían:
    #       el desempate por mayor residuo puede mover un céntimo a una línea
    #       sin descuento y declararle una rebaja de 0,01 —o una negativa—.
    global_allowances: tuple[Allowance, ...] = ()
    line_gross_discounts = [Decimal('0.00')] * len(items)
    line_net_allowances = [Decimal('0.00')] * len(items)
    target_taxable = order.taxable_amount
    if discount > 0:
        subtotal = _pre_discount_subtotal(order, discount)
        if sum(grosses, Decimal('0.00')) != subtotal:
            raise FiscalError(
                f'Las líneas congeladas suman {sum(grosses, Decimal("0.00"))} y el '
                f'subtotal previo al descuento es {subtotal}. El snapshot de la '
                f'venta es incoherente y no se corrige aquí.'
            )
        pre_taxable = _pre_discount_taxable(order, subtotal)
        net = pre_taxable - order.taxable_amount
        if net <= 0:
            raise FiscalError(
                f'El descuento de {discount} no llega a rebajar la base imponible '
                f'({pre_taxable} antes, {order.taxable_amount} después): no hay '
                f'importe que declarar y un descuento de 0,00 no es admisible '
                f'(regla 2968).'
            )
        source = order.discount_source
        if source in (DiscountSource.COUPON, DiscountSource.MANUAL):
            global_allowances = (Allowance(
                amount=net, base_amount=pre_taxable,
                reason_code=ALLOWANCE_GLOBAL_TAXABLE,
            ),)
            target_taxable = pre_taxable
        elif source == DiscountSource.PROMOTION:
            line_gross_discounts = _promotion_line_discounts(order, items)
            try:
                line_net_allowances = allocate_proportionally(net, line_gross_discounts)
            except ReconciliationError as exc:
                raise FiscalError(str(exc)) from exc
        else:
            raise FiscalError(
                f'Esta venta tiene un descuento de {discount} con origen '
                f'«{source}», que esta versión no sabe declarar.'
            )

    gross_after = [g - d for g, d in zip(grosses, line_gross_discounts)]
    try:
        bases = allocate_line_bases(
            gross_after, taxable=target_taxable, rate=order.tax_rate,
        )
    except ReconciliationError as exc:
        # Un descuadre que no es redondeo (caso no gravado, snapshot
        # incoherente) falla cerrado como error de dominio, nunca como 500.
        raise FiscalError(str(exc)) from exc

    percent = (order.tax_rate * 100).quantize(Decimal('0.01'))
    lines = []
    for item, gross_after_i, base, net_i, gross_discount_i in zip(
            items, gross_after, bases, line_net_allowances, line_gross_discounts):
        if gross_discount_i > 0 and base <= 0:
            raise FiscalError(
                f'La línea de «{_line_text(item)}» queda con valor de venta cero '
                f'tras la promoción. Una entrega sin valor es una operación '
                f'gratuita (Catálogo N.º 07, códigos 11-16), que esta fase no '
                f'sabe declarar; SUNAT exige un valor de venta distinto de cero '
                f'(regla 2370).'
            )
        before = base + net_i
        allowances = ()
        if net_i > 0:
            allowances = (Allowance(
                amount=net_i, base_amount=before, reason_code=ALLOWANCE_LINE_TAXABLE,
            ),)
        # Sin descuento en la línea, el precio que pagó el cliente ES el de
        # catálogo, y el texto del XML no cambia. Con descuento, es lo que pagó
        # por unidad: (valor de venta + impuesto) / cantidad (regla 3270).
        price_with_tax = (
            unit_value(gross_after_i, item.quantity) if gross_discount_i > 0
            else Decimal(str(item.price))
        )
        lines.append(Line(
            description=_line_text(item),
            quantity=Decimal(item.quantity),
            # POS-CUSTOM-01: a typed line declares its own unit (`ZZ` a service); a catalogue line stays `NIU`.
            unit_code=(item.unit_code or 'NIU') if item.is_custom else 'NIU',
            unit_price=unit_value(before, item.quantity),
            unit_price_with_tax=price_with_tax,
            line_amount=base,
            tax_amount=gross_after_i - base,
            tax_percent=percent,
            allowances=allowances,
        ))

    issued = timezone.localtime(order.paid_at or timezone.now())
    return InvoiceData(
        document_type=series.document_type,
        serie=series.series,
        correlativo=number,
        issue_date=issued.date(),
        issue_time=issued.time().replace(microsecond=0),
        currency=order.currency or 'PEN',
        supplier=Party(
            doc_type='6', doc_number=identity.tax_id,
            legal_name=identity.legal_name or identity.name,
            trade_name=identity.name or '',
            address_line=identity.legal_address or '',
        ),
        customer=_customer_party(order, series.document_type),
        lines=tuple(lines),
        taxable_amount=order.taxable_amount,
        tax_amount=order.tax_amount,
        total=order.total,
        amount_in_words=_amount_in_words(order.total, order.currency or 'PEN'),
        allowances=global_allowances,
    )


def _line_text(item) -> str:
    """
    What a line declares as its description.

    A catalogue line: the product's name, as it always was (its XML does not change). POS-CUSTOM-01 — a custom
    line: what the cashier typed, frozen on the line; never its system product's generic name, and never cut
    (the till refuses more than 250 characters). Without it there is nothing honest to declare.
    """
    if item.is_custom:
        text = (item.description_snapshot or '').strip()
        if not text or len(text) > 250:
            raise FiscalError('Una línea personalizada de la venta no tiene una descripción válida que declarar.')
        return text
    return (item.product.name if item.product else 'PRODUCTO')[:250]


def _pre_discount_subtotal(order: Order, discount: Decimal) -> Decimal:
    """
    El subtotal previo al descuento, o por qué la venta no se puede declarar.

    SE FALLA CERRADO ante lo que no cuadra, y no se «repara»: un descuento sin
    origen, un subtotal que la venta no conserva o una resta que no da el total
    son defectos del snapshot, y un comprobante legal no es el sitio donde
    adivinarlos. En particular NO se reconstruye `subtotal = total + descuento`:
    sería inventar el dato sobre el que se rebajó.
    """
    from .fiscal.rounding import money

    if (order.discount_source or DiscountSource.NONE) == DiscountSource.NONE:
        raise FiscalError(
            f'Esta venta tiene un descuento de {discount} sin origen declarado '
            f'(`discount_source` = «none»). Un descuento que nadie explica no se '
            f'puede declarar ante SUNAT; se corrige en la venta, no en el '
            f'comprobante.'
        )
    if order.subtotal_amount is None:
        raise FiscalError(
            f'Esta venta tiene un descuento de {discount} y no conserva el '
            f'subtotal previo al descuento. Sin él no se puede declarar sobre qué '
            f'valor se rebajó, y reconstruirlo sumando total y descuento sería '
            f'inventar un dato para un documento legal.'
        )
    subtotal = money(order.subtotal_amount)
    if discount > subtotal:
        raise FiscalError(
            f'El descuento ({discount}) supera el subtotal de la venta ({subtotal}).')
    if subtotal - discount != money(order.total):
        raise FiscalError(
            f'El snapshot de la venta no cuadra: subtotal {subtotal} − descuento '
            f'{discount} != total {order.total}.'
        )
    return subtotal


def _pre_discount_taxable(order: Order, subtotal: Decimal) -> Decimal:
    """
    La base imponible que la venta habría tenido SIN el descuento.

    Se obtiene con LA MISMA autoridad de cálculo que congeló el resto del
    snapshot —`tax_services.breakdown_from_total`—, aplicada al subtotal previo
    al descuento y a la tasa congelada. No es una segunda contabilidad: es la
    misma cuenta, hecha sobre el importe de antes de rebajar. Nunca
    `descuento / 1,18` por su cuenta.
    """
    from .tax_services import TaxTreatment, breakdown_from_total

    return breakdown_from_total(
        total=subtotal, tax_rate=order.tax_rate, currency=order.currency or 'PEN',
        treatment=TaxTreatment.TAXED,
    ).taxable_amount


def _promotion_line_discounts(order: Order, items) -> list[Decimal]:
    """
    Cuánto rebajó la promoción a cada línea de la venta, en BRUTO (con IGV).

    DISCOUNT-SHARE-01: el cálculo vive en
    `promotion_services.share_promotion_discount`, una función pura con su
    contrato (snapshot `AppliedPromotion` de ESTA venta y de ESTA empresa,
    atribución congelada por componente, ids del JSON verificados contra las
    líneas). Aquí sólo se carga ese snapshot y su error comercial se presenta
    como `FiscalError`, con las mismas palabras. La nota de venta leerá la
    misma función, así que los dos papeles de una venta no discrepan.
    """
    from .promotion_services import PromotionLineShareError, order_promotion_line_discounts

    try:
        shares = order_promotion_line_discounts(order, items)
    except PromotionLineShareError as exc:
        raise FiscalError(str(exc)) from exc
    return [share.discount_amount for share in shares]


def _reserve(series: FiscalSeries) -> int:
    """
    Reserva el siguiente correlativo bloqueando SÓLO esa fila.

    `select_for_update` sobre la serie y nada más: bloquear la configuración de
    la empresa haría que dos personas emitiendo en sucursales distintas se
    pusieran en cola sin motivo.

    Un número entregado está GASTADO. Si el documento acaba rechazado, ese número
    no vuelve al contador: reciclarlo produciría dos documentos que alguna vez
    compartieron identificador fiscal.
    """
    locked = FiscalSeries.objects.select_for_update().get(pk=series.pk)
    number = locked.next_number
    locked.next_number = number + 1
    locked.save(update_fields=['next_number', 'updated_at'])
    return number


def _locked_paid_order(order: Order) -> None:
    current = (
        Order.objects.select_for_update(of=('self',)).filter(pk=order.pk)
        .values_list('status', 'paid').first()
    )
    if current is None or current[0] != Order.Status.PAID or not current[1]:
        detail = (
            'El pedido está cancelado: no se emite su comprobante.'
            if current is not None and current[0] == Order.Status.CANCELLED
            else 'Sólo se emite comprobante de una venta pagada.'
        )
        raise FiscalError(detail)


def original_fiscal_documents(order: Order):
    """Original receipts for this sale; correcting notes have their own routes."""
    return FiscalDocument.objects.filter(
        company_id=order.company_id, order=order, document_type__in=FISCAL_ORIGINAL_TYPES,
    )


def _refuse_rehearsal_payment(order: Order, environment: str) -> None:
    """
    Un comprobante de PRODUCCIÓN sólo para una venta cobrada de verdad. (H-11)

    `PaymentTransaction.environment` dice contra qué lado de la pasarela se cobró,
    y lo que no dice `production` es un cobro de pruebas
    (`integrations.payments.environment_of`): ese dinero no existe. Emitirle un
    comprobante de producción declararía ante SUNAT una venta que no ocurrió.

    En BETA se permite: un cobro de pruebas con un comprobante de pruebas es un
    ensayo coherente, y es justo lo que hacen el ensayo y las pruebas de punta a
    punta. Una venta de caja no tiene intento de pasarela y no se ve afectada.
    """
    from .models import FiscalEnvironment, PaymentTransaction

    if environment != FiscalEnvironment.PRODUCTION:
        return
    not_money = order.payment_transactions.filter(
        status=PaymentTransaction.Status.AUTHORIZED,
    ).exclude(environment='production')
    if not_money.exists():
        raise FiscalError(
            'Esta venta se cobró con las claves de pruebas de la pasarela: no es un '
            'cobro real y no se le emite un comprobante de producción.')


def _refuse_external_receipt(order: Order) -> None:
    from .models import ExternalFiscalReceipt

    row = ExternalFiscalReceipt.objects.filter(
        order=order, company_id=order.company_id, status=ExternalFiscalReceipt.STATUS_REGISTERED,
    ).first()
    if row is not None:
        raise FiscalError(
            f'Esta venta ya tiene registrado un comprobante emitido fuera del sistema ({row.document_id}). '
            f'Si ese registro es un error, anúlalo con su motivo antes de emitir otro.')


def get_or_create_fiscal_document(order: Order, *, expected_environment: str | None,
                                  had_console: bool | None = None) -> tuple[FiscalDocument, bool]:
    """
    El comprobante de esta venta, creándolo si no existe. IDEMPOTENTE.

    `expected_environment` es OBLIGATORIO y con nombre (C3b, decisión del propietario 2026-11-30): el ambiente de
    SUNAT que se confirmó. Con él, un documento nuevo sale en ése o no sale, y uno que ya existe (o que otra petición
    crea a la vez) de OTRO ambiente se niega con `FiscalEnvironmentChanged`: nunca se entrega bajo un clic que
    confirmó otro ambiente. `None` dice «sólo el que ya existe» (firmar o reintentar): sin documento, no se crea.

    Dos clics en «Emitir» producen UN documento con UN correlativo. La
    restricción de base de datos es la que lo garantiza de verdad —la
    comprobación previa sólo evita el trabajo—, porque entre mirar y crear cabe
    otra petición.

    SIN RED AQUÍ DENTRO. Esta función deja el documento en `GENERATED`; enviarlo
    es `submit_fiscal_document`, fuera de la transacción.
    """
    if not order.paid or order.status != Order.Status.PAID:
        raise FiscalError(
            'Sólo se emite comprobante de una venta pagada. '
            'Un comprobante no es autoridad del pago.'
        )
    # SE RESUELVE EL TIPO POR EL receipt_type de la venta (§21). No se abre a
    # «cualquier tipo»: lo que no esté en el mapa falla cerrado.
    document_type = RECEIPT_TYPE_TO_DOCUMENT_TYPE.get(order.receipt_type)
    if document_type is None:
        raise FiscalError(
            f'Esta venta pide «{order.receipt_type}», que no es un comprobante '
            f'electrónico que esta versión sepa emitir.'
        )

    # UN DESCUENTO SE DECLARA, NO SE RECHAZA (ERP-FISCAL-6). Hasta esta fase
    # cualquier venta con descuento fallaba cerrado aquí, porque el generador no
    # sabía expresarlo en UBL. Ahora `_order_to_invoice_data` lo declara con
    # `cac:AllowanceCharge` —global o de línea según su origen— y sigue fallando
    # cerrado, con la causa, ante un descuento que el snapshot no explica.

    existing = original_fiscal_documents(order).order_by('-pk').first()
    if existing is not None and existing.status != FiscalDocumentStatus.REJECTED:
        _same_environment(existing, expected_environment)
        return existing, False

    if existing is not None:
        # UN RECHAZO ES TERMINAL PARA EL BOTÓN GENÉRICO.
        #
        # El modelo permite otro documento para la misma venta —hará falta el día
        # que exista un flujo explícito de corrección—, pero que «Emitir» lo
        # aproveche por defecto convierte un clic distraído en un correlativo
        # gastado. Y SUNAT considera USADO el número de un documento rechazado:
        # cada reintento ciego quema uno más y deja un hueco que hay que explicar.
        #
        # Reemitir tiene que ser una decisión, no el efecto lateral de un
        # queryset que excluía el estado.
        raise FiscalError(
            f'El comprobante {existing.document_id} fue rechazado por SUNAT '
            f'({existing.sunat_response_code or "sin código"}). Corrija la venta '
            f'y emita explícitamente: volver a pulsar «Emitir» gastaría otro '
            f'correlativo sin resolver la causa del rechazo.'
        )

    if expected_environment is None:
        # C3b: a NEW document is issued only in an environment somebody confirmed.
        raise FiscalError('No se indicó el ambiente de SUNAT (BETA o PRODUCCIÓN): no se emite un comprobante nuevo.')

    # C3: en pausa no nace ningún comprobante NUEVO. Antes de la serie y del número (y otra vez bajo el candado).
    from . import fiscal_config as _console

    if _console.new_documents_paused():
        raise FiscalIssuingStopped(_console.PAUSED, code='issuing_paused')
    if had_console is None:
        # The caller did not sample it at its own first check (the till and «Emitir» do): sampled here.
        had_console = _console._console_row() is not None

    # LA SERIE LA ELIGE UN RESOLVER, no `order_by('pk').first()`.
    #
    # Aquello convertía «el id más bajo» en política tributaria: bastaba con que
    # la primera serie creada fuese de producción para que una venta de pruebas
    # la usara. El resolver filtra por ambiente, respeta la sucursal y FALLA ante
    # ambigüedad en vez de desempatar por su cuenta.
    from .fiscal_config import FiscalConfigError, resolve_series

    try:
        series = resolve_series(
            order.company, branch=order.fulfillment_branch,
            document_type=document_type,
        )
    except FiscalConfigError as exc:
        # C3b: an environment that cannot be decided is not «no series»: it has its own code.
        try:
            _console.resolve_environment(order.company)
        except FiscalConfigError:
            raise FiscalEnvironmentUnavailable(str(exc)) from None
        raise FiscalError(str(exc)) from None

    # C3: el ambiente que se mostró a quien vende. Si el modo cambió entre la
    # comprobación y la serie, no se reserva nada (revisión de #468).
    if expected_environment is not None and series.environment != expected_environment:
        raise FiscalEnvironmentChanged(environment_word(expected_environment), series.environment)

    # Antes de reservar el número: un cobro de pruebas no es una venta (H-11).
    _refuse_rehearsal_payment(order, series.environment)

    # LA TRANSACCIÓN ENVUELVE LA RESERVA Y LA VALIDACIÓN, a propósito: si el
    # documento no cumple una regla, el `rollback` devuelve el correlativo. Una
    # negativa no puede gastar un número, porque cada intento fallido dejaría un
    # hueco que hay que explicar ante SUNAT.
    # ANTES de reservar el número: leer y copiar una imagen es entrada/salida
    # (un disco, o un almacén remoto), y eso no se hace con la fila de la serie
    # bloqueada. Una copia que al final no se use no estorba: su clave depende
    # del contenido y la comparten todos los comprobantes con ese logotipo.
    logo = fiscal_logo.snapshot(order.company)

    try:
        with transaction.atomic():
            # ORDER-CANCEL-01. The order first, then the series: the lock order
            # the sales note uses. A cancellation takes the same order lock, so
            # the status read here is the one that stands — the `order` handed
            # in may have been read before somebody cancelled it.
            _locked_paid_order(order)
            # NOTE-NOT-SUBSTITUTE: a sale whose receipt was issued OUTSIDE the
            # system and registered is not issued a second one. Read under the
            # order lock that `external_receipts.register` also takes, and
            # before the number is reserved.
            _refuse_external_receipt(order)
            # C3b (review 2 of #476): the environment is held still from the read below until this transaction
            # (or the sale's, at the till) commits; a console change takes the same lock exclusively and waits.
            from . import fiscal_config as _environment

            _environment.lock_environment(exclusive=False)
            # C3b (re-review of #476): a pause or a switch-off leaves the environment as it was, so it is checked
            # again here too: one that committed after the checks above refuses, and the reservation unwinds.
            issuing_still_running(had_console=had_console)
            number = _reserve(series)
            # C3b (review of #476): the series' environment was compared OUTSIDE this transaction, before the
            # logo was copied. A console switched in that window would leave a number reserved, and a document
            # created, in an environment the server no longer operates. Read again HERE, with the series row
            # locked, in the transaction that reserves the number: a difference unwinds the reservation (the
            # number goes back) and is the same 409 `environment_changed`. A switch committed after this read
            # is ordered after this emission, like any other later switch.
            _environment_still(order.company, series, expected_environment)
            data = _order_to_invoice_data(order, series, number)
            # Se traduce a `FiscalError` para que quien llame tenga UN tipo de
            # excepción. Dejar escapar `FiscalRuleError` hacía que una vista
            # respondiera 500 a lo que es un 400: una venta que no cumple los
            # requisitos de una factura.
            rules.validate(data)

            document = FiscalDocument.objects.create(
                order=order, company=order.company, series_ref=series,
                document_type=series.document_type, series=series.series,
                # REVIEW A (H2). `issued_at` es la fecha LEGAL de emisión —la que
                # va en `cbc:IssueDate` del XML, derivada de `paid_at`—, no la del
                # reloj al crear la fila. Así la agrupación del Resumen Diario por
                # fecha coincide con la fecha del comprobante y su `ReferenceDate`
                # no contradice a las boletas que informa.
                number=number, issued_at=(order.paid_at or timezone.now()),
                environment=series.environment,
                issuer_tax_id=data.supplier.doc_number,
                issuer_legal_name=data.supplier.legal_name,
                issuer_trade_name=data.supplier.trade_name,
                issuer_address=data.supplier.address_line,
                **logo,
                customer_doc_type=data.customer.doc_type,
                customer_doc_number=data.customer.doc_number,
                customer_legal_name=data.customer.legal_name,
                currency=data.currency,
                taxable_amount=data.taxable_amount,
                tax_amount=data.tax_amount,
                total=data.total,
                tax_rate=order.tax_rate,
                status=FiscalDocumentStatus.GENERATED,
            )
    except rules.FiscalRuleError as exc:
        raise FiscalError(str(exc)) from None
    except IntegrityError:
        # ERP-FISCAL-08. Dos emisiones simultáneas de la MISMA venta corren la
        # carrera: una crea el documento y la otra viola la única
        # `fiscal_document_one_live_per_order`. Como get_or_create es
        # idempotente, la perdedora devuelve el documento que ya existe en vez de
        # estrellarse con 500. Se DISCRIMINA el conflicto conocido: si tras la
        # violación hay un documento vivo para esta venta, es esa carrera; si no,
        # la IntegrityError es otra cosa y se re-lanza (sigue siendo 500).
        existing = (
            original_fiscal_documents(order)
            .exclude(status=FiscalDocumentStatus.REJECTED)
            .order_by('-pk').first()
        )
        if existing is not None:
            # C3b (review 2 of #476): the winner of the race may be of another environment than this click's.
            _same_environment(existing, expected_environment)
            return existing, False
        raise
    return document, True


def refuse_signing_in_another_environment(document: FiscalDocument) -> None:
    """
    Sólo se firma lo que es del ambiente que opera el servidor para su empresa (C3).

    `get_or_create_fiscal_document` devuelve el comprobante que ya existe aunque sea
    del otro ambiente; firmarlo ahora con el certificado y las reglas del ambiente
    actual mezclaría los dos. Se niega antes de tocar nada.
    """
    from . import fiscal_config

    try:
        current = fiscal_config.resolve_environment(document.company)
    except fiscal_config.FiscalConfigError as exc:
        raise FiscalEnvironmentUnavailable(str(exc)) from None      # C3b: never signed in BETA «instead»
    if current != document.environment:
        raise FiscalError(
            f'El comprobante {document.document_id} es del ambiente «{document.environment}» y el servidor '
            f'opera «{current}»: no se firma en otro ambiente.')


def sign_fiscal_document(document: FiscalDocument, *, key_pem: bytes,
                         cert_pem: bytes, credentials_environment: str | None = None,
                         queue_print: bool = True) -> FiscalDocument:
    """
    Genera el XML, lo firma y lo guarda. Valida contra el esquema antes de nada.

    Si ya está firmado no se vuelve a firmar: el XML firmado ES el documento, y
    regenerarlo cambiaría el `DigestValue` que puede estar ya impreso en un QR.

    `queue_print`: al firmar se encola el ticket automático del local (por defecto, como
    hace el panel). La pasada programada del resumen diario firma con `False`: una boleta
    olvidada que se firma a las 23:30 no debe salir por la impresora de la tienda al día
    siguiente; su ticket se puede imprimir a mano (FISCAL-SUMMARY-AUTO).

    Devuelve el MISMO objeto si esta llamada guardó la firma, y el documento ya guardado
    (otro objeto) si otro firmante se adelantó: quien audita compara la identidad.
    """
    if document.signed_xml:
        return document
    refuse_signing_in_another_environment(document)
    # G6: and only with credentials resolved for THIS document's environment.
    from .fiscal_config import refuse_credentials_of_another_environment
    refuse_credentials_of_another_environment(credentials_environment, document.environment)

    data = _order_to_invoice_data(document.order, document.series_ref,
                                  document.number)
    # ERP-FISCAL-1E. Un incumplimiento de regla fiscal aquí es un error de
    # DOMINIO (400), no un fallo inesperado (500). Sólo se traduce ESA excepción
    # conocida; cualquier otra sube y sigue siendo 500 (§31).
    try:
        rules.validate(data)
    except rules.FiscalRuleError as exc:
        raise FiscalError(str(exc)) from exc
    root = etree.fromstring(builder.build_invoice_xml(data))
    signed = signing.sign_invoice(root, key_pem=key_pem, cert_pem=cert_pem)
    xml = etree.tostring(signed, xml_declaration=True, encoding='UTF-8')

    # El esquema es la última puerta antes de la red. Un XML que no valida no
    # sale: el rechazo llegaría igual, pero minutos después y como un número.
    schema.validate_invoice(xml)

    fields = {
        'signed_xml': xml.decode('utf-8'),
        'signed_xml_sha256': hashlib.sha256(xml).hexdigest(),
        'digest_value': signing.digest_value(signed),
        'status': FiscalDocumentStatus.SIGNED,
    }
    # Compare-and-set: the signature is stored only if nobody stored one meanwhile (the panel and the scheduled
    # summary run may sign the same forgotten boleta at once). The first XML stored IS the document — its
    # DigestValue may already be printed — so the second signer gets that one back, never overwrites it.
    stored = FiscalDocument.objects.filter(pk=document.pk, signed_xml='').update(
        **fields, updated_at=timezone.now())
    if not stored:
        return FiscalDocument.objects.get(pk=document.pk)
    for name, value in fields.items():
        setattr(document, name, value)
    if queue_print:
        _queue_ticket(document)
    return document


def _queue_ticket(document: FiscalDocument) -> None:
    """
    El comprobante acaba de volverse imprimible: se encola su ticket.

    AQUÍ y no al crear la fila, porque sin firma no hay representación impresa.
    La cola decide si corresponde (pedido pagado, local con impresora
    automática) y es idempotente. Un fallo al encolar nunca deshace una firma:
    el ticket se puede reimprimir; una firma perdida, no.
    """
    try:
        from .printing import services as printing

        # Punto de guardado propio: si la cola falla, se deshace sólo esto y la
        # transacción de la venta sigue sana.
        with transaction.atomic():
            printing.enqueue_fiscal_ticket(document)
    except Exception:  # noqa: BLE001
        logger.warning(
            'No se pudo encolar el ticket del comprobante %s.', document.pk, exc_info=True)


#: Cuánto puede durar un envío antes de darlo por muerto. Un intento con
#: `finished_at` nulo más antiguo que esto se considera abandonado —proceso
#: caído, contenedor reiniciado—. Deja de contar como «en curso», pero NO libera
#: un reenvío (FISCAL-PROD-02, H-03): el proceso pudo morir después de transmitir,
#: así que el comprobante queda incierto y se reconcilia por su CDR.
STALE_ATTEMPT_MINUTES = 10


class FiscalSubmissionInProgress(FiscalError):
    """Ya hay un envío en curso para este comprobante. No se llama otra vez."""


class FiscalSubmissionUncertain(FiscalError):
    """
    El último envío pudo llegar a SUNAT. No se transmite otra vez: se reconcilia.

    Reenviar un comprobante que SUNAT quizá ya registró deja dos rastros allí y uno
    aquí (ADR-20). La salida es preguntar por su CDR (`reconcile_fiscal_document`).
    """


#: El motivo de la duda cuando el último intento quedó abierto y venció su plazo.
ABANDONED_ATTEMPT = 'abandoned'


def _uncertainty(document: FiscalDocument, limite) -> str:
    # Sólo las columnas que deciden: nunca los bytes de un CDR descartado (hasta 256 KiB).
    last = (FiscalSubmissionAttempt.objects.filter(document=document)
            .only('attempt_number', 'started_at', 'finished_at', 'result')
            .order_by('-attempt_number').first())
    if last is None:
        return ''
    if last.finished_at is None:
        return ABANDONED_ATTEMPT if last.started_at < limite else ''
    return last.result if last.result in UNCERTAIN_ATTEMPT_RESULTS else ''


#: El motivo cuando el documento ya está en `SUBMISSION_UNKNOWN` y su último intento
#: no dice más.
SUBMISSION_UNKNOWN_REASON = FiscalDocumentStatus.SUBMISSION_UNKNOWN.value

#: Cada motivo de duda, dicho para quien opera la caja: el código interno no sale.
_UNCERTAINTY_TEXT = {
    ProviderOutcome.TRANSPORT_UNKNOWN.value: 'la comunicación se cortó después de enviarlo',
    ProviderOutcome.UNKNOWN_RESPONSE.value: 'SUNAT respondió algo que no se pudo interpretar',
    PROVIDER_EXCEPTION_RESULT: 'el sistema falló a mitad del envío',
    CDR_MISMATCH_RESULT: 'la constancia recibida no correspondía a este comprobante',
    ABANDONED_ATTEMPT: 'el envío anterior quedó sin terminar',
    SUBMISSION_UNKNOWN_REASON: 'su envío quedó con resultado incierto',
}


def uncertainty_text(reason: str) -> str:
    """El motivo de la duda en castellano, para un mensaje al operador."""
    return _UNCERTAINTY_TEXT.get(reason, 'su envío quedó con resultado incierto')


def submission_uncertainty(document: FiscalDocument) -> str:
    """
    Por qué el último envío de este comprobante es INCIERTO, o `''` si no lo es.

    Incierto = transmitido sin respuesta utilizable (timeout de lectura, corte,
    5xx, respuesta ilegible), fallo del adaptador a mitad de envío, o un intento
    que quedó abierto más allá de `STALE_ATTEMPT_MINUTES`. En todos SUNAT pudo
    registrarlo, así que no se reenvía: se consulta el CDR (H-03/H-04).
    """
    from datetime import timedelta

    if document.is_accepted or document.status == FiscalDocumentStatus.REJECTED:
        return ''
    reason = _uncertainty(document, timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES))
    if document.status == FiscalDocumentStatus.SUBMISSION_UNKNOWN:
        return reason or SUBMISSION_UNKNOWN_REASON
    return reason


def _claim_attempt(document: FiscalDocument) -> FiscalSubmissionAttempt | None:
    """
    Reserva el turno de envío. Devuelve la fila; la red va DESPUÉS.

    Un intento sin `finished_at` significa «alguien está llamando a SUNAT ahora
    mismo». Si es reciente, esta petición se retira: dos transmisiones
    simultáneas del mismo comprobante pueden producir dos registros en SUNAT y
    sólo uno de nuestros lados se entera.

    Si es viejo, se da por abandonado y el comprobante queda INCIERTO: el proceso
    pudo caer después de transmitir. Antes un abandonado liberaba el reenvío a
    los diez minutos sin preguntar a SUNAT (H-03); ahora se reconcilia por el CDR.
    Lo mismo tras un envío transmitido sin respuesta utilizable (H-04).
    """
    from datetime import timedelta

    limite = timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES)
    with transaction.atomic():
        # FISCAL-DOUBLE-SUBMIT: el turno se toma con el COMPROBANTE bloqueado y
        # releído. Sin este bloqueo, dos peticiones sin intento previo no
        # bloqueaban ninguna fila; y una que llegaba justo después de la
        # respuesta de SUNAT, antes de que el comprobante quedara aceptado,
        # volvía a transmitirlo. Un comprobante ya aceptado o rechazado no se
        # reclama: `None`, y quien llama no transmite.
        actual = FiscalDocument.objects.select_for_update().get(pk=document.pk)
        if actual.is_accepted or actual.status == FiscalDocumentStatus.REJECTED:
            return None
        en_curso = FiscalSubmissionAttempt.objects.select_for_update().filter(
            document=document, finished_at__isnull=True,
            started_at__gte=limite,
        ).only('pk', 'attempt_number').first()
        if en_curso is not None:
            raise FiscalSubmissionInProgress(
                f'Ya hay un envío en curso para {document.document_id} '
                f'(intento {en_curso.attempt_number}). Espere a que termine.'
            )
        # FISCAL-PROD-02 (H-03/H-04). Bajo el mismo bloqueo: dos peticiones no
        # pueden ver a la vez «no hay duda».
        duda = _uncertainty(actual, limite)
        if actual.status == FiscalDocumentStatus.SUBMISSION_UNKNOWN:
            duda = duda or SUBMISSION_UNKNOWN_REASON
        if not duda:
            siguiente = (
                FiscalSubmissionAttempt.objects.filter(document=document)
                .order_by('-attempt_number').values_list('attempt_number', flat=True)
                .first() or 0
            ) + 1
            return FiscalSubmissionAttempt.objects.create(
                document=document, attempt_number=siguiente,
                environment=document.environment, started_at=timezone.now(),
                result='in_progress',
            )
        if actual.status != FiscalDocumentStatus.SUBMISSION_UNKNOWN:
            # G5. La duda se vuelve ESTADO: un intento abandonado, o una fila que
            # la versión anterior dejó en `SUBMISSION_ERROR`. Se escribe bajo el
            # mismo bloqueo, y esta transacción se confirma antes de levantar.
            FiscalDocument.objects.filter(pk=actual.pk).update(
                status=FiscalDocumentStatus.SUBMISSION_UNKNOWN, updated_at=timezone.now())
    raise FiscalSubmissionUncertain(
        f'El último envío de {document.document_id} pudo llegar a SUNAT '
        f'({uncertainty_text(duda)}). No se vuelve a transmitir: consulte su '
        f'constancia en SUNAT para cerrarlo.'
    )


def refuse_other_environment(record, provider) -> None:
    """
    El proveedor habla con el ambiente del documento, o no se envía nada (C3).

    `fiscal_config.resolve_provider` ya se niega cuando se le pasa el ambiente del
    documento; esto es la defensa en profundidad para quien construya un proveedor por
    otro camino. Sólo se compara cuando el proveedor DECLARA su ambiente (los de
    `fiscal_config` lo hacen); un proveedor de pruebas sin ambiente no se juzga aquí.
    """
    environment = getattr(provider, 'environment', None)
    if isinstance(environment, str) and environment and environment != record.environment:
        raise FiscalError(
            f'Este documento es del ambiente «{record.environment}» y el proveedor habla con «{environment}»: '
            f'no se envía a otro ambiente de SUNAT.')


def submit_fiscal_document(document: FiscalDocument, provider) -> FiscalDocument:
    """
    Envía el documento y registra el intento. FUERA de cualquier transacción.

    Un reintento usa EL MISMO documento, la misma serie, el mismo correlativo y
    el mismo XML firmado. Lo único nuevo es la fila de intento.

    Un documento ya aceptado no se reenvía: SUNAT lo rechazaría por duplicado y
    el reenvío no aportaría nada.
    """
    refuse_other_environment(document, provider)
    if not document.signed_xml:
        raise FiscalError('El documento no está firmado.')
    # REVIEW A (H1). Una BOLETA no se envía por `sendBill`: SUNAT no la acepta por
    # ese canal y la dejaría RECHAZADA, y una boleta rechazada queda excluida de
    # todo resumen futuro —una venta entregada que nunca se informa—. La boleta se
    # informa por el Resumen Diario. Se falla cerrado aquí, en el backend.
    if document.document_type == FiscalDocumentType.RECEIPT:
        raise FiscalError(
            'Una boleta se informa a SUNAT mediante el Resumen Diario, no por '
            'envío individual. Inclúyala en un resumen.')
    # ERP-FISCAL-5A. Una nota de BOLETA (07/08 con serie B) tampoco se envía por
    # `sendBill`: comparte canal con la boleta que corrige —el Resumen Diario—. El
    # prefijo lo fija `resolve_note_series` según el original, así que una serie B
    # en un 07/08 es, sin ambigüedad, una nota de boleta. Se falla cerrado aquí
    # como defensa en profundidad: la emisión ya lo impide antes (NC/ND de boleta
    # es PENDIENTE), y este canal no debe ser una segunda puerta a ese error.
    if document.document_type in FISCAL_NOTE_TYPES and document.series.startswith('B'):
        raise FiscalError(
            'Una nota de boleta se informa por el Resumen Diario, no por envío '
            'individual.')
    if document.is_accepted:
        return document

    name = packaging.document_name(
        document.issuer_tax_id, document.document_type,
        document.series, document.number,
    )
    zip_bytes = packaging.build_zip(name, document.signed_xml.encode('utf-8'))

    # SE RESERVA EL INTENTO ANTES DE LA RED, y se cierra la transacción.
    #
    # `attempts.count() + 1` calculado justo antes de llamar dejaba una ventana:
    # dos peticiones simultáneas obtenían el mismo número y, peor, AMBAS llamaban
    # a SUNAT antes de que la base de datos detectara el choque. Dos
    # transmisiones del mismo comprobante por un doble clic.
    #
    # Ahora la fila se crea primero, con `finished_at` nulo. La restricción única
    # sobre (documento, número) hace que sólo una petición gane; la otra ve que
    # hay un envío en curso y no llama.
    #
    # La red queda FUERA de la transacción: mantenerla abierta bloquearía la fila
    # durante segundos de espera.
    attempt = _claim_attempt(document)
    if attempt is None:
        # Otro envío ya lo dejó en un estado terminal: no se transmite de nuevo.
        document.refresh_from_db()
        return document

    try:
        result = provider.submit_invoice(filename=f'{name}.ZIP', zip_bytes=zip_bytes)
        attempt_result = result.outcome.value
    except Exception as exc:  # noqa: BLE001 — el intento se cierra pase lo que pase
        # FISCAL-PROD-02 (H-03). Un fallo del adaptador FUERA del transporte —al
        # armar el sobre, al leer la respuesta— dejaba el intento abierto y el
        # comprobante reenviable a los diez minutos sin preguntar a SUNAT. Ahora el
        # intento se cierra como INCIERTO: la petición pudo haber salido. El texto
        # de la excepción no se guarda ni se registra —un fallo al armar el sobre
        # podría citar la Clave SOL—: sólo su tipo y dónde nació, sin traceback.
        import traceback

        origin = traceback.extract_tb(exc.__traceback__)[-1:] or [None]
        where = f'{origin[0].filename.rsplit("/", 1)[-1]}:{origin[0].lineno}' if origin[0] else '?'
        logger.error('El adaptador fiscal falló al enviar %s: %s en %s',
                     document.pk, type(exc).__name__, where)
        result = ProviderResult(
            outcome=ProviderOutcome.UNKNOWN_RESPONSE,
            safe_message=(f'Fallo interno al enviar ({type(exc).__name__}). Pudo llegar '
                          f'a SUNAT: consulte el CDR antes de reintentar.')[:500],
            request_sha256=hashlib.sha256(zip_bytes).hexdigest(),
        )
        attempt_result = PROVIDER_EXCEPTION_RESULT

    # H-06. El CDR de `sendBill` se VINCULA con el comprobante antes de aplicarlo,
    # igual que en la reconciliación, el resumen y la baja. Uno que no responde por
    # ESTE documento no decide su estado: se descarta y el envío queda incierto
    # (sólo se reconcilia por `getStatusCdr`), porque SUNAT pudo registrarlo.
    if attempt_result != PROVIDER_EXCEPTION_RESULT and result.cdr_xml:
        why = foreign_cdr_reason(document, result)
        if why:
            # Los bytes del CDR descartado no se guardan en el documento —no son su
            # constancia—: se guardan en el INTENTO (G5, 0200), acotados, para
            # investigarlo, con su huella. Nunca salen por la API.
            discarded = hashlib.sha256(result.cdr_xml).hexdigest()
            attempt.discarded_cdr_sha256 = discarded
            if len(result.cdr_xml) <= FiscalSubmissionAttempt.MAX_DISCARDED_CDR_BYTES:
                attempt.discarded_cdr = bytes(result.cdr_xml)
            logger.error('El CDR de sendBill no corresponde al comprobante %s: %s (sha256 %s)',
                         document.pk, why, discarded)
            result = ProviderResult(
                outcome=ProviderOutcome.UNKNOWN_RESPONSE,
                safe_message=(f'CDR descartado: {why} (sha256 {discarded}). Pudo llegar a '
                              f'SUNAT: consulte el CDR antes de reintentar.')[:500],
                request_sha256=result.request_sha256,
                response_sha256=result.response_sha256,
            )
            attempt_result = CDR_MISMATCH_RESULT

    attempt.finished_at = timezone.now()
    attempt.result = attempt_result
    attempt.response_code = result.response_code
    attempt.safe_message = result.safe_message
    attempt.request_sha256 = result.request_sha256
    attempt.response_sha256 = result.response_sha256

    # FINALIZAR bajo bloqueo, releyendo el estado. Entre el claim y aquí (el envío
    # a SUNAT puede tardar decenas de segundos), una RECONCILIACIÓN concurrente
    # pudo dejar el comprobante en un estado TERMINAL a partir del CDR de una
    # transmisión anterior que sí llegó. No se pisa: el veredicto terminal manda y
    # el intento ya quedó registrado. Sin esto, el `save` a ciegas sobre el objeto
    # en memoria revertía un ACEPTADO correcto (hallazgo REVIEW A, ERP-FISCAL-3).
    with transaction.atomic():
        locked = FiscalDocument.objects.select_for_update().get(pk=document.pk)
        # FISCAL-DOUBLE-SUBMIT: el intento se cierra en la MISMA transacción que
        # el estado del comprobante. Antes se guardaba primero (su propio commit)
        # y quedaba un instante con el intento terminado y el comprobante aún sin
        # aceptar: un segundo envío en ese instante lo transmitía otra vez.
        attempt.save(update_fields=[
            'finished_at', 'result', 'response_code', 'safe_message',
            'request_sha256', 'response_sha256', 'discarded_cdr', 'discarded_cdr_sha256',
        ])
        if locked.is_accepted or locked.status == FiscalDocumentStatus.REJECTED:
            if is_registered_with_other_data_code(result.response_code):
                # Ya tenía veredicto y SUNAT dice ahora que el número está registrado
                # con OTROS datos: no se toca el estado, pero se deja constancia.
                logger.error('Comprobante %s ya %s y SUNAT respondió 1033 (registrado con otros '
                             'datos) a un envío: revíselo.', document.pk, locked.status)
            for campo in ('status', 'sunat_response_code', 'sunat_response_message',
                          'cdr_xml', 'cdr_sha256', 'cdr_raw', 'cdr_zip', 'cdr_zip_sha256'):
                setattr(document, campo, getattr(locked, campo))
            return document

        document.status = OUTCOME_TO_STATUS[result.outcome]
        document.sunat_response_code = result.response_code
        document.sunat_response_message = result.safe_message
        campos = ['status', 'sunat_response_code', 'sunat_response_message',
                  'updated_at']
        # LA FECHA DE RECEPCIÓN DE LA CDR ACEPTADA, UNA SOLA VEZ (ERP-FISCAL-5B).
        #
        # De aquí sale el plazo de la Comunicación de Baja: el artículo 14.1.b
        # cuenta desde el día siguiente de haber RECIBIDO la CDR aceptada. Si ya
        # estaba puesta no se toca — reescribirla correría el plazo solo, y el
        # plazo es lo que separa una baja válida de una rechazada.
        if document.is_accepted and document.cdr_accepted_at is None:
            document.cdr_accepted_at = timezone.now()
            campos.append('cdr_accepted_at')
        if result.cdr_xml:
            campos += record_cdr_evidence(document, result)
        document.save(update_fields=campos)
        if document.is_accepted:
            # FISCAL-MAIL-COPY: la fila de la copia se escribe aquí (en su propio savepoint, nunca rompe
            # esta transacción); el envío, un solo intento, sale DESPUÉS del commit y sin bloqueo.
            from .fiscal_mail_copy import enqueue as enqueue_fiscal_copy

            enqueue_fiscal_copy([document.pk], send=True)
        # Un ZIP que no se pudo abrir se guarda como evidencia, sin inventar CDR (#179).
        keep_unreadable_zip(FiscalDocument, document.pk, result)
    return document


def _shown(value: str) -> str:
    """Un dato leído de un CDR ajeno, apto para un mensaje: sólo [A-Za-z0-9-], acotado."""
    import re

    return re.sub(r'[^A-Za-z0-9-]', '', value or '')[:20] or '?'


def foreign_cdr_reason(document: FiscalDocument, result) -> str:
    """
    `''` si el CDR de `result` responde por `document`; si no, por qué. (H-06)

    Las mismas dos lecturas que la reconciliación: el vínculo (identificador, RUC
    del emisor y tipo) lo ancla `parse_cdr`, la ruta estricta; el veredicto que se
    aplicaría lo leyó `_read_cdr`. Si los códigos difieren, el CDR está malformado
    o manipulado y tampoco se aplica.
    """
    from .fiscal.cdr import CdrParseError, cdr_matches_document, parse_cdr

    try:
        rep = parse_cdr(result.cdr_xml)
    except CdrParseError:
        return 'la constancia no se pudo leer'
    if not cdr_matches_document(
            rep, document_id=document.document_id,
            issuer_tax_id=document.issuer_tax_id,
            document_type=document.document_type):
        # Nunca se repite el RUC del CDR ajeno: puede ser el de otro contribuyente.
        if rep.reference_id != document.document_id:
            return f'responde por {_shown(rep.reference_id)}, no por {document.document_id}'
        if rep.receiver_ruc != document.issuer_tax_id:
            return f'responde por {document.document_id} de otro emisor'
        return f'responde por {document.document_id} de otro tipo de comprobante'
    if rep.response_code != (result.response_code or ''):
        return 'su código de respuesta no es coherente'
    return ''


# ---------------------------------------------------------------------------
# ERP-FISCAL-3 — reconciliación: cerrar un envío cuyo desenlace no conocemos
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ReconciliationResult:
    """
    El desenlace de una reconciliación, para la vista y la bitácora.

    `document` es el comprobante ya releído; `action` dice qué pasó, con un
    vocabulario cerrado para que la auditoría y la respuesta HTTP no lo
    interpreten cada una por su cuenta.
    """

    document: FiscalDocument
    action: str
    #: El estado terminal que el CDR determinó, si se aplicó alguno.
    new_status: str = ''
    #: El código CRUDO de SUNAT que trajo la consulta (§20). Nunca se pierde.
    sunat_code: str = ''
    safe_message: str = ''
    #: La huella de un CDR de la consulta que NO respondía por este comprobante.
    #: Una consulta no tiene fila de intento donde guardar sus bytes: queda su
    #: huella, en la bitácora y en el registro.
    discarded_cdr_sha256: str = ''
    #: El `DocumentHash` que traía el CDR no aplicado por un 1033 (vacío si no traía).
    cdr_document_hash: str = ''


#: Desde estos estados reconciliar TIENE sentido: se intentó enviar y el desenlace
#: quedó incierto o pendiente. Los terminales no se reconcilian: se informan.
_RECONCILABLE_STATES = (
    FiscalDocumentStatus.SUBMISSION_ERROR,
    FiscalDocumentStatus.SUBMISSION_UNKNOWN,
    FiscalDocumentStatus.SUBMITTED,
)


def _reconcilable(document: FiscalDocument) -> bool:
    """Se intentó enviar y no hay veredicto: un estado de envío, o un intento abandonado."""
    return document.status in _RECONCILABLE_STATES or bool(submission_uncertainty(document))

#: Los ÚNICOS veredictos de CDR que resuelven a un estado terminal. Un CDR con
#: cualquier otro código (desconocido, o de un rango reintentable) llegó pero no
#: zanja nada: el comprobante se queda no terminal, sin reenviar (§24/§25).
_TERMINAL_CDR_OUTCOMES = frozenset({
    ProviderOutcome.ACCEPTED,
    ProviderOutcome.ACCEPTED_WITH_OBSERVATION,
    ProviderOutcome.REJECTED,
})


def reconcile_fiscal_document(document: FiscalDocument, consult_provider
                              ) -> ReconciliationResult:
    """
    Reconcilia un comprobante cuyo envío quedó incierto, consultando su CDR por
    IDENTIFICADOR (`getStatusCdr`). El identificador es el YA EMITIDO: la consulta
    no inventa nada nuevo.

    LO QUE NUNCA HACE: reenviar, reservar otro correlativo, crear otro documento,
    ni resucitar un rechazo con una consulta accidental. La red va FUERA de
    transacción; el estado terminal se fija bajo un bloqueo breve que NO envuelve
    ninguna llamada externa (§46/§47), releyendo el estado para que dos
    reconciliaciones simultáneas no se pisen (§26).
    """
    if not document.signed_xml:
        raise FiscalError(
            'El documento no está firmado: no hay envío que reconciliar.')

    # Terminal de entrada: no se consulta para no arriesgar sobrescribirlo.
    # Aceptado es idempotente (§27); un rechazo no se «resucita» (§28).
    if document.is_accepted:
        return ReconciliationResult(document, 'already_accepted',
                                    sunat_code=document.sunat_response_code)
    if document.status == FiscalDocumentStatus.REJECTED:
        return ReconciliationResult(document, 'already_rejected',
                                    sunat_code=document.sunat_response_code)
    # Un intento abandonado deja el comprobante FIRMADO, pero quizá transmitido
    # (H-03): también se reconcilia.
    if not _reconcilable(document):
        raise FiscalError(
            f'Un comprobante en estado «{document.get_status_display()}» no se '
            f'reconcilia: todavía no se ha intentado enviarlo.')

    # Lectura remota. Idempotente en SUNAT: no cambia nada allá.
    result = consult_provider.get_document_cdr(
        issuer_ruc=document.issuer_tax_id,
        document_type=document.document_type,
        series=document.series,
        number=document.number,
    )
    return _apply_reconciliation(document, result)


#: SUNAT: «El comprobante fue registrado previamente con otros datos».
REGISTERED_WITH_OTHER_DATA_CODE = 1033
#: El código se guarda crudo (`Client.01033` → `01033`) y `_classify` lo lee como
#: número: aquí también, con o sin ceros a la izquierda.
_REGISTERED_WITH_OTHER_DATA_RE = rf'^0*{REGISTERED_WITH_OTHER_DATA_CODE}$'


def is_registered_with_other_data_code(code: str) -> bool:
    return (code or '').strip().isdigit() and int(code) == REGISTERED_WITH_OTHER_DATA_CODE


def registered_with_other_data(document: FiscalDocument) -> bool:
    """¿Algún envío de este comprobante recibió un 1033? Entonces SUNAT guarda su
    número con otro contenido, y ningún veredicto se aplica sin revisarlo."""
    return FiscalSubmissionAttempt.objects.filter(
        document=document, response_code__regex=_REGISTERED_WITH_OTHER_DATA_RE).exists()


def with_registered_with_other_data(documents):
    """The documents of `documents` some send of which SUNAT answered 1033 (each once)."""
    return documents.filter(attempts__response_code__regex=_REGISTERED_WITH_OTHER_DATA_RE).distinct()


def _cdr_proves_content(rep, document: FiscalDocument) -> bool:
    """El CDR trae el hash del comprobante y es el `DigestValue` de NUESTRA firma."""
    return bool(rep.document_hash and document.digest_value
                and rep.document_hash.strip() == document.digest_value.strip())


def _apply_reconciliation(document: FiscalDocument, result) -> ReconciliationResult:
    from .fiscal.cdr import CdrParseError, cdr_matches_document, parse_cdr
    from .fiscal.provider import ReconcileOutcome

    if result.outcome != ReconcileOutcome.RESOLVED:
        # No llegó un CDR terminal. El comprobante se queda como estaba y no se
        # reenvía; el código crudo se conserva para que un humano lo mire.
        return ReconciliationResult(
            document, result.outcome.value,
            sunat_code=result.status_code, safe_message=result.safe_message)

    cdr_result = result.cdr
    if cdr_result is None or not cdr_result.cdr_xml:
        keep_unreadable_zip(FiscalDocument, document.pk, cdr_result)
        return ReconciliationResult(
            document, 'cdr_unreadable', sunat_code=result.status_code)

    # BINDING (§64/§65): el CDR debe corresponder a ESTE comprobante. Uno de otro
    # comprobante no se aplica jamás — llevaría el estado de una venta a lo que
    # resolvió otra.
    try:
        rep = parse_cdr(cdr_result.cdr_xml)
    except CdrParseError:
        return ReconciliationResult(document, 'cdr_unreadable',
                                    sunat_code=result.status_code)
    if not cdr_matches_document(
            rep, document_id=document.document_id,
            issuer_tax_id=document.issuer_tax_id,
            document_type=document.document_type):
        discarded = hashlib.sha256(cdr_result.cdr_xml).hexdigest()
        logger.error('El CDR de getStatusCdr no corresponde al comprobante %s (sha256 %s)',
                     document.pk, discarded)
        return ReconciliationResult(document, 'cdr_mismatch',
                                    sunat_code=cdr_result.response_code,
                                    discarded_cdr_sha256=discarded)

    # Defensa en profundidad: el veredicto que se APLICA lo lee el intérprete
    # común (`_read_cdr`, laxo), mientras que el binding lo ancló la ruta ESTRICTA
    # de `parse_cdr`. Si el `ResponseCode` difiere entre ambas lecturas, el CDR
    # está malformado o manipulado (un código plantado fuera del nodo que ancló el
    # binding): no se aplica nada.
    if rep.response_code != cdr_result.response_code:
        return ReconciliationResult(document, 'cdr_inconclusive',
                                    sunat_code=cdr_result.response_code)

    # Llegó un CDR, pero su código no resuelve a un estado terminal (código
    # desconocido, o de un rango reintentable dentro de una constancia legible):
    # NO es «reconciliado». Queda no terminal, sin tocar el estado.
    if cdr_result.outcome not in _TERMINAL_CDR_OUTCOMES:
        return ReconciliationResult(document, 'cdr_inconclusive',
                                    sunat_code=cdr_result.response_code)

    new_status = OUTCOME_TO_STATUS[cdr_result.outcome]

    # FINALIZAR bajo bloqueo, releyendo el estado. La red YA ocurrió; el bloqueo
    # es breve y no envuelve ninguna llamada externa.
    with transaction.atomic():
        fresh = FiscalDocument.objects.select_for_update().get(pk=document.pk)
        if not _reconcilable(fresh):
            # Otra reconciliación (o el envío) llegó antes y ya lo dejó terminal.
            if fresh.status == new_status:
                return ReconciliationResult(fresh, 'already_terminal',
                                            new_status=fresh.status,
                                            sunat_code=cdr_result.response_code)
            # SUNAT dice algo distinto de lo ya guardado: NO se sobrescribe la
            # historia; se marca conflicto para auditarlo (§28).
            return ReconciliationResult(
                fresh, 'reconciliation_conflict', new_status=new_status,
                sunat_code=cdr_result.response_code,
                safe_message=cdr_result.safe_message)

        # G5 (revisión de #467, N1). Tras un 1033 «registrado previamente con otros
        # datos», SUNAT guarda ESTE número con OTRO contenido (un correlativo reusado
        # tras una restauración o una migración). La consulta busca por
        # RUC/tipo/serie/número y el vínculo sólo mira eso: el CDR del otro contenido
        # pasaría y su veredicto caería sobre nuestro comprobante. No se aplica nada
        # salvo que el CDR pruebe el contenido: su `DocumentHash` es el `DigestValue`
        # de nuestra firma. Se decide BAJO EL BLOQUEO: un envío que termine con 1033
        # justo antes también cuenta. Sin prueba queda para revisión humana.
        if registered_with_other_data(fresh) and not _cdr_proves_content(rep, fresh):
            discarded = hashlib.sha256(cdr_result.cdr_xml).hexdigest()
            logger.warning('Comprobante %s: SUNAT lo tiene registrado con otros datos (1033); el CDR '
                           'consultado no prueba el contenido y no se aplica (sha256 %s, DocumentHash %r).',
                           document.pk, discarded, _shown(rep.document_hash))
            return ReconciliationResult(
                fresh, 'content_unverified', new_status=new_status,
                sunat_code=cdr_result.response_code, safe_message=cdr_result.safe_message,
                discarded_cdr_sha256=discarded, cdr_document_hash=rep.document_hash[:250])

        fresh.status = new_status
        fresh.sunat_response_code = cdr_result.response_code
        fresh.sunat_response_message = cdr_result.safe_message
        campos = ['status', 'sunat_response_code', 'sunat_response_message',
                  'updated_at', *record_cdr_evidence(fresh, cdr_result)]
        # LA MISMA FECHA, POR EL OTRO CAMINO (ERP-FISCAL-5B).
        #
        # Una aceptación que llega por reconciliación cuenta igual que una que
        # llega por el envío, así que estampa la fecha —y también sólo la primera
        # vez—. Sin esto, precisamente los comprobantes aceptados de forma
        # asíncrona se quedarían sin plazo calculable: esta vía no crea fila de
        # intento, y `updated_at` es `auto_now` (cualquier guardado lo mueve).
        if fresh.is_accepted and fresh.cdr_accepted_at is None:
            fresh.cdr_accepted_at = timezone.now()
            campos.append('cdr_accepted_at')
        fresh.save(update_fields=campos)
        if fresh.is_accepted:
            # FISCAL-MAIL-COPY: la misma copia por el otro camino; una sola fila por documento.
            from .fiscal_mail_copy import enqueue as enqueue_fiscal_copy

            enqueue_fiscal_copy([fresh.pk], send=True)

    return ReconciliationResult(
        fresh, 'reconciled', new_status=new_status,
        sunat_code=cdr_result.response_code, safe_message=cdr_result.safe_message)
