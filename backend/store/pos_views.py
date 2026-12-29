"""
Point-of-sale and commercial analytics endpoints — Commercial Phase C1.

All INTERNAL CONTROL. There is no public counterpart and there will not be one:
these expose stock levels, turnover and per-branch performance.

AUTHORITY, and why it is split three ways
-----------------------------------------
    sales.pos.use          operate the till: look up an article, take money
    sales.analytics.view   see what the business earns
    inventory.reports      see the replenishment arithmetic behind the numbers

Someone ringing up a cable needs the first and neither of the others. Someone
reviewing the month needs the second. The person deciding what to reorder needs
the third. Collapsing them would mean a temp at the counter can read the
company's turnover, which is not a permission anybody asked to grant.

BRANCH IS VERIFIED, NEVER TRUSTED
---------------------------------
A till reports which branch it is standing in. That value selects among branches
the caller already reaches; it can never widen access. Stock is decremented from
that branch and no other — a shop with an empty shelf does not quietly take
units from the shop across town.
"""

from datetime import timedelta

from django.db import transaction
from django.db.models import Count, DecimalField, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from decimal import Decimal

from . import inventory_forecasting as forecasting
from . import inventory_services, pos_payloads, pos_services
from .models import (
    AdminAuditLog,
    Order,
    OrderItem,
    PaymentMethod,
    Product,
    ProductBarcode,
    SalesChannel,
    StockMovement,
)
from .tenancy import (
    CrossTenantError,
    NoTenantError,
    covers_membership_scope,
    has_capability,
    has_company_wide_scope,
    resolve_company_for_user,
    visible_branches,
)
from .throttles import AdminPosThrottle, AdminPosSaleThrottle, AdminSalesAnalyticsThrottle

CAP_POS = 'sales.pos.use'
CAP_ASSIGN_SELLER = 'sales.pos.assign_seller'
CAP_DISCOUNTS = 'sales.discounts.apply'
#: Owner, 2026-10-15 — who may sell on order a line the shelf covers (with a reason).
CAP_ORDERS_MANAGE = 'sales.orders.manage'
# POS-CUSTOM-01: selling lines typed at the till (an explicit grant).
CAP_CUSTOM_LINES = 'sales.pos.custom_lines'
CAP_COMMISSIONS_VIEW = 'sales.commissions.view'
CAP_COMMISSIONS_MANAGE = 'sales.commissions.manage'
CAP_ANALYTICS = 'sales.analytics.view'
CAP_INVENTORY_REPORTS = 'inventory.reports'
CAP_PRODUCTS_MANAGE = 'products.manage'

_NOT_FOUND = 'No encontrado.'
_MAX_SEARCH = 25


