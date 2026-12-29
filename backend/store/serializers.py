import re
from decimal import Decimal

from django.utils.text import slugify
from rest_framework import serializers

from .models import (
    Category, Product, Order, OrderItem, CartItem, Review, Coupon,
    SalesNote, SalesNoteRemark, StockMovement,
    Branch, Company, Membership,
    CompanyArea, CompanyRole, MembershipRoleAssignment,
    BranchStock, InventoryCount, InventoryCountItem,
    Customer, normalize_customer_phone, normalize_document_number,
    StockTransfer, StockTransferItem,
    CompanySettings, InternalSequence,
 validate_asset_url,
)


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ['id', 'name', 'slug', 'image_url']


class PublicCategorySerializer(CategorySerializer):
    """
    The storefront's list of categories, in the shop's order.

    `show_on_home` travels so ONE request serves the menu (every active
    category) and the home page (the ones the shop chose to illustrate). It is
    a separate class so a product's nested `category` keeps its four fields.
    """

    class Meta(CategorySerializer.Meta):
        fields = CategorySerializer.Meta.fields + ['show_on_home']


class AdminCategorySerializer(CategorySerializer):
    """What the panel reads: every category, with how it is shown and how full it is."""

    product_count = serializers.IntegerField(read_only=True, default=0)

    class Meta(CategorySerializer.Meta):
        fields = CategorySerializer.Meta.fields + [
            'is_active', 'show_on_home', 'home_order', 'product_count',
        ]


class ReviewSerializer(serializers.ModelSerializer):
    """
    Reviews, read and written — Phase 0.3 / P0-D.

    THE ID IS A SELECTOR, NOT AN AUTHORITY
    --------------------------------------
    `product` is a writable relation on a ModelSerializer, and DRF resolves
    those against the model's FULL default queryset. Reading was already scoped
    by `storefront_products(request)`; writing was not, so a signed-in customer
    browsing shop A could put shop B's product id in the body and land a review
    on B's catalogue — visible to B's customers, counted in B's rating, written
    by somebody who had never seen the shop.

    The field's queryset is therefore narrowed to the products of the storefront
    the SERVER resolved. The client still sends an id, so the API contract is
    unchanged; what changed is the set that id is allowed to name.

    IT FAILS CLOSED WITHOUT A REQUEST
    ---------------------------------
    With no request in context there is no storefront, and the queryset becomes
    empty rather than global. A future caller who forgets the context gets a
    serializer that can write nothing, instead of one that can write anywhere —
    the failure is loud and local, not silent and cross-tenant.

    `author_name` IS DERIVED, NOT SUPPLIED
    --------------------------------------
    It used to be free text on an authenticated endpoint, which let anyone
    publish under the shop's own support name, or as another customer. The
    column stays,
    because reviews older than the login requirement carry a name and no user,
    and deleting that would destroy the only attribution they have. Going
    forward the name comes from the account (see `ReviewViewSet.perform_create`).
    """

    comment = serializers.CharField(max_length=2000, required=False, allow_blank=True)

    class Meta:
        model = Review
        fields = ['id', 'product', 'author_name', 'rating', 'comment', 'created_at']
        # `author_name` is read-only rather than absent so that existing
        # responses keep the field and old clients keep rendering it.
        read_only_fields = ['created_at', 'author_name']

    # One message for a product of another tenant AND for one that does not
    # exist. Two different answers would let a caller map another shop's
    # catalogue by watching which ids are refused differently.
    default_error_messages = {
        'does_not_exist': 'Producto no disponible en esta tienda.',
        'incorrect_type': 'Producto no disponible en esta tienda.',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .tenancy import storefront_products

        product = self.fields.get('product')
        if product is None or not hasattr(product, 'queryset'):
            return
        request = self.context.get('request')
        product.queryset = (
            storefront_products(request) if request is not None
            else Product.objects.none()
        )
        product.error_messages.update({
            'does_not_exist': self.default_error_messages['does_not_exist'],
            'incorrect_type': self.default_error_messages['incorrect_type'],
        })

    def validate_rating(self, value):
        if not 1 <= value <= 5:
            raise serializers.ValidationError('El rating debe ser entre 1 y 5.')
        return value


def serializer_siblings(serializer) -> list:
    """
    The other objects serialised next to `serializer`'s, so a batch read covers all of them at once: the instances of
    the list it is the child of, or — nested as the `product` of a row of a list (a cart) — that field of every row.
    Empty when there is no such list in hand (a nested `many=True` reads per row).
    """
    from django.db.models.manager import BaseManager

    def rows_of(instance):
        # A queryset is iterated as it is (its result cache is the one the list is serialising); a related manager is
        # asked `.all()`, as `ListSerializer.to_representation` does.
        return list(instance.all() if isinstance(instance, BaseManager) else instance or [])

    parent = getattr(serializer, 'parent', None)
    if isinstance(parent, serializers.ListSerializer):
        return rows_of(parent.instance)
    grand = getattr(parent, 'parent', None)
    if isinstance(grand, serializers.ListSerializer) and grand.instance is not None and serializer.source:
        return [getattr(row, serializer.source, None) for row in rows_of(grand.instance)]
    return []


def prime_variant_galleries(context, products) -> dict:
    """
    Reads, in ONE batch, the public gallery of every device variant among `products` that the response's context
    does not hold yet (`device_catalog.variant_galleries`), and keeps it there. Returns the context's cache. Called
    by whoever has the whole response's products in hand — a list of orders, one order, a cart — so that each line
    finds its picture already read (review of #408: no query per line).
    """
    from . import device_catalog

    cache = context.setdefault('_variant_galleries', {})
    wanted = {product.pk: product for product in products
              if isinstance(product, Product) and product.product_model_id and product.pk not in cache}
    if wanted:
        found = device_catalog.variant_galleries(list(wanted.values()))
        for pk in wanted:
            cache[pk] = found.get(pk)
    return cache


def unit_line_picture(photo: dict | None) -> dict:
    """
    UNIT-PHOTO-02 — the picture of a cart or an order line of a USED device: the public primary photo of THAT device,
    or none («Sin fotos de este equipo» — `image_scope: 'unit'`). Never its catalogue picture nor its colour's finish.
    """
    return {'image_url': photo['url'] if photo else '', 'images': [], 'image_pending': False, 'image_is_demo': False,
            'image_scope': 'unit'}


def prime_order_unit_photos(context, orders) -> dict:
    """
    UNIT-PHOTO-02 — `(order id, product id)` → the public primary photo of each device of that order's used line
    (None when the device has none), read once for every order of the response. The devices are the ones identified
    for the sale (`OrderUnit`) and the ones set aside for it (`StockUnit.order`).
    """
    from . import unit_media
    from .models import OrderUnit, StockUnit

    cache = context.setdefault('_order_unit_photos', {})
    done = cache.setdefault('_orders', set())
    fresh = [order for order in orders if order is not None and order.pk not in done]
    done.update(order.pk for order in fresh)
    # Only orders with a used line read anything (their prefetched `items`, as the serialiser reads them).
    wanted = {order.pk for order in fresh
              if any(item.product.condition_line == Product.CONDITION_USED for item in order.items.all())}
    if not wanted:
        return cache
    devices: dict[tuple[int, int], list[int]] = {}
    for order_id, product_id, unit_id in [
        *OrderUnit.objects.filter(order_id__in=wanted).order_by('pk').values_list('order_id', 'product_id', 'unit_id'),
        *StockUnit.objects.filter(order_id__in=wanted, product__condition_line=Product.CONDITION_USED)
        .order_by('pk').values_list('order_id', 'product_id', 'pk'),
    ]:
        seen = devices.setdefault((order_id, product_id), [])
        if unit_id not in seen:
            seen.append(unit_id)
    photos = unit_media.primary_photos([pk for ids in devices.values() for pk in ids])
    for key, ids in devices.items():
        cache[key] = [photos.get(pk) for pk in ids]
    return cache


def order_line_products(orders) -> list:
    """The products of every line of `orders` (their prefetched `items`, as the serialiser reads them)."""
    return [item.product for order in orders for item in order.items.all()]


class OrdersPrimingListSerializer(serializers.ListSerializer):
    """A list of orders: the pictures of every line of every order are read once, before any order is serialised."""

    def to_representation(self, data):
        from django.db.models.manager import BaseManager

        rows = list(data.all() if isinstance(data, BaseManager) else data)
        prime_variant_galleries(self.context, order_line_products(rows))
        prime_order_unit_photos(self.context, rows)
        return super().to_representation(rows)


#: UNIT-PHOTO-02 — what the SHOP shows of a USED variant: nothing of its own. It is sold device by device, and the only
#: picture of a used device is a public photo of THAT device (the cart and the order lines put it in place,
#: `unit_line_picture`) — never the variant's catalogue picture nor its colour's finish.
USED_VARIANT_PENDING = {'gallery': [], 'source': '', 'image_url': '', 'image_pending': True, 'image_is_demo': False}


def _for_shop(product, found):
    if product.condition_line == Product.CONDITION_USED:
        return dict(USED_VARIANT_PENDING)
    return found


def gated_image_url(context, product) -> str:
    """The picture the shop may show of `product`: a device variant's gated one (none of a used one), else its own."""
    if not product.product_model_id:
        return product.image_url
    found = _for_shop(product, prime_variant_galleries(context, [product]).get(product.pk))
    return found['image_url'] if found else ''


def public_variant_gallery(serializer, product, *, for_shop: bool = True) -> dict | None:
    """
    IMG-GATE-01 — what the shop shows of a DEVICE VARIANT (`device_catalog.variant_galleries`), read ONCE for every
    product being serialised in the same response (kept in the context: one batch for a list, a cart or a page).
    None for a product without a model: its pictures are unchanged.

    `for_shop` (UNIT-PHOTO-02): a used variant shows nothing of its own on the shop (`USED_VARIANT_PENDING`). The
    panel's publication check passes False: whether the variant HAS a public picture is the catalogue's rule
    (`product_publication`), not the shop's used-device rule.
    """
    if product is None or not product.product_model_id:
        return None
    cache = serializer.context.setdefault('_variant_galleries', {})
    if product.pk not in cache:
        prime_variant_galleries(serializer.context, [product, *serializer_siblings(serializer)])
    found = cache.get(product.pk)
    return _for_shop(product, found) if for_shop else found


def order_line_unit_photo(context, item) -> dict | None:
    """UNIT-PHOTO-02 — the public primary photo of the first device of a used order line (batched per response)."""
    photos = prime_order_unit_photos(context, [item.order]).get((item.order_id, item.product_id), [])
    return next((photo for photo in photos if photo), None)


def cart_unit_photos(serializer, instance) -> dict[int, dict]:
    """
    UNIT-PHOTO-02 — device id → its public primary photo, for every device THIS cart holds, read ONCE for the whole
    cart (every line of the response): one query whatever the number of lines.
    """
    from . import unit_hold_services, unit_media

    cache = serializer.context.setdefault('_cart_unit_photos', {})
    key = (instance.session_key, instance.product.company_id)
    if key not in cache:
        ids = list(unit_hold_services.held_units(instance.session_key, instance.product.company)
                   .filter(product__condition_line=Product.CONDITION_USED).values_list('pk', flat=True))
        cache[key] = unit_media.primary_photos(ids)
    return cache[key]


class ProductSerializer(serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    images = serializers.SerializerMethodField()
    average_rating = serializers.SerializerMethodField()
    review_count = serializers.SerializerMethodField()
    inventory = serializers.SerializerMethodField()

    # DC2 — added fields: which model it is a variant of (its slug), its line,
    # and whether the web sells it device by device.
    product_model = serializers.SerializerMethodField()
    condition_line = serializers.CharField(read_only=True)
    sells_by_unit = serializers.BooleanField(read_only=True)
    # DC3 — added: «Bajo pedido — entrega en N días» at this price, or null.
    # Only what the buyer may know: never the cost, the supplier or its quantity.
    on_order = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            'id', 'name', 'slug', 'description', 'price',
            'inventory', 'category', 'image_url', 'images', 'average_rating', 'review_count',
            'product_model', 'condition_line', 'sells_by_unit', 'on_order',
        ]

    def get_on_order(self, obj):
        from .supply_services import on_order_payload

        return on_order_payload(obj)

    def to_representation(self, instance):
        """
        IMG-GATE-01: a DEVICE VARIANT's `image_url` and `images` are what the shop may show of it — its own verified
        pictures, else the verified finish of its colour, else nothing — never an unverified or external picture nor
        another colour's photo (`device_catalog.variant_galleries`). It also says `image_pending` («Imagen
        pendiente») and `image_is_demo` («Imagen referencial»), as the cart always did. A product without a model is
        unchanged and carries neither key.
        """
        data = super().to_representation(instance)
        gated = public_variant_gallery(self, instance)
        if gated is not None:
            from .device_catalog import PUBLIC_IMAGE_KEYS

            data['image_url'] = gated['image_url']
            # Review of #408: each picture says whether it is a demo resource («Imagen referencial» on the page).
            # R25 IMAGE-CREDITS-01: and its credit (`image_credits`; None when its licence needs none).
            data['images'] = [{**{key: image[key] for key in PUBLIC_IMAGE_KEYS}, 'is_demo': image['is_demo'],
                               'credit': image.get('credit')} for image in gated['gallery']]
            data['image_pending'] = gated['image_pending']
            data['image_is_demo'] = gated['image_is_demo']
        return data

    def get_product_model(self, obj):
        model = obj.product_model if obj.product_model_id else None
        return model.slug if model is not None and model.is_published_online else None

    def get_images(self, obj):
        # `image_url` sigue siendo la principal; esto es la galería completa.
        # `.all()` usa el prefetch de las vistas de catálogo.
        if obj.product_model_id:
            return []       # IMG-GATE-01: a device variant's gallery is the gated one (`to_representation`)
        from .product_media import public_payload
        return [public_payload(image) for image in obj.images.all()]

    def get_inventory(self, obj):
        """
        SELLABLE units on this storefront — the fulfillment branch's stock.

        The field name is unchanged because every storefront page, the cart and
        the product detail already read `inventory`; renaming it would break the
        public API for a rename. What it MEANS changed in Phase 2D: it is what
        checkout can actually deliver, not the company-wide total.

        Three sources, most specific first:
          1. the `available_stock` annotation from tenancy.storefront_products();
          2. a `storefront_branch` in the serializer context, for the cart and
             order paths that hold a few objects rather than a page of them;
          3. `Product.inventory`, the compatibility aggregate — reached only
             from contexts with no storefront at all (admin nesting, tests).
        """
        annotated = getattr(obj, 'available_stock', None)
        if annotated is not None:
            return annotated

        branch = self.context.get('storefront_branch')
        if branch is not None:
            from .models import BranchStock
            row = BranchStock.objects.filter(branch=branch, product=obj).first()
            return row.quantity if row else 0

        return obj.inventory

    def get_average_rating(self, obj):
        reviews = obj.reviews.all()
        if not reviews.exists():
            return None
        return round(sum(r.rating for r in reviews) / reviews.count(), 1)

    def get_review_count(self, obj):
        return obj.reviews.count()


class CouponSerializer(serializers.ModelSerializer):
    class Meta:
        model = Coupon
        fields = ['code', 'discount_percent']


def closed_product_payload(product, context=None) -> dict:
    """
    What the PUBLIC may still read of a product that is no longer sold online.

    Enough to recognise it — its id, its name, its picture — and nothing that
    says what it is today: no price, no stock, no description, no address, no
    gallery. ONE shape, for a line of a cart and for a line of an order.

    Built by hand, not by trimming the full payload: a field added to the
    public product tomorrow must not reach these lines by default.
    """
    # IMG-GATE-01: a device variant's picture is the gated one, closed or not — read from the response's batch when
    # the caller passes its context (`prime_variant_galleries`).
    image_url = gated_image_url({} if context is None else context, product)
    return {'id': product.pk, 'name': product.name, 'image_url': image_url}


class OrderItemSerializer(serializers.ModelSerializer):
    """
    One line of the BUYER'S OWN order, on the web.

    The line is theirs: what they bought, how many, at what price. The product
    nested in it is the LIVE one, and for one that has left the web since
    (hidden or deactivated) the live product is not on sale to anybody: it is
    closed to `closed_product_payload`, as the cart closes it. A product that
    is still sold keeps its whole payload.
    """

    product = ProductSerializer(read_only=True)

    class Meta:
        model = OrderItem
        # INVENTORY-UNIFIED-01 pins this shape. DC3 adds ONE key, and only to a
        # line sold on order of a product still on the web: `lead_time_days`
        # (what the buyer was promised). How its supply goes (`supply_status`)
        # and where it comes from (`supply_origin`) are the shop's, never shown.
        fields = ['id', 'product', 'quantity', 'price']

    def to_representation(self, instance):
        if instance.is_custom:
            # POS-CUSTOM-01: a line typed at the till is what was typed. Its system product is nobody's page and
            # has no picture: the closed shape, with the line's own description as the name.
            fields = self.fields
            return {
                'id': instance.pk,
                'product': {'id': instance.product_id, 'name': instance.description_snapshot, 'image_url': ''},
                'quantity': fields['quantity'].to_representation(instance.quantity),
                'price': fields['price'].to_representation(instance.price),
            }
        if instance.product.is_sold_online:
            data = super().to_representation(instance)
            if instance.supply_origin == OrderItem.SUPPLY_SUPPLIER:
                data['lead_time_days'] = instance.lead_time_days
            elif instance.product.condition_line == Product.CONDITION_USED:
                # UNIT-PHOTO-02 — the line shows the device it sold, never a generic picture.
                data['product'] = {**data['product'], **unit_line_picture(order_line_unit_photo(self.context,
                                                                                                instance))}
            return data
        # Closed BEFORE the product is serialised, not after: the whole public
        # payload (gallery, rating, stock) is not built just to be thrown away.
        # Same keys, same order, and the line's own fields rendered by their
        # own serializer fields. Nothing else — not even an on-order lead time.
        fields = self.fields
        return {
            'id': instance.pk,
            'product': closed_product_payload(instance.product, self.context),
            'quantity': fields['quantity'].to_representation(instance.quantity),
            'price': fields['price'].to_representation(instance.price),
        }


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    # DELIVERY-01, an added field: where the order went and how to follow it,
    # or null. A closed shape of its own (`delivery_services.buyer_payload`).
    delivery = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            'id',
            'user',
            'customer_name',
            'customer_email',
            'total',
            'discount_amount',
            'coupon_code',
            'status',
            'paid',
            'paid_at',
            'created_at',
            'items',
            'delivery',
        ]
        read_only_fields = fields
        list_serializer_class = OrdersPrimingListSerializer

    def get_delivery(self, obj):
        from .delivery_services import buyer_payload_for

        return buyer_payload_for(obj)

    def to_representation(self, instance):
        # Review of #408: every line's picture in one batch (a list of orders primed them all already).
        prime_variant_galleries(self.context, order_line_products([instance]))
        prime_order_unit_photos(self.context, [instance])
        return super().to_representation(instance)


