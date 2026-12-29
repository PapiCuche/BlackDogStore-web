"""
The checkout domain, shared by both surfaces.

TWO TRANSPORTS, ONE SET OF COMMERCIAL RULES (DEC-API-002).

  BROWSER   `/api/payments/create-checkout-session/`  anonymous, session cart,
                                                      tenant from Host
  NATIVE    `/api/v1/customer/<slug>/checkout/`       Bearer, item intents in
                                                      the body, tenant from path

What differs is how a request identifies itself and where its items come from.
What must NOT differ is what a thing costs, whether there is stock for it, which
branch ships it, what the coupon is worth, and what an Order looks like
afterwards. Two copies of that would drift, and the drift would be a customer
charged one price by the web and another by the app.

So the surfaces keep their own authentication, their own tenant resolution and
their own input shape, and both funnel into the functions below.

⚠️  THE CLIENT IS NEVER A PRICING AUTHORITY. Nothing here reads a price, a
subtotal, a discount or a total from a request. Every figure is recomputed from
`Product.price` and `Coupon.discount_percent` at the moment of checkout.
"""
import logging
from dataclasses import dataclass, field
from datetime import timezone as dt_timezone
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import delivery_services, order_risk
from .company_settings import build_identity_snapshot
from .customer_services import link_order_to_customer
from .models import (
    BranchStock, Coupon, Order, OrderItem, PaymentTransaction, Product,
    assert_items_match_order,
)
from .payments import izipay, micuentaweb, reconcile
from .integrations import payments as payment_adapters
from .tenancy import company_fulfillment_branch, is_platform_admin

logger = logging.getLogger(__name__)

CENTS = Decimal('0.01')


def _cents(value: Decimal) -> Decimal:
    """
    Céntimos con MEDIA AL ALZA — la convención del proyecto, ahora también aquí.

    `quantize(CENTS)` a secas usa `ROUND_HALF_EVEN`, el redondeo bancario, que
    NO es el que usa el punto de venta (`pos_services._money`, media al alza).
    El mismo carrito con el mismo cupón podía costar un céntimo distinto según
    se comprara por la web o en el mostrador: medido, el 40 % de los subtotales
    diverge para algún porcentaje corriente, y con precios reales —S/ 129,90 al
    15 %— sale 19,48 en la web y 19,49 en la tienda.

    Convergen al alza y no a la baja porque media al alza es lo que la fase C2.1
    exige para todo importe, y porque redondear el DESCUENTO hacia arriba sólo
    puede bajar el total: ningún cliente paga más que antes por este cambio.
    """
    return Decimal(value).quantize(CENTS, rounding=ROUND_HALF_UP)


class CheckoutError(Exception):
    """
    A checkout that cannot proceed, with the answer already decided.

    Carries the HTTP status so both surfaces report the same failure the same
    way — an empty cart is a 400 on the web and must not become a 500 on mobile
    just because a different view caught it.
    """

    def __init__(self, detail: str, *, status_code: int = 400, errors=None, code: str = ''):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.errors = errors or []
        #: A word a client can tell this refusal by, for the few that have one.
        self.code = code

    def as_payload(self) -> dict:
        payload = {'detail': self.detail}
        if self.errors:
            payload['errors'] = self.errors
        if self.code:
            payload['code'] = self.code
        return payload


@dataclass(frozen=True)
class CheckoutLine:
    """
    One product and how many of it. The normalised form both surfaces reach.

    DC2 — or ONE device the cart holds (`unit`), at the price the buyer was
    shown when it was put in the cart (`unit_price`). Such a line is never
    merged with another: two devices of one variant may cost different things.
    """

    product: Product
    quantity: int
    unit: object = None
    unit_price: Decimal | None = None
    #: DC3 — sold «bajo pedido» against this supplier offer, at its commercial price.
    offer: object = None

    @property
    def price(self) -> Decimal:
        if self.offer is not None:
            return self.offer.commercial_price
        return self.unit_price if self.unit is not None else self.product.price


def merge_lines(lines: list[CheckoutLine]) -> list[CheckoutLine]:
    """
    Collapse repeated products into one line each — Phase 0.3 / P0-E.

    WHY THIS IS CORRECTNESS AND NOT TIDINESS
    ----------------------------------------
    `inventory_services.record_sale_stock_movements` is idempotent per
    `(order, product)`, and that guard is what makes a replayed notification
    safe. It cannot tell a replay from an order that genuinely carries two lines
    of one product: it writes the exit for the first and skips the second. Six
    units charged, three decremented.

    The guard is not the defect and must not be weakened. What has to be
    impossible is the duplicate line — so every surface merges before it
    validates, prices or persists anything.

    The native checkout already summed repeated slugs and the POS already merged
    repeated ids, each for this reason and each in its own way. The browser
    checkout did neither: it turned every cart row into its own line.

    GROUPED BY PRIMARY KEY, deliberately. Two ORM instances of the same row are
    the same product; grouping by object identity would merge nothing, and
    grouping by name or slug would merge things that are not the same article.

    Order is preserved — first appearance wins — so a shopper reading their own
    basket back sees it in the order they built it.
    """
    merged: dict[int, int] = {}
    first_seen: dict[int, Product] = {}
    devices: dict[int, CheckoutLine] = {}
    order: list = []
    for line in lines:
        if line.unit is not None:
            # A device is its own line, once.
            if line.unit.pk not in devices:
                devices[line.unit.pk] = line
                order.append(('unit', line.unit.pk))
            continue
        if line.offer is not None:
            # DC3 — an on-order line is its own line (a cart holds one per product).
            devices[('offer', line.product.pk)] = line
            order.append(('unit', ('offer', line.product.pk)))
            continue
        key = line.product.pk
        if key not in first_seen:
            first_seen[key] = line.product
            order.append(('product', key))
        merged[key] = merged.get(key, 0) + line.quantity
    return [
        devices[key] if kind == 'unit' else CheckoutLine(product=first_seen[key], quantity=merged[key])
        for kind, key in order
    ]


