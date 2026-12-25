"""
What a till is TOLD, shaped once for every surface that asks.

WHY THIS MODULE EXISTS
----------------------
`pos_services` already owns the decisions — what a basket costs, who may be
credited, whether the cash adds up. It was extracted long before this file, and
nothing here re-decides any of it.

What was NOT extracted was the SHAPING. Every response the Web till reads was
assembled inline in `pos_views`, which was fine while there was one caller and
became a liability the moment there were two: an internal v1 surface that built
its own payload would be one edit away from telling a phone a different total
than it tells a browser. Not because the arithmetic differed — the service
guarantees that — but because a key got renamed on one side and not the other.

So the shaping lives here, once, and both surfaces call it. A parity test can
then assert the two responses are EQUAL rather than merely similar, which is
the only version of that claim worth having.

PURE FUNCTIONS, NO REQUEST. Nothing here reads `request`, resolves a capability
or touches authority. Callers decide what the caller may do and pass the answers
in as plain booleans — the same way `pos_services.create_pos_sale` takes
`may_assign_seller` rather than working it out for itself. A payload builder
that could grant something would be a permission system nobody reviewed.
"""

from __future__ import annotations

from . import inventory_services, pos_services, supply_services
from .models import PaymentMethod


def product_payload(product, branch, *, barcode=None) -> dict:
    """
    One article, as a till needs to see it: what it is, what it costs, how many
    are on THIS shelf.

    `available` is read per branch on purpose. A national figure would tell a
    cashier they can sell something that is three cities away.

    USED-UNIT-OWN-GATE-01 — for a product charged device by device (a used one), `available` counts the devices the
    till may sell on THIS shelf: each with its own price and an approved inspection
    (`used_unit_services.till_sellable_units`). A device without a price is not counted and holds back nobody.
    """
    by_unit = pos_services.priced_by_unit(product)
    if by_unit:
        from .used_unit_services import till_sellable_units

        available = till_sellable_units(branch, product).count()
    else:
        available = inventory_services.branch_quantity(branch, product)
    primary = (
        barcode
        or product.barcodes.filter(is_active=True, is_primary=True).first()
        or product.barcodes.filter(is_active=True).first()
    )
    return {
        'id': product.pk,
        'name': product.name,
        'price': str(product.price),
        'available': available,
        'barcode': primary.code if primary else '',
        # SERIAL-PICK-01: a product sold device by device. The till asks for
        # the IMEI or serial of each one before it can charge.
        'is_serialized': product.is_serialized,
        'requires_imei': product.requires_imei,
        # DC3: «Bajo pedido» — its lead time and price — or null.
        'on_order': supply_services.on_order_payload(product),
        # INV-COM-01C: a used device is charged at ITS price, not at this product's `price`.
        'priced_by': 'unit' if by_unit else 'product',
    }


def context_payload(
    company, branches, *, default_branch, actor,
    can_manage_customers: bool, can_assign_seller: bool,
    can_apply_discount: bool, can_view_commissions: bool, sellers, receipt_options=None,
    can_order_over_stock: bool = False,
    can_sell_custom_lines: bool = False,
) -> dict:
    """
    What this till may do, before it opens.

    The branches are the ones the caller can ACTUALLY sell from, so no surface
    ever offers one the backend would then refuse. The capability answers are
    asked once, at open, rather than guessed per action: a control that appears
    and then 403s is worse than one that was never offered.

    `sellers` is passed in already filtered. A list of colleagues is staffing
    information, and somebody who cannot reassign a sale has no reason to hold
    one — so the caller decides whether to gather it at all.
    """
    return {
        'company': {'id': company.pk, 'name': company.name},
        'branches': [{'id': b.pk, 'name': b.name} for b in branches],
        'default_branch': default_branch,
        'receipt_options': receipt_options or [],
        'payment_methods': [
            {'value': v, 'label': l}
            for v, l in PaymentMethod.choices
            # The gateway method belongs to the online channel; a counter
            # cannot pick it.
            if v != PaymentMethod.ONLINE
        ],
        'can_manage_customers': can_manage_customers,
        'can_assign_seller': can_assign_seller,
        'can_apply_discount': can_apply_discount,
        'can_view_commissions': can_view_commissions,
        # Owner, 2026-10-15: may sell on order a line the shelf covers, with a reason.
        'can_order_over_stock': can_order_over_stock,
        # POS-CUSTOM-01: may add lines that are not in the catalogue.
        'can_sell_custom_lines': can_sell_custom_lines,
        'seller': {
            'id': actor.pk,
            'username': actor.get_username(),
            'name': pos_services.seller_display_name(actor),
        },
        'sellers': sellers,
    }