def _context(request, capability):
    """Resolve the company for this request and authorise it."""
    raw = request.query_params.get('company')
    requested_id = None
    if raw not in (None, ''):
        try:
            requested_id = int(raw)
        except (TypeError, ValueError):
            return None, Response(
                {'detail': 'Parámetro "company" inválido.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
    try:
        company = resolve_company_for_user(request.user, requested_id)
    except CrossTenantError:
        return None, Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
    except NoTenantError as exc:
        return None, Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)

    if not has_capability(request.user, company, capability):
        return None, Response(
            {'detail': 'No tienes permisos para esta operación.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return company, None


def _branch_or_error(request, company, raw_branch):
    try:
        return pos_services.resolve_pos_branch(request.user, company, raw_branch), None
    except pos_services.PosValidationError as exc:
        return None, Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


def _stock_row(branch, product):
    return inventory_services.branch_quantity(branch, product)


# IP1 — the SHAPE moved to `pos_payloads` so the internal v1 till returns the
# same bytes as this one. This name stays because the file reads better with it,
# and because a diff that only moves a call site is easier to review than one
# that also renames forty usages.
_product_payload = pos_payloads.product_payload


class AdminPosContextView(APIView):
    """
    GET /api/admin/pos/context/ — what this till may do, before it opens.

    Returns the branches the caller can actually sell from, so the UI never
    offers one the backend would then refuse.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def get(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error

        branches = list(visible_branches(request.user, company).filter(is_active=True))
        return Response(pos_payloads.context_payload(
            company, branches,
            default_branch=pos_payloads.default_branch_for(company, branches),
            actor=request.user,
            receipt_options=pos_services.receipt_options(company, branches, request.user),
            can_manage_customers=has_capability(
                request.user, company, 'service.customers.manage',
            ),
            can_assign_seller=has_capability(request.user, company, CAP_ASSIGN_SELLER),
            can_apply_discount=has_capability(request.user, company, CAP_DISCOUNTS),
            can_order_over_stock=has_capability(request.user, company, CAP_ORDERS_MANAGE),
            can_sell_custom_lines=has_capability(request.user, company, CAP_CUSTOM_LINES),
            can_view_commissions=has_capability(
                request.user, company, CAP_COMMISSIONS_VIEW,
            ),
            sellers=self._sellers(request, company),
        ))

    def _sellers(self, request, company):
        """
        Who this sale may be credited to.

        Empty unless the caller may reassign — a list of colleagues is staffing
        information, and a cashier who cannot use it has no reason to receive it.
        """
        if not has_capability(request.user, company, CAP_ASSIGN_SELLER):
            return []
        # ELIGIBLE sellers only. Offering a stock clerk here would let a
        # supervisor pay commission to somebody who is not allowed to sell.
        return [
            {
                'id': m.user_id,
                'name': pos_services.seller_display_name(m.user) or m.user.get_username(),
            }
            for m in pos_services.eligible_pos_sellers(company)[:200]
        ]


class AdminPosLookupView(APIView):
    """
    GET /api/admin/pos/products/lookup/?code=...&branch=...

    The scanner's endpoint. One indexed query, scoped to the company.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def get(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error
        branch, error = _branch_or_error(request, company, request.query_params.get('branch'))
        if error:
            return error

        from .models import normalize_barcode

        code = normalize_barcode(request.query_params.get('code', ''))
        if not code:
            return Response(
                {'detail': 'Indica un código.'}, status=status.HTTP_400_BAD_REQUEST,
            )

        entry = (
            ProductBarcode.objects
            .filter(company=company, code=code, is_active=True, product__is_active=True)
            .select_related('product')
            .first()
        )
        if entry is None:
            # A code belonging to another company answers exactly like one that
            # does not exist anywhere.
            return Response(
                {'detail': 'Código no encontrado en esta empresa.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(_product_payload(entry.product, branch, barcode=entry))


class AdminPosUnitLookupView(APIView):
    """
    GET /api/admin/pos/units/lookup/?code=&method=&branch=

    SERIAL-PICK-01 — the device a code names (IMEI or serial), if it can be
    sold from this branch. `method` is how the code arrived: `scanner`, or
    `manual` when somebody typed it — and then a phone is its IMEI, checked.
    Refusals say why (`code`): the cashier has the device in hand.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def get(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error
        branch, error = _branch_or_error(request, company, request.query_params.get('branch'))
        if error:
            return error
        from . import pos_payloads, unit_identification

        method = request.query_params.get('method') or unit_identification.SCANNER
        try:
            unit = unit_identification.sellable_unit(
                company=company, branch=branch, code=request.query_params.get('code', ''), method=method,
            )
        except unit_identification.UnitIdentificationError as exc:
            return Response(exc.body(), status=exc.http_status)
        return Response(pos_payloads.unit_lookup_payload(unit, branch, method))


class AdminPosSearchView(APIView):
    """
    GET /api/admin/pos/products/search/?q=...&branch=...

    The fallback for an article whose label is torn, or a shop with no scanner.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def get(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error
        branch, error = _branch_or_error(request, company, request.query_params.get('branch'))
        if error:
            return error

        term = (request.query_params.get('q') or '').strip()
        if len(term) < 2:
            return Response({'results': []})

        products = (
            Product.objects
            .filter(company=company, is_active=True)
            .filter(Q(name__icontains=term) | Q(barcodes__code__istartswith=term))
            .distinct()
            .prefetch_related('barcodes')[:_MAX_SEARCH]
        )
        return Response({
            'results': [_product_payload(p, branch) for p in products],
        })


class AdminPosSaleView(APIView):
    """
    POST /api/admin/pos/sales/ — complete a counter sale.

    Body: branch, items[{product, quantity}], customer?, payment_method,
    idempotency_key.

    Prices and totals are NOT accepted. The browser is told what to display; it
    is never asked what to charge.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosSaleThrottle]

    def post(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error
        branch, error = _branch_or_error(request, company, request.data.get('branch'))
        if error:
            return error

        data = request.data
        try:
            order, created = pos_services.create_pos_sale(
                actor=request.user,
                company=company,
                branch=branch,
                items=data.get('items'),
                customer=data.get('customer'),
                seller_id=data.get('seller'),
                payment_method=data.get('payment_method', PaymentMethod.CASH),
                # NOT truncated here. `[:64]` would fold two distinct long keys
                # into one and answer the second sale with the first one's
                # order; the service validates and rejects instead.
                idempotency_key=data.get('idempotency_key'),
                receipt_type=data.get('receipt_type'),
                terms_confirmed=data.get('terms_confirmed') is True,
                coupon_code=data.get('coupon_code', ''),
                manual_discount_type=data.get('manual_discount_type', ''),
                manual_discount_value=data.get('manual_discount_value'),
                discount_reason=data.get('discount_reason', ''),
                amount_received=data.get('amount_received'),
                payment_reference=data.get('payment_reference', ''),
                external_reference=data.get('external_reference', ''),
                sale_notes=data.get('sale_notes', ''),
                # Authority is resolved HERE, from the caller's capabilities —
                # never read from the request body.
                may_assign_seller=has_capability(request.user, company, CAP_ASSIGN_SELLER),
                may_apply_manual_discount=has_capability(
                    request.user, company, CAP_DISCOUNTS,
                ),
                # Owner, 2026-10-15: on order although the shelf has it.
                may_order_over_stock=has_capability(request.user, company, CAP_ORDERS_MANAGE),
                custom_lines=data.get('custom_lines'),
                may_sell_custom_lines=has_capability(request.user, company, CAP_CUSTOM_LINES),
                # INV-COM-01C: the total the cashier read; a price changed since is a 409, never charged silently.
                expected_total=data.get('expected_total'),
                # C3: the SUNAT environment the screen showed; another one now is a 409.
                expected_environment=data.get('expected_environment'),
                # C3b: in production, the explicit confirmation of a real emission (only a JSON `true` counts).
                confirm_real_emission=data.get('confirm_real_emission') is True,
                request=request,
            )
        except pos_services.PosKeyReserved as exc:
            # AUTH-C: the key was recorded as «no cobrada»; it sells nothing now.
            return Response({'detail': str(exc), 'code': 'key_reserved'}, status=status.HTTP_409_CONFLICT)
        except pos_services.PosIdempotencyConflict as exc:
            # 409, not 400: the request is well-formed. The key has simply
            # already been spent on something else, and returning that other
            # sale would tell the caller their basket was sold when it was not.
            return Response(
                {
                    'detail': str(exc),
                    'existing_order': exc.existing_order.pk,
                },
                status=status.HTTP_409_CONFLICT,
            )
        except pos_services.PosPriceChanged as exc:
            # 409 with the fresh pricing: the screen shows the new total and the cashier charges again, knowingly.
            return Response(
                {
                    'detail': str(exc), 'code': 'price_changed',
                    'expected_total': str(exc.expected), 'current_total': str(exc.current),
                    'preview': pos_payloads.preview_payload(
                        exc.priced, may_see_commission=has_capability(request.user, company, CAP_COMMISSIONS_VIEW)),
                },
                status=status.HTTP_409_CONFLICT,
            )
        except pos_services.PosEnvironmentChanged as exc:
            # C3b: nothing was written (the sale rolled back); the refusal itself is audited.
            pos_services.audit_environment_refusal(actor=request.user, company=company, exc=exc,
                                                   endpoint='pos_sale', request=request)
            return Response({'detail': str(exc), 'code': exc.code, 'environment': exc.current},
                            status=status.HTTP_409_CONFLICT)
        except pos_services.PosPermissionError as exc:
            # 403, not 400: the request is fine, the caller is not allowed to
            # make it. A 400 would send an operator hunting for a typo.
            return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except (pos_services.PosStockAvailableError, pos_services.PosUnitNotInspectedError) as exc:
            return Response({'detail': str(exc), 'code': exc.code}, status=status.HTTP_409_CONFLICT)
        except (pos_services.PosEnvironmentUnavailable, pos_services.PosIssuingStopped) as exc:
            # C3b: production chosen and not usable now (never BETA instead), or issuing switched off or paused,
            # also meanwhile. Nothing was written.
            return Response({'detail': str(exc), 'code': exc.code}, status=status.HTTP_400_BAD_REQUEST)
        except pos_services.PosValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except inventory_services.InsufficientStockError as exc:
            # The whole sale rolled back. Nothing was charged and nothing moved.
            payload = {'detail': str(exc), 'code': 'insufficient_stock'}
            other = self._other_branches_with_stock(request, company, branch)
            if other:
                payload['available_elsewhere'] = other
            return Response(payload, status=status.HTTP_409_CONFLICT)

        return Response(
            pos_payloads.sale_payload(
                order, branch,
                created=created,
                may_see_commission=has_capability(
                    request.user, company, CAP_COMMISSIONS_VIEW,
                ),
            ),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def _other_branches_with_stock(self, request, company, branch):
        """
        Where the units actually are — shown only to someone allowed to see it.

        This informs; it moves nothing. Taking stock from another shop to cover
        a sale here is a transfer, and a transfer is a decision with paperwork.
        """
        if not has_capability(request.user, company, 'inventory.view'):
            return []
        try:
            product_ids = [
                int(i.get('product'))
                for i in (request.data.get('items') or [])
                if str(i.get('product', '')).isdigit()
            ]
        except (TypeError, ValueError):
            return []
        if not product_ids:
            return []

        others = visible_branches(request.user, company).exclude(pk=branch.pk)
        return pos_payloads.other_branches_with_stock(others, product_ids)


class AdminPosSaleByKeyView(APIView):
    """
    GET /api/admin/pos/sales/by-key/?key=<idempotency key> — AUTH-C (review P2-6).

    «Was the sale I sent made?» — asked by the till after signing in again,
    when a sale was sent and its answer never came back. LOOKUP ONLY: it never
    sells, never retries, and never repeats anything; the cashier reads the
    answer and decides (`docs/adr-auth-sessions.md` §2.10).

    Same authority as selling. A sale of another company, or of a branch the
    caller cannot operate, answers exactly like a key nobody used.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def get(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error
        try:
            key = pos_services.validate_idempotency_key(request.query_params.get('key'))
        except pos_services.PosValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        order = (
            Order.objects
            .filter(
                company=company, pos_idempotency_key=key,
                fulfillment_branch__in=visible_branches(request.user, company),
            )
            .first()
        )
        if order is None:
            return Response({'found': False})
        return Response({
            'found': True,
            'order_id': order.pk,
            'total': str(order.total),
            'paid_at': order.paid_at,
            'payment_method': order.payment_method,
            'branch': order.fulfillment_branch.name if order.fulfillment_branch_id else '',
        })


class AdminPosSaleNotChargedView(APIView):
    """
    POST /api/admin/pos/sales/by-key/decision/ {key, decision: "not_charged"} — AUTH-C (owner, point 5).

    When the server could not say whether a sale in flight was made (the
    lookup failed, or answered «not found» while the sale might still have
    been arriving), the till stays blocked until the cashier decides. That
    decision is RECORDED here, with the company, and REFUSED (409, with the
    order) if a sale under that key exists after all. It sells nothing.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosSaleThrottle]

    def post(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error
        if request.data.get('decision') != 'not_charged':
            return Response({'detail': 'Decisión no válida.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            key = pos_services.validate_idempotency_key(request.data.get('key'))
        except pos_services.PosValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            # The same lock a sale with this key takes: one of the two wins.
            pos_services.lock_sale_key(company, key)
            order = Order.objects.filter(company=company, pos_idempotency_key=key).first()
            if order is not None:
                if visible_branches(request.user, company).filter(pk=order.fulfillment_branch_id).exists():
                    return Response(
                        {'detail': 'La venta sí se registró.', 'found': True,
                         'order_id': order.pk, 'total': str(order.total)},
                        status=status.HTTP_409_CONFLICT,
                    )
                # A sale in a branch this cashier cannot see: refused, and
                # nothing about it is said.
                return Response({'detail': 'No se puede registrar esa decisión.'}, status=status.HTTP_409_CONFLICT)
            if pos_services.reserve_key(company, key, actor=request.user):
                # For the record only: the reservation row is what decides.
                AdminAuditLog.log(
                    actor=request.user, action=pos_services.NOT_CHARGED_ACTION,
                    target_type='pos_sale_key', target_id=key[:50],
                    metadata={'company_id': company.pk, 'idempotency_key': key},
                    request=request, company=company,
                )
        return Response({'recorded': True})


class AdminProductBarcodeView(APIView):
    """
    GET    /api/admin/products/{pk}/barcodes/   — `products.view`
    POST   /api/admin/products/{pk}/barcodes/   — `products.manage`
    DELETE /api/admin/products/{pk}/barcodes/?code=... — `products.manage`

    Barcodes are catalogue data, so they take the catalogue capability rather
    than a permission of their own. Inventing `barcodes.manage` would mean a
    role that can rename an article but not label it.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def _product(self, company, pk):
        return Product.objects.filter(company=company, system_role='').filter(pk=pk).first()

    def _rows(self, product):
        from . import product_codes

        return product_codes.rows(product)

    def get(self, request, pk):
        company, error = _context(request, 'products.view')
        if error:
            return error
        product = self._product(company, pk)
        if product is None:
            return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
        return Response({
            'results': self._rows(product),
            'can_manage': has_capability(request.user, company, CAP_PRODUCTS_MANAGE),
        })

    def post(self, request, pk):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.db import IntegrityError, transaction

        from . import product_codes

        company, error = _context(request, CAP_PRODUCTS_MANAGE)
        if error:
            return error
        product = self._product(company, pk)
        if product is None:
            return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)

        symbology = request.data.get('symbology', ProductBarcode.UNKNOWN)
        make_primary = bool(request.data.get('is_primary'))

        if symbology not in dict(ProductBarcode.SYMBOLOGY_CHOICES):
            symbology = ProductBarcode.UNKNOWN

        # LABEL-01 — the policy's rules 1–3 (`product_codes.check_supplied`): a
        # code of ANOTHER article of this company (the operator has almost
        # certainly scanned the wrong box) or a device's IMEI/serial (it would
        # steal the device's scan at the till) is a conflict worth naming.
        try:
            checked = product_codes.check_supplied(company, product, request.data.get('code', ''), symbology)
        except product_codes.ProductCodeError as exc:
            return Response(exc.body('code'), status=exc.status)
        if checked is None:
            return Response({'code': ['Indica un código.']}, status=status.HTTP_400_BAD_REQUEST)
        code, symbology, own_row, warnings = checked
        if own_row is not None:
            return Response(
                {'detail': 'Ese código ya existe para este producto.', 'field': 'code', 'code': 'duplicate'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            with transaction.atomic():
                if make_primary:
                    # At most one primary per product — demote the incumbent
                    # inside the same transaction as promoting the successor, so
                    # the constraint never sees two.
                    ProductBarcode.objects.filter(
                        product=product, is_primary=True,
                    ).update(is_primary=False)
                barcode = ProductBarcode(
                    company=company, product=product, code=code,
                    symbology=symbology, is_primary=make_primary,
                )
                barcode.save()
        except DjangoValidationError as exc:
            return Response(
                getattr(exc, 'message_dict', {'code': exc.messages}),
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError:
            # Taken between the check and the insert.
            return Response(
                {'detail': 'Ese código acaba de registrarse en esta empresa.', 'field': 'code',
                 'code': 'code_conflict'},
                status=status.HTTP_409_CONFLICT,
            )

        AdminAuditLog.log(
            actor=request.user, action='barcode_created',
            target_type='product_barcode', target_id=barcode.pk,
            metadata={
                'company_id': company.pk,
                'product_id': product.pk,
                'symbology': symbology,
                'generated': False,
            },
            request=request, company=company,
        )
        return Response(
            {'results': self._rows(product), 'warnings': warnings}, status=status.HTTP_201_CREATED,
        )

    def patch(self, request, pk):
        """Activate, deactivate, or promote a code to primary."""
        from django.db import transaction

        company, error = _context(request, CAP_PRODUCTS_MANAGE)
        if error:
            return error
        product = self._product(company, pk)
        if product is None:
            return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)

        barcode = product.barcodes.filter(pk=request.data.get('id')).first()
        if barcode is None:
            return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)

        changed = []
        with transaction.atomic():
            if 'is_active' in request.data:
                barcode.is_active = bool(request.data['is_active'])
                changed.append('is_active')
            if request.data.get('is_primary'):
                ProductBarcode.objects.filter(
                    product=product, is_primary=True,
                ).exclude(pk=barcode.pk).update(is_primary=False)
                barcode.is_primary = True
                changed.append('is_primary')
            if changed:
                barcode.save()

        if changed:
            AdminAuditLog.log(
                actor=request.user, action='barcode_updated',
                target_type='product_barcode', target_id=barcode.pk,
                metadata={
                    'company_id': company.pk,
                    'product_id': product.pk,
                    'changed_fields': sorted(changed),
                },
                request=request, company=company,
            )
        return Response({'results': self._rows(product)})


class AdminProductCodeGenerateView(APIView):
    """
    POST /api/admin/products/{pk}/barcodes/generate/ — `products.manage`.

    LABEL-01. Gives the product its generated code ONLY IF it has none at all
    (`product_codes.ensure_code`). Idempotent by construction, under the
    product's row lock: repeating it, or two clicks at once, answer 200 with the
    code the product already has and spend no number. A product whose codes were
    all deactivated is refused (409): its identity belongs to whoever
    deactivated them, and so is a deactivated product. Never called by an edit,
    a price change or a print. No `Idempotency-Key` (the ADR named one): a
    repeat is already harmless, it finds the code and answers 200.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def post(self, request, pk):
        from django.db import transaction

        from . import product_codes

        company, error = _context(request, CAP_PRODUCTS_MANAGE)
        if error:
            return error
        try:
            with transaction.atomic():
                product = Product.objects.select_for_update().filter(company=company, pk=pk, system_role='').first()
                if product is None:
                    return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
                if not product.is_active:
                    return Response(
                        {'detail': 'El producto está desactivado: no recibe un código nuevo.',
                         'field': 'code', 'code': 'product_inactive'},
                        status=status.HTTP_409_CONFLICT,
                    )
                codes = product.barcodes.all()
                if codes.exists() and not codes.filter(is_active=True).exists():
                    return Response(
                        {'detail': 'Todos los códigos de este producto están desactivados. Reactiva uno o '
                                   'escribe otro: no se genera uno nuevo.',
                         'field': 'code', 'code': 'only_inactive_codes'},
                        status=status.HTTP_409_CONFLICT,
                    )
                result = product_codes.ensure_code(product, actor=request.user, request=request)
        except product_codes.ProductCodeError as exc:
            return Response(exc.body('code'), status=exc.status)
        generated = result.generated is not None
        return Response(
            {'generated': generated, 'code': result.generated.code if generated else None,
             'results': product_codes.rows(product)},
            status=status.HTTP_201_CREATED if generated else status.HTTP_200_OK,
        )


class AdminPosPreviewView(APIView):
    """
    POST /api/admin/pos/preview/ — what this basket costs, before charging it.

    The operator has to read a total aloud before taking money, and that number
    must be the one the server will charge. So this runs the SAME resolution and
    the SAME arithmetic as the sale — the discount is validated, the permission
    is checked, the cash is checked — and then writes nothing.

    It moves no stock, creates no order and consumes no idempotency key. A
    preview that spent a key would make the sale that follows it a "retry".
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminPosThrottle]

    def post(self, request):
        company, error = _context(request, CAP_POS)
        if error:
            return error
        branch, error = _branch_or_error(request, company, request.data.get('branch'))
        if error:
            return error

        data = request.data
        try:
            priced = pos_services.build_pos_sale(
                operator=request.user,
                company=company,
                branch=branch,
                items=data.get('items'),
                customer=data.get('customer'),
                seller_id=data.get('seller'),
                payment_method=data.get('payment_method', PaymentMethod.CASH),
                coupon_code=data.get('coupon_code', ''),
                manual_discount_type=data.get('manual_discount_type', ''),
                manual_discount_value=data.get('manual_discount_value'),
                discount_reason=data.get('discount_reason', ''),
                # Cash is NOT validated in a preview: the operator is still
                # counting it out, and refusing to show the total until they
                # finish would defeat the purpose. The sale checks it.
                validate_cash=False, require_units=False,
                may_assign_seller=has_capability(request.user, company, CAP_ASSIGN_SELLER),
                may_apply_manual_discount=has_capability(
                    request.user, company, CAP_DISCOUNTS,
                ),
                # Owner, 2026-10-15: on order although the shelf has it.
                may_order_over_stock=has_capability(request.user, company, CAP_ORDERS_MANAGE),
                custom_lines=data.get('custom_lines'),
                may_sell_custom_lines=has_capability(request.user, company, CAP_CUSTOM_LINES),
            )
        except pos_services.PosPermissionError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except (pos_services.PosStockAvailableError, pos_services.PosUnitNotInspectedError) as exc:
            return Response({'detail': str(exc), 'code': exc.code}, status=status.HTTP_409_CONFLICT)
        except pos_services.PosValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(pos_payloads.preview_payload(
            priced,
            may_see_commission=has_capability(
                request.user, company, CAP_COMMISSIONS_VIEW,
            ),
        ))


class AdminCommissionSettingsView(APIView):
    """
    GET   /api/admin/sales/commission-settings/       — `sales.commissions.view`
    PATCH /api/admin/sales/commission-settings/{pk}/  — `sales.commissions.manage`

    The rate lives on the MEMBERSHIP, so this configures an employment rather
    than a person: the same human may sell for two companies on different terms,
    and neither company can see the other's deal.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminSalesAnalyticsThrottle]

    def get(self, request):
        from .models import Membership

        company, error = _context(request, CAP_COMMISSIONS_VIEW)
        if error:
            return error

        rows = (
            Membership.objects
            .filter(company=company, is_active=True)
            .select_related('user')
            .order_by('user__first_name', 'user__username')
        )
        return Response({
            'can_manage': has_capability(request.user, company, CAP_COMMISSIONS_MANAGE),
            'results': [
                {
                    'membership_id': m.pk,
                    'user_id': m.user_id,
                    'name': pos_services.seller_display_name(m.user) or m.user.get_username(),
                    'role': m.role,
                    'commission_rate_percent': str(m.commission_rate_percent),
                }
                for m in rows
            ],
        })

    def patch(self, request, pk):
        from decimal import Decimal, InvalidOperation

        from .models import Membership

        company, error = _context(request, CAP_COMMISSIONS_MANAGE)
        if error:
            return error

        # Scoped by walking DOWN from this company's memberships: another
        # tenant's membership id is not in the set being searched.
        membership = Membership.objects.filter(company=company, pk=pk).first()
        if membership is None:
            return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)

        # SEC-RBAC-01. Setting one's own rate is setting one's own pay: only
        # somebody with company-wide scope (or the platform master) may do it.
        # Anyone else's rate is theirs to set only when that person's branches
        # are within the caller's.
        if membership.user_id == request.user.pk and not has_company_wide_scope(
            request.user, company,
        ):
            return Response(
                {'detail': 'No puedes cambiar tu propia comisión.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not covers_membership_scope(request.user, membership):
            return Response(
                {'detail': 'No puedes cambiar la comisión de alguien que trabaja en '
                           'sucursales que tú no alcanzas.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            rate = Decimal(str(request.data.get('commission_rate_percent'))).quantize(
                Decimal('0.01'),
            )
        except (InvalidOperation, TypeError, ValueError):
            return Response(
                {'commission_rate_percent': ['Porcentaje inválido.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not (Decimal('0') <= rate <= Decimal('100')):
            return Response(
                {'commission_rate_percent': ['Debe estar entre 0 y 100.']},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if membership.commission_rate_percent != rate:
            previous = membership.commission_rate_percent
            membership.commission_rate_percent = rate
            membership.save(update_fields=['commission_rate_percent', 'updated_at'])
            AdminAuditLog.log(
                actor=request.user,
                action='commission_rate_changed',
                target_type='membership',
                target_id=membership.pk,
                metadata={
                    'company_id': company.pk,
                    'membership_id': membership.pk,
                    # The rate is the term being agreed, not personal data, and
                    # a change to it is exactly what an auditor comes here for.
                    'from': str(previous),
                    'to': str(rate),
                },
                request=request,
                company=company,
            )
            # PAST SALES ARE NOT TOUCHED. Their commissions were frozen at the
            # rate agreed when they happened; recomputing them from today's rate
            # would rewrite a debt after the fact.

        return Response({
            'membership_id': membership.pk,
            'commission_rate_percent': str(membership.commission_rate_percent),
        })