def lines_from_cart(company, branch, session_key, cart_items) -> list[CheckoutLine]:
    """
    The browser cart as checkout lines. DC2: a product the web sells by unit
    becomes one line per device THIS cart holds, at its frozen price.

    Checked again here, because time passed since the cart was filled: the
    hold must still be this cart's, unexpired, in the branch that ships, and
    the device's price must still be the one the buyer saw. A changed price
    is not charged silently: the hold takes the new price and the buyer is
    told before anything is created.
    """
    from . import unit_hold_services, used_unit_services

    from . import supply_services

    unit_hold_services.release_expired(company=company)
    lines, errors = [], []
    for item in cart_items:
        product = item.product
        if item.supply_origin == item.SUPPLY_SUPPLIER:
            # DC3 — taken «bajo pedido»: the offer that covers it NOW, at its price.
            offer = supply_services.offer_for_line(product, item.quantity)
            if offer is None:
                errors.append(f'{product.name} ya no está disponible bajo pedido en esa cantidad.')
                continue
            lines.append(CheckoutLine(product=product, quantity=item.quantity, offer=offer))
            continue
        if not product.sells_by_unit:
            lines.append(CheckoutLine(product=product, quantity=item.quantity))
            continue
        held = list(unit_hold_services.held_units(session_key, company, product=product))
        if not held:
            errors.append(f'Tu reserva de {product.name} venció. Vuelve a agregarlo al carrito.')
            continue
        for unit in held:
            if branch is None or unit.branch_id != branch.pk:
                errors.append(f'{product.name} ya no está disponible.')
                continue
            current = unit_hold_services.price_for(unit, product)
            if current is None:
                errors.append(f'{product.name} ya no está disponible.')
                continue
            if used_unit_services.web_problems(unit):
                # USED-READY-01 — held, and since then withdrawn (inspection, publication or its last real photo):
                # the web no longer sells it. Told before any order or payment exists.
                errors.append(f'{product.name} ya no está disponible.')
                continue
            if current != unit.hold_price:
                type(unit).objects.filter(pk=unit.pk).update(hold_price=current)
                errors.append(
                    f'El precio de {product.name} cambió a {current}. Revisa tu carrito antes de pagar.'
                )
                continue
            lines.append(CheckoutLine(product=product, quantity=1, unit=unit, unit_price=unit.hold_price))
    if errors:
        raise CheckoutError('Problemas con el carrito.', errors=errors, code='cart_changed')
    return lines


@dataclass
class CheckoutPricing:
    subtotal: Decimal
    discount_amount: Decimal
    total: Decimal
    # Applied to each line when a per-line view of the basket is needed, so the discount is
    # distributed across the basket rather than shown as a phantom extra line.
    discount_multiplier: Decimal
    coupon: Coupon | None = None


@dataclass
class CustomerDetails:
    """
    The commercial fields a buyer supplies, already validated by the surface.

    A plain container on purpose: the two surfaces validate with different
    serializers (the browser sends `session_key`, the app does not) but the
    business needs exactly these facts either way.
    """

    name: str
    email: str
    phone: str
    document_type: str
    document_number: str
    delivery_method: str
    receipt_type: str
    accepted_terms: bool
    accepted_warranty_policy: bool
    address_line: str = ''
    city: str = ''
    district: str = ''
    reference: str = ''
    notes: str = ''


@dataclass
class IdempotencyStamp:
    """What makes a native checkout replay-safe. Absent for the browser."""

    key: str
    fingerprint: str


def resolve_fulfillment_branch(company):
    """
    Which branch sells this order, decided ONCE.

    Resolved from the company's configuration, never from the request: a
    customer has no branch picker and must not acquire one by editing a payload.

    No branch means no sale. A company that has not said where it ships from
    cannot take an online order, and saying so beats shipping from a shop that
    does not know it sold anything.
    """
    branch = company_fulfillment_branch(company)
    if branch is None:
        raise CheckoutError(
            'La tienda no tiene una sucursal de despacho configurada. Inténtelo más tarde.',
        )
    return branch