def default_branch_for(company, branches):
    """
    The branch a till should open on, or None to make it ask.

    The configured default, but ONLY if the caller may actually sell from it;
    otherwise the single branch they have, if there is exactly one. With several
    and no authorised default it returns None and the surface asks.

    IT NEVER PICKS ONE. Selling from the wrong shop moves real units off a real
    shelf, and "the first branch in the list" is not a decision anybody made.
    """
    configured = company.default_inventory_branch
    if configured is not None and any(b.pk == configured.pk for b in branches):
        return configured.pk
    if len(branches) == 1:
        return branches[0].pk
    return None


def _custom_rows(priced) -> list[dict]:
    from .pos_custom_lines import preview_rows

    return preview_rows(priced.get('custom_lines') or [])


def preview_payload(priced, *, may_see_commission: bool) -> dict:
    """
    What this basket costs, before anybody is charged.

    Built from `pos_services.build_pos_sale`, which runs the same resolution and
    the same arithmetic the sale will — so the number an operator reads aloud is
    the number the server will take.
    """
    seller = priced['seller']
    return {
        'subtotal': str(priced['subtotal']),
        'discount': str(priced['discount_amount']),
        'discount_source': priced['discount']['source'],
        'coupon_code': priced['discount']['coupon_code'],
        # What fired on its own, so a till can NAME it on screen rather than
        # showing an unexplained reduction.
        'promotions': [
            {
                'id': a['promotion'].pk,
                'name': a['promotion'].name,
                'applications': a['applications'],
                'regular_amount': str(a['regular_amount']),
                'discount_amount': str(a['discount_amount']),
            }
            for a in priced['promotions']['applied']
        ],
        'total': str(priced['total']),
        # POS-CUSTOM-01: the typed lines, as priced (no internal notes).
        'custom_lines': _custom_rows(priced),
        # LO QUE EL OPERADOR LEE EN VOZ ALTA. Sale del mismo cálculo que hará la
        # venta, así que el ticket no puede imprimir otra cifra.
        'tax': {
            **priced['tax'].as_dict(),
            'base_label': {
                'taxed': 'Op. gravada',
                'exempt': 'Op. exonerada',
                'unaffected': 'Op. inafecta',
            }.get(priced['tax'].tax_treatment, 'Op. gravada'),
            'tax_label': (
                f"IGV ({(priced['tax'].tax_rate * 100).normalize():f}%)"
            ),
        },
        'seller': {
            'id': seller.pk if seller else None,
            'name': pos_services.seller_display_name(seller),
        },
        'customer': (
            {'id': priced['customer'].pk, 'name': priced['customer'].display_name}
            if priced['customer'] else None
        ),
        'commission': (
            {
                'rate_percent': str(priced['commission']['rate']),
                'base_amount': str(priced['commission']['base']),
                'amount': str(priced['commission']['amount']),
            }
            if may_see_commission else None
        ),
        'lines': [
            {
                'product': p.pk, 'name': p.name,
                'quantity': q, 'price': str(u),
                # INV-COM-01C: the device a line sells when it is charged by device (price per device).
                'unit': unit.pk if unit is not None else None,
                'on_order': p.pk in priced.get('offers', {}),
                'lead_time_days': (priced['offers'][p.pk].lead_time_days
                                   if p.pk in priced.get('offers', {}) else None),
            }
            for (p, q, u), unit in zip(priced['lines'], priced['line_units'])
        ],
    }


