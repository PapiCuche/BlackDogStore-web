"""
Point-of-sale sales — Commercial Phase C1.

ONE SALES CORE, TWO CHANNELS
----------------------------
A counter sale becomes an `Order`, exactly like a storefront sale. The rejected
alternative was a separate `PosSale` model, and it is worth saying why: every
report, every stock movement, every internal document and every customer history
would have had to be computed twice and then reconciled. A shop that sells the
same cable online and over the counter has made one sale either way.

What differs is not the record, it is the moment:

    ONLINE   money is captured elsewhere, a webhook arrives later, and stock is
             decremented AFTER the fact. A shortfall is recorded, not refused —
             the money is already taken.

    POS      the operator is standing at the counter. Payment, stock and
             document happen in one breath, inside one transaction. A shortfall
             REFUSES the sale, because selling what the shop does not have is
             the failure this exists to prevent.

Both go through `inventory_services`. This module never touches `BranchStock`
directly — a second way to move stock is a second way to get it wrong.
"""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from . import inventory_services
from .models import (
    AdminAuditLog,
    Branch,
    Coupon,
    Customer,
    DiscountSource,
    Membership,
    Order,
    OrderItem,
    PaymentMethod,
    Product,
    SalesChannel,
    SalesCommission,
)


class PosError(Exception):
    """A counter sale could not be completed."""


class PosValidationError(PosError):
    """The request is malformed or asks for something that does not exist here."""


class PosUnitNotInspectedError(PosValidationError):
    """USED-READY-01 — a used device whose inspection is not approved is not sold. Answered 409 `unit_not_inspected`."""

    code = 'unit_not_inspected'


class PosPromotionConflict(PosValidationError):
    """
    An automatic promotion applies and another discount was asked for: no stacking (v1). Still a
    `PosValidationError` (the till answers 400 as before); SALES-QUOTE-01 tells it apart to say
    «revise the quote without its discount».
    """

    code = 'promotion_conflict'


class PosStockAvailableError(PosValidationError):
    """
    DC3 — «Bajo pedido» asked for a line this shelf covers. Answered 409
    `stock_available`: sin stock únicamente con «Bajo pedido».
    """

    code = 'stock_available'


class PosPriceChanged(PosError):
    """
    INV-COM-01C — the total the cashier read is not what the server prices now (somebody edited a device's price, a
    promotion began or ended). Nothing was written. `priced` is the fresh pricing so the screen can show the new total
    and ask again: a price is never changed under an amount the customer already accepted.
    """

    def __init__(self, expected: Decimal, current: Decimal, priced: dict):
        super().__init__(
            f'El precio cambió desde que se mostró: el total era S/ {expected} y ahora es S/ {current}. '
            'Revisa el nuevo total y vuelve a cobrar.')
        self.expected, self.current, self.priced = expected, current, priced


class PosEnvironmentChanged(PosError):
    """
    C3 — the SUNAT environment the cashier saw is not the one the server would issue in now
    (production was switched on or off since the screen loaded). Nothing was written: a
    receipt is never issued in an environment the customer was not shown.
    """

    code = 'environment_changed'
    #: What the audit entry records as the refusal's reason (`fiscal_issue_refused`).
    audit_reason = 'environment_changed'

    def __init__(self, expected: str, current: str, message: str | None = None):
        super().__init__(message or (
            f'El ambiente de SUNAT cambió desde que se cargó la caja (se mostró «{expected}» y ahora es '
            f'«{current}»). Vuelve a cargar la caja y cobra de nuevo.'))
        self.expected, self.current = expected, current


class PosEnvironmentMissing(PosEnvironmentChanged):
    """
    C3b, owner decision 2026-11-30 — a NEW fiscal receipt asked for without saying which SUNAT environment the
    screen showed (`expected_environment`). Refused in BETA too: its absence is never read as an authorization for
    BETA (an old tab, the mobile POS v1). 409 `environment_missing`; `environment` is the one the server operates
    now, so the screen can show it and ask again. Nothing was written.
    """

    code = 'environment_missing'
    audit_reason = 'environment_missing'

    def __init__(self, current: str):
        super().__init__('', current, (
            'No se indicó el ambiente de SUNAT (BETA o PRODUCCIÓN) del comprobante: no se cobró nada. Revisa el '
            'ambiente que muestra la pantalla y vuelve a cobrar.'))


class PosProductionNotConfirmed(PosEnvironmentChanged):
    """
    C3b — in PRODUCTION a new fiscal receipt needs the explicit confirmation of a REAL emission
    (`confirm_real_emission: true`). 409 `production_confirmation_required`. Nothing was written.
    """

    code = 'production_confirmation_required'
    audit_reason = 'production_not_confirmed'

    def __init__(self, current: str):
        super().__init__(current, current, (
            'Este comprobante sería REAL ante SUNAT (producción): confirma expresamente la emisión real antes de '
            'cobrar. No se cobró nada.'))


class PosEnvironmentUnavailable(PosValidationError):
    """C3b — production chosen and not usable for this company now: 400 `environment_unavailable`, never BETA."""

    code = 'environment_unavailable'


class PosIssuingStopped(PosValidationError):
    """
    C3b — issuing is switched off (`issuing_unavailable`) or the console is paused (`issuing_paused`): 400 with that
    code, before anything is written or, if it happened meanwhile, with the whole sale unwound.
    """

    def __init__(self, message: str, *, code: str):
        super().__init__(message)
        self.code = code


def audit_environment_refusal(*, actor, company, exc: PosEnvironmentChanged, endpoint: str, request=None,
                              target_type: str = '', target_id='') -> None:
    """
    C3b: a sale or a quote conversion refused because the SUNAT environment is not the one confirmed stays in
    the company's audit trail. Called by the view, AFTER the sale's transaction has rolled back, so the entry
    survives the refusal. Only environment names: no amount, no customer, no credential.
    """
    AdminAuditLog.log(
        actor=actor, company=company, request=request, action='fiscal_issue_refused',
        target_type=target_type or 'fiscal', target_id=target_id,
        metadata={'reason': exc.audit_reason, 'endpoint': endpoint,
                  'expected': str(exc.expected or '')[:16], 'current': str(exc.current or '')[:16]},
    )


class PosPermissionError(PosError):
    """
    The request is well-formed; this caller is not allowed to make it.

    Separate from `PosValidationError` because the two mean opposite things to
    whoever is reading the response. A 400 says "you typed something wrong" and
    sends an operator looking for a typo that is not there; a 403 says "ask
    somebody with the authority". Collapsing them wasted the reader's time and
    hid a permission model behind what looked like a form error.
    """


class PosKeyReserved(PosError):
    """
    A cashier recorded that the sale under this key was NOT charged (AUTH-C).

    The key is spent on that decision: a sale arriving with it now — the
    original request stuck for minutes, or a retry — would be the double sale
    the decision was taken to avoid.
    """

    def __init__(self):
        super().__init__(
            'Esta venta quedó registrada como «no cobrada». Vuelve a ingresarla: se cobrará con una clave nueva.'
        )


#: The audit entry that records a cashier's «no se cobró» and reserves the key.
NOT_CHARGED_ACTION = 'pos_sale_reconciled_not_charged'
#: First half of the advisory lock that serialises everything about one key.
_KEY_LOCK_CLASS = 0x504F53  # "POS"


def lock_sale_key(company, key: str) -> None:
    """
    Serialise a sale and a «no se cobró» decision for ONE key of ONE company,
    until the current transaction ends (PostgreSQL advisory lock). Whichever
    takes it first decides; the other waits and then sees what it did.

    No-op outside PostgreSQL (the development SQLite serialises writes itself).
    """
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s, hashtext(%s))', [_KEY_LOCK_CLASS, f'{company.pk}:{key}'])


def key_reserved(company, key: str) -> bool:
    """Whether a cashier recorded this key as «no cobrada» in this company (unique index)."""
    from .models import PosSaleKeyReservation

    return PosSaleKeyReservation.objects.filter(company=company, idempotency_key=key).exists()


def reserve_key(company, key: str, *, actor) -> bool:
    """
    Record «no se cobró» for this key: True if this call reserved it. Call it
    under `lock_sale_key`, after checking no sale exists with the key.
    """
    from .models import PosSaleKeyReservation

    _row, created = PosSaleKeyReservation.objects.get_or_create(
        company=company, idempotency_key=key,
        defaults={'decided_by': actor, 'decision': PosSaleKeyReservation.DECISION_NOT_CHARGED},
    )
    return created


class PosIdempotencyConflict(PosError):
    """This idempotency key was already used for a DIFFERENT sale."""

    def __init__(self, existing_order):
        self.existing_order = existing_order
        super().__init__(
            'Esta clave de idempotencia ya se usó para una venta distinta.'
        )


MAX_LINES = 100
#: The short reason a till gives for selling on order a line its shelf covers.
MAX_SUPPLY_REASON = 200
MAX_QUANTITY_PER_LINE = 1000
MAX_IDEMPOTENCY_KEY = 64


def _series_diagnosis(company, branch, document_type, noun):
    """
    Por qué esta sucursal no puede emitir este tipo, en términos del operador.

    SE CLASIFICA CONTANDO SERIES, NO LEYENDO EL MENSAJE DE LA EXCEPCIÓN.
    `resolve_series` levanta `FiscalConfigError` tanto cuando no hay serie como
    cuando hay dos, y distinguirlo por el texto ataría esta pantalla a la
    redacción de otra función: el día que alguien mejore una frase, la UI
    empezaría a mentir. Se vuelve a preguntar a la base con las mismas
    condiciones y se decide con números.
    """
    from .models import FiscalSeries
    from . import fiscal_config

    try:
        environment = fiscal_config.resolve_environment(company)
    except fiscal_config.FiscalConfigError:
        return ('UNSUPPORTED_ENVIRONMENT',
                'El ambiente fiscal configurado en este servidor no está '
                'habilitado para emitir.')

    activas = FiscalSeries.objects.filter(
        company=company, document_type=document_type,
        environment=environment, is_active=True,
    )
    de_sucursal = activas.filter(branch=branch).count()
    de_empresa = activas.filter(branch__isnull=True).count()

    if de_sucursal > 1 or (de_sucursal == 0 and de_empresa > 1):
        return ('AMBIGUOUS_SERIES',
                f'Hay más de una serie de {noun} activa que podría aplicarse a '
                f'«{branch}». Desactive las que no correspondan.')
    return ('NO_SERIES_FOR_BRANCH',
            f'Falta una serie de {noun} activa para «{branch}».')