def resolve_lines_from_intents(company, intents) -> list[CheckoutLine]:
    """
    Turn `[{slug, quantity}]` into products of THIS company.

    The native counterpart of loading a session cart. Resolution is scoped to
    the company first, so a slug belonging to another tenant matches nothing
    rather than matching and then being filtered — and a product id is never
    accepted at all, because an id is guessable across tenants and a slug that
    resolves inside the wrong company simply does not exist.
    """
    if not intents:
        raise CheckoutError('El carrito está vacío.')

    wanted = {}
    for intent in intents:
        slug = (intent.get('product_slug') or '').strip()
        quantity = int(intent.get('quantity') or 0)
        if not slug:
            raise CheckoutError('Hay un producto sin identificar en el carrito.')
        # A slug repeated across lines is one basket entry, not two. Summing is
        # what the shopper meant; taking the last would silently drop the first.
        wanted[slug] = wanted.get(slug, 0) + quantity

    # From what the web SELLS, not from everything the company keeps: a slug
    # of a product that is internal stock only — or switched off — must answer
    # exactly like one that does not exist. Resolving it and refusing it later
    # by name told whoever guessed a slug what the shop has in the back.
    from .tenancy import company_storefront_products

    products = {
        product.slug: product
        for product in company_storefront_products(company).filter(slug__in=list(wanted))
    }

    lines = []
    missing = []
    for slug, quantity in wanted.items():
        product = products.get(slug)
        if product is None:
            missing.append(slug)
            continue
        if product.sells_by_unit:
            # DC2 — the app has no cart that holds a device yet. Refused by
            # name rather than sold as «one of them».
            raise CheckoutError(
                'Algunos productos se compran eligiendo el equipo en la tienda web.',
                errors=[f'{product.name} se compra eligiendo el equipo en la tienda web.'],
                code='unit_required',
            )
        lines.append(CheckoutLine(product=product, quantity=quantity))

    if missing:
        # Named rather than counted: the app has to tell the shopper WHICH line
        # to remove, and a slug is not a secret — they just sent it.
        raise CheckoutError(
            'Algunos productos ya no están disponibles.',
            errors=[f'Producto no disponible: {slug}.' for slug in sorted(missing)],
        )

    return lines


def _line_price(line: CheckoutLine):
    """The price a line would be charged at, as a Decimal, or None when it has none."""
    price = line.price
    if price is None:
        return None
    try:
        return price if isinstance(price, Decimal) else Decimal(str(price))
    except ArithmeticError:
        return None


def validate_lines_and_subtotal(branch, lines: list[CheckoutLine]) -> Decimal:
    """
    Check every line against the FULFILLMENT BRANCH and price it.

    Stock is never read from `Product.inventory`: buying 5 must fail when the
    shipping branch holds 2, even if the company holds 20 across its other
    shops. The storefront already shows the branch figure, so the two agree.

    Every problem is collected before answering. Fixing a basket one rejection
    at a time is a miserable way to buy something.
    """
    if not lines:
        raise CheckoutError('El carrito está vacío.')

    # Merged FIRST. Checking each line on its own asked "is 3 available?" twice
    # of a shelf holding 5 and answered yes both times, selling six. Stock is a
    # property of the product, so the question has to be asked once per product,
    # about the total.
    lines = merge_lines(lines)

    stock = {
        row.product_id: row.quantity
        for row in BranchStock.objects.filter(
            branch=branch, product_id__in=[line.product.id for line in lines],
        )
    }

    from .stock_unit_services import has_usable_price

    errors = []
    subtotal = Decimal('0.00')
    for line in lines:
        product = line.product
        # Not active, or no longer offered on the web: it could be in a cart
        # from before. The same sentence for both — why is the shop's business.
        if not product.is_sold_online:
            errors.append(f'{product.name} ya no está disponible.')
            continue
        if line.quantity <= 0:
            errors.append(f'Cantidad inválida para {product.name}.')
            continue
        # SEC-MONEY-01 — a line with no real price is not for sale (the till's INV-FAST-B, on the web and the
        # app): catalogue loads create variants at 0.00 until somebody prices them, and priced here such a line
        # would be charged nothing. Said like any other product the shop no longer offers.
        if not has_usable_price(_line_price(line)):
            errors.append(f'{product.name} ya no está disponible.')
            continue
        if line.unit is not None:
            # The device is already off the shelf, held for this cart
            # (`lines_from_cart` checked it): the shelf count does not include it.
            subtotal += line.price
            continue
        if line.offer is not None:
            # DC3 — on order: the offer must still cover the whole line. The
            # shelf is not asked; nothing will be taken from it.
            from . import supply_services

            if supply_services.offer_for_line(product, line.quantity) is None:
                errors.append(f'{product.name} ya no está disponible bajo pedido en esa cantidad.')
                continue
            subtotal += line.price * line.quantity
            continue
        if product.sells_by_unit:
            errors.append(f'{product.name} se compra eligiendo el equipo en la tienda web.')
            continue
        available = stock.get(product.id, 0)
        if product.is_serialized and product.condition_line == Product.CONDITION_USED:
            # USED-UNIT-OWN-GATE-01 — a used product sold by quantity (no model: the payment sets devices aside) has
            # for sale only the devices it may take: priced and approved (`used_unit_services.till_sellable_q`), the
            # same set the payment picks from. An unpriced sibling is not offered, and stops nobody.
            from .used_unit_services import till_sellable_units

            available = min(available, till_sellable_units(branch, product).count())
        if available < line.quantity:
            errors.append(
                f'Stock insuficiente para {product.name}. '
                f'Disponible: {available}, solicitado: {line.quantity}.'
            )
            continue
        subtotal += product.price * line.quantity

    if errors:
        raise CheckoutError('Problemas con el carrito.', errors=errors)

    return subtotal