def _sale_tax(order) -> dict:
    """El desglose de una venta ya cerrada, con sus rótulos."""
    from .tax_services import breakdown_for_order

    result = breakdown_for_order(order)
    percent = (result.tax_rate * 100).normalize()
    return {
        **result.as_dict(),
        'base_label': {
            'taxed': 'Op. gravada',
            'exempt': 'Op. exonerada',
            'unaffected': 'Op. inafecta',
        }.get(result.tax_treatment, 'Op. gravada'),
        'tax_label': f'IGV ({percent:f}%)',
    }


def sale_payload(
    order, branch, *, created: bool, may_see_commission: bool,
    available_elsewhere=None,
) -> dict:
    """
    A completed counter sale.

    Every monetary field is a STRING. They are `Decimal` in the database and
    they stay decimal all the way out: handing a client a JSON number invites it
    to do arithmetic that disagrees with the till.

    `commission` is None for anybody not allowed to see earnings. A cashier does
    not need to know what the sale paid a colleague.
    """
    commission = getattr(order, 'sales_commission', None)
    note = getattr(order, 'sales_note', None)
    from .fiscal_services import original_fiscal_documents
    from .receipt_coverage import coverage as receipt_coverage
    fiscal = original_fiscal_documents(order).order_by('-pk').first() if order.receipt_type else None
    identified = _identified_rows(order)

    payload = {
        'order_id': order.pk,
        'receipt_type': order.receipt_type or ('sales_note' if note else ''),
        'document_number': fiscal.document_id if fiscal else note.number if note else '',
        'document_status': fiscal.status if fiscal else note.status if note else '',
        # C3b: the environment of THIS sale's receipt (also when the sale is answered again), not the console's now.
        'document_environment': fiscal.environment if fiscal else '',
        # NOTE-NOT-SUBSTITUTE: the sale's receipt as the staff must read it —
        # a sales note or a BETA receipt is not one (`receipt_coverage`).
        'receipt_coverage': receipt_coverage(order),
        'created': created,
        'subtotal': str(order.total + order.discount_amount),
        'discount': str(order.discount_amount),
        'discount_source': order.discount_source,
        'discount_reason': order.discount_reason,
        'total': str(order.total),
        # EL DESGLOSE CONGELADO DE ESTA VENTA, leído de la orden y no
        # recalculado: es el mismo que imprimirá el ticket, y una reimpresión
        # dentro de un año seguirá diciendo lo mismo aunque la tasa cambie.
        'tax': _sale_tax(order),
        'paid_at': order.paid_at,
        'payment_method': order.payment_method,
        'amount_received': (
            str(order.amount_received) if order.amount_received is not None else None
        ),
        'change_amount': (
            str(order.change_amount) if order.change_amount is not None else None
        ),
        'payment_reference': order.payment_reference,
        'branch': {'id': branch.pk, 'name': branch.name},
        'seller': order.seller_name_snapshot,
        'customer': order.customer_name,
        'commission': (
            str(commission.amount) if commission and may_see_commission else None
        ),
        'items': [
            {
                # POS-CUSTOM-01: a typed line is named by what was typed, never by its system product.
                'product': None if i.is_custom else i.product_id,
                'name': i.description_snapshot if i.is_custom else i.product.name,
                'line_kind': i.line_kind,
                'quantity': i.quantity,
                'price': str(i.price),
                # SERIAL-PICK-01: the devices this sale named, and how each was identified. A line that sold ONE
                # device (INV-COM-01C) names that one, not every device of its product in the order.
                'units': [
                    {key: value for key, value in u.items() if key != 'unit_id'}
                    for u in identified.get(i.product_id, []) if not i.stock_unit_id or u['unit_id'] == i.stock_unit_id
                ] if not i.is_custom else [],
            }
            for i in order.items.select_related('product').order_by('pk')
        ],
    }
    # EL TICKET LO IMPRIME LA TIENDA, NO EL NAVEGADOR. Si el local tiene una
    # impresora automática, la venta ya dejó su trabajo en la cola; quien cobra
    # desde un teléfono sólo necesita saberlo. `None`: no hay impresora del
    # local y el ticket se imprime, como antes, desde el navegador.
    job = order.print_jobs.select_related('printer').order_by('-pk').first()
    if job is None:
        payload['print_job'] = None
    else:
        from .printing.services import agent_online

        payload['print_job'] = {
            'id': job.pk, 'status': job.status, 'printer': job.printer.name,
            # Sin un agente escuchando, «en cola» no es «enviado»: la caja lo
            # dice y ofrece imprimir desde el navegador.
            'agent_online': agent_online(job.branch, printer=job.printer),
        }
    if available_elsewhere:
        payload['available_elsewhere'] = available_elsewhere
    return payload