def receipt_options(company, branches, actor):
    """
    Documentos que este operador puede preparar, y por qué no puede los demás.

    UNA OPCIÓN QUE NO SE PUEDE USAR SE DEVUELVE EXPLICADA, NO ESCONDIDA. Antes se
    omitía, y el resultado era una pantalla que ofrecía sólo la nota interna sin
    decir si faltaba un permiso, si la emisión estaba apagada en el servidor o si
    la empresa no tenía serie: tres causas distintas con el mismo síntoma, y la
    persona del mostrador sin nada que hacer al respecto.

    LO QUE NO CAMBIA ES QUIÉN PUEDE EMITIR. Un operador sin
    `sales.fiscal.issue` sigue recibiendo la lista sin las opciones fiscales —ni
    habilitadas ni explicadas—, porque el estado de las series de la empresa es
    configuración tributaria y no algo que deba contarse a quien no emite. La
    explicación es para quien tiene la autoridad y le falta la configuración.
    Esto informa; no autoriza. El backend sigue decidiendo en cada emisión.

    Cada entrada lleva `branches` con las sucursales donde SÍ se puede usar, más
    `enabled` y, cuando no, `disabled_code`/`disabled_reason`.
    """
    from .tenancy import has_capability
    from . import fiscal_config, fiscal_services

    options = []

    if has_capability(actor, company, 'sales.notes.manage'):
        # El resolutor interno aprovisiona secuencias al emitir; llamarlo desde
        # esta lectura escribiría en la base.
        options.append({
            'value': 'sales_note', 'label': 'Nota de venta interna',
            'branches': [b.pk for b in branches],
            'enabled': bool(branches),
            'disabled_code': '' if branches else 'NO_BRANCH',
            'disabled_reason': '' if branches else 'No hay sucursal disponible.',
        })

    if not has_capability(actor, company, 'sales.fiscal.issue'):
        return options

    fiscal_on = fiscal_config.fiscal_enabled()
    # FISCAL-PROD-02 (re-revisión de #176). La venta exige además credenciales y un
    # par de firma que se lea y case (`resolve_credentials`); ofrecer la opción sin
    # ellos sólo llevaba a un 400. Se mira UNA vez, sin propagar nada: el motivo es
    # un texto fijo, nunca el del error, y no nombra ningún secreto.
    ready = fiscal_on and _issuing_ready(company)
    # C3: el ambiente real, para que la pantalla no diga «BETA» de un comprobante
    # real ni al revés. Si no se puede decidir, '' y la opción ya sale explicada.
    try:
        environment = fiscal_config.resolve_environment(company)
    except fiscal_config.FiscalConfigError:
        environment = ''
        try:
            if fiscal_config.intended_environment() == fiscal_config.FiscalEnvironment.PRODUCTION:
                # Chosen, and not usable for this company now: never shown as BETA.
                environment = 'production_unavailable'
        except fiscal_config.FiscalConfigError:
            pass
    production = environment == fiscal_config.FiscalEnvironment.PRODUCTION
    issuer = {'legal_name': company.legal_name or company.name, 'tax_id': company.tax_id or ''}
    for value, noun in Order.ReceiptType.choices:
        if environment == 'production_unavailable':
            label = f'{noun} electrónica · Producción elegida, no disponible'
        else:
            label = f'{noun} electrónica' if production else f'{noun} electrónica · BETA'
        if not fiscal_on:
            options.append({
                'value': value, 'label': label, 'branches': [], 'environment': environment,
                'enabled': False, 'disabled_code': 'FISCAL_DISABLED',
                'disabled_reason': ('La emisión electrónica no está habilitada '
                                    'en este servidor.'),
            })
            continue
        if ready and fiscal_config.new_documents_paused():
            options.append({
                'value': value, 'label': label, 'branches': [], 'environment': environment,
                'enabled': False, 'disabled_code': 'FISCAL_PAUSED',
                'disabled_reason': ('La emisión de comprobantes nuevos está en pausa '
                                    '(Integraciones › SUNAT).'),
            })
            continue
        if not ready:
            options.append({
                'value': value, 'label': label, 'branches': [], 'environment': environment,
                'enabled': False, 'disabled_code': 'FISCAL_NOT_CONFIGURED',
                'disabled_reason': ('La emisión electrónica está encendida pero su '
                                    'configuración de firma no está completa o no es '
                                    'válida. Revise Integraciones › SUNAT.'),
            })
            continue

        document_type = fiscal_services.RECEIPT_TYPE_TO_DOCUMENT_TYPE[value]
        allowed, code, reason = [], '', ''
        series_by_branch = {}
        for branch in branches:
            try:
                series_by_branch[str(branch.pk)] = fiscal_config.resolve_series(
                    company, branch=branch, document_type=document_type).series
            except fiscal_config.FiscalConfigError:
                if not code:
                    code, reason = _series_diagnosis(
                        company, branch, document_type, noun.lower())
                continue
            allowed.append(branch.pk)

        options.append({
            'value': value, 'label': label, 'branches': allowed, 'environment': environment,
            # C3b: who issues and with which series in each branch, for the explicit confirmation of a real
            # emission (D1: company, RUC, environment, type and series). Only to who may issue, only when usable.
            **({'issuer': issuer, 'series': series_by_branch} if allowed else {}),
            'enabled': bool(allowed),
            'disabled_code': '' if allowed else (code or 'NO_SERIES_FOR_BRANCH'),
            'disabled_reason': '' if allowed else (
                reason or f'Falta una serie de {noun.lower()} activa.'),
        })
    return options

def _issuing_ready(company) -> bool:
    """¿Se podría firmar ahora? Sin levantar y sin devolver nada de las credenciales."""
    from . import fiscal_config

    try:
        fiscal_config.resolve_credentials(company, signing=True)
    except fiscal_config.FiscalConfigError:
        return False
    return True


_KEY_ALLOWED = re.compile(r'^[\x21-\x7E]{8,64}$')


def validate_idempotency_key(value) -> str:
    """
    The key is REQUIRED, and it is never silently repaired.

    Two decisions worth stating, because both are ways this could have been
    written wrong:

      IT IS NOT OPTIONAL. An empty key meant a sale with no protection at all —
      the one code path where a double click charges twice. The browser already
      mints one per basket; the server now refuses to sell without it rather
      than trusting every client to remember.

      IT IS NOT TRUNCATED. `str(value)[:64]` looks harmless and is not: two
      distinct 80-character keys that share their first 64 become ONE key, and
      the second sale is silently answered with the first one's order. A key
      that is too long is rejected.
    """
    if value is None:
        raise PosValidationError('Falta la clave de idempotencia de la venta.')
    key = str(value).strip()
    if not key:
        raise PosValidationError('Falta la clave de idempotencia de la venta.')
    if len(key) > MAX_IDEMPOTENCY_KEY:
        raise PosValidationError(
            f'La clave de idempotencia supera {MAX_IDEMPOTENCY_KEY} caracteres.'
        )
    if not _KEY_ALLOWED.fullmatch(key):
        raise PosValidationError(
            'La clave de idempotencia debe tener entre 8 y 64 caracteres '
            'imprimibles, sin espacios ni saltos de línea.'
        )
    return key


# ---------------------------------------------------------------------------
# Request shaping
# ---------------------------------------------------------------------------