def price_checkout(company, subtotal: Decimal, coupon_code: str = '') -> CheckoutPricing:
    """
    Apply the coupon and produce the definitive figures.

    The coupon is looked up WITHIN the company. Two tenants may run the same
    code, and honouring another company's discount is both a leak and a
    financial error.
    """
    from django.utils import timezone

    code = (coupon_code or '').upper().strip()
    if not code:
        return CheckoutPricing(
            subtotal=subtotal,
            discount_amount=Decimal('0.00'),
            total=_cents(subtotal),
            discount_multiplier=Decimal('1.0'),
        )

    coupon = Coupon.objects.filter(company=company, code=code, is_active=True).first()
    if coupon is None:
        raise CheckoutError('Cupón no válido o inactivo.')
    if coupon.expires_at and coupon.expires_at < timezone.now():
        raise CheckoutError('El cupón ha expirado.')

    multiplier = (Decimal('100') - Decimal(str(coupon.discount_percent))) / Decimal('100')
    discount = _cents(subtotal * (1 - multiplier))
    return CheckoutPricing(
        subtotal=subtotal,
        discount_amount=discount,
        total=_cents(subtotal - discount),
        discount_multiplier=multiplier,
        coupon=coupon,
    )


def _tax_snapshot_fields(company, total, subtotal, discount_amount) -> dict:
    """
    Los campos tributarios de una venta nueva, listos para `Order(**...)`.

    Delega en la ÚNICA autoridad de cálculo. Si esto hiciera su propia
    aritmética habría dos formas de descomponer una venta —ésta y la del punto
    de venta— y un día darían números distintos para la misma compra.
    """
    from .company_settings import get_company_settings
    from .tax_services import breakdown_from_total

    settings_row = get_company_settings(company)
    currency = (getattr(settings_row, 'currency', '') or 'PEN')
    result = breakdown_from_total(
        total=total, subtotal=subtotal, discount_amount=discount_amount,
        currency=currency, company=company,
    )
    return {
        'currency': result.currency,
        'subtotal_amount': result.subtotal,
        'taxable_amount': result.taxable_amount,
        'tax_amount': result.tax_amount,
        'tax_rate': result.tax_rate,
        'tax_treatment': result.tax_treatment,
    }