class CartItemSerializer(serializers.ModelSerializer):
    """
    One line of a cart, as the PUBLIC reads it.

    A LINE OUTLIVES ITS PRODUCT'S PLACE ON THE WEB (INVENTORY-UNIFIED-01). A
    product can be hidden or deactivated after somebody put it in a cart, and
    the cart still holds the row. Every other public surface stops showing the
    product at that moment (`tenancy.company_storefront_products`); the cart
    kept serialising it whole — price, stock, description — as if it were on
    sale.

    Now such a line carries `available: false` and, of the product, only what
    lets the buyer recognise it and take it out: its id, its name and its
    picture. No price, no stock, no description, no address. A line whose
    product is on sale is unchanged, plus `available: true`.

    G / IMG-GATE-01: the picture of a device variant's line is the one its model
    page opens on, with `image_pending` and `image_is_demo` — set by the nested
    `ProductSerializer` (`public_variant_gallery`), read once for every line.
    """

    product = ProductSerializer(read_only=True)

    class Meta:
        model = CartItem
        fields = ['id', 'session_key', 'product', 'quantity', 'added_at']
        read_only_fields = ['session_key', 'added_at']

    def to_representation(self, instance):
        product = instance.product
        # Every line's picture in one batch, open and closed lines alike (review of #408).
        prime_variant_galleries(self.context, [product, *(getattr(row, 'product', None)
                                                          for row in serializer_siblings(self))])
        if product.is_sold_online:
            data = super().to_representation(instance)
            data['available'] = True
            data['sells_by_unit'] = product.sells_by_unit
            if instance.supply_origin == CartItem.SUPPLY_SUPPLIER:
                # DC3 — taken on order: the offer that covers it now, at its price.
                from .supply_services import offer_for_line

                offer = offer_for_line(product, instance.quantity)
                data['supply'] = {
                    'origin': 'supplier', 'available': offer is not None,
                    'lead_time_days': offer.lead_time_days if offer else None,
                    'price': str(offer.commercial_price) if offer else None,
                }
                data['line_total'] = str(offer.commercial_price * instance.quantity) if offer else None
                return data
            data['supply'] = {'origin': 'own'}
            if product.sells_by_unit:
                # DC2 — the devices this cart holds, each at ITS frozen price.
                # Never the IMEI: its last four digits at most.
                from . import device_catalog, unit_hold_services

                held = list(
                    unit_hold_services.held_units(instance.session_key, product.company, product=product)
                    .select_related('cosmetic_grade')
                )
                options = {o.attribute.name: o.label for o in device_catalog.variant_options_of(product)}
                data['units'] = [{
                    'id': str(unit.public_id),
                    'price': str(unit.hold_price),
                    'options': options,
                    'battery_health': unit.battery_health,
                    'cosmetic_grade': unit.cosmetic_grade.label if unit.cosmetic_grade_id else '',
                    'imei_hint': device_catalog.mask_imei(unit.imei),
                    'held_until': unit.hold_until.isoformat() if unit.hold_until else None,
                } for unit in held]
                if product.condition_line == Product.CONDITION_USED:
                    # UNIT-PHOTO-02 — each held device with ITS public primary photo (or null), and the line's
                    # picture is the first of them: never the variant's catalogue picture or its colour's finish.
                    photos = cart_unit_photos(self, instance)
                    for row, unit in zip(data['units'], held):
                        row['photo'] = photos.get(unit.pk)
                    first = next((photos[unit.pk] for unit in held if unit.pk in photos), None)
                    data['product'] = {**data['product'], **unit_line_picture(first)}
                data['quantity'] = len(held)
                data['line_total'] = str(sum((unit.hold_price for unit in held), Decimal('0.00')))
            else:
                data['line_total'] = str(product.price * instance.quantity)
            return data
        return {
            'id': instance.pk,
            'session_key': instance.session_key,
            'product': closed_product_payload(product, self.context),
            'quantity': instance.quantity,
            'added_at': self.fields['added_at'].to_representation(instance.added_at),
            'available': False,
        }


