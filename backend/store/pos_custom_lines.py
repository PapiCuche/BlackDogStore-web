"""
POS-CUSTOM-01 — what the till sells that the catalogue does not have (docs/adr-pos-custom-lines.md).

A custom line is typed by the cashier: a physical good or a service, its description, an integer quantity
and a unit price WITH IGV. It travels apart from the catalogue basket (`custom_lines`, never merged into
`items`), is priced by the same `calculate_pos_totals` as the rest of the sale, and is written as an
`OrderItem` pointing at its company's SYSTEM product of that kind — so every reader of `item.product` keeps a
real product, while the line's own columns say what was sold.

WHAT A CUSTOM LINE NEVER IS
---------------------------
Stock. No movement, no device, no supplier, no restock: `inventory_services` and `order_returns` read only
`catalog_lines`. A physical good sold this way is not handed over by the sale: the order waits for somebody
to record the delivery. And it is not a way round the catalogue: a description that IS an active product, or
that names a barcode or a device the company registered, is refused (`check_not_catalogue`).

Nothing in this module writes outside `create_pos_sale`'s transaction, and the preview writes nothing.
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

MAX_CUSTOM_LINES = 20
MIN_DESCRIPTION = 3
#: The receipt's own limit for a line's description (`fiscal_services`): refused here, never cut there.
MAX_DESCRIPTION = 250
MAX_NOTE = 300
MAX_REFERENCE = 100
MAX_UNIT_PRICE = Decimal('999999.99')
#: What the custom lines of ONE sale may add up to: far below what an order's columns hold, so a typo of zeros
#: is a message and never a database error.
MAX_CUSTOM_SUBTOTAL = Decimal('9999999.99')
CENT = Decimal('0.01')

GOOD = 'good'
SERVICE = 'service'
TAXED = 'taxed'

#: kind as the till says it → (line kind, the only SUNAT catalogue N.º 03 unit it may declare). D-CUS-4.
KINDS = {GOOD: ('custom_good', 'NIU'), SERVICE: ('custom_service', 'ZZ')}
AVAILABILITY = ('to_deliver', 'on_order')

#: POS-QUICK-ITEM-01 — the article's TYPE, as the till offers it, and the kind it is. Optional: a line without it is
#: what it was in POS-CUSTOM-01. Audited and fingerprinted, never stored on the line (no schema change, ADR §9).
CATEGORIES = {'accessory': GOOD, 'device': GOOD, 'spare_part': GOOD, 'other': GOOD, 'service': SERVICE}
#: A device sold without inventory says why (consignment, a third party's device…): its own control.
MIN_DEVICE_REASON = 10

_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
def xml_safe(text: str) -> bool:
    """
    Whether `text` can be written into the receipt's XML as it is.

    XML 1.0 admits #x9 #xA #xD, #x20–#xD7FF, #xE000–#xFFFD and #x10000–#x10FFFF; lxml refuses anything else
    when the document is BUILT, which is at signing — long after the number was spent. So it is refused when
    typed, with the same rule `fiscal.rules` applies when the document is prepared.
    """
    import unicodedata

    from .fiscal.rules import xml_text_problem

    if xml_text_problem(text) is not None:
        return False
    # Typed at the till, stricter still: no control (C0/C1), surrogate or unassigned code point.
    return not any(unicodedata.category(char) in ('Cc', 'Cs', 'Cn') for char in text)


_TOKENS = re.compile(r'[0-9A-Za-z]{6,}')


class CustomLineError(ValueError):
    """A custom line the till cannot sell. The message is for the cashier."""


def _text(value, label: str, limit: int) -> str:
    if value in (None, ''):
        return ''
    if not isinstance(value, str):
        raise CustomLineError(f'{label} no es un texto.')
    text = ' '.join(value.split())
    if _CONTROL.search(text) or not xml_safe(text):
        raise CustomLineError(f'{label} tiene caracteres no válidos.')
    if len(text) > limit:
        raise CustomLineError(f'{label} admite {limit} caracteres.')
    return text


def _quantity(value) -> int:
    from .pos_services import MAX_QUANTITY_PER_LINE

    if isinstance(value, bool) or not isinstance(value, int):
        raise CustomLineError('La cantidad de una línea personalizada es un número entero.')
    if value <= 0:
        raise CustomLineError('La cantidad debe ser mayor que cero.')
    if value > MAX_QUANTITY_PER_LINE:
        raise CustomLineError(f'Cantidad máxima por línea: {MAX_QUANTITY_PER_LINE}.')
    return value


def _price(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise CustomLineError('Indica el precio unitario con IGV.')
    try:
        price = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise CustomLineError('El precio unitario no es un importe válido.') from None
    if not price.is_finite() or price <= 0:
        raise CustomLineError('El precio unitario debe ser mayor que cero.')
    if price != price.quantize(CENT):
        raise CustomLineError('El precio unitario admite dos decimales.')
    if price > MAX_UNIT_PRICE:
        raise CustomLineError(f'El precio unitario no puede superar {MAX_UNIT_PRICE}.')
    return price.quantize(CENT)


def normalize_custom_lines(raw) -> list[dict]:
    """
    The custom lines as the till asked for them, checked and canonical, in the order typed. `[]` for none.

    Each one is `{kind, description, quantity, unit_price, unit_code, availability, note, reference}` with
    `unit_price` a two-decimal string: this is what is fingerprinted, priced and written. Nothing is merged —
    two lines that read alike are two things the cashier typed.
    """
    if raw in (None, ''):
        return []
    if not isinstance(raw, (list, tuple)):
        raise CustomLineError('Formato de líneas personalizadas inválido.')
    if len(raw) > MAX_CUSTOM_LINES:
        raise CustomLineError(f'Una venta admite {MAX_CUSTOM_LINES} líneas personalizadas como máximo.')
    lines = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise CustomLineError('Formato de línea personalizada inválido.')
        category = entry.get('category') or ''
        raw_kind = entry.get('kind') or ''
        if not isinstance(category, str) or not isinstance(raw_kind, str):
            raise CustomLineError('Formato de línea personalizada inválido.')
        if category and category not in CATEGORIES:
            raise CustomLineError('Elige el tipo de artículo: accesorio, equipo, repuesto, servicio u otro.')
        kind = raw_kind or CATEGORIES.get(category)
        if kind not in KINDS:
            raise CustomLineError('Indica si la línea es un producto o un servicio.')
        if category and CATEGORIES[category] != kind:
            raise CustomLineError('El tipo de artículo no corresponde: un servicio es un servicio y lo demás, un producto.')
        _line_kind, unit_code = KINDS[kind]
        if entry.get('unit_code') not in (None, '', unit_code):
            noun = 'un producto' if kind == GOOD else 'un servicio'
            raise CustomLineError(f'La unidad de {noun} personalizado es «{unit_code}».')
        # D-CUS-2: the receipt only knows how to declare a TAXED operation; anything else is refused here.
        if entry.get('tax_treatment') not in (None, '', TAXED):
            raise CustomLineError('Por ahora una línea personalizada sólo puede ser gravada con IGV.')
        description = _text(entry.get('description'), 'La descripción', MAX_DESCRIPTION)
        if len(description) < MIN_DESCRIPTION:
            raise CustomLineError(f'Escribe una descripción de al menos {MIN_DESCRIPTION} caracteres.')
        availability = entry.get('availability') or ''
        if kind == GOOD and availability not in AVAILABILITY:
            raise CustomLineError('Indica la entrega del producto: en tienda o bajo pedido.')
        if kind == SERVICE and availability:
            raise CustomLineError('Un servicio no lleva entrega de producto.')
        note = _text(entry.get('note'), 'La observación interna', MAX_NOTE)
        if category == 'device' and len(note) < MIN_DEVICE_REASON:
            raise CustomLineError(
                'Un equipo que no está en el inventario lleva el motivo en la observación (por ejemplo, equipo en '
                'consignación). Si es de la tienda, ingrésalo primero al inventario y véndelo desde el catálogo.')
        lines.append({
            'kind': kind,
            'category': category,
            'description': description,
            'quantity': _quantity(entry.get('quantity')),
            'unit_price': str(_price(entry.get('unit_price'))),
            'unit_code': unit_code,
            'availability': availability,
            'note': note,
            'reference': _text(entry.get('reference'), 'La referencia', MAX_REFERENCE),
        })
    if subtotal(lines) > MAX_CUSTOM_SUBTOTAL:
        raise CustomLineError(f'Las líneas personalizadas de una venta no pueden sumar más de {MAX_CUSTOM_SUBTOTAL}.')
    return lines


def line_total(line: dict) -> Decimal:
    return (Decimal(line['unit_price']) * line['quantity']).quantize(CENT, rounding=ROUND_HALF_UP)


def subtotal(lines) -> Decimal:
    return sum((line_total(line) for line in lines), Decimal('0.00'))


def fingerprint_part(lines) -> list[list]:
    """What a retry must repeat to be the same sale: everything the cashier typed."""
    return [[line['kind'], line['description'], line['quantity'], line['unit_price'], line['unit_code'],
             line['availability'], line['note'], line['reference'],
             # POS-QUICK-ITEM-01: only when given, so a line without a type hashes as in POS-CUSTOM-01.
             *([line['category']] if line.get('category') else [])] for line in lines]


def preview_rows(lines) -> list[dict]:
    """The lines as the screen shows them. The notes stay out: the preview is read aloud."""
    return [{'kind': line['kind'], 'category': line.get('category', ''), 'description': line['description'],
             'quantity': line['quantity'],
             'unit_price': line['unit_price'], 'unit_code': line['unit_code'],
             'availability': line['availability'], 'line_total': str(line_total(line))} for line in lines]


def check_not_catalogue(company, lines) -> None:
    """
    A custom line is not a way round the catalogue's stock.

    Refused: a description that IS an active product of the company (case and spacing aside), or that names
    one of its active barcodes. For a physical good also a registered device (IMEI or serial, in any status):
    a device with an identity is received into inventory and sold from there. A service may name the
    customer's device — repairing it is what is being sold. The message never repeats the identifier.

    Not infallible (a typo slips past): the capability is explicit and every sale is audited.
    """
    from django.db.models import Q

    from .models import Product, ProductBarcode, StockUnit

    for line in lines:
        description = line['description']
        if Product.objects.filter(company=company, is_active=True, system_role='',
                                  name__iexact=description).exists():
            raise CustomLineError(
                f'«{description}» está en el catálogo: véndelo desde el catálogo para que descuente su stock.')
        tokens = set(_TOKENS.findall(description))
        if not tokens:
            continue
        if ProductBarcode.objects.filter(company=company, is_active=True, code__in=tokens).exists():
            raise CustomLineError(
                'La descripción lleva el código de un producto del catálogo: véndelo desde el catálogo.')
        if line['kind'] != GOOD:
            continue
        upper = {token.upper() for token in tokens}
        identified = Q(imei__in=tokens) | Q(imei2__in=tokens) | Q(serial_number__in=tokens | upper)
        if StockUnit.objects.filter(company=company).filter(identified).exists():
            raise CustomLineError(
                'La descripción identifica un equipo registrado en el inventario: véndelo desde el catálogo '
                'con su IMEI o serie.')


SYSTEM_NAMES = {
    'custom_good': ('Producto personalizado', 'sistema-producto-personalizado'),
    'custom_service': ('Servicio personalizado', 'sistema-servicio-personalizado'),
}


def system_product(company, line_kind: str):
    """
    The company's system product of `line_kind`, created the first time it is needed.

    Inactive, archived and unpublished from birth, so no catalogue path (the shop, the till's lookup, an
    importer) ever offers it. Its name is generic; what a line sold is the line's own description.
    """
    from .models import Product

    existing = Product.objects.filter(company=company, system_role=line_kind).first()
    if existing is not None:
        return existing
    name, base = SYSTEM_NAMES[line_kind]
    # A catalogue product of the company may already use the slug: the system product takes the next free one,
    # never the catalogue's, and never fails the sale over a slug.
    for attempt in range(1, 21):
        slug = base if attempt == 1 else f'{base}-{attempt}'
        if Product.objects.filter(company=company, slug=slug).exists():
            continue
        try:
            with transaction.atomic():
                return Product.objects.create(
                    company=company, system_role=line_kind, name=name, slug=slug, price=Decimal('0.00'),
                    inventory=0, is_active=False, is_published_online=False, is_serialized=False,
                    archived_at=timezone.now(),
                    archive_reason='Producto de sistema: líneas personalizadas de caja. No se vende por catálogo.',
                )
        except IntegrityError:
            # Another till created it a moment ago (the unique system role) — or took this slug: look again.
            found = Product.objects.filter(company=company, system_role=line_kind).first()
            if found is not None:
                return found
    raise CustomLineError('No se pudo preparar la venta personalizada de esta empresa. Consulta a soporte.')


def order_items(order, lines) -> list:
    """The `OrderItem`s of these lines, unsaved. Their snapshot is what was typed, not the system product."""
    from .models import OrderItem

    items = []
    for line in lines:
        line_kind, _unit = KINDS[line['kind']]
        items.append(OrderItem(
            order=order, product=system_product(order.company, line_kind), quantity=line['quantity'],
            price=Decimal(line['unit_price']), line_kind=line_kind, unit_code=line['unit_code'],
            custom_availability=line['availability'], custom_note=line['note'],
            custom_reference=line['reference'], description_snapshot=line['description'],
            variant_snapshot={}, list_price_snapshot=None,
        ))
    return items


def holds_delivery(lines) -> bool:
    """A physical good typed at the till is never delivered by the sale itself."""
    return any(line['kind'] == GOOD for line in lines)


def audit_metadata(lines, *, branch) -> dict:
    """Counts and money only: a typed description may carry an IMEI or a customer's data."""
    kinds: dict[str, int] = {}
    for line in lines:
        line_kind, _unit = KINDS[line['kind']]
        kinds[line_kind] = kinds.get(line_kind, 0) + 1
    categories: dict[str, int] = {}
    for line in lines:
        if line.get('category'):
            categories[line['category']] = categories.get(line['category'], 0) + 1
    return {'branch_id': branch.pk, 'lines': len(lines), 'kinds': kinds, 'categories': categories,
            'on_order': sum(1 for line in lines if line['availability'] == 'on_order'),
            'amount': str(subtotal(lines))}