def create_pending_order(
    *,
    company,
    branch,
    lines: list[CheckoutLine],
    pricing: CheckoutPricing,
    details: CustomerDetails,
    actor=None,
    order_user=None,
    cart_session_key: str = '',
    idempotency: IdempotencyStamp | None = None,
    request=None,
) -> Order:
    """
    Write the Order, its items and its CRM link, in one transaction.

    NOTHING IS CONSUMED HERE. The cart is not cleared and stock is not
    decremented: payment has not happened yet, and an order that never gets paid
    must not have cost anyone their basket or the shop its inventory. Both
    happen when the gateway's notification confirms.

    `order_user` is separate from `actor` on purpose. `actor` is who performed
    the action (used as `created_by` on a new CRM record); `order_user` is who
    the order BELONGS to. The browser surface has neither for a guest; the
    native surface always has both, and they are the same person.

    `request` is the one the buyer made, when there is one. It is read for one
    thing: where the order came from, for its assessment (`order_risk`).
    """
    # Merged here too, not only in validation. This function is the last point
    # before the lines become rows, and it is reached by every surface, so a
    # caller that skipped validation — or a future one — still cannot persist two
    # lines of one product. Merging an already-merged basket is a no-op, so
    # doing it in both places costs nothing and removes the need to remember.
    lines = merge_lines(lines)

    with transaction.atomic():
        order = Order.objects.create(
            company=company,
            fulfillment_branch=branch,
            # Freeze WHO IS SELLING, right now. Every document this order ever
            # produces reads its identity from here, so a business that is later
            # renamed cannot rewrite what a receipt from months ago says.
            company_snapshot=build_identity_snapshot(company, branch),
            user=order_user,
            customer_name=details.name,
            customer_email=details.email,
            total=pricing.total,
            discount_amount=pricing.discount_amount,
            coupon_code=pricing.coupon.code if pricing.coupon else '',
            # EL DESGLOSE SE CONGELA CON LA VENTA, igual que la identidad de
            # arriba y por el mismo motivo: el reparto del 18 % entre IGV e IPM
            # cambia cada año hasta 2029, y este documento tiene que seguir
            # diciendo lo que dijo. `total` no se altera — el desglose sale de
            # él, porque los precios del catálogo ya llevan el impuesto dentro.
            **_tax_snapshot_fields(company, pricing.total, pricing.subtotal,
                                   pricing.discount_amount),
            cart_session_key=cart_session_key,
            status=Order.Status.PENDING_PAYMENT,
            paid=False,
            customer_phone=details.phone,
            document_type=details.document_type,
            document_number=details.document_number,
            delivery_method=details.delivery_method,
            address_line=details.address_line,
            city=details.city,
            district=details.district,
            reference=details.reference,
            notes=details.notes,
            receipt_type=details.receipt_type,
            accepted_terms=details.accepted_terms,
            accepted_warranty_policy=details.accepted_warranty_policy,
            idempotency_key=idempotency.key if idempotency else None,
            idempotency_fingerprint=idempotency.fingerprint if idempotency else '',
        )

        # Belt and braces: the queryset already guarantees this, but the
        # invariant is asserted before writing rather than trusted.
        assert_items_match_order(order, [line.product for line in lines])

        # Best-effort BY DESIGN: `link_order_to_customer` swallows its own
        # failures and leaves `order.customer` null, because a problem in the
        # CRM must never cost a sale. Matching is the account or the validated
        # document — never a resemblance, never an email.
        link_order_to_customer(order, actor=actor)

        from . import supply_services

        over_stock_allowed = supply_services.web_allows_on_order_over_stock(company.pk)
        # ORDERITEM-SNAPSHOT-01 — what each line sells, frozen with it.
        from . import order_line_snapshot

        snapshots = order_line_snapshot.fields_for_lines([(line.product, line.unit) for line in lines])
        for line, snapshot in zip(lines, snapshots):
            # Owner, 2026-10-15 — an on-order line the shelf covers when the
            # order is written is the buyer's explicit choice ONLY where the
            # company lets the web offer it: then the page told them, and it is
            # said on the line and in the audit, never a silent switch. With
            # the switch off the cart only takes «Bajo pedido» while the shelf
            # cannot cover it, so a shelf that covers it now means stock arrived
            # afterwards — nobody chose the supplier over stock (integration
            # review of PR #123, P3): no flag, no audit, the line says why.
            own = supply_services.own_stock(line.product, branch) if line.offer is not None else 0
            covered = line.offer is not None and own >= line.quantity
            chosen = covered and over_stock_allowed
            if chosen:
                choice = {'supply_chosen_over_stock': True,
                          'supply_choice_reason': supply_services.WEB_OVER_STOCK_REASON}
            elif covered:
                choice = {'supply_choice_reason': supply_services.WEB_TAKEN_WHILE_EMPTY_REASON}
            else:
                choice = {}
            item = OrderItem.objects.create(
                order=order,
                product=line.product,
                quantity=line.quantity,
                price=line.price,
                stock_unit=line.unit,
                **snapshot,
                # DC3 — origin, offer, lead time and agreed cost, frozen now.
                **(supply_services.line_snapshot(line.offer) if line.offer is not None else {}),
                **choice,
            )
            if chosen:
                supply_services.over_stock_audit(action='web_on_order_over_stock', order=order, line=item,
                                                 own=own, reason=supply_services.WEB_OVER_STOCK_REASON)
        held = [line.unit for line in lines if line.unit is not None]
        if held:
            # DC2 — the devices are this order's now, and stay held while it can be paid.
            from . import unit_hold_services

            unit_hold_services.bind_to_order(held, order, cart_session_key)

        # CLIENT-SEC-01. Every order made online is assessed as it is made, in
        # this transaction, so the two exist together or not at all. ADVICE: it
        # decides nothing about this sale, and it cannot fail it — `assess`
        # swallows its own failures and then the order simply has no assessment.
        order_risk.assess(order, request)

        # DELIVERY-01. The order's delivery as a record of its own, copied from
        # the columns just written above — which stay the ones documents,
        # e-mails and this contract read. Like the assessment, it cannot fail
        # the sale: without it the order simply has no record yet.
        delivery_services.snapshot_for_order(order)

    return order


@dataclass(frozen=True)
class PaymentSession:
    """
    Everything the browser needs to render the gateway's form — and nothing else.

    Every field here is public by the provider's own documentation: the merchant
    code, the RSA public key and a session token minted for ONE transaction. The
    API key and the hash key are not in this object and never reach a response;
    that is the whole point of it being a declared shape rather than an ad-hoc
    dict a view assembles.

    `environment` is a NAME, not a URL. The frontend holds the two official SDK
    addresses and picks by name, so no script source ever travels as data and a
    tampered response cannot point the page at someone else's script.
    """

    transaction_id: str
    order_number: str
    authorization: str
    environment: str
    merchant_code: str
    public_key: str
    config: dict
    # Which of the two official products opened this payment. The browser
    # draws ONE form, the one this names.
    provider: str = izipay.PROVIDER
    # Mi Cuenta Web only: the `formToken` of this one payment.
    form_token: str = ''