# ---------------------------------------------------------------------------
# Phase 4.0: Checkout input serializer (commercial fields)
# ---------------------------------------------------------------------------

# `[0-9]`, not `\d`: in Python `\d` is every digit Unicode has, and «٩٨٧…» is a
# different text for the same number (CLIENT-SEC-01).
_PERU_PHONE_RE = re.compile(r'^\+?51?\s*9[0-9]{2}\s*[0-9]{3}\s*[0-9]{3}$|^9[0-9]{8}$')

#: SEC-MONEY-01 — what the buyer is told when a text carries a character nobody types (a control character).
CONTROL_CHARACTER_MESSAGE = 'Hay un carácter que no se puede guardar: escríbelo de nuevo.'

#: The buyer's one-line texts at checkout. Name and document reach the receipt's XML, whose builder refuses a
#: control character when it signs, long after the sale; the rest are printed on papers and labels.
CHECKOUT_SINGLE_LINE_FIELDS = (
    'customer_name', 'customer_phone', 'document_number',
    'address_line', 'city', 'district', 'reference', 'coupon_code',
)
#: Free texts where a line break is a line break; any other control character is refused.
CHECKOUT_MULTI_LINE_FIELDS = ('notes',)


def has_control_text(value, *, multi_line: bool = False) -> bool:
    """Whether `value` carries a control character (a line break or a tab is allowed in a multi-line text)."""
    from .identity_validation import has_control_characters

    if not isinstance(value, str):
        return False
    if multi_line:
        value = value.replace('\r', '').replace('\n', '').replace('\t', '')
    return has_control_characters(value)


def refuse_control_characters(attrs, single_line=CHECKOUT_SINGLE_LINE_FIELDS,
                              multi_line=CHECKOUT_MULTI_LINE_FIELDS) -> None:
    """Raise a field-keyed ValidationError for every text in `attrs` that carries a control character."""
    errors = {
        name: CONTROL_CHARACTER_MESSAGE
        for names, multi in ((single_line, False), (multi_line, True))
        for name in names
        if has_control_text(attrs.get(name), multi_line=multi)
    }
    if errors:
        raise serializers.ValidationError(errors)


# Fields the frontend must never be allowed to set (injected fields)
_FORBIDDEN_CHECKOUT_FIELDS = frozenset([
    'total', 'discount_amount', 'paid', 'paid_at', 'status', 'fulfillment_status',
    'payment_error', 'cart_session_key',
    'coupon_code',  # accepted separately, validated server-side
])


class DeliveryMethodLabelField(serializers.CharField):
    """
    The order's delivery method as the customer reads it — read-only string.

    TENANT-LEAK-DELIVERY. Replaces `source='get_delivery_method_display'`, whose
    «Delivery Arequipa» is the first shop's city shown to every company. Same
    name, same type (a string, '' for an order with no method); only the value
    of the local delivery changes, to the order's own city
    (`pdf_services.order_delivery_label`).
    """

    def __init__(self, **kwargs):
        kwargs.setdefault('source', '*')
        kwargs.setdefault('read_only', True)
        super().__init__(**kwargs)

    def to_representation(self, order):
        from .pdf_services import order_delivery_label
        return order_delivery_label(order)


class CheckoutInputSerializer(serializers.Serializer):
    """Validates and sanitizes all commercial fields submitted at checkout.

    Economic fields (total, discount_amount, paid, etc.) are never accepted here
    — those are calculated and set exclusively by the backend.
    """
    customer_name = serializers.CharField(max_length=255, min_length=2, trim_whitespace=True)
    customer_email = serializers.EmailField(max_length=254)
    customer_phone = serializers.CharField(max_length=30, trim_whitespace=True)

    document_type = serializers.ChoiceField(choices=Order.DocumentType.choices)
    document_number = serializers.CharField(max_length=20, trim_whitespace=True)

    delivery_method = serializers.ChoiceField(choices=Order.DeliveryMethod.choices)
    address_line = serializers.CharField(max_length=300, required=False, allow_blank=True, trim_whitespace=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, trim_whitespace=True)
    district = serializers.CharField(max_length=100, required=False, allow_blank=True, trim_whitespace=True)
    reference = serializers.CharField(max_length=250, required=False, allow_blank=True, trim_whitespace=True)
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True, trim_whitespace=True)

    receipt_type = serializers.ChoiceField(choices=Order.ReceiptType.choices)

    accepted_terms = serializers.BooleanField()
    accepted_warranty_policy = serializers.BooleanField()

    # session_key handled separately — not persisted on Order
    session_key = serializers.CharField(max_length=200, trim_whitespace=True)
    coupon_code = serializers.CharField(max_length=50, required=False, allow_blank=True, trim_whitespace=True)

    def validate_customer_phone(self, value):
        digits = re.sub(r'\s', '', value)
        if not _PERU_PHONE_RE.match(digits):
            raise serializers.ValidationError(
                # Neutral example digits. This message is shown at checkout to
                # EVERY tenant's customers; the previous one used the pilot
                # company's real phone number as the illustration.
                'Teléfono inválido. Ejemplos aceptados: 987654321, +51987654321, '
                '+51 987 654 321.'
            )
        return value

    def validate_document_number(self, value):
        return value  # cross-field validation done in validate()

    def validate_accepted_terms(self, value):
        if not value:
            raise serializers.ValidationError('Debes aceptar los términos y condiciones para continuar.')
        return value

    def validate_accepted_warranty_policy(self, value):
        if not value:
            raise serializers.ValidationError('Debes aceptar la política de garantía para continuar.')
        return value

    def validate(self, attrs):
        refuse_control_characters(attrs)
        doc_type = attrs.get('document_type', '')
        doc_number = attrs.get('document_number', '')
        receipt = attrs.get('receipt_type', '')
        delivery = attrs.get('delivery_method', '')
        address_line = attrs.get('address_line', '').strip()
        city = attrs.get('city', '').strip()
        district = attrs.get('district', '').strip()

        # document_number format per type
        if doc_type == Order.DocumentType.DNI:
            if not re.fullmatch(r'[0-9]{8}', doc_number):
                raise serializers.ValidationError({'document_number': 'El DNI debe tener exactamente 8 dígitos.'})
        elif doc_type == Order.DocumentType.RUC:
            if not re.fullmatch(r'[0-9]{11}', doc_number):
                raise serializers.ValidationError({'document_number': 'El RUC debe tener exactamente 11 dígitos.'})
        elif doc_type == Order.DocumentType.CE:
            if not re.fullmatch(r'[a-zA-Z0-9]{6,12}', doc_number):
                raise serializers.ValidationError(
                    {'document_number': 'El Carnet de Extranjería debe tener entre 6 y 12 caracteres alfanuméricos.'}
                )

        # receipt_type + document_type compatibility
        if receipt == Order.ReceiptType.FACTURA and doc_type != Order.DocumentType.RUC:
            raise serializers.ValidationError(
                {'receipt_type': 'La factura requiere un número de RUC. Selecciona RUC como tipo de documento.'}
            )

        # delivery address requirements
        if delivery == Order.DeliveryMethod.DELIVERY_AREQUIPA:
            if not address_line:
                raise serializers.ValidationError(
                    {'address_line': 'La dirección es requerida para el delivery local.'}
                )
            if not district:
                raise serializers.ValidationError(
                    {'district': 'El distrito es requerido para el delivery local.'}
                )
        elif delivery == Order.DeliveryMethod.NATIONAL_SHIPPING:
            if not address_line:
                raise serializers.ValidationError(
                    {'address_line': 'La dirección es requerida para envío nacional.'}
                )
            if not city:
                raise serializers.ValidationError(
                    {'city': 'La ciudad es requerida para envío nacional.'}
                )
            if not district:
                raise serializers.ValidationError(
                    {'district': 'El distrito / departamento es requerido para envío nacional.'}
                )

        return attrs


# ---------------------------------------------------------------------------
# Admin serializers — products
# ---------------------------------------------------------------------------

class AdminProductSerializer(serializers.ModelSerializer):
    """Read serializer: used for list and detail responses from admin endpoints."""
    category_id = serializers.IntegerField(source='category.id', read_only=True, default=None, allow_null=True)
    category_name = serializers.CharField(source='category.name', read_only=True, default='', allow_null=True)
    publication_problems = serializers.SerializerMethodField()
    product_model_id = serializers.IntegerField(read_only=True, allow_null=True)
    # INV-UX-A1 (product picker). Both come from annotations of the LIST query
    # (`filter_admin_products`); a single object looks its code up, and `search_exact` is false.
    primary_code = serializers.SerializerMethodField()
    search_exact = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            'id', 'name', 'slug', 'description', 'price', 'inventory',
            'primary_code', 'search_exact',
            'image_url', 'category_id', 'category_name', 'is_active',
            # PRODUCT-DESTINATION-01: offered on the public shop, or internal stock only.
            'is_published_online',
            # INVENTORY-UNIFIED-01: what it lacks to be published in bulk (codes).
            'publication_problems',
            # Read-only here. How a product is counted changes only through
            # `stock_unit_services.set_serialized`, which checks the shelf.
            'is_serialized', 'requires_imei',
            # DC3: «Bajo pedido» allowed or not. Read-only here; written by
            # PATCH /api/admin/products/<pk>/sale-mode/.
            'sale_mode',
            # COMMERCE-ADMIN-UX-01: the kind of article, for «Publicación e-commerce».
            'condition_line', 'product_model_id',
            # A1b-2 (DEC-CATALOG-VARIANT-DRAFT-01): provenance, the transition and the derived state.
            # Read-only: written by `device_catalog.create_variant_product` / `enable_variant_for_sale`.
            'draft_origin', 'sale_enabled_at', 'is_pending_draft',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['draft_origin', 'sale_enabled_at']

    is_pending_draft = serializers.BooleanField(read_only=True)

    def get_primary_code(self, obj):
        if hasattr(obj, 'primary_code'):  # the list annotated it: no query per row
            return obj.primary_code or ''
        # A single object (detail, create, patch): one indexed query, same rule
        # as the list's annotation and scoped to the product's own company.
        from .models import ProductBarcode

        return ProductBarcode.objects.filter(
            product_id=obj.pk, company_id=obj.company_id, is_active=True,
        ).order_by('-is_primary', 'code').values_list('code', flat=True).first() or ''

    def get_search_exact(self, obj):
        return bool(getattr(obj, 'search_exact', False))

    def get_publication_problems(self, obj):
        # The list annotates `has_gallery`; one product in hand asks once. The
        # company's rule about pictures is asked once per company and response,
        # not once per row.
        from .product_publication import publication_problems, requires_image

        asked = self.root.__dict__.setdefault('_publication_requires_image', {})
        if obj.company_id not in asked:
            asked[obj.company_id] = requires_image(obj.company_id)
        public_picture = None
        if asked[obj.company_id] and obj.product_model_id:
            # Review of #408: a device variant «has a picture» only if the shop may show one — read once for the
            # whole list (`public_variant_gallery`). The catalogue's rule, not the shop's used-device one.
            gated = public_variant_gallery(self, obj, for_shop=False)
            public_picture = bool(gated and not gated['image_pending'])
        return publication_problems(obj, require_image=asked[obj.company_id], public_picture=public_picture)