def other_branches_with_stock(branches, product_ids, *, limit: int = 10) -> list[dict]:
    """
    Where the units actually are.

    This INFORMS; it moves nothing. Taking stock from another shop to cover a
    sale here is a transfer, and a transfer is a decision with paperwork.

    The caller decides who may see it — it is inventory information, and a till
    without `inventory.view` is told nothing.
    """
    if not product_ids:
        return []
    rows = (
        inventory_services.branch_stock_queryset(branches)
        .filter(product_id__in=product_ids, quantity__gt=0)
        .select_related('branch', 'product')[:limit]
    )
    return [
        {
            'branch': r.branch.name,
            'product': r.product.name,
            'quantity': r.quantity,
        }
        for r in rows
    ]


def identified_units(order) -> dict:
    """
    product id -> the devices somebody identified for this order, for a screen.

    Whole serial and IMEI: this is read by staff at the till or in the panel,
    who have the device in their hand. `id` is the record's, to take it back.
    """
    return {
        product_id: [{key: value for key, value in row.items() if key != 'unit_id'} for row in rows]
        for product_id, rows in _identified_rows(order).items()
    }


def _identified_rows(order) -> dict:
    """`identified_units` with each device's id, for the callers that need to tell a line's own device apart."""
    from .models import OrderUnit

    by_product: dict[int, list[dict]] = {}
    for row in (
        OrderUnit.objects.filter(order=order, company_id=order.company_id)
        .select_related('unit', 'identified_by').order_by('identified_at', 'pk')
    ):
        by_product.setdefault(row.product_id, []).append({
            'unit_id': row.unit_id,
            'serial_number': row.unit.serial_number or '',
            'imei': row.unit.imei or '',
            'imei2': row.unit.imei2 or '',
            'method': row.method,
        })
    return by_product


def unit_lookup_payload(unit, branch, method) -> dict:
    """A device the till may sell, with what it is — shown so a person confirms it."""
    from . import unit_identification

    info = unit_identification.describe(unit)
    # INV-COM-01C — what the cashier needs to see to say «yes, this one» and to quote it: the ficha and the price of
    # THIS device. Never the cost. `sale_price` is null when nobody has priced it (then it is not sold).
    by_unit = pos_services.priced_by_unit(unit.product)
    info.update({
        'priced_by': 'unit' if by_unit else 'product',
        'sale_price': str(unit.sale_price) if by_unit and unit.sale_price is not None else None,
        'battery_health': unit.battery_health,
        'cosmetic_grade': unit.cosmetic_grade.label if unit.cosmetic_grade_id else None,
    })
    return {
        'unit': info,
        'product': product_payload(unit.product, branch),
        'method': method,
    }
