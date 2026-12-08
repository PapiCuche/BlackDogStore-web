"""
INV-OPS-01 — «Recibir mercadería»: one confirmed operation receives several lines.

    THIS MODULE WRITES NOTHING OF ITS OWN.

A receipt is a branch, an optional supplier, a document reference, notes and 1–50 lines. A line is a
QUANTITY of an existing non-serialized product, or INDIVIDUAL UNITS of an existing serialized one. It
composes, in ONE transaction, the services every other screen already calls:

    devices       stock_unit_services.receive_units               (PURCHASE_ENTRY, IMEI / serial / duplicates)
    quantities    inventory_services.apply_manual_stock_movement  (PURCHASE_ENTRY, with the unit cost)
    labels        label_batches.create_for_movement               (LABEL-A: a batch per labelling movement)

so stock only ever enters through `inventory_services.create_stock_movement`, a device only through
`receive_units`, and a unit row is cleaned by `stock_unit_services.clean_unit` — the very rules of
«Registrar equipos». Creating a product or a variant is NOT part of this: a line that names an unknown
product is refused.

INV-COM-01A — THE COMMERCIAL FILE OF A USED DEVICE. A unit of a USED-line product may carry its own
`sale_price` (what the web asks for THAT device) and `public_notes` (what the buyer reads); both are the
fields `Registrar equipos` and the unit import already accept, now accepted here too. Three amounts are
never confused: the COST (`costs.view`), this PRICE (`products.manage`: the catalogue's decision, not the
stockroom's) and, one day, a trade-in valuation. A new-line unit or a quantity line carries no price of its
own: they sell at the product's `price`, which a receipt never changes. Whoever cannot set prices still
receives the stock: the unit simply waits, without a price, until somebody with authority sets it.

THE ORDER OF A CONFIRMATION (the view decides authority first):

    1. `normalise`   the body, with no database: types, bounds, ASCII ids and amounts. 400.
    2. lock + trail  one advisory lock per (company, author, key); the same key again replays or is 409.
    3. `resolve`     branch, supplier and products of THE CALLER'S company. A foreign id is 404.
    4. `check`       every line, by the same function the preview answers with. Any error → nothing written.
    5. `confirm`     the writes, in product order (two receipts over the same shelves queue, never deadlock),
                     the label batches (a savepoint each: a failure marks `label_error`, never undoes stock),
                     and the trail — an audit line with the key, a fingerprint of the normalised body and a
                     RECORD of ids and counts. Never a serial, an IMEI or an amount.

`present` turns a record into the answer, for the first call and for every replay alike.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from collections import Counter
from decimal import Decimal

from django.db import connection

from . import cost_services, inventory_services, label_batches, product_publication, unit_media
from . import stock_unit_services as units_service
from .inventory_services import InventoryError
from .models import AdminAuditLog, BranchStock, Product, ProductBarcode, StockMovement, Supplier
from .tenancy import company_fulfillment_branch

logger = logging.getLogger(__name__)

KIND_QUANTITY = 'quantity'
KIND_UNITS = 'units'
KINDS = (KIND_QUANTITY, KIND_UNITS)

MAX_LINES = 50
MAX_QUANTITY = 100_000
MAX_DOCUMENT = 60
MAX_NOTES = 300
MAX_KEY = 64
#: Primary keys are 32-bit: anything above cannot name a row, and some drivers raise instead of answering «none».
MAX_ID = 2_147_483_647
MAX_DEVICES = units_service.MAX_BATCH

#: INV-INTAKE-GUARD-01 — the codes a line's verdict carries in `codes`, besides its sentences.
USED_REQUIRES_UNITS = inventory_services.USED_REQUIRES_UNITS  # error: a used variant enters device by device
QUANTITY_LOCKS_TRACKING = 'quantity_locks_tracking'           # warning: by quantity, it can never be per device
CONDITION_LINE_MISMATCH = units_service.CONDITION_LINE_MISMATCH  # error: a device against its variant's line

AUDIT_ACTION = 'inventory_receipt_confirmed'
AUDIT_TARGET = 'inventory_receipt'

COSTS_REQUIRED = cost_services.COSTS_REQUIRED      # COST-WRITE-AUTHORITY: one sentence for every door
PRICES_REQUIRED = ('Necesitas el permiso para gestionar productos para indicar el precio de venta de un equipo. '
                   'Recíbelo sin precio: quedará pendiente de completar.')
MAX_PUBLIC_NOTES = 500
_COST = re.compile(r'[0-9]{1,8}(\.[0-9]{1,2})?')
_DIGITS = re.compile(r'[0-9]{1,10}')


class ReceiptError(Exception):
    """Nothing was written. Views render it as `body()` with `status`."""

    def __init__(self, detail: str, *, status: int = 400, code: str = 'invalid', field: str = '', line=None):
        super().__init__(detail)
        self.detail, self.status, self.code, self.field, self.line = detail, status, code, field, line

    def body(self) -> dict:
        body = {'detail': self.detail, 'code': self.code}
        if self.field:
            body['field'] = self.field
        if self.line is not None:
            body['line'] = self.line
        return body


class ReceiptInvalid(ReceiptError):
    """The body is well formed but at least one line cannot be received: `payload` is the preview's answer."""

    def __init__(self, payload: dict):
        super().__init__('Hay líneas que no se pueden recibir. No se recibió nada.', code='invalid_lines')
        self.payload = payload

    def body(self) -> dict:
        return {'detail': self.detail, 'code': self.code, **self.payload, 'ok': False}


# ---------------------------------------------------------------------------
# 1. The body, with no database
# ---------------------------------------------------------------------------

def _text(value, field: str, *, limit: int, ascii_only: bool = False) -> str:
    """A string, whitespace collapsed. None is empty; anything else than text is refused, never coerced."""
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ReceiptError('Dato no válido.', field=field)
    try:
        value.encode('utf-8')  # a lone surrogate would blow up at the database, after the 200
    except UnicodeEncodeError:
        raise ReceiptError('Dato no válido.', field=field) from None
    text = ' '.join(value.split())
    if any(unicodedata.category(char) in ('Cc', 'Cs') for char in text) or (ascii_only and not text.isascii()):
        raise ReceiptError('Dato no válido.', field=field)
    if len(text) > limit:
        raise ReceiptError(f'Admite hasta {limit} caracteres.', field=field)
    return text


def _id(value, field: str, *, required: bool = False):
    """A primary key: a positive JSON integer, or the ASCII digits of one. Nothing else."""
    if value is None or value == '':
        if required:
            raise ReceiptError('Identificador no válido.', field=field)
        return None
    if isinstance(value, bool):
        raise ReceiptError('Identificador no válido.', field=field)
    if isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        value = int(value.strip())
    if not isinstance(value, int) or not 1 <= value <= MAX_ID:
        raise ReceiptError('Identificador no válido.', field=field)
    return value