class AdminProductDetailSerializer(AdminProductSerializer):
    """El producto con su galería. Sólo en el detalle: una lista no la necesita."""
    images = serializers.SerializerMethodField()

    class Meta(AdminProductSerializer.Meta):
        fields = AdminProductSerializer.Meta.fields + ['images']

    def get_images(self, obj):
        # IMG-GATE-01: with each picture's provenance, licence check and whether the shop shows it.
        from .product_media import payloads
        return payloads(obj)


class AdminProductWriteSerializer(serializers.ModelSerializer):
    """
    Write serializer for product create/update.

    Phase 2B: `company` is deliberately ABSENT from `fields`. It cannot be mass
    assigned, and it is never read from the payload — the view passes the
    resolved company to save(). That is what prevents a product being moved
    between tenants by editing an id.

    The category queryset is narrowed to the same company, so a category id
    belonging to another tenant is rejected as an invalid choice rather than
    silently accepted.
    """

    slug = serializers.SlugField(required=False, allow_blank=True, max_length=50)
    image_url = serializers.CharField(
        required=False, allow_blank=True, max_length=500, default='',
        validators=[validate_asset_url],
    )
    # CATALOG-RICH-DESC-01: Markdown text, at most DESCRIPTION_MAX_LENGTH characters (refused, never cut).
    description = serializers.CharField(required=False, allow_blank=True, default='', trim_whitespace=False)
    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(), required=False, allow_null=True, default=None
    )
    is_active = serializers.BooleanField(required=False, default=True)
    # No `default`: a PATCH that does not mention it must not move the product
    # back to the web. A new product without it takes the model's default.
    is_published_online = serializers.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        company = self.context.get('company')
        if company is not None:
            self.fields['category'].queryset = Category.objects.filter(company=company)

    @property
    def _company(self):
        """The tenant this write belongs to: context first, then the instance."""
        return self.context.get('company') or getattr(self.instance, 'company', None)

    class Meta:
        model = Product
        fields = ['name', 'slug', 'description', 'price', 'inventory', 'image_url', 'category', 'is_active',
                  'is_published_online']
        extra_kwargs = {
            'slug': {'validators': []},
        }

    def validate_description(self, value):
        from .description_text import DESCRIPTION_MAX_LENGTH, normalize_description, too_long_message

        text = normalize_description(value)
        if len(text) > DESCRIPTION_MAX_LENGTH:
            raise serializers.ValidationError(too_long_message(len(text)))
        return text

    def validate_price(self, value):
        if value <= Decimal('0'):
            raise serializers.ValidationError('El precio debe ser mayor que 0.')
        return value

    def validate_image_url(self, value):
        """
        Lo que se puede ESCRIBIR A MANO en la dirección de la imagen.

        Una URL http(s) o una ruta del sitio, para un producto sin galería. Una
        imagen subida no se coloca escribiendo su dirección: se coloca desde la
        galería, que comprueba de quién es y lleva la cuenta de quién la usa.
        Y con galería, la dirección es la de la principal y no se toca aquí.
        """
        from .storefront_media import managed_public_id

        value = (value or '').strip()
        current = self.instance.image_url if self.instance is not None else ''
        if value == current:
            return value
        if managed_public_id(value):
            raise serializers.ValidationError(
                'Una imagen subida se coloca desde la galería del producto.'
            )
        if self.instance is not None and self.instance.images.exists():
            raise serializers.ValidationError(
                'La imagen principal se elige en la galería del producto.'
            )
        return value

    def validate_inventory(self, value):
        if value < 0:
            raise serializers.ValidationError('El inventario no puede ser negativo.')
        return value

    def validate_slug(self, value):
        # Uniqueness is per company now: two tenants may both sell "iphone-15".
        if not value:
            return value
        qs = Product.objects.filter(slug=value, company=self._company)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                'Ya existe un producto con este slug en esta empresa.'
            )
        return value

    def validate(self, attrs):
        company = self._company

        # A request that does not MENTION the destination does not decide it. An
        # HTML form leaves out what it does not have, and a boolean field reads
        # that absence as False — which here would hide the product from the web.
        if 'is_published_online' not in getattr(self, 'initial_data', {}):
            attrs.pop('is_published_online', None)

        # Defence in depth: the queryset above already rejects a foreign category,
        # but the invariant is stated here too so no code path depends on the
        # field construction alone.
        category = attrs.get('category') or getattr(self.instance, 'category', None)
        if category is not None and company is not None and category.company_id != company.pk:
            raise serializers.ValidationError(
                {'category': 'La categoría no pertenece a la empresa de este producto.'}
            )

        if not self.instance and not attrs.get('slug'):
            base = slugify(attrs.get('name', ''))[:45]
            if not base:
                raise serializers.ValidationError({'slug': 'No se pudo generar un slug desde el nombre.'})
            slug, counter = base, 1
            while Product.objects.filter(slug=slug, company=company).exists():
                slug = f'{base}-{counter}'
                counter += 1
            attrs['slug'] = slug
        return attrs


class AdminInventoryAdjustSerializer(serializers.Serializer):
    """Validates inventory adjustment input: delta + reason."""
    delta = serializers.IntegerField()
    reason = serializers.CharField(min_length=3, max_length=500, trim_whitespace=True)

    def validate_delta(self, value):
        if value == 0:
            raise serializers.ValidationError('El delta no puede ser 0.')
        return value


# ---------------------------------------------------------------------------
# Admin serializers — orders
# ---------------------------------------------------------------------------

class AdminOrderItemSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(source='product.id', read_only=True)
    # POS-CUSTOM-01: a typed line is named by its own description, never by its system product.
    product_name = serializers.SerializerMethodField()
    subtotal = serializers.SerializerMethodField()
    # DC3 — where the line's goods come from and how their supply goes. The
    # supplier's name is the panel's to see; its cost is not here (costs.view).
    supplier_name = serializers.SerializerMethodField()
    product_is_serialized = serializers.BooleanField(source='product.is_serialized', read_only=True)
    # SUPPLIER-DEVICE-FLOW-02 — the branch that receives and hands it over.
    fulfillment_branch = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = ['id', 'product_id', 'product_name', 'quantity', 'price', 'subtotal',
                  'supply_origin', 'supply_status', 'supply_note', 'lead_time_days', 'supplier_offer_id',
                  'supplier_name', 'product_is_serialized', 'fulfillment_branch',
                  # ORDERITEM-SNAPSHOT-01 — what the line sold, frozen with it ('' / null: an old line).
                  'description_snapshot', 'variant_snapshot', 'list_price_snapshot',
                  # POS-CUSTOM-01 — a line typed at the till: its kind, unit, delivery and internal notes.
                  'line_kind', 'unit_code', 'custom_availability', 'custom_note', 'custom_reference']
        read_only_fields = ['description_snapshot', 'variant_snapshot', 'list_price_snapshot',
                            'line_kind', 'unit_code', 'custom_availability', 'custom_note', 'custom_reference']

    def get_product_name(self, obj):
        return obj.description_snapshot if obj.is_custom else obj.product.name

    def get_supplier_name(self, obj):
        offer = obj.supplier_offer if obj.supplier_offer_id else None
        return offer.supplier.name if offer is not None else ''

    def get_fulfillment_branch(self, obj):
        branch = obj.order.fulfillment_branch
        return {'id': branch.pk, 'name': branch.name} if branch is not None else None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # SUPPLIER-DEVICE-FLOW-02 — an on-order line's agreed cost, the real one
        # it entered at and the difference: ONLY when the caller passed
        # `with_cost` (costs.view, DC1). Without it the keys are absent.
        if self.context.get('with_cost') and instance.supply_origin == OrderItem.SUPPLY_SUPPLIER:
            from .supply_services import line_costs

            data.update(line_costs(instance))
        return data

    def get_subtotal(self, obj):
        return str(obj.price * obj.quantity)


class AdminOrderListSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(source='user.id', read_only=True, default=None, allow_null=True)
    username = serializers.CharField(source='user.username', read_only=True, default='', allow_null=True)
    item_count = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            'id', 'customer_name', 'customer_email', 'user_id', 'username',
            'total', 'status', 'fulfillment_status', 'paid', 'created_at', 'paid_at',
            'item_count',
        ]

    def get_item_count(self, obj):
        return obj.items.count()


class AdminOrderDetailSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(source='user.id', read_only=True, default=None, allow_null=True)
    username = serializers.CharField(source='user.username', read_only=True, default='', allow_null=True)
    items = AdminOrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            'id', 'customer_name', 'customer_email', 'user_id', 'username',
            'total', 'discount_amount', 'coupon_code',
            'status', 'fulfillment_status', 'paid', 'created_at', 'paid_at',
            # Phase 4.0 commercial fields
            'customer_phone', 'document_type', 'document_number',
            'delivery_method', 'address_line', 'city', 'district', 'reference',
            'notes', 'receipt_type', 'accepted_terms', 'accepted_warranty_policy',
            # Phase 4.1 email flags (admin read-only)
            'confirmation_email_sent_at', 'internal_notification_sent_at', 'email_send_error',
            'items',
        ]
        # NOTE: payment_error intentionally excluded — see the note above.


class AdminOrderFulfillmentSerializer(serializers.Serializer):
    fulfillment_status = serializers.ChoiceField(choices=Order.FulfillmentStatus.choices)
    note = serializers.CharField(required=False, allow_blank=True, max_length=500, default='')


class OrderRiskReviewSerializer(serializers.Serializer):
    """
    CLIENT-SEC-01 — what a person decided about an order waiting for review.
    One shape for the panel and the internal surface of v1.
    """
    decision = serializers.ChoiceField(choices=['approve', 'reject'])
    note = serializers.CharField(required=False, allow_blank=True, max_length=300, default='')


class AdminCategoryUpdateSerializer(serializers.ModelSerializer):
    """
    What the panel may change on an existing category: how it is presented.

    The slug is not here on purpose. It is the category's address in the
    storefront and in every link already shared; renaming it is a different
    operation with its own consequences.
    """

    home_order = serializers.IntegerField(required=False, min_value=0, max_value=999)

    class Meta:
        model = Category
        fields = ['name', 'image_url', 'is_active', 'show_on_home', 'home_order']
        extra_kwargs = {'name': {'required': False}, 'image_url': {'required': False}}