def active_payment_provider() -> str:
    """
    The ONE gateway product this installation charges with, right now.

    Decided by the console (Configuración › Integraciones › Pagos) when a master
    has activated a payment provider there, and by `PAYMENT_PROVIDER` otherwise.
    """
    return payment_adapters.active_code()


#: What a buyer is told while the shop's gateway is still being tested.
PAYMENT_NOT_YET = 'El pago en línea todavía no está disponible en esta tienda.'


def require_payment_provider_configured(buyer=None):
    """
    Load the gateway credentials, or refuse the checkout before creating an order.

    Checked FIRST, deliberately. Creating a pending order and only then finding
    out there is no gateway leaves a row nobody can pay and a buyer looking at an
    error, every single time, until someone sets the variable.

    TEST KEYS ARE NOT FOR BUYERS. While what charges is a TEST configuration —
    put in the console or read from the server's environment, it is the same
    shop — only a platform master opens a payment: the same people, and the
    only ones, who can configure the gateway, because they are who has to try
    it. Anybody else is told online payment is not available yet, here, before
    an order exists and before the gateway hears anything. `buyer` is the user
    of the request; nobody (the default) is a buyer. The one exception is an
    installation that says TEST payments are for everybody
    (`PAYMENTS_PUBLIC_TEST`): the test suite, a developer's machine.
    """
    provider = active_payment_provider()
    adapter = payment_adapters.adapter(provider)
    if adapter is None:
        # A typo here must not fall back to «the usual one»: the operator said
        # which gateway holds the money, and it is not one this code knows.
        logger.error('PAYMENT_PROVIDER no es un proveedor conocido: %r', provider[:32])
        raise CheckoutError(
            'La pasarela de pago no está configurada.', status_code=500,
        )
    if payment_adapters.paused():
        # A master stopped new payments. Nobody opens one — not a master either —
        # while the ones already open are still being confirmed.
        raise CheckoutError(PAYMENT_NOT_YET, status_code=503, code='payment_paused')
    try:
        credentials = adapter.load_credentials()
    except payment_adapters.ERRORS as exc:
        # The operator needs the detail; it names variables, never values.
        logger.error('Pasarela de pago mal configurada: %s', exc)
        raise CheckoutError(
            'La pasarela de pago no está configurada.', status_code=500,
        )
    if payment_adapters.test_keys_not_for_buyers(credentials) and not is_platform_admin(buyer):
        raise CheckoutError(PAYMENT_NOT_YET, status_code=503, code='payment_test_only')
    return credentials


def build_payment_config(
    order: Order,
    *,
    credentials: izipay.IzipayCredentials,
    transaction_id: str,
    order_number: str,
) -> dict:
    """
    The provider's view of this payment, assembled entirely from the database.

    THE AMOUNT IS `Order.total`, quantised once, as a string. Not a sum of line
    prices recomputed here — that is the arithmetic that produces a figure a
    cent away from the order for a basket of three items at 33.333, and then a
    notification that fails the equality check for a payment that was perfectly
    fine.

    The buyer's own name, e-mail and document go in the billing block because
    the gateway requires them to authorise. Nothing is read from the request:
    every value comes off the Order that was already validated.
    """
    config = {
        'transactionId': transaction_id,
        # `pay` — a single immediate charge. NOT `register` or a token flow:
        # this project stores no cards, so there is no PCI surface to defend.
        'action': 'pay',
        'merchantCode': credentials.merchant_code,
        'order': {
            'orderNumber': order_number,
            'currency': credentials.currency,
            'amount': izipay.format_amount(order.total),
            # 'AT' as shown in every official example for an immediate
            # authorisation.
            'processType': 'AT',
            'merchantBuyerId': str(order.customer_id or order.pk),
            # Epoch milliseconds. The exact format is not stated on any
            # server-rendered page of the official documentation; this matches
            # the shape of every published example, and is one of the values to
            # confirm against sandbox.
            'dateTimeTransaction': str(
                int(timezone.now().astimezone(dt_timezone.utc).timestamp() * 1000)
            ),
        },
        'billing': {
            'firstName': (order.customer_name or '').strip()[:60] or 'Cliente',
            'lastName': '',
            'email': order.customer_email or '',
            'phoneNumber': order.customer_phone or '',
            'street': order.address_line or '',
            'city': order.city or '',
            'state': order.district or '',
            'country': 'PE',
            'postalCode': '',
            'documentType': (order.document_type or '').upper(),
            'document': order.document_number or '',
        },
    }
    # Told per transaction when we have a public address for it; otherwise the
    # merchant panel holds it. Either way the endpoint trusts the signature and
    # not the route the message took.
    ipn_url = credentials.ipn_url if credentials.ipn_url is not None else settings.IZIPAY_IPN_URL
    if ipn_url:
        config['urlIPN'] = ipn_url
    return config