def _cost(value, field: str, *, may_view_costs: bool):
    """An amount as ASCII digits with at most two decimals, or None. Refused without `costs.view`."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not may_view_costs:
        raise ReceiptError(COSTS_REQUIRED, status=403, code=cost_services.COSTS_FORBIDDEN, field=field)
    if isinstance(value, bool) or isinstance(value, float) or not isinstance(value, (int, str)):
        raise ReceiptError('El costo no es un importe válido.', field=field)
    text = str(value).strip()
    if not _COST.fullmatch(text):
        raise ReceiptError('El costo no es un importe válido (hasta 2 decimales).', field=field)
    return str(Decimal(text).quantize(Decimal('0.01')))


def _price(value, field: str, *, may_set_prices: bool):
    """The price of ONE device as ASCII digits with at most two decimals, or None. Greater than zero, and refused
    without the authority over prices (the same reading the unit's own PATCH applies)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not may_set_prices:
        raise ReceiptError(PRICES_REQUIRED, status=403, code=cost_services.PRICES_FORBIDDEN, field=field)
    if isinstance(value, bool) or isinstance(value, float) or not isinstance(value, (int, str)):
        raise ReceiptError('El precio de venta no es un importe válido.', field=field)
    text = str(value).strip()
    if not _COST.fullmatch(text):
        raise ReceiptError('El precio de venta no es un importe válido (hasta 2 decimales).', field=field)
    amount = Decimal(text).quantize(Decimal('0.01'))
    if amount <= 0:
        raise ReceiptError('El precio de venta debe ser mayor que cero.', field=field)
    return str(amount)


def _alias(raw: dict, names, field: str, read):
    """
    The value of one field that may be spelled in several ways (`serial` / `serial_number`, `unit_cost` /
    `cost`). Empty spellings do not count; two spellings that disagree are refused, naming the field.
    """
    found = []
    for name in names:
        value = read(raw.get(name), field)
        if value not in (None, ''):
            found.append(value)
    if len(set(found)) > 1:
        raise ReceiptError('Indicaste dos valores distintos para el mismo dato: envía sólo uno.', field=field)
    return found[0] if found else ''


def _unit(raw, where: str, *, may_view_costs: bool, may_set_prices: bool = False) -> dict:
    if not isinstance(raw, dict):
        raise ReceiptError('Datos del equipo no válidos.', field=where)
    row = {}
    for key, names, limit in (('serial_number', ('serial', 'serial_number'), 80), ('imei', ('imei',), 40),
                              ('imei2', ('imei2',), 40)):
        text = _alias(raw, names, f'{where}.{names[0]}',
                      lambda value, field, limit=limit: _text(value, field, limit=limit, ascii_only=True))
        if text:
            row[key] = text
    condition = _text(raw.get('condition'), f'{where}.condition', limit=20)
    if condition:
        row['condition'] = condition
    # INV-LOAD-01 — the device's notes hold `MAX_NOTES` characters: more is refused here, never cut further on.
    notes = _text(raw.get('notes'), f'{where}.notes', limit=units_service.MAX_NOTES)
    if notes:
        row['notes'] = notes

    battery = raw.get('battery_health')
    if battery is not None:
        if isinstance(battery, bool) or not isinstance(battery, (int, str)):
            raise ReceiptError('La batería se indica en % (0 a 100).', field=f'{where}.battery_health')
        battery = _text(str(battery), f'{where}.battery_health', limit=10, ascii_only=True)
        if battery:
            row['battery_health'] = battery

    grade = raw.get('cosmetic_grade')
    if grade is not None:
        if isinstance(grade, bool) or not isinstance(grade, (int, str)):
            raise ReceiptError('Estado estético no válido.', field=f'{where}.cosmetic_grade')
        grade = _text(str(grade) if isinstance(grade, int) else grade, f'{where}.cosmetic_grade',
                      limit=40, ascii_only=True)
        if grade.isdigit() and int(grade) > MAX_ID:
            raise ReceiptError('Estado estético no válido.', field=f'{where}.cosmetic_grade')
        if grade:
            row['cosmetic_grade'] = grade

    cost = _alias(raw, ('unit_cost', 'cost'), f'{where}.unit_cost',
                  lambda value, field: _cost(value, field, may_view_costs=may_view_costs))
    if cost:
        row['cost'] = cost

    price = _price(raw.get('sale_price'), f'{where}.sale_price', may_set_prices=may_set_prices)
    if price:
        row['sale_price'] = price
    public_notes = _text(raw.get('public_notes'), f'{where}.public_notes', limit=MAX_PUBLIC_NOTES)
    if public_notes:
        row['public_notes'] = public_notes
    row.update(_used_details(raw, where, may_set_prices=may_set_prices))
    return row


_USED_TEXT_LIMITS = {'defects': units_service.MAX_DEFECTS, 'accessories': units_service.MAX_ACCESSORIES,
                     'repairs_detail': units_service.MAX_REPAIRS_DETAIL}


def _used_details(raw: dict, where: str, *, may_set_prices: bool) -> dict:
    """
    USED-INTAKE-01 — what the shop states about ONE used device beyond battery and grade: its functional state,
    defects, accessories, own warranty and the inspection part by part (screen, Face ID / Touch ID, cameras, repairs).
    Each is cleaned by the very cleaner of the device sheet (`stock_unit_services`) into its canonical value, so two
    bodies that say the same thing in other words («Funciona» / «works») have one fingerprint; an empty one is not
    stated and is left out (a body of the release before reads exactly as it did). The warranty is a promise to the
    buyer: the price's authority (403 `prices_forbidden`, like `sale_price`). Whether the device's line takes them is
    the check's (`_check_unit`): a new device refuses them there, naming the device.
    """
    out = {}
    for name in units_service.USED_ONLY_FIELDS:
        value = raw.get(name)
        field = f'{where}.{name}'
        if isinstance(value, str) and name != 'warranty_days':
            # Control characters and lone surrogates are refused here, as in every text of the body.
            value = _text(value, field, limit=_USED_TEXT_LIMITS.get(name, 60))
        try:
            cleaned = units_service._USED_CLEANERS[name](value)
        except InventoryError as exc:
            raise ReceiptError(str(exc), field=field) from None
        if cleaned in (None, ''):
            continue
        if name == 'warranty_days' and not may_set_prices:
            raise ReceiptError(units_service.WARRANTY_FORBIDDEN, status=403, code=cost_services.PRICES_FORBIDDEN,
                               field=field)
        out[name] = cleaned
    return out


#: INV-OPENING-01 — what the entry IS in the Kardex. A purchase from a supplier (the default, as before) or the stock
#: the shop already had when it started here. Other authorised entries keep their own door (Movimientos).
#: STOCK-EXISTING-01 — `existing`: stock the shop already had, entered on a shelf whose opening is closed (it has a
#: sale, a purchase, a transfer…). A PURCHASE_ENTRY marked `existing_stock` (`existing_stock_metadata`), allowed
#: whatever the shelf's history, with a purchase's authority; the Kardex reads «Ingreso de inventario existente».
#: The same three kinds on the three doors that ask: this module, «Registrar equipos» and the device file.
ENTRY_PURCHASE = 'purchase'
ENTRY_OPENING = 'opening'
ENTRY_EXISTING = 'existing'
ENTRY_KINDS = (ENTRY_PURCHASE, ENTRY_OPENING, ENTRY_EXISTING)
ENTRY_KIND_REFUSAL = ('Indica si es una compra («purchase»), inventario inicial («opening») o inventario existente '
                      '(«existing»).')
OPENING_HAS_HISTORY = 'opening_has_history'


def _entry_kind(value) -> str:
    if value in (None, ''):
        return ENTRY_PURCHASE
    if value not in ENTRY_KINDS:
        raise ReceiptError(ENTRY_KIND_REFUSAL, field='entry_kind')
    return value


def movement_type_for(normalised: dict) -> str:
    return (StockMovement.INITIAL_STOCK if normalised.get('entry_kind') == ENTRY_OPENING
            else StockMovement.PURCHASE_ENTRY)


def existing_stock_metadata() -> dict:
    """STOCK-EXISTING-01 — the mark a PURCHASE_ENTRY of stock the shop already had carries in its metadata."""
    return {'entry_kind': StockMovement.EXISTING_STOCK}


def movement_metadata_for(entry_kind) -> dict | None:
    """What the entry's Kardex line carries besides its type: the mark of existing stock, or nothing."""
    return existing_stock_metadata() if entry_kind == ENTRY_EXISTING else None


def opening_problem(branch, product) -> str:
    """
    Why `product` cannot take an OPENING count in `branch`, or ''. Opening stock says nothing but the opening was on
    that shelf before: the same rule the stock import enforces (§31), widened by INV-LOAD-01 so a shop can load what
    it already had IN SEVERAL BATCHES (several files, or a receipt and then a file) without a fictitious purchase.

    A shelf whose Kardex holds ONLY opening lines (INITIAL_STOCK) still takes one more. Any other line — a sale, a
    purchase, a transfer, a correction, a write-off, a hold — closes the opening for good, except the annulment of an
    opening entry (INV-LOAD-02, `_closes_the_opening`). A shelf holding stock that no
    Kardex line explains (no line at all, or a quantity the last opening line does not account for) is not an opening.
    """
    lines = StockMovement.objects.filter(branch=branch, product=product)
    if _closes_the_opening(lines):
        # STOCK-EXISTING-01 review — the kind that fits is named, never a purchase that did not happen.
        return (f'«{product.name}» ya tiene movimientos en {branch.name}: no es inventario inicial. Regístralo como '
                '«Ingreso de inventario existente».')
    shelf = BranchStock.objects.filter(branch=branch, product=product).values_list('quantity', flat=True).first() or 0
    last = lines.order_by('-pk').values_list('stock_after', flat=True).first()
    if shelf > 0 and shelf != (last or 0):
        return (f'«{product.name}» ya tiene stock en {branch.name} sin un movimiento que lo explique: no se puede '
                'declarar como inventario inicial. Regístralo como «Ingreso de inventario existente» o corrige su '
                'stock.')
    return ''


def _closes_the_opening(lines) -> bool:
    """
    Whether the shelf's Kardex holds a line other than an opening one. INV-LOAD-02: the annulment of an OPENING entry
    («Anular ingreso», one device or a whole load) does not close it — the device never entered, and the corrected
    file is loaded as the opening it is. Any other line (a sale, a purchase, a transfer, another correction) does.
    """
    others = lines.exclude(movement_type=StockMovement.INITIAL_STOCK)
    if not others.exists():
        return False
    openings = set(lines.filter(movement_type=StockMovement.INITIAL_STOCK).values_list('pk', flat=True))
    for movement_type, reference_type, metadata in others.values_list(
            'movement_type', 'reference_type', 'metadata').iterator():
        voided = (metadata or {}).get('voids_movement_id') if isinstance(metadata, dict) else None
        if not (movement_type == StockMovement.CORRECTION_NEGATIVE and reference_type == 'stock_unit_void'
                and voided in openings):
            return True
    return False


def lock_shelves(shelves) -> None:
    """
    INV-LOAD-01 review — hold every `(branch, product)` shelf an OPENING is about to write, creating the rows that do not
    exist yet (a missing row cannot be locked), in the module-wide `(branch_id, product_id)` order. `opening_problem`
    is then asked under these locks: a sale, a hold or a write-off cannot commit between the check and the entry.
    """
    by_branch: dict = {}
    for branch, product in shelves:
        by_branch.setdefault(branch.pk, (branch, {}))[1][product.pk] = product
    for branch_id in sorted(by_branch):
        branch, products = by_branch[branch_id]
        inventory_services._locked_branch_stocks(branch, list(products.values()))


def normalise(body, *, may_view_costs: bool, may_set_prices: bool = False) -> dict:
    """The body as the rest of the module reads it, or a `ReceiptError`. Touches no database."""
    if not isinstance(body, dict) or hasattr(body, 'getlist'):
        raise ReceiptError('El cuerpo de la petición debe ser un objeto JSON.')
    lines = body.get('lines')
    if not isinstance(lines, list) or not lines:
        raise ReceiptError('Indica al menos una línea.', field='lines')
    if len(lines) > MAX_LINES:
        raise ReceiptError(f'Se reciben hasta {MAX_LINES} líneas por vez.', field='lines')

    normalised = {
        'branch': _id(body.get('branch'), 'branch'),
        'supplier': _id(body.get('supplier'), 'supplier'),
        'document_ref': _text(body.get('document_ref'), 'document_ref', limit=MAX_DOCUMENT),
        'notes': _text(body.get('notes'), 'notes', limit=MAX_NOTES),
        'entry_kind': _entry_kind(body.get('entry_kind')),
        'lines': [],
    }
    devices = 0
    for index, raw in enumerate(lines):
        where = f'lines[{index}]'
        if not isinstance(raw, dict):
            raise ReceiptError('Línea no válida.', field=where, line=index)
        kind = raw.get('kind')
        if kind not in KINDS:
            raise ReceiptError('El tipo de línea es «quantity» o «units».', field=f'{where}.kind', line=index)
        try:
            line = {'kind': kind, 'product': _id(raw.get('product'), f'{where}.product', required=True)}
            if kind == KIND_QUANTITY:
                quantity = raw.get('quantity')
                if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= MAX_QUANTITY:
                    raise ReceiptError(f'La cantidad es un número entero entre 1 y {MAX_QUANTITY}.',
                                       field=f'{where}.quantity')
                line['quantity'] = quantity
                line['unit_cost'] = _cost(raw.get('unit_cost'), f'{where}.unit_cost', may_view_costs=may_view_costs)
            else:
                rows = raw.get('units')
                if not isinstance(rows, list) or not rows:
                    raise ReceiptError('Indica al menos un equipo.', field=f'{where}.units')
                devices += len(rows)
                if len(rows) > MAX_DEVICES or devices > MAX_DEVICES:
                    raise ReceiptError(f'Se reciben hasta {MAX_DEVICES} equipos por vez.', field=f'{where}.units')
                line['units'] = [
                    _unit(row, f'{where}.units[{n}]', may_view_costs=may_view_costs, may_set_prices=may_set_prices)
                    for n, row in enumerate(rows)
                ]
        except ReceiptError as exc:
            exc.line = index
            raise
        normalised['lines'].append(line)
    return normalised


def fingerprint(normalised: dict) -> str:
    text = json.dumps(normalised, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(text.encode('ascii')).hexdigest()


# ---------------------------------------------------------------------------
# 3. The rows of THIS company
# ---------------------------------------------------------------------------

class Resolved:
    def __init__(self, branch, supplier, products):
        self.branch, self.supplier, self.products = branch, supplier, products


def resolve(company, normalised: dict, *, branch) -> Resolved:
    """
    The supplier and the products of `company`. `branch` was resolved by the view within the caller's grants.
    A row of another company answers exactly like one that does not exist.
    """
    supplier = None
    if normalised['supplier'] is not None:
        supplier = Supplier.objects.filter(company=company, pk=normalised['supplier']).first()
        if supplier is None:
            raise ReceiptError('Proveedor no encontrado.', status=404, code='not_found', field='supplier')
        if not supplier.is_active:
            raise ReceiptError('Ese proveedor está desactivado.', field='supplier')
    wanted = {line['product'] for line in normalised['lines']}
    products = {p.pk: p for p in Product.objects.filter(company=company, pk__in=wanted).select_related('product_model')}
    for index, line in enumerate(normalised['lines']):
        if line['product'] not in products:
            raise ReceiptError('Producto no encontrado.', status=404, code='not_found',
                               field=f'lines[{index}].product', line=index)
    return Resolved(branch, supplier, products)


# ---------------------------------------------------------------------------
# 4. One verdict per line (the preview's answer, and the gate of the confirmation)
# ---------------------------------------------------------------------------

def _codes(products) -> dict:
    return dict(
        ProductBarcode.objects.filter(product__in=list(products), is_primary=True, is_active=True)
        .values_list('product_id', 'code')
    )


def _product_payload(product, codes) -> dict:
    return {
        'id': product.pk, 'name': product.name, 'sku': codes.get(product.pk, ''),
        'is_serialized': product.is_serialized, 'price': str(product.price),
        'condition_line': product.condition_line,
    }


def may_start_units(product) -> bool:
    """
    INV-S5-01 — whether THIS reception may switch `product` to «por equipo» (owner's decision S5: counting by unit is a
    stock decision taken by the first receipt with `inventory.adjust`). Only while nothing of it is on any shelf and no
    device is live: the same condition `stock_unit_services.set_serialized` checks again, under the product's lock, when
    the receipt is confirmed.
    """
    return not product.is_serialized and not units_service.holds_stock(product)


def _imei_of(row) -> bool:
    return bool(str((row or {}).get('imei') or '').strip())


def _first_units(normalised) -> dict:
    """
    Per product received «by device» in this reception: whether its devices carry an IMEI (`with`, `without`) and
    which kinds of line name it. INV-S5-01: a product switched by this reception is switched ONCE, for all its lines.
    """
    out = {}
    for line in normalised['lines']:
        seen = out.setdefault(line['product'], {'kinds': set(), 'with': False, 'without': False})
        seen['kinds'].add(line['kind'])
        if line['kind'] == KIND_UNITS:
            for row in line['units']:
                seen['with' if _imei_of(row) else 'without'] = True
    return out


def _is_used(product) -> bool:
    return product.condition_line == Product.CONDITION_USED


def commercial(product, line: dict, *, require_image: bool, branch=None, dispatch=None) -> dict:
    """
    INV-COM-01A — where this line lands in the shop and what is still missing before it can be offered. READ ONLY and
    free of amounts the caller may not see: the product's own price is the catalogue's (public), a unit's price is
    never repeated here, only counted.

        placement   model_page  a used device is offered device by device on its model's page;
                    card        anything else has its own card (or none, if it is not published).
        state       published   the product is active and marked for the shop;
                    ready       hidden, with nothing missing to publish it (the operator has not published it);
                    pending     hidden, and something is missing (`problems`, or no device of a used line has
                                its own price). USED-UNIT-OWN-GATE-01: a device without a price waits by itself; with
                                one priced sibling the line is not held back.
    """
    used = _is_used(product)
    model = product.product_model if product.product_model_id else None
    problems = product_publication.publication_problems(product, require_image=require_image)
    if used and model is not None:
        # A used variant has no price of its own: each device does. The product-level price is not a problem for it.
        problems = [code for code in problems if code != 'no_price']
    units = line.get('units') or []
    priced = sum(1 for row in units if row.get('sale_price'))
    unpriced = len(units) - priced if used and line['kind'] == KIND_UNITS else 0
    published = bool(product.is_published_online and product.is_active)
    if published:
        state = 'published'
    else:
        state = 'pending' if problems or (unpriced and not priced) else 'ready'
    return {
        'placement': 'model_page' if used and model is not None else 'card',
        'state': state,
        'published': published,
        'problems': problems,
        'model': (None if model is None
                  else {'id': model.pk, 'name': model.name, 'published': model.is_published_online}),
        # The shop sells from ONE branch (the dispatch branch): stock received elsewhere is not offered online until
        # it is there. `has_dispatch_branch` False means the company has none, and the shop sells nothing.
        'has_dispatch_branch': dispatch is not None,
        'in_dispatch_branch': dispatch is not None and branch is not None and dispatch.pk == branch.pk,
        'units_priced': priced if used else 0,
        'units_unpriced': unpriced,
        'priced_by': 'unit' if used and model is not None else 'product',
    }


def _identifiers(rows) -> list[str]:
    """Every spelling of the serials and IMEIs of these rows that is long enough to be recognised in a text."""
    found = set()
    for row in rows:
        for key in ('serial_number', 'imei', 'imei2'):
            value = row.get(key)
            if value:
                found.update((value, re.sub(r'[\s.\-/]', '', value)))
    return sorted((v for v in found if len(v) >= 4), key=len, reverse=True)


def scrub(text: str, rows) -> str:
    """A service's refusal without the serials and IMEIs it repeats: the caller already knows them."""
    for value in _identifiers(rows):
        text = re.sub(f'«{re.escape(value)}»', 'ese valor', text, flags=re.I)
        text = re.sub(re.escape(value), 'ese valor', text, flags=re.I)
    return text


def _code(entry, code):
    if code not in entry['codes']:
        entry['codes'].append(code)


def _issue(entry, unit_index, field, text, kind, code='', return_url=''):
    message = f'Equipo {unit_index + 1}: {text}'
    entry['duplicates' if kind == 'duplicate' else 'errors'].append(message)
    issue = {'unit': unit_index, 'field': field or '', 'kind': kind, 'message': message}
    if code:
        issue['code'] = code
        _code(entry, code)
    if return_url:
        issue['return_url'] = return_url
    entry['unit_issues'].append(issue)


def check(company, resolved: Resolved, normalised: dict, *, actor=None) -> list[dict]:
    """
    A verdict for every line. Nothing is written: the cleaning is `stock_unit_services.clean_unit`, the
    conflicts are those `receive_units` will find again (and decide) under its lock. `actor` decides only how much a
    conflict may tell (INV-TEXT-REVIEW-01: «vendido» only for a device in a branch the caller reaches).
    """
    codes = _codes(resolved.products.values())
    copies = Counter(line['product'] for line in normalised['lines'])
    asks_image = product_publication.requires_image(company)
    dispatch = company_fulfillment_branch(company)
    seen_serials, seen_imeis, verdicts = set(), set(), []
    first_units = _first_units(normalised)

    for index, line in enumerate(normalised['lines']):
        product = resolved.products[line['product']]
        entry = {
            'index': index, 'kind': line['kind'], 'product': _product_payload(product, codes), 'status': 'ok',
            'errors': [], 'warnings': [], 'will_receive': 0, 'labels': 0, 'duplicates': [], 'unit_issues': [],
            'codes': [],
            'commercial': commercial(product, line, require_image=asks_image, branch=resolved.branch, dispatch=dispatch),
        }
        if copies[product.pk] > 1:
            entry['warnings'].append(f'«{product.name}» aparece en más de una línea: cada línea es un ingreso aparte.')
        if product.archived_at is not None:
            # VARIANT-SAFE-01: nothing is received into an archived variant.
            from .variant_lifecycle import archived_refusal

            entry['errors'].append(archived_refusal(product))
        elif not product.is_active:
            entry['errors'].append(f'«{product.name}» está desactivado: actívalo antes de recibirlo.')
        if normalised.get('entry_kind') == ENTRY_OPENING:
            # INV-OPENING-01 — `confirm` runs this again inside its transaction, so a shelf that got a history after
            # the preview still refuses.
            problem = opening_problem(resolved.branch, product)
            if problem:
                entry['errors'].append(problem)
                entry['codes'].append(OPENING_HAS_HISTORY)

        if not product.is_serialized and first_units[product.pk]['kinds'] == {KIND_QUANTITY, KIND_UNITS}:
            entry['errors'].append(
                f'«{product.name}» aparece por cantidad y por equipo en esta recepción: elige una sola forma.')
        if line['kind'] == KIND_QUANTITY:
            if product.is_serialized:
                entry['errors'].append(
                    f'«{product.name}» se controla por número de serie: recíbelo como equipos '
                    '(kind «units»), uno por uno.')
            elif _is_used(product):
                # INV-INTAKE-GUARD-01: a used device is sold one by one, with its own grade, battery and price —
                # which a quantity cannot carry. Refused, whatever its shelf holds (existing stock is not touched).
                _code(entry, USED_REQUIRES_UNITS)
                entry['errors'].append(
                    f'«{product.name}» es una variante seminueva: cada equipo entra por separado, con su estado, '
                    'batería y precio propio. Recíbelo por equipo («Contar por equipo»), no por cantidad.'
                    if may_start_units(product) else
                    f'«{product.name}» es una variante seminueva y ya tiene stock por cantidad: no se le suma más por '
                    'cantidad. Cada equipo seminuevo entra por separado, con su estado, batería y precio propio: deja '
                    'su stock en cero y recíbelo por equipo.')
            elif product.product_model_id and may_start_units(product):
                # INV-S5-01 / INV-INTAKE-GUARD-01: never silent — once on the shelf, it can no longer be counted by
                # device. Allowed (the person chose it), but coded so the screen cannot miss it.
                _code(entry, QUANTITY_LOCKS_TRACKING)
                entry['warnings'].append(
                    f'Atención: «{product.name}» es una variante de un modelo de equipo y entra por cantidad. Al '
                    'confirmar ya no se podrá pasar a control por equipo (serie o IMEI) mientras tenga stock. Si cada '
                    'equipo tiene serie o IMEI, recíbelo por equipo.')
            amount = line['quantity']
        else:
            starts_units = may_start_units(product)
            mix = first_units[product.pk]
            if starts_units and mix['with'] and mix['without']:
                # INV-S5-01 review: the switch decides `requires_imei` once for the product.
                entry['errors'].append(
                    f'«{product.name}» pasa a control por equipo en esta recepción: o todos sus equipos traen IMEI '
                    'o ninguno (como un Mac o un iPad Wi-Fi). Recíbelos en dos recepciones si de verdad son distintos.')
            if not product.is_serialized and not starts_units:
                entry['errors'].append(
                    f'«{product.name}» no se controla por número de serie y ya tiene existencias por cantidad. Para '
                    'contarlo por equipo, deja su stock en cero primero.'
                    if _is_used(product) else
                    f'«{product.name}» no se controla por número de serie y ya tiene existencias: recíbelo por '
                    'cantidad (kind «quantity»). Para contarlo por equipo, deja su stock en cero primero.')
            elif product.is_active:
                if starts_units:
                    entry['warnings'].append(
                        f'Este ingreso pasa «{product.name}» a control por equipo (serie o IMEI): desde ahora se '
                        'recibe y se vende equipo por equipo.')
                for n, row in enumerate(line['units']):
                    _check_unit(company, product, row, n, entry, seen_serials, seen_imeis, actor=actor)
            amount = len(line['units'])

        if entry['commercial']['units_unpriced']:
            count = entry['commercial']['units_unpriced']
            # STOCK-UX-WALK: the words agree with the count, and the till is named (it does not sell it either).
            verbs = ('se recibe, pero no se vende en caja ni se ofrece' if count == 1
                     else 'se reciben, pero no se venden en caja ni se ofrecen')
            # USED-UNIT-OWN-GATE-01: each device waits by itself — its priced siblings are not held back.
            entry['warnings'].append(
                f'{count} {"equipo" if count == 1 else "equipos"} sin precio propio: {verbs} en línea hasta que '
                'alguien con permiso fije el precio. Los demás equipos de la variante no esperan por '
                f'{"él" if count == 1 else "ellos"}.')
        if not entry['errors'] and not entry['duplicates']:
            entry['will_receive'], entry['labels'] = amount, amount
        else:
            entry['status'] = 'error'
        verdicts.append(entry)
    return verdicts


def _check_unit(company, product, row, n, entry, seen_serials, seen_imeis, *, actor=None):
    if not _is_used(product):
        # Only a used device is priced and described one by one; the others sell at the product's price.
        for key, text in (('sale_price', 'el precio propio sólo se indica en equipos seminuevos: los nuevos '
                                         'se venden al precio del producto, que una recepción no cambia.'),
                          ('public_notes', 'los detalles para el comprador sólo se indican en equipos seminuevos.'),
                          *((name, 'la garantía propia, el estado funcional, los defectos, los accesorios y la '
                                   'inspección por partes sólo se indican en equipos seminuevos.')
                            for name in units_service.USED_ONLY_FIELDS)):
            if key in row:
                _issue(entry, n, key, text, 'error')
                return
    try:
        # INV-INTAKE-GUARD-01: the cleaning also judges the device's state against its variant's line, exactly as
        # `receive_units` will when `confirm` writes it.
        cleaned = units_service.clean_unit(product, row)
    except InventoryError as exc:
        code = getattr(exc, 'code', None)
        _issue(entry, n, getattr(exc, 'field', None), scrub(str(exc), [row]), 'error',
               code=code if code == CONDITION_LINE_MISMATCH else '')
        return
    warning = units_service.condition_line_warning(product, condition=cleaned['condition'])
    if warning:
        entry['warnings'].append(f'Equipo {n + 1}: {warning}')
    serial_key = (product.pk, cleaned['serial_number'])
    imeis = [value for value in (cleaned['imei'], cleaned['imei2']) if value]
    # SERIAL-OPTIONAL-01 — devices without a serial are told apart by their IMEI, never by a shared «no serial».
    if cleaned['serial_number'] and serial_key in seen_serials:
        _issue(entry, n, 'serial_number', 'este número de serie está repetido en la misma recepción.', 'duplicate')
    if seen_imeis.intersection(imeis):
        _issue(entry, n, 'imei', 'este IMEI está repetido en la misma recepción.', 'duplicate')
    # SCAN-TO-STOCK-01 review H1 — one value is never a serial on one device and an IMEI on another (any product).
    if cleaned['serial_number'] and cleaned['serial_number'] in seen_imeis:
        _issue(entry, n, 'serial_number', 'esta serie es el IMEI de otro equipo de la misma recepción.', 'duplicate')
    if set(imeis) & {serial for _pk, serial in seen_serials}:
        _issue(entry, n, 'imei', 'este IMEI es la serie de otro equipo de la misma recepción.', 'duplicate')
    if cleaned['serial_number']:
        seen_serials.add(serial_key)
    seen_imeis.update(imeis)
    why, where = units_service.find_conflict(company, product, cleaned)
    if not where:
        # INV-SERIAL-01 — the same serial on ANOTHER product: a warning (never the serial itself in the answer).
        elsewhere = units_service.serial_elsewhere(company, product, cleaned['serial_number'])
        if elsewhere:
            entry['warnings'].append(
                f'Equipo {n + 1}: ese número de serie ya está registrado en «{elsewhere}». Si es el mismo equipo, '
                'no lo recibas otra vez.')
        elif cleaned['serial_number'] and any(serial == cleaned['serial_number'] and pk != product.pk
                                              for pk, serial in seen_serials):
            entry['warnings'].append(
                f'Equipo {n + 1}: ese número de serie aparece también en otro producto de esta recepción.')
    from . import scan_intake     # the scan door's classification; imported here, it imports the till's services

    standing = scan_intake.receipt_standing(company, product, cleaned, where, actor=actor) if where else None
    if standing is not None:
        # INV-TEXT-REVIEW-01: a device the company sold (or wrote off) is a return, not a reception — its own code
        # and words (SCAN-TO-STOCK-01's), and where a sold one goes back in. Never the identifier.
        _issue(entry, n, where, standing['detail'], 'duplicate', code=standing['code'],
               return_url=standing.get('return_url', ''))
    elif why in (units_service.SERIAL_IS_AN_IMEI, units_service.IMEI_IS_A_SERIAL):
        # Review R1: its own words (they carry no identifier).
        _issue(entry, n, where, why[0].lower() + why[1:], 'duplicate')
    elif where == 'serial_number':
        _issue(entry, n, where, 'ese número de serie ya está registrado para este producto.', 'duplicate')
    elif where:
        _issue(entry, n, where, 'ese IMEI ya está registrado en otro equipo de la empresa.', 'duplicate')


def totals(verdicts: list[dict]) -> dict:
    quantity = sum(v['will_receive'] for v in verdicts if v['kind'] == KIND_QUANTITY)
    devices = sum(v['will_receive'] for v in verdicts if v['kind'] == KIND_UNITS)
    return {'lines': len(verdicts), 'quantity_units': quantity, 'devices': devices,
            'labels': sum(v['labels'] for v in verdicts)}


def _named(row):
    return None if row is None else {'id': row.pk, 'name': row.name}


def preview(company, resolved: Resolved, normalised: dict, *, actor=None) -> dict:
    verdicts = check(company, resolved, normalised, actor=actor)
    return {
        'ok': all(v['status'] == 'ok' for v in verdicts),
        'branch': _named(resolved.branch), 'supplier': _named(resolved.supplier),
        'document_ref': normalised['document_ref'], 'entry_kind': normalised.get('entry_kind', ENTRY_PURCHASE),
        'totals': totals(verdicts), 'lines': verdicts,
    }


# ---------------------------------------------------------------------------
# 5. The writes
# ---------------------------------------------------------------------------

def reason_for(document_ref: str, supplier_name: str, notes: str, *, opening: bool = False,
               existing: bool = False) -> str:
    """The Kardex reason of every line: «Recepción [doc] · proveedor [name] · [notes]», cut to the field. An opening
    count (INV-OPENING-01) reads «Inventario inicial …» instead, and stock the shop already had (STOCK-EXISTING-01)
    «Inventario existente …»."""
    head = 'Inventario inicial' if opening else 'Inventario existente' if existing else 'Recepción'
    parts = [head + (f' {document_ref}' if document_ref else '')]
    if supplier_name:
        parts.append(f'proveedor {supplier_name}')
    if notes:
        parts.append(notes)
    text = ' · '.join(parts)
    if len(text) > units_service.MAX_REASON:
        text = text[:units_service.MAX_REASON - 1].rstrip() + '…'
    return text


def confirm(*, company, resolved: Resolved, normalised: dict, actor, request=None, key: str, stamp: str,
            may_set_warranty: bool = False):
    """
    Receive every line. ALL OF IT OR NONE: the caller runs this inside one transaction and an error leaves it.

    `may_set_warranty` (USED-INTAKE-01): whether the caller holds the price's authority, which a device's own
    warranty needs. `normalise` already refused a warranty without it; `receive_units` asks again (a door that
    forgets to say never stores one).

    Returns `(record, trail)` — the record is ids and counts, never an identifier or an amount.
    """
    # VARIANT-SAFE-01 review — every product of the receipt, first (Product → shelf, the order of every other door), and
    # its state read again under that lock: an archive or a deactivation committed since the preview refuses here.
    units_service.lock_products(resolved.products.values())
    for product in resolved.products.values():
        product.refresh_from_db(fields=['is_active', 'archived_at'])
    if normalised.get('entry_kind') == ENTRY_OPENING:
        # INV-LOAD-01 review — the shelves first, so the opening check below is decided under their locks.
        lock_shelves((resolved.branch, product) for product in resolved.products.values())
    verdicts = check(company, resolved, normalised, actor=actor)
    if not all(v['status'] == 'ok' for v in verdicts):
        raise ReceiptInvalid(preview(company, resolved, normalised, actor=actor))

    branch = resolved.branch
    reason = reason_for(normalised['document_ref'], resolved.supplier.name if resolved.supplier else '',
                        normalised['notes'], opening=normalised.get('entry_kind') == ENTRY_OPENING,
                        existing=normalised.get('entry_kind') == ENTRY_EXISTING)
    marks = movement_metadata_for(normalised.get('entry_kind'))
    lines = normalised['lines']
    written = {}
    first_units = _first_units(normalised)
    switched = {}                       # product id → the product after this reception switched it (INV-S5-01)
    # Shelves are locked in product order: two receipts that list them differently queue, never deadlock.
    for index in sorted(range(len(lines)), key=lambda i: (lines[i]['product'], i)):
        line, product = lines[index], resolved.products[lines[index]['product']]
        try:
            if line['kind'] == KIND_QUANTITY:
                movement = inventory_services.apply_manual_stock_movement(
                    branch=branch, product_id=product.pk, movement_type=movement_type_for(normalised),
                    quantity=line['quantity'], reason=reason, actor=actor, request=request,
                    unit_cost=line['unit_cost'], opening=normalised.get('entry_kind') == ENTRY_OPENING,
                    metadata=marks)
                batch = label_batches.create_for_movement(movement, actor=actor)
                received, count = line['quantity'], 0
            else:
                if product.pk in switched:
                    product = switched[product.pk]
                elif not product.is_serialized:
                    # INV-S5-01 — the first reception decides, ONCE per product: switched under the product's lock,
                    # which re-checks the shelf and transfers in transit (anything that arrived since the check refuses
                    # the whole receipt). Same transaction: a later failure leaves the product as it was.
                    product = switched[product.pk] = units_service.set_serialized(
                        product, serialized=True, requires_imei=first_units[product.pk]['with'],
                        actor=actor, request=request,
                        # SERIALIZATION-IMEI-GUARD-01 — a first switch only: it never turns «lleva IMEI» off.
                        may_change_requires_imei=False)
                created = units_service.receive_units(
                    branch=branch, product=product, units=line['units'], actor=actor, reason=reason,
                    request=request, movement_type=movement_type_for(normalised),
                    supplier=resolved.supplier,     # D-F-3 (PR F): each device keeps its supplier
                    metadata=marks, may_set_warranty=may_set_warranty)
                movement = created.movement
                batch = label_batches.create_for_movement(movement, units=created, actor=actor)
                received = count = len(created)
        except InventoryError as exc:
            # The race the check could not see (another person received the same device a moment ago).
            detail = str(exc)
            if line['kind'] == KIND_UNITS:
                detail = scrub(detail, line['units'])
                if getattr(exc, 'line', None):
                    detail = f'Equipo {exc.line}: {detail}'
            raise ReceiptError(detail, status=getattr(exc, 'status', None) or 400,
                               code=getattr(exc, 'code', None) or 'invalid', field=getattr(exc, 'field', None) or '',
                               line=index) from None
        written[index] = {
            'index': index, 'kind': line['kind'], 'product_id': product.pk, 'product_name': product.name,
            'received': received, 'units': count, 'movement_id': movement.pk,
            'units_unpriced': verdicts[index]['commercial']['units_unpriced'],
            'label_batch_id': batch.pk if batch else None,
            'label_error': batch is label_batches.FAILED,
        }

    record = {
        'branch_id': branch.pk, 'branch_name': branch.name,
        'supplier_id': resolved.supplier.pk if resolved.supplier else None,
        'supplier_name': resolved.supplier.name if resolved.supplier else '',
        'document_ref': normalised['document_ref'], 'totals': totals(verdicts),
        'entry_kind': normalised.get('entry_kind', ENTRY_PURCHASE),
        'lines': [written[i] for i in range(len(lines))],
    }
    trail = AdminAuditLog.log(
        actor=actor, action=AUDIT_ACTION, target_type=AUDIT_TARGET,
        target_id=record['lines'][0]['movement_id'],
        metadata={
            'idempotency_key': key, 'fingerprint': stamp, 'company_id': company.pk, 'branch_id': branch.pk,
            'supplier_id': record['supplier_id'], 'document_ref': record['document_ref'], 'record': record,
        },
        request=request, company=company,
    )
    return record, trail


# ---------------------------------------------------------------------------
# The answer, and the idempotency trail
# ---------------------------------------------------------------------------

def receipt_id(trail) -> str:
    return f'rcp-{trail.pk}'


def follow_up(company, record: dict) -> dict:
    """
    INV-RECEIVE-PRICE-03 — what each received line still needs before the shop can offer it, read NOW (also on a
    replay: a device priced or published since then is told as it is). Keyed by line index.

    Counts and codes only, never an amount, an identifier or a cost. READ ONLY: nothing here publishes, activates or
    prices anything — publishing stays a decision of its own, in «Publicación e-commerce».

        received / priced_by / units_priced / units_unpriced     the devices of THIS line and their own price
        units_without_battery|grade|photos                       what a used device's ficha still lacks
        storage_branch / dispatch_branch / in_dispatch_branch    where it is and where the web ships from
        state / problems / model / placement / requires_image    the publication, as the preview says it
        units_offered_online                                     devices of this line the web offers now (None: by quantity)
        online / blocked_reasons                                 offered or blocked, and why
    """
    from . import device_catalog, used_unit_services
    from .models import Branch, StockUnit
    from .stock_unit_services import has_usable_price

    lines = record.get('lines') or []
    products = {
        p.pk: p for p in Product.objects.filter(
            company=company, pk__in=[line['product_id'] for line in lines]).select_related('product_model')
    }
    movements = {
        m.pk: m for m in StockMovement.objects.filter(
            company=company, pk__in=[line['movement_id'] for line in lines if line.get('movement_id')])
    }
    unit_ids = {
        line['index']: list((movements.get(line.get('movement_id')).metadata or {}).get('unit_ids') or [])
        if movements.get(line.get('movement_id')) is not None else []
        for line in lines
    }
    devices = {
        u.pk: u for u in StockUnit.objects.filter(
            company=company, pk__in=[pk for ids in unit_ids.values() for pk in ids])
        # INV-UNIT-CORRECT-01: a voided device is no longer part of what this reception left to complete.
        .exclude(status=StockUnit.Status.VOIDED).prefetch_related(unit_media.photos_prefetch())
    }
    branch = Branch.objects.filter(company=company, pk=record.get('branch_id')).first()
    dispatch = company_fulfillment_branch(company)
    asks_image = product_publication.requires_image(company)

    out = {}
    for line in lines:
        product = products.get(line['product_id'])
        if product is None:
            continue
        used = _is_used(product)
        mine = [devices[pk] for pk in unit_ids[line['index']] if pk in devices]
        rows = [{'sale_price': u.sale_price} if has_usable_price(u.sale_price) else {} for u in mine]
        info = commercial(product, {'kind': line['kind'], 'units': rows}, require_image=asks_image,
                          branch=branch, dispatch=dispatch)
        model = product.product_model if product.product_model_id else None

        reasons = []
        if dispatch is None:
            reasons.append('no_dispatch_branch')
        elif not info['in_dispatch_branch']:
            reasons.append('not_in_dispatch_branch')
        if not info['published']:
            reasons.append('not_published')
        if model is not None and not model.is_published_online:
            reasons.append('model_hidden')
        offered = None
        if line['kind'] == KIND_UNITS:
            if used and info['units_unpriced'] and not info['units_priced']:
                reasons.append('unpriced')
            visible = info['published'] and (model is None or model.is_published_online)
            offered = (device_catalog.offered_units([product], dispatch).filter(pk__in=[u.pk for u in mine]).count()
                       if visible and dispatch is not None else 0)
            if used and not offered:
                # USED-READY-01 — what the devices of this line still lack, one by one: an inspection, their own
                # publication, a real photo. In this order, each code once.
                lacking = {code for u in mine if u.status == StockUnit.Status.AVAILABLE
                           for code in used_unit_services.web_problems(u)}
                reasons += list(dict.fromkeys(_USED_REASON[code] for code in _USED_REASON if code in lacking))
            if not offered and not reasons:
                reasons.append('not_available')        # sold or set aside since it was received
        out[line['index']] = {
            'received': line['received'],
            'priced_by': info['priced_by'],
            'units_priced': info['units_priced'],
            'units_unpriced': info['units_unpriced'],
            'units_without_battery': sum(1 for u in mine if u.battery_health is None) if used else 0,
            'units_without_grade': sum(1 for u in mine if u.cosmetic_grade_id is None) if used else 0,
            # UNIT-PHOTO-02 — without a REAL photo: none, or none confirmed as THIS device.
            'units_without_photos': sum(1 for u in mine if not unit_media.public_photos(u)) if used else 0,
            'storage_branch': None if branch is None else {'id': branch.pk, 'name': branch.name},
            'dispatch_branch': None if dispatch is None else {'id': dispatch.pk, 'name': dispatch.name},
            'in_dispatch_branch': info['in_dispatch_branch'],
            'state': info['state'],
            'problems': info['problems'],
            'model': info['model'],
            'placement': info['placement'],
            'requires_image': asks_image,
            'units_offered_online': offered,
            'online': 'blocked' if reasons else 'offered',
            'blocked_reasons': reasons,
        }
    return out


#: USED-READY-01 — a used device's own reason (`used_unit_services.web_problems`) -> the code of a receipt line.
_USED_REASON = {
    'not_inspected': 'pending_inspection',
    'inspection_rejected': 'inspection_rejected',
    'unit_not_published': 'units_unpublished',
    'no_photo': 'no_unit_photos',
    # UNIT-PHOTO-02 — photos nobody confirmed as THIS device are not real photos yet: the same line code.
    'photo_not_attested': 'no_unit_photos',
}


def present(company, record: dict, trail, *, replayed: bool = False) -> dict:
    ids = [line['label_batch_id'] for line in record['lines'] if line['label_batch_id']]
    try:
        found = {item['id']: item for item in label_batches.summaries(company, ids)} if ids else {}
    except Exception:  # noqa: BLE001 — the reception is committed: say the labels could not be read, never 500
        logger.exception('No se pudieron leer los lotes de etiquetas de la recepción.')
        found = {}
    try:
        follow = follow_up(company, record)
    except Exception:  # noqa: BLE001 — the reception is committed: the follow-up is advice, never a 500
        logger.exception('No se pudo leer el seguimiento comercial de la recepción.')
        follow = {}
    lines, batches = [], []
    for line in record['lines']:
        summary = None
        failed = line['label_error']
        if failed:
            summary = label_batches.failures(1)[0]
        elif line['label_batch_id']:
            summary = found.get(line['label_batch_id'])
            if summary is None:  # the batch could not be read back: say so, never invent it
                summary, failed = label_batches.failures(1)[0], True
        if summary is not None:
            batches.append(summary)
        lines.append({
            'index': line['index'], 'kind': line['kind'],
            'product': {'id': line['product_id'], 'name': line['product_name']},
            'received': line['received'], 'movement_id': line['movement_id'], 'units': line['units'],
            'units_unpriced': line.get('units_unpriced', 0),
            'follow_up': follow.get(line['index']),
            'label_batch': summary, 'label_error': failed,
        })
    answer = {
        'receipt_id': receipt_id(trail),
        'branch': {'id': record['branch_id'], 'name': record['branch_name']},
        'supplier': (None if record['supplier_id'] is None
                     else {'id': record['supplier_id'], 'name': record['supplier_name']}),
        'document_ref': record['document_ref'], 'entry_kind': record.get('entry_kind', ENTRY_PURCHASE),
        'totals': record['totals'], 'lines': lines,
        'label_batches': batches, 'label_error': any(line['label_error'] for line in lines),
    }
    if replayed:
        answer['replayed'] = True
    return answer


def previous(company, actor, key):
    """The receipt this author already confirmed with this key, or None."""
    return (
        AdminAuditLog.objects
        .filter(company=company, actor=actor, action=AUDIT_ACTION, metadata__idempotency_key=key)
        .order_by('-pk').first()
    )


def is_busy(error) -> bool:
    """Whether a database error is a deadlock or a serialization failure: the other receipt won, retry."""
    from .db_busy import is_busy as busy

    return busy(error)


def lock(company_id, actor_id, key) -> None:
    """Two requests with one key take turns: held until the surrounding transaction ends."""
    if connection.vendor != 'postgresql':
        return
    digest = hashlib.sha256(f'inventory-receipt|{company_id}|{actor_id}|{key}'.encode()).digest()[:8]
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [int.from_bytes(digest, 'big', signed=True)])