class AdminCategoryWriteSerializer(serializers.ModelSerializer):
    """
    Write serializer for admin category create.

    `company` is absent from `fields` on purpose — it comes from the resolved
    request context, never from the payload.
    """

    slug = serializers.SlugField(required=False, allow_blank=True, max_length=50)

    class Meta:
        model = Category
        fields = ['name', 'slug']
        extra_kwargs = {'slug': {'validators': []}}

    @property
    def _company(self):
        return self.context.get('company') or getattr(self.instance, 'company', None)

    def validate_slug(self, value):
        # Per company: two tenants may each have a category "iphone".
        if not value:
            return value
        qs = Category.objects.filter(slug=value, company=self._company)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                'Ya existe una categoría con este slug en esta empresa.'
            )
        return value

    def validate(self, attrs):
        company = self._company
        if not self.instance and not attrs.get('slug'):
            base = slugify(attrs.get('name', ''))[:45]
            if not base:
                raise serializers.ValidationError({'slug': 'No se pudo generar un slug.'})
            slug, counter = base, 1
            while Category.objects.filter(slug=slug, company=company).exists():
                slug = f'{base}-{counter}'
                counter += 1
            attrs['slug'] = slug
        return attrs


# ---------------------------------------------------------------------------
# Phase 6.0 — inventory (Kardex) and internal sales notes
# ---------------------------------------------------------------------------

class StockMovementSerializer(serializers.ModelSerializer):
    """Read serializer for one Kardex line."""

    product_name = serializers.CharField(source='product.name', read_only=True)
    product_slug = serializers.CharField(source='product.slug', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    # STOCK-EXISTING-01 — «Ingreso de inventario existente» for a marked purchase entry.
    movement_type_label = serializers.CharField(source='kardex_label', read_only=True)
    actor_username = serializers.SerializerMethodField()
    signed_quantity = serializers.IntegerField(read_only=True)
    is_entry = serializers.BooleanField(read_only=True)

    class Meta:
        model = StockMovement
        # Phase 2D adds branch/company and the document links. `stock_before`
        # and `stock_after` now mean THIS BRANCH's running balance — the field
        # names are unchanged so existing clients keep parsing, but a reader has
        # to know the meaning moved. See the model docstring.
        fields = [
            'id', 'company', 'branch', 'branch_name',
            'product', 'product_name', 'product_slug',
            'movement_type', 'movement_type_label', 'is_entry',
            'quantity', 'signed_quantity', 'stock_before', 'stock_after',
            'reason', 'reference_type', 'reference_id', 'order',
            'transfer', 'inventory_count',
            'actor', 'actor_username', 'created_at', 'metadata',
        ]
        read_only_fields = fields

    def get_actor_username(self, obj):
        return obj.actor.username if obj.actor_id else None


class StockMovementCreateSerializer(serializers.Serializer):
    """
    Write serializer for MANUAL movements only.

    `sale_exit` is intentionally absent from the choices: sale movements are
    produced exclusively by the payment pipeline.
    """

    product_id = serializers.IntegerField(min_value=1)
    # Phase 2D: WHERE. Optional in the payload — omitted means "the branch this
    # operator defaults to" — but never trusted: the view resolves whatever
    # arrives against the caller's own grants before a single unit moves.
    branch = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    movement_type = serializers.ChoiceField(choices=sorted(StockMovement.MANUAL_TYPES))
    quantity = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=500, allow_blank=False, trim_whitespace=True)

    def validate_reason(self, value):
        if not value.strip():
            raise serializers.ValidationError('El motivo es obligatorio.')
        return value.strip()

    def validate_product_id(self, value):
        # Existence only. WHOSE product it is, is an authority question the view
        # answers against the resolved company — a serializer that scoped it
        # here would need request context it has no business holding.
        if not Product.objects.filter(pk=value).exists():
            raise serializers.ValidationError('Producto no encontrado.')
        return value


class InventoryProductSerializer(serializers.ModelSerializer):
    """Compact product row used by the stock reports."""

    category_name = serializers.CharField(source='category.name', read_only=True, default=None)

    class Meta:
        model = Product
        fields = ['id', 'name', 'slug', 'price', 'inventory', 'is_active', 'category_name']
        read_only_fields = fields


class SalesNoteSerializer(serializers.ModelSerializer):
    """
    Internal sales note. NOT a SUNAT electronic receipt.

    Deliberately exposes no gateway identifier and no payment_error.
    """

    created_by_username = serializers.SerializerMethodField()
    order_total = serializers.DecimalField(
        source='order.total', max_digits=12, decimal_places=2, read_only=True,
    )
    customer_name = serializers.CharField(source='order.customer_name', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    # SALES-NOTE-CONTROL-01 — the void record, read-only like everything here.
    is_void = serializers.SerializerMethodField()
    voided_by_username = serializers.SerializerMethodField()
    void_reason = serializers.SerializerMethodField()
    void_reason_type_label = serializers.SerializerMethodField()
    order_status = serializers.CharField(source='order.status', read_only=True)
    branch_id = serializers.IntegerField(source='order.fulfillment_branch_id', read_only=True)
    branch_name = serializers.SerializerMethodField()

    class Meta:
        model = SalesNote
        fields = [
            'id', 'order', 'number', 'status', 'status_label',
            'issued_at', 'created_at', 'created_by', 'created_by_username',
            'pdf_generated_at', 'order_total', 'customer_name',
            'is_void', 'voided_at', 'voided_by_username', 'void_reason_type', 'void_reason_type_label',
            'void_reason', 'order_status', 'branch_id', 'branch_name',
        ]
        read_only_fields = fields

    def get_created_by_username(self, obj):
        return obj.created_by.username if obj.created_by_id else None

    def get_is_void(self, obj):
        from .sales_note_services import is_void

        return is_void(obj)

    def get_voided_by_username(self, obj):
        return obj.voided_by.username if obj.voided_by_id else None

    def get_void_reason(self, obj):
        # A note voided by an order cancellation before migration 0125 kept its
        # reason only in `metadata`; it is read from there, never rewritten.
        return obj.void_reason or (obj.metadata or {}).get('void_reason', '')

    def get_void_reason_type_label(self, obj):
        return obj.get_void_reason_type_display() if obj.void_reason_type else ''

    def get_branch_name(self, obj):
        branch = obj.order.fulfillment_branch
        return branch.name if branch is not None else ''


class SalesNoteRemarkSerializer(serializers.ModelSerializer):
    """An internal remark. Append-only; never printed."""

    author = serializers.SerializerMethodField()

    class Meta:
        model = SalesNoteRemark
        fields = ['id', 'text', 'author', 'created_at']
        read_only_fields = fields

    def get_author(self, obj):
        return obj.author.username if obj.author_id else None


# ---------------------------------------------------------------------------
# SaaS Phase 1 — Company / Branch / Membership
# ---------------------------------------------------------------------------

class CompanySerializer(serializers.ModelSerializer):
    branch_count = serializers.IntegerField(read_only=True, default=0)
    membership_count = serializers.IntegerField(read_only=True, default=0)
    default_inventory_branch_name = serializers.CharField(
        source='default_inventory_branch.name', read_only=True, default=None,
    )

    class Meta:
        model = Company
        fields = [
            'id', 'name', 'legal_name', 'tax_id', 'slug', 'is_active',
            'default_inventory_branch', 'default_inventory_branch_name',
            'created_at', 'updated_at', 'branch_count', 'membership_count',
        ]
        read_only_fields = [
            'id', 'default_inventory_branch_name', 'created_at', 'updated_at',
        ]

    def validate_default_inventory_branch(self, value):
        """A company can only dispatch from one of its OWN branches."""
        if value is None:
            return value
        if self.instance is None or value.company_id != self.instance.pk:
            raise serializers.ValidationError(
                'La sucursal de despacho no pertenece a esta empresa.'
            )
        if not value.is_active:
            raise serializers.ValidationError(
                'La sucursal de despacho debe estar activa.'
            )
        return value

    def validate_slug(self, value):
        qs = Company.objects.filter(slug=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('Ya existe una empresa con este slug.')
        return value


class BranchSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)

    class Meta:
        model = Branch
        fields = [
            'id', 'company', 'company_name', 'name', 'address', 'phone', 'email',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company_name', 'created_at', 'updated_at']


class MembershipSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    company_name = serializers.CharField(source='company.name', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True, default=None)
    role_label = serializers.CharField(source='get_role_display', read_only=True)
    branch_access = serializers.SerializerMethodField()

    class Meta:
        model = Membership
        fields = [
            'id', 'user', 'username', 'company', 'company_name',
            'role', 'role_label', 'branch', 'branch_name',
            'branch_access_mode', 'branch_access', 'is_active',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'username', 'company_name', 'branch_name', 'role_label',
            'branch_access', 'created_at', 'updated_at',
        ]

    def get_branch_access(self, obj):
        """
        The branches explicitly granted to this membership.

        Returned in BOTH modes, not only SELECTED: grants are kept when somebody
        switches a person to ALL for a while, and hiding them would make the
        switch look destructive in the UI when it is not.
        """
        return [
            {
                'id': access.branch_id,
                'name': access.branch.name,
                'is_active': access.is_active,
            }
            for access in obj.branch_access.select_related('branch').filter(
                is_active=True,
            ).order_by('branch__name')
        ]


class MembershipWriteSerializer(serializers.Serializer):
    """
    Create/update payload.

    `company` is validated against the caller's own access in the view — reaching
    this serializer never grants access to a company the caller cannot already
    administer. The same is true of every branch id in `branch_access`.
    """
    user = serializers.IntegerField(min_value=1)
    company = serializers.IntegerField(min_value=1)
    role = serializers.ChoiceField(choices=[r[0] for r in Membership.ROLE_CHOICES])
    branch = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    branch_access_mode = serializers.ChoiceField(
        choices=[c[0] for c in Membership.ACCESS_MODE_CHOICES], required=False,
    )
    branch_access = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, allow_empty=True,
    )
    is_active = serializers.BooleanField(required=False, default=True)


class MembershipUpdateSerializer(serializers.Serializer):
    """Partial update. `company` and `user` are immutable — recreate instead."""
    role = serializers.ChoiceField(
        choices=[r[0] for r in Membership.ROLE_CHOICES], required=False,
    )
    branch = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    branch_access_mode = serializers.ChoiceField(
        choices=[c[0] for c in Membership.ACCESS_MODE_CHOICES], required=False,
    )
    # An explicit list REPLACES the grants. Sending [] revokes every branch,
    # which in SELECTED mode means the person can operate nowhere — a real,
    # intended state, and the reason "empty means all" was never on the table.
    branch_access = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, allow_empty=True,
    )
    is_active = serializers.BooleanField(required=False)


# ---------------------------------------------------------------------------
# Phase 2A.1 — configurable areas, roles and assignments
# ---------------------------------------------------------------------------