def start_payment_attempt(order: Order, *, credentials) -> PaymentSession:
    """
    Open ONE attempt to charge this order.

    A row first, then the network call. The `PaymentTransaction` is what a later
    notification is resolved by, so it has to exist before anything can arrive
    about it — the reverse order leaves a window in which a genuine, correctly
    signed notification refers to an attempt this database has never heard of.

    NOTHING IS DECREMENTED HERE. No stock, no cart, no order status. Creating a
    payment attempt is asking a question, and the answer only arrives, verified,
    at the notification endpoint.

    A NEW `order_number` EVERY TIME. Izipay rejects a repeated one (P69), so a
    buyer retrying after a decline needs a fresh one, and the previous attempt
    keeps its own record of having been declined.

    WHICH GATEWAY is decided by the credentials that were loaded, and those by
    the active payment provider: one product per installation, never a mix.
    """
    # DC2 review — an order whose devices another checkout of the same cart
    # took (a later one that may still be paid, or any paid one) is not
    # charged: its devices are not its own any more.
    from . import unit_hold_services

    later = unit_hold_services.superseded_lines(order)
    if later:
        paid = [row for row in later.values() if row.status == Order.Status.PAID]
        if paid:
            winner = min(paid, key=lambda row: row.pk)
            detail = f'Los equipos de este pedido ya se pagaron en el pedido #{winner.pk} del mismo carrito.'
        else:
            winner = max(later.values(), key=lambda row: row.pk)
            detail = f'Este pedido fue reemplazado por el pedido #{winner.pk} del mismo carrito. Paga ese pedido.'
        raise CheckoutError(detail, status_code=409, code='order_superseded')
    _refuse_withdrawn_units(order)
    return payment_adapters.adapter_for(credentials).start_attempt(order, credentials)


def _refuse_withdrawn_units(order: Order) -> None:
    """
    USED-UNIT-OWN-GATE-01 — a device of this order that is no longer for sale (its price removed, its inspection no
    longer approved: `used_unit_services.payment_refusal`) is not charged for: the payment is not opened, so no money
    is captured for a device the payment would then refuse to sell. Only the order's own devices are read; a sibling
    of the same variant blocks nothing.

    Unlike «not now» (a gateway that changed, payments paused), this order can never be paid as it is: it FAILS, as
    a payment that could not open does (`mark_payment_failure`), and the withdrawn devices go back to the shelf at
    once (`unit_hold_services.release_withdrawn_from_order`). The order's other devices stay the cart's, as after any
    failed payment, so the buyer checks out again without the withdrawn one.
    """
    from . import unit_hold_services
    from .models import StockUnit
    from .used_unit_services import payment_refusal

    withdrawn = []
    for unit in StockUnit.objects.filter(
        pk__in=order.items.exclude(stock_unit=None).values('stock_unit_id'),
    ).select_related('product').order_by('pk'):
        refusal = payment_refusal(unit)
        if refusal:
            withdrawn.append((unit, refusal))
    if not withdrawn:
        return
    unit, refusal = withdrawn[0]
    detail = (f'Un equipo de este pedido ({unit.product.name}) {refusal}: ya no se vende. '
              'Revisa tu carrito y vuelve a comprar.')
    with transaction.atomic():
        mark_payment_failure(order, detail)
        for unit, _refusal in withdrawn:
            unit_hold_services.release_withdrawn_from_order(unit, order)
    raise CheckoutError(detail, status_code=409, code='unit_withdrawn')


def _open_attempt(order: Order, credentials, *, provider: str, transaction_id: str,
                  order_number: str) -> PaymentTransaction:
    """
    Write down ONE attempt, against the gateway that charges at this instant.

    UNDER THE LOCK A CHANGE OF GATEWAY TAKES. The credentials were loaded when
    the checkout began; a master may have switched product, shop or environment
    since. Holding the lock, they are compared with what charges now: if that
    moved, no attempt is written and the buyer is asked to try again — an
    attempt opened under a gateway that is no longer listening is a payment
    nobody would ever hear about. And an attempt that IS written is one the next
    change will find and wait for.

    The attempt keeps which side of the gateway it was opened against, and
    into whose account: an answer about it is only believed with those same
    two still configured.
    """
    with transaction.atomic():
        payment_adapters.lock_configuration(exclusive=False)
        if payment_adapters.paused():
            # Paused between the start of this checkout and now.
            raise CheckoutError(PAYMENT_NOT_YET, status_code=503, code='payment_paused')
        if not payment_adapters.still_charging(credentials):
            raise CheckoutError(
                'La pasarela de pago acaba de cambiar. Vuelve a intentarlo.', status_code=409,
                code='payment_gateway_changed',
            )
        return PaymentTransaction.objects.create(
            order=order,
            provider=provider,
            transaction_id=transaction_id,
            order_number=order_number,
            amount=_cents(order.total),
            currency=credentials.currency,
            status=PaymentTransaction.Status.PENDING,
            environment=payment_adapters.environment_of(credentials),
            shop=payment_adapters.shop_of(credentials),
        )