def normalize_items(raw_items, *, allow_empty: bool = False) -> list[dict]:
    """
    Turn the browser's basket into a canonical list of (product_id, quantity).

    TWO LINES OF THE SAME ARTICLE ARE MERGED, and this is not tidiness — it is
    required for correctness. `record_sale_stock_movements` is idempotent per
    `(order, product)`: given two OrderItems for one product it would write the
    exit for the first and SKIP the second, selling two units while decrementing
    one. Collapsing here means the invariant that protects a replayed webhook
    cannot be turned into a stock leak by a POS basket.

    Prices are deliberately NOT read from the input. See `create_pos_sale`.

    `allow_empty`: POS-CUSTOM-01 — a sale of custom lines only has no catalogue basket.
    """
    if allow_empty and raw_items in (None, '', [], ()):
        return []
    if not isinstance(raw_items, (list, tuple)) or not raw_items:
        raise PosValidationError('La venta no tiene productos.')
    if len(raw_items) > MAX_LINES:
        raise PosValidationError(f'Demasiadas líneas (máximo {MAX_LINES}).')

    merged: dict[int, int] = {}
    # SERIAL-PICK-01: the devices of a line, as `{unit id: how it was identified}`.
    # Kept per product, like the quantity, so two lines of one product are one
    # line with both devices.
    devices: dict[int, dict[int, str]] = {}
    # DC3 — the products sold «bajo pedido». A product is all shelf or all
    # order in one sale: two lines that disagree are refused, not merged.
    on_order: dict[int, bool] = {}
    # Owner, 2026-10-15 — why a line goes to the supplier although the shelf
    # has it. Kept per product; whether it is needed is decided when priced.
    reasons: dict[int, str] = {}
    for entry in raw_items:
        if not isinstance(entry, dict):
            raise PosValidationError('Formato de línea inválido.')
        try:
            product_id = int(entry.get('product'))
            quantity = int(entry.get('quantity', 1))
        except (TypeError, ValueError):
            raise PosValidationError('Producto o cantidad inválidos.')
        asked = entry.get('on_order') in (True, 'true', '1', 1)
        if on_order.setdefault(product_id, asked) != asked:
            raise PosValidationError(
                'Un producto se vende del stock o bajo pedido, no las dos cosas en la misma venta.')
        reason = ' '.join(str(entry.get('supply_reason') or '').split())
        if len(reason) > MAX_SUPPLY_REASON:
            raise PosValidationError(f'El motivo del pedido al proveedor admite {MAX_SUPPLY_REASON} caracteres.')
        if reason and asked:
            reasons.setdefault(product_id, reason)
        for unit in _line_units(entry.get('units')):
            if unit['id'] in devices.setdefault(product_id, {}):
                raise PosValidationError('El mismo equipo está dos veces en la venta.')
            devices[product_id][unit['id']] = unit['method']
        if quantity <= 0:
            raise PosValidationError('La cantidad debe ser mayor que cero.')
        if quantity > MAX_QUANTITY_PER_LINE:
            raise PosValidationError(
                f'Cantidad máxima por línea: {MAX_QUANTITY_PER_LINE}.'
            )
        merged[product_id] = merged.get(product_id, 0) + quantity

    for product_id, quantity in merged.items():
        if quantity > MAX_QUANTITY_PER_LINE:
            raise PosValidationError(
                f'Cantidad total del producto {product_id} demasiado alta.'
            )

    return [
        {'product': pid, 'quantity': qty, 'units': [
            {'id': unit_id, 'method': method} for unit_id, method in sorted(devices.get(pid, {}).items())
        ],
         # Only when asked: a basket without it hashes exactly as before DC3.
         **({'on_order': True} if on_order.get(pid) else {}),
         **({'supply_reason': reasons[pid]} if pid in reasons else {})}
        for pid, qty in sorted(merged.items())
    ]


def _line_units(raw) -> list[dict]:
    """
    The devices a line names: `[{id, method}]`. Nothing for an ordinary product.

    `method` is how each was identified — read by the scanner or typed by
    hand — and it is one of those two or the sale is refused: it is written
    down, with who sold, and «unknown» is not something to write down.
    """
    from .unit_identification import METHODS

    if raw in (None, ''):
        return []
    if not isinstance(raw, (list, tuple)):
        raise PosValidationError('Formato de equipos inválido.')
    units = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise PosValidationError('Formato de equipos inválido.')
        unit_id, method = entry.get('id'), entry.get('method')
        if isinstance(unit_id, bool) or not isinstance(unit_id, int) or unit_id <= 0:
            raise PosValidationError('Equipo inválido.')
        if not isinstance(method, str) or method not in METHODS:
            raise PosValidationError('Indica si cada equipo se leyó con el lector o se escribió a mano.')
        units.append({'id': unit_id, 'method': method})
    return units


from .pos_custom_lines import MAX_CUSTOM_LINES  # noqa: E402  (re-exported: the till's limits live here)


def normalize_custom_lines(raw) -> list[dict]:
    """POS-CUSTOM-01: the custom lines of a request, canonical (`pos_custom_lines.normalize_custom_lines`)."""
    from . import pos_custom_lines

    try:
        return pos_custom_lines.normalize_custom_lines(raw)
    except pos_custom_lines.CustomLineError as exc:
        raise PosValidationError(str(exc)) from None


def check_line_units(products, items) -> None:
    """
    SERIAL-PICK-01 · NOTHING WITH A SERIAL IS SOLD WITHOUT SAYING WHICH DEVICE.

    A serialized line names exactly as many devices as it sells; an ordinary
    line names none. Whether each device is on this shelf is checked where the
    stock is written, under its lock.
    """
    for entry in items:
        product = products[entry['product']]
        named = len(entry.get('units') or [])
        if entry.get('on_order'):
            # DC3 — no device exists yet: it is named when it is received.
            if named:
                raise PosValidationError(f'«{product.name}» bajo pedido no lleva equipos: se identifican al recibirlo.')
            continue
        if product.is_serialized and named != entry['quantity']:
            raise PosValidationError(
                f'Identifica el equipo: «{product.name}» se vende por su IMEI o serie. '
                f'La venta lleva {entry["quantity"]} y hay {named} identificado(s).'
            )
        if not product.is_serialized and named:
            raise PosValidationError(f'«{product.name}» no se controla por número de serie.')


def request_fingerprint(
    *, company, branch, customer_id, seller_id, payment_method, items,
    coupon_code='', manual_discount_type='', manual_discount_value=None,
    discount_reason='', amount_received=None, payment_reference='',
    external_reference='', sale_notes='', terms_confirmed=False, receipt_type=None, custom_lines=None,
) -> str:
    """
    A hash of WHAT THE OPERATOR ASKED FOR — never of what the system worked out.

    THE DISTINCTION THAT MATTERS
    ----------------------------
    The first version hashed the RESOLVED discount: the amount, the coupon's
    percentage, the source. It looked more precise and it was wrong, because
    those are properties of the catalogue at the instant of computation, not of
    the request.

    Consider a till that charges, loses the response, and retries ninety seconds
    later. In between, somebody edits the promotion, or the coupon expires, or a
    price changes. The intent is identical — same basket, same customer, same
    key — but the resolved discount is not, so the fingerprints disagree and the
    retry is refused as a conflict. The operator, who did nothing wrong, is told
    their sale collided with itself.

    Worse in the other direction: a retry AFTER an admin lowered a discount
    would resolve to a different amount and be rejected, when the correct answer
    is the sale that already exists at the price already charged.

    So this hashes only inputs the caller controls and typed:

        company · branch · customer · seller · payment method
        items (product + quantity, ordered)
        coupon CODE as typed · manual discount type and value · reason
        cash tendered · references · notes · the terms confirmation

    And deliberately NOT:

        Product.price          the catalogue can change between attempts
        discount_amount        derived from prices and promotion state
        coupon.discount_percent
        promotion results      promotions are edited by admins mid-day
        commission amount      derived from all of the above

    A retry of a completed sale therefore returns that sale, at the money that
    was actually charged, no matter what has been reconfigured since.
    """
    payload = {
        'company': int(getattr(company, 'pk', company)),
        'branch': int(getattr(branch, 'pk', branch)),
        'customer': int(customer_id) if customer_id not in (None, '') else None,
        'seller': int(seller_id) if seller_id not in (None, '') else None,
        'payment_method': str(payment_method),
        'items': [
            # `u`: WHICH devices. The same key with another device is another
            # sale, not a retry. Absent for an ordinary line, so what a basket
            # without devices hashed to before SERIAL-PICK-01 is unchanged.
            {'p': int(i['product']), 'q': int(i['quantity']),
             **({'u': [[u['id'], u['method']] for u in i['units']]} if i.get('units') else {}),
             # Owner, 2026-10-15: the same key with another reason is another sale.
             **({'r': i['supply_reason']} if i.get('supply_reason') else {})}
            for i in items
        ],
        # The code AS TYPED, normalised for case and spacing only. Whether it
        # resolves, and to what, is the system's answer rather than the ask.
        'coupon': (coupon_code or '').strip().upper(),
        'manual_type': (manual_discount_type or '').strip(),
        'manual_value': _normalized_number(manual_discount_value),
        'reason': ' '.join((discount_reason or '').split()),
        # §7: cash tendered is part of the request. Without it, a retry that
        # hands over a different note would be answered with the earlier sale
        # and the change would be wrong.
        'amount_received': _normalized_number(amount_received),
        'payment_reference': (payment_reference or '').strip(),
        'external_reference': (external_reference or '').strip(),
        'sale_notes': ' '.join((sale_notes or '').split()),
        'terms': bool(terms_confirmed),
    }
    # Preserve fingerprints of older clients, which did not select a document.
    if receipt_type is not None:
        payload['receipt_type'] = receipt_type
    # POS-CUSTOM-01: everything typed on a custom line. Absent without them, so every other basket hashes as before.
    if custom_lines:
        from .pos_custom_lines import fingerprint_part

        payload['custom'] = fingerprint_part(custom_lines)
    blob = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def _normalized_number(value) -> str:
    """
    A stable decimal string, so `100`, `100.0` and `'100.00'` hash alike.

    Without this the fingerprint would depend on how the client happened to
    serialise a number, and a retry from a different code path would look like a
    different sale.
    """
    if value in (None, ''):
        return ''
    try:
        return str(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError):
        return str(value)


# ---------------------------------------------------------------------------
# Money
# ---------------------------------------------------------------------------

MAX_REASON = 200
MAX_REFERENCE = 100
MAX_NOTES = 1000
CENT = Decimal('0.01')


class DiscountError(PosValidationError):
    """The requested discount is not one this caller may apply."""


def _checked_text(value, limit: int, label: str) -> str:
    """Trim the edges, refuse anything longer than the column can hold."""
    text = (value or '').strip()
    if len(text) > limit:
        raise PosValidationError(f'{label} supera {limit} caracteres.')
    return text


def _tax_breakdown(company, total, subtotal, discount_amount):
    """El desglose de esta venta, según la única autoridad de cálculo."""
    from .company_settings import get_company_settings
    from .tax_services import breakdown_from_total

    settings_row = get_company_settings(company)
    return breakdown_from_total(
        total=total, subtotal=subtotal, discount_amount=discount_amount,
        currency=(getattr(settings_row, 'currency', '') or 'PEN'), company=company,
    )