class CompanyAreaSerializer(serializers.ModelSerializer):
    """
    An organisational area. Areas NEVER grant permissions — see CompanyArea.

    `company` is write-once: moving an area between tenants would drag its
    assignments across a company boundary.
    """

    company_name = serializers.CharField(source='company.name', read_only=True)
    member_count = serializers.IntegerField(read_only=True, default=0)
    # NOBODY TYPES A SLUG. Whoever opens "Áreas" writes a name — "Taller de
    # pantallas" — and the stable identifier is derived here. It has to be
    # derived on the server: the slug is unique per company, so resolving a
    # collision means reading the other areas of that tenant, which the browser
    # neither can nor should do.
    slug = serializers.SlugField(max_length=120, required=False, allow_blank=True)

    class Meta:
        model = CompanyArea
        fields = [
            'id', 'company', 'company_name', 'name', 'slug', 'description',
            'is_active', 'sort_order', 'created_at', 'updated_at', 'member_count',
        ]
        read_only_fields = ['id', 'company_name', 'created_at', 'updated_at', 'member_count']

    def validate(self, attrs):
        if self.instance and 'company' in attrs and attrs['company'] != self.instance.company:
            raise serializers.ValidationError(
                {'company': 'No se puede mover un área a otra empresa.'}
            )
        return attrs

    def to_internal_value(self, data):
        attrs = super().to_internal_value(data)
        # El slug se deriva AQUÍ y no en `create()`. La unicidad de
        # (company, slug) se comprueba con un validador de conjunto, y ese
        # validador exige el campo antes de mirar ningún valor: sin slug en
        # `attrs` responde «Este campo es requerido» y nunca se llega a crear.
        #
        # En un PATCH no se toca: el slug es el identificador estable del área,
        # y renombrarla no puede cambiarlo bajo los pies de quien ya lo usa.
        if self.instance is None and not attrs.get('slug'):
            company = attrs.get('company')
            if company is not None:
                attrs['slug'] = self._free_slug(company, attrs.get('name', ''))
        return attrs

    @staticmethod
    def _free_slug(company, name: str) -> str:
        """
        `slugify(name)`, the same convention the preset areas use, and a numeric
        suffix if that tenant already took it.

        A name that leaves nothing sluggable — "///", or one written entirely in
        a script slugify drops — still needs an identifier, so it falls back to
        `area`. Better a dull slug than a 500.
        """
        base = slugify(name)[:110] or 'area'
        taken = set(
            CompanyArea.objects.filter(
                company=company, slug__startswith=base,
            ).values_list('slug', flat=True)
        )
        if base not in taken:
            return base
        for n in range(2, 1000):
            candidate = f'{base}-{n}'
            if candidate not in taken:
                return candidate
        # A thousand areas named the same is not a real shop; fail loudly rather
        # than return a slug that will collide at the database.
        raise serializers.ValidationError(
            {'name': 'Demasiadas áreas con un nombre parecido.'}
        )


class CompanyRoleSerializer(serializers.ModelSerializer):
    """
    A role a company defines for its own staff.

    Capability codes are validated against the platform catalogue here, so no
    request path depends on the model's clean() alone. Whether the CALLER may
    delegate those particular capabilities is an authority question answered in
    the view (can_delegate_capabilities), not a payload-shape question.
    """

    company_name = serializers.CharField(source='company.name', read_only=True)
    assignment_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = CompanyRole
        fields = [
            'id', 'company', 'company_name', 'name', 'slug', 'description',
            'capabilities', 'is_active', 'created_at', 'updated_at', 'assignment_count',
        ]
        read_only_fields = [
            'id', 'company_name', 'created_at', 'updated_at', 'assignment_count',
        ]

    def validate_capabilities(self, value):
        from .capabilities import normalise_capabilities
        try:
            return normalise_capabilities(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))

    def validate(self, attrs):
        if self.instance and 'company' in attrs and attrs['company'] != self.instance.company:
            raise serializers.ValidationError(
                {'company': 'No se puede mover un rol a otra empresa.'}
            )
        return attrs


class MembershipRoleAssignmentSerializer(serializers.ModelSerializer):
    """Read serializer for one role assignment."""

    username = serializers.CharField(source='membership.user.username', read_only=True)
    company = serializers.IntegerField(source='membership.company_id', read_only=True)
    company_name = serializers.CharField(source='membership.company.name', read_only=True)
    role_name = serializers.CharField(source='role.name', read_only=True)
    role_slug = serializers.CharField(source='role.slug', read_only=True)
    area_name = serializers.CharField(source='area.name', read_only=True, default=None)
    capabilities = serializers.SerializerMethodField()

    class Meta:
        model = MembershipRoleAssignment
        fields = [
            'id', 'membership', 'username', 'company', 'company_name',
            'role', 'role_name', 'role_slug', 'area', 'area_name',
            'capabilities', 'is_active', 'assigned_by', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_capabilities(self, obj):
        return sorted(obj.role.capability_set)


class MembershipRoleAssignmentWriteSerializer(serializers.Serializer):
    """
    Create payload. Every id is UNTRUSTED and re-checked in the view against the
    caller's own tenant before anything is written.
    """

    membership = serializers.IntegerField(min_value=1)
    role = serializers.IntegerField(min_value=1)
    area = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False, default=True)


class MembershipRoleAssignmentUpdateSerializer(serializers.Serializer):
    """
    Partial update. `membership` and `role` are immutable: changing either is a
    different grant, not an edit — remove the assignment and create a new one.
    """

    area = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)


# ---------------------------------------------------------------------------
# SaaS Phase 2D — multi-branch inventory
# ---------------------------------------------------------------------------
#
# MASS ASSIGNMENT IS THE THREAT MODEL HERE.
#
# `company` and `branch` never appear in a WRITE serializer's `fields`. Every
# one of them is resolved by the view from the caller's own memberships and
# branch grants, then passed to save() explicitly. Where a branch id must come
# from the client — a transfer needs an origin and a destination, and only the
# user knows which — it arrives as a plain IntegerField that the view validates
# against tenancy.visible_branches() before it is used for anything.

class BranchStockSerializer(serializers.ModelSerializer):
    """One product's stock in one branch, with its replenishment policy."""

    branch_name = serializers.CharField(source='branch.name', read_only=True)
    product_name = serializers.CharField(source='product.name', read_only=True)
    product_slug = serializers.CharField(source='product.slug', read_only=True)
    product_price = serializers.DecimalField(
        source='product.price', max_digits=10, decimal_places=2, read_only=True,
    )
    product_is_active = serializers.BooleanField(source='product.is_active', read_only=True)
    category_name = serializers.CharField(
        source='product.category.name', read_only=True, default=None,
    )
    needs_replenishment = serializers.BooleanField(read_only=True)
    suggested_quantity = serializers.IntegerField(read_only=True)

    class Meta:
        model = BranchStock
        fields = [
            'id', 'branch', 'branch_name', 'product', 'product_name', 'product_slug',
            'product_price', 'product_is_active', 'category_name',
            'quantity', 'minimum_stock', 'target_stock',
            'needs_replenishment', 'suggested_quantity', 'updated_at',
        ]
        read_only_fields = fields


class BranchStockPolicySerializer(serializers.Serializer):
    """
    Write serializer for the replenishment policy ONLY.

    `quantity` is deliberately absent and always will be. Stock changes through
    a movement that says who, why and when; letting an operator type a new
    number into a form would be a stock edit with no Kardex line, which is the
    exact hole this whole module exists to close. To change quantity, register a
    movement or approve a count.
    """

    minimum_stock = serializers.IntegerField(min_value=0, required=False)
    target_stock = serializers.IntegerField(min_value=0, required=False)

    def validate(self, attrs):
        instance = self.instance
        minimum = attrs.get(
            'minimum_stock',
            getattr(instance, 'minimum_stock', 0) if instance else 0,
        )
        target = attrs.get(
            'target_stock',
            getattr(instance, 'target_stock', 0) if instance else 0,
        )
        if target and target < minimum:
            raise serializers.ValidationError({
                'target_stock': 'El objetivo no puede ser menor que el mínimo.',
            })
        return attrs


class StockTransferItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)
    product_slug = serializers.CharField(source='product.slug', read_only=True)
    is_serialized = serializers.BooleanField(source='product.is_serialized', read_only=True)
    units = serializers.SerializerMethodField()

    class Meta:
        model = StockTransferItem
        fields = ['id', 'product', 'product_name', 'product_slug', 'quantity', 'is_serialized', 'units']
        read_only_fields = fields

    def get_units(self, obj):
        # SERIAL-TRANSFER-01: the devices of a line counted by serial, and whether the destination read each one.
        # One read per transfer, cached by transfer: a list of transfers shares this context.
        if not obj.product.is_serialized:
            return []
        cache = self.context.setdefault('transfer_units', {})
        if obj.transfer_id not in cache:
            from .transfer_unit_services import units_payload
            cache[obj.transfer_id] = units_payload(obj.transfer)
        return cache[obj.transfer_id].get(obj.pk, [])


class StockTransferSerializer(serializers.ModelSerializer):
    source_branch_name = serializers.CharField(source='source_branch.name', read_only=True)
    destination_branch_name = serializers.CharField(
        source='destination_branch.name', read_only=True,
    )
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    items = StockTransferItemSerializer(many=True, read_only=True)
    total_units = serializers.SerializerMethodField()
    units_verified = serializers.SerializerMethodField()
    created_by_username = serializers.SerializerMethodField()

    class Meta:
        model = StockTransfer
        fields = [
            'id', 'company', 'source_branch', 'source_branch_name',
            'destination_branch', 'destination_branch_name',
            'status', 'status_label', 'reason', 'reference',
            'items', 'total_units', 'units_verified',
            'created_by', 'created_by_username', 'created_at',
            'dispatched_at', 'received_at', 'cancelled_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_total_units(self, obj):
        return sum(item.quantity for item in obj.items.all())

    def get_units_verified(self, obj):
        annotated = getattr(obj, 'units_verified_n', None)       # the list view counts it for the whole page
        if annotated is not None:
            return annotated
        from .models import StockTransferUnit
        return StockTransferUnit.objects.filter(transfer_id=obj.pk, received_at__isnull=False).count()

    def get_created_by_username(self, obj):
        return obj.created_by.username if obj.created_by_id else None


class StockTransferCreateSerializer(serializers.Serializer):
    """Branch ids are untrusted input; the view validates both against grants."""

    source_branch = serializers.IntegerField(min_value=1)
    destination_branch = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    reference = serializers.CharField(max_length=120, required=False, allow_blank=True, default='')

    def validate(self, attrs):
        if attrs['source_branch'] == attrs['destination_branch']:
            raise serializers.ValidationError({
                'destination_branch': 'El origen y el destino no pueden ser la misma sucursal.',
            })
        return attrs


class StockTransferItemWriteSerializer(serializers.Serializer):
    """A quantity of 0 removes the line — see inventory_services.set_transfer_item."""

    product = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=0)


class InventoryCountItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source='product.name', read_only=True)
    product_slug = serializers.CharField(source='product.slug', read_only=True)
    is_counted = serializers.BooleanField(read_only=True)
    counted_by_username = serializers.SerializerMethodField()

    class Meta:
        model = InventoryCountItem
        fields = [
            'id', 'product', 'product_name', 'product_slug',
            'theoretical_at_start', 'physical_quantity',
            'theoretical_at_approval', 'difference', 'is_counted',
            'note', 'updated_at',
            # MIGRATION-C
            'reference_quantity', 'first_counted_at', 'last_counted_at',
            'counted_by_username', 'excluded', 'exclusion_reason', 'entry_note',
        ]
        read_only_fields = fields

    def get_counted_by_username(self, obj):
        return obj.counted_by.username if obj.counted_by_id else None


