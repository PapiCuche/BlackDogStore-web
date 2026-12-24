"""
Serializers for the CUSTOMER surface — `/api/v1/customer/`.

WHY A THIRD SET OF SERIALIZERS

There are now three audiences, and they are not the same reader:

  PUBLIC    — anyone. A shop window.
  CUSTOMER  — a client of ONE company, reading their OWN records.
  INTERNAL  — staff of a company, reading the company's records under a
              capability. (Not implemented yet — DEC-API-001.)

The legacy `OrderSerializer` belongs to the web frontend and lists
a gateway identifier among its fields. That is a payment-processor identifier,
and it has no business in a mobile response no matter who is asking. Reusing it
"because it is close enough" is exactly how internal data reaches a customer
screen.

So the customer contract is declared here, as an ALLOWLIST. Adding a field to
the model, or to the legacy serializer, does not add it to this response.
"""
from rest_framework import serializers

from .models import Order, OrderItem, Product
from .serializers import (
    DeliveryMethodLabelField, OrdersPrimingListSerializer, closed_product_payload, gated_image_url,
    order_line_products, order_line_unit_photo, prime_order_unit_photos, prime_variant_galleries,
)


class V1CustomerOrderItemSerializer(serializers.ModelSerializer):
    """
    One line of the customer's OWN order, in the app.

    `quantity` and `price` are what the ORDER recorded: they never change. The
    other three are read from the product AS IT IS TODAY, and a product that
    has left the web since (hidden or deactivated) is not on sale to anybody:
    of it the line carries only what the web's closed line carries
    (`serializers.closed_product_payload`) — its name and its picture. Its
    slug, which is its address in the catalogue, is EMPTY. The key stays: the
    app reads it, and «no address» is the truth.

    A product that is still sold online is exactly what it was.
    """

    product_name = serializers.CharField(source='product.name', read_only=True, default='')
    product_slug = serializers.CharField(source='product.slug', read_only=True, default='')
    image_url = serializers.CharField(source='product.image_url', read_only=True, default='')

    class Meta:
        model = OrderItem
        # `price` is the price PAID, frozen on the line. Not today's price, which
        # is what a customer looking at an old receipt would find confusing and
        # what a refund conversation would have to argue about.
        fields = ['id', 'product_name', 'product_slug', 'image_url', 'quantity', 'price']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        product = instance.product
        if instance.is_custom:
            # POS-CUSTOM-01: what the till typed; its system product has no address and no picture.
            data['product_name'] = instance.description_snapshot
            data['product_slug'] = ''
            data['image_url'] = ''
        elif not product.is_sold_online:
            closed = closed_product_payload(product, self.context)
            data['product_name'] = closed['name']
            data['product_slug'] = ''
            data['image_url'] = closed['image_url']
        elif product.condition_line == Product.CONDITION_USED and instance.supply_origin != OrderItem.SUPPLY_SUPPLIER:
            # UNIT-PHOTO-02: the device it sold — its public primary photo, or nothing; never a generic picture.
            photo = order_line_unit_photo(self.context, instance)
            data['image_url'] = photo['url'] if photo else ''
        elif product.product_model_id:
            # IMG-GATE-01: a device variant's picture is the gated one (never an unverified or external picture),
            # from the response's batch (the order or the list of orders primed it).
            data['image_url'] = gated_image_url(self.context, product)
        return data


class V1CustomerOrderSerializer(serializers.ModelSerializer):
    items = V1CustomerOrderItemSerializer(many=True, read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    fulfillment_status_label = serializers.CharField(
        source='get_fulfillment_status_display', read_only=True,
    )
    # TENANT-LEAK-DELIVERY: the same string field as before, but the label is
    # the tenant-neutral one, naming the order's own city for the local
    # delivery — not the model's «Delivery Arequipa».
    delivery_method_label = DeliveryMethodLabelField()
    # DELIVERY-01, an added field: which carrier and agency, the waybill and an
    # https address to follow it — or null. Its own closed shape
    # (`delivery_services.buyer_payload`): no freight, no recipient, no author.
    delivery = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            'id',
            'status',
            'status_label',
            # BR-003, closed for v1. The column has existed since Phase 2C; the
            # legacy serializer never exposed it, so a customer could see that a
            # payment succeeded and nothing about whether the goods had moved.
            'fulfillment_status',
            'fulfillment_status_label',
            'total',
            'discount_amount',
            'coupon_code',
            'delivery_method',
            'delivery_method_label',
            'created_at',
            'paid_at',
            'items',
            'delivery',
        ]
        read_only_fields = fields
        # Review of #408: the pictures of every line of every order, read once.
        list_serializer_class = OrdersPrimingListSerializer

    def get_delivery(self, obj):
        from .delivery_services import buyer_payload_for

        return buyer_payload_for(obj)

    def to_representation(self, instance):
        prime_variant_galleries(self.context, order_line_products([instance]))
        prime_order_unit_photos(self.context, [instance])
        return super().to_representation(instance)

    # ── What is deliberately ABSENT, and why ────────────────────────────────
    #
    # gateway identifiers (see PaymentTransaction)
    #     Payment-processor identifiers. Nothing a customer can do with one, and
    #     everything an attacker holding a leaked order could.
    # payment_error, email_send_error
    #     Operational diagnostics. "SMTP timeout" is not an order status.
    # cart_session_key
    #     A session handle. Handing it back is handing back a session.
    # confirmation_email_sent_at, internal_notification_sent_at
    #     Internal delivery bookkeeping about our own systems.
    # user, customer, company, fulfillment_branch, company_snapshot
    #     Internal identifiers and structure. A customer needs their order, not
    #     the shape of the business behind it.
    # customer_name, customer_email, customer_phone, document_*, address_*
    #     The buyer already knows these — they typed them. Echoing personal data
    #     back over the wire widens what a leaked response is worth without
    #     telling the reader anything new.
    # notes
    #     Ambiguous by name: it is the buyer's delivery note, but nothing stops
    #     an operator using it as an internal remark. Excluded until the domain
    #     says which it is.