def tax_snapshot_fields(breakdown) -> dict:
    """
    Un desglose ya calculado, traducido a columnas de `Order`.

    Traduce; no calcula. Es la diferencia entre congelar lo que se enseñó y
    congelar algo parecido.
    """
    return {
        'currency': breakdown.currency,
        'subtotal_amount': breakdown.subtotal,
        'taxable_amount': breakdown.taxable_amount,
        'tax_amount': breakdown.tax_amount,
        'tax_rate': breakdown.tax_rate,
        'tax_treatment': breakdown.tax_treatment,
    }


MAX_EXPECTED_TOTAL = Decimal('1000000000')


def _expected_total(value) -> Decimal:
    """The total the screen showed, as an amount; anything else is a malformed request, not a price change."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise PosValidationError('El total esperado no es un importe válido.')
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount < 0 or amount > MAX_EXPECTED_TOTAL:
            raise ValueError
        return _money(amount)
    except (InvalidOperation, ValueError):
        raise PosValidationError('El total esperado no es un importe válido.') from None


def _money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def resolve_discount(
    company, subtotal: Decimal, *,
    coupon_code: str = '',
    manual_type: str = '',
    manual_value=None,
    reason: str = '',
    may_apply_manual: bool = False,
):
    """
    Work out what comes off, from which source, and whether it was allowed.

    ONE SOURCE AT A TIME. A coupon and a hand-typed discount together is a
    stacking policy, and stacking is a business decision with rules — which
    promotion applies first, whether they compound, what the floor is. Guessing
    one here would bake an unexamined policy into a till. Asking for both is
    refused rather than silently resolved in some order.

    A COUPON NEEDS NO PERMISSION. The company configured that promotion in
    advance; honouring it is not a decision the cashier is making. A MANUAL
    discount is a decision, so it needs both the authority to make it and a
    reason recorded next to it.
    """
    coupon_code = (coupon_code or '').strip()
    manual_type = (manual_type or '').strip()
    has_manual = bool(manual_type) or manual_value not in (None, '')

    if coupon_code and has_manual:
        raise DiscountError(
            'Aplica un código promocional o un descuento manual, no ambos.'
        )

    if not coupon_code and not has_manual:
        return {
            'source': DiscountSource.NONE, 'amount': Decimal('0.00'),
            'coupon': None, 'coupon_code': '', 'reason': '',
        }

    if coupon_code:
        coupon = Coupon.objects.filter(
            company=company, code=coupon_code, is_active=True,
        ).first()
        if coupon is None:
            raise DiscountError('Cupón no válido o inactivo.')
        if coupon.expires_at and coupon.expires_at < timezone.now():
            raise DiscountError('El cupón ha expirado.')
        amount = _money(subtotal * Decimal(coupon.discount_percent) / Decimal('100'))
        return {
            'source': DiscountSource.COUPON, 'amount': min(amount, subtotal),
            'coupon': coupon, 'coupon_code': coupon.code, 'reason': '',
        }

    # --- manual ----------------------------------------------------------
    if not may_apply_manual:
        raise PosPermissionError(
            'No tienes permiso para aplicar descuentos manuales.'
        )
    reason = (reason or '').strip()
    if not reason:
        raise DiscountError('Indica el motivo del descuento.')
    if len(reason) > MAX_REASON:
        raise DiscountError(f'El motivo supera {MAX_REASON} caracteres.')

    try:
        value = Decimal(str(manual_value))
    except (InvalidOperation, TypeError, ValueError):
        raise DiscountError('Valor de descuento inválido.')

    if manual_type == 'percent':
        if not (Decimal('0') < value <= Decimal('100')):
            raise DiscountError('El porcentaje debe estar entre 0 y 100.')
        amount = _money(subtotal * value / Decimal('100'))
    elif manual_type == 'amount':
        if value <= 0:
            raise DiscountError('El monto debe ser mayor que cero.')
        amount = _money(value)
    else:
        raise DiscountError('Tipo de descuento inválido.')

    if amount > subtotal:
        raise DiscountError('El descuento no puede superar el subtotal.')

    return {
        'source': DiscountSource.MANUAL, 'amount': amount,
        'coupon': None, 'coupon_code': '', 'reason': reason,
    }


def commission_rate_for(company, seller) -> Decimal:
    """The rate agreed with this seller IN THIS COMPANY. Zero if none."""
    if seller is None:
        return Decimal('0.00')
    membership = Membership.objects.filter(
        company=company, user=seller, is_active=True,
    ).first()
    if membership is None:
        return Decimal('0.00')
    return Decimal(membership.commission_rate_percent or 0)


def calculate_pos_totals(company, products, items, *, discount, prices=None, units=None, custom_lines=()) -> dict:
    """
    Subtotal, discount and total — computed HERE and nowhere else.

    Shared verbatim between the preview and the sale. Two implementations of
    one formula is how a till ends up showing a number it then does not charge,
    and the customer is standing right there when the difference appears.
    """
    subtotal = Decimal('0.00')
    lines = []
    line_units = []
    for entry in items:
        product = products[entry['product']]
        if units is not None and product.pk in units:
            # INV-COM-01C — a used device is its own line at its own price, and keeps its identity.
            for unit, unit_price in units[product.pk]:
                subtotal += unit_price
                lines.append((product, 1, unit_price))
                line_units.append(unit)
            continue
        # DC3 — a line on order is charged at its offer's commercial price.
        unit_price = Decimal(str((prices or {}).get(product.pk, product.price)))
        quantity = entry['quantity']
        subtotal += unit_price * quantity
        lines.append((product, quantity, unit_price))
        line_units.append(None)

    # POS-CUSTOM-01: the typed lines, at their typed price, in the same subtotal (kept out of `lines`, which is
    # the catalogue basket: they have no product of their own until the sale writes them).
    from .pos_custom_lines import subtotal as custom_subtotal

    subtotal += custom_subtotal(custom_lines)
    subtotal = _money(subtotal)
    discount_amount = min(_money(discount['amount']), subtotal)
    total = _money(subtotal - discount_amount)
    return {
        'lines': lines,
        # Parallel to `lines`: the device a line sells (priced by device), or None.
        'line_units': line_units,
        'custom_lines': list(custom_lines),
        'subtotal': subtotal,
        'discount_amount': discount_amount,
        'total': total,
        # EL DESGLOSE SALE DE AQUÍ, del mismo sitio que el total y por el mismo
        # motivo que dice el docstring: la previsualización y la venta lo leen
        # de este único cálculo, así que no pueden separarse ni un céntimo. Si
        # cada una llamara al motor por su cuenta, un cambio en una de las dos
        # llamadas dejaría de verse hasta que un cliente reclamara.
        'tax': _tax_breakdown(company, total, subtotal, discount_amount),
    }


def calculate_commission(rate: Decimal, *, subtotal: Decimal, discount: Decimal) -> dict:
    """
    Commission on the NET sale.

        base   = subtotal − discount
        amount = base × rate / 100

    The discount comes off FIRST. A shop that gave 10% away did not collect that
    money, and paying a percentage of it would mean the discount costs more than
    it appears to. Decimal throughout, quantised to the cent — floats lose
    fractions of currency in exactly the place a ledger cannot afford them.
    """
    base = _money(max(subtotal - discount, Decimal('0.00')))
    amount = _money(base * Decimal(rate) / Decimal('100'))
    return {'rate': Decimal(rate), 'base': base, 'amount': amount}


def resolve_cash(payment_method: str, total: Decimal, amount_received):
    """
    Cash and change, or nothing at all.

    Returns `(received, change)`. For anything but cash both are None: a card
    payment has no change to give, and writing zero there would make "paid the
    exact amount in cash" indistinguishable from "did not pay in cash".
    """
    if payment_method != PaymentMethod.CASH:
        return None, None

    if amount_received in (None, ''):
        raise PosValidationError('Indica el efectivo recibido.')
    try:
        received = _money(Decimal(str(amount_received)))
    except (InvalidOperation, TypeError, ValueError):
        raise PosValidationError('Efectivo recibido inválido.')

    if received < total:
        raise PosValidationError(
            f'El efectivo recibido ({received}) es menor que el total ({total}).'
        )
    return received, _money(received - total)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def resolve_pos_branch(user, company, requested_branch_id):
    """
    The branch this till is operating, verified rather than trusted.

    The id arrives from the browser and is used only to SELECT among branches
    the caller already reaches — it can never widen access. A branch of another
    company, an inactive one, or one the user has no grant for answers like a
    branch that does not exist.
    """
    from .tenancy import visible_branches

    if requested_branch_id in (None, ''):
        raise PosValidationError('Selecciona una sucursal para vender.')
    try:
        branch_id = int(requested_branch_id)
    except (TypeError, ValueError):
        raise PosValidationError('Sucursal inválida.')

    branch = (
        visible_branches(user, company)
        .filter(pk=branch_id, is_active=True)
        .first()
    )
    if branch is None:
        raise PosValidationError('Sucursal no encontrada o sin acceso.')
    return branch


UNPRICED_UNIT = ('Este seminuevo todavía no tiene precio de venta. '
                 'Solicita que un usuario autorizado lo configure.')


def priced_by_unit(product, entry=None) -> bool:
    """
    INV-COM-01C — whether a line is charged device by device: a serialized product of the USED line, sold from the
    shelf. The same predicate the web uses (`device_catalog._unit_price`). A new device, an accessory and anything
    sold on order keep their product's (or offer's) price.
    """
    if entry is not None and entry.get('on_order'):
        return False
    return bool(product.is_serialized and product.condition_line == Product.CONDITION_USED)


def unit_prices(company, branch, products, items, *, lock: bool = False) -> dict[int, list]:
    """
    THE ONE AUTHORITY for what a used device costs at the till — the preview and the sale both come through here.

    For every line priced by device: the devices it names, as `{product id: [(StockUnit, price), ...]}`. Each must
    be of this company, of this product, on THIS shelf and available, and carry a price greater than zero in
    `StockUnit.sale_price`; otherwise THAT device is refused (never priced at the product's price, never at its
    cost). `lock=True` (the sale) holds the rows until the transaction ends, so the price read is the price charged.

    A line that names fewer devices than it sells is priced for those it names: the preview runs while devices are
    still being scanned, and a sale never passes (`check_line_units` refuses it first).
    """
    from . import used_unit_services
    from .models import StockUnit

    wanted: dict[int, list[int]] = {}
    for entry in items:
        product = products[entry['product']]
        if priced_by_unit(product, entry):
            wanted[product.pk] = [unit['id'] for unit in entry.get('units') or []]
    if not wanted:
        return {}
    ids = [unit_id for group in wanted.values() for unit_id in group]
    rows = StockUnit.objects.filter(company=company, pk__in=ids).select_related('product')
    if lock:
        # LOCK ORDER (stock_unit_services): the BranchStock row first, the units second — as every other writer does.
        inventory_services._locked_branch_stocks(branch, [products[pid] for pid in wanted])
        rows = rows.select_for_update(of=('self',)).order_by('pk')
    found = {unit.pk: unit for unit in rows}
    out: dict[int, list] = {}
    for product_id, unit_ids in wanted.items():
        product = products[product_id]
        priced = []
        for unit_id in unit_ids:
            unit = found.get(unit_id)
            if unit is None or unit.product_id != product_id:
                raise PosValidationError(f'«{product.name}»: ese equipo no existe en esta empresa.')
            if unit.branch_id != branch.pk:
                raise PosValidationError(f'«{product.name}»: ese equipo no está en esta sucursal.')
            if unit.status != StockUnit.Status.AVAILABLE:
                raise PosValidationError(
                    f'«{product.name}»: ese equipo está {unit.get_status_display().lower()} y no se puede vender.')
            price = unit.sale_price
            if price is None or not price.is_finite() or price <= 0:
                raise PosValidationError(f'«{product.name}»: {UNPRICED_UNIT}')
            # USED-READY-01 — a used device is sold at the till only once its inspection is APPROVED (pending or
            # rejected is refused, and the sentence says which). Its web publication is not asked: it is here.
            refusal = used_unit_services.till_refusal(unit)
            if refusal:
                raise PosUnitNotInspectedError(f'«{product.name}»: {refusal}')
            priced.append((unit, _money(price)))
        out[product_id] = priced
    return out


def _lock_in_the_global_order(branch, products, items, offers) -> None:
    """
    POS-WEB-DEADLOCK (PROPOSAL) — the sale takes its locks in the order every other writer takes them
    (`supply_services`: order → offers → shelf → units): the offers of its on-order lines, ascending, THEN every
    shelf row of the basket, ascending (`inventory_services._locked_branch_stocks`). Before this, a used device's
    shelf row was locked first (`unit_prices`), the offer only later (`commit_order_lines`), and a web payment of
    the same model and offer — offer first, shelf second — deadlocked with it. Re-locking later in the same
    transaction (`unit_prices`, `commit_order_lines`, `record_sale_stock_movements`) takes nothing new.
    """
    from .models import SupplierOffer

    if offers:
        list(SupplierOffer.objects.select_for_update().filter(pk__in=sorted({o.pk for o in offers.values()}))
             .order_by('pk').values_list('pk', flat=True))
    shelf = [products[entry['product']] for entry in items if not entry.get('on_order')]
    if shelf:
        inventory_services._locked_branch_stocks(branch, shelf)


def resolve_pos_products(company, items) -> dict[int, Product]:
    """
    The products being sold, scoped to the company that is selling them.

    Resolved by walking DOWN from the company rather than by loading ids and
    checking them afterwards: another tenant's product id is not rejected by a
    check somebody could remove, it is simply not in the set being searched.
    """
    ids = [i['product'] for i in items]
    # A1b-2 (DEC-CATALOG-VARIANT-DRAFT-01): a variant created from the palette and not yet enabled for
    # sale is not in the set either — by quantity or by device (a unit is resolved through its product).
    # The till sells what is hidden from the web (internal stock), never what nobody enabled.
    found = {
        p.pk: p
        for p in Product.objects.filter(company=company, pk__in=ids, is_active=True).exclude(Product.pending_draft_q())
    }
    missing = [i for i in ids if i not in found]
    if missing:
        # STOCK-UX-WALK — a variant of this company that is only waiting to be enabled says so; anything else
        # (another company's id, an inactive product) keeps the message that tells nothing about it.
        draft = (Product.objects.filter(company=company, pk__in=missing, is_active=True)
                 .filter(Product.pending_draft_q()).order_by('pk').first())
        if draft is not None:
            from .unit_identification import pending_draft_refusal

            raise PosValidationError(pending_draft_refusal(draft))
        raise PosValidationError(
            'Producto no encontrado o no disponible en esta empresa.'
        )
    return found


def eligible_pos_sellers(company, branch=None):
    """
    Who may be credited with a counter sale — the single definition.

    THREE CONDITIONS, and none of them is "their role is called sales":

      1. an ACTIVE membership of this company, and an active account;
      2. `sales.pos.use` RESOLVED through the real capability machinery, so a
         custom role that grants it counts and a role merely NAMED "Ventas"
         does not;
      3. access to the branch the sale happened in, when one is given.

    The first version accepted any active membership, which meant a sale could
    be credited — and a commission paid — to a stock clerk, a technician, or
    anyone who had never been allowed near a till. Commission is money, so the
    bar to receive it has to be the same bar as doing the work.

    Returns memberships, not users, because the caller usually wants the rate
    and the name alongside.
    """
    from .tenancy import has_capability, has_branch_access

    rows = (
        Membership.objects
        .filter(company=company, is_active=True, user__is_active=True)
        .select_related('user')
        .order_by('user__first_name', 'user__username')
    )
    out = []
    for membership in rows:
        if not has_capability(membership.user, company, 'sales.pos.use'):
            continue
        if branch is not None and not has_branch_access(membership.user, branch):
            # Crediting a sale in Centro to somebody who only works Cayma would
            # pay commission for work they were never in a position to do.
            continue
        out.append(membership)
    return out


def resolve_pos_seller(company, operator, requested_seller_id, *, may_assign: bool,
                       branch=None):
    """
    Who the sale is CREDITED to, which is not always who rang it up.

    OPERATOR versus SELLER, and why they are two things:

      the OPERATOR is `request.user` — whoever physically worked the till. That
      is what the audit trail records, and it is never negotiable.

      the SELLER is who the commission belongs to. Usually the same person, so
      it defaults to the operator and nobody has to pick themselves off a list
      for every sale. But a supervisor ringing up a sale that a colleague made
      is an ordinary shop, and pretending otherwise would either lose the
      attribution or force staff to share logins.

    Reassigning is gated on `sales.pos.assign_seller` because it moves money:
    without the gate, anyone could credit any colleague — or themselves.
    """
    if requested_seller_id in (None, ''):
        return operator
    try:
        seller_id = int(requested_seller_id)
    except (TypeError, ValueError):
        raise PosValidationError('Vendedor inválido.')

    if seller_id == getattr(operator, 'pk', None):
        return operator

    if not may_assign:
        raise PosPermissionError(
            'No tienes permiso para atribuir la venta a otro vendedor.'
        )

    # Resolved by walking DOWN from the ELIGIBLE set. A seller from another
    # tenant, an inactive one, one without `sales.pos.use`, or one with no
    # access to this branch is not rejected by a check somebody could delete —
    # they are simply not in the set being searched, so the answer is the same
    # as for a user that does not exist.
    membership = next(
        (m for m in eligible_pos_sellers(company, branch) if m.user_id == seller_id),
        None,
    )
    if membership is None:
        raise PosValidationError(
            'Vendedor no encontrado, sin permiso de venta, o sin acceso a esta '
            'sucursal.'
        )
    return membership.user


def seller_display_name(user) -> str:
    """The name to freeze on the order and the commission."""
    if user is None:
        return ''
    full = (user.get_full_name() or '').strip()
    return (full or user.get_username())[:150]


def resolve_pos_customer(company, customer_id):
    """The customer, if one was chosen. A counter sale may be anonymous."""
    if customer_id in (None, ''):
        return None
    try:
        pk = int(customer_id)
    except (TypeError, ValueError):
        raise PosValidationError('Cliente inválido.')
    customer = Customer.objects.filter(company=company, pk=pk, is_active=True).first()
    if customer is None:
        raise PosValidationError('Cliente no encontrado.')
    return customer


# ---------------------------------------------------------------------------
# The sale
# ---------------------------------------------------------------------------

def _existing_for_key(company, key: str):
    return (
        Order.objects
        .filter(company=company, pos_idempotency_key=key)
        .prefetch_related('items')
        .first()
    )


def _customer_snapshot(order: Order, customer) -> None:
    """
    Copy the customer's details ONTO the order, at the moment of sale.

    `Order.customer` is who they are today; these fields are who they were when
    they bought. A phone number changed next year must not rewrite what this
    receipt says — the same rule the storefront already follows.
    """
    if customer is None:
        return
    order.customer = customer
    order.customer_name = customer.display_name[:255]
    order.customer_email = customer.email or ''
    order.customer_phone = customer.phone or ''
    order.document_type = customer.document_type or ''
    order.document_number = customer.document_number or ''


def build_pos_sale(
    *,
    operator,
    company,
    branch,
    items,
    customer=None,
    seller_id=None,
    payment_method: str = PaymentMethod.CASH,
    coupon_code: str = '',
    manual_discount_type: str = '',
    manual_discount_value=None,
    discount_reason: str = '',
    amount_received=None,
    may_assign_seller: bool = False,
    may_apply_manual_discount: bool = False,
    may_order_over_stock: bool = False,
    validate_cash: bool = True,
    require_units: bool = True,
    lock_units: bool = False,
    custom_lines=None,
    may_sell_custom_lines: bool = False,
):
    """
    Resolve and price a sale WITHOUT writing anything (`lock_units`: the sale holds the devices it prices).

    `require_units=False` is the PREVIEW: a basket is priced while its devices
    are still being scanned. A sale never passes it.

    Shared by the preview endpoint and by `create_pos_sale`, so the number the
    operator reads aloud is produced by the same code that later charges it.
    Every rejection a real sale would hit happens here too, which means the
    preview refuses an over-limit discount instead of showing a total that the
    charge would then decline.
    """
    if payment_method not in PaymentMethod.values:
        raise PosValidationError('Método de pago inválido.')

    # THE COUNTER CANNOT DECLARE ITSELF GATEWAY-PAID.
    #
    # `ONLINE` does not describe a way of handing money over: it means the
    # storefront's gateway captured it, and the only server-side evidence of that
    # is a `PaymentTransaction` the notification endpoint verified and authorised.
    # A counter sale has no such record — this module does not even import the
    # model — so at the till the value can only ever be an unverified claim.
    #
    # It was already refused everywhere EXCEPT here: `context_payload` filters it
    # out of the offered list («the gateway method belongs to the online channel;
    # a counter cannot pick it»), and this module's own docstring separates the two
    # channels by exactly this property. But `PaymentMethod.values` contains it, so
    # the membership check above waved it through, and neither view re-checked what
    # it forwarded. A value hidden in the UI is not validated: the API is reachable
    # without the UI, and a direct POST produced a sale marked PAID.
    #
    # Worse, it also skipped the money: `resolve_cash` returns `(None, None)` for
    # anything that is not CASH, so `online` bought exemption from
    # `amount_received` and from the change calculation at the same time.
    #
    # The refusal lives HERE, in the shared pricing core, so the sale and the
    # preview inherit one rule and calling the service directly cannot bypass it.
    # This is NOT a statement that a till may never take a gateway payment; it is
    # that today nothing at the counter can prove one happened. The day the POS
    # gains a real integration, the condition to relax is this one, and what must
    # replace it is a verified transaction — never a string from the request.
    if payment_method == PaymentMethod.ONLINE:
        raise PosValidationError(
            'El pago en línea lo confirma la pasarela, no el mostrador. '
            'Registra cómo se recibió el dinero: efectivo, tarjeta, '
            'transferencia u otro.'
        )

    # POS-CUSTOM-01 — the typed lines: their own authority, and never a catalogue product in disguise.
    custom = normalize_custom_lines(custom_lines)
    if custom:
        if not may_sell_custom_lines:
            raise PosPermissionError('No tienes permiso para vender productos o servicios personalizados.')
        from . import pos_custom_lines

        try:
            pos_custom_lines.check_not_catalogue(company, custom)
        except pos_custom_lines.CustomLineError as exc:
            raise PosValidationError(str(exc)) from None

    items = normalize_items(items, allow_empty=bool(custom))
    products = resolve_pos_products(company, items)
    if require_units:
        check_line_units(products, items)
    customer = resolve_pos_customer(company, customer)
    seller = resolve_pos_seller(
        company, operator, seller_id, may_assign=may_assign_seller, branch=branch,
    )

    # DC3 — the lines sold «bajo pedido»: each needs a valid offer covering it
    # NOW, and is charged at that offer's price. Committed with the sale.
    from . import supply_services

    offers = {}
    over_stock = {}
    for entry in items:
        if not entry.get('on_order'):
            continue
        product = products[entry['product']]
        shelf = supply_services.own_stock(product, branch)
        if shelf >= entry['quantity']:
            # OWNER'S DECISION OF 2026-10-15 — own stock first, never switched
            # silently. The supplier anyway only by an explicit choice: a
            # reason, from somebody who manages orders (`sales.orders.manage`,
            # the capability that follows an on-order line to its supplier).
            reason = entry.get('supply_reason') or ''
            if not reason:
                raise PosStockAvailableError(
                    f'«{product.name}» tiene stock en esta sucursal ({shelf}): véndelo con stock, no bajo pedido.'
                    + (' Para pedirlo al proveedor igualmente, indica el motivo.' if may_order_over_stock else ''))
            if not may_order_over_stock:
                raise PosPermissionError(
                    f'«{product.name}» tiene stock en esta sucursal: venderlo bajo pedido requiere permiso para '
                    'gestionar pedidos.')
            over_stock[product.pk] = {'reason': reason, 'own_stock': shelf}
        offer = supply_services.offer_for_line(product, entry['quantity'])
        if offer is None:
            raise PosValidationError(
                f'«{product.name}» no se puede vender bajo pedido: no hay una oferta de proveedor vigente '
                f'que cubra {entry["quantity"]}.')
        offers[product.pk] = offer
    if lock_units:
        _lock_in_the_global_order(branch, products, items, offers)
    # INV-COM-01C — a used device is charged at ITS price (`StockUnit.sale_price`), device by device. The products
    # priced this way are kept out of the product-price rules below: their 0.00 is not a missing price.
    by_unit = unit_prices(company, branch, products, items, lock=lock_units)
    prices = {pid: Decimal(str(offers[pid].commercial_price if pid in offers else p.price))
              for pid, p in products.items() if pid not in by_unit}
    # INV-FAST-B (#196 review): a product with no price is not sold. Catalogue loads and the assisted catalogue create
    # variants at 0.00 until somebody prices them; priced here, a line would be charged nothing. A discount is not
    # this: it comes off a real price below. Replays of a sale already made answer before pricing.
    unpriced = [p.name for pid, p in products.items() if pid not in by_unit and prices[pid] <= 0]
    if unpriced:
        raise PosValidationError(
            f'«{unpriced[0]}»: Este producto no tiene precio: configúralo antes de venderlo.')

    from .pos_custom_lines import subtotal as custom_subtotal

    subtotal = _money(
        sum((prices[e['product']] * e['quantity'] for e in items if e['product'] not in by_unit), Decimal('0.00'))
        + sum((price for group in by_unit.values() for _unit, price in group), Decimal('0.00'))
        + custom_subtotal(custom))

    # AUTOMATIC PROMOTIONS FIRST, because nobody asked for them and they cost
    # the operator no decision. The company configured the rule; the basket
    # either qualifies or it does not.
    from . import promotion_services

    # A device priced on its own is outside the promotions: a combo is built on a product's price, and a used
    # device has none. The rest of the basket is evaluated as always.
    promo = promotion_services.evaluate(
        company, branch, [e for e in items if e['product'] not in by_unit], prices)

    asked_for_other_discount = bool(
        (coupon_code or '').strip()
        or (manual_discount_type or '').strip()
        or manual_discount_value not in (None, '')
    )

    if promo['discount'] > 0:
        if asked_for_other_discount:
            # NO STACKING in v1, and the refusal is explicit rather than a
            # silent choice of one. Which promotion wins, whether they compound,
            # and what the floor is are business rules nobody has written down —
            # picking one here would bake an unexamined policy into a till.
            raise PosPromotionConflict(
                'La promoción automática no se combina con otros descuentos. '
                'Quita el código o el descuento manual.'
            )
        discount = {
            'source': DiscountSource.PROMOTION,
            'amount': promo['discount'],
            'coupon': None, 'coupon_code': '', 'reason': '',
        }
    else:
        discount = resolve_discount(
            company, subtotal,
            coupon_code=coupon_code,
            manual_type=manual_discount_type,
            manual_value=manual_discount_value,
            reason=discount_reason,
            may_apply_manual=may_apply_manual_discount,
        )

    totals = calculate_pos_totals(company, products, items, discount=discount, prices=prices, units=by_unit,
                                  custom_lines=custom)
    commission = calculate_commission(
        commission_rate_for(company, seller),
        subtotal=totals['subtotal'], discount=totals['discount_amount'],
    )
    # The PREVIEW skips this: the operator is still counting the money out, and
    # refusing to show them the total until they have finished would defeat the
    # purpose of a preview. The SALE always validates it.
    if validate_cash:
        received, change = resolve_cash(payment_method, totals['total'], amount_received)
    else:
        received, change = None, None

    return {
        'items': items,
        'products': products,
        'customer': customer,
        'seller': seller,
        'discount': discount,
        'promotions': promo,
        'commission': commission,
        'amount_received': received,
        'change_amount': change,
        'payment_method': payment_method,
        'offers': offers,
        'over_stock': over_stock,
        **totals,
    }


@transaction.atomic
def create_pos_sale(
    *,
    actor,
    company,
    branch,
    items,
    customer=None,
    seller_id=None,
    payment_method: str = PaymentMethod.CASH,
    idempotency_key: str = '',
    terms_confirmed: bool = False,
    coupon_code: str = '',
    manual_discount_type: str = '',
    manual_discount_value=None,
    discount_reason: str = '',
    amount_received=None,
    payment_reference: str = '',
    external_reference: str = '',
    sale_notes: str = '',
    receipt_type=None,
    may_assign_seller: bool = False,
    may_apply_manual_discount: bool = False,
    may_order_over_stock: bool = False,
    expected_total=None,
    expected_environment=None,
    confirm_real_emission: bool = False,
    request=None,
    custom_lines=None,
    may_sell_custom_lines: bool = False,
):
    """
    Complete a counter sale: order, payment, stock, commission and audit — all
    or nothing.

    `expected_total`: the total the cashier read on the screen (the preview's). When given and the server prices
    something else now, nothing is written and `PosPriceChanged` carries the fresh pricing: a price changed in
    between is never charged silently. None asks nothing (older callers, the mobile app until it sends it).

    Returns `(order, created)`. `created=False` means this exact sale had
    already been completed under the same idempotency key and is being returned
    again rather than repeated.

    ORDER OF OPERATIONS, and why it is this one:

      1. confirm consent, validate the key
      2. resolve and price everything (`build_pos_sale`) — no writes yet
      3. check idempotency against the priced fingerprint
      4. write the order and its lines
      5. decrement stock in STRICT mode, which raises rather than shorting
      6. record the commission
      7. audit

    Step 5 before step 6 and both inside one transaction: if the shelf is empty
    the exception unwinds the order, the lines AND the commission. A ledger
    entry for a sale that did not happen is worse than no entry at all.
    """
    if terms_confirmed is not True:
        # CONSENT IS ASSERTED BY THE OPERATOR, NOT INFERRED FROM THE SALE.
        # Handing the article over proves nothing was explained.
        raise PosValidationError(
            'Confirma que informaste al cliente las condiciones de venta y la '
            'política de garantía antes de cobrar.'
        )

    idempotency_key = validate_idempotency_key(idempotency_key)

    # NOT truncated. Silently shortening an authorisation code stores something
    # that no longer matches the bank's record, and the operator is never told.
    # Same principle as the idempotency key: refuse, do not repair.
    payment_reference = _checked_text(
        payment_reference, MAX_REFERENCE, 'La referencia del pago',
    )
    external_reference = _checked_text(
        external_reference, MAX_REFERENCE, 'La referencia externa',
    )
    sale_notes = _checked_text(sale_notes, MAX_NOTES, 'Las observaciones')

    # NORMALISE, then FINGERPRINT, then look for an existing sale — all before
    # resolving a single price.
    #
    # Order matters here. Pricing first would make the fingerprint depend on the
    # catalogue's state at this instant, so a retry after somebody edited a
    # promotion would hash differently and be refused as a conflict. Hashing the
    # INTENT first means a retry finds its own sale regardless of what has been
    # reconfigured since — and, when it does, no prices are looked up, no
    # promotion is evaluated and no permission is re-checked, because none of
    # that can change what was already charged.
    normalized_custom = normalize_custom_lines(custom_lines)
    normalized_items = normalize_items(items, allow_empty=bool(normalized_custom))

    fingerprint = request_fingerprint(
        company=company, branch=branch,
        customer_id=customer, seller_id=seller_id,
        payment_method=payment_method, items=normalized_items,
        coupon_code=coupon_code,
        manual_discount_type=manual_discount_type,
        manual_discount_value=manual_discount_value,
        discount_reason=discount_reason,
        amount_received=amount_received,
        payment_reference=payment_reference,
        external_reference=external_reference,
        sale_notes=sale_notes,
        terms_confirmed=terms_confirmed,
        receipt_type=receipt_type,
        custom_lines=normalized_custom,
    )

    # AUTH-C (#184 review): the key is decided under its own lock, against a
    # concurrent «no se cobró» for it. A key spent on that decision sells nothing.
    lock_sale_key(company, idempotency_key)
    if key_reserved(company, idempotency_key):
        raise PosKeyReserved()

    # Same key + same request → hand back what was already created.
    # Same key + other request → refuse. Returning the earlier order would tell
    #                            the caller their new basket was sold when it
    #                            was not.
    existing = _existing_for_key(company, idempotency_key)
    if existing is not None:
        if existing.pos_request_fingerprint == fingerprint:
            if receipt_type is not None:
                # C3b (review 2 of #476): the sale answered again still needs the permission its receipt needs,
                # like the first time (a key does not outlive the capability that charged it).
                from .tenancy import has_capability
                capability = 'sales.notes.manage' if receipt_type == 'sales_note' else 'sales.fiscal.issue'
                if not has_capability(actor, company, capability):
                    raise PosPermissionError('No tienes permiso para emitir este documento.')
            # POS-CUSTOM-01: nor does it outlive the capability that typed its lines.
            if normalized_custom and not may_sell_custom_lines:
                raise PosPermissionError('No tienes permiso para vender productos o servicios personalizados.')
            return existing, False
        raise PosIdempotencyConflict(existing)

    priced = build_pos_sale(
        operator=actor, company=company, branch=branch, items=normalized_items,
        customer=customer, seller_id=seller_id, payment_method=payment_method,
        coupon_code=coupon_code, manual_discount_type=manual_discount_type,
        manual_discount_value=manual_discount_value, discount_reason=discount_reason,
        amount_received=amount_received,
        may_assign_seller=may_assign_seller,
        may_apply_manual_discount=may_apply_manual_discount,
        may_order_over_stock=may_order_over_stock,
        lock_units=True,
        custom_lines=normalized_custom,
        may_sell_custom_lines=may_sell_custom_lines,
        # The price check comes BEFORE the cash check: an exact amount counted out for the old total must meet
        # `price_changed` (with the fresh preview), not a bare «efectivo menor que el total».
        validate_cash=expected_total is None,
    )
    if expected_total is not None:
        expected = _expected_total(expected_total)
        if expected != priced['total']:
            raise PosPriceChanged(expected, priced['total'], priced)
        priced['amount_received'], priced['change_amount'] = resolve_cash(
            payment_method, priced['total'], amount_received)

    # C3b: the SUNAT environment this charge is pinned to, decided once below and the only one its document
    # may be issued in. None for a sale without a fiscal receipt.
    pinned_environment = None
    had_console = None
    if receipt_type is not None:
        from .tenancy import has_capability
        if receipt_type not in ('sales_note', *Order.ReceiptType.values):
            raise PosValidationError('Tipo de comprobante no soportado.')
        capability = ('sales.notes.manage' if receipt_type == 'sales_note'
                      else 'sales.fiscal.issue')
        if not has_capability(actor, company, capability):
            raise PosPermissionError('No tienes permiso para emitir este documento.')
        if receipt_type != 'sales_note':
            from .fiscal_config import FiscalConfigError, fiscal_enabled, resolve_credentials
            if not fiscal_enabled():
                raise PosIssuingStopped('La emisión fiscal no está habilitada.', code='issuing_unavailable')
            from .fiscal_config import new_documents_paused, PAUSED
            if new_documents_paused():
                # C3: antes de crear la venta, como el interruptor (y otra vez bajo el candado del ambiente).
                raise PosIssuingStopped(PAUSED, code='issuing_paused')
            from . import fiscal_config

            def environment_now():
                try:
                    return fiscal_config.resolve_environment(company)
                except fiscal_config.FiscalConfigError as exc:
                    # C3b: production chosen and not usable for this company now. Fails closed with the
                    # reason, before anything is written; never a 500 and never BETA instead. The message
                    # names no secret by construction.
                    raise PosEnvironmentUnavailable(str(exc)) from None

            # C3b: whether a console is there, sampled at THIS first check: a console revoked between here and the
            # number (with issuing off in the settings) stops the sale (`issuing_still_running`).
            had_console = fiscal_config._console_row() is not None
            # FISCAL-PROD-02 (revisión de #176): también las credenciales y el par
            # de firma, ANTES de crear la venta y su correlativo. Con la emisión
            # encendida pero sin poder firmar, la caja gastaba un número que nadie
            # podría firmar después.
            try:
                credentials = fiscal_config.resolve_credentials(company, signing=True)
            except FiscalConfigError as exc:
                environment_now()                 # production chosen and not usable: its own code
                raise PosValidationError(str(exc)) from None
            # C3b + G6: PINNED to the environment the credentials were resolved and vetted for (ONE read,
            # `credentials['environment']`), like «Emitir»; a credentials double without the mark reads it once.
            # The environment the cashier was shown is compared with it: a difference is a 409 before anything is
            # written, like a price that changed.
            current = credentials.get('environment') or environment_now()
            if expected_environment in (None, ''):
                # C3b, owner decision 2026-11-30: every NEW fiscal receipt says which environment it was shown
                # in, BETA too. A till that does not say it (an old tab, the mobile POS v1) issues nothing: its
                # silence is never read as an authorization for BETA, nor for production.
                raise PosEnvironmentMissing(current)
            if expected_environment != current:
                from .fiscal_services import environment_word
                raise PosEnvironmentChanged(environment_word(expected_environment), current)
            if current == fiscal_config.FiscalEnvironment.PRODUCTION and confirm_real_emission is not True:
                # C3b: a REAL receipt is confirmed expressly, every time (D1, the same rule as «Emitir»).
                raise PosProductionNotConfirmed(current)
            # C3b: PINNED. The document is issued in THIS environment or not at all: a console switched in
            # either direction between here and the series (another transaction, committed meanwhile) meets a
            # series of the other environment and the whole sale unwinds as `environment_changed`.
            pinned_environment = current

    now = timezone.now()
    seller = priced['seller']
    discount = priced['discount']

    from . import pos_custom_lines
    from .company_settings import build_identity_snapshot

    order = Order(
        company=company,
        fulfillment_branch=branch,
        company_snapshot=build_identity_snapshot(company, branch),
        sales_channel=SalesChannel.POS,
        payment_method=payment_method,
        receipt_type=receipt_type if receipt_type in Order.ReceiptType.values else '',
        sold_by=seller if getattr(seller, 'is_authenticated', False) else None,
        seller_name_snapshot=seller_display_name(seller),
        pos_idempotency_key=idempotency_key,
        pos_request_fingerprint=fingerprint,
        total=priced['total'],
        discount_amount=priced['discount_amount'],
        coupon_code=discount['coupon_code'],
        # Se congela EL MISMO desglose que vio el operador en pantalla, no uno
        # equivalente recalculado aquí.
        **tax_snapshot_fields(priced['tax']),
        discount_source=discount['source'],
        discount_reason=discount['reason'],
        discount_authorized_by=(
            actor if discount['source'] == DiscountSource.MANUAL else None
        ),
        amount_received=priced['amount_received'],
        change_amount=priced['change_amount'],
        payment_reference=payment_reference,
        external_reference=external_reference,
        sale_notes=sale_notes,
        status=Order.Status.PAID,
        paid=True,
        paid_at=now,
        # DELIVERED, because the customer is holding the goods. Leaving a
        # counter sale "pending fulfilment" would fill the dispatch queue with
        # work that was finished before the screen refreshed. DC3: unless a
        # line is on order — those goods are not here yet.
        # POS-CUSTOM-01: nor when a physical good was typed — nobody has recorded handing it over.
        fulfillment_status=(Order.FulfillmentStatus.PENDING
                            if priced['offers'] or pos_custom_lines.holds_delivery(priced['custom_lines'])
                            else Order.FulfillmentStatus.DELIVERED),
        accepted_terms=True,
        accepted_warranty_policy=True,
    )
    _customer_snapshot(order, priced['customer'])

    try:
        # NESTED ATOMIC = SAVEPOINT. An IntegrityError marks the whole
        # transaction for rollback, so catching it and then querying inside the
        # SAME atomic block raises TransactionManagementError instead of
        # answering. Wrapping just this INSERT keeps the outer transaction
        # usable and makes the read below a real read.
        with transaction.atomic():
            order.save()
    except IntegrityError:
        existing = _existing_for_key(company, idempotency_key)
        if existing is None:
            # The collision was NOT this constraint. Some other invariant was
            # violated and swallowing it here would turn a real defect into a
            # confusing "sale not created" with no explanation anywhere.
            raise
        if existing.pos_request_fingerprint != fingerprint:
            raise PosIdempotencyConflict(existing)
        return existing, False

    from . import supply_services

    over_stock = priced['over_stock']
    # ORDERITEM-SNAPSHOT-01 — what each line sells, frozen with it.
    from . import order_line_snapshot

    snapshots = order_line_snapshot.fields_for_lines(
        [(product, unit) for (product, _quantity, _price), unit in zip(priced['lines'], priced['line_units'])])
    written = OrderItem.objects.bulk_create([
        OrderItem(order=order, product=product, quantity=quantity, price=unit_price,
                  # INV-COM-01C — a device priced on its own is its own line: the device, at its price.
                  **({'stock_unit': unit} if unit is not None else {}),
                  **snapshot,
                  # DC3 — origin, offer, lead time and agreed cost, frozen with the sale.
                  **(supply_services.line_snapshot(priced['offers'][product.pk])
                     if product.pk in priced['offers'] else {}),
                  # Owner, 2026-10-15 — the supplier chosen over the shelf, and why.
                  **({'supply_chosen_over_stock': True,
                      'supply_choice_reason': over_stock[product.pk]['reason']}
                     if product.pk in over_stock else {}))
        for (product, quantity, unit_price), unit, snapshot in zip(priced['lines'], priced['line_units'], snapshots)
    ])
    # POS-CUSTOM-01 — the typed lines, after the catalogue's (the receipt declares lines in `pk` order).
    if priced['custom_lines']:
        try:
            custom_items = pos_custom_lines.order_items(order, priced['custom_lines'])
        except pos_custom_lines.CustomLineError as exc:
            raise PosValidationError(str(exc)) from None
        OrderItem.objects.bulk_create(custom_items)
        AdminAuditLog.log(
            actor=actor, company=company, request=request, action='pos_custom_lines_sold',
            target_type='order', target_id=order.pk,
            metadata={'order_id': order.pk, **pos_custom_lines.audit_metadata(priced['custom_lines'], branch=branch)},
        )
    for item in written:
        if item.product_id in over_stock:
            supply_services.over_stock_audit(
                action='pos_on_order_over_stock', order=order, line=item, actor=actor, request=request,
                own=over_stock[item.product_id]['own_stock'], reason=over_stock[item.product_id]['reason'])

    # THE PROMOTION SNAPSHOT, before any document that has to read it.
    #
    # ERP-FISCAL-6: a boleta or factura declares a promotion's discount line by
    # line from `AppliedPromotion`, and the receipt is prepared inside this same
    # transaction, a few lines below. Written after the receipt — where it used
    # to be — the snapshot did not exist yet when the fiscal generator looked
    # for it, and every promoted basket with a fiscal receipt failed with «no
    # conserva ninguna promoción aplicada». It still sits inside the one
    # transaction with the lines, the stock and the commission, so a failure
    # anywhere unwinds all of them together.
    if priced['promotions']['discount'] > 0:
        from . import promotion_services

        promotion_services.freeze(order, priced['promotions'])

    # Local document preparation is atomic with the sale. No signing, network
    # or claim of SUNAT acceptance happens here. Unsupported fiscal baskets
    # unwind the sale AND the number through the existing fiscal validator.
    if receipt_type == 'sales_note':
        from .sales_note_services import get_or_create_sales_note, SalesNoteError
        from .sequences import SequenceError
        try:
            document, _ = get_or_create_sales_note(order, actor=actor)
        except (SalesNoteError, SequenceError) as exc:
            raise PosValidationError(str(exc)) from exc
    elif receipt_type is not None:
        from .fiscal_services import (
            FiscalEnvironmentChanged, FiscalEnvironmentUnavailable, FiscalError, FiscalIssuingStopped,
            get_or_create_fiscal_document,
        )
        try:
            document, _ = get_or_create_fiscal_document(order, expected_environment=pinned_environment,
                                                        had_console=had_console)
        except FiscalEnvironmentChanged as exc:
            raise PosEnvironmentChanged(exc.expected, exc.current) from None
        except FiscalEnvironmentUnavailable as exc:
            raise PosEnvironmentUnavailable(str(exc)) from None
        except FiscalIssuingStopped as exc:
            raise PosIssuingStopped(str(exc), code=exc.code) from None
        except FiscalError as exc:
            raise PosValidationError(str(exc)) from exc

    if receipt_type is not None:
        AdminAuditLog.log(
            actor=actor, company=company, request=request,
            action=('sales_note_created' if receipt_type == 'sales_note'
                    else 'fiscal_document_created'),
            target_type='sales_note' if receipt_type == 'sales_note' else 'fiscal_document',
            target_id=document.pk,
            metadata={'order_id': order.pk, 'origin': 'pos'},
        )

    # STRICT: raises InsufficientStockError, which unwinds this whole
    # transaction. Nothing was captured, so nothing needs repairing.
    #
    # SERIAL-PICK-01: the devices that leave are the ones this sale named.
    # INV-COM-01C: the devices priced on their own leave through their own lines (`OrderItem.stock_unit`); `identified`
    # is for the products that keep one merged line.
    by_unit_products = {item.product_id for item in written if item.stock_unit_id}
    identified = {
        entry['product']: [unit['id'] for unit in entry['units']]
        for entry in normalized_items if entry.get('units') and entry['product'] not in by_unit_products
    }
    try:
        inventory_services.record_sale_stock_movements(
            order, actor=actor, strict=True, identified=identified,
        )
    except inventory_services.InvalidMovementError as exc:
        # A device that is not on this shelf any more (sold a moment ago at
        # another till, moved, set aside): the sale is refused whole.
        raise PosValidationError(str(exc)) from None
    methods = {unit['id']: unit['method'] for entry in normalized_items for unit in entry.get('units') or []}
    if methods:
        from . import unit_identification
        from .models import StockUnit

        for unit in StockUnit.objects.filter(pk__in=list(methods), order=order).select_related('product'):
            # A till sale is handed over as it is charged: the device has left.
            unit_identification.record(order=order, unit=unit, method=methods[unit.pk], actor=actor, left=True)

    # THE COMMISSION IS WRITTEN ONLY WHEN THERE IS SOMETHING TO OWE.
    #
    # A seller on 0% produces no row. The ledger lists obligations, and "nothing
    # is owed" is not one — a table of zeros would have to be filtered out of
    # every report that reads it.
    commission = priced['commission']
    if commission['amount'] > 0:
        SalesCommission.objects.create(
            company=company,
            order=order,
            seller=seller if getattr(seller, 'is_authenticated', False) else None,
            seller_name_snapshot=order.seller_name_snapshot,
            rate_percent=commission['rate'],
            base_amount=commission['base'],
            amount=commission['amount'],
            status=SalesCommission.STATUS_ACCRUED,
        )

    AdminAuditLog.log(
        actor=actor,
        action='pos_sale_completed',
        target_type='order',
        target_id=order.pk,
        metadata={
            'company_id': company.pk,
            'branch_id': branch.pk,
            'order_id': order.pk,
            'payment_method': payment_method,
            'lines': len(priced['lines']) + len(priced['custom_lines']),
            'units': sum(q for _p, q, _u in priced['lines']),
            'custom_lines': len(priced['custom_lines']),
            'subtotal': str(priced['subtotal']),
            'discount': str(priced['discount_amount']),
            'discount_source': discount['source'],
            'promotions': [
                a['promotion'].pk for a in priced['promotions']['applied']
            ],
            'total': str(priced['total']),
            'customer_id': priced['customer'].pk if priced['customer'] else None,
            # WHO RANG IT UP versus WHO IS CREDITED. Recording both is the point
            # of separating them at all.
            'seller_id': seller.pk if seller else None,
            'reassigned_seller': bool(seller and seller.pk != getattr(actor, 'pk', None)),
            'commission': str(commission['amount']),
        },
        request=request,
        company=company,
    )

    if discount['source'] == DiscountSource.MANUAL:
        # A separate entry, because a hand-typed discount is a decision somebody
        # made and an auditor looks for it by name.
        AdminAuditLog.log(
            actor=actor,
            action='pos_manual_discount_applied',
            target_type='order',
            target_id=order.pk,
            metadata={
                'company_id': company.pk,
                'order_id': order.pk,
                'subtotal': str(priced['subtotal']),
                'discount': str(priced['discount_amount']),
                # The reason is operator-written text about the sale, not about
                # the customer, so it is safe to keep next to the decision.
                'reason': discount['reason'][:MAX_REASON],
            },
            request=request,
            company=company,
        )

    return order, True