class InventoryCountSerializer(serializers.ModelSerializer):
    """
    A count. With `context={'detailed': True}` every line also carries what the
    count screen reads (`count_services.describe_lines`): codes, live stock,
    review state, transit and paid-pending quantities — and the value of its
    difference ONLY with `context['costs']` (the caller has `costs.view`). Lists
    stay light.
    """

    branch_name = serializers.CharField(source='branch.name', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    kind_label = serializers.CharField(source='get_kind_display', read_only=True)
    items = serializers.SerializerMethodField()
    counted_items = serializers.SerializerMethodField()
    created_by_username = serializers.SerializerMethodField()
    submitted_by_username = serializers.SerializerMethodField()
    # COUNT-REVIEW-FREEZE: `version` is what the approver's screen sends back with the approval; `review_version`
    # what was stamped at submission (null outside review); `last_reopen` who sent it back to editing, and why.
    version = serializers.SerializerMethodField()
    review_version = serializers.SerializerMethodField()
    last_reopen = serializers.SerializerMethodField()
    # Review #240 P2: once submitted, a count is approved only from review (the screen hides «Aprobar» meanwhile).
    was_submitted = serializers.SerializerMethodField()
    # DEC-INV-06: who approved, and — when they had performed the count themselves — when and why.
    approved_by_username = serializers.SerializerMethodField()
    self_approved = serializers.SerializerMethodField()

    class Meta:
        model = InventoryCount
        fields = [
            'id', 'company', 'branch', 'branch_name', 'status', 'status_label',
            'kind', 'kind_label', 'source_job',
            'reason', 'items', 'counted_items',
            'created_by', 'created_by_username', 'created_at',
            'counting_started_at', 'submitted_at', 'submitted_by_username',
            'approved_at', 'cancelled_at', 'updated_at',
            'version', 'review_version', 'last_reopen', 'was_submitted',
            'approved_by_username', 'self_approved',
        ]
        read_only_fields = fields

    def get_version(self, obj):
        from .inventory_services import count_version

        return count_version(obj, obj.items.all())

    def get_review_version(self, obj):
        if obj.status != InventoryCount.STATUS_REVIEW:
            return None
        return ((obj.metadata or {}).get('review') or {}).get('version')

    def get_was_submitted(self, obj):
        from .inventory_services import was_submitted

        return was_submitted(obj)

    def get_approved_by_username(self, obj):
        return obj.approved_by.username if obj.approved_by_id else None

    def get_self_approved(self, obj):
        last = (obj.metadata or {}).get('self_approval')
        if not isinstance(last, dict):
            return None
        return {'at': last.get('at'), 'by': last.get('by'), 'reason': last.get('reason', '')}

    def get_last_reopen(self, obj):
        last = (obj.metadata or {}).get('last_reopen')
        if not isinstance(last, dict):
            return None
        return {'at': last.get('at'), 'by': last.get('by'), 'reason': last.get('reason', '')}

    def get_items(self, obj):
        items = obj.items.all()
        if self.context.get('detailed'):
            from .count_services import describe_lines

            return describe_lines(obj, items, costs=bool(self.context.get('costs')))
        return InventoryCountItemSerializer(items, many=True).data

    def get_counted_items(self, obj):
        return sum(1 for item in obj.items.all() if item.physical_quantity is not None)

    def get_created_by_username(self, obj):
        return obj.created_by.username if obj.created_by_id else None

    def get_submitted_by_username(self, obj):
        return obj.submitted_by.username if obj.submitted_by_id else None


class InventoryCountCreateSerializer(serializers.Serializer):
    branch = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    kind = serializers.ChoiceField(
        choices=[c for c, _ in InventoryCount.KIND_CHOICES], required=False,
        default=InventoryCount.KIND_REGULAR,
    )
    source_job = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    # INV-COUNT-UX-04: a regular count may open with its pending lines (what the branch holds, blank).
    include_stocked = serializers.BooleanField(required=False, default=False)


class InventoryCountListSerializer(InventoryCountSerializer):
    """
    INV-COUNT-UX-04 — a count in the HISTORY: no lines. A count that listed what its branch holds carries one line per
    stocked accessory; sending every line of fifty counts on each load was megabytes nobody reads. `counted_items`
    and `listed_items` come annotated by the list view.
    """
    counted_items = serializers.IntegerField(source='counted_lines', read_only=True)
    listed_items = serializers.IntegerField(source='listed_lines', read_only=True)

    class Meta(InventoryCountSerializer.Meta):
        fields = [f for f in InventoryCountSerializer.Meta.fields
                  if f not in ('items', 'version', 'review_version', 'last_reopen', 'was_submitted')] + [
            'listed_items']
        read_only_fields = fields


class InventoryCountItemWriteSerializer(serializers.Serializer):
    """
    `physical_quantity=null` means NOT COUNTED, which is not zero.

    An uncounted product is skipped at approval rather than written down to
    nothing — see inventory_services.approve_inventory_count. `entry` is the
    MIGRATION-C choice for a line whose stock moved since it was counted.
    """

    product = serializers.IntegerField(min_value=1)
    physical_quantity = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    note = serializers.CharField(max_length=250, required=False, allow_blank=True, default='')
    entry = serializers.ChoiceField(choices=['recount', 'correction'], required=False, allow_null=True)
    entry_note = serializers.CharField(max_length=250, required=False, allow_blank=True, default='')


class InventoryCountScanSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=64, required=False, allow_blank=True, trim_whitespace=False)
    product = serializers.IntegerField(min_value=1, required=False)
    mode = serializers.ChoiceField(choices=['lookup', 'increment'])
    expected = serializers.IntegerField(min_value=0, required=False, allow_null=True, default=None)
    step = serializers.IntegerField(min_value=1, max_value=1000, required=False, default=1)

    def validate(self, attrs):
        has_code = bool((attrs.get('code') or '').strip())
        if has_code == ('product' in attrs):
            raise serializers.ValidationError('Indica "code" o "product", uno de los dos.')
        return attrs


class InventoryCountLinesSerializer(serializers.Serializer):
    products = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=500)
    reason = serializers.CharField(max_length=250, required=False, allow_blank=True, default='')


# ---------------------------------------------------------------------------
# SaaS Phase 3 — company configuration and branding
# ---------------------------------------------------------------------------

def _printed_on_paper(instance, field, value):
    """
    DESIGN-VERIFY — company data the papers print (sales note, receipts, tickets) is refused
    when the paper would print part of it as «?» (`document_design.paper_problem`). Only a
    CHANGE is checked: a form that sends an old value back unchanged still saves.
    """
    from .document_design import paper_problem

    if instance is not None and value == getattr(instance, field, None):
        return value
    problem = paper_problem(value)
    if problem:
        raise serializers.ValidationError(problem)
    return value


#: SUPPLY-MARGIN-01 — the settings of the suggested price (`supplier_pricing`): only for `costs.view`.
SUPPLIER_PRICING_FIELDS = ('supplier_margin_percent', 'supplier_price_round_to')


class CompanySettingsSerializer(serializers.ModelSerializer):
    """
    Read/write serializer for a company's own configuration.

    `fields` IS THE ALLOWLIST, and that is the security property. `company` is
    absent, so settings cannot be repointed at another tenant by editing an id;
    `Company.slug` and `Company.is_active` are not on this model at all, so a
    company administrator physically cannot reach them from this screen — they
    remain platform-operator decisions.

    `currency` is read-only on purpose: the value is stored so the model is ready
    for multi-currency, but checkout charges through the gateway in one currency
    configured at the platform level. A dropdown that let a tenant pick USD while
    the gateway billed PEN would be a lie with a UI on it.
    """

    company_name = serializers.CharField(source='company.name', read_only=True)
    company_slug = serializers.CharField(source='company.slug', read_only=True)
    whatsapp_link = serializers.SerializerMethodField()

    class Meta:
        model = CompanySettings
        fields = [
            'company_name', 'company_slug',
            # contact
            'contact_email', 'phone', 'whatsapp_number', 'whatsapp_link',
            'website_url', 'facebook_url', 'instagram_url',
            'legal_address', 'city', 'country_code',
            # branding
            'logo_url',
            # M12E — variantes por contraste. Aditivas: `logo_url` sigue.
            'logo_on_light_url', 'logo_on_dark_url',
            'logo_horizontal_on_light_url', 'logo_horizontal_on_dark_url',
            # El logotipo de los comprobantes: una imagen subida por la tienda.
            'document_logo_url',
            'primary_color', 'accent_color', 'background_color',
            'surface_color', 'text_color', 'border_color',
            # M12E — tema claro
            'light_background_color', 'light_surface_color',
            # business
            'timezone', 'currency',
            # policies
            'warranty_policy_text', 'warranty_policy_url', 'terms_url', 'privacy_url',
            # USED-READY-01 — default warranty days of a used device (null: the policy text only).
            'used_warranty_days',
            # notifications
            'order_notification_email',
            # FISCAL-MAIL-COPY — the internal copy of each settled electronic document. `company.manage`.
            'fiscal_copy_email',
            # CLIENT-SEC-01 — reviewing orders. Both off as created; changing
            # them also takes `settings.manage` (see the view).
            'risk_review_amount', 'hold_orders_pending_review',
            # INVENTORY-UNIFIED-01 — whether publishing in bulk asks for a
            # picture. Off as created; `company.manage`, like the rest.
            'publication_requires_image',
            # MEDIA-OPT-01 (D-MED-3) — quality and longest side of the company's public pictures (empty = platform's).
            'image_quality', 'image_max_edge',
            # MEDIA-OPT-01 · C+D — the sold used-device photo policy (off / empty as created).
            'used_photo_compact_after_sale', 'used_photo_retention_months', 'used_photo_legal_retention_months',
            # DEVICE-COMMERCE-01 (owner, 2026-10-15) — how long the web holds a
            # device, per channel, and whether the web may sell on order while
            # the shelf has it. Changing them takes `settings.manage` too.
            'device_cart_hold_minutes', 'device_checkout_hold_minutes', 'device_hold_ceiling_minutes',
            'web_on_order_over_stock',
            # FINANCIAL-CLOSURE (owner, 2026-10-16) — days a till sale is
            # annulled without a superior. `settings.manage` too.
            'pos_cancel_simple_days',
            # POST-DELIVERY-RETURN (owner, 2026-10-19, D5) — days after delivery
            # a return is registered without a superior. `settings.manage` too.
            'return_simple_days',
            # SUPPLY-MARGIN-01 — the margin and rounding step of the suggested price of a supplier offer. Only
            # with `costs.view` (see `to_representation` and the view); changing them takes `settings.manage`.
            *SUPPLIER_PRICING_FIELDS,
            'updated_at',
        ]
        read_only_fields = [
            'company_name', 'company_slug', 'whatsapp_link', 'currency', 'updated_at',
        ]

    def to_representation(self, instance):
        """SUPPLY-MARGIN-01: the margin keys are ABSENT unless the context says the reader sees costs."""
        data = super().to_representation(instance)
        if not self.context.get('with_cost'):
            for field in SUPPLIER_PRICING_FIELDS:
                data.pop(field, None)
        return data

    def get_whatsapp_link(self, obj):
        from .company_settings import build_whatsapp_link
        return build_whatsapp_link(obj.whatsapp_number)

    def to_internal_value(self, data):
        # USED-READY-01 — the settings form sends every field as text: an empty «Garantía de seminuevos» is «none».
        if hasattr(data, 'get') and isinstance(data.get('used_warranty_days'), str) \
                and not data.get('used_warranty_days').strip():
            data = {**data, 'used_warranty_days': None}
        # SUPPLY-MARGIN-01 — an empty margin or step is «none», like the warranty days above. MEDIA-OPT-01: the same
        # for the image quality and longest side.
        for field in (*SUPPLIER_PRICING_FIELDS, 'image_quality', 'image_max_edge', 'used_photo_retention_months',
                      'used_photo_legal_retention_months'):
            if hasattr(data, 'get') and isinstance(data.get(field), str) and not data.get(field).strip():
                data = {**data, field: None}
        return super().to_internal_value(data)

    def validate(self, attrs):
        """The three hold times are checked together: the ceiling depends on the cart's."""
        attrs = super().validate(attrs)
        fields = ('device_cart_hold_minutes', 'device_checkout_hold_minutes', 'device_hold_ceiling_minutes')
        if any(field in attrs for field in fields):
            values = [attrs.get(field, getattr(self.instance, field, None)) for field in fields]
            errors = CompanySettings.hold_minutes_errors(*values)
            if errors:
                raise serializers.ValidationError(errors)
        return attrs

    def validate_document_logo_url(self, value):
        """
        Sólo una imagen subida por ESTA tienda.

        El servidor dibuja este logotipo en el PDF y guarda una copia con cada
        comprobante: necesita sus bytes. Una URL externa o una ruta del frontend
        no se pueden leer desde aquí, y la imagen de otra tienda responde igual
        que una que no existe.
        """
        from . import storefront_media
        from .models import StorefrontImage

        value = (value or '').strip()
        if not value:
            return ''
        public_id = storefront_media.managed_public_id(value)
        company = getattr(self.instance, 'company', None)
        if not public_id or not StorefrontImage.objects.filter(
                public_id=public_id, company=company).exists():
            raise serializers.ValidationError(
                'Sube el logotipo desde este panel: tiene que ser una imagen de tu tienda.')
        return value

    def validate_fiscal_copy_email(self, value):
        """
        FISCAL-MAIL-COPY. ONE plain address, or empty (no copy). The same check as the copy of a sale
        (`order_document_copy.normalise_recipient`): no display name, no list, no line break.
        """
        from .order_document_copy import CopyAddressError, normalise_recipient

        value = (value or '').strip()
        if not value:
            return ''
        try:
            return normalise_recipient(value)
        except CopyAddressError as exc:
            raise serializers.ValidationError(str(exc)) from None

    def validate_warranty_policy_text(self, value):
        """
        Plain text only. This string is rendered in customer emails and PDFs.

        Accepting markup would turn one tenant's settings form into an
        HTML-injection vector aimed at other people's inboxes. The check is
        deliberately blunt — angle brackets have no legitimate use in a warranty
        sentence — rather than a sanitiser, which would be a parser to get wrong.
        """
        if value and ('<' in value or '>' in value):
            raise serializers.ValidationError(
                'La política de garantía debe ser texto plano, sin etiquetas HTML.'
            )
        return _printed_on_paper(self.instance, 'warranty_policy_text', value)

    # DESIGN-VERIFY: the contact data every paper prints in its header.
    def validate_phone(self, value):
        return _printed_on_paper(self.instance, 'phone', value)

    def validate_legal_address(self, value):
        return _printed_on_paper(self.instance, 'legal_address', value)

    def validate_city(self, value):
        return _printed_on_paper(self.instance, 'city', value)

    def validate_country_code(self, value):
        if value and not (len(value) == 2 and value.isalpha()):
            raise serializers.ValidationError(
                'El código de país debe tener 2 letras (ISO 3166-1, ej. PE).'
            )
        return (value or '').upper()