def _start_izipay_attempt(order: Order, credentials: izipay.IzipayCredentials) -> PaymentSession:
    """The step for «SDK web / Checkout»: a row first, then the session token."""
    transaction_id = izipay.new_transaction_id()
    order_number = izipay.new_order_number()

    attempt = _open_attempt(
        order, credentials, provider=izipay.PROVIDER, transaction_id=transaction_id, order_number=order_number,
    )

    config = build_payment_config(
        order,
        credentials=credentials,
        transaction_id=transaction_id,
        order_number=order_number,
    )

    try:
        authorization = izipay.request_session_token(
            credentials=credentials,
            transaction_id=transaction_id,
            payload=config,
        )
    except izipay.IzipayError as exc:
        attempt.status = PaymentTransaction.Status.REJECTED
        attempt.failure_reason = str(exc)[:200]
        attempt.save(update_fields=['status', 'failure_reason'])
        raise CheckoutError(
            'No pudimos iniciar el pago. Vuelve a intentarlo.', status_code=502,
        )

    return PaymentSession(
        transaction_id=transaction_id,
        order_number=order_number,
        authorization=authorization,
        environment=credentials.environment,
        merchant_code=credentials.merchant_code,
        public_key=credentials.public_key,
        config=config,
    )


def _start_micuentaweb_attempt(
    order: Order, credentials: micuentaweb.MiCuentaWebCredentials,
) -> PaymentSession:
    """
    The same step for «Mi Cuenta Web»: a row first, then `Charge/CreatePayment`.

    ONE identifier, the `orderId`. It is what the gateway echoes inside the
    signed notification, so it is what the attempt is found by; it is new for
    every attempt, so a retry after a decline never reuses a closed one.

    The amount sent is `Order.total`. The buyer's e-mail goes with it because
    the gateway asks for it; no card data exists on this side to send.
    """
    # ANOTHER FORM FOR AN ORDER THAT ALREADY HAS ONE. An earlier attempt whose
    # form can still charge may have been paid a moment ago, its notification
    # still on the way or lost: a second form would be a second charge. The
    # gateway is asked first. Paid: there is nothing left to charge. Cannot be
    # asked: no second form until it can.
    if reconcile.open_forms(order) >= reconcile.MAX_OPEN_FORMS:
        # Each form that can still charge is a question to the gateway before
        # the next one. An order does not need more than a few; beyond that
        # nothing is asked and nothing is opened.
        raise CheckoutError(
            'Este pedido ya tiene varios formularios de pago abiertos. Termina uno de ellos o vuelve a '
            'intentarlo en unos minutos.', status_code=409, code='too_many_payment_attempts',
        )
    earlier = reconcile.earlier_attempts(order, credentials)
    if earlier == 'paid':
        raise CheckoutError('Este pedido ya está pagado.', status_code=409, code='order_already_paid')
    if earlier == 'unknown':
        raise CheckoutError(
            'Hay un pago de este pedido que todavía no se pudo comprobar. Vuelve a intentarlo en unos minutos.',
            status_code=409, code='payment_in_progress',
        )

    order_id = micuentaweb.new_order_id()

    attempt = _open_attempt(
        order, credentials, provider=micuentaweb.PROVIDER, transaction_id=order_id, order_number=order_id,
    )

    try:
        form_token = micuentaweb.create_payment(
            credentials=credentials,
            order_id=order_id,
            amount=attempt.amount,
            customer_email=order.customer_email or '',
        )
    except micuentaweb.MiCuentaWebError as exc:
        attempt.status = PaymentTransaction.Status.REJECTED
        attempt.failure_reason = str(exc)[:200]
        attempt.save(update_fields=['status', 'failure_reason'])
        raise CheckoutError(
            'No pudimos iniciar el pago. Vuelve a intentarlo.', status_code=502,
        )

    return PaymentSession(
        transaction_id=order_id,
        order_number=order_id,
        authorization='',
        environment=credentials.environment,
        merchant_code=credentials.shop_id,
        public_key=credentials.public_key,
        config={},
        provider=micuentaweb.PROVIDER,
        form_token=form_token,
    )


def payment_session_payload(payment: PaymentSession) -> dict:
    """
    What a client may know to draw the gateway's form. PUBLIC VALUES ONLY.

    One shape per product, never the union: a browser told `provider:
    micuentaweb` gets a `form_token` and a public key, and none of the fields
    of the other SDK to be tempted to load it with.
    """
    return payment_adapters.adapter(payment.provider).session_payload(payment)


def mark_payment_failure(order: Order, message: str) -> None:
    """
    Record that this order could not be paid.

    `payment_error` is for an operator. The message handed to the buyer is
    written at the view, generic on purpose: a provider's error text can name
    internal endpoints and configuration.
    """
    # ORDER-CANCEL-01: only an order still waiting for its payment can fail
    # it. A paid or cancelled one is not rewritten by a failure to open a form.
    updated = Order.objects.filter(pk=order.pk, status=Order.Status.PENDING_PAYMENT, paid=False).update(
        status=Order.Status.FAILED, payment_error=(message or '')[:500])
    if updated:
        order.status = Order.Status.FAILED
        order.payment_error = (message or '')[:500]
