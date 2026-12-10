"""
SERIALIZED-STOCK — `Inventario › Equipos`, the HTTP surface.

Same authority as the rest of the inventory: `inventory.view` to read,
`inventory.adjust` to change, and always inside the branches the caller
reaches. A unit of another company or of a branch the caller cannot see answers
404 — exactly like one that does not exist.

The serial number and the IMEI are shown WHOLE here. This is the screen of the
people who put the device on the shelf and take it off; they identify it by
reading those numbers. Everywhere a customer or a message can see them, they
are masked.

DC1 — THE COST IS NOT PART OF THAT. It travels only to a caller holding
`costs.view` (`inventory_views.may_view_costs`); for anybody else the key is
absent, not null, because a null reads as «no cost recorded». Changing the cost
of a unit that exists needs it too: correcting a valuation blind is not moving
stock. Registering a unit WITH a cost needs it as well (COST-WRITE-AUTHORITY,
owner's decision C): without it a stated cost is refused (403
`costs_forbidden`, DEC-INV-05), never stored; a unit registered without a cost waits for
somebody who holds it.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import Count, Q, Sum
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import availability_views as availability
from . import cost_services, db_busy, inventory_services, label_batches
from . import stock_unit_services as units
from . import storefront_media, unit_media, used_unit_services
from .product_media import ProductMediaError
from .inventory_services import InventoryError
from .admin_views import CAP_PRODUCTS_MANAGE, CAP_PRODUCTS_VIEW, _LEGACY_MANAGE_CATALOG_ROLES, _LEGACY_VIEW_CATALOG_ROLES
from .admin_views import _company_context as _catalog_context
from .inventory_views import (
    CAP_INVENTORY_ADJUST, CAP_INVENTORY_VIEW, _LEGACY_INVENTORY_ADJUST_ROLES,
    _LEGACY_INVENTORY_VIEW_ROLES, _branch_context, _company_context, _paginate,
    _scoped_product, may_view_costs,
)
from .models import BranchStock, Product, StockMovement, StockUnit, Supplier
from .tenancy import (
    BranchAccessError, NoBranchError, company_fulfillment_branch, resolve_branch_for_user, visible_branches,
)
from .throttles import AdminInventoryReportsThrottle, AdminStockMovementsThrottle

NOT_FOUND = 'Equipo no encontrado.'
#: The receipt's code for a price from who cannot set one (`receipt_services`), on these doors too.
PRICES_FORBIDDEN = cost_services.PRICES_FORBIDDEN


def may_see_suppliers(request) -> bool:
    """
    D-F-3 (PR F) — whether this caller may read WHO sold a device: who already sees suppliers (`products.view`, the
    supplier list's authority) or costs (`costs.view`). Anybody else gets no `supplier` key at all.
    """
    _company, error = _catalog_context(request, CAP_PRODUCTS_VIEW, _LEGACY_VIEW_CATALOG_ROLES)
    return error is None or may_view_costs(request)


def unit_payload(unit, *, include_cost: bool = False, include_supplier: bool = False) -> dict:
    payload = {
        'id': unit.pk,
        'product_id': unit.product_id,
        'product_name': unit.product.name,
        'branch_id': unit.branch_id,
        'branch_name': unit.branch.name,
        'serial_number': unit.serial_number or '',
        'imei': unit.imei,
        'imei2': unit.imei2,
        # LABEL-02 — the device's internal code (staff only; never public).
        'label_code': unit.label_code,
        'condition': unit.condition,
        'condition_label': unit.get_condition_display(),
        'status': unit.status,
        'status_label': unit.get_status_display(),
        'cost': None if unit.cost is None else str(unit.cost),
        'received_at': unit.received_at,
        'sold_at': unit.sold_at,
        'order_id': unit.order_id,
        'notes': unit.notes,
        # DC2 — what the shop tells buyers about this device.
        'public_id': str(unit.public_id),
        'condition_line': unit.product.condition_line,
        'battery_health': unit.battery_health,
        'cosmetic_grade': unit.cosmetic_grade_id,
        'cosmetic_grade_label': unit.cosmetic_grade.label if unit.cosmetic_grade_id else '',
        'public_notes': unit.public_notes,
        'sale_price': None if unit.sale_price is None else str(unit.sale_price),
        'held_online': bool(unit.hold_key),
        'hold_until': unit.hold_until if unit.hold_key else None,
        'photos': [unit_media.payload(photo) for photo in unit.photos.all()],
        # USED-READY-01 — the inspection and the publication of THIS device, and what the buyer is told about it.
        'inspection_status': unit.inspection_status,
        'inspection_label': unit.get_inspection_status_display(),
        'inspection_note': unit.inspection_note,
        'inspected_at': unit.inspected_at,
        'published_online': unit.published_online,
        'published_at': unit.published_at,
        'warranty_days': unit.warranty_days,
        'functional_state': unit.functional_state,
        'defects': unit.defects,
        'accessories': unit.accessories,
        # USED-INTAKE-01 — the inspection part by part; '' is «por inspeccionar». Staff only.
        'screen_state': unit.screen_state,
        'biometrics_state': unit.biometrics_state,
        'cameras_state': unit.cameras_state,
        'repairs': unit.repairs,
        'repairs_detail': unit.repairs_detail,
    }
    if not include_cost:
        del payload['cost']
    if include_supplier:
        payload['supplier'] = None if unit.supplier_id is None else {'id': unit.supplier_id,
                                                                     'name': unit.supplier.name}
    return payload


def web_status(unit, *, dispatch) -> dict:
    """
    INV-RECEIVE-PRICE-03 — whether the online shop offers THIS device right now, and every reason it does not.

    The same conditions as `device_catalog.offered_units` plus the two the model page adds (the variant and its
    model published): available, on the dispatch branch, and — a used device — ready for the web
    (`used_unit_services.web_problems`: a price greater than zero, its inspection approved, itself published and a
    real photo). Codes, never amounts: the screen words them. Read only; nothing here publishes anything.
    """
    product = unit.product
    model = product.product_model if product.product_model_id else None
    reasons = []
    if unit.status != StockUnit.Status.AVAILABLE:
        reasons.append('not_available')
    reasons += used_unit_services.web_problems(unit)
    if dispatch is None:
        reasons.append('no_dispatch_branch')
    elif unit.branch_id != dispatch.pk:
        reasons.append('not_in_dispatch_branch')
    if not product.is_sold_online:
        reasons.append('product_hidden')
    if model is not None and not model.is_published_online:
        reasons.append('model_hidden')
    return {'offered': not reasons, 'reasons': reasons}


def _states_a_price(row) -> bool:
    """Whether one row of «Registrar equipos» carries a sale price (blank, spaces or null are none)."""
    if not isinstance(row, dict) or 'sale_price' not in row:
        return False
    value = row['sale_price']
    return not (value is None or (isinstance(value, str) and not value.strip()))


def _refusal(exc) -> Response:
    body = {'detail': str(exc)}
    for name in ('line', 'field', 'code'):
        value = getattr(exc, name, None)
        if value is not None:
            body[name] = value
    # LABEL-02: a conflict with another record of the company is a 409.
    return Response(body, status=getattr(exc, 'status', None) or status.HTTP_400_BAD_REQUEST)


#: STOCK-EXISTING-01 — `existing`: devices the shop already had, on a shelf whose opening is closed (receipt_services).
ENTRY_KINDS = ('purchase', 'opening', 'existing')


SUPPLIERS_FORBIDDEN = 'suppliers_forbidden'


def _entry_of(company, data, request) -> tuple[dict, Response | None]:
    """
    INV-LOAD-01 — `entry_kind` («purchase» by default, «opening», or STOCK-EXISTING-01's «existing»), the optional
    `supplier` (an id of THIS company:
    another company's answers 404, like one that does not exist) and the optional `received_on` (a date, never future).

    D-F-3 — naming a supplier needs what reading one needs (`may_see_suppliers`), asked BEFORE any lookup: otherwise the
    answer (404 or not) would say which ids exist.
    """
    kind = data.get('entry_kind') or 'purchase'
    if kind not in ENTRY_KINDS:
        return {}, Response({'detail': 'Indica si es una compra, inventario inicial o inventario existente.',
                             'field': 'entry_kind'},
                            status=status.HTTP_400_BAD_REQUEST)
    supplier = None
    wanted = data.get('supplier')
    if wanted not in (None, '') and not may_see_suppliers(request):
        return {}, Response({'detail': 'No tienes permiso para indicar el proveedor: registra el equipo sin él.',
                             'field': 'supplier', 'code': SUPPLIERS_FORBIDDEN}, status=status.HTTP_403_FORBIDDEN)
    if wanted not in (None, ''):
        if isinstance(wanted, bool) or not str(wanted).isdigit() or int(wanted) > 2_147_483_647:
            return {}, Response({'detail': 'Proveedor no válido.', 'field': 'supplier'},
                                status=status.HTTP_400_BAD_REQUEST)
        supplier = Supplier.objects.filter(company=company, pk=int(wanted)).first()
        if supplier is None:
            return {}, Response({'detail': 'Proveedor no encontrado.', 'field': 'supplier', 'code': 'not_found'},
                                status=status.HTTP_404_NOT_FOUND)
        if not supplier.is_active:
            return {}, Response({'detail': 'Ese proveedor está desactivado.', 'field': 'supplier'},
                                status=status.HTTP_400_BAD_REQUEST)
    try:
        received_on = units.clean_received_on(data.get('received_on'))
    except InventoryError as exc:
        return {}, _refusal(exc)
    return {'opening': kind == 'opening', 'existing': kind == 'existing', 'supplier': supplier,
            'received_on': received_on}, None


class StockUnitListView(APIView):
    """
    GET  /api/admin/inventory/units/?branch=&product=&status=&condition=&line=&model=&option=&search=
    POST /api/admin/inventory/units/  — receive a batch of units.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        scope = AdminStockMovementsThrottle if self.request.method == 'POST' else AdminInventoryReportsThrottle
        return [scope()]

    def get(self, request):
        company, branch, branches, error = _branch_context(
            request, CAP_INVENTORY_VIEW, _LEGACY_INVENTORY_VIEW_ROLES, allow_all=True,
        )
        if error:
            return error

        rows = StockUnit.objects.filter(company=company, branch__in=branches)
        params = request.query_params
        # INV-UNIT-CORRECT-01: voided devices are a record, shown only when asked for («Anulado»).
        if (params.get('status') or '').strip() != StockUnit.Status.VOIDED:
            rows = rows.exclude(status=StockUnit.Status.VOIDED)

        for name, allowed in (('status', StockUnit.Status.values), ('condition', StockUnit.Condition.values)):
            value = (params.get(name) or '').strip()
            if value:
                if value not in allowed:
                    return Response(
                        {'detail': f'Parámetro "{name}" inválido.'}, status=status.HTTP_400_BAD_REQUEST,
                    )
                rows = rows.filter(**{name: value})

        line = (params.get('line') or '').strip()
        if line:
            # DC2 — «Seminuevos»: the devices of used variants.
            if line not in ('new', 'used'):
                return Response({'detail': 'Parámetro "line" inválido.'}, status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(product__condition_line=line)

        # COMMERCE-ADMIN-UX-01 — by model and by option (capacity, colour…),
        # with the same rules as «Consultar disponibilidad».
        try:
            model_id, option_ids = availability.parse_variant_filters(params)
        except availability.BadParameter as exc:
            return Response({'detail': f'Parámetro "{exc.args[0]}" inválido.'}, status=status.HTTP_400_BAD_REQUEST)
        if model_id or option_ids:
            rows = rows.filter(product__in=availability.filter_variants(
                Product.objects.filter(company=company), model_id=model_id, option_ids=option_ids,
            ).values('pk'))

        inspection = (params.get('inspection') or '').strip()
        if inspection:
            # USED-READY-01 — «Pendientes de inspección», «Rechazados».
            if inspection not in StockUnit.Inspection.values:
                return Response({'detail': 'Parámetro "inspection" inválido.'}, status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(inspection_status=inspection)

        priced = (params.get('priced') or '').strip()
        if priced:
            # INV-RECEIVE-PRICE-03 — «Sin precio»: the used devices nobody has priced yet (a zero is no price).
            if priced not in ('yes', 'no'):
                return Response({'detail': 'Parámetro "priced" inválido.'}, status=status.HTTP_400_BAD_REQUEST)
            usable = Q(sale_price__gt=0)
            rows = rows.filter(usable) if priced == 'yes' else rows.exclude(usable)

        product_id = params.get('product')
        if product_id:
            try:
                rows = rows.filter(product_id=int(product_id))
            except (TypeError, ValueError):
                return Response(
                    {'detail': 'Parámetro "product" inválido.'}, status=status.HTTP_400_BAD_REQUEST,
                )

        search = ''.join((params.get('search') or '').split())[:40]
        if search:
            # By what is printed on the box: the serial, or the last digits of
            # either IMEI. Never by customer — a unit has none.
            rows = rows.filter(
                Q(serial_number__icontains=search) | Q(imei__endswith=search)
                | Q(imei2__endswith=search) | Q(imei=search) | Q(imei2=search)
            )

        rows = (
            rows.select_related('product', 'product__product_model', 'branch', 'cosmetic_grade', 'supplier')
            .prefetch_related(unit_media.photos_prefetch())
            .order_by('-received_at', '-pk')
        )
        page, meta = _paginate(rows, request)
        include_cost = may_view_costs(request)
        include_supplier = may_see_suppliers(request)
        dispatch = company_fulfillment_branch(company)
        return Response({
            'results': [
                {**unit_payload(unit, include_cost=include_cost, include_supplier=include_supplier),
                 'web': web_status(unit, dispatch=dispatch)}
                for unit in page
            ],
            'statuses': [{'value': v, 'label': label} for v, label in StockUnit.Status.choices],
            'conditions': [{'value': v, 'label': label} for v, label in StockUnit.Condition.choices],
            'inspections': [{'value': v, 'label': label} for v, label in StockUnit.Inspection.choices],
            'functional_states': [{'value': v, 'label': label} for v, label in StockUnit.FunctionalState.choices],
            # USED-INTAKE-01 — the vocabularies of the inspection part by part.
            'inspection_checks': [{'value': v, 'label': label} for v, label in StockUnit.InspectionCheck.choices],
            'repair_states': [{'value': v, 'label': label} for v, label in StockUnit.RepairHistory.choices],
            # Whether this caller may approve or reject an inspection (the panel shows the buttons only then).
            'can_inspect': may_inspect(request),
            **meta,
        })

    def post(self, request):
        company, error = _company_context(
            request, CAP_INVENTORY_ADJUST, _LEGACY_INVENTORY_ADJUST_ROLES,
        )
        if error:
            return error
        data = request.data if isinstance(request.data, dict) else {}

        try:
            branch = resolve_branch_for_user(
                request.user, company, data.get('branch'), allow_all=False,
            )
        except NoBranchError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except BranchAccessError:
            return Response(
                {'detail': 'Sucursal no encontrada o sin acceso.'}, status=status.HTTP_404_NOT_FOUND,
            )

        product = _scoped_product(company, data.get('product_id'))
        if product is None:
            return Response({'detail': 'Producto no encontrado.'}, status=status.HTTP_404_NOT_FOUND)

        rows = data.get('units')
        if not isinstance(rows, list):
            return Response(
                {'detail': 'Indica al menos un equipo.'}, status=status.HTTP_400_BAD_REQUEST,
            )
        # INV-RECEIVE-PRICE-03 (review B, P1) — a device's price is the catalogue's decision on EVERY door: the
        # ficha (PATCH), the receipt (`prices_forbidden`) and here. One priced row without `products.manage`
        # refuses the whole batch, before anything is written; a blank or absent price is no price.
        if any(_states_a_price(row) for row in rows) and not may_manage_products(request):
            return Response(
                {'detail': 'No tienes permiso para fijar precios de venta: registra los equipos sin precio.',
                 'field': 'sale_price', 'code': PRICES_FORBIDDEN},
                status=status.HTTP_403_FORBIDDEN,
            )
        # COST-WRITE-AUTHORITY (owner's decision C) — a cost is written only by `costs.view`, on this door as
        # on the receipt's: one costed row without it refuses the whole batch, before anything is written.
        # A blank or absent cost is no cost: registering devices without seeing costs stays possible.
        if any(isinstance(row, dict) and cost_services.states_a_cost(row.get('cost')) for row in rows) \
                and not may_view_costs(request):
            return Response(
                {'detail': cost_services.UNIT_COSTS_REQUIRED, 'code': cost_services.COSTS_FORBIDDEN,
                 'field': 'cost'},
                status=status.HTTP_403_FORBIDDEN,           # DEC-INV-05, as the price just above
            )
        # INV-LOAD-01 — what the entry IS (a purchase, as before, or the stock the shop already had), who sold it and
        # the day it came in. The same rules as «Recibir mercadería» and the device file.
        entry, refused = _entry_of(company, data, request)
        if refused is not None:
            return refused
        try:
            with transaction.atomic():
                if entry['opening']:
                    # The shelf first (the module's lock order, and `receive_units`' own): a sale or a hold cannot
                    # slip in between the check and the entry. The row is created when the shelf never had one.
                    inventory_services._locked_branch_stocks(branch, [product])
                    from .receipt_services import OPENING_HAS_HISTORY, opening_problem

                    problem = opening_problem(branch, product)
                    if problem:
                        return Response({'detail': problem, 'field': 'entry_kind', 'code': OPENING_HAS_HISTORY},
                                        status=status.HTTP_400_BAD_REQUEST)
                created = units.receive_units(
                    branch=branch, product=product, units=rows, actor=request.user,
                    reason=data.get('reason') or '', request=request,
                    movement_type=StockMovement.INITIAL_STOCK if entry['opening'] else StockMovement.PURCHASE_ENTRY,
                    supplier=entry['supplier'], received_on=entry['received_on'],
                    # IMPORT-WARRANTY-AUTHORITY — a warranty is the price's authority: a stated one without
                    # `products.manage` refuses the batch (403 `prices_forbidden`), like the price just above.
                    may_set_warranty=may_manage_products(request),
                    # STOCK-EXISTING-01 — a purchase entry marked as stock the shop already had.
                    metadata={'entry_kind': StockMovement.EXISTING_STOCK} if entry['existing'] else None,
                )
        except InventoryError as exc:
            return _refusal(exc)
        except OperationalError as exc:
            # A backstop: two entries waiting on each other's locks. Nothing was written; the person tries again.
            if not db_busy.is_busy(exc):
                raise
            return db_busy.busy_response()

        # LABEL-A — the labels of what just entered; the screen says «Etiquetas listas para imprimir».
        batch = label_batches.create_for_movement(created.movement, units=created, actor=request.user)

        fresh = StockUnit.objects.filter(pk__in=[u.pk for u in created]).select_related(
            'product', 'branch', 'supplier').order_by('pk')
        include_cost = may_view_costs(request)
        include_supplier = may_see_suppliers(request)       # D-F-3: the list's rule, on this answer too
        return Response(
            {'results': [unit_payload(unit, include_cost=include_cost, include_supplier=include_supplier)
                         for unit in fresh],
             **label_batches.answer(batch)},
            status=status.HTTP_201_CREATED,
        )


class SerializedProductListView(APIView):
    """
    GET — the products that are counted by unit, for the filter and the form.

    `?scope=all` lists EVERY active product of the company with how it is
    counted, how much stock it holds and whether that can still be changed.
    The reception form needs it: choosing a product that is not tracked by
    serial has to produce an explanation (and, with stock at zero, the way to
    turn tracking on), not a form whose fields quietly do nothing.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminInventoryReportsThrottle]

    def get(self, request):
        company, error = _company_context(request, CAP_INVENTORY_VIEW, _LEGACY_INVENTORY_VIEW_ROLES)
        if error:
            return error
        rows = Product.objects.filter(company=company, is_active=True).order_by('name')
        if (request.query_params.get('scope') or '') != 'all':
            return Response({'results': [
                {'id': p.pk, 'name': p.name, 'requires_imei': p.requires_imei, 'price': str(p.price)}
                for p in rows.filter(is_serialized=True)
            ]})

        # Two aggregates, two queries: summing shelves and counting devices in one
        # statement multiplies one by the other through the join.
        #
        # WHAT IS SHOWN is the stock of the branches the caller operates in, like
        # every other inventory figure. WHAT DECIDES whether tracking can change
        # is the whole company's shelf, because that is the rule of
        # `set_serialized`; it is told as a yes or no, never as a number.
        totals = BranchStock.objects.filter(product__company=company)
        shown = dict(
            totals.filter(branch__in=visible_branches(request.user, company))
            .values_list('product_id').annotate(total=Sum('quantity'))
        )
        held = dict(totals.values_list('product_id').annotate(total=Sum('quantity')))
        live = dict(
            StockUnit.objects.filter(
                company=company,
                # SERIAL-TRANSFER-01: a device in transit is alive too (`holds_stock` counts it).
                status__in=(StockUnit.Status.AVAILABLE, StockUnit.Status.RESERVED, StockUnit.Status.IN_TRANSIT),
            ).values_list('product_id').annotate(total=Count('id'))
        )
        return Response({'results': [
            {
                'id': p.pk, 'name': p.name, 'price': str(p.price),
                'is_serialized': p.is_serialized, 'requires_imei': p.requires_imei,
                'stock': shown.get(p.pk) or 0,
                # The rule of `set_serialized`, told in advance: only with an empty shelf.
                'can_change_tracking': (held.get(p.pk) or 0) <= 0 and not live.get(p.pk),
            }
            for p in rows
        ]})


class ProductSerializationView(APIView):
    """
    POST /api/admin/inventory/units/products/<id>/serialization/

    Decide whether a product is counted by unit. Refused while it has stock:
    see `stock_unit_services.set_serialized`.

    SERIALIZATION-IMEI-GUARD-01 — an omitted `requires_imei` keeps the product's; changing it on a product already
    counted by device needs `products.manage` (403) and, to turn it on, every device with a valid IMEI (409).
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminStockMovementsThrottle]

    def post(self, request, pk):
        company, error = _company_context(
            request, CAP_INVENTORY_ADJUST, _LEGACY_INVENTORY_ADJUST_ROLES,
        )
        if error:
            return error
        product = _scoped_product(company, pk)
        if product is None:
            return Response({'detail': 'Producto no encontrado.'}, status=status.HTTP_404_NOT_FOUND)
        serialized = request.data.get('is_serialized')
        if not isinstance(serialized, bool):
            return Response(
                {'detail': 'Indica si el producto se controla por número de serie.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # SERIALIZATION-IMEI-GUARD-01 — omitted (or null) keeps what the product has; anything else must be a boolean
        # (a string «false» is truthy). Changing it on a product already counted by device needs `products.manage`,
        # decided by the service under the product's lock (`set_serialized`).
        wanted_imei = request.data.get('requires_imei')
        if wanted_imei is not None and not isinstance(wanted_imei, bool):
            return Response(
                {'detail': 'Indica si el producto lleva IMEI (sí o no).', 'field': 'requires_imei'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            updated = units.set_serialized(
                product, serialized=serialized, requires_imei=wanted_imei,
                actor=request.user, request=request,
                may_change_requires_imei=may_manage_products(request),
            )
        except InventoryError as exc:
            return _refusal(exc)
        return Response({
            'id': updated.pk, 'name': updated.name,
            'is_serialized': updated.is_serialized, 'requires_imei': updated.requires_imei,
        })


class _UnitMixin:
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminStockMovementsThrottle]

    def resolve(self, request, pk):
        """The unit, if it is this company's and in a branch the caller reaches."""
        company, error = _company_context(
            request, CAP_INVENTORY_ADJUST, _LEGACY_INVENTORY_ADJUST_ROLES,
        )
        if error:
            return None, error
        unit = StockUnit.objects.filter(
            company=company, pk=pk, branch__in=visible_branches(request.user, company),
        ).select_related('product', 'branch').first()
        if unit is None:
            return None, Response({'detail': NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
        return unit, None

    def answer(self, request, unit) -> Response:
        fresh = (StockUnit.objects.select_related('product', 'product__product_model', 'branch', 'cosmetic_grade',
                                                  'supplier', 'company')
                 .prefetch_related(unit_media.photos_prefetch()).get(pk=unit.pk))
        # STOCK-UX-WALK — what the web says of it NOW, as the list row says it: a ficha that has just published,
        # inspected or photographed the device must not keep reading the reasons it had before.
        return Response({**unit_payload(fresh, include_cost=may_view_costs(request),
                                        include_supplier=may_see_suppliers(request)),
                         'web': web_status(fresh, dispatch=company_fulfillment_branch(fresh.company))})


def may_manage_products(request) -> bool:
    """Whether this caller may manage the catalogue (prices included) in the company it acts on."""
    _company, error = _catalog_context(request, CAP_PRODUCTS_MANAGE, _LEGACY_MANAGE_CATALOG_ROLES)
    return error is None


class StockUnitDetailView(_UnitMixin, APIView):
    """
    GET   — one device as the list carries it (UNIT-HOLD-01: a link opens its ficha when it is not on the list's first
            page). `inventory.view`, in a branch the caller reaches; another company's or out of reach: 404.
    PATCH — condition, cost, notes. Never the identifiers or the status.
    """

    def get_throttles(self):
        if self.request.method == 'GET':
            return [AdminInventoryReportsThrottle()]
        return super().get_throttles()

    def get(self, request, pk):
        company, error = _company_context(request, CAP_INVENTORY_VIEW, _LEGACY_INVENTORY_VIEW_ROLES)
        if error:
            return error
        unit = StockUnit.objects.filter(
            company=company, pk=pk, branch__in=visible_branches(request.user, company),
        ).first()
        if unit is None:
            return Response({'detail': NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
        return self.answer(request, unit)

    def patch(self, request, pk):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        data = request.data if isinstance(request.data, dict) else {}
        fields = {k: data[k] for k in (
            'condition', 'cost', 'notes', 'battery_health', 'cosmetic_grade', 'public_notes', 'sale_price',
            # USED-READY-01 — never `inspection_status` nor `published_online`: each has its own door.
            *units.USED_ONLY_FIELDS,
        ) if k in data}
        if 'cost' in fields and not may_view_costs(request):
            return Response(
                # COST-WRITE-AUTHORITY: 403 as always, with the one code every cost refusal carries.
                {'detail': 'No tienes permiso para ver ni corregir costos.', 'field': 'cost',
                 'code': cost_services.COSTS_FORBIDDEN},
                status=status.HTTP_403_FORBIDDEN,
            )
        if 'sale_price' in fields and not may_manage_products(request):
            # DC2 review — what a device sells for is the catalogue's decision,
            # not the stockroom's: the same authority as a product's price.
            return Response(
                {'detail': 'No tienes permiso para cambiar precios de venta.', 'field': 'sale_price',
                 'code': PRICES_FORBIDDEN},
                status=status.HTTP_403_FORBIDDEN,
            )
        if 'warranty_days' in fields and not may_manage_products(request):
            # USED-READY-01 — the warranty is a commercial promise to the buyer: the price's authority.
            return Response(
                {'detail': 'No tienes permiso para cambiar la garantía de un equipo.', 'field': 'warranty_days',
                 'code': PRICES_FORBIDDEN},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            units.update_unit(
                unit, actor=request.user, request=request,
                # A1 — a correction of cost from the panel says why.
                cost_reason=data.get('cost_reason'), require_cost_reason='cost' in fields,
                **fields,
            )
        except InventoryError as exc:
            return _refusal(exc)
        return self.answer(request, unit)


class StockUnitActionView(_UnitMixin, APIView):
    """POST …/<id>/write-off/ · reserve/ · release/ · return/ · void/"""

    action = ''

    def post(self, request, pk):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        reason = (request.data.get('reason') if isinstance(request.data, dict) else '') or ''
        try:
            if self.action == 'write-off':
                units.write_off(unit, reason=reason, actor=request.user, request=request)
            elif self.action == 'reserve':
                units.reserve(unit, reason=reason, actor=request.user, request=request)
            elif self.action == 'release':
                units.release(unit, actor=request.user, request=request)
            elif self.action == 'void':
                # INV-UNIT-CORRECT-01 — «Anular ingreso».
                code = request.data.get('reason_code') if isinstance(request.data, dict) else ''
                units.void_unit(unit, reason=reason, reason_code=code, actor=request.user, request=request)
            else:
                units.return_unit(unit, reason=reason, actor=request.user, request=request)
        except InventoryError as exc:
            return _refusal(exc)
        return self.answer(request, unit)


CAP_UNITS_INSPECT = 'inventory.units.inspect'
#: A pre-SaaS operator who may approve an inspection: who ran the business (the preset gets it by 0187).
_LEGACY_INSPECT_ROLES = _LEGACY_MANAGE_CATALOG_ROLES


def may_inspect(request) -> bool:
    """Whether this caller may approve or reject the inspection of a used device in the company it acts on."""
    _company, error = _company_context(request, CAP_UNITS_INSPECT, _LEGACY_INSPECT_ROLES)
    return error is None


def _not_ready(exc) -> Response:
    return Response({'detail': str(exc), 'code': exc.code, 'reasons': exc.reasons}, status=status.HTTP_409_CONFLICT)


class StockUnitInspectionView(_UnitMixin, APIView):
    """
    USED-READY-01 — POST …/units/<id>/inspection/  {decision: approved|rejected, note}

    `inventory.units.inspect`, in a branch the caller reaches; another company's device is a 404. A rejection needs
    its note and takes the device off the web. Audited.
    """

    def post(self, request, pk):
        company, error = _company_context(request, CAP_UNITS_INSPECT, _LEGACY_INSPECT_ROLES)
        if error:
            return error
        unit = StockUnit.objects.filter(
            company=company, pk=pk, branch__in=visible_branches(request.user, company),
        ).select_related('product', 'branch').first()
        if unit is None:
            return Response({'detail': NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            used_unit_services.set_inspection(unit, decision=data.get('decision'), note=data.get('note'),
                                              actor=request.user, request=request)
        except InventoryError as exc:
            return _refusal(exc)
        return self.answer(request, unit)


class StockUnitPublicationView(_UnitMixin, APIView):
    """
    USED-READY-01 — POST …/units/<id>/publication/  {published: true|false}

    The device ITSELF on the web: `inventory.adjust` (its ficha, in a branch the caller reaches) and
    `products.manage` (the catalogue's decision, like its price). Publishing is refused with 409 and every reason
    (`no_price`, `not_inspected`, `inspection_rejected`, `no_photo`, `not_in_stock`). Audited.
    """

    def post(self, request, pk):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        if not may_manage_products(request):
            return Response(
                {'detail': 'Sólo quien gestiona productos publica o retira un equipo de la tienda en línea.',
                 'code': PRICES_FORBIDDEN},
                status=status.HTTP_403_FORBIDDEN,
            )
        data = request.data if isinstance(request.data, dict) else {}
        try:
            used_unit_services.set_publication(unit, published=data.get('published'), actor=request.user,
                                               request=request)
        except used_unit_services.NotReadyToPublish as exc:
            return _not_ready(exc)
        except InventoryError as exc:
            return _refusal(exc)
        return self.answer(request, unit)


class StockUnitMoveVariantView(_UnitMixin, APIView):
    """
    INV-UNIT-CORRECT-01 §5.2 — «Mover a otra variante».

    GET  …/units/<id>/move-variant/  the variants it may move to (same model and line, by serial).
    POST …/units/<id>/move-variant/  {product, reason}. A product of another company answers 404, like a missing one.
    """

    def get(self, request, pk):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        return Response({'results': [
            {'id': p.pk, 'name': p.name, 'requires_imei': p.requires_imei}
            for p in units.variant_targets(unit)
        ]})

    def post(self, request, pk):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        body = request.data if isinstance(request.data, dict) else {}
        raw = body.get('product')
        # An int that is not a bool, or ASCII digits («²» is a digit to Python and not to the database).
        wanted = (raw if isinstance(raw, int) and not isinstance(raw, bool)
                  else int(raw) if isinstance(raw, str) and raw.isascii() and raw.isdigit() else None)
        product = Product.objects.filter(company_id=unit.company_id, pk=wanted).first() if wanted else None
        if product is None:
            return Response({'detail': NOT_FOUND, 'field': 'product'}, status=status.HTTP_404_NOT_FOUND)
        try:
            moved = units.move_unit_to_variant(unit, product=product, reason=body.get('reason') or '',
                                               actor=request.user, request=request)
        except InventoryError as exc:
            return _refusal(exc)
        fresh = StockUnit.objects.select_related('product', 'branch', 'cosmetic_grade', 'supplier').get(pk=unit.pk)
        # UC-D6: the new label (or that it failed). An idempotent repeat made none: `label_batch` is null.
        return Response({**unit_payload(fresh, include_cost=may_view_costs(request),
                                        include_supplier=may_see_suppliers(request)),
                         **label_batches.answer(getattr(moved, 'label_batch', None))})


def _photo_refusal(exc) -> Response:
    if isinstance(exc, unit_media.UnitMediaError):
        return Response(exc.body(), status=exc.status)
    if isinstance(exc, ValidationError):          # `storefront_media.claim`: the file went away meanwhile
        return Response({'detail': 'Esa imagen ya no existe. Súbela de nuevo.', 'field': 'file'},
                        status=status.HTTP_400_BAD_REQUEST)
    return Response({'detail': str(exc), 'field': 'file'}, status=status.HTTP_400_BAD_REQUEST)


_PHOTO_ERRORS = (unit_media.UnitMediaError, storefront_media.StorefrontImageError, ProductMediaError, ValidationError)


def _body(request) -> dict:
    return request.data if hasattr(request.data, 'get') else {}


class StockUnitPhotoListView(_UnitMixin, APIView):
    """
    POST …/units/<id>/photos/ — multipart `file` + `view` (main · front · back · left · right · top · bottom · defect ·
    other) + `defect_note` (required for `defect`) + `alt_text`. DC2 · UNIT-PHOTO-02.

    `inventory.adjust`, a used device in a branch the caller reaches (another company's: 404; a new device: 409
    `not_used_line`). Stored as the shop's own photo, NOT attested: it is not public until somebody with
    `inventory.units.inspect` confirms it (`…/attestation/`). The first photo is the primary. Audited.

    `replace=<photo id>` (as a finish image, #388): a new FILE for that photo in the SAME place (order, primary, side);
    it is not the file somebody confirmed, so its attestation is cleared; the old file goes if unused; 404 when the
    photo is not this device's. Through this same route, so its request-limit tier is the upload's.
    """

    def post(self, request, pk):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        uploaded = request.FILES.get('file')
        if uploaded is None:
            return Response({'detail': 'Adjunta una imagen.', 'field': 'file'}, status=status.HTTP_400_BAD_REQUEST)
        data = _body(request)
        try:
            if 'replace' in data:
                unit_media.replace_photo(unit=unit, photo_id=data.get('replace'), actor=request.user,
                                         uploaded=uploaded, request=request)
            else:
                unit_media.add_photo(unit=unit, actor=request.user, uploaded=uploaded,
                                     alt_text=data.get('alt_text') or '', view=data.get('view'),
                                     defect_note=data.get('defect_note') or '', request=request)
        except _PHOTO_ERRORS as exc:
            return _photo_refusal(exc)
        return self.answer(request, unit)


class StockUnitPhotoDetailView(_UnitMixin, APIView):
    """
    PATCH  …/units/<id>/photos/<photo_id>/  {view, defect_note, alt_text, is_primary: true} — UNIT-PHOTO-02.
    DELETE …/units/<id>/photos/<photo_id>/  — the next photo becomes the primary when it was.

    `inventory.adjust`; a photo of another device or company is a 404. Audited.
    """

    def patch(self, request, pk, photo_id):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        data = _body(request)
        try:
            unit_media.update_photo(unit=unit, photo_id=photo_id, actor=request.user, view=data.get('view'),
                                    defect_note=data.get('defect_note'), alt_text=data.get('alt_text'),
                                    is_primary=data.get('is_primary'), request=request)
        except _PHOTO_ERRORS as exc:
            return _photo_refusal(exc)
        return self.answer(request, unit)

    def delete(self, request, pk, photo_id):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        try:
            unit_media.remove_photo(unit=unit, photo_id=photo_id, actor=request.user, request=request)
        except _PHOTO_ERRORS as exc:
            return _photo_refusal(exc)
        return self.answer(request, unit)


class StockUnitPhotoOrderView(_UnitMixin, APIView):
    """POST …/units/<id>/photos/order/  {order: [photo ids]} — every photo once. `inventory.adjust`. Audited."""

    def post(self, request, pk):
        unit, error = self.resolve(request, pk)
        if error:
            return error
        try:
            unit_media.reorder(unit=unit, order=_body(request).get('order'), actor=request.user, request=request)
        except _PHOTO_ERRORS as exc:
            return _photo_refusal(exc)
        return self.answer(request, unit)


class StockUnitPhotoAttestationView(_UnitMixin, APIView):
    """
    POST …/units/<id>/photos/<photo_id>/attestation/  {attested: true|false} — UNIT-PHOTO-02.

    «Confirmo que esta foto es de este equipo exacto». `inventory.units.inspect` — the person who inspects the device
    has it in hand and can say the photo is of it (not who uploads photos, `inventory.adjust`) — in a branch the
    caller reaches; another company's device is a 404. Attesting verifies the file as the shop's own photo; both are
    audited with the company. `false` withdraws it and the photo leaves the shop at once.
    """

    def post(self, request, pk, photo_id):
        company, error = _company_context(request, CAP_UNITS_INSPECT, _LEGACY_INSPECT_ROLES)
        if error:
            return error
        unit = StockUnit.objects.filter(
            company=company, pk=pk, branch__in=visible_branches(request.user, company),
        ).select_related('product', 'branch').first()
        if unit is None:
            return Response({'detail': NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
        try:
            unit_media.attest(unit=unit, photo_id=photo_id, attested=_body(request).get('attested'),
                              actor=request.user, request=request)
        except _PHOTO_ERRORS as exc:
            return _photo_refusal(exc)
        return self.answer(request, unit)


class StockUnitReconciliationView(APIView):
    """
    INV-LOAD-02 — GET /api/admin/inventory/units/reconciliation/?branch=  «Conciliación»

    `inventory.view`, within the branches the caller reaches: per branch × product that sells by device, the shelf
    (`BranchStock.quantity`) against the available devices, and only where they differ. Read-only — the same reading as
    `manage.py check_unit_stock`. Counts and names; never a cost, a serial or an IMEI.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminInventoryReportsThrottle]

    def get(self, request):
        company, _branch, branches, error = _branch_context(
            request, CAP_INVENTORY_VIEW, _LEGACY_INVENTORY_VIEW_ROLES, allow_all=True,
        )
        if error:
            return error
        from .unit_stock_check import mismatches

        result = mismatches(company=company, branch_ids=list(branches.values_list('pk', flat=True)))
        return Response({
            'checked': result['checked'],
            'mismatches': [{key: row[key] for key in ('branch_id', 'branch', 'product_id', 'product', 'quantity',
                                                      'available', 'difference')} for row in result['mismatches']],
        })