class CompanyIdentityWriteSerializer(serializers.Serializer):
    """
    The three identity fields that live on `Company` but belong to the business.

    Separated from `CompanySerializer` because that one can also write `slug` and
    `is_active`, which are platform decisions. This one reaches exactly three
    columns and nothing else.
    """

    name = serializers.CharField(max_length=200, required=False)
    legal_name = serializers.CharField(
        max_length=255, required=False, allow_blank=True,
    )
    tax_id = serializers.CharField(max_length=20, required=False, allow_blank=True)

    def validate_name(self, value):
        if not (value or '').strip():
            raise serializers.ValidationError('El nombre de la empresa es obligatorio.')
        return _printed_on_paper(self.context.get('company'), 'name', value.strip())

    def validate_legal_name(self, value):
        # DESIGN-VERIFY: both head every paper of the company.
        return _printed_on_paper(self.context.get('company'), 'legal_name', value)


class StorefrontConfigSerializer(serializers.Serializer):
    """
    The PUBLIC face of a company's configuration.

    Built by hand rather than from the model so the public surface is a
    deliberate list rather than "the model minus whatever somebody remembered to
    exclude". `order_notification_email` is the field this shape exists to keep
    out: it is an internal routing address, and publishing it would hand every
    visitor a tenant's operations inbox.
    """

    company = serializers.DictField()
    branding = serializers.DictField()
    contact = serializers.DictField()
    policies = serializers.DictField()


# ---------------------------------------------------------------------------
# SaaS Phase 2E — internal document sequences
# ---------------------------------------------------------------------------

class InternalSequenceSerializer(serializers.ModelSerializer):
    """
    Read serializer for one series.

    `preview` is what the NEXT number would look like. It is computed, not
    allocated: rendering it consumes nothing, which is the difference between a
    settings screen and a number burner.
    """

    branch_name = serializers.CharField(source='branch.name', read_only=True, default=None)
    document_type_label = serializers.CharField(
        source='get_document_type_display', read_only=True,
    )
    preview = serializers.CharField(read_only=True)
    has_issued = serializers.BooleanField(read_only=True)
    can_edit_next_value = serializers.SerializerMethodField()

    class Meta:
        model = InternalSequence
        fields = [
            'id', 'company', 'branch', 'branch_name',
            'document_type', 'document_type_label',
            'prefix', 'padding', 'next_value',
            'preview', 'has_issued', 'can_edit_next_value',
            'is_active', 'updated_at',
        ]
        read_only_fields = fields

    def get_can_edit_next_value(self, obj):
        from .sequences import can_edit_next_value
        return can_edit_next_value(obj)


class InternalSequenceWriteSerializer(serializers.Serializer):
    """
    Write payload for one series.

    `company` and `branch` are ABSENT. A series belongs to the company and branch
    it was created for; letting a PATCH move it would hand one tenant's counter
    to another, and would do it through the field that decides whose numbers
    those are.

    `next_value` is accepted but the VIEW decides whether it may be applied —
    see `sequences.can_edit_next_value()`. Validation of shape and validation of
    authority are different questions, and the second one needs the row.
    """

    prefix = serializers.CharField(
        max_length=12, required=False, allow_blank=True, trim_whitespace=False,
    )
    padding = serializers.IntegerField(
        required=False,
        min_value=InternalSequence.MIN_PADDING,
        max_value=InternalSequence.MAX_PADDING,
    )
    next_value = serializers.IntegerField(required=False, min_value=1)
    is_active = serializers.BooleanField(required=False)

    def validate_prefix(self, value):
        """
        Runs the model validator, so the API and the ORM reject the same strings.

        The message names the allowed characters rather than saying "invalid":
        somebody typing `NV/2026/` needs to know the slash is the problem.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError

        from .models import validate_sequence_prefix

        try:
            validate_sequence_prefix(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages)
        return value


class SequenceScopeSerializer(serializers.Serializer):
    """Just the scope. Separate because changing it is a different decision."""

    scope = serializers.ChoiceField(
        choices=[c[0] for c in CompanySettings.SEQUENCE_SCOPE_CHOICES],
    )


# ---------------------------------------------------------------------------
# SaaS Phase 4 — customers
# ---------------------------------------------------------------------------

class CustomerSerializer(serializers.ModelSerializer):
    """
    A customer as the internal CRM shows it.

    `company` is read-only and absent from every write path. The tenant comes
    from the resolved context, never from the body — a client that could name its
    own company would be able to file a record inside somebody else's CRM.
    """

    display_name = serializers.CharField(read_only=True)
    has_account = serializers.BooleanField(read_only=True)
    document_type_label = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = [
            'id', 'display_name', 'has_account', 'customer_type',
            'first_name', 'last_name', 'business_name',
            'document_type', 'document_type_label', 'document_number',
            'phone', 'email',
            'address_line', 'district', 'city',
            'notes', 'is_active',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_document_type_label(self, obj):
        return obj.get_document_type_display() if obj.document_type else ''


class CustomerListSerializer(serializers.ModelSerializer):
    """
    The list row.

    Deliberately WITHOUT `notes`. Internal notes are written for one reader at a
    time and can be blunt; a list is skimmed over someone's shoulder at a
    counter. They are one click away in the detail, which is where the person
    reading them has chosen to look.
    """

    display_name = serializers.CharField(read_only=True)
    has_account = serializers.BooleanField(read_only=True)

    class Meta:
        model = Customer
        fields = [
            'id', 'display_name', 'has_account', 'customer_type',
            'document_type', 'document_number', 'phone', 'email',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = fields


class CustomerWriteSerializer(serializers.ModelSerializer):
    """
    Create and update.

    `company`, `user`, `created_by` and the timestamps are not fields here at
    all. Omitting them is stronger than validating them away: there is no code
    path where a request body can influence who owns the record.
    """

    class Meta:
        model = Customer
        fields = [
            'customer_type',
            'first_name', 'last_name', 'business_name',
            'document_type', 'document_number',
            'phone', 'email',
            'address_line', 'district', 'city',
            'notes', 'is_active',
        ]

    def validate_notes(self, value):
        if value and len(value) > 2000:
            raise serializers.ValidationError('Máximo 2000 caracteres.')
        if has_control_text(value, multi_line=True):
            raise serializers.ValidationError(CONTROL_CHARACTER_MESSAGE)
        return value

    def validate(self, attrs):
        # SEC-MONEY-01 — the name of a customer becomes the buyer's name on the till's receipts and its XML.
        refuse_control_characters(
            attrs, single_line=('first_name', 'last_name', 'business_name', 'address_line', 'district', 'city'),
            multi_line=())
        return super().validate(attrs)

    def validate_document_number(self, value):
        value = normalize_document_number(value)
        if value and not re.fullmatch(r'[A-Z0-9-]{4,20}', value):
            raise serializers.ValidationError(
                'Sólo letras, dígitos y guiones (4 a 20 caracteres).'
            )
        return value

    def validate_phone(self, value):
        value = normalize_customer_phone(value)
        if value and not re.fullmatch(r'\+?\d{6,20}', value):
            raise serializers.ValidationError(
                'Indica un número de teléfono válido.'
            )
        return value


class CustomerOrderSerializer(serializers.ModelSerializer):
    """
    One line of a customer's commercial history.

    Reads the ORDER's own snapshot, never the customer's current details: the
    point of showing history is to show what happened, and what happened
    included the address the parcel actually went to.

    Carries no gateway identifier and no payment error, for the same reason the
    rest of the internal order surface does not.
    """

    class Meta:
        model = Order
        fields = [
            'id', 'created_at', 'paid_at', 'status', 'fulfillment_status',
            'total', 'discount_amount', 'paid',
            'customer_name', 'customer_phone', 'document_type', 'document_number',
            'delivery_method',
        ]
        read_only_fields = fields
