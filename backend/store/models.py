import hashlib
import re
import secrets
import uuid
from datetime import timedelta

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models.functions import Length, Lower, Now
from django.db.models.lookups import LessThanOrEqual
from django.core.validators import MaxLengthValidator, MinValueValidator, MaxValueValidator
from django.contrib.postgres.functions import RandomUUID
from django.utils import timezone


class DocumentType(models.TextChoices):
    """
    Identity documents accepted across the platform.

    Defined ONCE, at module level, because two domains need it: an `Order`
    records the document the BUYER gave at checkout, and a `Customer` records the
    document the CRM holds for that person or business. They describe the same
    real-world vocabulary.

    The alternative — a second enum on `Customer` — would have let the two drift.
    A `Customer` saved with `'DNI'` and an `Order` saved with `'dni'` would never
    match again, and the deterministic matching this phase depends on would fail
    silently rather than loudly.

    `Order.DocumentType` remains as an alias so existing call sites keep working,
    and so the dependency runs Customer → shared vocabulary, never
    Customer → Order.
    """

    DNI = 'dni', 'DNI'
    RUC = 'ruc', 'RUC'
    CE = 'ce', 'Carnet de Extranjería'


class SalesChannel(models.TextChoices):
    """
    Where a sale happened. Module level because analytics, the POS service and
    the storefront all reason about it, and none of them should import another.
    """

    ONLINE = 'online', 'Tienda online'
    POS = 'pos', 'Punto de venta'


class DiscountSource(models.TextChoices):
    """
    Why money came off a sale.

    Kept apart from the AMOUNT on purpose: `discount_amount` is what the
    customer did not pay, and this is the reason it was allowed. A promotion the
    company configured in advance and a decision somebody made at the counter
    are different events, and only the second one needs a name attached to it.
    """

    NONE = 'none', 'Sin descuento'
    COUPON = 'coupon', 'Código promocional'
    MANUAL = 'manual', 'Descuento manual'
    # C1.3: fired by the basket itself, with nobody typing anything.
    PROMOTION = 'promotion', 'Promoción automática'


class PaymentMethod(models.TextChoices):
    """
    How the money arrived.

    `ONLINE` means the storefront's payment gateway took it. It is named for
    the CHANNEL, not for the company processing it — P0-F replaced one gateway
    with another, and a value called after the old provider would have had to
    be migrated again, in every order, report and receipt, for no commercial
    reason. WHICH gateway, and which attempt, is `PaymentTransaction`.

    The rest are what a person at a counter reports having received: this
    records the fact, it does not process a payment.
    """

    ONLINE = 'online', 'Pago en línea'
    CASH = 'cash', 'Efectivo'
    CARD = 'card', 'Tarjeta'
    TRANSFER = 'transfer', 'Transferencia'
    OTHER = 'other', 'Otro'


def validate_asset_url(value):
    """
    Una ruta del propio sitio, o una URL absoluta http(s). Nada más.

    M12E amplió `logo_url` de `URLField` a `CharField` porque estas rutas son
    SERVIDAS POR EL FRONTEND —`/assets/branding/logo.png`— y un `URLField` las
    rechaza: una URL absoluta convertiría un cambio de host en un logo roto.

    Pero ampliar el tipo se llevó por delante toda la validación, y eso fue una
    regresión de seguridad que la suite atrapó: el valor acaba en el `src` de una
    imagen, así que `javascript:` y `data:` tienen que seguir siendo imposibles.
    Un esquema que el navegador pueda interpretar como código no es una ruta de
    logotipo por mucho que quepa en una columna de texto.

    Vacío se acepta: significa «no tengo esta variante».
    """
    import re

    from django.core.exceptions import ValidationError

    if not value:
        return
    text = str(value).strip()
    message = 'Usa una ruta del sitio que empiece por «/» o una URL http(s).'
    # SEC-INFRA-01. Los navegadores leen `\` como `/` en una URL y quitan los
    # tabuladores y saltos de línea: `/\evil.example` y `/<tab>/evil.example` son
    # `//evil.example`. Ninguna ruta ni URL legítima lleva ninguno de los dos.
    if '\\' in text or re.search(r'[\x00-\x1f\x7f]', text):
        raise ValidationError(message)
    # Relativa del propio sitio. `//` queda fuera a propósito: `//evil.example`
    # es una URL absoluta de protocolo relativo disfrazada de ruta.
    if text.startswith('/') and not text.startswith('//'):
        return
    if re.match(r'^https?://[^\s]+$', text, re.IGNORECASE):
        return
    raise ValidationError(message)


class Category(models.Model):
    """
    A catalogue category owned by one Company.

    Phase 2B: `slug` is no longer globally unique. Two tenants may each have a
    category called "iphone" — a global unique would have made the platform
    unsellable to a second Apple reseller.
    """

    company = models.ForeignKey(
        'store.Company', on_delete=models.PROTECT, related_name='categories',
    )
    name = models.CharField(max_length=200)
    slug = models.SlugField()
    #: La imagen con la que la tienda presenta la categoría en su portada.
    #: Vacía es un estado válido: la portada muestra el hueco, no una imagen
    #: de otra empresa. Una ruta del sitio o una URL http(s), como los logotipos.
    image_url = models.CharField(
        max_length=500, blank=True, default='',
        validators=[validate_asset_url],
    )

    # STOREFRONT-CATEGORIES. How THIS shop presents the category, decided by
    # the shop and not by a list in the frontend:
    #   is_active     offered to the public at all (menu, catalogue filter, home).
    #                 Retiring a category does not hide its products.
    #   show_on_home  one of the families the home page illustrates.
    #   home_order    ascending; ties go by name.
    is_active = models.BooleanField(default=True)
    show_on_home = models.BooleanField(default=True)
    home_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'slug'], name='unique_category_slug_per_company',
            ),
        ]
        indexes = [models.Index(fields=['company', 'slug'])]

    def __str__(self):
        return self.name


class Product(models.Model):
    """
    A catalogue product owned by one Company.

    INVARIANT: a product's category must belong to the same company. Otherwise a
    tenant could attach its product to another tenant's taxonomy and leak the
    relationship in both directions. Enforced in clean() (so every ORM write is
    covered) AND independently in the admin serializer, so no request path relies
    on clean() alone.

    `inventory` — SEMANTICS CHANGED IN PHASE 2D. READ THIS BEFORE USING IT.

    It is no longer the source of truth. `BranchStock.quantity` is, per branch.
    `inventory` is now a COMPATIBILITY AGGREGATE: the sum of this product's
    BranchStock quantities across its company's branches, maintained inside the
    same transaction as every stock movement by `store.inventory_services`.

    It survives because the public catalogue API, the admin product list and
    several reports have exposed a field with this name since Phase 0, and
    breaking that would break the storefront for no gain. It is a DERIVED
    number: nothing outside inventory_services may write it, and no decision
    about whether a sale can be fulfilled may be taken from it — that question
    is always "how much is in THIS branch", which only BranchStock answers.

    See docs/saas-multiempresa.md, "Product.inventory (compatibilidad)".
    """

    company = models.ForeignKey(
        'store.Company', on_delete=models.PROTECT, related_name='products',
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField()
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    inventory = models.IntegerField(default=0)
    #: THE ADDRESS THE STOREFRONT SHOWS. Read by the catalogue, the cart, order
    #: lines and the POS since Phase 0, so it stays. Two sources:
    #:   * the product has a gallery (`ProductImage`) -> the address of its
    #:     primary image, written by `store.product_media` and by nobody else;
    #:   * it has none yet -> whatever was typed or imported: an absolute
    #:     http(s) URL or a path of the site itself.
    #: A `CharField` and not a `URLField` for the reason `Category.image_url`
    #: is one: an uploaded image is addressed by a path of the site, and a
    #: `URLField` rejects it.
    image_url = models.CharField(
        max_length=500, blank=True, default='', validators=[validate_asset_url],
    )
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    # PRODUCT-DESTINATION-01. Whether the product is offered in the public
    # online shop. ANOTHER FACT THAN `is_active`: a spare part or a device sold
    # only over the counter is in use — sold at the till, counted in inventory,
    # used on the bench — and simply not for the web. False = «sólo stock
    # interno». What the public may see or buy is `is_sold_online`, and its
    # queryset twin `tenancy.company_storefront_products`.
    #
    # `db_default` too: the release before this column keeps inserting products
    # while a deployment migrates, and after a rollback.
    is_published_online = models.BooleanField(default=True, db_default=True)
    # SERIALIZED-STOCK. Each unit of this product is tracked by its own serial
    # number (`StockUnit`). Its `BranchStock.quantity` is then never typed: it is
    # always the number of AVAILABLE units in that branch. Changed only through
    # `stock_unit_services.set_serialized`, and only while there is no stock.
    is_serialized = models.BooleanField(default=False)
    # A cellular device: every unit must also carry a valid IMEI.
    requires_imei = models.BooleanField(default=False)
    # DEVICE-COMMERCE-01 · DC1. The catalogue's REFERENCE cost: what the shop
    # expects to pay for one unit, typed or imported. NOT a valuation. It is
    # used only when a branch has no average yet for this product, and every
    # movement or sale line that took it says so (`cost_source='reference'`).
    # Changing it never rewrites the history: snapshots were taken already.
    reference_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    # DEVICE-COMMERCE-01 · DC2 — A VARIANT IS STILL A PRODUCT. A model («iPhone
    # 16») groups products that differ by its options (capacity, colour) and by
    # their line (new / used). Each variant keeps its own price, stock, Kardex,
    # cart line and fiscal line, so nothing downstream learns a new concept. A
    # product without a model (an accessory) is exactly what it was.
    CONDITION_NEW = 'new'
    CONDITION_USED = 'used'
    CONDITION_LINE_CHOICES = [(CONDITION_NEW, 'Nuevo'), (CONDITION_USED, 'Seminuevo')]
    # VARIANT-SAFE-01: PROTECT (was SET_NULL). A model with variants is never deleted: its variants would become
    # loose products and lose their line, options and palette silently.
    product_model = models.ForeignKey(
        'store.ProductModel', null=True, blank=True, on_delete=models.PROTECT, related_name='variants',
    )
    # `db_default`: the previous release keeps inserting products while this migrates.
    condition_line = models.CharField(
        max_length=8, choices=CONDITION_LINE_CHOICES, default=CONDITION_NEW, db_default=CONDITION_NEW,
    )
    #: The variant's option ids, sorted and joined («4-17»). Written ONLY by
    #: `variant_services`, and what lets the database refuse two variants of one
    #: model with the same options in the same line.
    variant_key = models.CharField(max_length=120, blank=True, default='', db_default='')

    # DEVICE-COMMERCE-01 · DC3 — HOW IT MAY BE SOLD. Stock 0 is NOT sellable:
    # `stock` (what every product did before) sells only what the shelf has;
    # `stock_or_order` also sells «bajo pedido», but only while a valid offer
    # of a supplier covers the whole line (`supply_services.availability`).
    # Written only by `supply_services.set_sale_mode`.
    SALE_MODE_STOCK = 'stock'
    SALE_MODE_STOCK_OR_ORDER = 'stock_or_order'
    SALE_MODE_CHOICES = [(SALE_MODE_STOCK, 'Sólo stock propio'), (SALE_MODE_STOCK_OR_ORDER, 'Stock o bajo pedido')]
    sale_mode = models.CharField(
        max_length=16, choices=SALE_MODE_CHOICES, default=SALE_MODE_STOCK, db_default=SALE_MODE_STOCK,
    )
    # CATALOG-COMMERCIAL-01 · A1b-2 (DEC-CATALOG-VARIANT-DRAFT-01) — WHERE THE ROW CAME FROM, and the
    # one commercial transition it has gone through.
    #
    # `draft_origin` is PROVENANCE, immutable, never an authorisation: 'palette' for a variant created
    # from the palette matrix (`device_catalog.create_variant_product`), '' for every row born any
    # other way (the form, a load, the catalogue proposal, the guided registration, the previous
    # release). It is never cleared.
    #
    # `sale_enabled_at` / `sale_enabled_by` record the ONLY transition such a row goes through:
    # `device_catalog.enable_variant_for_sale`, by `products.manage`, once the configuration is complete
    # in the palette and the price is real. Hiding the product afterwards does not clear them.
    #
    # PENDING = `draft_origin != '' AND sale_enabled_at IS NULL` — `is_pending_draft` for a row in hand,
    # `pending_draft_q()` for a queryset: ONE definition, which the shop, the till, the publication rule
    # and the sale mode read. A historical row (`draft_origin=''`) is neither pending nor «enabled»: it
    # is a product governed by its rules of always, and no predicate here ever matches it.
    #
    # `db_default` and NULL: the release before these columns keeps inserting products while a
    # deployment migrates, and after a rollback; those rows are '' / NULL, so never pending.
    DRAFT_ORIGIN_NONE = ''
    DRAFT_ORIGIN_PALETTE = 'palette'
    DRAFT_ORIGIN_CHOICES = [(DRAFT_ORIGIN_NONE, 'Sin procedencia de borrador'),
                            (DRAFT_ORIGIN_PALETTE, 'Paleta del modelo')]
    draft_origin = models.CharField(
        max_length=16, choices=DRAFT_ORIGIN_CHOICES, blank=True, default=DRAFT_ORIGIN_NONE,
        db_default=DRAFT_ORIGIN_NONE,
    )
    sale_enabled_at = models.DateTimeField(null=True, blank=True)
    sale_enabled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    # VARIANT-SAFE-01 — ARCHIVED: a variant with history that the company no longer uses. It keeps its row (sales,
    # Kardex, devices and documents point at it) and its place in `unique_variant_per_model_line`, so nothing can
    # create the same combination again behind its back. It is out of the shop, the till, every importer and
    # resolver, and the palette's «existing» set. Written ONLY by `variant_lifecycle.archive_variant` /
    # `unarchive_variant`. The database refuses an archived row that is active (`archived_product_is_inactive`):
    # no importer, form or bulk update can bring it back without the explicit, audited unarchive.
    # NULL / '' (no db_default needed): the previous release never writes them.
    archived_at = models.DateTimeField(null=True, blank=True)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    archive_reason = models.CharField(max_length=500, blank=True, default='', db_default='')
    # POS-CUSTOM-01 (docs/adr-pos-custom-lines.md) — a SYSTEM product: the one row per company and kind that the
    # till's custom lines point at, so every reader of `OrderItem.product` keeps a real product. Born inactive,
    # archived and unpublished (`pos_custom_lines.system_product`) and never sold from the catalogue: the line's
    # own description, price and unit are what was sold. '' for every catalogue product.
    SYSTEM_CUSTOM_GOOD = 'custom_good'
    SYSTEM_CUSTOM_SERVICE = 'custom_service'
    SYSTEM_ROLE_CHOICES = [('', 'Producto de catálogo'), (SYSTEM_CUSTOM_GOOD, 'Producto personalizado'),
                           (SYSTEM_CUSTOM_SERVICE, 'Servicio personalizado')]
    system_role = models.CharField(
        max_length=16, choices=SYSTEM_ROLE_CHOICES, blank=True, default='', db_default='', editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'slug'], name='unique_product_slug_per_company',
            ),
            # POS-CUSTOM-01: one system product per company and kind; it never comes back to life.
            models.UniqueConstraint(
                fields=['company', 'system_role'], condition=~models.Q(system_role=''),
                name='unique_system_product_per_company',
            ),
            models.CheckConstraint(
                condition=models.Q(system_role='') | models.Q(is_active=False, is_published_online=False,
                                                              is_serialized=False),
                name='system_product_never_sold_from_catalogue',
            ),
            models.CheckConstraint(
                condition=models.Q(archived_at__isnull=True) | models.Q(is_active=False),
                name='archived_product_is_inactive',
            ),
            models.UniqueConstraint(
                fields=['product_model', 'condition_line', 'variant_key'],
                condition=models.Q(product_model__isnull=False),
                name='unique_variant_per_model_line',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'slug']),
            models.Index(fields=['company', 'is_active']),
            models.Index(fields=['company', 'category']),
            # A1b-2: `pending_draft_q()` runs in the shop and the till on every request; the rows with a
            # provenance are the few, so the partial index is tiny and the historical rows cost nothing.
            models.Index(fields=['company', 'draft_origin'], condition=~models.Q(draft_origin=''),
                         name='product_draft_origin_idx'),
        ]

    @staticmethod
    def pending_draft_q():
        """
        The queryset twin of `is_pending_draft`: a variant created from the palette that nobody has
        enabled for sale yet. `exclude(Product.pending_draft_q())` is the belt every sellable set wears.
        """
        return models.Q(sale_enabled_at__isnull=True) & ~models.Q(draft_origin='')

    @property
    def is_pending_draft(self) -> bool:
        """A1b-2: born from the palette and not yet enabled for sale. A row without provenance is never pending."""
        return bool(self.draft_origin) and self.sale_enabled_at is None

    @property
    def is_sold_online(self) -> bool:
        """
        Whether a visitor of the public shop may see it and buy it.

        The ONE definition, for a product already in hand (a cart line, a
        campaign). Its queryset twin is `tenancy.company_storefront_products`;
        a third copy somewhere else is how a hidden product ends up for sale.

        A1b-2: a pending draft is not for sale whatever its flags say — the
        platform admin can write `is_published_online` without any service, and
        this belt (with the queryset's) is what keeps such a row off the shop.
        """
        return bool(self.is_active and self.is_published_online and not self.is_pending_draft
                    and self.archived_at is None)

    @property
    def is_archived(self) -> bool:
        """VARIANT-SAFE-01: archived by `variant_lifecycle.archive_variant` (always inactive too)."""
        return self.archived_at is not None

    @property
    def sells_by_unit(self) -> bool:
        """
        DC2 — the web sells THIS product device by device: the buyer's cart
        holds a concrete unit, and that unit is the one that leaves. True for a
        serialized variant of a model, new or used. Other serialized products
        keep SERIAL-PICK-01's rule (the payment sets the oldest aside).
        """
        return bool(self.is_serialized and self.product_model_id)

    def __str__(self):
        return self.name

    def clean(self):
        """
        Reject a category owned by a different company.

        Known gap, consistent with the rest of the codebase: bulk_create() and
        queryset.update() bypass save() and therefore this check. The admin
        serializer validates the same invariant independently.
        """
        from django.core.exceptions import ValidationError

        if (
            self.category_id
            and self.company_id
            and self.category.company_id is not None
            and self.category.company_id != self.company_id
        ):
            raise ValidationError(
                {'category': 'La categoría no pertenece a la empresa de este producto.'}
            )
        if (
            self.product_model_id
            and self.company_id
            and self.product_model.company_id != self.company_id
        ):
            raise ValidationError(
                {'product_model': 'El modelo no pertenece a la empresa de este producto.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class ProductImage(models.Model):
    """
    One picture in a product's gallery, uploaded from the panel.

    THE ROW IS NOT THE FILE. The pixels are a `StorefrontImage`: the same
    pipeline the hero and the categories use (re-encoded from pixels, owned by
    one company, public because the catalogue is public, swept when nothing
    shows it). This row says which product shows it, in what position, with
    what alternative text, and whether it is the primary one.

    `image_url` holds the image's ADDRESS (`/api/storefront/images/<id>`), like
    every other slot of the storefront. That is deliberate: the sweep counts
    references by looking for the identifier in every address field of the
    platform, so a gallery image is "in use" without that code knowing this
    model exists.

    `company` is explicit and always equal to `product.company`. It is what
    lets a gallery be listed and guarded by tenant without a join.
    """

    company = models.ForeignKey(
        'store.Company', on_delete=models.CASCADE, related_name='product_images',
    )
    # VARIANT-SAFE-01: PROTECT, never CASCADE. A gallery is work somebody uploaded: deleting a product never takes
    # it along silently (`variant_lifecycle` lists it as a blocker; the gallery removes pictures one by one).
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='images',
    )
    image_url = models.CharField(max_length=255, validators=[validate_asset_url])
    #: For people who do not see the picture. Empty means "the product name".
    alt_text = models.CharField(max_length=160, blank=True, default='')
    #: Copied from the stored image when it is placed. The image never changes
    #: under its address, so neither do these; having them here lets a product
    #: list reserve the space without one lookup per picture.
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    #: Of the file as it was UPLOADED, before re-encoding. Only to recognise
    #: the same picture arriving again for the SAME product (a bulk import run
    #: twice). Never compared across products or companies.
    source_sha256 = models.CharField(max_length=64, blank=True, default='')
    sort_order = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='uploaded_product_images',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'id']
        indexes = [models.Index(fields=['company', 'product'])]
        constraints = [
            models.UniqueConstraint(
                fields=['product'], condition=models.Q(is_primary=True),
                name='one_primary_image_per_product',
            ),
        ]

    def __str__(self):
        return f'{self.product_id}:{self.sort_order}'

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.product_id and self.company_id and self.product.company_id != self.company_id:
            raise ValidationError(
                {'product': 'La imagen y el producto son de empresas distintas.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class Coupon(models.Model):
    """
    A discount code owned by one Company.

    Phase 2C: `code` is no longer globally unique. Two tenants may each run a
    "BIENVENIDO10" campaign — a global unique would have made the second one
    impossible, and silently sharing one company's coupon with another would be
    worse.
    """

    company = models.ForeignKey(
        'store.Company', on_delete=models.PROTECT, related_name='coupons',
    )
    code = models.CharField(max_length=50)
    discount_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100)]
    )
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'code'], name='unique_coupon_code_per_company',
            ),
        ]
        indexes = [models.Index(fields=['company', 'code'])]

    def __str__(self):
        return f"{self.code} — {self.discount_percent}%"


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = 'pending_payment', 'Pendiente de pago'
        PAID = 'paid', 'Pagado'
        FAILED = 'failed', 'Fallido'
        CANCELLED = 'cancelled', 'Cancelado'
        EXPIRED = 'expired', 'Expirado'
        REFUNDED = 'refunded', 'Reembolsado'

    class FulfillmentStatus(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        CONFIRMED = 'confirmed', 'Confirmado'
        PREPARING = 'preparing', 'En preparación'
        READY_FOR_PICKUP = 'ready_for_pickup', 'Listo para retiro'
        SHIPPED = 'shipped', 'Enviado'
        DELIVERED = 'delivered', 'Entregado'
        CANCELLED = 'cancelled', 'Cancelado operativo'

    # Alias of the module-level vocabulary — see DocumentType. Kept so that
    # `Order.DocumentType.DNI` continues to read naturally where an order is the
    # subject, without giving Customer a reason to import Order.
    DocumentType = DocumentType

    class DeliveryMethod(models.TextChoices):
        PICKUP_STORE = 'pickup_store', 'Recojo en tienda'
        DELIVERY_AREQUIPA = 'delivery_arequipa', 'Delivery Arequipa'
        NATIONAL_SHIPPING = 'national_shipping', 'Envío nacional'

    class ReceiptType(models.TextChoices):
        BOLETA = 'boleta', 'Boleta'
        FACTURA = 'factura', 'Factura'

    # Phase 2C — explicit ownership.
    #
    # The tenant is NOT inferred from the items on every read. An order is used
    # by administration, reports, the dashboard, fulfillment, auditing, the
    # customer portal, the webhook and emails; making each of those re-derive the
    # company through a join would be both slow and easy to get wrong once. The
    # invariant `Order.company == every OrderItem.product.company` is enforced at
    # write time instead — see checkout and OrderItem validation.
    company = models.ForeignKey(
        'store.Company', on_delete=models.PROTECT, related_name='orders',
    )
    # Phase 2D — WHICH BRANCH SELLS THIS ORDER.
    #
    # Stock lives in branches now, so "the company has 20 units" is not an
    # answer to "can this order ship". Checkout resolves the storefront's
    # fulfillment branch (Company.default_inventory_branch) once, stamps it here,
    # and every later step — stock validation, the webhook's sale exits, the
    # Kardex — reads it from the order instead of re-deciding. Re-deriving it
    # later would let a configuration change reroute stock for orders that were
    # already priced and paid against a different branch.
    #
    # Nullable because historical orders predate branches; migration 0025
    # backfills them to the same branch their stock was migrated to. New orders
    # always carry one — checkout refuses to create an order without it.
    #
    # INVARIANT: fulfillment_branch.company == order.company.
    fulfillment_branch = models.ForeignKey(
        'store.Branch', null=True, blank=True, on_delete=models.PROTECT,
        related_name='fulfilled_orders',
    )
    # Phase 3 — WHO THE SELLER WAS, AT THE TIME OF THE SALE.
    #
    # Every document about this order — the confirmation email, the receipt PDF,
    # the internal sales note — carries the company's legal identity. Rendering
    # those from the CURRENT settings means a business that moves premises, is
    # renamed or re-registers silently rewrites what a receipt from six months
    # ago says it was. That is not a cosmetic problem: a customer holding a
    # printed document would find it no longer matches the one the system
    # reprints.
    #
    # So the identity is frozen here when the order is created, and historical
    # documents read it from the order. The live settings drive the storefront
    # and everything else; this drives the paperwork.
    #
    # Contains ONLY the commercial identity that appears on documents. No
    # secrets, no configuration, no internal notification address — see
    # company_settings.build_identity_snapshot().
    #
    # Empty dict for orders that predate the field and could not be backfilled;
    # `order_identity()` then falls back to the live company, which is the best
    # answer available and is documented as such.
    company_snapshot = models.JSONField(default=dict, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)

    # PHASE 4 — the CRM record this sale belongs to.
    #
    # NULLABLE, and a null is a real answer rather than a gap to be filled later:
    # a legacy order whose buyer cannot be identified with certainty is left
    # unlinked on purpose. Attaching it to the wrong client would put one
    # person's purchase history in another person's file, which is the failure
    # this whole model is arranged to avoid.
    #
    # PROTECT because a client who has bought something is not deletable. The
    # supported way to retire a customer is `is_active = False`; the database
    # refuses the other one. Note this deliberately does NOT replace the
    # `customer_*` snapshot fields below — see the comment there.
    customer = models.ForeignKey(
        'store.Customer', on_delete=models.PROTECT,
        null=True, blank=True, related_name='orders',
    )
    # --- Commercial Phase C1 -------------------------------------------
    #
    # ONE sales core, two channels. The alternative — a separate PosSale model —
    # would have meant every report, every stock movement, every internal
    # document and every customer history had to be computed twice and then
    # reconciled. A shop that sells the same article over the counter and online
    # has made one sale either way.
    sales_channel = models.CharField(
        max_length=16, choices=SalesChannel.choices,
        default=SalesChannel.ONLINE, db_index=True,
    )
    payment_method = models.CharField(
        max_length=16, choices=PaymentMethod.choices,
        default=PaymentMethod.ONLINE, db_index=True,
    )
    # Who rang it up. Null for every online order and for history — nobody sold
    # those. NEVER consulted for permissions: recording who did something is not
    # the same as deciding who may.
    sold_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='pos_sales',
    )
    # POS IDEMPOTENCY — the reason a double click cannot charge twice.
    #
    # The key is minted by the browser before the request leaves, so a retry
    # after a timeout carries the SAME key as the attempt whose answer was lost.
    # The fingerprint is what makes the key trustworthy: it pins what the key
    # was used for, so a key reused with different contents is refused instead
    # of silently returning somebody else's sale.
    pos_idempotency_key = models.CharField(max_length=64, blank=True, default='')
    pos_request_fingerprint = models.CharField(max_length=64, blank=True, default='')
    # SALES-QUOTE-01 — the commercial quote this sale was converted from. NULL for every other sale, and
    # `db_default` NULL so the release before this column keeps inserting orders while it migrates. The
    # quote is evidence of what was OFFERED; this sale is what was charged. SET_NULL: a sale never depends
    # on its quote to exist.
    source_quote = models.ForeignKey(
        'SalesQuote', on_delete=models.SET_NULL, null=True, blank=True, db_default=None,
        related_name='orders',
    )

    # --- Commercial Phase C1.2: the enriched sale -------------------------
    #
    # WHO GETS CREDITED, frozen as text. `sold_by` can become NULL if the
    # account is ever removed, and a commission ledger that forgets whose it
    # was is not a ledger. Never consulted for permissions — a name is not an
    # authority.
    seller_name_snapshot = models.CharField(max_length=150, blank=True, default='')

    # WHERE THE DISCOUNT CAME FROM. `discount_amount` already records how much
    # money came off; this records why, which is what an auditor asks second.
    discount_source = models.CharField(
        max_length=10, choices=DiscountSource.choices,
        default=DiscountSource.NONE, db_index=True,
    )
    discount_reason = models.CharField(max_length=200, blank=True, default='')
    # Who authorised a MANUAL discount. Coupons need nobody: the company
    # configured the promotion in advance, so applying one is not a decision.
    discount_authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='authorized_discounts',
    )

    # CASH. Null for card, transfer and online — those have no change to give,
    # and inventing a zero would make "paid exactly" indistinguishable from
    # "not cash".
    amount_received = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    change_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    # An operation number, an authorisation code, a bank reference. Short text
    # a human typed off a terminal — never a credential.
    payment_reference = models.CharField(max_length=100, blank=True, default='')

    # NAMED FIELDS, not a JSON catch-all. A free-form blob becomes the place
    # everything lands and nothing can be validated, reported on, or removed.
    external_reference = models.CharField(max_length=100, blank=True, default='')
    # About THIS sale, not about the customer — `Customer.notes` is the
    # standing file on a person and outlives every order. Internal control
    # only; no public surface returns it.
    sale_notes = models.TextField(max_length=1000, blank=True, default='')

    # SNAPSHOT OF THE BUYER, frozen at the sale. NOT redundant with `customer`
    # above, and not to be re-derived from it: when a client changes their phone
    # number or moves, last year's order must keep saying what it said when it
    # was issued. `customer` is who they are now; these are who they were then.
    customer_name = models.CharField(max_length=255, blank=True)
    customer_email = models.EmailField(blank=True)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    # --- C2.1 — DESGLOSE TRIBUTARIO CONGELADO -----------------------------
    #
    # En COLUMNAS y no dentro de `company_snapshot`, porque estos importes se
    # suman, se filtran y se comparan: un JSON obliga a leerlo entero en Python
    # para responder «cuánto tributo se recaudó este mes».
    #
    # CONGELADOS, y no es una precaución teórica. La Ley N.º 32387 reparte el
    # 18 % entre IGV e IPM de forma distinta cada año hasta 2029. Un documento
    # emitido hoy tiene que seguir diciendo lo que dijo cuando ese reparto
    # cambie, así que la venta guarda su copia y ninguna lectura la recalcula.
    #
    # `total` NO se toca: sigue siendo lo que se cobra. El desglose lo separa
    # hacia atrás, porque los precios del catálogo ya incluyen el impuesto.
    currency = models.CharField(max_length=3, blank=True, default='PEN')
    #: Suma de las líneas ANTES del descuento. Se guarda en vez de derivarse de
    #: `total + discount_amount` porque el descuento se redondea, y reconstruir
    #: el bruto a partir del neto puede devolver un céntimo distinto del que se
    #: enseñó en pantalla.
    subtotal_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    #: Valor de venta: el total sin el tributo.
    taxable_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    tax_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    #: La tasa TOTAL aplicada, no su reparto interno. Cuatro decimales para
    #: admitir tasas que no sean céntimos redondos.
    tax_rate = models.DecimalField(
        max_digits=6, decimal_places=4, null=True, blank=True,
    )
    #: Gravado, exonerado o inafecto. Existe para no dar por sentado
    #: eternamente que todo tributa.
    tax_treatment = models.CharField(
        max_length=16, blank=True, default='taxed',
    )
    coupon_code = models.CharField(max_length=50, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid = models.BooleanField(default=False)

    # Phase 1: secure checkout tracking
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
        db_index=True,
    )
    fulfillment_status = models.CharField(
        max_length=30,
        choices=FulfillmentStatus.choices,
        default=FulfillmentStatus.PENDING,
        db_index=True,
    )
    # NO GATEWAY IDENTIFIER LIVES HERE. It used to: one session id and one
    # payment-intent id, both named after the provider, both single-valued. A
    # single field cannot hold three attempts, so a buyer whose first card was
    # declined overwrote the record of that decline with the record of the
    # retry. Attempts are rows now — see PaymentTransaction.
    paid_at = models.DateTimeField(null=True, blank=True)
    cart_session_key = models.CharField(max_length=100, blank=True)
    payment_error = models.TextField(blank=True)

    # Phase 4.1: transactional email idempotency flags
    confirmation_email_sent_at = models.DateTimeField(null=True, blank=True)
    internal_notification_sent_at = models.DateTimeField(null=True, blank=True)
    email_send_error = models.TextField(blank=True)

    # Phase 4.0: commercial checkout fields
    customer_phone = models.CharField(max_length=30, blank=True)
    document_type = models.CharField(
        max_length=10,
        choices=DocumentType.choices,
        blank=True,
    )
    document_number = models.CharField(max_length=20, blank=True)
    delivery_method = models.CharField(
        max_length=25,
        choices=DeliveryMethod.choices,
        blank=True,
        db_index=True,
    )
    address_line = models.CharField(max_length=300, blank=True)
    city = models.CharField(max_length=100, blank=True)
    district = models.CharField(max_length=100, blank=True)
    reference = models.CharField(max_length=250, blank=True)
    notes = models.TextField(max_length=500, blank=True)
    receipt_type = models.CharField(
        max_length=10,
        choices=ReceiptType.choices,
        blank=True,
    )
    accepted_terms = models.BooleanField(default=False)
    accepted_warranty_policy = models.BooleanField(default=False)

    # --- M5: durable checkout idempotency (native clients) -------------------
    #
    # WHY THIS IS A COLUMN AND NOT A CACHE.
    #
    # A double tap, a retried request or a timeout must not create two orders
    # and two payment sessions. A disabled button improves the odds and
    # guarantees nothing: the second request may already be in flight, and a
    # cache that can be evicted or that lives in one process is not a guarantee
    # either. The only thing that holds under concurrency is a uniqueness
    # constraint the database enforces.
    #
    # NULL for every browser order, and that is deliberate rather than a gap:
    # the web checkout has no client request key and is not being changed to
    # acquire one. The partial constraint below therefore only binds rows that
    # actually carry a key.
    idempotency_key = models.CharField(max_length=100, blank=True, null=True, db_index=True)

    # SHA-256 of the canonical request payload, so a replay of the same key with
    # DIFFERENT contents can be refused (409) instead of silently answering with
    # the first order. Returning the earlier order there would tell a client its
    # new basket was accepted when it was not.
    #
    # A hash, not the payload: nothing about the buyer is stored twice.
    idempotency_fingerprint = models.CharField(max_length=64, blank=True)

    class Meta:
        # Every admin list, dashboard KPI and report starts by narrowing to one
        # company and then filters by date or status — these match that shape.
        indexes = [
            models.Index(fields=['company', '-created_at']),
            models.Index(fields=['company', 'paid_at']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'fulfillment_status']),
            # C1: analytics slice by channel, and the POS history by seller.
            models.Index(fields=['company', 'sales_channel', 'paid_at']),
            models.Index(fields=['company', 'sold_by', 'paid_at']),
        ]
        # TWO idempotency guarantees, deliberately NOT unified.
        #
        # They look alike and they are not. The POS key is typed by a till
        # operator's browser and is unique per COMPANY, because a shop floor has
        # one sequence of sales no matter who rings them up. The checkout key
        # comes from a native client and is unique per company AND USER, because
        # two customers picking the same client-generated key must not collide —
        # scoping that one to the company alone would make one customer's
        # checkout fail on a stranger's.
        #
        # Merging them into one "generic idempotency" column would have to pick
        # one of those two scopes and would be wrong for the other surface.
        constraints = [
            # ONE sale per idempotency key per company.
            #
            # Conditional on the key being present, because the column is blank
            # for every online order and for all history — and in SQL a plain
            # unique over a column that is usually '' would make the second
            # online order collide with the first.
            models.UniqueConstraint(
                fields=['company', 'pos_idempotency_key'],
                condition=~models.Q(pos_idempotency_key=''),
                name='unique_pos_idempotency_key_per_company',
            ),
            # Scoped to company AND user, not to the key alone: two customers
            # may generate the same client key, and a global constraint would
            # make one of them fail on the other's checkout.
            models.UniqueConstraint(
                fields=['company', 'user', 'idempotency_key'],
                condition=models.Q(idempotency_key__isnull=False),
                name='unique_checkout_idempotency_per_customer',
            ),
        ]

    def __str__(self):
        owner = self.customer_name or self.user or "Anon"
        return f"Order #{self.id} [{self.status}] - {owner}"


class OrderItem(models.Model):
    """
    A line of an order.

    INVARIANT: `item.product.company == item.order.company`. Without it a tenant
    could attach another tenant's product to its own order and drag it through
    checkout, the gateway, the notification and stock.

    Enforced in `clean()` (covering every ORM object write) AND, critically, in
    `assert_items_match_order()` for bulk paths — `bulk_create()` does NOT call
    `clean()`, so a set-level check has to exist for code that uses it.
    """

    order = models.ForeignKey(Order, related_name='items', on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField(default=1)
    price = models.DecimalField(max_digits=10, decimal_places=2)

    # --- DEVICE-COMMERCE-01 · DC1: the sale line's snapshots -------------
    #
    # Written ONCE, when the line's exit leaves the shelf (web payment
    # confirmation or POS sale), by `margin_services`, and never again: a
    # change of catalogue cost, price or branch average does not touch them.
    # Lines from before DC1 stay NULL / 'unknown' («costo pendiente»).
    COST_AVERAGE = 'average'
    COST_UNIT = 'unit'
    COST_REFERENCE = 'reference'
    COST_UNKNOWN = 'unknown'
    # DC3 — a line sold on order: the cost agreed with the supplier, frozen.
    COST_SUPPLIER_OFFER = 'supplier_offer'
    COST_SOURCE_CHOICES = [
        (COST_AVERAGE, 'Costo promedio de la sucursal'),
        (COST_UNIT, 'Costo específico del equipo'),
        (COST_REFERENCE, 'Costo de referencia del catálogo'),
        (COST_SUPPLIER_OFFER, 'Costo pactado con el proveedor'),
        (COST_UNKNOWN, 'Costo pendiente'),
    ]
    SNAPSHOT_SOURCES = frozenset([COST_AVERAGE, COST_UNIT, COST_REFERENCE])
    #: Cost of ONE unit of this line. For several devices, the mean of their
    #: specific costs.
    unit_cost = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    # `db_default`: the previous release keeps inserting lines while this
    # migrates, and every line it writes is honestly «costo pendiente».
    cost_source = models.CharField(
        max_length=16, choices=COST_SOURCE_CHOICES, default=COST_UNKNOWN, db_default=COST_UNKNOWN,
    )
    #: Unit price without IGV, before the order discount.
    unit_price_net = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    #: This line's share of the order discount, without IGV.
    discount_net = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    #: This line's share of `Order.taxable_amount`; the lines add up to it exactly.
    net_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    # DC2 — THE DEVICE THIS LINE SOLD, for a product the web sells by unit.
    # Such a line is ONE device at ITS price (a used phone is priced on its
    # own), so two devices of one variant are two lines. Every other line has
    # no unit and stays one per product.
    stock_unit = models.ForeignKey(
        'store.StockUnit', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
    )

    # --- DC3: where the goods of this line come from, frozen at checkout ----
    #
    # `own`: the shelf (what every line was before). `supplier`: sold «bajo
    # pedido» against `supplier_offer`, with its lead time and its agreed cost
    # (`unit_cost`, `cost_source='supplier_offer'`). Such a line writes NO stock
    # movement when paid: the payment commits the offer (`supply_status`
    # 'pending'), or — offer expired or run out — records the money and asks a
    # person (`to_confirm`). Receiving the goods writes the entry and the sale
    # exit together (`received`); a supply that cannot happen is `failed` and
    # goes to the refund flow. `db_default`s: the previous release keeps
    # inserting lines while this migrates.
    SUPPLY_OWN = 'own'
    SUPPLY_SUPPLIER = 'supplier'
    SUPPLY_ORIGIN_CHOICES = [(SUPPLY_OWN, 'Stock propio'), (SUPPLY_SUPPLIER, 'Bajo pedido a proveedor')]
    SUPPLY_PENDING = 'pending'
    SUPPLY_TO_CONFIRM = 'to_confirm'
    SUPPLY_RECEIVED = 'received'
    SUPPLY_FAILED = 'failed'
    SUPPLY_STATUS_CHOICES = [
        ('', '—'),
        (SUPPLY_PENDING, 'Pedido al proveedor'),
        (SUPPLY_TO_CONFIRM, 'Abastecimiento por confirmar'),
        (SUPPLY_RECEIVED, 'Recibido del proveedor'),
        (SUPPLY_FAILED, 'No se pudo abastecer'),
    ]
    supply_origin = models.CharField(
        max_length=10, choices=SUPPLY_ORIGIN_CHOICES, default=SUPPLY_OWN, db_default=SUPPLY_OWN,
    )
    supplier_offer = models.ForeignKey(
        'store.SupplierOffer', null=True, blank=True, on_delete=models.PROTECT, related_name='order_lines',
    )
    lead_time_days = models.PositiveSmallIntegerField(null=True, blank=True)
    supply_status = models.CharField(
        max_length=12, choices=SUPPLY_STATUS_CHOICES, blank=True, default='', db_default='',
    )
    supply_note = models.CharField(max_length=300, blank=True, default='', db_default='')
    # Owner's decision of 2026-10-15 — own stock first, never switched
    # silently. True when the line went to the supplier although the shelf
    # covered it, by an explicit choice: the till's (with `sales.orders.manage`
    # and `supply_choice_reason`) or the buyer's on a web that allows it.
    supply_chosen_over_stock = models.BooleanField(default=False, db_default=False)
    supply_choice_reason = models.CharField(max_length=200, blank=True, default='', db_default='')

    # SUPPLIER-MARGIN (owner's decision D2) — the REAL unit cost the goods of
    # an on-order line entered at, frozen next to (never instead of) the
    # agreed `unit_cost` of the sale. The REALISED margin reads it; the
    # estimated one keeps reading `unit_cost`. NULL = «costo real pendiente»:
    # not received, received before this snapshot existed (never backfilled),
    # or received by somebody without costs.view (`received_cost_source`
    # 'agreed': it entered the Kardex at the agreed cost, nobody said the real
    # one) until somebody with costs.view records it
    # (`supply_services.record_real_cost`). 'real': stated or confirmed by
    # somebody with costs.view, at reception or afterwards.
    RECEIVED_COST_REAL = 'real'
    RECEIVED_COST_AGREED = 'agreed'
    RECEIVED_COST_SOURCE_CHOICES = [
        ('', '—'),
        (RECEIVED_COST_REAL, 'Costo real registrado'),
        (RECEIVED_COST_AGREED, 'Recibido al costo pactado, costo real pendiente'),
    ]
    received_unit_cost = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    received_cost_source = models.CharField(
        max_length=8, choices=RECEIVED_COST_SOURCE_CHOICES, blank=True, default='', db_default='',
    )
    # When the goods arrived, and when their real cost was recorded (the same
    # instant when it was said at reception). Who: the actor of the audit lines
    # `order_supply_received` / `order_supply_real_cost_recorded` (no column:
    # an FK would build an index on this table while it migrates).
    received_at = models.DateTimeField(null=True, blank=True)
    received_cost_at = models.DateTimeField(null=True, blank=True)

    # ORDERITEM-SNAPSHOT-01 — WHAT THIS LINE SOLD, frozen when the line is
    # written (`order_line_snapshot.fields_for_lines`, every creation path) and
    # never again: a product renamed or repriced later does not rewrite a paper
    # of this sale. Lines from before stay '' / NULL and their papers keep
    # reading the live product (no backfill). `db_default` / NULL: the previous
    # release keeps inserting lines while this migrates.
    #: The product's name as the paper prints it.
    description_snapshot = models.TextField(blank=True, default='', db_default='')
    #: The variant by role: model, capacity, color, sim, region, other, condition(_label), grade.
    #: `{}` for a product that is no variant; NULL = not frozen.
    variant_snapshot = models.JSONField(null=True, blank=True)
    #: The catalogue price at the moment of sale (the device's own for a used one); NULL = none.
    list_price_snapshot = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    # --- POS-CUSTOM-01 (docs/adr-pos-custom-lines.md): a line typed at the till --------------------------------
    #
    # `catalog`: every line there was before. A custom line points at its company's SYSTEM product of its kind
    # (`Product.system_role`) and sold what its OWN columns say: `description_snapshot` (typed), `price` (typed,
    # with IGV), `quantity`, `unit_code` (SUNAT catalogue N.º 03). It is NEVER stock: no movement, no device, no
    # supplier, no restock (`catalog_lines`), and a physical good is never delivered by the sale itself.
    # `db_default`s: the previous release keeps inserting lines while this migrates.
    LINE_CATALOG = 'catalog'
    LINE_CUSTOM_GOOD = 'custom_good'
    LINE_CUSTOM_SERVICE = 'custom_service'
    LINE_KIND_CHOICES = [(LINE_CATALOG, 'Producto del catálogo'), (LINE_CUSTOM_GOOD, 'Producto personalizado'),
                         (LINE_CUSTOM_SERVICE, 'Servicio personalizado')]
    CUSTOM_KINDS = frozenset([LINE_CUSTOM_GOOD, LINE_CUSTOM_SERVICE])
    CUSTOM_TO_DELIVER = 'to_deliver'
    CUSTOM_ON_ORDER = 'on_order'
    CUSTOM_AVAILABILITY_CHOICES = [('', '—'), (CUSTOM_TO_DELIVER, 'En tienda, entrega por registrar'),
                                   (CUSTOM_ON_ORDER, 'Bajo pedido')]
    line_kind = models.CharField(
        max_length=16, choices=LINE_KIND_CHOICES, default=LINE_CATALOG, db_default=LINE_CATALOG,
    )
    #: SUNAT catalogue N.º 03. '' on a catalogue line: the receipt keeps declaring it `NIU`.
    unit_code = models.CharField(max_length=3, blank=True, default='', db_default='')
    custom_availability = models.CharField(
        max_length=10, choices=CUSTOM_AVAILABILITY_CHOICES, blank=True, default='', db_default='',
    )
    #: Internal: never printed on the receipt.
    custom_note = models.CharField(max_length=300, blank=True, default='', db_default='')
    #: The special order or purchase this line answers to. Internal too.
    custom_reference = models.CharField(max_length=100, blank=True, default='', db_default='')

    @property
    def on_order(self) -> bool:
        return self.supply_origin == self.SUPPLY_SUPPLIER

    @property
    def is_custom(self) -> bool:
        return self.line_kind != self.LINE_CATALOG

    class Meta:
        constraints = [
            # ONE LINE PER PRODUCT PER ORDER — Phase 0.3 / P0-E.
            #
            # Every writer already treats this as the rule. The POS merges
            # repeated ids before writing and says in its own words that merging
            # is required for correctness, not tidiness; the native checkout sums
            # repeated slugs; the browser checkout now merges too. None of them
            # has a reason to write the same article twice — the price on a line
            # is the product's price, so two lines of one product in one order
            # carry no information a single line with the summed quantity does
            # not.
            #
            # It is here because `record_sale_stock_movements` is keyed on
            # (order, product). That key is what stops a replayed notification
            # decrementing stock twice, and it is only sound while an order has
            # at most one line per product. This constraint is what keeps it
            # sound against a writer nobody has written yet.
            #
            # DC2: it holds for every line WITHOUT a device. A line of a
            # device is unique per device, carries exactly one, and the sale
            # exit of its product is still one per (order, product) — it names
            # all the devices of that product at once.
            # POS-CUSTOM-01: a catalogue line. Custom lines share their system product and carry no stock key.
            models.UniqueConstraint(
                fields=['order', 'product'],
                condition=models.Q(stock_unit__isnull=True, line_kind='catalog'),
                name='unique_order_line_per_product',
            ),
            # POS-CUSTOM-01: a custom line is never a device, never a supplier's, and a good says how it is handed.
            models.CheckConstraint(
                condition=(models.Q(line_kind='catalog')
                           | models.Q(stock_unit__isnull=True, supply_origin='own', supplier_offer__isnull=True)),
                name='custom_line_is_never_stock',
            ),
            models.CheckConstraint(
                condition=(models.Q(line_kind='catalog', custom_availability='')
                           | models.Q(line_kind='custom_service', custom_availability='')
                           | models.Q(line_kind='custom_good', custom_availability__in=['to_deliver', 'on_order'])),
                name='custom_line_availability_by_kind',
            ),
            models.UniqueConstraint(
                fields=['order', 'stock_unit'],
                condition=models.Q(stock_unit__isnull=False),
                name='unique_order_line_per_unit',
            ),
            models.CheckConstraint(
                condition=models.Q(stock_unit__isnull=True) | models.Q(quantity=1),
                name='order_line_of_a_unit_is_one',
            ),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.product.name}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (self.order_id and self.product_id):
            return
        order_company = self.order.company_id
        if order_company is None:
            return  # pre-Phase-2C row being backfilled
        if self.product.company_id != order_company:
            raise ValidationError(
                {'product': 'El producto no pertenece a la empresa de este pedido.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


def assert_items_match_order(order, products):
    """
    Set-level guard for bulk paths — `bulk_create()` bypasses `clean()`.

    Raises ValidationError if any product belongs to a different company than the
    order. Call this BEFORE writing, not after.
    """
    from django.core.exceptions import ValidationError

    if order.company_id is None:
        return
    foreign = [p for p in products if p.company_id != order.company_id]
    if foreign:
        raise ValidationError(
            f'Los productos {[p.pk for p in foreign]} no pertenecen a la empresa '
            f'{order.company_id} del pedido {order.pk}.'
        )



class PaymentTransaction(models.Model):
    """
    ONE ATTEMPT to charge one order through a payment gateway.

    An attempt, not a payment. A buyer whose card is declined twice and accepted
    on the third try produced three of these; the order has one total and three
    rows, and the two declines are still readable afterwards. That is why this
    is a table and not a pair of columns on `Order`: a single
    `transaction_id` field cannot hold three values, so it holds the last one
    and quietly loses the history of everything that went wrong — which is
    precisely the history anyone investigating a disputed charge needs.

    It is also what makes a replayed notification safe. `UNIQUE(provider,
    transaction_id)` means the database, not a Python check, decides that a
    notification has already been seen. P0-E settled this argument once: a guard
    that reads before it writes is a guard two concurrent writers can both walk
    past.

    NO TENANT COLUMN, on purpose. The company is `order.company`, and adding a
    second copy here would create two answers to "whose payment is this" that a
    bug could put out of step — the same reasoning that kept `company` off
    `Review` in P0-D and off `CartItem` in P0-E.

    WHAT IS DELIBERATELY NOT STORED
    -------------------------------
    Not the raw provider payload. Not the billing block, not the shipping
    block, not the masked card, not the document number the gateway echoes
    back. Izipay returns all of it, and keeping it "for auditing" would build a
    second copy of the customer database inside the payments table, with a
    different retention story and no one asking for it. What is kept is what
    reconciliation actually needs: which attempt, for how much, in which
    currency, authorised or not, and the codes the provider will ask for.
    """

    class Status(models.TextChoices):
        # Created, handed to the gateway, no outcome yet.
        PENDING = 'pending', 'Pendiente'
        # The gateway authorised it AND every check against the order passed.
        AUTHORIZED = 'authorized', 'Autorizada'
        # The gateway declined it. A normal commercial outcome.
        REJECTED = 'rejected', 'Rechazada'
        # Correctly signed, but it disagreed with the order about money,
        # currency, order number or merchant. NOT a decline: a decline is the
        # gateway saying no, this is the gateway and the database saying
        # different things, and it needs a human rather than a retry.
        INTEGRITY_FAILED = 'integrity_failed', 'Falla de integridad'
        # Asked of the gateway once the form could no longer charge, and the
        # gateway held nothing: the buyer opened the form and never tried a
        # card. Not a decline — nobody said no — and nothing to wait for.
        ABANDONED = 'abandoned', 'Sin intento de pago'
        # The gateway took money for an order that was ALREADY paid by another
        # payment. Authorised there, and exactly what it must never be filed
        # as here: it is a second charge, and somebody has to give it back.
        DUPLICATE = 'duplicate', 'Cobro duplicado'

    order = models.ForeignKey(
        Order, on_delete=models.PROTECT, related_name='payment_transactions',
    )
    # The gateway that ran this attempt. Historical rows migrated from the
    # previous integration keep its name here — that is a fact about the past
    # and stays true; no code branches on it.
    provider = models.CharField(max_length=32, db_index=True)

    # What we told the gateway to call this attempt. Server-generated, never
    # accepted from a client, and the value a notification is resolved by.
    transaction_id = models.CharField(max_length=64)

    # The order number the gateway sees. UNIQUE and per-ATTEMPT, because Izipay
    # rejects a repeated one (response code P69) — so a retry needs a new one
    # and it cannot simply be `Order.id`.
    #
    # Nullable so that rows carried over from the previous provider, which never
    # had such a number, can say so instead of being given an invented one.
    order_number = models.CharField(
        max_length=64, unique=True, null=True, blank=True, default=None,
    )

    # WHAT WAS ASKED FOR, frozen at the moment the attempt was created. The
    # notification is compared against THIS as well as against the order, so a
    # total edited between the request and the answer cannot be made to match.
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)

    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True,
    )

    # As reported by the gateway. `payment_method` is the provider's own word
    # for how it was paid (card, wallet, QR…) and is stored rather than assumed:
    # this integration is not card-only, so hardcoding CARD would misfile every
    # other method.
    payment_method = models.CharField(max_length=32, blank=True)
    authorization_code = models.CharField(max_length=32, blank=True)
    reference_number = models.CharField(max_length=64, blank=True)
    provider_unique_id = models.CharField(max_length=64, blank=True)
    response_code = models.CharField(max_length=8, blank=True)

    # Whether the message that produced this outcome carried a signature that
    # verified. Recorded, not inferred: "we believed it" is an auditable fact.
    signature_verified = models.BooleanField(default=False)

    # Which side of the gateway this attempt was opened against: 'test' or
    # 'production'. A TEST payment is not money, and an order paid by one has to
    # be recognisable afterwards. Empty on rows older than this column.
    # `db_default` too: the release before this column keeps inserting attempts
    # while a deployment is half way.
    environment = models.CharField(max_length=12, blank=True, default='', db_default='')
    # …and into whose account: the shop (merchant) the credentials were of. An
    # answer about this attempt is only believed with those same two still
    # configured. Empty, like `environment`, on rows older than the column —
    # those are judged as they always were.
    shop = models.CharField(max_length=32, blank=True, default='', db_default='')

    # When the gateway was last ASKED about this attempt (PAY-RECONCILE). Whoever
    # has waited longest is asked first, so no attempt is starved by newer ones.
    gateway_checked_at = models.DateTimeField(null=True, blank=True)

    # Free text for an operator, e.g. which check failed. Never the payload.
    failure_reason = models.CharField(max_length=200, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # THE IDEMPOTENCY PRIMITIVE. Two notifications for one attempt race;
            # the loser gets an IntegrityError instead of a second confirmation.
            models.UniqueConstraint(
                fields=['provider', 'transaction_id'],
                name='unique_payment_transaction_per_provider',
            ),
        ]
        indexes = [
            models.Index(fields=['order', 'created_at']),
        ]
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.provider}:{self.transaction_id} ({self.status})'


class CartItem(models.Model):
    session_key = models.CharField(max_length=100, db_index=True)
    # VARIANT-SAFE-01: PROTECT — a customer's cart is not the catalogue's to empty (`variant_lifecycle` blocker).
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField(default=1)
    added_at = models.DateTimeField(auto_now_add=True)
    # DC3 — the buyer took this line «bajo pedido» on purpose (the add said so).
    # A line is all shelf or all on order, never both.
    SUPPLY_OWN = 'own'
    SUPPLY_SUPPLIER = 'supplier'
    supply_origin = models.CharField(
        max_length=10, choices=[(SUPPLY_OWN, 'Stock propio'), (SUPPLY_SUPPLIER, 'Bajo pedido')],
        default=SUPPLY_OWN, db_default=SUPPLY_OWN,
    )

    class Meta:
        constraints = [
            # ONE ROW PER BASKET LINE — Phase 0.3 / P0-E.
            #
            # The add endpoint reads then writes: it looks for an existing row
            # and creates one if it finds none. Two requests arriving together
            # both find none, and the basket ends up holding the same article
            # twice. From there the damage compounds: the browser checkout turned
            # each row into its own line, stock was checked per line rather than
            # per product, and `record_sale_stock_movements` — idempotent per
            # (order, product) so a replayed webhook is safe — wrote the exit for
            # the first line and skipped the second. Six charged, three shipped
            # out of the books.
            #
            # The application handles the race; this is what holds when it does
            # not. A future writer that forgets cannot corrupt the basket.
            #
            # NOT scoped by company: the tenant arrives through
            # `product.company`, and a second copy of it here would be a second
            # source of truth able to disagree with the first.
            models.UniqueConstraint(
                fields=['session_key', 'product'],
                name='unique_cart_line_per_session',
            ),
        ]

    def __str__(self):
        return f"CartItem {self.product.name} ({self.quantity})"


class Review(models.Model):
    # VARIANT-SAFE-01: PROTECT — what a customer wrote is history (`variant_lifecycle` blocker).
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='reviews')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    author_name = models.CharField(max_length=100, blank=True)
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Review {self.rating}★ — {self.product.name}"


class UserProfile(models.Model):
    ROLE_CUSTOMER = 'customer'
    ROLE_SALES = 'sales'
    ROLE_INVENTORY = 'inventory'
    ROLE_TECHNICIAN = 'technician'
    ROLE_ADMIN = 'admin'
    ROLE_SUPERADMIN = 'superadmin'

    ROLE_CHOICES = [
        (ROLE_CUSTOMER, 'Cliente'),
        (ROLE_SALES, 'Vendedor'),
        (ROLE_INVENTORY, 'Inventario'),
        (ROLE_TECHNICIAN, 'Técnico'),
        (ROLE_ADMIN, 'Administrador'),
        (ROLE_SUPERADMIN, 'Superadministrador'),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default=ROLE_CUSTOMER, db_index=True)

    #: Instante desde el cual SÓLO valen credenciales emitidas después.
    #:
    #: H4.1.2B (AUTH-REVOCATION-01). Cambiar la contraseña invalidaba el refresh
    #: y borraba las cookies, pero el access token que el cliente ya tenía seguía
    #: abriendo la API hasta media hora. Un cambio de contraseña tiene que cerrar
    #: TODAS las sesiones, así que se sella aquí y las dos clases de
    #: autenticación lo comparan con el `iat` que SimpleJWT ya emite.
    #:
    #: Nulo significa que nunca se revocó nada para esta cuenta.
    tokens_valid_after = models.DateTimeField(null=True, blank=True)

    #: When somebody PROVED they read this account's mailbox (CLIENT-SEC-01).
    #:
    #: Not `User.is_active`: that only says the account may sign in, and it is
    #: true for every account while `REQUIRE_EMAIL_VERIFICATION` is off. This is
    #: written by the roads that prove the address — the link, the code, a
    #: recovery link that finishes an account, Google, a staff invitation — and
    #: by nothing else (`accounts.mark_email_verified`).
    #:
    #: Null means UNKNOWN, and unknown is not verified.
    email_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile({self.user.username}, {self.role})"


class RevokedAccessToken(models.Model):
    """
    Un access token concreto que ya no vale — H4.1.2B (AUTH-REVOCATION-01).

    POR QUÉ EXISTE. SimpleJWT sólo sabe revocar refresh tokens. El logout metía
    el refresh en la lista negra y borraba las cookies, y el access token que el
    cliente ya tenía seguía abriendo la API hasta 30 minutos. Reproducido antes
    de corregir: el MISMO Bearer respondía 200 después de cerrar sesión.

    POR QUÉ POR `jti` Y NO POR USUARIO. Cerrar sesión termina ESTA sesión, no
    todas las de la persona: quien cierra en el móvil no espera que se cierre la
    del mostrador. Lo global —cambiar o restablecer la contraseña— se marca en
    `UserProfile.tokens_valid_after`.

    POR QUÉ EN BASE DE DATOS Y NO EN CACHÉ. Este despliegue no configura
    `CACHES`, así que Django usa memoria local por proceso: una revocación ahí no
    existiría para el proceso de al lado ni sobreviviría a un reinicio, que es
    justo cuando más importa que siga existiendo.

    Las filas caducan solas: `expires_at` es el `exp` del propio token, y de un
    token vencido no queda nada que revocar.
    """

    jti = models.CharField(max_length=255, unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='revoked_access_tokens',
    )
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['expires_at'])]

    def __str__(self):
        return f"RevokedAccessToken({self.jti[:8]}…)"


class PosSaleKeyReservation(models.Model):
    """
    A counter-sale key spent on a cashier's «no se cobró» — AUTH-C (#184 review).

    After signing in again, a sale whose answer was lost can be resolved by the
    cashier deciding it was NOT charged. That decision RESERVES its key: a sale
    arriving later with it (the original request stuck for minutes, a retry)
    answers 409 and sells nothing. The sale path asks this table by its unique
    index; a sale and a decision for one key also take the same advisory lock
    (`pos_services.lock_sale_key`), so exactly one of them wins.

    The audit trail (`AdminAuditLog`, `pos_sale_reconciled_not_charged`) is
    still written, for the record; nothing reads it to decide.
    """

    DECISION_NOT_CHARGED = 'not_charged'
    DECISION_CHOICES = [(DECISION_NOT_CHARGED, 'No se cobró')]

    company = models.ForeignKey('Company', on_delete=models.CASCADE, related_name='pos_key_reservations')
    idempotency_key = models.CharField(max_length=64)
    decision = models.CharField(max_length=16, choices=DECISION_CHOICES, default=DECISION_NOT_CHARGED)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='pos_key_reservations',
    )
    decided_at = models.DateTimeField(db_default=Now())

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['company', 'idempotency_key'], name='unique_pos_key_reservation'),
        ]

    def __str__(self):
        return f'PosSaleKeyReservation({self.company_id}, {self.idempotency_key[:8]}…)'


class AuthSession(models.Model):
    """
    One signed-in browser — AUTH-B (SESSION-IDLE-01, `docs/adr-auth-sessions.md`).

    WHY IT EXISTS. A web session had no idle limit at all: a background poll got
    a 401, the browser renewed, and each renewal pushed the refresh token another
    seven days ahead. A tab left open kept its session forever.

    `sid` names the session, not a credential. It travels as a claim in the
    refresh token and SimpleJWT copies it into every access token and keeps it
    through every rotation: renewing is not a new session. Every request on the
    cookie channel reads this row (`auth_sessions`), and the row — not the token,
    not the browser — says whether the session is still alive.

    THE ONLY CLOCK IS THE DATABASE'S. `last_activity_at` moves only on real
    activity (`auth_sessions.touch`), never on a renewal, and every comparison
    is made against `Now()` in SQL.

    The native app (V1 Bearer) creates no rows: its contract is unchanged.
    """

    CHANNEL_WEB = 'web'
    CHANNEL_CHOICES = [(CHANNEL_WEB, 'Web')]

    KIND_CUSTOMER = 'customer'
    KIND_STAFF = 'staff'
    KIND_CHOICES = [(KIND_CUSTOMER, 'Cliente'), (KIND_STAFF, 'Personal')]

    METHOD_PASSWORD = 'password'
    METHOD_GOOGLE = 'google'
    METHOD_CHOICES = [(METHOD_PASSWORD, 'Contraseña'), (METHOD_GOOGLE, 'Google')]

    END_LOGOUT = 'logout'
    END_IDLE = 'idle'
    END_ABSOLUTE = 'absolute'
    END_PASSWORD = 'password'
    END_DEACTIVATED = 'deactivated'
    END_CHOICES = [
        (END_LOGOUT, 'Cerró sesión'),
        (END_IDLE, 'Inactividad'),
        (END_ABSOLUTE, 'Tope absoluto'),
        (END_PASSWORD, 'Contraseña cambiada o restablecida'),
        (END_DEACTIVATED, 'Cuenta desactivada'),
    ]

    sid = models.UUIDField(unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='auth_sessions',
    )
    channel = models.CharField(max_length=8, choices=CHANNEL_CHOICES, default=CHANNEL_WEB)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=KIND_CUSTOMER)
    login_method = models.CharField(max_length=16, choices=METHOD_CHOICES)
    #: Both written by the database (`Now()`), never by a process's clock.
    created_at = models.DateTimeField(db_default=Now())
    last_activity_at = models.DateTimeField(db_default=Now())
    #: Never lengthened: tightened to the staff cap at most (`auth_sessions.harden`).
    absolute_expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=16, choices=END_CHOICES, blank=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'ended_at'], name='store_authsession_user_ended')]

    def __str__(self):
        return f'AuthSession({self.user_id}, {str(self.sid)[:8]}…)'


class AdminAuditLog(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_actions',
    )
    action = models.CharField(max_length=100)
    target_type = models.CharField(max_length=50)
    target_id = models.CharField(max_length=50, blank=True)
    metadata = models.JSONField(default=dict)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    # SaaS Phase 1 — nullable on purpose: historical logs predate multi-tenancy
    # and must not be rewritten. Populated going forward for company-scoped actions.
    company = models.ForeignKey(
        'store.Company', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='audit_logs',
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"AuditLog[{self.action}] by={self.actor_id} on {self.target_type}:{self.target_id}"

    @classmethod
    def log(cls, actor, action, target_type, target_id='', metadata=None, request=None,
            company=None):
        # P0-B — the IP comes from the single trust policy, not from a header.
        #
        # This used to read `xff.split(',')[0]`: the LEFTMOST entry of
        # X-Forwarded-For, which is the position furthest from us and entirely
        # under the caller's control. Anyone could therefore choose which IP
        # address their own administrative actions were filed under — and an
        # audit log that records an address the subject picked is worse than one
        # that records nothing, because somebody will later believe it.
        from .client_ip import get_client_ip

        ip = None
        ua = ''
        if request:
            ip = get_client_ip(request)
            ua = request.META.get('HTTP_USER_AGENT', '')[:500]
        return cls.objects.create(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            metadata=metadata or {},
            ip_address=ip or None,
            user_agent=ua,
            company=company,
        )


def make_raw_token() -> str:
    """
    Un token de un solo uso, con entropía suficiente para no adivinarse.

    48 bytes en base64 seguro para URL: unos 64 caracteres. Vive aquí y no
    duplicado en cada sitio que lo necesita para que exista UNA sola respuesta a
    «cuánta entropía tienen nuestros tokens».
    """
    return secrets.token_urlsafe(48)


def hash_token(raw: str) -> str:
    """
    Lo ÚNICO que se guarda de un token.

    Nunca el token en claro: quien comprometa la base de datos no debe poder
    verificar correos, restablecer contraseñas ni aceptar invitaciones sin
    acceso también al buzón de la persona.
    """
    return hashlib.sha256(raw.encode()).hexdigest()


class AccountToken(models.Model):
    """
    Single-use, time-limited token for account actions (email verification, password reset).

    Only the SHA-256 hash of the raw token is stored. The raw token is sent by email
    and never persisted, so a DB compromise cannot be used to verify emails or reset
    passwords without access to the user's inbox.
    """
    PURPOSE_EMAIL_VERIFICATION = 'email_verification'
    PURPOSE_PASSWORD_RESET = 'password_reset'
    # The code a SIGNED-IN account asks for to prove its own mailbox
    # (CLIENT-SEC-01). Its own purpose on purpose: a verification token says
    # «registered and never confirmed» (`accounts.is_unverified`), and that is
    # not what an account that already signs in is.
    PURPOSE_OWN_EMAIL_PROOF = 'own_email_proof'
    PURPOSE_CHOICES = [
        (PURPOSE_EMAIL_VERIFICATION, 'Email Verification'),
        (PURPOSE_PASSWORD_RESET, 'Password Reset'),
        (PURPOSE_OWN_EMAIL_PROOF, 'Own E-mail Proof'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='account_tokens',
    )
    token_hash = models.CharField(max_length=64, db_index=True)
    purpose = models.CharField(max_length=32, choices=PURPOSE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    # The 6-digit code a verification e-mail carries beside its link (see
    # `store.verification_codes`, the only writer). A keyed hash, never the
    # code; '' when the row has none or its code was replaced by a newer one.
    #
    # `db_default` as well as `default`: the release BEFORE this column exists
    # keeps inserting rows while a deployment migrates, and after a rollback.
    # Without a default in the database those inserts fail on NOT NULL.
    code_hash = models.CharField(max_length=64, blank=True, default='', db_default='')
    code_expires_at = models.DateTimeField(null=True, blank=True)
    code_attempts = models.PositiveSmallIntegerField(default=0, db_default=0)

    class Meta:
        indexes = [
            models.Index(fields=['token_hash', 'purpose']),
            models.Index(fields=['user', 'purpose']),
        ]

    def __str__(self):
        return f"AccountToken [{self.purpose}] user={self.user_id} used={self.used_at is not None}"

    @classmethod
    def make(cls, user, purpose, ttl_hours):
        """Generate a raw token, store its hash, and return (raw_token, AccountToken)."""
        raw = make_raw_token()
        token_hash = hash_token(raw)
        obj = cls.objects.create(
            user=user,
            token_hash=token_hash,
            purpose=purpose,
            expires_at=timezone.now() + timedelta(hours=ttl_hours),
        )
        return raw, obj

    @classmethod
    def consume(cls, raw_token, purpose):
        """
        Look up the token by hash, validate it, mark it used, and return the instance.
        Raises ValueError with a safe message on any failure.
        """
        token_hash = hash_token(raw_token)
        try:
            obj = cls.objects.select_related('user').get(
                token_hash=token_hash,
                purpose=purpose,
            )
        except cls.DoesNotExist:
            raise ValueError('Token inválido.')

        now = timezone.now()
        if obj.expires_at < now:
            raise ValueError('El token ha expirado.')
        if obj.used_at is not None:
            raise ValueError('Este token ya fue utilizado.')

        # SEC-AUTH-01. Spent by ONE conditional write, not read-then-save: two
        # requests presenting the same link at once both pass the checks above,
        # and only the one whose write still finds the row unused gets through.
        spent = cls.objects.filter(
            pk=obj.pk, used_at__isnull=True, expires_at__gt=now,
        ).update(used_at=now)
        if spent != 1:
            raise ValueError('Este token ya fue utilizado.')
        obj.used_at = now
        return obj


# ---------------------------------------------------------------------------
# Phase 6.0 — Inventory (Kardex) and internal sales notes
# ---------------------------------------------------------------------------

class StockMovement(models.Model):
    """
    Immutable Kardex line. Every change to BranchStock.quantity must produce one.

    Rules enforced by store.inventory_services (never write this model directly):
      - quantity is always POSITIVE; movement_type decides the sign.
      - stock_before / stock_after are snapshots taken under select_for_update().
      - stock_after is never negative.
      - manual movements require an actor and a reason.
      - sale movements require an order and are idempotent per (order, product).

    PHASE 2D — stock_before / stock_after CHANGED MEANING.
    They are the stock OF THIS BRANCH before and after the movement, not a
    company-wide total. A company with 3 branches now has 3 independent running
    balances for the same product, which is the only reading that makes a Kardex
    auditable: a branch's balance must be reconstructible from its own lines.

    Rows migrated from before Phase 2D belong to the branch chosen by migration
    0025 (see its docstring), and their snapshots are the pre-2D company totals —
    correct, because at that time the company had exactly one stock location.
    """

    # --- Entries (add stock) ---
    INITIAL_STOCK = 'initial_stock'
    PURCHASE_ENTRY = 'purchase_entry'
    MANUAL_ENTRY = 'manual_entry'
    RETURN_ENTRY = 'return_entry'
    CORRECTION_POSITIVE = 'correction_positive'
    # M10 / BR-005C — the mirror of SERVICE_EXIT. A part that was booked out of
    # stock for a repair and then found not to be needed goes back the way it
    # came, as its own kind of entry. `return_entry` would have worked
    # mechanically and lost the origin: a Kardex line that says only
    # "devolución" cannot tell a customer return from a technician correcting a
    # mis-scanned part, and those are different conversations.
    SERVICE_RETURN = 'service_return'
    # ORDER-CANCEL-01 — a paid web order cancelled before its goods left: each
    # of its sale exits comes back as its own line, with the order on it. Not
    # `return_entry`, for the same reason as `service_return`: a customer
    # bringing something back and a sale that never happened are different
    # conversations, and the Kardex has to say which one this was.
    ORDER_CANCEL_RETURN = 'order_cancel_return'
    # POST-DELIVERY-RETURN (owner, 2026-10-19) — goods that LEFT with a paid
    # order come back from the customer (`order_returns.receive_return`), at the
    # cost their sale exit left with, with the order on the line. Not
    # `order_cancel_return` (those goods never left) nor `return_entry` (a
    # manual return that names no sale).
    CUSTOMER_RETURN = 'customer_return'
    # --- Exits (remove stock) ---
    MANUAL_EXIT = 'manual_exit'
    SALE_EXIT = 'sale_exit'
    CORRECTION_NEGATIVE = 'correction_negative'
    DAMAGED_EXIT = 'damaged_exit'
    SERVICE_EXIT = 'service_exit'
    # --- Phase 2D: inter-branch transfer, one line on each side ---
    TRANSFER_OUT = 'transfer_out'
    TRANSFER_IN = 'transfer_in'

    MOVEMENT_TYPE_CHOICES = [
        (INITIAL_STOCK, 'Stock inicial'),
        (PURCHASE_ENTRY, 'Entrada por compra'),
        (MANUAL_ENTRY, 'Entrada manual'),
        (RETURN_ENTRY, 'Entrada por devolución'),
        (CORRECTION_POSITIVE, 'Corrección positiva'),
        (SERVICE_RETURN, 'Entrada por reverso de servicio técnico'),
        (ORDER_CANCEL_RETURN, 'Devolución por pedido cancelado'),
        (CUSTOMER_RETURN, 'Devolución de cliente'),
        (TRANSFER_IN, 'Entrada por transferencia'),
        (MANUAL_EXIT, 'Salida manual'),
        (SALE_EXIT, 'Salida por venta'),
        (CORRECTION_NEGATIVE, 'Corrección negativa'),
        (DAMAGED_EXIT, 'Salida por daño / merma'),
        (SERVICE_EXIT, 'Salida por servicio técnico'),
        (TRANSFER_OUT, 'Salida por transferencia'),
    ]

    ENTRY_TYPES = frozenset([
        INITIAL_STOCK, PURCHASE_ENTRY, MANUAL_ENTRY, RETURN_ENTRY,
        CORRECTION_POSITIVE, SERVICE_RETURN, TRANSFER_IN, ORDER_CANCEL_RETURN, CUSTOMER_RETURN,
    ])
    EXIT_TYPES = frozenset([
        MANUAL_EXIT, SALE_EXIT, CORRECTION_NEGATIVE, DAMAGED_EXIT, SERVICE_EXIT,
        TRANSFER_OUT,
    ])
    # DC1 — entries that bring units BACK. They are valued at the branch's
    # current average, not at a cost of their own.
    RETURN_TYPES = frozenset([RETURN_ENTRY, SERVICE_RETURN])
    # Types an operator may create through the admin API. sale_exit is excluded
    # on purpose: it is only ever produced by the payment pipeline, and the two
    # transfer types likewise only by the transfer pipeline — a hand-written
    # transfer_out with no matching transfer_in would be stock that vanished.
    #
    # M10 keeps `service_exit` and `service_return` out for the same reason. A
    # part leaves stock because a technician fitted it to a device somebody
    # approved, and it comes back because that record was corrected; both are
    # produced by `service_services`, which writes the PartUsage row in the same
    # transaction. A hand-written service_exit would be a Kardex line claiming a
    # repair that no repair can be found for.
    MANUAL_TYPES = frozenset([
        PURCHASE_ENTRY, MANUAL_ENTRY, RETURN_ENTRY, CORRECTION_POSITIVE,
        MANUAL_EXIT, CORRECTION_NEGATIVE, DAMAGED_EXIT,
    ])

    # STOCK-EXISTING-01 — stock the shop ALREADY HAD, entered on a shelf whose opening balance is closed (it has a
    # sale, a purchase, a transfer…). It is written as PURCHASE_ENTRY — cost, labels, annulment and correction are a
    # purchase's, and no migration is needed — with `metadata['entry_kind'] = EXISTING_STOCK`. Every reader that names
    # the line (Kardex, chart, import preview) says EXISTING_STOCK_LABEL and counts it apart from purchases. The mark
    # is written only by the three doors that ask «compra / inventario inicial / existente»; nobody edits it later.
    EXISTING_STOCK = 'existing_stock'
    EXISTING_STOCK_LABEL = 'Ingreso de inventario existente'

    # Phase 2D — explicit tenant and location.
    #
    # `company` is denormalised from product.company rather than joined on every
    # read: the Kardex is filtered by company in every report, dashboard and
    # export, and a two-table join to answer "whose movement is this?" would be
    # both slower and easy to forget once. The invariants below are enforced at
    # write time by inventory_services, which is the only writer.
    #
    # INVARIANTS:
    #   movement.company == movement.product.company
    #   movement.branch.company == movement.company
    #   movement.order.company == movement.company          (when order is set)
    company = models.ForeignKey(
        'store.Company', on_delete=models.PROTECT, related_name='stock_movements',
    )
    branch = models.ForeignKey(
        'store.Branch', on_delete=models.PROTECT, related_name='stock_movements',
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='stock_movements',
    )
    movement_type = models.CharField(
        max_length=40, choices=MOVEMENT_TYPE_CHOICES, db_index=True,
    )
    quantity = models.PositiveIntegerField()
    stock_before = models.IntegerField()
    stock_after = models.IntegerField()
    reason = models.TextField(blank=True)
    reference_type = models.CharField(max_length=40, blank=True)
    reference_id = models.CharField(max_length=120, blank=True)
    order = models.ForeignKey(
        Order, null=True, blank=True, on_delete=models.PROTECT,
        related_name='stock_movements',
    )
    # Phase 2D: real foreign keys to the documents that caused the movement,
    # rather than only `reference_type`/`reference_id` strings. A string pair
    # cannot be joined, cannot be validated and silently rots when a row is
    # renumbered; these can, and PROTECT means a transfer or a count can never
    # be deleted out from under the Kardex line that cites it.
    # `reference_type`/`reference_id` are still populated for the generic
    # reference display the existing UI already renders.
    transfer = models.ForeignKey(
        'store.StockTransfer', null=True, blank=True, on_delete=models.PROTECT,
        related_name='stock_movements',
    )
    inventory_count = models.ForeignKey(
        'store.InventoryCount', null=True, blank=True, on_delete=models.PROTECT,
        related_name='stock_movements',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='stock_movements',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)

    # --- DEVICE-COMMERCE-01 · DC1: the cost this line moved at ---------------
    #
    # Written by `inventory_services.create_stock_movement` and by nobody else,
    # under the same lock as the quantity. Rules (`cost_services`):
    #   entry WITH a stated cost  -> that cost; the branch average is recomputed
    #   entry without one         -> NULL, 'unknown'; the average is untouched
    #   exit / transfer / return  -> the branch average ('average'), or the
    #                                catalogue reference ('reference'), or NULL
    #   serialized product        -> the specific cost of its units ('unit')
    # Historical lines (before DC1) stay NULL with an empty source: nothing is
    # backfilled from today's catalogue.
    COST_ENTRY = 'entry'
    COST_AVERAGE = 'average'
    COST_UNIT = 'unit'
    COST_REFERENCE = 'reference'
    COST_UNKNOWN = 'unknown'
    COST_SOURCE_CHOICES = [
        ('', 'Sin registro'),
        (COST_ENTRY, 'Costo de la entrada'),
        (COST_AVERAGE, 'Costo promedio'),
        (COST_UNIT, 'Costo específico del equipo'),
        (COST_REFERENCE, 'Costo de referencia'),
        (COST_UNKNOWN, 'Costo desconocido'),
    ]
    unit_cost = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    # `db_default` too: the release before this column keeps inserting Kardex
    # lines while a deployment migrates, and after a rollback.
    cost_source = models.CharField(
        max_length=16, choices=COST_SOURCE_CHOICES, blank=True, default='', db_default='',
    )

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['product', '-created_at']),
            models.Index(fields=['movement_type', '-created_at']),
            models.Index(fields=['order', 'movement_type']),
            # Phase 2D — the shape every tenantised Kardex query actually has:
            # narrow to the company, then to a branch, then order by date.
            models.Index(fields=['company', '-created_at']),
            models.Index(fields=['branch', '-created_at']),
            models.Index(fields=['branch', 'product', '-created_at']),
            models.Index(fields=['branch', 'movement_type', '-created_at']),
        ]

    def __str__(self):
        return f"{self.movement_type} {self.signed_quantity:+d} product={self.product_id}"

    @classmethod
    def existing_stock_q(cls) -> models.Q:
        """
        STOCK-EXISTING-01 — the lines that are «Ingreso de inventario existente», as a filter. By containment, never by
        key: a key lookup is NULL on a line without the key, and `exclude()` would then drop every plain purchase too.
        """
        return models.Q(movement_type=cls.PURCHASE_ENTRY, metadata__contains={'entry_kind': cls.EXISTING_STOCK})

    @classmethod
    def of_type(cls, queryset, movement_type: str):
        """
        STOCK-EXISTING-01 — `queryset` filtered by the type a person reads: `existing_stock` is its own filter, and a
        `purchase_entry` filter never lists it. Every Kardex filter (admin and v1) goes through here.
        """
        if movement_type == cls.EXISTING_STOCK:
            return queryset.filter(cls.existing_stock_q())
        if movement_type == cls.PURCHASE_ENTRY:
            return queryset.filter(movement_type=movement_type).exclude(cls.existing_stock_q())
        return queryset.filter(movement_type=movement_type)

    @property
    def is_existing_stock(self) -> bool:
        metadata = self.metadata if isinstance(self.metadata, dict) else {}
        return self.movement_type == self.PURCHASE_ENTRY and metadata.get('entry_kind') == self.EXISTING_STOCK

    @property
    def kardex_label(self) -> str:
        """What a person reads for this line: its type's label, or «Ingreso de inventario existente»."""
        return self.EXISTING_STOCK_LABEL if self.is_existing_stock else self.get_movement_type_display()

    @property
    def is_entry(self) -> bool:
        return self.movement_type in self.ENTRY_TYPES

    @property
    def signed_quantity(self) -> int:
        """Quantity with the sign implied by movement_type."""
        return self.quantity if self.is_entry else -self.quantity


class SalesNote(models.Model):
    """
    INTERNAL sales note for a paid order.

    This is NOT a SUNAT electronic receipt, NOT fiscal numbering and has no
    legal/tax validity.

    NUMBERING — PHASE 2E
    --------------------
    Three fields, three different meanings, and conflating them is the mistake
    this split exists to prevent:

      number          THE IDENTIFIER THAT WAS ISSUED. A snapshot string, never
                      recomputed. Editing the series prefix afterwards does not
                      touch a note already issued — a document a customer or an
                      auditor is holding must keep saying what it said.
      sequence        which series handed it out. Gives the note its company,
                      its branch scope and its formatting rules at issue time.
      sequence_value  the ordinal within that series. The sortable, arithmetic
                      form of the same fact — `number` is for reading.

    `number` IS NO LONGER GLOBALLY UNIQUE, on purpose. Two companies must both
    be able to issue NV-000001; a global unique made one tenant's numbering
    depend on another's. Uniqueness belongs to the series, which is what
    `unique_value_per_sequence` enforces.

    NO `company` FIELD, deliberately. It is reachable twice already —
    `sequence.company` and `order.company` — and a third copy would be a third
    thing to keep in step, with no query that needs it.
    """

    STATUS_ISSUED = 'issued'
    STATUS_VOID = 'void'
    STATUS_CHOICES = [
        (STATUS_ISSUED, 'Emitida'),
        (STATUS_VOID, 'Anulada'),
    ]

    order = models.OneToOneField(
        Order, on_delete=models.PROTECT, related_name='sales_note',
    )
    # PROTECT: a series that has issued documents can never be deleted out from
    # under them. Retire it with `is_active` instead — the history stays
    # readable, and reactivating continues where it left off.
    sequence = models.ForeignKey(
        'store.InternalSequence', null=True, blank=True, on_delete=models.PROTECT,
        related_name='sales_notes',
    )
    # Nullable for exactly one reason, documented in migration 0030: a legacy
    # number that does not parse into an ordinal. Inventing one would either
    # collide or lie; leaving it empty says truthfully "this number predates the
    # series and has no ordinal".
    sequence_value = models.PositiveBigIntegerField(null=True, blank=True)
    number = models.CharField(max_length=40)
    status = models.CharField(
        max_length=30, choices=STATUS_CHOICES, default=STATUS_ISSUED, db_index=True,
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='sales_notes_created',
    )
    pdf_generated_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    # SALES-NOTE-CONTROL-01 — THE VOID RECORD. Written once, by the one writer
    # (`sales_note_control.mark_void`): the platform master's act or the
    # cancellation of the order. Voiding never touches the number, the issue
    # date, the lines, the order, a payment or the series.
    VOID_REASON_TEST = 'prueba'
    VOID_REASON_ERROR = 'error'
    VOID_REASON_OTHER = 'otro'
    VOID_REASON_ORDER_CANCELLED = 'pedido_cancelado'
    VOID_REASON_CHOICES = [
        (VOID_REASON_TEST, 'Prueba'),
        (VOID_REASON_ERROR, 'Error de emisión'),
        (VOID_REASON_OTHER, 'Otro motivo'),
        (VOID_REASON_ORDER_CANCELLED, 'Pedido cancelado'),
    ]
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='sales_notes_voided',
    )
    # `db_default`: 0125 runs while the previous release still serves, and its
    # inserts do not name these columns (the repo rule, DEC: «Las columnas nuevas
    # llevan valor por defecto en la base»).
    void_reason_type = models.CharField(
        max_length=20, choices=VOID_REASON_CHOICES, blank=True, default='', db_default='')
    void_reason = models.CharField(max_length=500, blank=True, default='', db_default='')

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            # THE REAL UNIQUENESS. Not the display string — two tenants may both
            # show NV-000001 — but one ordinal per series.
            #
            # Conditional because a legacy note may carry neither: it predates
            # the series and has no ordinal to be unique about.
            models.UniqueConstraint(
                fields=['sequence', 'sequence_value'],
                condition=models.Q(sequence__isnull=False)
                & models.Q(sequence_value__isnull=False),
                name='unique_value_per_sequence',
            ),
        ]
        indexes = [
            models.Index(fields=['sequence', 'sequence_value']),
            models.Index(fields=['number']),
        ]

    def __str__(self):
        return f"SalesNote({self.number}, order={self.order_id})"


class SalesNoteRemarkQuerySet(models.QuerySet):
    """Append-only in bulk too: no queryset rewrites or deletes remarks."""

    def update(self, **kwargs):
        raise ValueError('Una observación de la nota de venta no se modifica: añade otra.')

    def delete(self):
        raise ValueError('Una observación de la nota de venta no se borra.')


class SalesNoteRemark(models.Model):
    """
    SALES-NOTE-CONTROL-01 — an internal observation about an issued note.

    APPEND-ONLY. A remark is history: written once, never edited or deleted
    (`save` refuses an update, `delete` refuses outright). A correction is a new
    remark. NEVER PRINTED — the paper of a note says what it said when it was
    issued; remarks live only in the panel.
    """

    sales_note = models.ForeignKey(SalesNote, on_delete=models.PROTECT, related_name='remarks')
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='sales_note_remarks',
    )
    text = models.CharField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    # The default manager (and so `note.remarks`) refuses bulk update/delete.
    # `_base_manager` stays Django's plain one on purpose: deleting a user sets
    # `author` NULL through it (SET_NULL, as `AdminAuditLog.actor`), and that
    # must keep working — the remark stays, without a name.
    objects = SalesNoteRemarkQuerySet.as_manager()

    class Meta:
        ordering = ['created_at', 'id']

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError('Una observación de la nota de venta no se modifica: añade otra.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('Una observación de la nota de venta no se borra.')

    def __str__(self):
        return f"SalesNoteRemark({self.sales_note_id}, {self.created_at:%Y-%m-%d})"


class OrderCancellation(models.Model):
    """
    ORDER-CANCEL-01 — the record that a PAID web order was cancelled.

    ONE PER ORDER, AND THE DATABASE SAYS SO. The one-to-one is the last guard
    against a second cancellation: the service already re-checks under the
    order's lock, and a second row could only come from a path that skipped
    both.

    CANCELLING IS NOT REFUNDING. Nothing here says money went back: the order
    keeps `paid=True`, no payment row changes and no gateway is called. A
    refund is a separate process with its own record, when it exists.

    What it keeps is what the order looked like before, who did it and why,
    and what the cancellation did — stock returned, the internal note voided —
    and what it could NOT do: a live boleta/factura is kept untouched and
    `fiscal_pending` says a credit note or a void still has to be handled
    through the fiscal flow.
    """

    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name='cancellation')
    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='order_cancellations')
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='order_cancellations',
    )
    reason = models.CharField(max_length=500)
    previous_status = models.CharField(max_length=20)
    previous_fulfillment_status = models.CharField(max_length=30)
    #: Whether any stock came back. False for an order whose exits were all
    #: skipped at payment (a shortfall): there was nothing to return.
    stock_restored = models.BooleanField(default=False)
    #: A live boleta/factura exists and is kept: its credit note or void is
    #: still to be handled through the fiscal flow. Never issued from here.
    fiscal_pending = models.BooleanField(default=False)
    #: The affected document as people read it («Boleta B001-12»), or empty.
    fiscal_document = models.CharField(max_length=80, blank=True)
    sales_note_voided = models.BooleanField(default=False)
    # COMMERCE-ADMIN-UX-01. Whether money had been taken when it was cancelled
    # (every cancellation before this column was of a paid order), whether a
    # cashier confirmed the goods of a till sale are back in the shop, and how
    # many devices a buyer's unpaid order held went back to the shelf.
    # `db_default`: the previous release keeps inserting rows while this migrates.
    was_paid = models.BooleanField(default=True, db_default=True)
    goods_returned = models.BooleanField(default=False, db_default=False)
    holds_released = models.PositiveIntegerField(default=0, db_default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['company', '-created_at'])]

    def __str__(self):
        return f"OrderCancellation(order={self.order_id})"


class OrderRefund(models.Model):
    """
    COMMERCE-ADMIN-UX-01 — money given back for a CANCELLED order, as staff record it.

    A RECORD, NOT A PAYMENT OPERATION. Nothing here calls a gateway, and no
    `PaymentTransaction` row is touched: a confirmed payment stays confirmed,
    and the gateway's own refund is made in the gateway's panel. This row says
    that a refund is owed (`pending`) or that somebody gave the money back and
    with which reference (`confirmed`).

    THE CEILING. What was collected for the order (its total if it was paid,
    plus any charge filed as a duplicate — a late payment of a cancelled
    order) minus what is already pending or confirmed. Checked by the service
    with the order locked; the CHECKs below guard what a row can say on its own.
    """

    STATUS_PENDING = 'pending'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Reembolso pendiente'),
        (STATUS_CONFIRMED, 'Reembolso confirmado'),
    ]

    METHOD_GATEWAY = 'gateway'
    METHOD_CASH = 'cash'
    METHOD_TRANSFER = 'transfer'
    METHOD_OTHER = 'other'
    METHOD_CHOICES = [
        (METHOD_GATEWAY, 'Pasarela de pago'),
        (METHOD_CASH, 'Efectivo'),
        (METHOD_TRANSFER, 'Transferencia'),
        (METHOD_OTHER, 'Otro'),
    ]

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='order_refunds')
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='refunds')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=12, choices=METHOD_CHOICES)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    #: The operation number, voucher or gateway reference. Required to confirm.
    reference = models.CharField(max_length=120, blank=True, default='')
    #: What a person wrote as evidence: who received it, how, where the voucher is.
    note = models.CharField(max_length=500, blank=True, default='')
    #: FINANCIAL-CLOSURE (owner, 2026-10-16): what makes the confirmation
    #: verifiable — operation number, bank or channel, date. Required by the
    #: service to confirm; empty on a pending row. `db_default`: the previous
    #: release keeps inserting refunds while this migrates.
    evidence = models.CharField(max_length=300, blank=True, default='', db_default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='order_refunds_created',
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='order_refunds_confirmed',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    confirmed_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ['created_at', 'pk']
        indexes = [models.Index(fields=['company', 'status', 'created_at'])]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=Decimal('0.00')),
                                   name='order_refund_amount_positive'),
            models.CheckConstraint(
                condition=(
                    models.Q(status='pending', confirmed_at__isnull=True)
                    | (models.Q(status='confirmed', confirmed_at__isnull=False) & ~models.Q(reference=''))
                ),
                name='order_refund_confirmed_has_date_and_reference',
            ),
        ]

    def __str__(self):
        return f'OrderRefund(order={self.order_id}, {self.amount}, {self.status})'


class OrderReturn(models.Model):
    """
    POST-DELIVERY-RETURN (owner, 2026-10-19) — goods that LEFT the shop with a
    paid order come back. Phase 1: the whole order. See `order_returns`.

    THREE STEPS, BY THREE AUTHORITIES. Requested by whoever manages orders
    (nothing moves); received by inventory in the branch that takes the goods
    back (the stock enters, device by device, the exact ones that left);
    closed by a superior, who confirms the amount to give back. Closing is
    the commercial cancellation (`OrderCancellation`, without restoring stock
    again) with ONE pending refund. Withdrawn: abandoned before reception.

    ONE AT A TIME PER ORDER, AND THE DATABASE SAYS SO: a partial unique index
    over every return that is not withdrawn. A withdrawn one is kept and a new
    one may be requested.

    THE AMOUNTS. `paid_amount` is what the order was paid when the return was
    closed; `refund_amount = paid_amount − deduction_amount`, the deduction
    never negative and never above what was paid. The CHECKs say it on the
    row itself; the service says it first, with a reason for the person.
    """

    STATUS_REQUESTED = 'requested'
    STATUS_RECEIVED = 'received'
    STATUS_CLOSED = 'closed'
    STATUS_WITHDRAWN = 'withdrawn'
    STATUS_CHOICES = [
        (STATUS_REQUESTED, 'Devolución registrada'),
        (STATUS_RECEIVED, 'Mercadería recibida'),
        (STATUS_CLOSED, 'Devolución cerrada'),
        (STATUS_WITHDRAWN, 'Devolución retirada'),
    ]
    OPEN_STATUSES = (STATUS_REQUESTED, STATUS_RECEIVED)

    KIND_WITHDRAWAL = 'desistimiento'
    KIND_DEFECTIVE = 'defectuoso'
    KIND_SHIPPING_ERROR = 'error_envio'
    KIND_OTHER = 'otro'
    KIND_CHOICES = [
        (KIND_WITHDRAWAL, 'Desistimiento del cliente'),
        (KIND_DEFECTIVE, 'Producto defectuoso'),
        (KIND_SHIPPING_ERROR, 'Error de envío'),
        (KIND_OTHER, 'Otro'),
    ]

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='order_returns')
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='returns')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_REQUESTED, db_index=True)
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    reason = models.CharField(max_length=500)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='order_returns_requested',
    )
    requested_at = models.DateTimeField(default=timezone.now, db_index=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='order_returns_received',
    )
    received_at = models.DateTimeField(null=True, blank=True)
    receiving_branch = models.ForeignKey(
        'store.Branch', null=True, blank=True, on_delete=models.PROTECT, related_name='order_returns_received',
    )
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='order_returns_closed',
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    refund_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    deduction_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    deduction_reason = models.CharField(max_length=300, blank=True, default='')
    refund_method = models.CharField(max_length=12, blank=True, default='', choices=OrderRefund.METHOD_CHOICES)
    #: The commercial cancellation the close made. Null until then.
    cancellation = models.OneToOneField(
        OrderCancellation, null=True, blank=True, on_delete=models.PROTECT, related_name='order_return',
    )
    withdrawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='order_returns_withdrawn',
    )
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_reason = models.CharField(max_length=500, blank=True, default='')

    class Meta:
        ordering = ['-requested_at', '-pk']
        indexes = [models.Index(fields=['company', 'status', '-requested_at'])]
        constraints = [
            models.UniqueConstraint(
                fields=['order'], condition=~models.Q(status='withdrawn'), name='order_return_one_open_per_order',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status='requested', received_at__isnull=True, closed_at__isnull=True,
                             withdrawn_at__isnull=True)
                    | models.Q(status='received', received_at__isnull=False, receiving_branch__isnull=False,
                               closed_at__isnull=True, withdrawn_at__isnull=True)
                    | models.Q(status='closed', received_at__isnull=False, receiving_branch__isnull=False,
                               closed_at__isnull=False, withdrawn_at__isnull=True,
                               cancellation__isnull=False, paid_amount__isnull=False,
                               refund_amount__isnull=False, deduction_amount__isnull=False)
                    | models.Q(status='withdrawn', withdrawn_at__isnull=False, received_at__isnull=True,
                               closed_at__isnull=True)
                ),
                name='order_return_status_matches_dates',
            ),
            models.CheckConstraint(
                condition=models.Q(deduction_amount__isnull=True) | models.Q(deduction_amount__gte=Decimal('0.00')),
                name='order_return_deduction_not_negative',
            ),
            models.CheckConstraint(
                condition=(models.Q(deduction_amount__isnull=True) | models.Q(paid_amount__isnull=True)
                           | models.Q(deduction_amount__lte=models.F('paid_amount'))),
                name='order_return_deduction_within_paid',
            ),
            models.CheckConstraint(
                condition=(models.Q(refund_amount__isnull=True)
                           | models.Q(refund_amount=models.F('paid_amount') - models.F('deduction_amount'))),
                name='order_return_refund_is_paid_minus_deduction',
            ),
        ]

    def __str__(self):
        return f'OrderReturn(order={self.order_id}, {self.status})'


class OrderReturnLine(models.Model):
    """
    What came back with an `OrderReturn`, as inventory received it: a device
    (`unit`, quantity 1) or a quantity of a product counted by number, and the
    state it arrived in. A quantity cannot be set aside for review (phase 1):
    only «vendible» or «dañado». `movement` is the `customer_return` Kardex
    line it entered with.
    """

    CONDITION_SELLABLE = 'sellable'
    CONDITION_REVIEW = 'review'
    CONDITION_DAMAGED = 'damaged'
    CONDITION_CHOICES = [
        (CONDITION_SELLABLE, 'Vendible'),
        (CONDITION_REVIEW, 'A revisión'),
        (CONDITION_DAMAGED, 'Dañado'),
    ]

    order_return = models.ForeignKey(OrderReturn, on_delete=models.PROTECT, related_name='lines')
    order_item = models.ForeignKey(OrderItem, on_delete=models.PROTECT, related_name='return_lines')
    unit = models.ForeignKey(
        'store.StockUnit', null=True, blank=True, on_delete=models.PROTECT, related_name='return_lines',
    )
    quantity = models.PositiveIntegerField()
    condition = models.CharField(max_length=10, choices=CONDITION_CHOICES)
    movement = models.ForeignKey(
        'store.StockMovement', null=True, blank=True, on_delete=models.PROTECT, related_name='return_lines',
    )
    #: A superior said these goods were already entered by hand (a `return_entry`
    #: after the sale): the line is recorded and writes no stock movement.
    entered_by_hand = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name='order_return_line_quantity_positive'),
            models.CheckConstraint(
                condition=(models.Q(unit__isnull=True, condition__in=['sellable', 'damaged'])
                           | models.Q(unit__isnull=False, quantity=1)),
                name='order_return_line_device_or_quantity',
            ),
            models.UniqueConstraint(
                fields=['order_return', 'unit'], condition=models.Q(unit__isnull=False),
                name='order_return_line_device_once',
            ),
            models.CheckConstraint(
                condition=(models.Q(entered_by_hand=False)
                           | models.Q(unit__isnull=True, movement__isnull=True, condition='sellable')),
                name='order_return_line_by_hand_is_a_sellable_quantity',
            ),
        ]

    def __str__(self):
        return f'OrderReturnLine(return={self.order_return_id}, item={self.order_item_id}, {self.quantity})'


# ---------------------------------------------------------------------------
# SaaS Phase 1 — multi-tenant foundation
# ---------------------------------------------------------------------------
#
# These models introduce the structural base for running more than one business
# on the platform. They are ADDITIVE: nothing in the existing e-commerce flow
# reads them yet, so the current single-company behaviour is unchanged.
#
# Tenant resolution is never taken from client input — see store/tenancy.py.

class Company(models.Model):
    """
    A tenant: one business operating on the platform.

    The first Company is seeded by a data migration, not by a constant in the
    code — the platform must be able to host a completely different business
    without touching business logic. From Phase 3 the same is true of its
    commercial identity, which lives in `CompanySettings`.
    """

    name = models.CharField(max_length=200)
    legal_name = models.CharField(max_length=255, blank=True)
    tax_id = models.CharField(max_length=20, blank=True, db_index=True)
    slug = models.SlugField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True, db_index=True)
    # Phase 2D — WHERE THE ONLINE STORE SELLS FROM.
    #
    # The e-commerce has no branch picker: a customer adds to cart and pays
    # without ever naming a location. Somebody still has to decide which branch's
    # stock was sold, and "whichever one the query returns first" is not a
    # decision — it is a bug that only shows up once a company opens its second
    # branch. So the tenant states it, once, here.
    #
    # Nullable, and a null is a real state, not a placeholder: a company with no
    # fulfillment branch simply cannot check out, and says so. It is never
    # silently replaced by "some branch". SET_NULL rather than PROTECT because
    # deleting the branch must not be blocked by this pointer — it must clear it,
    # loudly, so the next checkout fails instead of shipping from nowhere.
    default_inventory_branch = models.ForeignKey(
        'store.Branch', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='fulfilling_companies',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'companies'

    def __str__(self):
        return self.name

    @property
    def is_operational(self) -> bool:
        """A deactivated company keeps its history but cannot transact."""
        return self.is_active

    def clean(self):
        """A company cannot fulfil orders from another company's branch."""
        from django.core.exceptions import ValidationError

        if (
            self.default_inventory_branch_id
            and self.pk
            and self.default_inventory_branch.company_id != self.pk
        ):
            raise ValidationError({
                'default_inventory_branch':
                    'La sucursal de despacho no pertenece a esta empresa.',
            })

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class Branch(models.Model):
    """
    A physical location belonging to exactly one Company.

    The FK makes cross-company ownership structurally impossible: a Branch can
    never belong to two companies. Code that receives a branch id must still
    verify `branch.company_id` matches the caller's tenant — see
    store.tenancy.assert_branch_in_company.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='branches',
    )
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['company__name', 'name']
        verbose_name_plural = 'branches'
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'name'], name='unique_branch_name_per_company',
            ),
        ]
        indexes = [models.Index(fields=['company', 'is_active'])]

    def __str__(self):
        return f"{self.name} ({self.company.name})"


class Membership(models.Model):
    """
    Links a user to a company with a role, optionally scoped to one branch.

    TRANSITION NOTE (SaaS Phase 1):
    `UserProfile.role` remains the authoritative source for permission checks in
    this phase — `get_user_role()` is deliberately untouched. Membership records
    are created alongside it (see migration 0015) so a later phase can switch the
    permission layer over without a data migration under time pressure.

    Role semantics during the transition:
      - `User.is_superuser`      → PLATFORM administrator (cross-tenant, SaaS operator)
      - `Membership.role=admin`  → COMPANY administrator (scoped to one Company)
      - `UserProfile.role=superadmin` → legacy global role, still honoured
    """

    ROLE_CHOICES = UserProfile.ROLE_CHOICES

    # --- Phase 2D: branch access mode -------------------------------------
    #
    # WHY A MODE AND NOT "NO ROWS MEANS EVERYTHING".
    # The obvious design is a plain grant table where an empty set means "all
    # branches". It is also the one that fails open: revoking a person's last
    # branch would silently promote them from one branch to every branch, and
    # a bug that deletes grants would widen access instead of narrowing it.
    # An explicit mode makes "none" expressible and makes ALL a deliberate act.
    #
    #   ALL       every ACTIVE branch of the company, including ones created
    #             tomorrow. For owners and small businesses where per-branch
    #             restriction would be pure friction.
    #   SELECTED  exactly the branches granted in MembershipBranchAccess and no
    #             others. A branch opened later is NOT granted automatically —
    #             that is the whole point of choosing this mode.
    #
    # SELECTED with zero active grants means NO branch. It is a valid state (a
    # member who has not been placed anywhere yet), and it denies rather than
    # allows.
    ACCESS_MODE_ALL = 'all'
    ACCESS_MODE_SELECTED = 'selected'
    ACCESS_MODE_CHOICES = [
        (ACCESS_MODE_ALL, 'Todas las sucursales'),
        (ACCESS_MODE_SELECTED, 'Sucursales seleccionadas'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='memberships',
    )
    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='memberships',
    )
    role = models.CharField(
        max_length=20, choices=ROLE_CHOICES, default=UserProfile.ROLE_CUSTOMER, db_index=True,
    )
    # LEGACY / DEPRECATED AS AUTHORITY — Phase 2D.
    #
    # Until 2D this field was the only branch a membership knew about, and it
    # could not express "these three of our five". It is NOT consulted by any
    # access decision any more; `branch_access_mode` + MembershipBranchAccess
    # are. What it still means, and all it means, is the member's DEFAULT
    # branch: which one the internal control opens on. Validated to be a branch
    # they can actually reach — see clean().
    #
    # It is kept rather than dropped because dropping a column that every
    # existing row uses, in the same phase that changes what it means, would
    # make the migration unreviewable. Removal is tracked in
    # docs/saas-multiempresa.md.
    branch = models.ForeignKey(
        Branch, null=True, blank=True, on_delete=models.SET_NULL, related_name='memberships',
    )
    branch_access_mode = models.CharField(
        max_length=20, choices=ACCESS_MODE_CHOICES, default=ACCESS_MODE_ALL,
        db_index=True,
    )
    is_active = models.BooleanField(default=True, db_index=True)
    # --- Commercial Phase C1.2 -------------------------------------------
    #
    # COMMISSION BELONGS TO THE EMPLOYMENT, NOT TO THE PERSON.
    #
    # One human can sell for two businesses on different terms — 3% here, 5%
    # there — so a rate on `User` could not express the truth. It is not on
    # `role` either: two salespeople in one shop are routinely on different
    # deals, and tying the rate to a role would force a new role per rate.
    #
    # Zero is the default and means exactly that: this person earns no
    # commission. It is not "unconfigured" — see `SalesCommission`, which is
    # simply not written when the rate is zero.
    commission_rate_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['company__name', 'user__username']
        constraints = [
            # One membership per (user, company). A user may belong to several
            # companies, but never twice to the same one.
            models.UniqueConstraint(
                fields=['user', 'company'], name='unique_membership_per_user_company',
            ),
            models.CheckConstraint(
                condition=models.Q(commission_rate_percent__gte=Decimal('0.00'))
                & models.Q(commission_rate_percent__lte=Decimal('100.00')),
                name='membership_commission_rate_within_range',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'is_active']),
            models.Index(fields=['user', 'is_active']),
        ]

    def __str__(self):
        return f"Membership({self.user.username} @ {self.company.name} as {self.role})"

    def clean(self):
        """
        Reject a branch that belongs to a different company.

        Defence in depth: `save()` calls this, so every ORM object write is
        covered, and the admin API validates the same invariant with
        `tenancy.assert_branch_in_company()` BEFORE building the instance — the
        endpoints do not rely on clean() alone.

        Known gap: `bulk_create()` and `queryset.update()` bypass save() and
        therefore this check. Nothing in the codebase uses them for Membership;
        any future code that does must call assert_branch_in_company() itself.
        """
        from django.core.exceptions import ValidationError

        if self.branch_id and self.company_id and self.branch.company_id != self.company_id:
            raise ValidationError(
                {'branch': 'La sucursal no pertenece a la empresa de esta membresía.'}
            )

    def save(self, *args, **kwargs):
        # full_clean is not called automatically by save(); enforce the
        # cross-company branch rule here so the DB never holds a mismatched row.
        self.clean()
        return super().save(*args, **kwargs)

    @property
    def grants_business_access(self) -> bool:
        """A membership only confers company access while both it and the company are active."""
        return self.is_active and self.company.is_active

    @property
    def sees_all_branches(self) -> bool:
        return self.branch_access_mode == self.ACCESS_MODE_ALL


# ---------------------------------------------------------------------------
# SaaS Phase 2A.1 — configurable areas, roles and assignments
# ---------------------------------------------------------------------------
#
# Three surfaces, kept apart on purpose. They are SURFACES, not user types: one
# User may stand on more than one at the same time.
#
#   EXTERNAL PORTAL   the e-commerce. Open to ANY user — and its public parts to
#                     anonymous visitors too. Holding a Membership does not take
#                     it away: a company's own technician is still a customer
#                     when they buy something from it.
#   INTERNAL CONTROL  requires User + active Membership + active Company +
#                     the capabilities of their roles.
#   PLATFORM CONTROL  requires User.is_superuser, and only that.
#
# So a single identity can be all three at once:
#
#   User Carlos
#     ├── buys products as a customer          (external portal)
#     └── Membership @ una empresa             (internal control)
#           └── Técnico
#
# Nothing in this module can turn a user into a platform master.

class CompanyArea(models.Model):
    """
    An internal area of a company (Ventas, Taller, Recepción, Caja…).

    AREAS DO NOT GRANT PERMISSIONS. Belonging to "Inventario" confers no
    authority whatsoever; authority comes from CompanyRole capabilities alone.
    An area exists for organisation, filtering, assignment and reporting.

    The example areas are presets seeded per company, never a closed list:
    every tenant may create its own.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='areas',
    )
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['company__name', 'sort_order', 'name']
        constraints = [
            # Slug is the stable identifier inside a tenant; name is what people
            # read. Both are unique per company, and neither is unique globally —
            # two tenants may each have a "Ventas".
            models.UniqueConstraint(
                fields=['company', 'slug'], name='unique_area_slug_per_company',
            ),
            models.UniqueConstraint(
                fields=['company', 'name'], name='unique_area_name_per_company',
            ),
        ]
        indexes = [models.Index(fields=['company', 'is_active'])]

    def __str__(self):
        return f"{self.name} ({self.company.name})"


class CompanyRole(models.Model):
    """
    A role a company defines for its own staff, holding a set of capabilities.

    `capabilities` stores capability CODES from store.capabilities — the platform
    owns the vocabulary, the tenant only picks from it. See that module for why
    the catalogue lives in code rather than in a table.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='roles',
    )
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120)
    description = models.TextField(blank=True)
    capabilities = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['company__name', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'slug'], name='unique_role_slug_per_company',
            ),
            models.UniqueConstraint(
                fields=['company', 'name'], name='unique_role_name_per_company',
            ),
        ]
        indexes = [models.Index(fields=['company', 'is_active'])]

    def __str__(self):
        return f"{self.name} ({self.company.name})"

    @property
    def capability_set(self) -> frozenset[str]:
        """Capabilities this role grants. Empty while the role is inactive."""
        if not self.is_active:
            return frozenset()
        return frozenset(self.capabilities or [])

    def clean(self):
        """
        Reject unknown or reserved capability codes.

        Known gap, same as Membership: bulk_create() and queryset.update() bypass
        save() and therefore this check. The API validates independently in its
        serializer, so no request path depends on clean() alone.
        """
        from django.core.exceptions import ValidationError

        from .capabilities import normalise_capabilities

        try:
            self.capabilities = normalise_capabilities(self.capabilities)
        except ValueError as exc:
            raise ValidationError({'capabilities': str(exc)})

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class MembershipRoleAssignment(models.Model):
    """
    Grants one CompanyRole to one Membership, optionally scoped to an area.

    This is what lets a single membership carry several hats:

        User X @ Company A
          ├── Técnico    — área Taller
          └── Recepción  — área Recepción

    without duplicating the Membership (which stays unique per user+company).

    The area is organisational metadata attached to the assignment; it never
    widens or narrows the capabilities the role grants.
    """

    membership = models.ForeignKey(
        Membership, on_delete=models.CASCADE, related_name='role_assignments',
    )
    role = models.ForeignKey(
        CompanyRole, on_delete=models.PROTECT, related_name='assignments',
    )
    area = models.ForeignKey(
        CompanyArea, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='role_assignments',
    )
    is_active = models.BooleanField(default=True, db_index=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='role_assignments_made',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['membership__company__name', 'role__name']
        constraints = [
            # The same role may be held in two different areas, but not twice in
            # the same one.
            models.UniqueConstraint(
                fields=['membership', 'role', 'area'],
                name='unique_role_assignment_per_area',
            ),
            # M11 — AND NOT TWICE WITH NO AREA AT ALL, which is the common case.
            #
            # The constraint above does not cover it. In SQL two NULLs are not
            # equal, so `(membership, role, NULL)` never collides with itself
            # and the database happily accepted two identical assignments —
            # measured, not assumed. The only thing standing in the way was a
            # `.exists()` check in the view, which is a read before a write and
            # therefore something two concurrent requests both walk past. P0-E
            # settled that argument for cart lines; this is the same shape.
            models.UniqueConstraint(
                fields=['membership', 'role'],
                condition=models.Q(area__isnull=True),
                name='unique_role_assignment_without_area',
            ),
        ]
        indexes = [
            models.Index(fields=['membership', 'is_active']),
            models.Index(fields=['role', 'is_active']),
        ]

    def __str__(self):
        return f"{self.membership.user.username} → {self.role.name}"

    def clean(self):
        """
        Structural tenant guard: role and area must belong to the membership's
        own company. Without this, a valid id from another tenant would be a
        cross-company privilege grant.
        """
        from django.core.exceptions import ValidationError

        if not self.membership_id:
            return
        company_id = self.membership.company_id

        if self.role_id and self.role.company_id != company_id:
            raise ValidationError(
                {'role': 'El rol no pertenece a la empresa de esta membresía.'}
            )
        if self.area_id and self.area.company_id != company_id:
            raise ValidationError(
                {'area': 'El área no pertenece a la empresa de esta membresía.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @property
    def grants_capabilities(self) -> bool:
        """An assignment only counts while it, its role and its membership are live."""
        return (
            self.is_active
            and self.role.is_active
            and self.membership.grants_business_access
        )


# ---------------------------------------------------------------------------
# SaaS Phase 2D — multi-branch inventory
# ---------------------------------------------------------------------------
#
# THE SHAPE OF THE PROBLEM
#
#   Company
#     ├── Branch                     a physical stock location
#     ├── Product                    what is sold, company-wide
#     └── BranchStock(branch, product)   how much of it is HERE
#
# Before this phase a product carried one integer and the platform pretended a
# company was one place. That is true of exactly one kind of business — the one
# with a single shop — and false of every business worth selling this platform
# to. Everything below exists to make "how much do we have?" a question that
# cannot be asked without also asking "where?".
#
# AUTHORITY IS TWO INDEPENDENT AXES, AND BOTH MUST PASS
#
#   capability   what you may DO            inventory.adjust
#   branch       where you may do it        MembershipBranchAccess
#
# Neither implies the other. `inventory.adjust` is not permission to adjust
# every branch, and access to a branch is not permission to touch its stock.
# See tenancy.assert_branch_access / has_capability — every write checks both.

class MembershipBranchAccess(models.Model):
    """
    One branch a membership may operate in, while `branch_access_mode` is SELECTED.

    Rows are IGNORED while the membership is in ALL mode. They are not deleted
    when the mode flips, so switching a person to ALL for a week and back does
    not destroy the grants somebody deliberately configured.

    INVARIANT: membership.company == branch.company. A grant that crossed
    companies would be a cross-tenant privilege, which is the one thing the
    whole tenancy layer exists to prevent.
    """

    membership = models.ForeignKey(
        Membership, on_delete=models.CASCADE, related_name='branch_access',
    )
    branch = models.ForeignKey(
        Branch, on_delete=models.CASCADE, related_name='membership_access',
    )
    is_active = models.BooleanField(default=True, db_index=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='branch_access_granted',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['membership__company__name', 'branch__name']
        verbose_name_plural = 'membership branch access'
        constraints = [
            models.UniqueConstraint(
                fields=['membership', 'branch'],
                name='unique_branch_access_per_membership',
            ),
        ]
        indexes = [
            models.Index(fields=['membership', 'is_active']),
            models.Index(fields=['branch', 'is_active']),
        ]

    def __str__(self):
        return f"{self.membership.user.username} → {self.branch.name}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (self.membership_id and self.branch_id):
            return
        if self.branch.company_id != self.membership.company_id:
            raise ValidationError(
                {'branch': 'La sucursal no pertenece a la empresa de esta membresía.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class BranchStock(models.Model):
    """
    How many units of one product sit in one branch. THE source of truth.

    Rows are created on demand by store.inventory_services and never by a view,
    a serializer or a signal. A product with no row in a branch has zero units
    there — absence and zero mean the same thing, so no code has to distinguish
    them.

    `minimum_stock` / `target_stock` are the replenishment policy FOR THIS
    BRANCH. The same product can be a fast mover downtown and dead weight in a
    satellite shop; one company-wide threshold could not say that, which is why
    the old global `?threshold=` parameter is now only a fallback.

    INVARIANT: branch.company == product.company. Enforced in clean(), in the
    service layer before every write, and structurally by the fact that no view
    ever lets a caller name a branch outside their own tenant.
    """

    branch = models.ForeignKey(
        Branch, on_delete=models.PROTECT, related_name='stock_levels',
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='branch_stocks',
    )
    quantity = models.PositiveIntegerField(default=0)
    # DEVICE-COMMERCE-01 · DC1. The weighted average cost of THIS branch's units
    # (owner's decision: per branch, for products counted by quantity). NULL
    # while no entry with a cost has arrived. Maintained only by the Kardex
    # writer, under the row lock; never typed. A serialized product keeps it
    # NULL: each of its units has its own specific cost (`StockUnit.cost`).
    average_cost = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    # DC1 review — how many of `quantity` came in WITHOUT a known cost. The
    # average is of the others only; these are «costo pendiente» in every
    # valuation, and they are taken as leaving first. Maintained only by the
    # Kardex writer, like the average.
    uncosted_quantity = models.PositiveIntegerField(default=0, db_default=0)
    minimum_stock = models.PositiveIntegerField(default=0)
    target_stock = models.PositiveIntegerField(default=0)
    # --- Commercial Phase C1: replenishment configuration ----------------
    #
    # FOUR NUMBERS, FOUR DISTINCT JOBS. Collapsing any two of them is how a
    # replenishment screen starts giving advice nobody can explain:
    #
    #   minimum_stock  the line below which an operator wants to SEE the product
    #   target_stock   how much to hold after restocking
    #   safety_stock   the buffer the ARITHMETIC keeps against demand variance
    #   lead_time_days how long a resupply actually takes to arrive
    #
    # `safety_stock` is deliberately not `minimum_stock` reused: one is a display
    # threshold a shopkeeper sets by feel, the other is an input to a formula.
    # Making them the same field means changing an alert silently changes what
    # the system tells you to buy.
    safety_stock = models.PositiveIntegerField(default=0)
    # ZERO MEANS UNCONFIGURED, not "arrives instantly". No reorder point is
    # computed without it: a made-up lead time produces a confident number that
    # is wrong, which is worse than saying the setting is missing.
    lead_time_days = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['branch__name', 'product__name']
        constraints = [
            models.UniqueConstraint(
                fields=['branch', 'product'], name='unique_stock_per_branch_product',
            ),
            # PositiveIntegerField already refuses negatives at the ORM layer;
            # this states the same rule to the DATABASE, which is what actually
            # holds when a future raw query or a bulk path skips the ORM.
            models.CheckConstraint(
                condition=models.Q(quantity__gte=0), name='branch_stock_quantity_non_negative',
            ),
            # A target below the minimum would make every replenishment
            # suggestion negative, i.e. "order less than nothing". Zero means
            # "no target set" and is therefore exempt.
            models.CheckConstraint(
                condition=models.Q(target_stock=0) | models.Q(target_stock__gte=models.F('minimum_stock')),
                name='branch_stock_target_at_least_minimum',
            ),
        ]
        indexes = [
            models.Index(fields=['branch', 'quantity']),
            models.Index(fields=['product', 'branch']),
        ]

    def __str__(self):
        return f"{self.product.name} @ {self.branch.name}: {self.quantity}"

    @property
    def needs_replenishment(self) -> bool:
        """At or below the branch minimum, with a minimum actually configured."""
        return self.minimum_stock > 0 and self.quantity <= self.minimum_stock

    @property
    def suggested_quantity(self) -> int:
        """
        Units to bring this branch back up to target. A SUGGESTION, never an order.

        Zero unless the branch is at or below its minimum: topping up a product
        that is comfortably stocked is not replenishment, it is tying up cash.
        """
        if not self.needs_replenishment:
            return 0
        return max(self.target_stock - self.quantity, 0)

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (self.branch_id and self.product_id):
            return
        if self.branch.company_id != self.product.company_id:
            raise ValidationError(
                {'product': 'El producto no pertenece a la empresa de esta sucursal.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class StockTransfer(models.Model):
    """
    A movement of stock from one branch to another, as a DOCUMENT.

    THE REASON THIS IS A MODEL AND NOT TWO UPDATES.
    `source -= q; destination += q` in one transaction is arithmetically
    correct and operationally useless: units are not teleported, they travel.
    Between dispatch and receipt they belong to neither branch's shelf, and the
    business needs to know they exist, who sent them and who has not yet
    confirmed arrival. A document holds that; two updates cannot.

    LIFECYCLE — stock moves at the EDGES, never on a status field:

        DRAFT ──dispatch──▶ IN_TRANSIT ──receive──▶ RECEIVED
          │                (source -q)              (dest +q)
          └──cancel──▶ CANCELLED

    Dispatch subtracts from the source. Receipt adds to the destination. There
    is deliberately NO write that does both: crediting the destination at
    dispatch would show stock in a shop that does not physically have it, and
    every stock count there would then be "wrong" by the contents of a van.
    """

    STATUS_DRAFT = 'draft'
    STATUS_IN_TRANSIT = 'in_transit'
    STATUS_RECEIVED = 'received'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Borrador'),
        (STATUS_IN_TRANSIT, 'En tránsito'),
        (STATUS_RECEIVED, 'Recibida'),
        (STATUS_CANCELLED, 'Anulada'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='stock_transfers',
    )
    source_branch = models.ForeignKey(
        Branch, on_delete=models.PROTECT, related_name='transfers_out',
    )
    destination_branch = models.ForeignKey(
        Branch, on_delete=models.PROTECT, related_name='transfers_in',
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True,
    )
    reason = models.TextField(blank=True)
    reference = models.CharField(max_length=120, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='transfers_created',
    )
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='transfers_dispatched',
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='transfers_received',
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='transfers_cancelled',
    )

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            # Stock cannot travel to where it already is, and a "transfer" that
            # did would produce a matching pair of movements that cancel out —
            # noise in the Kardex describing nothing.
            models.CheckConstraint(
                condition=~models.Q(source_branch=models.F('destination_branch')),
                name='transfer_source_differs_from_destination',
            ),
        ]
        indexes = [
            models.Index(fields=['company', '-created_at']),
            models.Index(fields=['source_branch', 'status']),
            models.Index(fields=['destination_branch', 'status']),
            models.Index(fields=['company', 'status']),
        ]

    def __str__(self):
        return (
            f"Transfer #{self.pk} {self.source_branch_id}→{self.destination_branch_id} "
            f"[{self.status}]"
        )

    @property
    def is_editable(self) -> bool:
        """Items may only change before anything physically moved."""
        return self.status == self.STATUS_DRAFT

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.source_branch_id and self.destination_branch_id:
            if self.source_branch_id == self.destination_branch_id:
                errors['destination_branch'] = (
                    'El origen y el destino no pueden ser la misma sucursal.'
                )
        if self.company_id:
            if self.source_branch_id and self.source_branch.company_id != self.company_id:
                errors['source_branch'] = 'La sucursal de origen no pertenece a esta empresa.'
            if (
                self.destination_branch_id
                and self.destination_branch.company_id != self.company_id
            ):
                errors['destination_branch'] = (
                    'La sucursal de destino no pertenece a esta empresa.'
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class StockTransferUnit(models.Model):
    """
    SERIAL-TRANSFER-01 — which device travels on which line of a transfer, how it was read at the origin and, at the
    destination, who read it again (ST-D2: nothing is received without reading every device).

    The line's `quantity` IS the number of these rows for a product counted by serial; the service keeps it. The same
    device may sit in two drafts: the first dispatch makes it IN_TRANSIT and the second refuses it under the lock.
    """

    class Method(models.TextChoices):
        SCANNER = 'scanner', 'Lector'
        MANUAL = 'manual', 'Ingreso manual'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    transfer = models.ForeignKey('store.StockTransfer', on_delete=models.PROTECT, related_name='unit_rows')
    item = models.ForeignKey('store.StockTransferItem', on_delete=models.CASCADE, related_name='unit_rows')
    unit = models.ForeignKey('store.StockUnit', on_delete=models.PROTECT, related_name='transfer_rows')
    method = models.CharField(max_length=16, choices=Method.choices)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='+')
    added_at = models.DateTimeField(auto_now_add=True)
    received_method = models.CharField(max_length=16, choices=Method.choices, blank=True, default='', db_default='')
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.UniqueConstraint(fields=['transfer', 'unit'], name='unique_unit_per_transfer'),
        ]
        indexes = [models.Index(fields=['unit', 'transfer'], name='transfer_unit_history_idx')]

    def __str__(self):
        return f'Transferencia #{self.transfer_id} · equipo #{self.unit_id}'


class StockTransferItem(models.Model):
    """One product line of a transfer. Quantities are fixed once dispatched."""

    transfer = models.ForeignKey(
        StockTransfer, on_delete=models.CASCADE, related_name='items',
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='transfer_items',
    )
    quantity = models.PositiveIntegerField()

    class Meta:
        ordering = ['product__name']
        constraints = [
            models.UniqueConstraint(
                fields=['transfer', 'product'], name='unique_product_per_transfer',
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name='transfer_item_quantity_positive',
            ),
        ]

    def __str__(self):
        return f"{self.quantity} x {self.product.name}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (self.transfer_id and self.product_id):
            return
        if self.product.company_id != self.transfer.company_id:
            raise ValidationError(
                {'product': 'El producto no pertenece a la empresa de esta transferencia.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class InventoryCount(models.Model):
    """
    A physical stock count of one branch.

    THE CONCURRENCY PROBLEM THIS MODEL IS SHAPED AROUND.
    Counting is not instantaneous. Somebody walks the shelves for an hour while
    the shop keeps selling, and every sale is recorded in the Kardex as it
    happens. So each item keeps THREE numbers, not two:

        theoretical_at_start    what the system said when counting began
        physical_quantity       what the person actually found
        theoretical_at_approval what the system says at the moment of approval,
                                re-read under lock — evidence only

    The correction applied is the DISCREPANCY THE COUNT DISCOVERED,
    `physical - theoretical_at_start`, added as a delta to the current stock —
    never `physical - theoretical_at_approval`. That second form telescopes to
    `current + (physical - current) = physical`, overwriting the shelf to the
    count's photograph and discarding the sales and receipts recorded during the
    count: a sale would be un-sold and its units invented back, a receipt
    destroyed (ERP-1 · INV-02). theoretical_at_approval is kept because an
    auditor needs to see what the system claimed at approval; the arithmetic
    does not use it.
    """

    STATUS_DRAFT = 'draft'
    STATUS_COUNTING = 'counting'
    STATUS_REVIEW = 'review'
    STATUS_APPROVED = 'approved'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Borrador'),
        (STATUS_COUNTING, 'En conteo'),
        (STATUS_REVIEW, 'En revisión'),
        (STATUS_APPROVED, 'Aprobado'),
        (STATUS_CANCELLED, 'Anulado'),
    ]
    # Statuses from which approval is possible. A draft with no counted items is
    # not a count, and an approved one is finished.
    APPROVABLE_STATUSES = frozenset([STATUS_COUNTING, STATUS_REVIEW])
    EDITABLE_STATUSES = frozenset([STATUS_DRAFT, STATUS_COUNTING, STATUS_REVIEW])
    OPEN_STATUSES = EDITABLE_STATUSES

    # MIGRATION-C. A `migration` count is the first, complete count of a branch
    # (docs/adr-migration-count.md): its lines are listed up front, every one has
    # to be counted or excluded with a reason, its counters stop writing at
    # `review`, and it is approved only from there. A `regular` count behaves as
    # it always did.
    KIND_REGULAR = 'regular'
    KIND_MIGRATION = 'migration'
    KIND_CHOICES = [
        (KIND_REGULAR, 'Ordinario'),
        (KIND_MIGRATION, 'Migración'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='inventory_counts',
    )
    branch = models.ForeignKey(
        Branch, on_delete=models.PROTECT, related_name='inventory_counts',
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True,
    )
    reason = models.TextField(blank=True)
    # `db_default`: the previous release inserts counts without this column.
    kind = models.CharField(
        max_length=16, choices=KIND_CHOICES, default=KIND_REGULAR, db_default=KIND_REGULAR,
    )
    # The products import whose reconciled catalogue (and old quantities, as a
    # reference only) this migration count was opened from (MIGRATION-B).
    source_job = models.ForeignKey(
        'store.BulkImportJob', null=True, blank=True, on_delete=models.PROTECT,
        related_name='inventory_counts',
    )
    counting_started_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='inventory_counts_submitted',
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='inventory_counts_created',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='inventory_counts_approved',
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='inventory_counts_cancelled',
    )

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['company', '-created_at']),
            models.Index(fields=['branch', 'status']),
            models.Index(fields=['company', 'status']),
        ]
        constraints = [
            # One open migration count per branch: two would each list the whole
            # shelf and each correct the same discrepancy (ADR §7).
            models.UniqueConstraint(
                fields=['branch'],
                condition=models.Q(kind='migration', status__in=['draft', 'counting', 'review']),
                name='one_open_migration_count_per_branch',
            ),
        ]

    def __str__(self):
        return f"Count #{self.pk} @ {self.branch_id} [{self.status}]"

    @property
    def is_editable(self) -> bool:
        return self.status in self.EDITABLE_STATUSES

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.company_id and self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError(
                {'branch': 'La sucursal no pertenece a la empresa de este recuento.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class InventoryCountItem(models.Model):
    """
    One product counted in one InventoryCount.

    `physical_quantity` is null until somebody actually counts it — which is not
    the same as counting zero. A product nobody reached must not be treated as
    "we have none of these" and written down to zero at approval; those items
    are skipped, and the count says how many were left uncounted.
    """

    count = models.ForeignKey(
        InventoryCount, on_delete=models.CASCADE, related_name='items',
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='count_items',
    )
    # MIGRATION-C — THE SNAPSHOT IS TAKEN ON OBSERVING, not on listing. Null
    # until the line's first quantity; then, under the BranchStock lock, the
    # stock and the highest Kardex id of the pair (`snapshot_movement_id`). Every
    # later entry moves `last_entry_movement_id`. A movement of the pair with an
    # id in (snapshot, last_entry] happened WHILE the line was being observed:
    # the line is ambiguous (docs/adr-migration-count.md §3.2).
    theoretical_at_start = models.IntegerField(null=True, blank=True)
    physical_quantity = models.PositiveIntegerField(null=True, blank=True)
    theoretical_at_approval = models.IntegerField(null=True, blank=True)
    difference = models.IntegerField(null=True, blank=True)
    note = models.CharField(max_length=250, blank=True)
    # The old system's quantity (MIGRATION-B). A reference: never applied, never
    # the counted value.
    reference_quantity = models.PositiveIntegerField(null=True, blank=True)
    snapshot_movement_id = models.BigIntegerField(null=True, blank=True)
    last_entry_movement_id = models.BigIntegerField(null=True, blank=True)
    first_counted_at = models.DateTimeField(null=True, blank=True)
    last_counted_at = models.DateTimeField(null=True, blank=True)
    counted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='inventory_count_items_counted',
    )
    excluded = models.BooleanField(default=False, db_default=False)
    exclusion_reason = models.CharField(max_length=250, blank=True, default='', db_default='')
    # Why the last entry was a `correction` of the same observation (who: counted_by).
    entry_note = models.CharField(max_length=250, blank=True, default='', db_default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['product__name']
        constraints = [
            models.UniqueConstraint(
                fields=['count', 'product'], name='unique_product_per_count',
            ),
        ]
        indexes = [models.Index(fields=['count', 'product'])]

    def __str__(self):
        return f"{self.product.name}: {self.physical_quantity}"

    @property
    def is_counted(self) -> bool:
        return self.physical_quantity is not None

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (self.count_id and self.product_id):
            return
        if self.product.company_id != self.count.company_id:
            raise ValidationError(
                {'product': 'El producto no pertenece a la empresa de este recuento.'}
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# SaaS Phase 3 — company configuration and branding
# ---------------------------------------------------------------------------

def validate_hex_color(value):
    """
    Accept `#RRGGBB` and nothing else.

    A colour configured by a tenant ends up inside a `style` attribute and a CSS
    custom property. Anything richer than six hex digits — `url(...)`, `var(...)`,
    a `javascript:` scheme, a closing brace that escapes the rule — is a CSS
    injection with a colour picker in front of it. Six hex digits cannot express
    any of those, which is the whole reason the format is this narrow.
    """
    import re

    from django.core.exceptions import ValidationError

    if not value:
        return
    if not re.fullmatch(r'#[0-9A-Fa-f]{6}', str(value)):
        raise ValidationError(
            'El color debe tener el formato #RRGGBB (por ejemplo #1A1A1A).'
        )


def validate_timezone_name(value):
    """Accept a real IANA zone name (`America/Lima`), never arbitrary text."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from django.core.exceptions import ValidationError

    if not value:
        return
    try:
        ZoneInfo(str(value))
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise ValidationError(
            f'"{value}" no es una zona horaria IANA válida (ejemplo: America/Lima).'
        )


def validate_whatsapp_number(value):
    """
    Digits only, with the country code and no `+`.

    Stored as digits rather than as a finished `https://wa.me/...` link on
    purpose: a URL field is a place to put any URL, and this one is rendered as
    an anchor in emails that customers open. Digits cannot carry a scheme.
    """
    import re

    from django.core.exceptions import ValidationError

    if not value:
        return
    if not re.fullmatch(r'\d{8,15}', str(value)):
        raise ValidationError(
            'El número de WhatsApp debe contener solo dígitos, incluido el código '
            'de país y sin el signo "+" (ejemplo: 51987654321).'
        )


def validate_unit_code_prefix(value):
    """LABEL-02 — the prefix of a device's internal code: 1 to 4 capital letters (A–Z)."""
    from django.core.exceptions import ValidationError

    if not re.fullmatch(r'[A-Z]{1,4}', str(value or '')):
        raise ValidationError(
            'El prefijo del código interno de equipos lleva de 1 a 4 letras mayúsculas (A–Z), '
            'sin dígitos ni signos.'
        )


class CompanyLabelSettings(models.Model):
    """
    LABEL-02 — how one company identifies its devices on paper (docs/adr-inventory-labels.md D4, D6).

    Absent row = the defaults below; the row is written the first time somebody
    with `company.manage` changes something (`unit_codes.update_settings`).

    `device_symbol` is HALF of the decision to print an IMEI. The other half is
    the person holding `inventory.labels.sensitive`; both, or the commercial
    label carries the internal `label_code` and no IMEI
    (`unit_codes.device_label_access`). `internal` is every company's default:
    printing the IMEI is one owner's choice, not a platform rule.

    `unit_code_prefix` only affects codes assigned AFTER it changes: a code
    already on a sticker is never regenerated.
    """

    DEVICE_SYMBOL_INTERNAL = 'internal'
    DEVICE_SYMBOL_IMEI1 = 'imei1'
    DEVICE_SYMBOL_CHOICES = [
        (DEVICE_SYMBOL_INTERNAL, 'Código interno del equipo'),
        (DEVICE_SYMBOL_IMEI1, 'IMEI 1 (requiere permiso de datos sensibles)'),
    ]
    DEFAULT_UNIT_CODE_PREFIX = 'U'
    #: #178 review — the prefix a company WITHOUT a settings row uses when its
    #: product-code prefix is already `U` (possible only for a series set before
    #: the two were kept apart). Deterministic, never the product prefix.
    FALLBACK_UNIT_CODE_PREFIX = 'D'

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='label_settings')
    unit_code_prefix = models.CharField(
        max_length=4, default=DEFAULT_UNIT_CODE_PREFIX, validators=[validate_unit_code_prefix],
    )
    device_symbol = models.CharField(
        max_length=16, choices=DEVICE_SYMBOL_CHOICES, default=DEVICE_SYMBOL_INTERNAL,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'configuración de etiquetas'
        verbose_name_plural = 'configuraciones de etiquetas'

    def __str__(self):
        return f'Etiquetas de {self.company_id}'

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        try:
            validate_unit_code_prefix(self.unit_code_prefix)
        except ValidationError as exc:
            errors['unit_code_prefix'] = exc.messages
        if self.device_symbol not in dict(self.DEVICE_SYMBOL_CHOICES):
            errors['device_symbol'] = ['Elige el código interno o el IMEI 1.']
        if 'unit_code_prefix' not in errors and self.company_id:
            product_prefix = stored_product_code_prefix(self.company_id)
            if product_prefix.upper() == self.unit_code_prefix:
                errors['unit_code_prefix'] = [
                    f'«{self.unit_code_prefix}» ya es el prefijo de los códigos de producto: usa otro, '
                    'para que nadie confunda un equipo con un producto.'
                ]
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


def _document_design_check(problem: str):
    from django.core.exceptions import ValidationError

    if problem:
        raise ValidationError(problem)


def _document_text(field: str, value):
    """DOC-DESIGN-03/04: a design text (`document_design.design_text_problem`): printable, bounded, no fiscal name."""
    from .document_design import design_text_problem

    _document_design_check(design_text_problem(field, value))


def validate_document_footer_text(value):
    _document_text('footer_text', value)


def validate_document_thank_you(value):
    _document_text('thank_you_message', value)


def validate_document_post_sale(value):
    _document_text('post_sale_message', value)


def validate_document_commercial(value):
    _document_text('commercial_message', value)


def validate_document_warranty_summary(value):
    _document_text('warranty_summary', value)


def validate_document_title(value):
    """DOC-DESIGN-04: the title of the sales note; never the name of a fiscal document."""
    _document_text('document_title', value)


def validate_document_block_order(value):
    """DOC-DESIGN-04: `customer,sale,…`, each informative block once."""
    from .document_design import block_order_problem

    _document_design_check(block_order_problem(str(value).split(',')))


def validate_document_logo_a4_width(value):
    from .document_design import LOGO_A4_WIDTH_MM, width_problem

    _document_design_check(width_problem(value, LOGO_A4_WIDTH_MM))


def validate_document_logo_ticket_width(value):
    from .document_design import LOGO_TICKET_WIDTH_MM, width_problem

    _document_design_check(width_problem(value, LOGO_TICKET_WIDTH_MM))


class CompanyDocumentDesign(models.Model):
    """
    DOC-DESIGN-03 — how one company's INTERNAL papers look (sales note A4 and
    80 mm, order receipt, thermal print). `store.document_design` reads it.

    ABSENT ROW = THE DEFAULTS: the papers say what they said before this model
    existed — the same lines, the same contact data, no footer, no message.
    What DOC-DESIGN-03 changed for everybody is only the typography (the
    80 mm ticket's larger type, the A4's legibility tweaks), not the content.
    Reading never writes; the row is created the first time somebody with
    `company.manage` changes something.

    PRESENTATION ONLY. Nothing here is a copy of fiscal or identity data: the
    contact switches choose which of the company's EXISTING fields (phone,
    e-mail, address, web) the header prints. The e-mail on the 80 mm ticket and
    the thermal print is a switch of its own (`show_email_on_roll`, off): those
    papers never carried it, and printing it is the company's choice. Amounts, tax id, legal name,
    numbers and legends (`document_legends`) are not options.

    NOT APPLIED TO BOLETAS NOR FACTURAS. Whether a fiscal representation may use
    a per-company design, and whether it must be frozen at emission, is
    pending a decision of the owner and the accountant.

    `thank_you_message` is EMPTY for every company: a platform default would
    print one shop's sentence on every other shop's paper.

    DOC-DESIGN-04 (migration 0177, columns only, each with a database default
    that prints what the paper printed): the sales note's title, the logo in
    millimetres per format and its alignment, the switches of its optional
    data, the post-sale and commercial messages, the warranty presentation, the
    tax breakdown, density, the emphasis of the total and the order of the
    informative blocks. The legal identification of the paper is none of them.
    """

    ALIGN_CHOICES = [('left', 'Izquierda'), ('center', 'Centro'), ('right', 'Derecha')]
    WARRANTY_MODE_CHOICES = [('full', 'Texto completo'), ('summary', 'Resumen y enlace')]
    TAX_BREAKDOWN_CHOICES = [('detailed', 'Detallado'), ('summary', 'Resumido'), ('hidden', 'Oculto')]
    DENSITY_CHOICES = [('compact', 'Compacto'), ('normal', 'Normal'), ('airy', 'Amplio')]
    BLOCK_CHOICES = [
        ('customer', 'Cliente'), ('sale', 'Datos de la venta'), ('notes', 'Observaciones'),
        ('warranty', 'Garantía'), ('thank_you', 'Mensaje de agradecimiento'),
        ('post_sale', 'Mensaje posventa'), ('commercial', 'Mensaje comercial'),
    ]
    DEFAULT_BLOCK_ORDER = 'customer,sale,notes,warranty,thank_you,post_sale,commercial'

    LOGO_SMALL = 'small'
    LOGO_MEDIUM = 'medium'
    LOGO_LARGE = 'large'
    LOGO_SIZE_CHOICES = [
        (LOGO_SMALL, 'Pequeño'),
        (LOGO_MEDIUM, 'Mediano'),
        (LOGO_LARGE, 'Grande'),
    ]

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='document_design')
    logo_size = models.CharField(max_length=8, choices=LOGO_SIZE_CHOICES, default=LOGO_MEDIUM)
    show_phone = models.BooleanField(default=True)
    show_email = models.BooleanField(default=True)
    show_address = models.BooleanField(default=True)
    show_website = models.BooleanField(default=False)
    show_email_on_roll = models.BooleanField(default=False)
    footer_text = models.CharField(max_length=200, blank=True, default='',
                                   validators=[validate_document_footer_text])
    thank_you_message = models.CharField(max_length=300, blank=True, default='',
                                         validators=[validate_document_thank_you])
    hide_zero_columns = models.BooleanField(default=False)
    # DOC-DESIGN-04 -----------------------------------------------------------
    document_title = models.CharField(max_length=40, default='Nota de venta', db_default='Nota de venta',
                                      validators=[validate_document_title])
    logo_a4_width_mm = models.PositiveSmallIntegerField(default=0, db_default=0,
                                                        validators=[validate_document_logo_a4_width])
    logo_ticket_width_mm = models.PositiveSmallIntegerField(default=0, db_default=0,
                                                            validators=[validate_document_logo_ticket_width])
    logo_a4_align = models.CharField(max_length=8, choices=ALIGN_CHOICES, default='left', db_default='left')
    logo_ticket_align = models.CharField(max_length=8, choices=ALIGN_CHOICES, default='center',
                                         db_default='center')
    show_seller = models.BooleanField(default=True, db_default=True)
    show_order = models.BooleanField(default=True, db_default=True)
    show_channel = models.BooleanField(default=True, db_default=True)
    show_requested_receipt = models.BooleanField(default=True, db_default=True)
    show_counts = models.BooleanField(default=True, db_default=True)
    show_amount_words = models.BooleanField(default=True, db_default=True)
    show_customer_contact = models.BooleanField(default=True, db_default=True)
    show_delivery_address = models.BooleanField(default=True, db_default=True)
    post_sale_message = models.CharField(max_length=400, blank=True, default='', db_default='',
                                         validators=[validate_document_post_sale])
    commercial_message = models.CharField(max_length=300, blank=True, default='', db_default='',
                                          validators=[validate_document_commercial])
    warranty_summary = models.CharField(max_length=300, blank=True, default='', db_default='',
                                        validators=[validate_document_warranty_summary])
    warranty_mode = models.CharField(max_length=8, choices=WARRANTY_MODE_CHOICES, default='full',
                                     db_default='full')
    tax_breakdown_mode = models.CharField(max_length=8, choices=TAX_BREAKDOWN_CHOICES, default='detailed',
                                          db_default='detailed')
    density = models.CharField(max_length=8, choices=DENSITY_CHOICES, default='normal', db_default='normal')
    emphasize_total = models.BooleanField(default=True, db_default=True)
    block_order = models.CharField(max_length=120, default=DEFAULT_BLOCK_ORDER, db_default=DEFAULT_BLOCK_ORDER,
                                   validators=[validate_document_block_order])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'diseño de documentos'
        verbose_name_plural = 'diseños de documentos'

    def __str__(self):
        return f'Diseño de documentos de {self.company_id}'


def stored_product_code_prefix(company_id) -> str:
    """The prefix of the company's product-code series as STORED, or LABEL-01's seed `P` if it has none."""
    return (InternalSequence.objects.filter(
        company_id=company_id, branch__isnull=True, document_type=InternalSequence.DOCUMENT_PRODUCT_CODE,
    ).values_list('prefix', flat=True).first()) or 'P'


def unit_code_prefix_for(company_id, *, product_prefix: str | None = None) -> str:
    """
    LABEL-02 · #178 review — the prefix a device's internal code takes in a company.

    Its settings row's, if it has one. Without one, `U` — unless the product
    codes already use `U`, then `D`: the two never coincide, and the choice is
    deterministic. (A stored row equal to the product prefix cannot be saved;
    `unit_codes.unit_prefix` refuses a reception if one is found anyway.)
    """
    stored = CompanyLabelSettings.objects.filter(company_id=company_id).values_list(
        'unit_code_prefix', flat=True).first()
    if stored:
        return stored
    product_prefix = (product_prefix if product_prefix is not None
                      else stored_product_code_prefix(company_id)).upper()
    if product_prefix == CompanyLabelSettings.DEFAULT_UNIT_CODE_PREFIX:
        return CompanyLabelSettings.FALLBACK_UNIT_CODE_PREFIX
    return CompanyLabelSettings.DEFAULT_UNIT_CODE_PREFIX


class CompanySettings(models.Model):
    """
    Everything a company can configure about how it presents itself.

    WHY A SEPARATE MODEL AND NOT MORE COLUMNS ON `Company`
    ------------------------------------------------------
    `Company` is STRUCTURAL: who this tenant is to the platform. Its `slug` is
    routing, its `is_active` decides whether the business can transact, and both
    are platform-operator decisions. This model is OPERATIONAL: what the business
    looks like and how it talks to its customers, edited by the business itself.

    Keeping them apart means the endpoint a company administrator uses cannot
    reach `slug` or `is_active` at all — not because a serializer remembers to
    exclude them, but because they are not in the table it writes.

    WHAT IS DELIBERATELY *NOT* HERE
    -------------------------------
      - `name`, `legal_name`, `tax_id` — they already exist on `Company`.
        Duplicating them as `public_name` and friends would create two answers to
        "what is this business called" with no rule for which wins. Where a
        distinction is genuinely needed later, it can be added then, with the
        rule written down.
      - SMTP credentials, API keys, any secret. Transport stays in the
        platform's environment. A tenant-editable table is the wrong place for a
        password, and no UI here should ever ask for one.
      - Series and correlativos. That is Phase 2E, and this model is where its
        configuration will land.
    """

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name='settings',
    )

    # --- Contact, as customers see it ------------------------------------
    contact_email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    whatsapp_number = models.CharField(
        max_length=20, blank=True, validators=[validate_whatsapp_number],
        help_text='Solo dígitos, con código de país y sin "+". Ej: 51987654321',
    )
    website_url = models.URLField(max_length=300, blank=True)
    # Two social links, not a generic list. A JSON blob of arbitrary
    # network/URL pairs would be a place to put anything, rendered as an anchor
    # in a public footer; two URLFields are validated by Django and are what the
    # footer actually renders.
    facebook_url = models.URLField(max_length=300, blank=True)
    instagram_url = models.URLField(max_length=300, blank=True)
    legal_address = models.CharField(max_length=300, blank=True)
    city = models.CharField(max_length=120, blank=True)
    country_code = models.CharField(max_length=2, blank=True, default='')

    # --- Branding ---------------------------------------------------------
    #
    # Six colours, each mapping to exactly one CSS custom property the storefront
    # already consumes. A seventh with no component reading it would be a field
    # nobody fills and nobody notices is empty.
    # M12E — `CharField`, no `URLField`, y el cambio corrige un defecto real.
    #
    # Estas rutas son SERVIDAS POR EL FRONTEND: `/assets/branding/logo.png`. Una
    # URL absoluta convertiría un cambio de host —desarrollo, staging,
    # producción— en un logo roto, así que lo correcto es relativo. Pero un
    # `URLField` rechaza exactamente eso: `save()` no llama a `full_clean()`, de
    # modo que el valor persistía y era el siguiente formulario de configuración
    # el que fallaba, sobre un campo que nadie había tocado.
    #
    # Ampliar a `CharField` no rompe a nadie: una URL absoluta sigue cabiendo.
    logo_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )

    # --- M12E — variantes por contraste -----------------------------------
    #
    # DEJÓ DE SER DEUDA TEÓRICA. Un logo negro sobre una cabecera negra es
    # invisible, y eso no se arregla haciéndolo más grande: se arregla con la
    # versión cromática que el manual del tenant autorice.
    #
    # CUATRO CAMPOS, NO UNO CON LÓGICA. El componente pregunta «horizontal,
    # sobre oscuro» y recibe una URL o nada. No invierte, no recolorea y no
    # adivina: no sabemos la geometría ni los colores del logo de un tenant
    # arbitrario, y un `filter: invert(1)` sobre un logotipo ajeno produce
    # basura con la misma confianza con la que produciría un acierto.
    #
    # Vacío es una respuesta válida y significa «no tengo esta variante». El
    # consumidor cae al nombre de la empresa antes que dibujar algo ilegible.
    logo_on_light_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )
    logo_on_dark_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )
    logo_horizontal_on_light_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )
    logo_horizontal_on_dark_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )

    # --- M12F — isotipo ----------------------------------------------------
    #
    # El isotipo es RECURSO AUXILIAR AUTORIZADO, no un logotipo recortado. Existe
    # como campo propio porque en 320 px un lockup horizontal de 220 px no cabe
    # junto al carrito, el tema y el menú — y la salida no es aplastarlo, que es
    # una de las alteraciones que el manual prohíbe, sino usar la pieza que el
    # manual ya diseñó para ese tamaño.
    #
    # DOS CAMPOS, POR CONTRASTE, igual que los cuatro de arriba. Un isotipo
    # blanco sobre cabecera clara es el mismo defecto que abrió M12E.
    logo_isotype_on_light_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )
    logo_isotype_on_dark_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )

    # --- Logotipo de los comprobantes -------------------------------------
    #
    # UNO, y sobre papel blanco: aquí no hay contraste que elegir. Tiene que ser
    # una imagen subida por la tienda (`/api/storefront/images/<id>`), porque el
    # servidor necesita sus bytes para dibujarla en el PDF y para congelar una
    # copia con cada comprobante; los logotipos de arriba son rutas que sirve
    # el frontend y el backend no puede leer.
    document_logo_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )

    # --- M12E — tema claro ------------------------------------------------
    #
    # Los seis campos de arriba se diseñaron cuando el storefront tenía UN tema,
    # y describen el OSCURO. Fingir que ya resuelven claro/oscuro sería quedarse
    # con un tema claro que hereda un fondo negro.
    #
    # DOS CAMPOS, NO SEIS. El texto y el borde de un tema claro se derivan del
    # fondo con contraste garantizado; `primary` y `accent` son identidad y
    # valen en los dos temas. Añadir seis columnas de las que cuatro nadie
    # rellenaría sería ancho de esquema por simetría.
    #
    # Vacíos significa «no tengo tema claro propio», y entonces se usa un claro
    # NEUTRO de plataforma — nunca el de otra empresa.
    light_background_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )
    light_surface_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )
    primary_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )
    accent_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )
    background_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )
    surface_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )
    text_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )
    border_color = models.CharField(
        max_length=7, blank=True, validators=[validate_hex_color],
    )

    # --- Internal document numbering (Phase 2E) --------------------------
    #
    # WHERE THE SCOPE LIVES, AND WHY IT IS HERE RATHER THAN ON THE SERIES.
    #
    # It is a POLICY — "this business numbers per company" or "per branch" — not
    # a counter, so it does not belong on a row that is locked during every
    # issuance. Making it explicit rather than inferring it from which sequence
    # rows exist matters for the same reason `branch_access_mode` is explicit:
    # the presence of a branch row cannot distinguish a deliberate choice from a
    # leftover, and guessing wrong here silently splits or merges a company's
    # numbering.
    #
    # ONE COLUMN, ONE DOCUMENT TYPE, on purpose. This phase implements sales
    # notes and nothing else; a generic policy table for document types that do
    # not exist would be scaffolding around an empty room. When a second type
    # arrives, that phase decides whether to add a column or generalise — with a
    # real second case to design against.
    SEQUENCE_SCOPE_COMPANY = 'company'
    SEQUENCE_SCOPE_BRANCH = 'branch'
    SEQUENCE_SCOPE_CHOICES = [
        (SEQUENCE_SCOPE_COMPANY, 'Una numeración para toda la empresa'),
        (SEQUENCE_SCOPE_BRANCH, 'Una numeración por sucursal'),
    ]
    sales_note_sequence_scope = models.CharField(
        max_length=16, choices=SEQUENCE_SCOPE_CHOICES, default=SEQUENCE_SCOPE_COMPANY,
    )

    # --- Business ---------------------------------------------------------
    timezone = models.CharField(
        max_length=64, blank=True, validators=[validate_timezone_name],
        help_text='Zona horaria IANA. Ej: America/Lima',
    )
    # READ-ONLY IN THE UI, AND THAT IS THE POINT.
    #
    # The value is stored so the model is ready for multi-currency, but checkout
    # charges through the gateway in a single currency configured at the platform
    # level. A settings screen that let a tenant pick USD while the gateway billed PEN
    # would be a lie with a dropdown on it. See docs/saas-multiempresa.md.
    currency = models.CharField(max_length=3, blank=True, default='PEN')

    # --- Commercial policies ---------------------------------------------
    #
    # Plain text, escaped wherever it is rendered. Not HTML: this string reaches
    # customer inboxes, and accepting markup would make every tenant's settings
    # form an HTML-injection vector into other people's email clients.
    warranty_policy_text = models.TextField(blank=True, max_length=2000)
    warranty_policy_url = models.URLField(max_length=300, blank=True)
    # USED-READY-01 — the days of warranty a used device of THIS company carries when its own record says none
    # (`StockUnit.warranty_days`). NULL: no number; the shop shows its warranty policy text. Never a platform value.
    used_warranty_days = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(3650)],
    )
    terms_url = models.URLField(max_length=300, blank=True)
    privacy_url = models.URLField(max_length=300, blank=True)

    # --- Internal notifications ------------------------------------------
    #
    # WHERE THIS COMPANY'S NEW-SALE ALERTS GO. Before Phase 3 there was one
    # platform-wide address, which meant a second tenant's sales would have been
    # announced in the pilot's inbox — customer names, phone numbers and all.
    # Empty means no notification is sent, and that is the safe answer: silence
    # is recoverable, a leak is not.
    order_notification_email = models.EmailField(blank=True)
    # FISCAL-MAIL-COPY — where an internal copy of each settled electronic document of THIS company
    # goes (XML, PDF, CDR). Empty: no copy is sent. Never a customer's address, never another company's,
    # never public (`build_storefront_config_payload` does not carry it).
    # `db_default`: the previous release (code-only rollback) inserts settings rows without this column.
    fiscal_copy_email = models.EmailField(blank=True, default='', db_default='')
    #: When `fiscal_copy_email` was last changed through the settings screen. The catch-up of
    #: `send_fiscal_copies` never mails a document settled before it (no years of history on day one).
    #: NULL (never changed there, or changed in the Django admin): only the last few days are caught up.
    fiscal_copy_email_set_at = models.DateTimeField(null=True, blank=True)

    # M12B — may a device leave the shop with a balance outstanding?
    #
    # FALSE BY DEFAULT, and that is a compatibility decision rather than a
    # product opinion. M12 shipped delivery with no payment concept at all, so
    # every existing tenant has been handing devices back without one; flipping
    # this on for them would break a flow they use today, retroactively, for a
    # rule nobody asked them about. A shop that wants the gate turns it on.
    #
    # The gate is enforced SERVER-SIDE inside `deliver_repair`, not by hiding a
    # button. A client that never learned about the policy still cannot deliver
    # an unpaid device in a tenant that switched it on.
    require_service_payment_before_delivery = models.BooleanField(default=False)

    # CLIENT-SEC-01 — reviewing an order before it leaves. BOTH OFF BY DEFAULT:
    # with these two as they are created, no checkout, payment or dispatch
    # behaves differently from the release before them.
    #
    # `risk_review_amount`: an order of this total or more is worth a second
    # look (`order_risk.SIGNAL_HIGH_AMOUNT`). Null is «no amount»: the signal is
    # off. It is the shop's own number — what is a large sale for one business
    # is an ordinary one for another.
    risk_review_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    # Whether an order waiting for its review may be sent or handed over.
    # False: the review is advice. True: «shipped» and «delivered» wait for
    # somebody to decide (`order_fulfillment_services`). `db_default` too: the
    # release before this column keeps inserting settings rows.
    hold_orders_pending_review = models.BooleanField(default=False, db_default=False)

    # INVENTORY-UNIFIED-01 — whether a product needs a picture to be PUBLISHED
    # IN BULK (the bulk action and the product load; `product_publication`).
    # OFF BY DEFAULT (owner's decision, 2026-10-13): being active, having a
    # price and a category is what the platform asks; a picture is asked only
    # by the company that turns this on. It gates nothing else — the product
    # form publishes as it always did. `db_default` too: the release before
    # this column keeps inserting settings rows while `migrate` runs.
    publication_requires_image = models.BooleanField(default=False, db_default=False)

    # MEDIA-OPT-01 (D-MED-3, docs/adr-media-retention.md §3) — how THIS company's public pictures are encoded: the
    # JPEG/WebP quality and the longest side, inside the platform's bounds (70–95, 1200–2400 px; the database repeats
    # them). NULL = the platform's (`storefront_media.DEFAULT_*`). Never an evidence: it has its own pipeline.
    image_quality = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(70), MaxValueValidator(95)])
    image_max_edge = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1200), MaxValueValidator(2400)])
    # MEDIA-OPT-01 · C+D (docs/adr-media-retention.md §4) — the COMMERCIAL photos of a used device once its sale
    # concluded. Off and empty as created: nothing is compacted or removed until the company says so (the pilot
    # writes 6 months in Configuración; never a platform value). `used_photo_legal_retention_months`: a legal or
    # contractual term; the longer of the two prevails. Evidence (a «Defecto» photo, service evidence, trade-in
    # photos, fiscal documents) is never touched by this policy.
    used_photo_compact_after_sale = models.BooleanField(default=False, db_default=False)
    used_photo_retention_months = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(120)])
    used_photo_legal_retention_months = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(240)])

    # DEVICE-COMMERCE-01 — owner's decision of 2026-10-15: how long the web
    # holds a device is the company's, per channel. The values as created are
    # the ones every shop had (15 in the cart, 45 once checked out, never past
    # 60 from when the cart took it). Bounds:
    #   * cart 5–60;
    #   * checkout 30–120 — never shorter than the gateway's form lifetime
    #     (`payments.micuentaweb.FORM_LIFETIME`, 30 min: until then a refused
    #     card can be retried under the same reference);
    #   * ceiling ≤ 240 and ≥ cart + 30, so a checkout made in the cart's last
    #     minute still gets the whole form lifetime.
    # A hold whose order has a payment the gateway may still confirm is not
    # released by these clocks at all (`unit_hold_services.payment_keeps_hold`).
    CART_HOLD_MIN_MINUTES, CART_HOLD_MAX_MINUTES = 5, 60
    CHECKOUT_HOLD_MIN_MINUTES, CHECKOUT_HOLD_MAX_MINUTES = 30, 120
    HOLD_CEILING_MAX_MINUTES = 240
    device_cart_hold_minutes = models.PositiveSmallIntegerField(
        default=15, db_default=15,
        validators=[MinValueValidator(CART_HOLD_MIN_MINUTES), MaxValueValidator(CART_HOLD_MAX_MINUTES)],
    )
    device_checkout_hold_minutes = models.PositiveSmallIntegerField(
        default=45, db_default=45,
        validators=[MinValueValidator(CHECKOUT_HOLD_MIN_MINUTES), MaxValueValidator(CHECKOUT_HOLD_MAX_MINUTES)],
    )
    device_hold_ceiling_minutes = models.PositiveSmallIntegerField(
        default=60, db_default=60,
        validators=[MinValueValidator(CART_HOLD_MIN_MINUTES + CHECKOUT_HOLD_MIN_MINUTES),
                    MaxValueValidator(HOLD_CEILING_MAX_MINUTES)],
    )
    # Owner's decision of 2026-10-15: the web may let the buyer choose the
    # supplier («Bajo pedido») while the shelf covers the line ONLY where the
    # company turns this on. Off as created: own stock first, never switched.
    web_on_order_over_stock = models.BooleanField(default=False, db_default=False)
    # FINANCIAL-CLOSURE (owner, 2026-10-16): a till sale older than this many
    # days is annulled only by a superior (`order_cancellation.superior_conditions`).
    # 0 = every till sale. Changing it takes `settings.manage` too.
    POS_CANCEL_SIMPLE_DAYS_MIN, POS_CANCEL_SIMPLE_DAYS_MAX = 0, 365
    pos_cancel_simple_days = models.PositiveSmallIntegerField(
        default=7, db_default=7,
        validators=[MinValueValidator(POS_CANCEL_SIMPLE_DAYS_MIN), MaxValueValidator(POS_CANCEL_SIMPLE_DAYS_MAX)],
    )
    # POST-DELIVERY-RETURN (owner, 2026-10-19, D5): a return registered more
    # than this many days after the goods were delivered takes a superior
    # (`order_returns.window_conditions`). 0 = every return. `settings.manage` too.
    RETURN_SIMPLE_DAYS_MIN, RETURN_SIMPLE_DAYS_MAX = 0, 365
    return_simple_days = models.PositiveSmallIntegerField(
        default=7, db_default=7,
        validators=[MinValueValidator(RETURN_SIMPLE_DAYS_MIN), MaxValueValidator(RETURN_SIMPLE_DAYS_MAX)],
    )
    # SUPPLY-MARGIN-01 (owner): «Precio sugerido: costo más margen configurable por empresa, presentado sólo como
    # propuesta revisable. No cambiar automáticamente los precios publicados.» The company's margin over a
    # supplier offer's agreed cost, and the step its suggestion is rounded UP to (`supplier_pricing`). NULL margin:
    # no suggestion anywhere. NULL step: to the cent. Read and changed only with `costs.view` (a suggestion
    # reveals the cost); changing them also takes `settings.manage`. Nothing ever writes a price from them.
    SUPPLIER_MARGIN_MIN, SUPPLIER_MARGIN_MAX = Decimal('0'), Decimal('500')
    SUPPLIER_ROUND_TO_MIN, SUPPLIER_ROUND_TO_MAX = 1, 100000
    supplier_margin_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(SUPPLIER_MARGIN_MIN), MaxValueValidator(SUPPLIER_MARGIN_MAX)],
    )
    supplier_price_round_to = models.PositiveIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(SUPPLIER_ROUND_TO_MIN), MaxValueValidator(SUPPLIER_ROUND_TO_MAX)],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'company settings'
        verbose_name_plural = 'company settings'
        constraints = [
            # SUPPLY-MARGIN-01: the API's bounds, again in the database (NULL passes: no margin, no step).
            models.CheckConstraint(
                condition=models.Q(supplier_margin_percent__gte=Decimal('0'),
                                   supplier_margin_percent__lte=Decimal('500')),
                name='companysettings_supplier_margin_0_500',
            ),
            models.CheckConstraint(
                condition=models.Q(supplier_price_round_to__gte=1, supplier_price_round_to__lte=100000),
                name='companysettings_supplier_round_to_positive',
            ),
            # MEDIA-OPT-01: the API's bounds, again in the database (NULL passes: the platform's encoding).
            models.CheckConstraint(
                condition=models.Q(image_quality__gte=70, image_quality__lte=95),
                name='companysettings_image_quality_70_95',
            ),
            models.CheckConstraint(
                condition=models.Q(image_max_edge__gte=1200, image_max_edge__lte=2400),
                name='companysettings_image_max_edge_1200_2400',
            ),
            models.CheckConstraint(
                condition=models.Q(used_photo_retention_months__gte=1, used_photo_retention_months__lte=120),
                name='companysettings_used_photo_retention_1_120',
            ),
            models.CheckConstraint(
                condition=models.Q(used_photo_legal_retention_months__gte=1,
                                   used_photo_legal_retention_months__lte=240),
                name='companysettings_used_photo_legal_retention_1_240',
            ),
        ]

    def __str__(self):
        return f"Settings({self.company.name})"

    def clean(self):
        """
        Run the field validators on every ORM write, not only on form input.

        `full_clean()` is not called by `save()`, so a validator attached to a
        field protects a serializer and a Django admin form and nothing else.
        Calling it here means a colour written by a management command or a data
        migration is checked too.
        """
        from django.core.exceptions import ValidationError

        errors = {}
        for field, validator in (
            ('primary_color', validate_hex_color),
            ('accent_color', validate_hex_color),
            ('background_color', validate_hex_color),
            ('surface_color', validate_hex_color),
            ('text_color', validate_hex_color),
            ('border_color', validate_hex_color),
            ('timezone', validate_timezone_name),
            ('whatsapp_number', validate_whatsapp_number),
            # M12E. Faltaban aquí, y ésa es la razón de que una ruta inválida
            # escrita por una migración de datos llegara a la base sin que nada
            # se quejara: un validador colgado del campo protege un serializador
            # y un formulario de admin, no una escritura por código.
            ('logo_url', validate_asset_url),
            ('logo_on_light_url', validate_asset_url),
            ('logo_on_dark_url', validate_asset_url),
            ('logo_horizontal_on_light_url', validate_asset_url),
            ('logo_horizontal_on_dark_url', validate_asset_url),
            ('logo_isotype_on_light_url', validate_asset_url),
            ('logo_isotype_on_dark_url', validate_asset_url),
            ('light_background_color', validate_hex_color),
            ('light_surface_color', validate_hex_color),
        ):
            try:
                validator(getattr(self, field))
            except ValidationError as exc:
                errors[field] = exc.messages
        errors.update(self.hold_minutes_errors(
            self.device_cart_hold_minutes, self.device_checkout_hold_minutes, self.device_hold_ceiling_minutes))
        if not (self.POS_CANCEL_SIMPLE_DAYS_MIN <= int(self.pos_cancel_simple_days)
                <= self.POS_CANCEL_SIMPLE_DAYS_MAX):
            errors['pos_cancel_simple_days'] = [
                f'Debe estar entre {self.POS_CANCEL_SIMPLE_DAYS_MIN} y {self.POS_CANCEL_SIMPLE_DAYS_MAX} días.']
        if not (self.RETURN_SIMPLE_DAYS_MIN <= int(self.return_simple_days) <= self.RETURN_SIMPLE_DAYS_MAX):
            errors['return_simple_days'] = [
                f'Debe estar entre {self.RETURN_SIMPLE_DAYS_MIN} y {self.RETURN_SIMPLE_DAYS_MAX} días.']
        if errors:
            raise ValidationError(errors)

    @classmethod
    def hold_minutes_errors(cls, cart, checkout, ceiling) -> dict:
        """DEVICE-COMMERCE-01 — the bounds of the three hold times, field by field."""
        errors = {}
        for field, value, low, high in (
            ('device_cart_hold_minutes', cart, cls.CART_HOLD_MIN_MINUTES, cls.CART_HOLD_MAX_MINUTES),
            ('device_checkout_hold_minutes', checkout, cls.CHECKOUT_HOLD_MIN_MINUTES, cls.CHECKOUT_HOLD_MAX_MINUTES),
            ('device_hold_ceiling_minutes', ceiling, cls.CART_HOLD_MIN_MINUTES + cls.CHECKOUT_HOLD_MIN_MINUTES,
             cls.HOLD_CEILING_MAX_MINUTES),
        ):
            if value is None or not low <= int(value) <= high:
                errors[field] = [f'Debe estar entre {low} y {high} minutos.']
        if not errors and int(ceiling) < int(cart) + cls.CHECKOUT_HOLD_MIN_MINUTES:
            errors['device_hold_ceiling_minutes'] = [
                f'Debe ser al menos el tiempo del carrito más {cls.CHECKOUT_HOLD_MIN_MINUTES} minutos '
                '(lo que vive el formulario de pago).']
        return errors

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# SaaS Phase 2E — internal document sequences
# ---------------------------------------------------------------------------

def validate_sequence_prefix(value):
    """
    Letters, digits, hyphen and underscore. Nothing else.

    This string is typed by a tenant and ends up in a PDF, in the internal UI,
    and — through `_safe_slug` — in a `Content-Disposition` header. The character
    set is therefore the smallest one that still expresses a real series name.

    `/` is DELIBERATELY EXCLUDED even though `NV/2026/` is a plausible
    convention. It is a path separator; allowing it would put `../` one typo away
    from a filename builder, and the convention buys nothing for an internal
    document. CR, LF, quotes, angle brackets and control characters are excluded
    for the same reason: header injection and markup are the two ways a string
    like this stops being a label.
    """
    import re

    from django.core.exceptions import ValidationError

    if value in (None, ''):
        return
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,12}', str(value)):
        raise ValidationError(
            'El prefijo solo admite letras, dígitos, guion y guion bajo, '
            'con un máximo de 12 caracteres.'
        )


class InternalSequence(models.Model):
    """
    A counter for one kind of INTERNAL document, owned by one company.

    WHAT WAS WRONG BEFORE
    ---------------------
    `SalesNote.number` was allocated with `MAX(number) + 1` over the whole table
    and protected by a GLOBAL unique constraint. Two consequences, both bad:

      - Company A issued NV-000001, company B got NV-000002, company A got
        NV-000003. Each tenant saw gaps it could not explain, because its
        numbering was interleaved with a stranger's.
      - The next value was recovered by PARSING a formatted string, so changing
        the prefix or the padding changed what "the last number" meant.

    A counter is a number. This model stores it as one.

    CONFIGURATION vs STATE
    ----------------------
      prefix, padding   configuration — how a number is DISPLAYED
      next_value        transactional state — the next ordinal to hand out

    They live in the same row because they are per-series, but only the second is
    written during an issuance, and issuance locks THIS row and nothing else.
    Locking `CompanySettings` instead would make two people issuing notes in
    different branches queue behind each other for no reason, and would block the
    whole company's configuration while a PDF number is allocated.

    SCOPE
    -----
    `branch IS NULL`  the company-level series. Always exists, created by
                      provisioning. Under company scope it is the counter; under
                      branch scope it is the TEMPLATE new branch series copy
                      their prefix and padding from.
    `branch` set      one series per branch, created on demand.

    Which one an issuance uses is decided by
    `CompanySettings.sales_note_sequence_scope` — never by which rows happen to
    exist, because "a branch row is present" cannot distinguish a deliberate
    choice from a leftover.
    """

    # A choice exists here only when the document it names exists. 2E shipped
    # one; M8 added the second when the technical-service domain arrived, which
    # is exactly the condition this comment has always stated. The rest of the
    # roadmap is still absent, and stays absent until its domain lands.
    DOCUMENT_SALES_NOTE = 'sales_note'
    DOCUMENT_REPAIR_ORDER = 'repair_order'
    # LABEL-01 — the code a product receives when it arrives with none
    # (`product_codes.ensure_code`). Always company scope; see the prefix rule
    # in `clean()` and `PRODUCT_CODE_MAX_LENGTH`.
    DOCUMENT_PRODUCT_CODE = 'product_code'
    # FINANCE-OBLIGATIONS-01 — the internal, non-sensitive reference of an
    # obligation (`OB-000123`): the one a message may carry. Not a document.
    DOCUMENT_FINANCE_OBLIGATION = 'finance_obligation'
    # SALES-QUOTE-01 — the commercial quote (`COT-000001`). Company scope; never
    # an F or B prefix (see `clean`): a quote is not a payment receipt.
    DOCUMENT_SALES_QUOTE = 'sales_quote'
    DOCUMENT_TYPE_CHOICES = [
        (DOCUMENT_SALES_NOTE, 'Nota de venta interna'),
        (DOCUMENT_REPAIR_ORDER, 'Orden de servicio técnico'),
        (DOCUMENT_PRODUCT_CODE, 'Código de producto'),
        (DOCUMENT_FINANCE_OBLIGATION, 'Obligación financiera'),
        (DOCUMENT_SALES_QUOTE, 'Cotización comercial'),
    ]

    MIN_PADDING = 1
    MAX_PADDING = 12

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='sequences',
    )
    branch = models.ForeignKey(
        Branch, null=True, blank=True, on_delete=models.PROTECT,
        related_name='sequences',
    )
    document_type = models.CharField(
        max_length=32, choices=DOCUMENT_TYPE_CHOICES, db_index=True,
    )

    prefix = models.CharField(
        max_length=12, blank=True, validators=[validate_sequence_prefix],
    )
    padding = models.PositiveSmallIntegerField(default=6)

    # THE COUNTER. A number, not a string to be parsed back.
    #
    # Monotonic and never recycled: a number handed out is spent, even if the
    # document it was going to identify was never created. Gaps are cheaper than
    # the alternative, which is two documents that once shared an identifier.
    next_value = models.PositiveBigIntegerField(default=1)

    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['company__name', 'document_type', 'branch__name']
        constraints = [
            # TWO CONDITIONAL UNIQUES, not one over (company, branch, type).
            #
            # In SQL, NULL is not equal to NULL, so a plain unique including
            # `branch` would let a company hold any number of company-level rows
            # for the same document type — exactly the row that must be unique.
            models.UniqueConstraint(
                fields=['company', 'document_type'],
                condition=models.Q(branch__isnull=True),
                name='unique_company_sequence_per_document',
            ),
            models.UniqueConstraint(
                fields=['company', 'branch', 'document_type'],
                condition=models.Q(branch__isnull=False),
                name='unique_branch_sequence_per_document',
            ),
            models.CheckConstraint(
                condition=models.Q(padding__gte=1) & models.Q(padding__lte=12),
                name='sequence_padding_within_range',
            ),
            models.CheckConstraint(
                condition=models.Q(next_value__gte=1),
                name='sequence_next_value_positive',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'document_type']),
            models.Index(fields=['branch', 'document_type']),
        ]

    def __str__(self):
        where = self.branch.name if self.branch_id else 'empresa'
        return f'{self.document_type} @ {self.company.name} ({where})'

    def format(self, value: int) -> str:
        """
        `NV-` + `42` padded to 6 → `NV-000042`.

        Used ONLY when a number is issued. A document already issued keeps the
        string it was given; re-rendering it from the current configuration would
        make a receipt printed last year change when somebody edits the prefix.
        """
        return f'{self.prefix}{str(int(value)).zfill(self.padding)}'

    @property
    def preview(self) -> str:
        """What the NEXT issued number would look like. Allocates nothing."""
        return self.format(self.next_value)

    @property
    def has_issued(self) -> bool:
        """
        Whether this series has ever handed out a number.

        Read from `next_value`, not by counting documents: a number spent by a
        rolled-back issuance is still spent, and the counter is the authority on
        that.
        """
        return self.next_value > 1

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.branch_id and self.company_id and self.branch.company_id != self.company_id:
            errors['branch'] = 'La sucursal no pertenece a la empresa de esta serie.'
        if not (self.MIN_PADDING <= (self.padding or 0) <= self.MAX_PADDING):
            errors['padding'] = (
                f'Los dígitos deben estar entre {self.MIN_PADDING} y {self.MAX_PADDING}.'
            )
        if (self.next_value or 0) < 1:
            errors['next_value'] = 'El próximo número debe ser 1 o mayor.'
        try:
            validate_sequence_prefix(self.prefix)
        except ValidationError as exc:
            errors['prefix'] = exc.messages
        # DOC-LEGEND-01: a sales note is never numbered like a factura (F) or a
        # boleta (B). Checked when the prefix is set or changed, not on every
        # save: a series already printing keeps numbering (`allocate` saves it).
        if (self.document_type == self.DOCUMENT_SALES_NOTE and 'prefix' not in errors
                and self.prefix != getattr(self, '_stored_prefix', object())):
            from .document_legends import sales_note_prefix_error

            message = sales_note_prefix_error(self.prefix)
            if message:
                errors['prefix'] = [message]
        # SALES-QUOTE-01: a quote is not a payment receipt either, so never F or B.
        if (self.document_type == self.DOCUMENT_SALES_QUOTE and 'prefix' not in errors
                and self.prefix != getattr(self, '_stored_prefix', object())):
            from .document_legends import quote_prefix_error

            message = quote_prefix_error(self.prefix)
            if message:
                errors['prefix'] = [message]
        if self.document_type == self.DOCUMENT_PRODUCT_CODE and 'prefix' not in errors:
            errors.update(_product_code_series_errors(self.prefix, self.padding))
        if (self.document_type == self.DOCUMENT_PRODUCT_CODE and 'prefix' not in errors
                and self.company_id and self.branch_id is None):
            # LABEL-02 · #178 review: never the prefix the company's DEVICE codes
            # use (computed from the product prefix as stored, before this change).
            stored = (InternalSequence.objects.filter(pk=self.pk).values_list('prefix', flat=True).first()
                      if self.pk else None)
            unit_prefix = unit_code_prefix_for(self.company_id, product_prefix=stored or 'P')
            if (self.prefix or '').upper() == unit_prefix:
                errors['prefix'] = [
                    f'«{self.prefix}» es el prefijo de los códigos internos de equipos: usa otro, '
                    'para que nadie confunda un producto con un equipo.'
                ]
        if errors:
            raise ValidationError(errors)

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        # The prefix as stored, so `clean` can tell a change from a re-save.
        instance._stored_prefix = instance.__dict__.get('prefix')
        return instance

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
        self._stored_prefix = self.prefix


# LABEL-01 — what a GENERATED product code may look like. It is printed as a
# Code 128 on a 30x20 mm label and typed by people, so:
#   * only A-Z and 0-9: no lower case (Caps Lock inverts it in a keyboard-wedge
#     scanner, and image matching ignores case) and no `-`, `_` or `/` (a
#     scanner set to another keyboard layout changes them);
#   * at least one LETTER in the prefix, so a generated code is never all
#     digits and can never pass for a GTIN/EAN;
#   * at most PRODUCT_CODE_MAX_LENGTH characters in all. Width of Code 128 at
#     0.25 mm per module with both quiet zones: one letter + six digits
#     (`P000123`, the default) is 27.5 mm and fits a 30 mm label; two letters +
#     six digits is 30.25 mm and does not. Ten characters (one letter + nine
#     digits) is about 33 mm, which still fits the 50 mm label. A series whose
#     counter outgrows the cap stops with a clear error instead of printing a
#     code nobody can scan.
PRODUCT_CODE_MAX_LENGTH = 10
PRODUCT_CODE_MIN_LENGTH = 4  # `validate_barcode`'s minimum
_PRODUCT_CODE_PREFIX = re.compile(r'^(?=.*[A-Z])[A-Z0-9]{1,4}$')


def _product_code_series_errors(prefix, padding) -> dict:
    errors = {}
    if not _PRODUCT_CODE_PREFIX.fullmatch(str(prefix or '')):
        errors['prefix'] = [
            'El prefijo de los códigos de producto lleva de 1 a 4 mayúsculas o dígitos, '
            'con al menos una letra (A–Z), sin guiones ni minúsculas.'
        ]
        return errors
    total = len(prefix) + int(padding or 0)
    if not PRODUCT_CODE_MIN_LENGTH <= total <= PRODUCT_CODE_MAX_LENGTH:
        errors['padding'] = [
            f'El código completo (prefijo y dígitos) debe tener entre {PRODUCT_CODE_MIN_LENGTH} '
            f'y {PRODUCT_CODE_MAX_LENGTH} caracteres.'
        ]
    return errors


# ---------------------------------------------------------------------------
# SaaS Phase 4 — customers (CRM)
# ---------------------------------------------------------------------------

def normalize_customer_email(value: str) -> str:
    """
    Lowercase and trim. Nothing else.

    Deliberately NOT doing the clever normalisations (stripping Gmail dots,
    cutting `+tags`): they are provider-specific folklore, they are wrong for
    some hosts, and here they would silently merge two people who typed two
    different addresses. Email is not an identity key in this design anyway —
    see `Customer`.
    """
    return (value or '').strip().lower()


def normalize_customer_phone(value: str) -> str:
    """
    Collapse whitespace, keep digits and the leading `+`.

    NOT a libphonenumber-grade parser, and not trying to be: the platform serves
    one country today, numbers arrive from WhatsApp, from a form and from a
    receptionist's memory, and a strict parser would reject valid input at the
    counter. What this guarantees is that `+51 999 111 222`, `+51999111222` and
    ` +51-999-111-222 ` land on the same string, so a search finds them.
    """
    raw = (value or '').strip()
    if not raw:
        return ''
    plus = '+' if raw.startswith('+') else ''
    digits = ''.join(ch for ch in raw if ch.isdigit())
    return f'{plus}{digits}'


def normalize_document_number(value: str) -> str:
    """Trim and uppercase. `ce-x123` and `CE-X123` are the same document."""
    return (value or '').strip().upper()


class Customer(models.Model):
    """
    A commercial client of ONE company — the CRM record.

    WHAT THIS IS NOT
    ----------------
    Not a `User`. A `User` is a platform login; most clients of a repair shop
    walk in, phone, or write on WhatsApp and will never have one. A Customer
    exists with no login at all, and that is the normal case rather than the
    exception.

    Not a `Membership`. A Membership says a person is STAFF of a company. A
    Customer says a person BUYS from it. The same human can be both, in different
    companies or even in the same one, and neither implies the other.

    Not the `customer_*` fields on `Order`. Those are a SNAPSHOT of who bought,
    frozen at the sale. This is who the client is TODAY. When someone changes
    their phone number, this row changes and last year's order does not — that is
    the entire reason both exist.

    ONE PERSON, SEVERAL COMPANIES, SEVERAL RECORDS
    ----------------------------------------------
    `Customer(company=A, user=X)` and `Customer(company=B, user=X)` are two
    independent records. They share a login and nothing else: not notes, not
    address, not history. Two businesses that happen to serve the same person
    must not be able to read each other's file on them.
    """

    TYPE_PERSON = 'person'
    TYPE_BUSINESS = 'business'
    TYPE_CHOICES = [
        (TYPE_PERSON, 'Persona'),
        (TYPE_BUSINESS, 'Empresa'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='customers',
    )
    # OPTIONAL, and the option is the point. A null here is not missing data: it
    # is a client who has no account and does not need one.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='customer_records',
    )
    customer_type = models.CharField(
        max_length=16, choices=TYPE_CHOICES, default=TYPE_PERSON, db_index=True,
    )

    first_name = models.CharField(max_length=120, blank=True)
    last_name = models.CharField(max_length=120, blank=True)
    business_name = models.CharField(max_length=200, blank=True)

    document_type = models.CharField(
        max_length=10, choices=DocumentType.choices, blank=True,
    )
    document_number = models.CharField(max_length=20, blank=True)

    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)

    address_line = models.CharField(max_length=300, blank=True)
    district = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)

    # INTERNAL. Never returned by a public endpoint — there is no public
    # endpoint for this model at all, which is the real guarantee.
    notes = models.TextField(max_length=2000, blank=True)

    # ── WhatsApp consent (WHATSAPP-NOTIFY) ───────────────────────────────────
    # A phone number on file is not permission to message it. The customer says
    # yes, somebody records when and where, and saying no later wins.
    WHATSAPP_OPT_IN_SOURCES = [
        ('counter', 'En el mostrador'),
        ('web', 'Desde la web'),
        ('message', 'Por mensaje'),
    ]
    whatsapp_opt_in_at = models.DateTimeField(null=True, blank=True)
    whatsapp_opt_in_source = models.CharField(
        max_length=16, blank=True, choices=WHATSAPP_OPT_IN_SOURCES,
    )
    whatsapp_opt_out_at = models.DateTimeField(null=True, blank=True)

    is_active = models.BooleanField(default=True, db_index=True)

    # Traceability only. Never consulted for permissions: who typed a record in
    # is not a reason to let them read it later.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='customers_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['last_name', 'first_name', 'business_name', 'pk']
        indexes = [
            models.Index(fields=['company', 'is_active']),
            models.Index(fields=['company', 'document_number']),
            models.Index(fields=['company', 'email']),
            models.Index(fields=['company', 'phone']),
            models.Index(fields=['company', 'created_at']),
            models.Index(fields=['company', 'last_name', 'first_name']),
            models.Index(fields=['company', 'business_name']),
        ]
        constraints = [
            # One CRM record per login per company. Conditional because SQL
            # treats NULLs as distinct, which is exactly what is wanted here: any
            # number of customers may have no account.
            models.UniqueConstraint(
                fields=['company', 'user'],
                condition=models.Q(user__isnull=False),
                name='unique_customer_per_user_per_company',
            ),
            # A document identifies one client INSIDE one company. Company A and
            # company B may each hold DNI 12345678 — they are different files on
            # the same person, and neither can see the other.
            models.UniqueConstraint(
                fields=['company', 'document_type', 'document_number'],
                condition=~models.Q(document_number=''),
                name='unique_customer_document_per_company',
            ),
            # A record must be identifiable as SOMETHING. A row with no name, no
            # business name and no document is not a client, it is an empty form
            # that will be re-created tomorrow by whoever cannot find it.
            models.CheckConstraint(
                condition=(
                    ~models.Q(first_name='')
                    | ~models.Q(last_name='')
                    | ~models.Q(business_name='')
                    | ~models.Q(document_number='')
                ),
                name='customer_has_some_identity',
            ),
        ]

    def __str__(self):
        return f'{self.display_name} ({self.company.name})'

    # -- identity ---------------------------------------------------------

    @property
    def display_name(self) -> str:
        """
        What to call this client on screen.

        A business is its registered name; a person is their name. Falls back to
        the other field rather than showing an empty row: a business whose
        `business_name` was never filled is still better identified by the
        contact person's name than by nothing.
        """
        if self.customer_type == self.TYPE_BUSINESS:
            return (
                self.business_name.strip()
                or f'{self.first_name} {self.last_name}'.strip()
                or self.document_number
                or f'Cliente #{self.pk}'
            )
        return (
            f'{self.first_name} {self.last_name}'.strip()
            or self.business_name.strip()
            or self.document_number
            or f'Cliente #{self.pk}'
        )

    @property
    def has_account(self) -> bool:
        return self.user_id is not None

    # -- normalisation ----------------------------------------------------

    def clean(self):
        from django.core.exceptions import ValidationError

        self.email = normalize_customer_email(self.email)
        self.phone = normalize_customer_phone(self.phone)
        self.document_number = normalize_document_number(self.document_number)
        self.first_name = (self.first_name or '').strip()
        self.last_name = (self.last_name or '').strip()
        self.business_name = (self.business_name or '').strip()

        errors = {}

        # A document number with no type is unidentifiable, and a type with no
        # number is noise. Either both or neither.
        if self.document_number and not self.document_type:
            errors['document_type'] = ['Indica el tipo de documento.']
        if self.document_type and not self.document_number:
            errors['document_number'] = ['Indica el número de documento.']

        if self.customer_type == self.TYPE_BUSINESS:
            if not self.business_name:
                errors['business_name'] = ['La razón social es obligatoria para una empresa.']
        else:
            if not self.first_name and not self.last_name:
                errors['first_name'] = ['Indica al menos un nombre o apellido.']

        # RUC is NOT required of a business, on purpose. A neighbourhood shop
        # that brings in a laptop is a business the moment the counter says so,
        # and refusing to file it until somebody produces a tax id would push the
        # record out of the system and onto paper.

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Commercial Phase C1 — barcodes
# ---------------------------------------------------------------------------

_BARCODE_ALLOWED = re.compile(r'^[\x21-\x7E]{4,64}$')


def normalize_barcode(value: str) -> str:
    """
    Trim the outside, keep everything else exactly as scanned.

    NOT uppercased and NOT cast to an integer, and both of those are the point.

    A barcode is a STRING of symbols, not a number. `0123456789012` and
    `123456789012` are different articles, and an int cast silently merges them.
    Code128 can carry mixed case that a scanner reproduces faithfully, so
    upper-casing would make two distinct codes collide.

    What is stripped is the wrapping whitespace a keyboard-wedge scanner adds
    around the payload — most importantly the trailing CR/LF it sends instead of
    Enter, which would otherwise become part of the stored code and never match
    again.
    """
    return (value or '').strip()


def validate_barcode(value):
    """
    Printable ASCII, 4 to 64 characters.

    Control characters are refused rather than stripped: a code containing one
    means the scanner or the form sent something unexpected, and silently
    repairing it would store a code that no future scan reproduces.
    """
    from django.core.exceptions import ValidationError

    if not _BARCODE_ALLOWED.fullmatch(str(value or '')):
        raise ValidationError(
            'El código debe tener entre 4 y 64 caracteres imprimibles, sin espacios '
            'ni caracteres de control.'
        )


class ProductBarcode(models.Model):
    """
    A scannable code that identifies one product inside one company.

    WHY A TABLE AND NOT `Product.barcode`
    -------------------------------------
    One article routinely carries several codes: the manufacturer's EAN, a
    distributor's UPC, and the shop's own internal label stuck over both. A
    single field forces a choice between them, and whichever loses stops
    scanning — which the person at the counter experiences as "the system does
    not have this product".

    WHY `company` IS DUPLICATED HERE
    --------------------------------
    It is reachable through `product.company`, and it is stored anyway so that
    the uniqueness constraint and every lookup are expressed directly in this
    table. A scan is untrusted input arriving at speed; resolving it must be one
    indexed query scoped to the caller's company, not a join that some future
    refactor could widen. `clean()` keeps the two in agreement.
    """

    EAN13 = 'ean13'
    EAN8 = 'ean8'
    UPCA = 'upca'
    CODE128 = 'code128'
    CODE39 = 'code39'
    INTERNAL = 'internal'
    UNKNOWN = 'unknown'
    SYMBOLOGY_CHOICES = [
        (EAN13, 'EAN-13'),
        (EAN8, 'EAN-8'),
        (UPCA, 'UPC-A'),
        (CODE128, 'Code 128'),
        (CODE39, 'Code 39'),
        (INTERNAL, 'Código interno'),
        (UNKNOWN, 'Sin especificar'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='product_barcodes',
    )
    # VARIANT-SAFE-01: PROTECT. Codes describe only their product, so `variant_lifecycle.delete_variant` removes
    # them EXPLICITLY (and records them in the audit) together with a variant without history; nothing else may
    # take them along. A printed label is a `LabelBatchItem`, which blocks the deletion.
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='barcodes',
    )
    code = models.CharField(max_length=64, validators=[validate_barcode])
    # Informational only. A keyboard-wedge scanner sends the digits and nothing
    # else, so nothing may DEPEND on this being right — lookup is by code alone.
    symbology = models.CharField(
        max_length=16, choices=SYMBOLOGY_CHOICES, default=UNKNOWN,
    )
    is_primary = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_primary', 'code']
        indexes = [
            models.Index(fields=['company', 'code']),
            models.Index(fields=['product', 'is_active']),
        ]
        constraints = [
            # A code identifies ONE article inside a company. Across companies it
            # may repeat freely: two shops selling the same manufacturer's cable
            # scan the same EAN, and neither can see the other's catalogue.
            models.UniqueConstraint(
                fields=['company', 'code'],
                name='unique_barcode_per_company',
            ),
            # At most one primary per product. Conditional, because "not primary"
            # is the normal state and must not be constrained at all.
            models.UniqueConstraint(
                fields=['product'],
                condition=models.Q(is_primary=True),
                name='unique_primary_barcode_per_product',
            ),
        ]

    def __str__(self):
        return f'{self.code} → {self.product.name}'

    def clean(self):
        from django.core.exceptions import ValidationError

        self.code = normalize_barcode(self.code)
        validate_barcode(self.code)

        if self.product_id and self.company_id:
            if self.product.company_id != self.company_id:
                raise ValidationError(
                    {'product': 'El producto no pertenece a esta empresa.'}
                )

    def save(self, *args, **kwargs):
        # The company is DERIVED from the product rather than accepted, so the
        # two cannot disagree even if a caller passes the wrong one.
        if self.product_id and not self.company_id:
            self.company_id = self.product.company_id
        self.clean()
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Commercial Phase C1.2 — sales commissions
# ---------------------------------------------------------------------------

class SalesCommission(models.Model):
    """
    What a company owes a seller for one sale.

    WHY ITS OWN TABLE RATHER THAN THREE COLUMNS ON `Order`
    ------------------------------------------------------
    Columns would have been less code today and a migration later. A commission
    is not a property of a sale, it is an OBLIGATION with a life of its own: it
    is accrued now, it may be voided when the goods come back, and eventually it
    is settled and paid in a batch alongside dozens of others. None of that fits
    in three fields hanging off the order it happened to originate from.

    The row is written only when there is something to owe. A seller on 0% does
    not generate a row of zeros — a ledger should list obligations, and "nothing
    is owed" is not one. That also keeps the table meaningful to count.

    EVERYTHING IS FROZEN AT THE SALE
    --------------------------------
    The rate, the base and the amount are all snapshots. When somebody is moved
    from 3% to 5%, last month's sales stay at 3%: the company agreed to pay 3%
    for those, and recomputing them from today's rate would rewrite a debt after
    the fact. `seller_name_snapshot` exists for the same reason — the ledger must
    still name whose money it is after an account is deleted.
    """

    STATUS_ACCRUED = 'accrued'
    STATUS_VOIDED = 'voided'
    STATUS_SETTLED = 'settled'
    STATUS_CHOICES = [
        # ACCRUED: earned and owed. Deliberately NOT called "pending", which
        # would imply a payment process that does not exist yet.
        (STATUS_ACCRUED, 'Devengada'),
        # VOIDED: the sale came back before the commission was settled
        # (`order_cancellation`). Never owed.
        (STATUS_VOIDED, 'Anulada'),
        # SETTLED (FINANCIAL-CLOSURE, owner 2026-10-16): paid out to the
        # seller. Never edited or deleted afterwards: a sale annulled later
        # gets a compensating `CommissionAdjustment` instead.
        (STATUS_SETTLED, 'Liquidada'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='sales_commissions',
    )
    order = models.OneToOneField(
        Order, on_delete=models.PROTECT, related_name='sales_commission',
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='sales_commissions',
    )
    seller_name_snapshot = models.CharField(max_length=150, blank=True, default='')

    rate_percent = models.DecimalField(max_digits=5, decimal_places=2)
    # The NET sale — what the customer actually paid for goods. Commission is
    # not owed on money the shop never received, so the discount comes off
    # before the rate is applied.
    base_amount = models.DecimalField(max_digits=12, decimal_places=2)
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default=STATUS_ACCRUED,
        db_index=True,
    )
    # When and by whom it was settled (paid out). Only a settled row has them.
    settled_at = models.DateTimeField(null=True, blank=True)
    settled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='commissions_settled',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'seller', 'created_at']),
            models.Index(fields=['company', 'status']),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(status='settled') | models.Q(settled_at__isnull=False),
                name='commission_settled_has_date',
            ),
            models.CheckConstraint(
                condition=models.Q(rate_percent__gte=Decimal('0.00'))
                & models.Q(rate_percent__lte=Decimal('100.00')),
                name='commission_rate_within_range',
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gte=Decimal('0.00')),
                name='commission_amount_not_negative',
            ),
            models.CheckConstraint(
                condition=models.Q(base_amount__gte=Decimal('0.00')),
                name='commission_base_not_negative',
            ),
        ]

    def __str__(self):
        return f'{self.seller_name_snapshot or "?"} — {self.amount} (#{self.order_id})'

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.order_id and self.company_id:
            if self.order.company_id != self.company_id:
                raise ValidationError(
                    {'order': 'El pedido no pertenece a esta empresa.'}
                )

    def save(self, *args, **kwargs):
        if self.order_id and not self.company_id:
            self.company_id = self.order.company_id
        self.clean()
        return super().save(*args, **kwargs)


class CommissionAdjustment(models.Model):
    """
    FINANCIAL-CLOSURE (owner, 2026-10-16) — a compensating entry for a SETTLED
    commission whose sale was annulled.

    «Anular únicamente comisión todavía no liquidada. Si ya se liquidó,
    registrar ajuste compensatorio o saldo recuperable, conservando historial
    y evitando doble ajuste.» A commission still accrued is simply voided. A
    settled one was already paid out: its row is history and is never edited
    or deleted; this row says the seller owes it back (a NEGATIVE amount, the
    whole commission), linked to the commission and to the cancellation that
    caused it.

    ONCE. The database refuses a second adjustment of the same commission for
    the same cancellation, and an order has one cancellation; the service
    re-checks under the order's lock.
    """

    KIND_CANCELLATION = 'cancellation'
    KIND_CHOICES = [(KIND_CANCELLATION, 'Ajuste por anulación (saldo a recuperar)')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='commission_adjustments')
    commission = models.ForeignKey(SalesCommission, on_delete=models.PROTECT, related_name='adjustments')
    cancellation = models.ForeignKey(
        'store.OrderCancellation', on_delete=models.PROTECT, related_name='commission_adjustments')
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='commission_adjustments',
    )
    seller_name_snapshot = models.CharField(max_length=150, blank=True, default='')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=KIND_CANCELLATION)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='commission_adjustments_created',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['company', 'created_at'])]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__lt=Decimal('0.00')),
                                   name='commission_adjustment_negative'),
            models.UniqueConstraint(fields=['commission', 'cancellation'],
                                    name='commission_adjustment_once_per_cancellation'),
        ]

    def __str__(self):
        return f'CommissionAdjustment(commission={self.commission_id}, {self.amount})'


# ---------------------------------------------------------------------------
# Commercial Phase C1.3 — automatic promotions and combos
# ---------------------------------------------------------------------------

class Promotion(models.Model):
    """
    A discount the business configured in advance, applied AUTOMATICALLY.

    PROMOTION VERSUS COUPON, and why both exist
    -------------------------------------------
    A `Coupon` is activated by somebody typing a CODE. A `Promotion` fires on
    its own the moment a basket qualifies. They are the same idea — the shop
    decided in advance to charge less — arriving through opposite doors, and
    collapsing them would mean either every promotion needs a code somebody must
    remember, or every coupon fires without being asked for.

    A COMBO IS NOT A PRODUCT, and this is the decision that shapes everything
    -------------------------------------------------------------------------
    The tempting design is a `Product` called "Combo iPhone + case + glass" with
    its own price. It is wrong, and expensively so: that product would need its
    own stock, which does not exist. Selling one would have to decrement three
    other articles through some bespoke path, the Kardex would show a sale of a
    thing that was never on a shelf, and every stock report would have to learn
    which products are real.

    So a combo changes ONLY the money. The order still contains the three real
    articles, three real `SALE_EXIT` movements still leave three real shelves,
    and the promotion records that the customer paid less for buying them
    together.
    """

    BUNDLE_FIXED_PRICE = 'bundle_fixed_price'
    BUNDLE_PERCENT = 'bundle_percent'
    TYPE_CHOICES = [
        (BUNDLE_FIXED_PRICE, 'Combo a precio fijo'),
        (BUNDLE_PERCENT, 'Combo con porcentaje de descuento'),
    ]

    SCOPE_ALL = 'all'
    SCOPE_SELECTED = 'selected'
    SCOPE_CHOICES = [
        (SCOPE_ALL, 'Todas las sucursales'),
        (SCOPE_SELECTED, 'Sucursales seleccionadas'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='promotions',
    )
    name = models.CharField(max_length=150)
    promotion_type = models.CharField(max_length=24, choices=TYPE_CHOICES)

    # Higher wins. Two promotions that both want the same unit are resolved by
    # this and then by id — deterministic, explainable, and under the admin's
    # control. See `promotion_services` for why not global optimisation.
    priority = models.IntegerField(default=0, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)

    # EXPLICIT, never inferred from an empty table. "No rows means everywhere"
    # would turn deleting the last branch row into a silent widening of scope —
    # the same fail-open trap `Membership.branch_access_mode` avoids.
    branch_scope = models.CharField(
        max_length=10, choices=SCOPE_CHOICES, default=SCOPE_ALL,
    )

    # The benefit. Exactly one is meaningful per type.
    fixed_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    discount_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
    )

    # Null means no ceiling: a basket with six qualifying sets gets six.
    max_applications_per_order = models.PositiveSmallIntegerField(
        null=True, blank=True,
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='promotions_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-priority', 'name']
        indexes = [
            models.Index(fields=['company', 'is_active', 'priority']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'name'], name='unique_promotion_name_per_company',
            ),
            models.CheckConstraint(
                condition=models.Q(discount_percent__isnull=True)
                | (models.Q(discount_percent__gt=Decimal('0.00'))
                   & models.Q(discount_percent__lte=Decimal('100.00'))),
                name='promotion_percent_within_range',
            ),
            models.CheckConstraint(
                condition=models.Q(fixed_price__isnull=True)
                | models.Q(fixed_price__gte=Decimal('0.00')),
                name='promotion_fixed_price_not_negative',
            ),
        ]

    def __str__(self):
        return f'{self.name} ({self.company.name})'

    def is_live(self, at=None) -> bool:
        """Active and inside its window. Not branch-aware — see `applies_to`."""
        if not self.is_active:
            return False
        at = at or timezone.now()
        if self.starts_at and at < self.starts_at:
            return False
        if self.ends_at and at > self.ends_at:
            return False
        return True

    def applies_to_branch(self, branch) -> bool:
        if self.branch_scope == self.SCOPE_ALL:
            return True
        if branch is None:
            return False
        # SELECTED with no rows applies NOWHERE. Fail closed: a promotion whose
        # branch list was emptied should stop, not spread.
        return self.branches.filter(branch=branch).exists()

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.starts_at and self.ends_at and self.starts_at >= self.ends_at:
            errors['ends_at'] = ['La fecha de fin debe ser posterior a la de inicio.']

        if self.promotion_type == self.BUNDLE_FIXED_PRICE:
            if self.fixed_price is None:
                errors['fixed_price'] = ['Indica el precio del combo.']
        elif self.promotion_type == self.BUNDLE_PERCENT:
            if self.discount_percent is None:
                errors['discount_percent'] = ['Indica el porcentaje de descuento.']
            elif not (Decimal('0') < self.discount_percent <= Decimal('100')):
                errors['discount_percent'] = ['Debe estar entre 0 y 100.']

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class PromotionBranch(models.Model):
    """One branch a SELECTED-scope promotion runs in."""

    promotion = models.ForeignKey(
        Promotion, on_delete=models.CASCADE, related_name='branches',
    )
    branch = models.ForeignKey(
        Branch, on_delete=models.CASCADE, related_name='promotions',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['promotion', 'branch'], name='unique_promotion_branch',
            ),
        ]

    def __str__(self):
        return f'{self.promotion.name} @ {self.branch.name}'

    def clean(self):
        """
        INVARIANT: `branch.company == promotion.company`.

        The API checks this before it ever builds one of these, walking DOWN
        from the company so a foreign branch is simply not in the candidate set.
        This is the second lock on the same door: a shell, a data fix or a
        future endpoint that skips that check would otherwise attach another
        tenant's branch to this tenant's promotion — and because
        `applies_to_branch()` reads exactly this table, the effect would be a
        discount firing in a shop that belongs to someone else.
        """
        from django.core.exceptions import ValidationError

        if self.promotion_id and self.branch_id:
            if self.branch.company_id != self.promotion.company_id:
                raise ValidationError(
                    {'branch': 'La sucursal no pertenece a la empresa de la promoción.'}
                )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @staticmethod
    def assert_all_match_promotion(rows):
        """
        Set-level check for bulk paths.

        `bulk_create()` does NOT call `save()` and therefore does NOT call
        `clean()` — so the guarantee above evaporates for exactly the code that
        writes many rows at once, which is the code that writes these. Any
        authorised bulk path calls this first.

        Resolved with one query over the whole set rather than one per row: a
        promotion covering twenty branches should cost one round trip.
        """
        from django.core.exceptions import ValidationError

        rows = list(rows)
        if not rows:
            return
        promotion_ids = {r.promotion_id for r in rows}
        branch_ids = {r.branch_id for r in rows}
        companies = dict(
            Promotion.objects.filter(pk__in=promotion_ids)
            .values_list('pk', 'company_id')
        )
        branch_companies = dict(
            Branch.objects.filter(pk__in=branch_ids)
            .values_list('pk', 'company_id')
        )
        for row in rows:
            if companies.get(row.promotion_id) != branch_companies.get(row.branch_id):
                raise ValidationError(
                    'La sucursal no pertenece a la empresa de la promoción.'
                )


class PromotionItem(models.Model):
    """
    One component of a combo: an article and how many of it are required.

    The set of these IS the qualifying condition. A basket qualifies once for
    every complete set it contains.
    """

    promotion = models.ForeignKey(
        Promotion, on_delete=models.CASCADE, related_name='items',
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='promotion_items',
    )
    quantity = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.UniqueConstraint(
                fields=['promotion', 'product'], name='unique_promotion_item',
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1),
                name='promotion_item_quantity_positive',
            ),
        ]

    def __str__(self):
        return f'{self.quantity}× {self.product.name}'

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.promotion_id and self.product_id:
            if self.product.company_id != self.promotion.company_id:
                raise ValidationError(
                    {'product': 'El producto no pertenece a la empresa de la promoción.'}
                )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @staticmethod
    def assert_all_match_promotion(rows):
        """Set-level counterpart of `clean()`, for `bulk_create()` paths."""
        from django.core.exceptions import ValidationError

        rows = list(rows)
        if not rows:
            return
        promotion_companies = dict(
            Promotion.objects.filter(pk__in={r.promotion_id for r in rows})
            .values_list('pk', 'company_id')
        )
        product_companies = dict(
            Product.objects.filter(pk__in={r.product_id for r in rows})
            .values_list('pk', 'company_id')
        )
        for row in rows:
            if promotion_companies.get(row.promotion_id) != product_companies.get(row.product_id):
                raise ValidationError(
                    'El producto no pertenece a la empresa de la promoción.'
                )


class AppliedPromotion(models.Model):
    """
    What a promotion actually did to one sale, frozen.

    A sale is NEVER re-priced from a live `Promotion`. The combo that was
    running in March gets edited in April, renamed in May and switched off in
    June; March's receipt must keep saying what March's customer was charged and
    why. So the name, the type, the count and both amounts are snapshots, and
    the FK to `Promotion` is PROTECT — a promotion that has been applied is part
    of the record and cannot be deleted out from under it.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='applied_promotions',
    )
    order = models.ForeignKey(
        Order, on_delete=models.PROTECT, related_name='applied_promotions',
    )
    promotion = models.ForeignKey(
        Promotion, on_delete=models.PROTECT, related_name='applications',
    )
    promotion_name_snapshot = models.CharField(max_length=150)
    promotion_type_snapshot = models.CharField(max_length=24)

    applications = models.PositiveSmallIntegerField(default=1)
    # What the components would have cost separately, and what came off.
    regular_amount = models.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2)
    # The components and unit prices at the moment of sale, so the line can be
    # explained years later without joining anything that may have changed.
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['pk']
        indexes = [
            models.Index(fields=['company', 'promotion', 'created_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['order', 'promotion'], name='unique_applied_promotion_per_order',
            ),
            models.CheckConstraint(
                condition=models.Q(discount_amount__gte=Decimal('0.00')),
                name='applied_promotion_discount_not_negative',
            ),
        ]

    def __str__(self):
        return f'{self.promotion_name_snapshot} ×{self.applications} (#{self.order_id})'

    def clean(self):
        """
        INVARIANT: `company == order.company == promotion.company`.

        `company` is denormalised here so the reporting index can slice by
        tenant without joining `Order`. Denormalisation is what makes this check
        necessary: the column can now disagree with the row it was copied from,
        and a wrong value would put one tenant's discount in another tenant's
        promotion report.
        """
        from django.core.exceptions import ValidationError

        if self.order_id and self.company_id:
            if self.order.company_id != self.company_id:
                raise ValidationError(
                    {'order': 'El pedido no pertenece a esta empresa.'}
                )
        if self.promotion_id and self.company_id:
            if self.promotion.company_id != self.company_id:
                raise ValidationError(
                    {'promotion': 'La promoción no pertenece a esta empresa.'}
                )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @staticmethod
    def assert_all_match_company(rows):
        """
        Set-level check for the snapshot writer, which uses `bulk_create()`.

        The sale service derives every one of these values from the order it is
        building, so under correct code this can never fire. It is here for the
        case that stops being true — and it costs two queries once per sale that
        actually had a promotion.
        """
        from django.core.exceptions import ValidationError

        rows = list(rows)
        if not rows:
            return
        order_companies = dict(
            Order.objects.filter(pk__in={r.order_id for r in rows})
            .values_list('pk', 'company_id')
        )
        promotion_companies = dict(
            Promotion.objects.filter(pk__in={r.promotion_id for r in rows})
            .values_list('pk', 'company_id')
        )
        for row in rows:
            if order_companies.get(row.order_id) != row.company_id:
                raise ValidationError('El pedido no pertenece a esta empresa.')
            if promotion_companies.get(row.promotion_id) != row.company_id:
                raise ValidationError('La promoción no pertenece a esta empresa.')


# =============================================================================
# Commercial quotes — SALES-QUOTE-01
# =============================================================================


class SalesQuote(models.Model):
    """
    What the shop OFFERS a customer, at which price, until when. One revision of it.

    NOT A SALE AND NOT A RECEIPT. A quote never charges, never moves stock, never
    reserves a device and never numbers like a fiscal document: no payment field,
    no Kardex row, no `Order` until somebody CONVERTS it, and then the sale is a
    counter sale like any other (`pos_services.create_pos_sale`), charged at the
    till's own rules, with its own receipt. The quote stays as evidence of what
    was offered.

    MONEY IS FROZEN HERE, priced by the till's own core (`build_pos_sale`) at
    composition time: the same subtotal, promotions, manual discount and IGV
    breakdown a sale of that basket would show at that moment. Conversion prices
    again and refuses a different total unless somebody decides (see
    `sales_quote_services.convert`).

    REVISIONS, NOT EDITS. Only a draft is edited. Changing an approved, sent or
    decided quote writes revision N+1 (same number) as a new draft and marks N
    `superseded`: what a customer was shown survives next to what replaced it.
    """

    STATUS_DRAFT = 'draft'
    STATUS_APPROVED = 'approved'
    STATUS_SENT = 'sent'
    STATUS_ACCEPTED = 'accepted'
    STATUS_REJECTED = 'rejected'
    STATUS_EXPIRED = 'expired'
    STATUS_CONVERTED = 'converted'
    STATUS_SUPERSEDED = 'superseded'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Borrador'),
        (STATUS_APPROVED, 'Aprobada'),
        (STATUS_SENT, 'Enviada'),
        (STATUS_ACCEPTED, 'Aceptada'),
        (STATUS_REJECTED, 'Rechazada'),
        (STATUS_EXPIRED, 'Vencida'),
        (STATUS_CONVERTED, 'Convertida en venta'),
        (STATUS_SUPERSEDED, 'Reemplazada'),
    ]
    #: Offered to the customer and still answerable: these expire when their validity passes.
    LIVE_STATUSES = frozenset({STATUS_APPROVED, STATUS_SENT, STATUS_ACCEPTED})
    #: A new revision may be written from these (the old one becomes `superseded`).
    REVISABLE_STATUSES = frozenset({STATUS_APPROVED, STATUS_SENT, STATUS_ACCEPTED, STATUS_REJECTED, STATUS_EXPIRED})

    ORIGIN_NEW = 'new'
    ORIGIN_REVISION = 'revision'
    ORIGIN_DUPLICATE = 'duplicate'
    ORIGIN_CHOICES = [
        (ORIGIN_NEW, 'Nueva'),
        (ORIGIN_REVISION, 'Revisión'),
        (ORIGIN_DUPLICATE, 'Copia'),
    ]

    DISCOUNT_TYPE_CHOICES = [('', 'Sin descuento manual'), ('amount', 'Monto'), ('percent', 'Porcentaje')]

    #: The columns that ARE the offer. Once a quote leaves DRAFT none of them changes again.
    CONTENT_FIELDS = frozenset({
        'company', 'company_id', 'branch', 'branch_id', 'customer', 'customer_id', 'customer_name',
        'customer_document_type', 'customer_document_number', 'customer_phone', 'customer_email',
        'seller', 'seller_id', 'seller_name_snapshot', 'number', 'sequence_value', 'revision',
        'valid_until', 'conditions', 'currency', 'subtotal', 'discount_amount', 'discount_source',
        'discount_type', 'discount_value', 'discount_reason', 'discount_authorized_by',
        'discount_authorized_by_id', 'taxable_amount', 'tax_amount', 'tax_rate', 'tax_treatment', 'total',
        'source_quote', 'source_quote_id', 'origin',
    })

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='sales_quotes')
    # The branch that offers (and later sells): prices, promotions and stock are read for it.
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='sales_quotes')

    # The CRM record, when there is one; a prospect is quoted by name only.
    customer = models.ForeignKey(
        Customer, on_delete=models.SET_NULL, null=True, blank=True, related_name='sales_quotes')
    # Who was quoted, frozen: a phone changed next month does not rewrite this paper.
    customer_name = models.CharField(max_length=255, blank=True, default='')
    customer_document_type = models.CharField(max_length=10, blank=True, default='')
    customer_document_number = models.CharField(max_length=20, blank=True, default='')
    customer_phone = models.CharField(max_length=30, blank=True, default='')
    customer_email = models.EmailField(blank=True, default='')

    # Who the sale will be credited to (POS rules: another person needs `sales.pos.assign_seller`).
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sales_quotes_sold')
    seller_name_snapshot = models.CharField(max_length=150, blank=True, default='')

    # `InternalSequence` kind `sales_quote`: allocated once, shared by every revision of the quote.
    number = models.CharField(max_length=40)
    sequence_value = models.PositiveBigIntegerField()
    revision = models.PositiveIntegerField(default=1)
    origin = models.CharField(max_length=10, choices=ORIGIN_CHOICES, default=ORIGIN_NEW)
    # The revision this one replaced, or the quote it was copied from.
    source_quote = models.ForeignKey(
        'self', on_delete=models.PROTECT, null=True, blank=True, related_name='derived_quotes')

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True)
    # The last day the offer holds (inclusive, in the shop's time zone).
    valid_until = models.DateField()
    # Printed: payment terms, delivery, warranty — what the customer is offered besides the lines.
    conditions = models.TextField(max_length=2000, blank=True, default='')
    # INTERNAL. Never printed, never sent.
    notes = models.TextField(max_length=2000, blank=True, default='')

    # --- money, frozen from the till's pricing (`build_pos_sale`) ---------------
    currency = models.CharField(max_length=3, default='PEN')
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount_source = models.CharField(max_length=10, choices=DiscountSource.choices, default=DiscountSource.NONE)
    # The manual discount AS TYPED (the till's `manual_discount_type` / `manual_discount_value`).
    discount_type = models.CharField(max_length=8, choices=DISCOUNT_TYPE_CHOICES, blank=True, default='')
    discount_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    discount_reason = models.CharField(max_length=200, blank=True, default='')
    # Who decided a MANUAL discount (`sales.discounts.apply`). A promotion needs nobody.
    discount_authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    taxable_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    tax_rate = models.DecimalField(max_digits=6, decimal_places=4, default=Decimal('0.0000'))
    tax_treatment = models.CharField(max_length=16, blank=True, default='taxed')
    total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))

    # --- lifecycle --------------------------------------------------------------
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    # The customer's answer as staff recorded it: who wrote it and, when rejected, why.
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True, default='')
    expired_at = models.DateTimeField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    # The counter sale this quote became. SET_NULL: the quote is never what keeps a sale alive.
    converted_order = models.ForeignKey(
        Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='converted_quotes')
    converted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    converted_at = models.DateTimeField(null=True, blank=True)
    # The Idempotency-Key the conversion used: a retry with it answers the same sale.
    conversion_key = models.CharField(max_length=64, blank=True, default='')

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'number', 'revision'],
                                    name='sales_quote_revision_unique'),
            # ONE live revision per quote: every other one is `superseded`.
            models.UniqueConstraint(fields=['company', 'number'],
                                    condition=~models.Q(status='superseded'),
                                    name='sales_quote_one_current_revision'),
            models.CheckConstraint(condition=models.Q(total__gte=Decimal('0.00')),
                                   name='sales_quote_total_non_negative'),
            models.CheckConstraint(condition=models.Q(discount_amount__gte=Decimal('0.00')),
                                   name='sales_quote_discount_non_negative'),
            models.CheckConstraint(condition=models.Q(revision__gte=1), name='sales_quote_revision_positive'),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'number']),
            models.Index(fields=['branch', 'created_at']),
        ]

    def __str__(self):
        return f'{self.number} · rev. {self.revision}'

    @property
    def label(self) -> str:
        """`COT-000012` for the first revision, `COT-000012-R2` after."""
        return self.number if self.revision <= 1 else f'{self.number}-R{self.revision}'

    @property
    def is_editable(self) -> bool:
        return self.status == self.STATUS_DRAFT

    @property
    def is_expired(self) -> bool:
        """
        DERIVED: the validity has passed and the offer was still live. Never written during a read;
        `expire_sales_quotes` stamps it for reports (cron-friendly), and every transition asks this.
        """
        if self.status == self.STATUS_EXPIRED:
            return True
        if self.status not in self.LIVE_STATUSES or self.valid_until is None:
            return False
        return timezone.localdate() > self.valid_until

    @property
    def effective_status(self) -> str:
        return self.STATUS_EXPIRED if self.is_expired else self.status

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.branch_id and self.company_id and self.branch.company_id != self.company_id:
            errors['branch'] = ['La sucursal no pertenece a esta empresa.']
        if self.customer_id and self.company_id and self.customer.company_id != self.company_id:
            errors['customer'] = ['El cliente no pertenece a esta empresa.']
        if self.source_quote_id and self.company_id and self.source_quote.company_id != self.company_id:
            errors['source_quote'] = ['La cotización de origen es de otra empresa.']
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            stored = SalesQuote.objects.filter(pk=self.pk).values_list('status', flat=True).first()
            # Out of DRAFT it is evidence: the services move its status and stamp its timestamps
            # through `update_fields`; the offer itself is never rewritten.
            if stored is not None and stored != self.STATUS_DRAFT:
                allowed = set(kwargs.get('update_fields') or [])
                if not allowed or (allowed & self.CONTENT_FIELDS):
                    raise ValidationError(
                        'Una cotización que ya salió de borrador no se modifica: crea una revisión.')
        self.clean()
        return super().save(*args, **kwargs)


class SalesQuoteItem(models.Model):
    """
    One line of a quote, as the till would price it (`calculate_pos_totals`).

    A product line, merged per product like a till's basket; a used device priced on its own is its own
    line (quantity 1, its `stock_unit`). `stock_unit` NAMES a device; it never reserves it — another
    sale may take it, and conversion then says so. Never a line discount: the till has none.
    """

    PRICED_BY_PRODUCT = 'product'
    PRICED_BY_OFFER = 'offer'
    PRICED_BY_UNIT = 'unit'
    PRICED_BY_CHOICES = [(PRICED_BY_PRODUCT, 'Precio del producto'), (PRICED_BY_OFFER, 'Oferta de proveedor'),
                         (PRICED_BY_UNIT, 'Precio del equipo')]

    quote = models.ForeignKey(SalesQuote, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='sales_quote_items')
    stock_unit = models.ForeignKey(
        'StockUnit', on_delete=models.PROTECT, null=True, blank=True, related_name='sales_quote_items')
    # DC3 — offered «bajo pedido»: priced at the supplier offer, nothing on the shelf is named.
    on_order = models.BooleanField(default=False)
    supply_reason = models.CharField(max_length=200, blank=True, default='')
    priced_by = models.CharField(max_length=8, choices=PRICED_BY_CHOICES, default=PRICED_BY_PRODUCT)

    # What the line says, frozen (`order_line_snapshot`): name, variant options by role, code.
    description = models.CharField(max_length=300)
    variant_snapshot = models.JSONField(default=dict, blank=True)
    code = models.CharField(max_length=64, blank=True, default='')

    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gte=1), name='sales_quote_item_quantity_positive'),
            models.CheckConstraint(condition=models.Q(unit_price__gte=Decimal('0.00')),
                                   name='sales_quote_item_price_non_negative'),
        ]
        indexes = [models.Index(fields=['quote', 'sort_order'])]

    def __str__(self):
        return f'{self.description} × {self.quantity}'

    def _quote_status(self):
        return SalesQuote.objects.filter(pk=self.quote_id).values_list('status', flat=True).first()

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.quote_id and self._quote_status() not in (None, SalesQuote.STATUS_DRAFT):
            raise ValidationError('Las líneas de una cotización que salió de borrador no se modifican.')
        if self.quote_id and self.product_id and self.product.company_id != self.quote.company_id:
            raise ValidationError('El producto no pertenece a esta empresa.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self._quote_status() not in (None, SalesQuote.STATUS_DRAFT):
            raise ValidationError('Las líneas de una cotización que salió de borrador no se borran.')
        return super().delete(*args, **kwargs)


class SalesQuoteTradeIn(models.Model):
    """
    TRADE-IN-QUOTE-00 — the device a customer OFFERS in part-exchange, valued for reference inside a quote.

    NON-BINDING AND SEPARATE. The quote's lines, discount, IGV and total are the sale's; this is a different
    fact: what the shop thinks the customer's device is worth, subject to inspection. It is never a
    `manual_discount`, never a payment, never a purchase and never stock. The proposed balance
    (`estimated_balance` = quote total − valuation) is COMPUTED, never stored, and nothing reads it to charge.
    Converting the quote charges the sale in full; this block stays with the quote as history. Applying it to a
    sale is TRADE-IN-01B/01C (docs/adr-trade-in.md), blocked until the owner decides D1–D12.

    NO IDENTITY. At most the last four digits of the IMEI (the database refuses more); never a DNI, a photo or
    a full serial (D6/D10 pending). The device is described as text: it may be a model the catalogue lacks.

    Like the quote's lines, it is part of the offer: written only while the quote is a draft; an offered quote
    is changed by a revision, which copies it.
    """

    CONDITION_LIKE_NEW = 'like_new'
    CONDITION_GOOD = 'good'
    CONDITION_FAIR = 'fair'
    CONDITION_DAMAGED = 'damaged'
    CONDITION_NOT_WORKING = 'not_working'
    CONDITION_CHOICES = [
        (CONDITION_LIKE_NEW, 'Como nuevo'),
        (CONDITION_GOOD, 'Buen estado'),
        (CONDITION_FAIR, 'Con detalles de uso'),
        (CONDITION_DAMAGED, 'Con daños'),
        (CONDITION_NOT_WORKING, 'No funciona'),
    ]

    # CASCADE from the quote only: a revision's block lives and dies with that revision.
    quote = models.OneToOneField(SalesQuote, on_delete=models.CASCADE, related_name='trade_in')
    # As the customer and the valuer describe it (model, generation): free text, never an identifier.
    device_description = models.CharField(max_length=200)
    capacity = models.CharField(max_length=40, blank=True, default='')
    color = models.CharField(max_length=40, blank=True, default='')
    # DECLARED by the customer / seen at the counter, before any technical inspection.
    condition = models.CharField(max_length=12, choices=CONDITION_CHOICES)
    battery_health = models.PositiveSmallIntegerField(null=True, blank=True)
    accessories = models.CharField(max_length=200, blank=True, default='')
    # The LAST FOUR digits only, to tell two devices apart on the paper. Never the IMEI.
    imei_last4 = models.CharField(max_length=4, blank=True, default='')
    # INTERNAL: what the customer asked for the device. Never printed.
    customer_asking_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    # The shop's referential valuation. Not a cost, not a credit, not a price.
    estimated_valuation = models.DecimalField(max_digits=12, decimal_places=2)
    # INTERNAL: why that valuation. Never printed.
    valuation_notes = models.TextField(max_length=1000, blank=True, default='')
    valued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    valued_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(estimated_valuation__gte=Decimal('0.00')),
                                   name='sales_quote_trade_in_valuation_non_negative'),
            models.CheckConstraint(condition=models.Q(customer_asking_price__isnull=True)
                                   | models.Q(customer_asking_price__gte=Decimal('0.00')),
                                   name='sales_quote_trade_in_asking_non_negative'),
            models.CheckConstraint(condition=models.Q(battery_health__isnull=True)
                                   | models.Q(battery_health__lte=100),
                                   name='sales_quote_trade_in_battery_percent'),
            models.CheckConstraint(condition=models.Q(imei_last4='') | models.Q(imei_last4__regex=r'^[0-9]{4}$'),
                                   name='sales_quote_trade_in_imei_last4_only'),
        ]

    def __str__(self):
        return f'{self.device_description} · {self.estimated_valuation}'

    @property
    def estimated_balance(self) -> Decimal:
        """What the customer would pay on top of the device, IF it were applied. Computed, never stored."""
        return self.quote.total - self.estimated_valuation

    def _quote_status(self):
        return SalesQuote.objects.filter(pk=self.quote_id).values_list('status', flat=True).first()

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.quote_id and self._quote_status() not in (None, SalesQuote.STATUS_DRAFT):
            raise ValidationError('La parte de pago de una cotización que salió de borrador no se modifica: '
                                  'crea una revisión.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self._quote_status() not in (None, SalesQuote.STATUS_DRAFT):
            raise ValidationError('La parte de pago de una cotización que salió de borrador no se borra.')
        return super().delete(*args, **kwargs)


# =============================================================================
# TRADE-IN VALUATION PRO · Phase 1 — the reception tariff (docs/adr-trade-in-valuation.md §3)
# =============================================================================
#
# WHAT THE SHOP WOULD PAY FOR A USED DEVICE, PER COMPANY, NEVER IN CODE.
#
# An entry names a device in the company's own words (brand, model, capacity, SIM, region) and lives forever; its
# money lives in VERSIONS, append-only. A version is proposed (`pending`), decided by somebody with the approve
# capability (or approved by the company's own policy when the change is not relevant: it does not raise what the
# shop pays) and from then on never rewritten: a valuation that used it keeps pointing at exactly those numbers.
#
# NOTHING HERE BUYS, PAYS, CREDITS OR RECEIVES ANYTHING. No stock, no payable, no credit, no fiscal document: those
# stay gated by D1-D12 (docs/decisiones-propietario-trade-in.md).


class TradeInPolicy(models.Model):
    """
    The company's own rules for its trade-in tariff. One row per company, created on the first change; a company
    without a row has the defaults below (`trade_in_tariff.policy_of`).
    """

    APPROVAL_RELEVANT = 'relevant'
    APPROVAL_ALL = 'all'
    APPROVAL_CHOICES = [
        (APPROVAL_RELEVANT, 'Sólo los cambios relevantes'),
        (APPROVAL_ALL, 'Todos los cambios'),
    ]

    company = models.OneToOneField(Company, on_delete=models.PROTECT, related_name='trade_in_policy')
    #: `relevant`: a new entry, a rise of what the shop pays above the tolerance, or a longer validity waits for an
    #: approver; anything else is approved by the policy itself. `all`: every change waits.
    tariff_approval_mode = models.CharField(max_length=10, choices=APPROVAL_CHOICES, default=APPROVAL_RELEVANT)
    #: A rise of the base or maximum reception value up to this percentage is NOT relevant. 0 = any rise is.
    tariff_increase_tolerance_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'))
    #: Phase 3 (0196). How long an identity record stays valid (V2: 24 h proposed). `db_default`: the previous release
    #: keeps inserting policies while this migrates.
    identity_check_validity_hours = models.PositiveIntegerField(default=24, db_default=24)
    #: Blockers this company does not verify (never one of the mandatory set: `trade_in_eligibility.MANDATORY`).
    optional_blockers = models.JSONField(default=list, blank=True, db_default=[])
    #: The company's own blockers: [{"code": "...", "label": "..."}]. `blocked` = NOT ELIGIBLE, like the platform's.
    extra_blockers = models.JSONField(default=list, blank=True, db_default=[])
    #: Phase 4 (0197). D3 (open): the recommendation (a) — a trade-in assessment names its customer — as the default;
    #: a company may switch it off. `db_default` for the previous release.
    require_identified_customer = models.BooleanField(default=True, db_default=True)
    #: Phase 5a (0198). How long an issued trade-in quote holds, in hours (96 by default), and the company's own
    #: conditions printed with it. `db_default` for the previous release.
    quote_validity_hours = models.PositiveIntegerField(default=96, db_default=96)
    quote_conditions = models.TextField(max_length=2000, blank=True, default='', db_default='')
    #: Trade-in v2 · D1 (0210). The offered value by default is rounded DOWN to this step (docs/adr-trade-in-v2-
    #: cotizador.md §4.2 step 12). Empty = no rounding. Never rounds a manual offer, never rounds up.
    value_rounding_step = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, default=None,
                                              db_default=None)
    #: Trade-in v2 · F (0212). Whether a calculation needs the required condition photos (front, back, edges, screen
    #: on, and damage evidence when an answer reports damage). Off by default: the owner decides when it applies.
    require_condition_photos = models.BooleanField(default=False, db_default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(tariff_increase_tolerance_percent__gte=Decimal('0.00'))
                & models.Q(tariff_increase_tolerance_percent__lte=Decimal('100.00')),
                name='trade_in_policy_tolerance_percent'),
            models.CheckConstraint(
                condition=models.Q(identity_check_validity_hours__gte=1)
                & models.Q(identity_check_validity_hours__lte=720),
                name='trade_in_policy_identity_validity_hours'),
            models.CheckConstraint(
                condition=models.Q(quote_validity_hours__gte=1) & models.Q(quote_validity_hours__lte=720),
                name='trade_in_policy_quote_validity_hours'),
            models.CheckConstraint(
                condition=models.Q(value_rounding_step__isnull=True)
                | (models.Q(value_rounding_step__gt=Decimal('0.00'))
                   & models.Q(value_rounding_step__lte=Decimal('10000.00'))),
                name='trade_in_policy_rounding_step'),
        ]

    def __str__(self):
        return f'Política de parte de pago · {self.company_id}'


class TradeInTariffImport(models.Model):
    """
    One spreadsheet of the tariff, from preview to apply. The file is never stored: its SHA-256 and its normalised
    rows are (what the operator reviewed is exactly what is applied, or nothing is).
    """

    STATUS_PREVIEWED = 'previewed'
    STATUS_APPLIED = 'applied'
    STATUS_CHOICES = [(STATUS_PREVIEWED, 'Previsualizado'), (STATUS_APPLIED, 'Aplicado')]

    #: Trade-in v2 · D1 (0210): an Excel file, a bulk % change or a duplicate of the tariff with a new validity. All
    #: three are the same preview → all-or-nothing apply, and every version they write goes through the approval.
    KIND_EXCEL = 'excel'
    KIND_BULK = 'bulk'
    KIND_COPY = 'copy'
    KIND_CHOICES = [(KIND_EXCEL, 'Carga de Excel'), (KIND_BULK, 'Cambio masivo'), (KIND_COPY, 'Duplicado')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_tariff_imports')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PREVIEWED)
    kind = models.CharField(max_length=8, choices=KIND_CHOICES, default=KIND_EXCEL, db_default=KIND_EXCEL)
    #: What a bulk change or a duplicate was asked (basis, fields, %, rounding, validity, reason).
    params = models.JSONField(default=dict, blank=True, db_default={})
    original_filename = models.CharField(max_length=255, blank=True, default='')
    file_sha256 = models.CharField(max_length=64)
    #: The normalised rows with what each one would do (`trade_in_tariff_io.preview`).
    rows = models.JSONField(default=list, blank=True)
    summary = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['company', 'created_at'])]

    def __str__(self):
        return f'Carga de tarifario {self.pk} · {self.status}'


class TradeInTariffEntry(models.Model):
    """
    One device of the company's reception tariff, in the company's own words. Its identity (`device_key`, the five
    words folded) never changes: a different device is another entry. Deactivated, never deleted.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_tariff_entries')
    #: The company's catalogue model this entry is (the shared device selector finds it through this link). Optional:
    #: a shop receives models it no longer sells.
    product_model = models.ForeignKey(
        'ProductModel', on_delete=models.SET_NULL, null=True, blank=True, related_name='trade_in_tariff_entries')
    brand = models.CharField(max_length=80)
    model_name = models.CharField(max_length=160)
    capacity = models.CharField(max_length=40, blank=True, default='')
    sim = models.CharField(max_length=40, blank=True, default='')
    region = models.CharField(max_length=40, blank=True, default='')
    #: Written only by `trade_in_tariff.device_key`: the five words folded and joined. Unique per company.
    device_key = models.CharField(max_length=400)
    is_active = models.BooleanField(default=True)
    deactivated_at = models.DateTimeField(null=True, blank=True)
    deactivated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    deactivation_reason = models.CharField(max_length=300, blank=True, default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['brand', 'model_name', 'capacity', 'sim', 'region', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'device_key'], name='trade_in_tariff_entry_device_unique'),
            models.CheckConstraint(condition=~models.Q(brand='') & ~models.Q(model_name=''),
                                   name='trade_in_tariff_entry_names_present'),
        ]
        indexes = [
            models.Index(fields=['company', 'brand', 'model_name']),
            models.Index(fields=['company', 'is_active']),
        ]

    def __str__(self):
        return ' '.join(part for part in (self.brand, self.model_name, self.capacity, self.sim, self.region) if part)

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.product_model_id and self.company_id and self.product_model.company_id != self.company_id:
            raise ValidationError({'product_model': ['El modelo no pertenece a esta empresa.']})
        return super().save(*args, **kwargs)


class TradeInTariffVersion(models.Model):
    """
    The money of one tariff entry from a date on. Append-only: once decided (approved, rejected, withdrawn) its terms
    never change; a new price is a new version. In force on a day: the APPROVED version with the highest number that
    has started by that day (company's local date), of an ACTIVE entry, if it has not ended; an ended newer version
    never hands the day back to an older one (`trade_in_tariff.effective_version`).
    """

    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_WITHDRAWN = 'withdrawn'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pendiente de aprobación'),
        (STATUS_APPROVED, 'Aprobada'),
        (STATUS_REJECTED, 'Rechazada'),
        (STATUS_WITHDRAWN, 'Retirada'),
    ]

    #: How an approved version was approved.
    APPROVAL_APPROVER = 'approver'      # by somebody else holding the approve capability
    APPROVAL_SELF = 'self'              # by its own proposer, holding `approve_own`, with a reason
    APPROVAL_POLICY = 'policy'          # by the company's policy: the change was not relevant
    APPROVAL_KIND_CHOICES = [
        (APPROVAL_APPROVER, 'Aprobación de otra persona'),
        (APPROVAL_SELF, 'Aprobación propia'),
        (APPROVAL_POLICY, 'Aprobada por política'),
    ]

    SOURCE_MANUAL = 'manual'
    SOURCE_IMPORT = 'import'
    SOURCE_BULK = 'bulk'
    SOURCE_COPY = 'copy'
    SOURCE_CHOICES = [(SOURCE_MANUAL, 'Panel'), (SOURCE_IMPORT, 'Carga de Excel'), (SOURCE_BULK, 'Cambio masivo'),
                      (SOURCE_COPY, 'Duplicado')]

    #: The columns that ARE the terms. Once a version is decided none of them changes again.
    TERMS_FIELDS = frozenset({
        'company', 'company_id', 'entry', 'entry_id', 'number', 'currency', 'base_reception_value',
        'refurbishment_cost', 'resale_value', 'target_margin', 'max_reception_value', 'valid_from', 'valid_until',
        'reason', 'source', 'import_batch', 'import_batch_id', 'previous', 'previous_id', 'approval_reasons',
        'proposed_by', 'proposed_by_id', 'proposed_at',
    })

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    entry = models.ForeignKey(TradeInTariffEntry, on_delete=models.PROTECT, related_name='versions')
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)
    currency = models.CharField(max_length=3, default='PEN')
    #: What the shop pays for the device in good order, before the valuation rules.
    base_reception_value = models.DecimalField(max_digits=12, decimal_places=2)
    #: Estimates, INTERNAL (never printed, never shown to a customer). Empty = not estimated.
    refurbishment_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    resale_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    target_margin = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    #: The ceiling: no valuation of this device goes above it, whatever the rules say.
    max_reception_value = models.DecimalField(max_digits=12, decimal_places=2)
    #: First and last day (inclusive) in force, in the company's time zone. No end = until replaced.
    valid_from = models.DateField()
    valid_until = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True, default='')
    source = models.CharField(max_length=8, choices=SOURCE_CHOICES, default=SOURCE_MANUAL)
    import_batch = models.ForeignKey(
        TradeInTariffImport, on_delete=models.PROTECT, null=True, blank=True, related_name='versions')
    #: The version a RISE of this one was measured against: the last one a PERSON approved (`approver`/`self`), or the
    #: latest approved when none was (`trade_in_tariff.rise_reference`). The latest approved at proposal time, which
    #: decides the validity and start reasons, is in the proposal's audit and in the API (`compared_with`).
    previous = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    #: Why it needed an approver (`new_entry`, `base_increase`, `max_increase`, `validity_extended`, `policy_all`).
    approval_reasons = models.JSONField(default=list, blank=True)
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    proposed_at = models.DateTimeField(default=timezone.now)
    approval_kind = models.CharField(max_length=10, choices=APPROVAL_KIND_CHOICES, blank=True, default='')
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        # `entry_id`, not `entry`: ordering by the relation would JOIN the entry (and lock it with a version).
        ordering = ['entry_id', '-number']
        constraints = [
            models.UniqueConstraint(fields=['entry', 'number'], name='trade_in_tariff_version_number_unique'),
            # ONE change waiting per device: a second one would be decided against stale numbers.
            models.UniqueConstraint(fields=['entry'], condition=models.Q(status='pending'),
                                    name='trade_in_tariff_version_one_pending'),
            models.CheckConstraint(condition=models.Q(number__gte=1), name='trade_in_tariff_version_number_positive'),
            models.CheckConstraint(
                condition=models.Q(base_reception_value__gte=Decimal('0.00'))
                & models.Q(max_reception_value__gte=Decimal('0.00')),
                name='trade_in_tariff_version_values_non_negative'),
            models.CheckConstraint(
                condition=(models.Q(refurbishment_cost__isnull=True) | models.Q(refurbishment_cost__gte=Decimal('0.00')))
                & (models.Q(resale_value__isnull=True) | models.Q(resale_value__gte=Decimal('0.00')))
                & (models.Q(target_margin__isnull=True) | models.Q(target_margin__gte=Decimal('0.00'))),
                name='trade_in_tariff_version_estimates_non_negative'),
            models.CheckConstraint(condition=models.Q(base_reception_value__lte=models.F('max_reception_value')),
                                   name='trade_in_tariff_version_base_within_max'),
            models.CheckConstraint(
                condition=models.Q(valid_until__isnull=True) | models.Q(valid_until__gte=models.F('valid_from')),
                name='trade_in_tariff_version_window_ordered'),
        ]
        indexes = [models.Index(fields=['company', 'status'])]

    def __str__(self):
        return f'{self.entry_id} · v{self.number} · {self.status}'

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.entry_id and self.company_id and self.entry.company_id != self.company_id:
            raise ValidationError('La versión y su entrada tienen que ser de la misma empresa.')
        if self.pk is not None:
            row = TradeInTariffVersion.objects.filter(pk=self.pk).values_list('status', 'valid_from').first()
            stored, stored_from = row if row else (None, None)
            # Once decided it is evidence: the services stamp its decision through `update_fields`, never its terms.
            if stored is not None and stored != self.STATUS_PENDING:
                raise ValidationError('Una versión decidida del tarifario no se modifica: propone una nueva.')
            allowed = set(kwargs.get('update_fields') or [])
            terms = self.TERMS_FIELDS
            if (self.status == self.STATUS_APPROVED and 'status' in allowed and stored_from is not None
                    and self.valid_from >= stored_from):
                # The one term approval may touch, in the same save that approves it and only FORWARD: a start that
                # passed while it waited moves to the approval day. Never earlier, never outside the approval.
                terms = terms - {'valid_from'}
            if stored == self.STATUS_PENDING and (not allowed or (allowed & terms)):
                raise ValidationError('Los importes de una versión propuesta no se modifican: retírala y propone otra.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una versión del tarifario no se borra: queda como historial.')


# =============================================================================
# TRADE-IN VALUATION PRO · Phase 2 — the valuation rules (docs/adr-trade-in-valuation.md §3.2, §6)
# =============================================================================
#
# What a used device LOSES from its tariff value, per company and in the company's words. Groups and factors are the
# company's questions; rules live in VERSIONS of the whole set, edited as a draft, approved by somebody else (or by the
# proposer holding `approve_own`, with a reason) and never rewritten after. A version freezes the groups and factors it
# was proposed with (`snapshot`), so renaming a factor or changing a group's cap later never changes what an approved
# version computes. The calculation itself is pure (`trade_in_valuation.calculate`) and writes nothing.


class TradeInFactorGroup(models.Model):
    """A group of questions (battery, cosmetics…) and how its deductions combine. `kind` is a closed technical vocabulary;
    the name, order and caps are the company's."""

    KIND_BATTERY = 'battery'
    KIND_COSMETIC = 'cosmetic'
    KIND_FUNCTIONAL = 'functional'
    KIND_REPAIRS = 'repairs'
    KIND_ACCESSORIES = 'accessories'
    KIND_CUSTOM = 'custom'
    KIND_CHOICES = [
        (KIND_BATTERY, 'Batería'), (KIND_COSMETIC, 'Estética'), (KIND_FUNCTIONAL, 'Funcionamiento'),
        (KIND_REPAIRS, 'Reparaciones y reemplazos'), (KIND_ACCESSORIES, 'Accesorios y caja'), (KIND_CUSTOM, 'Otro'),
    ]

    COMBINE_MAX = 'max'
    COMBINE_SUM = 'sum'
    COMBINE_CHOICES = [(COMBINE_MAX, 'Sólo la mayor deducción del grupo'), (COMBINE_SUM, 'Suma de las deducciones')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_factor_groups')
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    name = models.CharField(max_length=80)
    combine = models.CharField(max_length=4, choices=COMBINE_CHOICES, default=COMBINE_MAX)
    #: The group never deducts more than this percentage of the base value. Empty = no cap of its own.
    group_cap_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'name', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'name'], name='trade_in_factor_group_name_unique'),
            models.CheckConstraint(
                condition=models.Q(group_cap_percent__isnull=True)
                | (models.Q(group_cap_percent__gte=Decimal('0.00')) & models.Q(group_cap_percent__lte=Decimal('100.00'))),
                name='trade_in_factor_group_cap_percent'),
        ]

    def __str__(self):
        return self.name


class TradeInFactor(models.Model):
    """One question of the assessment, in the company's words. `component` names what it is about («pantalla»): two
    deductions on the same component never both count (docs/adr-trade-in-valuation.md §6 step 5)."""

    INPUT_CHECK = 'check'
    INPUT_PERCENT = 'percent'
    INPUT_CHOICE = 'choice'
    INPUT_BOOLEAN = 'boolean'
    #: Trade-in v2 · E1 (0211): a number ≥ 0 up to the question's own maximum (battery cycles…), ruled by ranges.
    INPUT_NUMBER = 'number'
    INPUT_CHOICES = [
        (INPUT_CHECK, 'Resultado de prueba'), (INPUT_PERCENT, 'Porcentaje'), (INPUT_CHOICE, 'Opciones de la empresa'),
        (INPUT_BOOLEAN, 'Sí / No'), (INPUT_NUMBER, 'Número'),
    ]
    #: The outcomes of a technical check (closed).
    CHECK_OUTCOMES = ('works', 'detail', 'not_working', 'replaced', 'not_verified', 'not_applicable')

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_factors')
    group = models.ForeignKey(TradeInFactorGroup, on_delete=models.PROTECT, related_name='factors')
    code = models.SlugField(max_length=60)
    label = models.CharField(max_length=120)
    input = models.CharField(max_length=8, choices=INPUT_CHOICES)
    #: For `choice`: the company's options, a short list of texts.
    options = models.JSONField(default=list, blank=True)
    component = models.CharField(max_length=60, blank=True, default='')
    #: Optional filters: the factor is asked only of these devices (folded comparison). Empty = every device.
    applies_brand = models.CharField(max_length=80, blank=True, default='')
    applies_model_name = models.CharField(max_length=160, blank=True, default='')
    #: PROTECT: deleting the model must not silently widen the question to every device.
    applies_product_model = models.ForeignKey(
        'ProductModel', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    requires_photo = models.BooleanField(default=False)
    #: E1 (0211). A NUMBER question's unit, in the company's words («ciclos»), and its own maximum.
    unit = models.CharField(max_length=20, blank=True, default='', db_default='')
    number_max = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True, default=None,
                                     db_default=None)
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'label', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'], name='trade_in_factor_code_unique'),
            models.CheckConstraint(
                condition=models.Q(number_max__isnull=True)
                | (models.Q(number_max__gt=Decimal('0.00')) & models.Q(number_max__lte=Decimal('1000000.00'))),
                name='trade_in_factor_number_max'),
        ]

    def __str__(self):
        return self.label

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.group_id and self.company_id and self.group.company_id != self.company_id:
            raise ValidationError({'group': ['El grupo no pertenece a esta empresa.']})
        if (self.applies_product_model_id and self.company_id
                and self.applies_product_model.company_id != self.company_id):
            raise ValidationError({'applies_product_model': ['El modelo no pertenece a esta empresa.']})
        if self.pk is not None:
            stored = TradeInFactor.objects.filter(pk=self.pk).values_list('code', 'input').first()
            # Rules and frozen versions refer to the code and read answers by the kind: neither ever changes.
            if stored is not None and stored != (self.code, self.input):
                raise ValidationError('El código y el tipo de respuesta de una pregunta no cambian: crea otra.')
        return super().save(*args, **kwargs)


class TradeInRuleSetVersion(models.Model):
    """
    The whole set of valuation rules of a company from a date on. Edited as a `draft`; proposed (`pending`) it freezes
    its groups and factors in `snapshot`; decided, it is never rewritten. In force on a day: like the tariff, the
    newest approved version that has started, if it has not ended (`trade_in_rules.effective_rule_set`).
    """

    STATUS_DRAFT = 'draft'
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_WITHDRAWN = 'withdrawn'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Borrador'), (STATUS_PENDING, 'Pendiente de aprobación'), (STATUS_APPROVED, 'Aprobada'),
        (STATUS_REJECTED, 'Rechazada'), (STATUS_WITHDRAWN, 'Retirada'),
    ]
    APPROVAL_APPROVER = 'approver'
    APPROVAL_SELF = 'self'
    APPROVAL_KIND_CHOICES = [(APPROVAL_APPROVER, 'Aprobación de otra persona'), (APPROVAL_SELF, 'Aprobación propia')]

    #: What a proposal freezes: once out of draft none of these change again (the decision fields do, once).
    TERMS_FIELDS = frozenset({'company', 'company_id', 'number', 'valid_from', 'valid_until', 'reason', 'snapshot',
                              'proposed_by', 'proposed_by_id', 'proposed_at', 'source_version', 'source_version_id',
                              'contributor_ids'})
    #: The only moves: a draft is proposed or withdrawn; a pending set is approved, rejected or withdrawn.
    TRANSITIONS = {STATUS_DRAFT: frozenset({STATUS_DRAFT, STATUS_PENDING, STATUS_WITHDRAWN}),
                   STATUS_PENDING: frozenset({STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED, STATUS_WITHDRAWN})}

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_rule_set_versions')
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True, default='')
    #: The version this draft was copied from, if any.
    source_version = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    #: Frozen at proposal: the groups and factors the rules refer to, as they were (`trade_in_rules.snapshot_of`).
    snapshot = models.JSONField(default=dict, blank=True)
    #: Everyone who wrote this set while it was a draft (opened it, added, edited or removed a rule, proposed it): any
    #: of them approving it is approving their own work (`approve_own`). User ids, written only by the services.
    contributor_ids = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    proposed_at = models.DateTimeField(null=True, blank=True)
    approval_kind = models.CharField(max_length=10, choices=APPROVAL_KIND_CHOICES, blank=True, default='')
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        ordering = ['company_id', '-number']
        constraints = [
            models.UniqueConstraint(fields=['company', 'number'], name='trade_in_rule_set_number_unique'),
            # One draft and one pending change per company: a second one would be decided against stale rules.
            models.UniqueConstraint(fields=['company'], condition=models.Q(status='draft'),
                                    name='trade_in_rule_set_one_draft'),
            models.UniqueConstraint(fields=['company'], condition=models.Q(status='pending'),
                                    name='trade_in_rule_set_one_pending'),
            models.CheckConstraint(condition=models.Q(number__gte=1), name='trade_in_rule_set_number_positive'),
            models.CheckConstraint(
                condition=models.Q(status='draft') | models.Q(valid_from__isnull=False),
                name='trade_in_rule_set_proposed_has_start'),
            models.CheckConstraint(
                condition=models.Q(valid_until__isnull=True) | models.Q(valid_from__isnull=True)
                | models.Q(valid_until__gte=models.F('valid_from')),
                name='trade_in_rule_set_window_ordered'),
        ]

    def __str__(self):
        return f'Reglas v{self.number} · {self.status}'

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            row = TradeInRuleSetVersion.objects.filter(pk=self.pk).values_list('status', 'valid_from').first()
            stored, stored_from = row if row else (None, None)
            if stored in (self.STATUS_APPROVED, self.STATUS_REJECTED, self.STATUS_WITHDRAWN):
                raise ValidationError('Una versión decidida de las reglas no se modifica: crea un borrador nuevo.')
            if stored is not None and self.status not in self.TRANSITIONS[stored]:
                raise ValidationError('Un borrador de reglas se propone antes de aprobarse.')
            if stored == self.STATUS_PENDING:
                allowed = set(kwargs.get('update_fields') or [])
                terms = self.TERMS_FIELDS
                if (self.status == self.STATUS_APPROVED and 'status' in allowed and stored_from is not None
                        and self.valid_from is not None and self.valid_from >= stored_from):
                    terms = terms - {'valid_from'}   # a start that passed while it waited moves to the approval day
                if not allowed or (allowed & terms):
                    raise ValidationError('Una versión propuesta de las reglas no se modifica: retírala y edita un '
                                          'borrador.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una versión de las reglas no se borra: se retira y queda como historial.')


class TradeInRule(models.Model):
    """
    One rule of a version: WHEN a factor's answer is this, the EFFECT is that. Money effects compete (one per factor,
    by priority); status effects all apply (docs/adr-trade-in-valuation.md §6 step 3). Written only while its version
    is a draft.
    """

    EFFECT_NONE = 'none'
    EFFECT_FIXED = 'fixed'
    EFFECT_PERCENT = 'percent'
    EFFECT_REPAIR_COST = 'repair_cost'
    EFFECT_REQUIRES_APPROVAL = 'requires_approval'
    EFFECT_PENDING_VERIFICATION = 'pending_verification'
    EFFECT_NOT_ELIGIBLE = 'not_eligible'
    EFFECT_CHOICES = [
        (EFFECT_NONE, 'Sin penalización'), (EFFECT_FIXED, 'Importe fijo'), (EFFECT_PERCENT, 'Porcentaje del valor base'),
        (EFFECT_REPAIR_COST, 'Costo de reparación'), (EFFECT_REQUIRES_APPROVAL, 'Requiere aprobación'),
        (EFFECT_PENDING_VERIFICATION, 'Pendiente de verificación'), (EFFECT_NOT_ELIGIBLE, 'No apto para recepción'),
    ]
    MONEY_EFFECTS = frozenset({EFFECT_NONE, EFFECT_FIXED, EFFECT_PERCENT, EFFECT_REPAIR_COST})
    STATUS_EFFECTS = frozenset({EFFECT_REQUIRES_APPROVAL, EFFECT_PENDING_VERIFICATION, EFFECT_NOT_ELIGIBLE})

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    version = models.ForeignKey(TradeInRuleSetVersion, on_delete=models.PROTECT, related_name='rules')
    factor = models.ForeignKey(TradeInFactor, on_delete=models.PROTECT, related_name='rules')
    #: WHEN: an outcome (check, choice, boolean as «true»/«false») or a range [gte, lt) of a percentage or (E1) a
    #: number. At least one. Widened in 0211 so a number question (battery cycles) has its ranges too.
    when_outcome = models.CharField(max_length=60, blank=True, default='')
    when_percent_gte = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    when_percent_lt = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    effect = models.CharField(max_length=24, choices=EFFECT_CHOICES)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    #: E1 (0211). A percentage rule's cap: its deduction is min(base × percent / 100, this). Only on `percent`.
    max_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, default=None,
                                     db_default=None)
    priority = models.IntegerField(default=0)
    #: Who answers for this rule (the owner's «responsable»).
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    notes = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        ordering = ['version_id', 'factor_id', '-priority', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(when_outcome='') | models.Q(when_percent_gte__isnull=False)
                | models.Q(when_percent_lt__isnull=False),
                name='trade_in_rule_has_a_condition'),
            models.CheckConstraint(
                condition=(models.Q(effect__in=['fixed', 'repair_cost']) & models.Q(amount__isnull=False)
                           & models.Q(amount__gte=Decimal('0.00')) & models.Q(percent__isnull=True)
                           & models.Q(max_amount__isnull=True))
                | (models.Q(effect='percent') & models.Q(percent__isnull=False) & models.Q(percent__gte=Decimal('0.00'))
                   & models.Q(percent__lte=Decimal('100.00')) & models.Q(amount__isnull=True)
                   & (models.Q(max_amount__isnull=True) | models.Q(max_amount__gte=Decimal('0.00'))))
                | (models.Q(effect__in=['none', 'requires_approval', 'pending_verification', 'not_eligible'])
                   & models.Q(amount__isnull=True) & models.Q(percent__isnull=True) & models.Q(max_amount__isnull=True)),
                name='trade_in_rule_effect_fields_v2'),
        ]
        indexes = [models.Index(fields=['version', 'factor'])]

    def __str__(self):
        return f'{self.factor_id} · {self.effect}'

    def _version_status(self):
        return TradeInRuleSetVersion.objects.filter(pk=self.version_id).values_list('status', flat=True).first()

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.version_id and self._version_status() not in (None, TradeInRuleSetVersion.STATUS_DRAFT):
            raise ValidationError('Las reglas de una versión que salió de borrador no se modifican.')
        if not (self.company_id == self.version.company_id == self.factor.company_id):
            raise ValidationError('La regla, su versión y su factor tienen que ser de la misma empresa.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self._version_status() not in (None, TradeInRuleSetVersion.STATUS_DRAFT):
            raise ValidationError('Las reglas de una versión que salió de borrador no se borran.')
        return super().delete(*args, **kwargs)


# =============================================================================
# TRADE-IN VALUATION PRO · Phase 3 — eligibility and the assisted identity check (adr-trade-in-valuation.md §3.3)
# =============================================================================
#
# A DEVICE CHECK is the security half of an assessment: the device's identifiers (kept only as a keyed digest and the
# last four characters, never in full: D6/D10), the answers to the blockers, and the identity records a person wrote
# after consulting an OFFICIAL source by hand (no invented API, no scraping). Phase 4's assessment points at one.
# Nothing here receives, buys, pays or credits a device.


class TradeInVerificationSource(models.Model):
    """Where the company's staff check a device by hand (e.g. its regulator's public IMEI lookup): the company's data."""

    IDENTIFIER_IMEI = 'imei'
    IDENTIFIER_SERIAL = 'serial'
    IDENTIFIER_CHOICES = [(IDENTIFIER_IMEI, 'IMEI'), (IDENTIFIER_SERIAL, 'Número de serie')]
    #: What a source can say (closed).
    CHECK_CHOICES = ('theft_report', 'activation_lock', 'previous_account', 'mdm')

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_verification_sources')
    name = models.CharField(max_length=120)
    url = models.URLField(max_length=300)
    identifier = models.CharField(max_length=8, choices=IDENTIFIER_CHOICES, default=IDENTIFIER_IMEI)
    checks = models.JSONField(default=list, blank=True)
    instructions = models.TextField(max_length=1000, blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'name'], name='trade_in_verification_source_name_unique'),
            models.CheckConstraint(condition=models.Q(url__startswith='https://'),
                                   name='trade_in_verification_source_https'),
        ]

    def __str__(self):
        return self.name


class TradeInDeviceCheck(models.Model):
    """
    The identity and security check of ONE device offered at one branch. Identifiers are kept only as a keyed digest
    (`trade_in_eligibility.digest`, never in a response or the audit) and their last four characters.
    """

    STATUS_OPEN = 'open'
    STATUS_CLOSED = 'closed'
    STATUS_CHOICES = [(STATUS_OPEN, 'Abierta'), (STATUS_CLOSED, 'Cerrada')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_device_checks')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='trade_in_device_checks')
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=STATUS_OPEN)
    #: As the customer and the counter describe it; free text, never an identifier.
    description = models.CharField(max_length=200, blank=True, default='')
    has_imei = models.BooleanField(default=True)
    imei_last4 = models.CharField(max_length=4, blank=True, default='')
    imei_digest = models.CharField(max_length=64, blank=True, default='')
    #: The IMEI as typed did not pass its check digit: the device is NOT ELIGIBLE (`imei_invalid`).
    imei_valid = models.BooleanField(default=True)
    imei2_last4 = models.CharField(max_length=4, blank=True, default='')
    imei2_digest = models.CharField(max_length=64, blank=True, default='')
    imei2_valid = models.BooleanField(default=True)
    serial_last4 = models.CharField(max_length=4, blank=True, default='')
    serial_digest = models.CharField(max_length=64, blank=True, default='')
    #: Server findings at creation: the IMEI is a live unit of this company's stock, or an open check's.
    duplicate_of = models.CharField(max_length=20, blank=True, default='')
    #: Informative (D9 pending): this company sold or wrote off a unit with this IMEI.
    known_to_company = models.BooleanField(default=False)
    #: The blockers this check must answer, FROZEN at creation ({code: label}): a later policy change never makes an
    #: answered block disappear, nor a new requirement appear on a check already under way.
    required_blockers = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    close_reason = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(has_imei=True) & ~models.Q(imei_digest=''))
                | (models.Q(has_imei=False) & models.Q(imei_digest='') & models.Q(imei2_digest='')
                   & ~models.Q(serial_digest='')),
                name='trade_in_device_check_identified'),
            models.CheckConstraint(
                condition=(models.Q(imei_last4='') | models.Q(imei_last4__regex=r'^[0-9]{4}$'))
                & (models.Q(imei2_last4='') | models.Q(imei2_last4__regex=r'^[0-9]{4}$')),
                name='trade_in_device_check_imei_last4_only'),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'imei_digest']),
        ]

    def __str__(self):
        return f'Comprobación {self.pk}'

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.branch_id and self.company_id and self.branch.company_id != self.company_id:
            raise ValidationError({'branch': ['La sucursal no pertenece a esta empresa.']})
        return super().save(*args, **kwargs)


class TradeInBlockerAnswer(models.Model):
    """The answer to one blocker of one check. Written only while the check is open; every change is audited."""

    ANSWER_CLEAR = 'clear'
    ANSWER_BLOCKED = 'blocked'
    ANSWER_NOT_VERIFIED = 'not_verified'
    ANSWER_CHOICES = [(ANSWER_CLEAR, 'Sin problema'), (ANSWER_BLOCKED, 'Bloqueado'),
                      (ANSWER_NOT_VERIFIED, 'Sin verificar')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    device_check = models.ForeignKey(TradeInDeviceCheck, on_delete=models.PROTECT, related_name='blocker_answers')
    code = models.CharField(max_length=60)
    answer = models.CharField(max_length=14, choices=ANSWER_CHOICES)
    note = models.CharField(max_length=300, blank=True, default='')
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    answered_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['code']
        constraints = [
            models.UniqueConstraint(fields=['device_check', 'code'], name='trade_in_blocker_answer_unique'),
        ]

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.device_check.company_id != self.company_id:
            raise ValidationError('La respuesta y su comprobación tienen que ser de la misma empresa.')
        if self.device_check.status != TradeInDeviceCheck.STATUS_OPEN:
            raise ValidationError('Una comprobación cerrada no se modifica.')
        return super().save(*args, **kwargs)


class TradeInIdentityRecord(models.Model):
    """
    What a person saw when they consulted an official source about one identifier of the device (or what they
    declared after checking the device itself). Append-only: a newer record supersedes, never rewrites. No evidence
    file is stored until D6 is decided.
    """

    RESULT_NO_REPORT = 'no_report'
    RESULT_REPORTED = 'reported'
    RESULT_INVALID = 'invalid'
    RESULT_NOT_FOUND = 'not_found'
    RESULT_UNAVAILABLE = 'unavailable'
    RESULT_DECLARED_CLEAR = 'declared_clear'
    RESULT_CHOICES = [
        (RESULT_NO_REPORT, 'Sin reporte'), (RESULT_REPORTED, 'Reportado (robo o pérdida)'),
        (RESULT_INVALID, 'Identificador inválido'), (RESULT_NOT_FOUND, 'No encontrado'),
        (RESULT_UNAVAILABLE, 'Fuente no disponible'), (RESULT_DECLARED_CLEAR, 'Declarado sin bloqueos'),
    ]
    SLOT_IMEI = 'imei'
    SLOT_IMEI2 = 'imei2'
    SLOT_SERIAL = 'serial'
    SLOT_CHOICES = [(SLOT_IMEI, 'IMEI 1'), (SLOT_IMEI2, 'IMEI 2'), (SLOT_SERIAL, 'Número de serie')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    device_check = models.ForeignKey(TradeInDeviceCheck, on_delete=models.PROTECT,
                                     related_name='identity_records')
    slot = models.CharField(max_length=8, choices=SLOT_CHOICES)
    #: The official source consulted; empty only for a declaration about the device itself (`declared_clear`).
    source = models.ForeignKey(TradeInVerificationSource, on_delete=models.PROTECT, null=True, blank=True,
                               related_name='records')
    result = models.CharField(max_length=16, choices=RESULT_CHOICES)
    #: When the person consulted the source (declared by them, never in the future).
    checked_at = models.DateTimeField()
    valid_until = models.DateTimeField()
    note = models.CharField(max_length=300, blank=True, default='')
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-checked_at', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(valid_until__gt=models.F('checked_at')),
                                   name='trade_in_identity_record_validity'),
            models.CheckConstraint(
                condition=models.Q(source__isnull=False) | models.Q(result='declared_clear'),
                name='trade_in_identity_record_source_or_declaration'),
        ]
        indexes = [models.Index(fields=['device_check', 'slot'])]

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            raise ValidationError('Un registro de verificación no se modifica: registra otro.')
        if self.device_check.company_id != self.company_id or (self.source_id and self.source.company_id != self.company_id):
            raise ValidationError('El registro, su comprobación y su fuente tienen que ser de la misma empresa.')
        if self.device_check.status != TradeInDeviceCheck.STATUS_OPEN:
            raise ValidationError('Una comprobación cerrada no se modifica.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Un registro de verificación no se borra.')


# =============================================================================
# TRADE-IN VALUATION PRO · Phase 4 — the assessment and its calculation (docs/adr-trade-in-valuation.md §3.4, §5, §6)
# =============================================================================
#
# An ASSESSMENT is one device of one customer valued at one branch: its device check (phase 3: identity and
# security), its tariff entry, the answers to the company's questions, and a frozen calculation (tariff version, rule
# set version, lines, values, eligibility). It never buys, receives, pays or credits anything: phase 5 quotes it, and
# only TRADE-IN-01B (D1-D12) may ever receive the device.


class TradeInAssessment(models.Model):
    STATUS_DRAFT = 'draft'
    STATUS_CALCULATED = 'calculated'
    STATUS_APPROVED = 'approved'
    STATUS_QUOTED = 'quoted'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Borrador'), (STATUS_CALCULATED, 'Calculada'), (STATUS_APPROVED, 'Aprobada'),
        (STATUS_QUOTED, 'Cotizada'), (STATUS_CANCELLED, 'Anulada'),
    ]
    #: Answers and the calculation are written only in these.
    EDITABLE = frozenset({STATUS_DRAFT, STATUS_CALCULATED})

    PURPOSE_VALUATION = 'valuation_only'
    PURPOSE_TRADE_TOWARDS = 'trade_towards'
    PURPOSE_CHOICES = [(PURPOSE_VALUATION, 'Sólo valorización'), (PURPOSE_TRADE_TOWARDS, 'Parte de pago')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_assessments')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='trade_in_assessments')
    #: Per company, never reused (`trade_in_assessment.next_number`); shown as EVA-000001.
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    purpose = models.CharField(max_length=14, choices=PURPOSE_CHOICES, default=PURPOSE_VALUATION)
    device_check = models.ForeignKey('TradeInDeviceCheck', on_delete=models.PROTECT, related_name='assessments')
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    tariff_entry = models.ForeignKey('TradeInTariffEntry', on_delete=models.PROTECT, related_name='assessments')
    #: The device's words, copied from the tariff entry when the assessment opened.
    brand = models.CharField(max_length=80)
    model_name = models.CharField(max_length=160)
    capacity = models.CharField(max_length=40, blank=True, default='')
    sim = models.CharField(max_length=40, blank=True, default='')
    region = models.CharField(max_length=40, blank=True, default='')
    #: `trade_towards`: the product the customer is buying, or the sales quote it is in (price copied at calculation).
    target_product = models.ForeignKey('Product', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    target_sales_quote = models.ForeignKey('SalesQuote', on_delete=models.PROTECT, null=True, blank=True,
                                           related_name='+')
    # --- the frozen calculation (`trade_in_assessment.calculate`) -------------------------------------------
    tariff_version = models.ForeignKey('TradeInTariffVersion', on_delete=models.PROTECT, null=True, blank=True,
                                       related_name='+')
    rule_set_version = models.ForeignKey('TradeInRuleSetVersion', on_delete=models.PROTECT, null=True, blank=True,
                                         related_name='+')
    calculation = models.JSONField(default=dict, blank=True)
    eligibility = models.CharField(max_length=24, blank=True, default='')
    computed_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    offered_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    adjustment_reason = models.CharField(max_length=300, blank=True, default='')
    needs_approval = models.BooleanField(default=False)
    target_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    difference = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    #: E1 (0211). INTERNAL: what the customer asks for the device. Never printed, never in the audit, never a cap.
    customer_asking_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, default=None,
                                                db_default=None)
    #: E1 (0211). The palette options chosen in «Configuración» (colour included): sorted option ids of the model of
    #: the tariff entry. They describe the device; they never change its value.
    device_options = models.JSONField(default=list, blank=True, db_default=[])
    calculated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    calculated_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_note = models.CharField(max_length=300, blank=True, default='')
    #: Phase 5a (0198): how it was approved — `approver` (somebody else) or `self` (`approve_own`, with a reason).
    #: A quote generated from it carries it. `db_default` for the previous release.
    approval_kind = models.CharField(max_length=10, blank=True, default='', db_default='')
    #: Everyone who shaped this valuation (opened it, changed its details, answered, calculated): none of them
    #: approves it. User ids, written only by the services.
    contributor_ids = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True, default='')
    # --- evidence hold (0213, docs/politica-conservacion-fotos-parte-de-pago.md) -------------------------------
    #: A device received or a case in dispute: while set, no photo of this assessment is ever purged or withdrawn.
    #: Written only by `trade_in_photos.hold_evidence` / `release_evidence` (audited, without the texts: they live
    #: here). A release keeps the last hold readable and says who released it, when and why; a new hold clears the
    #: release. It describes the evidence, never the valuation, so it is the one thing a quoted or cancelled assessment
    #: still accepts. `db_default` for the previous release (it ignores the columns).
    EVIDENCE_RECEPTION = 'reception'
    EVIDENCE_DISPUTE = 'dispute'
    EVIDENCE_LEGAL = 'legal'
    EVIDENCE_ADMINISTRATIVE = 'administrative'
    EVIDENCE_HOLD_KIND_CHOICES = [
        (EVIDENCE_RECEPTION, 'Equipo recibido'), (EVIDENCE_DISPUTE, 'Caso en disputa'),
        (EVIDENCE_LEGAL, 'Obligación legal o contractual'), (EVIDENCE_ADMINISTRATIVE, 'Retención administrativa'),
    ]
    evidence_hold = models.BooleanField(default=False, db_default=False)
    #: Why the evidence is held (owner, 2026-12-07); every kind keeps the photos out of the purge alike.
    evidence_hold_kind = models.CharField(max_length=16, choices=EVIDENCE_HOLD_KIND_CHOICES, blank=True, default='',
                                          db_default='')
    evidence_hold_reason = models.CharField(max_length=300, blank=True, default='', db_default='')
    evidence_hold_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    evidence_hold_at = models.DateTimeField(null=True, blank=True)
    evidence_hold_release_reason = models.CharField(max_length=300, blank=True, default='', db_default='')
    evidence_hold_released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    evidence_hold_released_at = models.DateTimeField(null=True, blank=True)

    HOLD_FIELDS = frozenset({'evidence_hold', 'evidence_hold_kind', 'evidence_hold_reason', 'evidence_hold_by',
                             'evidence_hold_by_id', 'evidence_hold_at', 'evidence_hold_release_reason',
                             'evidence_hold_released_by', 'evidence_hold_released_by_id', 'evidence_hold_released_at'})

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'number'], name='trade_in_assessment_number_unique'),
            # A hold always says what kind it is, why and since when.
            models.CheckConstraint(
                condition=models.Q(evidence_hold=False)
                | (~models.Q(evidence_hold_reason='') & models.Q(evidence_hold_at__isnull=False)
                   & models.Q(evidence_hold_kind__in=['reception', 'dispute', 'legal', 'administrative'])),
                name='trade_in_assessment_hold_has_reason'),
            # One live assessment per device check: a second one would value the same device twice.
            models.UniqueConstraint(fields=['device_check'], condition=~models.Q(status='cancelled'),
                                    name='trade_in_assessment_one_live_per_check'),
            models.CheckConstraint(
                condition=(models.Q(computed_value__isnull=True) | models.Q(computed_value__gte=Decimal('0.00')))
                & (models.Q(offered_value__isnull=True) | models.Q(offered_value__gte=Decimal('0.00')))
                & (models.Q(difference__isnull=True) | models.Q(difference__gte=Decimal('0.00'))),
                name='trade_in_assessment_values_non_negative'),
            models.CheckConstraint(
                condition=models.Q(customer_asking_price__isnull=True)
                | models.Q(customer_asking_price__gte=Decimal('0.00')),
                name='trade_in_assessment_asking_non_negative'),
            models.CheckConstraint(
                condition=models.Q(purpose='trade_towards')
                | (models.Q(target_product__isnull=True) & models.Q(target_sales_quote__isnull=True)),
                name='trade_in_assessment_target_only_when_trading'),
            models.CheckConstraint(
                condition=models.Q(status='draft') | models.Q(status='cancelled')
                | (models.Q(tariff_version__isnull=False) & models.Q(rule_set_version__isnull=False)
                   & models.Q(calculated_at__isnull=False)),
                name='trade_in_assessment_calculated_has_versions'),
        ]
        indexes = [models.Index(fields=['company', 'status'])]

    def __str__(self):
        return self.label

    @property
    def label(self) -> str:
        return f'EVA-{self.number:06d}'

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        for name in ('branch', 'device_check', 'customer', 'tariff_entry', 'target_product', 'target_sales_quote'):
            related = getattr(self, name, None) if getattr(self, f'{name}_id') else None
            if related is not None and related.company_id != self.company_id:
                raise ValidationError({name: ['No pertenece a esta empresa.']})
        fields = set(kwargs.get('update_fields') or [])
        if self.pk is not None and fields and fields <= self.HOLD_FIELDS:
            # Only the evidence hold is written: it never touches the valuation, whatever the status.
            return super().save(*args, **kwargs)
        if self.pk is not None:
            stored = TradeInAssessment.objects.filter(pk=self.pk).values_list('status', flat=True).first()
            quoted_cancel = (stored == self.STATUS_QUOTED and self.status == self.STATUS_CANCELLED
                             and fields and fields <= {'status', 'cancelled_at', 'cancel_reason', 'updated_at'})
            if stored in (self.STATUS_QUOTED, self.STATUS_CANCELLED) and not quoted_cancel:
                raise ValidationError('Una evaluación cotizada o anulada no se modifica.')
            if stored == self.STATUS_APPROVED and self.status not in (self.STATUS_QUOTED, self.STATUS_CANCELLED):
                raise ValidationError('Una evaluación aprobada no se modifica: anúlala y abre otra.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una evaluación no se borra: se anula y queda como historial (y su número no se reusa).')


# =============================================================================
# TRADE-IN VALUATION PRO · Phase 5a — the trade-in quote (docs/adr-trade-in-valuation.md §3.5, §5.3)
# =============================================================================
#
# What the shop OFFERS for a used device, until an exact instant. Revisions, never edits: a revision recomputes with
# the tariff and rules in force and supersedes the previous one, which keeps its own snapshot. It never buys, receives,
# pays or credits anything (D1-D12).


class TradeInQuote(models.Model):
    STATUS_PENDING_APPROVAL = 'pending_approval'
    STATUS_APPROVED = 'approved'
    STATUS_ISSUED = 'issued'
    STATUS_ACCEPTED = 'accepted'
    STATUS_DECLINED = 'declined'
    STATUS_EXPIRED = 'expired'
    STATUS_REJECTED = 'rejected'
    STATUS_CANCELLED = 'cancelled'
    STATUS_SUPERSEDED = 'superseded'
    STATUS_CHOICES = [
        (STATUS_PENDING_APPROVAL, 'Pendiente de aprobación'), (STATUS_APPROVED, 'Aprobada'),
        (STATUS_ISSUED, 'Emitida'), (STATUS_ACCEPTED, 'Aceptada'), (STATUS_DECLINED, 'Rechazada por el cliente'),
        (STATUS_EXPIRED, 'Vencida'), (STATUS_REJECTED, 'No aprobada'), (STATUS_CANCELLED, 'Anulada'),
        (STATUS_SUPERSEDED, 'Reemplazada'),
    ]
    #: A new revision may be written from these (the old one becomes `superseded`).
    REVISABLE = frozenset({STATUS_APPROVED, STATUS_ISSUED, STATUS_ACCEPTED, STATUS_DECLINED, STATUS_EXPIRED,
                           STATUS_REJECTED})
    #: The only moves (the services hold the rules; the model refuses any other).
    TRANSITIONS = {
        STATUS_PENDING_APPROVAL: frozenset({STATUS_APPROVED, STATUS_REJECTED, STATUS_CANCELLED, STATUS_SUPERSEDED}),
        STATUS_APPROVED: frozenset({STATUS_ISSUED, STATUS_CANCELLED, STATUS_SUPERSEDED}),
        STATUS_ISSUED: frozenset({STATUS_ACCEPTED, STATUS_DECLINED, STATUS_EXPIRED, STATUS_SUPERSEDED}),
        STATUS_ACCEPTED: frozenset({STATUS_SUPERSEDED}),
        STATUS_DECLINED: frozenset({STATUS_SUPERSEDED}),
        STATUS_EXPIRED: frozenset({STATUS_SUPERSEDED}),
        STATUS_REJECTED: frozenset({STATUS_SUPERSEDED}),
    }
    #: The offer itself: never rewritten once written.
    SNAPSHOT_FIELDS = frozenset({
        'company', 'company_id', 'branch', 'branch_id', 'assessment', 'assessment_id', 'number', 'revision',
        'origin', 'source_quote', 'source_quote_id', 'tariff_version', 'tariff_version_id', 'rule_set_version',
        'rule_set_version_id', 'calculation', 'eligibility', 'printable_eligibility', 'needs_approval',
        'computed_value', 'offered_value', 'adjustment_reason',
        'max_reception_value', 'target_price', 'difference', 'refurbishment_cost', 'resale_value', 'target_margin',
        'currency', 'conditions', 'public_uid', 'revision_reason', 'created_by', 'created_by_id',
        'customer_asking_price', 'device_colour',
    })

    APPROVAL_FIELDS = frozenset({'approval_kind', 'approved_by', 'approved_by_id', 'approved_at', 'approval_note'})
    ISSUE_FIELDS = frozenset({'issued_by', 'issued_by_id', 'issued_at', 'valid_until', 'legend_text'})

    APPROVAL_APPROVER = 'approver'
    APPROVAL_SELF = 'self'
    APPROVAL_ASSESSMENT = 'assessment'
    APPROVAL_NOT_NEEDED = 'not_needed'
    APPROVAL_KIND_CHOICES = [
        (APPROVAL_APPROVER, 'Aprobación de otra persona'), (APPROVAL_SELF, 'Aprobación propia'),
        (APPROVAL_ASSESSMENT, 'Aprobada en la evaluación'), (APPROVAL_NOT_NEEDED, 'No necesitaba aprobación'),
    ]
    #: TRADE-IN-TICKET-01: how the customer gave their answer. Part of the DECISION (with `decided_by`/`decided_at`),
    #: not of the offer: never in the snapshot, never printed, never public.
    CHANNEL_IN_PERSON = 'presencial'
    CHANNEL_WHATSAPP = 'whatsapp'
    CHANNEL_PHONE = 'telefono'
    CHANNEL_EMAIL = 'correo'
    CHANNEL_OTHER = 'otro'
    DECISION_CHANNEL_CHOICES = [
        (CHANNEL_IN_PERSON, 'Presencial'), (CHANNEL_WHATSAPP, 'WhatsApp'), (CHANNEL_PHONE, 'Teléfono'),
        (CHANNEL_EMAIL, 'Correo'), (CHANNEL_OTHER, 'Otro'),
    ]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='trade_in_quotes')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='trade_in_quotes')
    assessment = models.ForeignKey('TradeInAssessment', on_delete=models.PROTECT, related_name='quotes')
    #: Per company, shared by every revision (`CRE-000001`, `CRE-000001-R2`).
    number = models.PositiveIntegerField()
    revision = models.PositiveIntegerField(default=1)
    origin = models.CharField(max_length=10, default='new')
    source_quote = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    revision_reason = models.CharField(max_length=300, blank=True, default='')
    status = models.CharField(max_length=18, choices=STATUS_CHOICES)
    # --- the snapshot ---------------------------------------------------------------------------------------
    tariff_version = models.ForeignKey('TradeInTariffVersion', on_delete=models.PROTECT, related_name='+')
    rule_set_version = models.ForeignKey('TradeInRuleSetVersion', on_delete=models.PROTECT, related_name='+')
    calculation = models.JSONField(default=dict, blank=True)
    eligibility = models.CharField(max_length=24)
    #: What a document prints (5b): the verdict WITHOUT the approval flag (APTO / APTO CON DESCUENTOS), frozen now so
    #: an issued paper never says «requiere aprobación».
    printable_eligibility = models.CharField(max_length=24)
    needs_approval = models.BooleanField(default=False)
    computed_value = models.DecimalField(max_digits=12, decimal_places=2)
    offered_value = models.DecimalField(max_digits=12, decimal_places=2)
    adjustment_reason = models.CharField(max_length=300, blank=True, default='')
    max_reception_value = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default='PEN')
    target_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    difference = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    #: E1 (0211). INTERNAL: what the customer asked, copied with the offer; shown to the valuer, never printed.
    customer_asking_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, default=None,
                                                db_default=None)
    #: INTERNAL (adr §4): only with `sales.tradein.tariff.view` or `costs.view`; never printed or public.
    refurbishment_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    resale_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    target_margin = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    #: The company's conditions as they were when this revision was written.
    conditions = models.TextField(max_length=2000, blank=True, default='')
    #: TRADE-IN-TICKET-01 (0216): the label of the colour chosen in «Configuración» when this revision was written,
    #: frozen so a renamed option or a moved colour role never changes its reprint. '' = none (or written before 0216).
    device_colour = models.CharField(max_length=60, blank=True, default='', db_default='')
    #: One per revision; the public token is this plus a MAC (phase 5c), never stored.
    public_uid = models.CharField(max_length=32, unique=True)
    # --- lifecycle -------------------------------------------------------------------------------------------
    approval_kind = models.CharField(max_length=12, choices=APPROVAL_KIND_CHOICES, blank=True, default='')
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_note = models.CharField(max_length=300, blank=True, default='')
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    issued_at = models.DateTimeField(null=True, blank=True)
    #: An absolute instant: issued_at + the company's validity hours (96 by default). The zone only displays it.
    valid_until = models.DateTimeField(null=True, blank=True)
    #: TRADE-IN-TICKET-01 (0216): the legend printed on this revision, frozen when it is issued (with the instants), so
    #: a later legend never changes an old reprint. '' = issued before 0216: the paper reads the code's current legend.
    legend_text = models.TextField(blank=True, default='', db_default='')
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True, default='')
    #: TRADE-IN-TICKET-01 (0216): required to accept, optional to decline; '' before 0216 and for any other decision.
    #: `db_default`: the code before 0216 still writes quotes on the new schema (a rollback of the code alone).
    decision_channel = models.CharField(max_length=12, choices=DECISION_CHANNEL_CHOICES, blank=True, default='',
                                        db_default='')
    expired_at = models.DateTimeField(null=True, blank=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'number', 'revision'], name='trade_in_quote_revision_unique'),
            models.UniqueConstraint(fields=['company', 'number'], condition=~models.Q(status='superseded'),
                                    name='trade_in_quote_one_current_revision'),
            models.CheckConstraint(condition=models.Q(revision__gte=1), name='trade_in_quote_revision_positive'),
            models.CheckConstraint(
                condition=models.Q(offered_value__gte=Decimal('0.00')) & models.Q(computed_value__gte=Decimal('0.00'))
                & models.Q(offered_value__lte=models.F('max_reception_value')),
                name='trade_in_quote_offer_within_maximum'),
            models.CheckConstraint(
                condition=~models.Q(status__in=['issued', 'accepted', 'declined', 'expired'])
                | (models.Q(issued_at__isnull=False) & models.Q(valid_until__isnull=False)),
                name='trade_in_quote_issued_has_validity'),
            models.CheckConstraint(
                condition=models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F('issued_at')),
                name='trade_in_quote_validity_after_issue'),
        ]
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['status', 'valid_until'])]

    def __str__(self):
        return self.label

    @property
    def label(self) -> str:
        base = f'CRE-{self.number:06d}'
        return base if self.revision <= 1 else f'{base}-R{self.revision}'

    @property
    def is_expired(self) -> bool:
        """DERIVED: issued and past its instant. Never written on a read; the cron stamps it."""
        if self.status == self.STATUS_EXPIRED:
            return True
        return (self.status == self.STATUS_ISSUED and self.valid_until is not None
                and timezone.now() >= self.valid_until)

    @property
    def effective_status(self) -> str:
        return self.STATUS_EXPIRED if self.is_expired else self.status

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.assessment_id and self.assessment.company_id != self.company_id:
            raise ValidationError('La cotización y su evaluación tienen que ser de la misma empresa.')
        if self.pk is not None:
            stored = TradeInQuote.objects.filter(pk=self.pk).values_list('status', flat=True).first()
            if stored is not None:
                allowed = set(kwargs.get('update_fields') or [])
                if not allowed or allowed & self.SNAPSHOT_FIELDS:
                    raise ValidationError('Una cotización de recepción no se reescribe: crea una revisión.')
                if self.status != stored and self.status not in self.TRANSITIONS.get(stored, frozenset()):
                    raise ValidationError('Esa transición de la cotización no existe.')
                # Written once, in the move that sets them: an approval when it is approved, the issue instant and
                # the expiry when it is issued. Never after.
                if allowed & self.APPROVAL_FIELDS and not (stored == self.STATUS_PENDING_APPROVAL
                                                           and self.status == self.STATUS_APPROVED):
                    raise ValidationError('La aprobación de una cotización no se reescribe.')
                if allowed & self.ISSUE_FIELDS and not (stored == self.STATUS_APPROVED
                                                        and self.status == self.STATUS_ISSUED):
                    raise ValidationError('La emisión y la vigencia de una cotización no se reescriben.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una cotización de recepción no se borra.')


class TradeInAssessmentPhoto(models.Model):
    """
    Trade-in v2 · F — one PRIVATE condition photo of an assessment (docs/adr-trade-in-v2-cotizador.md §3.4).

    Re-encoded from its pixels by the server (`evidence_images`: no EXIF, no GPS), kept in the private evidence storage
    under a key the server makes, served only to staff who may read the assessment. Never public, never on a paper.
    A photo that may show an identifier (the IMEI screen, the SIM tray, the box label) is refused by the database until
    the owner decides D6. Removed from a draft: the row stays (with its hash) and the object goes.
    """

    VIEW_FRONT = 'front'
    VIEW_BACK = 'back'
    VIEW_EDGES = 'edges'
    VIEW_SCREEN_ON = 'screen_on'
    VIEW_DAMAGE = 'damage'
    VIEW_IDENTITY = 'identity'
    VIEW_CHOICES = [
        (VIEW_FRONT, 'Frente'), (VIEW_BACK, 'Posterior'), (VIEW_EDGES, 'Bordes'),
        (VIEW_SCREEN_ON, 'Pantalla encendida'), (VIEW_DAMAGE, 'Evidencia de daño'),
        (VIEW_IDENTITY, 'Identificación (IMEI) — bloqueada hasta D6'),
    ]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    assessment = models.ForeignKey('TradeInAssessment', on_delete=models.PROTECT, related_name='photos')
    view = models.CharField(max_length=10, choices=VIEW_CHOICES)
    #: The question the photo documents (a damage answer), by code; empty for the fixed shots.
    factor_code = models.CharField(max_length=60, blank=True, default='')
    note = models.CharField(max_length=200, blank=True, default='')
    storage_key = models.CharField(max_length=300, unique=True)
    mime_type = models.CharField(max_length=40)
    byte_size = models.PositiveIntegerField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    may_show_identifier = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    uploaded_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    delete_reason = models.CharField(max_length=300, blank=True, default='')
    #: When its object left the storage (removed, or purged after the assessment was cancelled long ago).
    purged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['assessment_id', 'pk']
        constraints = [
            # D6 pending: no photo that may show an identifier is ever stored (dropped by its own migration later).
            models.CheckConstraint(condition=models.Q(may_show_identifier=False) & ~models.Q(view='identity'),
                                   name='trade_in_photo_no_identifier_until_d6'),
            models.CheckConstraint(condition=models.Q(sha256__regex=r'^[0-9a-f]{64}$'),
                                   name='trade_in_photo_sha256'),
        ]
        indexes = [models.Index(fields=['assessment', 'deleted_at'])]

    def __str__(self):
        return f'Foto {self.pk} · {self.view}'

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.assessment_id and self.assessment.company_id != self.company_id:
            raise ValidationError('La foto y su evaluación tienen que ser de la misma empresa.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una foto de evaluación no se borra: se retira y queda su huella.')


class TradeInAssessmentAnswer(models.Model):
    """The answer to one of the company's questions for one assessment. Written only while it is editable."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    assessment = models.ForeignKey(TradeInAssessment, on_delete=models.PROTECT, related_name='answers')
    factor = models.ForeignKey('TradeInFactor', on_delete=models.PROTECT, related_name='+')
    value = models.CharField(max_length=60)
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    answered_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['factor_id']
        constraints = [
            models.UniqueConstraint(fields=['assessment', 'factor'], name='trade_in_assessment_answer_unique'),
        ]

    def _editable(self):
        status = TradeInAssessment.objects.filter(pk=self.assessment_id).values_list('status', flat=True).first()
        return status in (None, *TradeInAssessment.EDITABLE)

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if not (self.company_id == self.assessment.company_id == self.factor.company_id):
            raise ValidationError('La respuesta, la evaluación y la pregunta tienen que ser de la misma empresa.')
        if not self._editable():
            raise ValidationError('Las respuestas de una evaluación aprobada, cotizada o anulada no cambian.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if not self._editable():
            raise ValidationError('Las respuestas de una evaluación aprobada, cotizada o anulada no cambian.')
        return super().delete(*args, **kwargs)


# =============================================================================
# Bulk import — Commercial Phase C1.4
# =============================================================================
#
# WHY AN IMPORT IS THREE TABLES AND NOT AN UPLOAD HANDLER
# ------------------------------------------------------
# The naive shape is: receive the file, loop, write. It is wrong here for a
# reason specific to what is being written. A product import can be corrected by
# editing the product. A STOCK import cannot: it becomes Kardex movements, and
# the Kardex is an append-only record of physical fact. Undoing it means issuing
# compensating movements that are themselves permanent history — so the moment
# to catch a mistake is BEFORE the write, not after.
#
# Hence: parse and normalise into `BulkImportRow` (which touches no business
# table at all), show the operator exactly what will happen, and only then, on a
# second deliberate action, apply. The file itself is never stored — its SHA256
# and its normalised rows are, which is what an audit actually needs.


class BulkImportJob(models.Model):
    """
    One upload, from the moment it was parsed to the moment it was applied.

    Deliberately NOT a file store. Keeping the original workbook would mean
    holding the tenant's commercial data — prices, costs, every article they
    sell — indefinitely, to answer a question the normalised rows already
    answer. The SHA256 is enough to prove which file this was.
    """

    PRODUCTS = 'products'
    STOCK = 'stock'
    # UNIT-IMPORT: devices with a serial number, one row each. Its own kind
    # because it writes UNITS, not quantities.
    UNITS = 'units'
    # INVENTORY-UNIFIED-01: pictures for products that already exist. Its own
    # kind because it writes GALLERIES and nothing else of a product.
    PRODUCT_IMAGES = 'product_images'
    # DC3 — the weekly supplier price list: offers, not stock.
    SUPPLIER_OFFERS = 'supplier_offers'
    TYPE_CHOICES = [
        (PRODUCTS, 'Productos'),
        (STOCK, 'Inventario'),
        (UNITS, 'Equipos con serie'),
        (PRODUCT_IMAGES, 'Imágenes de productos'),
        (SUPPLIER_OFFERS, 'Ofertas de proveedor'),
    ]

    PREVIEWED = 'previewed'
    APPLIED = 'applied'
    FAILED = 'failed'
    STATUS_CHOICES = [
        (PREVIEWED, 'Previsualizado'),
        (APPLIED, 'Aplicado'),
        (FAILED, 'Fallido'),
    ]

    # Stock only: what the numbers in the file MEAN.
    MODE_INITIAL = 'initial'
    MODE_RECONCILE = 'reconcile_target'
    MODE_CHOICES = [
        (MODE_INITIAL, 'Carga inicial'),
        (MODE_RECONCILE, 'Ajuste a stock objetivo'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='import_jobs',
    )
    import_type = models.CharField(max_length=16, choices=TYPE_CHOICES, db_index=True)
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=PREVIEWED, db_index=True,
    )
    stock_mode = models.CharField(
        max_length=20, choices=MODE_CHOICES, blank=True, default='',
    )

    original_filename = models.CharField(max_length=255, blank=True, default='')
    file_sha256 = models.CharField(max_length=64, blank=True, default='', db_index=True)

    # Frozen at preview so apply cannot be argued into using a different
    # mapping than the one the operator reviewed.
    mapping_snapshot = models.JSONField(default=dict, blank=True)
    options_snapshot = models.JSONField(default=dict, blank=True)

    rows_total = models.PositiveIntegerField(default=0)
    rows_create = models.PositiveIntegerField(default=0)
    rows_update = models.PositiveIntegerField(default=0)
    rows_no_change = models.PositiveIntegerField(default=0)
    rows_skip = models.PositiveIntegerField(default=0)
    rows_error = models.PositiveIntegerField(default=0)

    summary = models.JSONField(default=dict, blank=True)

    #: B0 (docs/adr-catalog-commercial.md §7) — supplier offers only. The date of the supplier's
    #: message the list comes from, set by the operator (never «today» by default).
    message_date = models.DateField(null=True, blank=True)
    #: B0 — a keyed hash of WHAT the list says (company, supplier, variant, price, quantity, lead time,
    #: validity, message date; the agreed cost only as a component), independent of the file's bytes:
    #: a WhatsApp draft rebuilt as a new .xlsx has another SHA but the same content. Never sent out.
    content_fingerprint = models.CharField(max_length=64, blank=True, default='', db_default='')

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='import_jobs_created',
    )
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='import_jobs_applied',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    #: IMPORT-TERMS-APPROVAL (units only) — the explicit approval, by somebody holding `products.manage`, of the
    #: devices' own sale prices and warranties this job stages, so that somebody without that authority may register
    #: them. Bound to WHAT was approved (`terms_approved_digest`, `unit_import_services.terms_digest`) and to its
    #: author still holding the authority when the load is registered. Empty: no approval.
    terms_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    terms_approved_at = models.DateTimeField(null=True, blank=True)
    terms_approved_digest = models.CharField(max_length=64, blank=True, default='', db_default='')

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['company', 'import_type', '-created_at']),
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'content_fingerprint'], name='bulk_job_content_fp_idx'),
        ]

    def __str__(self):
        return f'{self.get_import_type_display()} #{self.pk} ({self.status})'

    @property
    def is_expired(self) -> bool:
        """IMPORT-STALE-01 — past `IMPORT_PREVIEW_TTL_SECONDS` since it was staged: applying it is refused."""
        from .import_freshness import is_expired

        return self.status == self.PREVIEWED and is_expired(self)

    @property
    def is_applicable(self) -> bool:
        return self.status == self.PREVIEWED and self.rows_error == 0 and not self.is_expired


class BulkImportRow(models.Model):
    """
    One line of a preview, kept so that apply reads from the DATABASE.

    WHY NOT JUST POST THE ROWS BACK FROM THE BROWSER
    -----------------------------------------------
    Because then the browser decides what gets written. Everything the operator
    approved is here, normalised and tenant-scoped, and apply re-reads it —
    the client sends an id and a confirmation, never data.

    Only MAPPED columns are stored. Copying every unrecognised column of a
    workbook into the database would persist whatever else the tenant keeps in
    their spreadsheet — costs, suppliers, notes — that nobody asked to store.
    """

    CREATE = 'create'
    UPDATE = 'update'
    NO_CHANGE = 'no_change'
    SKIP = 'skip'
    ERROR = 'error'
    ACTION_CHOICES = [
        (CREATE, 'Crear'),
        (UPDATE, 'Actualizar'),
        (NO_CHANGE, 'Sin cambios'),
        (SKIP, 'Omitir'),
        (ERROR, 'Error'),
    ]

    job = models.ForeignKey(
        BulkImportJob, on_delete=models.CASCADE, related_name='rows',
    )
    sheet_name = models.CharField(max_length=120, blank=True, default='')
    # The row number the OPERATOR sees in Excel. Off-by-one here means they fix
    # the wrong line.
    row_number = models.PositiveIntegerField()
    action = models.CharField(max_length=12, choices=ACTION_CHOICES, db_index=True)
    match_key = models.CharField(max_length=120, blank=True, default='')
    normalized_data = models.JSONField(default=dict, blank=True)
    errors = models.JSONField(default=list, blank=True)
    warnings = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sheet_name', 'row_number', 'pk']
        indexes = [
            models.Index(fields=['job', 'action']),
        ]

    def __str__(self):
        return f'{self.sheet_name}!{self.row_number} → {self.action}'


class ImportMappingProfile(models.Model):
    """
    A remembered answer to "which column is which".

    Mapping eighteen columns by hand is a five-minute job the first time and an
    error every time after. A profile is keyed by a HEADER SIGNATURE — the shape
    of the file — so the same export from the same system is recognised
    tomorrow, next month, and by a different member of staff.

    Keyed on the headers and NOT on the file's SHA256, which changes with every
    new set of data and would recognise nothing twice. And keyed on the headers
    and NOT on the company's slug: a preset written for one tenant's export
    works for any tenant whose system produces the same columns, which is what
    makes this a SaaS feature rather than one customer's hardcoding.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='import_profiles',
    )
    name = models.CharField(max_length=120)
    import_type = models.CharField(
        max_length=16, choices=BulkImportJob.TYPE_CHOICES, db_index=True,
    )
    header_signature = models.CharField(max_length=64, db_index=True)
    mapping = models.JSONField(default=dict, blank=True)
    options = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='import_profiles_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'import_type', 'header_signature'],
                name='unique_import_profile_per_signature',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'import_type', 'is_active']),
        ]

    def __str__(self):
        return f'{self.name} ({self.import_type})'

# ===========================================================================
# BR-005A — TECHNICAL SERVICE CORE (M8)
# ===========================================================================
#
# A repair shop receives a device, opens an order for it, moves that order
# through a lifecycle and assigns somebody to work on it. That is the whole of
# M8. Diagnostics, quotes, approval, repair execution, parts, quality control
# and warranty are named in the roadmap and DELIBERATELY ABSENT: an empty table
# for a module nobody has written is an invitation to write code against a
# semantics that has not been decided.
#
# WHY THIS IS NOT `Order`
# -----------------------
# `Order` is a SALE. It has a cart, a total, a payment status, a gateway transaction
# and a fulfilment state that ends in "delivered". A `RepairOrder` has none of
# those: nothing is bought, there is no price at intake, and its lifecycle is
# about a physical object somebody left on a counter. The two share the word
# "order" in English and nothing else. Making one a subclass — or hanging a
# ForeignKey between them — would mean every future change to a sale had to be
# reasoned about twice, once for a sale and once for a repair.
#
# WHAT A CLIENT NEVER DECIDES
# ---------------------------
# The order number, the initial status, the company, who received the device,
# and who may work on it. All five are set by the server, and the API has no
# field for any of them.


class Device(models.Model):
    """
    A physical object a customer left with the shop.

    ONE CUSTOMER, ONE COMPANY, MANY VISITS. A device is registered once and
    reused by every repair order that touches it, which is what makes "this
    laptop has been here three times" a question the data can answer.

    WHY THERE IS NO BRAND TABLE
    ---------------------------
    `brand` and `model` are normalised text, not foreign keys to a catalogue,
    and that is a decision rather than a shortcut. A brand catalogue has to be
    owned by somebody: platform-owned it goes stale the week a new phone ships
    and no tenant can fix it; tenant-owned it is three tables of CRUD that
    nobody asked for, standing between a receptionist and a device on the
    counter. The fields are indexed, so search works today, and nothing here
    prevents a later migration to a catalogue — the API shape would not change.

    `device_type` IS a closed list, because it is small, stable, and drives
    presentation rather than vocabulary. It is also deliberately generic: this
    platform is not an Apple reseller's software, and a shop that repairs
    consoles must be able to file a console.

    WHAT THIS MODEL REFUSES TO STORE
    --------------------------------
    No unlock PIN, no pattern, no password, no Apple ID, no iCloud credential.
    Repair shops do ask for them, and a field for one would make this table a
    credential store with no encryption-at-rest decision, no access policy, no
    retention rule and no deletion story. That policy does not exist yet, so
    neither does the field. A structural test fails if one appears.
    """

    TYPE_PHONE = 'phone'
    TYPE_TABLET = 'tablet'
    TYPE_LAPTOP = 'laptop'
    TYPE_DESKTOP = 'desktop'
    TYPE_CONSOLE = 'console'
    TYPE_WEARABLE = 'wearable'
    TYPE_OTHER = 'other'
    TYPE_CHOICES = [
        (TYPE_PHONE, 'Teléfono'),
        (TYPE_TABLET, 'Tablet'),
        (TYPE_LAPTOP, 'Laptop'),
        (TYPE_DESKTOP, 'Computadora de escritorio'),
        (TYPE_CONSOLE, 'Consola'),
        (TYPE_WEARABLE, 'Wearable'),
        (TYPE_OTHER, 'Otro'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='devices',
    )
    # PROTECT, not CASCADE. Deleting a customer must not silently take their
    # devices — and with them the repair history that references those devices.
    # Archiving a customer is `is_active=False`; it is not a delete.
    customer = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name='devices',
    )

    device_type = models.CharField(
        max_length=16, choices=TYPE_CHOICES, default=TYPE_OTHER, db_index=True,
    )
    brand = models.CharField(max_length=80)
    model = models.CharField(max_length=120)

    # OPTIONAL, both of them, and no global unique constraint anywhere near
    # them. See `service_services.find_possible_duplicate_devices` for why: a
    # serial can be mistyped, absent, shared across tenants, or belong to a
    # device that has legitimately been registered before.
    serial_number = models.CharField(max_length=80, blank=True)
    imei = models.CharField(max_length=32, blank=True)
    # DEVICE-IDENTITY. A second IMEI, for dual-SIM and eSIM phones. Empty means
    # "has none", like the two above: never "N/A", never a row of zeros.
    imei2 = models.CharField(max_length=32, blank=True, default='')
    # Why a serial or an IMEI that this kind of device normally carries is
    # missing ("does not power on, no SIM tray"). The front door
    # (`service_services.create_device`) asks for the identifier OR this; an
    # empty field with a reason is a fact, a made-up number is not.
    identifiers_pending_reason = models.CharField(max_length=200, blank=True, default='')

    color = models.CharField(max_length=40, blank=True)
    storage_capacity = models.CharField(max_length=40, blank=True)

    # INTERNAL. Physical quirks, prior interventions, what the cable looks like.
    # Never returned by the customer surface.
    notes = models.TextField(max_length=2000, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='devices_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['brand', 'model', 'pk']
        indexes = [
            models.Index(fields=['company', 'customer']),
            models.Index(fields=['company', 'serial_number']),
            models.Index(fields=['company', 'imei']),
            models.Index(fields=['company', 'imei2']),
            models.Index(fields=['company', 'brand', 'model']),
            models.Index(fields=['company', 'created_at']),
        ]

    def __str__(self):
        label = f'{self.brand} {self.model}'.strip()
        return label or f'Equipo #{self.pk}'

    @property
    def display_name(self) -> str:
        parts = [self.brand, self.model]
        detail = ' '.join(p for p in parts if p).strip()
        return detail or self.get_device_type_display()

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.customer_id and self.company_id and self.customer.company_id != self.company_id:
            errors['customer'] = ['El cliente no pertenece a esta empresa.']
        if not (self.brand or '').strip():
            errors['brand'] = ['Indica la marca del equipo.']
        if not (self.model or '').strip():
            errors['model'] = ['Indica el modelo del equipo.']
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Normalised here rather than in a serializer, so the invariant holds
        # for the admin, for a data migration and for a shell session too.
        self.brand = (self.brand or '').strip()
        self.model = (self.model or '').strip()
        self.serial_number = (self.serial_number or '').strip().upper()
        self.imei = (self.imei or '').strip()
        self.imei2 = (self.imei2 or '').strip()
        self.clean()
        return super().save(*args, **kwargs)


class RepairStatusCode(models.TextChoices):
    """
    The lifecycle's STABLE codes. Platform-owned, never tenant-editable.

    A tenant renames what its staff read; it does not get to decide what
    "delivered" means, because the machine, the reports and every future
    integration are written against these strings. Separating the code from the
    label is the whole of DEC-014: presentation adapts, semantics does not.

    ONLY WHAT THE CODE CAN HONESTLY SUPPORT
    ---------------------------------------
    M8 shipped four. M9 added `APPROVED` and `REJECTED`, because it built the
    thing that gives them meaning: a quote a customer can decide on. That is the
    rule, and it has not changed — a state arrives with its module.

    M10 added `IN_REPAIR`, `WAITING_PARTS` and `REPAIRED`, because it built the
    execution that gives them meaning: a technician starts work, consumes
    approved parts out of the shop's own stock, and finishes.

    M11 added `QUALITY_CONTROL` and `READY_FOR_PICKUP`, because it built the
    checklist that gives the first meaning and the pass that gives the second.

    M12 added `DELIVERED`, because it built the handover that gives it meaning:
    a record of who collected the device and when.

    `WARRANTY` is still a real state that means nothing here yet — it needs
    something to warrant against, and the shape it will take is a RE-ENTRY: a
    new order citing the old one, never an edit to a delivered one. Shipping the words without the modules
    would let an order be moved into a state no code can act on — a status that
    lies.

    `DELIVERED` is now the end of the line, and the only state besides
    `CANCELLED` that closes an order. It means the device left with somebody. It
    does NOT mean anything was paid: this platform has no way to charge for a
    repair — `PaymentTransaction` is bound to an e-commerce `Order` by a
    non-null FK — and a status implying otherwise would be a lie in the one
    place a shop checks.

    EIGHT OF THE TWELVE ARE NOT REACHABLE BY MOVING AN ORDER. `WAITING_APPROVAL`
    is produced by publishing a quote; `APPROVED` and `REJECTED` by a customer
    deciding on one; `IN_REPAIR`, `WAITING_PARTS` and `REPAIRED` by starting,
    pausing and finishing the work; `QUALITY_CONTROL` by opening a real
    checklist and `READY_FOR_PICKUP` by passing it. `service_services` refuses
    to set any of them any other way. Beginning a repair is a fact about a
    workbench, not an option in a dropdown — and so is passing a test, and so
    is letting a device leave with somebody.
    """

    RECEIVED = 'received', 'Recibido'
    DIAGNOSING = 'diagnosing', 'En diagnóstico'
    WAITING_APPROVAL = 'waiting_approval', 'Esperando aprobación'
    APPROVED = 'approved', 'Aprobado'
    REJECTED = 'rejected', 'Rechazado'
    # M10 / BR-005C.
    IN_REPAIR = 'in_repair', 'En reparación'
    WAITING_PARTS = 'waiting_parts', 'Esperando repuestos'
    REPAIRED = 'repaired', 'Reparado'
    # M11 / BR-005D.
    QUALITY_CONTROL = 'quality_control', 'En control de calidad'
    READY_FOR_PICKUP = 'ready_for_pickup', 'Listo para recoger'
    # M12 / BR-005E.
    DELIVERED = 'delivered', 'Entregado'
    CANCELLED = 'cancelled', 'Cancelado'


class RepairStatusSetting(models.Model):
    """
    How ONE company presents ONE lifecycle code.

    THE CODE IS NOT HERE. `code` on this row names a `RepairStatusCode` the
    platform defines; this row carries only what a tenant may safely change:
    what the state is CALLED, whether the customer sees the event at all, and
    the order the states are listed in.

    What a tenant may NOT change, and why the fields do not exist:

      · the meaning of a code — reports and integrations are written against it;
      · which transitions are legal — that is the machine, in `service_services`;
      · whether a state exists — deactivating `received` would leave new orders
        with nowhere to be born.

    Created for every company by provisioning, and re-ensured idempotently, so a
    company registered tomorrow is as usable as one registered before the
    migration ran.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_status_settings',
    )
    code = models.CharField(max_length=32, choices=RepairStatusCode.choices, db_index=True)

    label = models.CharField(max_length=60)
    # Whether an event ARRIVING at this state is shown to the customer by
    # default. The event carries the final answer — see RepairStatusHistory —
    # but this is where a company sets its policy once.
    is_customer_visible = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['company', 'sort_order', 'code']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'code'], name='unique_repair_status_per_company',
            ),
        ]
        indexes = [models.Index(fields=['company', 'sort_order'])]

    def __str__(self):
        return f'{self.label} ({self.code})'


class RepairOrder(models.Model):
    """
    One visit of one device to the workshop.

    NOT AN `Order`. Nothing is sold here. There is no total at intake, no
    payment, no cart and no gateway transaction — a price only exists once somebody
    has diagnosed the fault and quoted it, which is M9. The two models share a
    word in English and no fields, and there is deliberately no ForeignKey
    between them: a repair that later becomes a sale is a decision with business
    consequences, not a column somebody adds.

    THE SERVER OWNS ITS IDENTITY. `number`, `sequence_value`, `status`,
    `received_by` and `received_at` are written by
    `service_services.create_repair_order()` and appear in no request payload.
    A client that could choose its own order number could choose one that
    already exists; a client that could choose its own status could open an
    order that is already finished.

    `status` IS A PROJECTION. The evidence is `RepairStatusHistory`, which is
    append-only. This column exists so a list of two hundred orders does not
    need a subquery per row, and it is written only by
    `service_services.transition_repair_order()`, inside the same transaction as
    the history row it is derived from.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_orders',
    )
    # NOT NULL. Provisioning gives every company a branch, because stock,
    # checkout and now intake all happen somewhere. A repair order with no
    # location cannot answer "where is my laptop", which is the first question
    # anybody asks.
    branch = models.ForeignKey(
        Branch, on_delete=models.PROTECT, related_name='repair_orders',
    )
    customer = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name='repair_orders',
    )
    device = models.ForeignKey(
        Device, on_delete=models.PROTECT, related_name='repair_orders',
    )

    # The human-readable identifier, allocated from `InternalSequence` — the
    # same atomic, tenant-scoped machinery that numbers sales notes. A second
    # numbering system would be a second race condition to get right.
    number = models.CharField(max_length=32)
    sequence_value = models.PositiveBigIntegerField()

    status = models.CharField(
        max_length=32, choices=RepairStatusCode.choices,
        default=RepairStatusCode.RECEIVED, db_index=True,
    )

    # What the CUSTOMER said is wrong. Their words, not a diagnosis.
    reported_issue = models.TextField(max_length=2000)
    # What the counter SAW: scratches, a cracked back, missing screws. Recorded
    # at intake because it is the only defence either side has later.
    physical_condition = models.TextField(max_length=2000, blank=True)
    # Charger, case, SIM tray, box. Free text in M8 on purpose: a configurable
    # accessory catalogue is a subdomain, and inventing one here would freeze a
    # vocabulary nobody has agreed on.
    received_accessories = models.TextField(max_length=1000, blank=True)

    # INTERNAL. Never serialised to the customer surface.
    internal_notes = models.TextField(max_length=2000, blank=True)

    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_orders_received',
    )
    received_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-received_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'number'], name='unique_repair_order_number_per_company',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'branch', 'status']),
            models.Index(fields=['company', 'customer']),
            models.Index(fields=['company', 'received_at']),
            models.Index(fields=['device']),
        ]

    def __str__(self):
        return self.number or f'Orden de servicio #{self.pk}'

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.branch_id and self.company_id and self.branch.company_id != self.company_id:
            errors['branch'] = ['La sucursal no pertenece a esta empresa.']
        if self.customer_id and self.company_id and self.customer.company_id != self.company_id:
            errors['customer'] = ['El cliente no pertenece a esta empresa.']
        if self.device_id and self.company_id and self.device.company_id != self.company_id:
            errors['device'] = ['El equipo no pertenece a esta empresa.']
        # The device must be THIS customer's. Otherwise one client's repair
        # order would carry another client's property, and the customer surface
        # would hand it to the wrong person.
        if self.device_id and self.customer_id and self.device.customer_id != self.customer_id:
            errors['device'] = ['El equipo no pertenece a este cliente.']
        if not (self.reported_issue or '').strip():
            errors['reported_issue'] = ['Describe el problema reportado.']
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @property
    def current_assignment(self):
        """The technician working on this order, or None. Never a stored column."""
        return self.assignments.filter(unassigned_at__isnull=True).select_related(
            'technician',
        ).first()


class RepairStatusHistory(models.Model):
    """
    APPEND-ONLY evidence of everything that happened to an order.

    `RepairOrder.status` says where the order is; this says how it got there,
    and it is the half that cannot be rewritten. Rows are never updated and
    never deleted — `save()` refuses a second write and `delete()` refuses at
    all. A history that can be edited is not a history, it is a draft.

    THE FIRST ROW IS THE INTAKE. Creating an order writes an event with
    `from_status` empty and `to_status='received'`, so the timeline starts where
    the device did rather than at the first change.

    `comment` IS INTERNAL. Always, with no per-row exception: it is where a
    technician writes what they actually think, and the customer surface has no
    field for it. What the customer sees is the status and when it happened,
    governed by `is_customer_visible`.
    """

    ORIGIN_INTERNAL = 'internal'
    ORIGIN_CUSTOMER = 'customer'
    ORIGIN_SYSTEM = 'system'
    ORIGIN_INTEGRATION = 'integration'
    ORIGIN_CHOICES = [
        (ORIGIN_INTERNAL, 'Personal interno'),
        (ORIGIN_CUSTOMER, 'Cliente'),
        (ORIGIN_SYSTEM, 'Sistema'),
        (ORIGIN_INTEGRATION, 'Integración'),
    ]

    # PROTECT, and it is doing real work: an order with history cannot be
    # deleted at all. That is the intended answer. Losing the record of a device
    # somebody handed over is not a cleanup operation.
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='status_history',
    )
    # Denormalised on purpose. A history query must be tenant-scoped without
    # joining through the order, so a bug in one query cannot become a
    # cross-tenant read.
    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_status_events',
    )

    # Empty for the intake event: nothing precedes the beginning.
    from_status = models.CharField(
        max_length=32, choices=RepairStatusCode.choices, blank=True,
    )
    to_status = models.CharField(max_length=32, choices=RepairStatusCode.choices)

    # SET_NULL: deleting a staff account must not delete what they recorded.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_status_events',
    )
    origin = models.CharField(
        max_length=16, choices=ORIGIN_CHOICES, default=ORIGIN_INTERNAL,
    )
    comment = models.TextField(max_length=1000, blank=True)

    # Decided when the event is written, from the company's setting for the
    # target status, and stored so that changing a company's policy tomorrow
    # does not retroactively reveal or hide what a customer was already shown.
    is_customer_visible = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'pk']
        verbose_name_plural = 'repair status history'
        indexes = [
            models.Index(fields=['repair_order', 'created_at']),
            models.Index(fields=['company', 'created_at']),
        ]

    def __str__(self):
        return f'{self.repair_order_id}: {self.from_status or "—"} → {self.to_status}'

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            raise ValidationError('El historial de servicio no se puede modificar.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('El historial de servicio no se puede borrar.')


class TechnicianAssignment(models.Model):
    """
    Who was responsible for an order, and when.

    A COLUMN WOULD HAVE BEEN SMALLER AND WRONG. `repair_order.technician_id`
    answers "who has it now" and destroys the answer every time it changes. Who
    had it last week is the question that matters when something was done badly,
    and a column cannot answer it.

    The current assignment is derived: the row whose `unassigned_at` is null. A
    partial unique constraint guarantees there is at most one, so "reassign"
    means closing the open row and opening another — never editing the old one.

    WHO MAY BE ASSIGNED is not decided here. `service_services.assign_technician`
    checks that the candidate has an ACTIVE membership in the same company; the
    model only records the decision.
    """

    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='assignments',
    )
    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='technician_assignments',
    )
    # PROTECT: a technician's history is the order's history too.
    technician = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='repair_assignments',
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_assignments_made',
    )

    assigned_at = models.DateTimeField(default=timezone.now)
    unassigned_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-assigned_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['repair_order'],
                condition=models.Q(unassigned_at__isnull=True),
                name='unique_active_assignment_per_repair_order',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'technician']),
            models.Index(fields=['repair_order', 'assigned_at']),
        ]

    def __str__(self):
        return f'{self.repair_order_id} → {self.technician_id}'

    @property
    def is_active(self) -> bool:
        return self.unassigned_at is None

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                raise ValidationError({'repair_order': ['La orden no pertenece a esta empresa.']})


# ===========================================================================
# BR-005B — DIAGNOSIS, VERSIONED QUOTES AND CUSTOMER APPROVAL (M9)
# ===========================================================================
#
# M8 could receive a device and move it as far as "esperando aprobación", and
# that state meant only "somebody pressed a button". M9 gives it a meaning it
# can be held to: a concrete quote, frozen, published, still inside its validity
# window, waiting for a decision that belongs to the customer.
#
# THREE THINGS THIS MODULE IS NOT
# -------------------------------
#   · A QUOTE IS NOT AN ORDER. Nothing is sold, no cart exists, no gateway
#     session is created and no `Order` row is written. A repair that is later
#     paid for is a decision with commercial consequences, not a foreign key.
#   · APPROVAL IS NOT PAYMENT. A customer saying "go ahead" is authorising work,
#     not settling an amount. Confusing the two would let a shop believe it had
#     been paid because somebody tapped a button.
#   · QUOTING A PART IS NOT RESERVING ONE. No `StockMovement`, no reservation,
#     no `PartUsage`. The line may point at a `Product` for reference; the stock
#     consequences belong to the phase that actually consumes parts.
#
# WHAT IS FROZEN, AND WHY
# -----------------------
# A quote that has been sent is evidence. The customer approved ONE REVISION at
# one set of prices, not "whatever the order costs today". So a sent quote and
# its lines stop being writable, and a change of mind produces a NEW revision
# rather than an edit — the same rule `RepairStatusHistory` follows.


class RepairDiagnostic(models.Model):
    """
    What a technician found, and what they recommend doing about it.

    VERSIONED, because a diagnosis that backed a quote somebody has already
    received cannot be quietly rewritten. While it is a DRAFT it is the
    technician's working note and freely editable; the moment a quote built on
    it is published it is FINALIZED, and a later change of understanding becomes
    revision 2 rather than an edit to revision 1.

    `root_cause` IS NOT REQUIRED. A technician often knows a laptop does not
    charge long before they know why, and forcing a field turns "I do not know
    yet" into a guess written down as fact. `recommended_action` is required,
    because that is the part a quote is built from.

    NO EVIDENCE FIELDS. Photographs are the natural companion to a diagnosis and
    there is still no storage provider decided (DEC-016) — no `FileField`
    anywhere in this backend, and a base64 column would be a storage decision
    taken by accident. A structural test fails if one appears.
    """

    STATUS_DRAFT = 'draft'
    STATUS_FINALIZED = 'finalized'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Borrador'),
        (STATUS_FINALIZED, 'Finalizado'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_diagnostics',
    )
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='diagnostics',
    )
    # Allocated by the domain service under a lock, never sent by a client.
    revision = models.PositiveIntegerField()

    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True,
    )

    # What is wrong, in the technician's words. Required: a diagnosis with no
    # description is not a diagnosis.
    description = models.TextField(max_length=4000)
    # Why it is wrong. Optional on purpose — see the class docstring.
    root_cause = models.TextField(max_length=2000, blank=True)
    # What should be done. Required: this is what the quote is priced from.
    recommended_action = models.TextField(max_length=4000)

    # INTERNAL. Never serialised to the customer surface, in any state.
    internal_notes = models.TextField(max_length=2000, blank=True)

    # The authenticated actor, always. Not a `technician_id` from a payload:
    # "I am recording this" is the only claim M9 supports, and recording a
    # diagnosis in somebody else's name is a business decision nobody has made.
    diagnosed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_diagnostics',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finalized_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-revision', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['repair_order', 'revision'],
                name='unique_diagnostic_revision_per_order',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['repair_order', 'revision']),
        ]

    def __str__(self):
        return f'Diagnóstico #{self.revision} · orden {self.repair_order_id}'

    @property
    def is_finalized(self) -> bool:
        return self.status == self.STATUS_FINALIZED

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                errors['repair_order'] = ['La orden no pertenece a esta empresa.']
        if not (self.description or '').strip():
            errors['description'] = ['Describe lo que encontraste.']
        if not (self.recommended_action or '').strip():
            errors['recommended_action'] = ['Indica la acción recomendada.']
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        # FROZEN ONCE FINALIZED. `update_fields` is how the service stamps the
        # transition itself, so the guard reads the DATABASE's opinion of the
        # row rather than this instance's — an instance can be told anything.
        if self.pk is not None:
            stored_status = (
                RepairDiagnostic.objects.filter(pk=self.pk)
                .values_list('status', flat=True).first()
            )
            if stored_status == self.STATUS_FINALIZED:
                raise ValidationError(
                    'Un diagnóstico finalizado no se puede modificar. '
                    'Crea una revisión nueva.'
                )
        self.clean()
        return super().save(*args, **kwargs)


class RepairQuote(models.Model):
    """
    What the shop proposes to do, and what it will cost. One revision of it.

    THE CUSTOMER APPROVES A REVISION, NOT AN ORDER. `revision` exists because a
    first quote gets rejected and a second one gets approved, and both have to
    survive: "you agreed to this" is only answerable if the thing they agreed to
    still exists, unedited, next to the one they refused.

    MONEY IS FROZEN HERE. `unit_price` on a line is copied at composition time
    and never re-read from `Product`, so a price change tomorrow cannot rewrite
    what somebody was quoted yesterday. The optional `Product` link is a
    reference for a later phase, not the authority for a historical price.

    TAX IS ZERO, AND THAT IS RECORDED RATHER THAN COMPUTED. This platform models
    no tax at all — no rate, no regime, no configuration, nothing on
    `CompanySettings` and no field on `SalesNote`. Inventing an 18% IGV because
    the pilot is Peruvian would be writing one country's tax law into a SaaS
    schema. The column exists so a quote already sent keeps whatever it carried
    when tax arrives; nothing computes it, and no client can set it.

    NO PAYMENT FIELDS. Approval authorises work. It settles nothing.
    """

    STATUS_DRAFT = 'draft'
    STATUS_SENT = 'sent'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_CANCELLED = 'cancelled'
    # QUOTE-DECISION. An APPROVED quote that the shop reopened because the work
    # changed. The approval it carried stays on record and authorises nothing:
    # an approval is for what was approved, not for whatever the price becomes.
    STATUS_SUPERSEDED = 'superseded'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Borrador'),
        (STATUS_SENT, 'Enviada'),
        (STATUS_APPROVED, 'Aprobada'),
        (STATUS_REJECTED, 'Rechazada'),
        (STATUS_CANCELLED, 'Anulada'),
        (STATUS_SUPERSEDED, 'Reemplazada'),
    ]

    #: Once a quote leaves DRAFT it is evidence. Nothing below may be edited.
    EDITABLE_STATUSES = frozenset({STATUS_DRAFT})

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_quotes',
    )
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='quotes',
    )
    # PROTECT: the diagnosis a quote was built from cannot disappear from
    # underneath it. That pairing is most of what makes a quote defensible.
    diagnostic = models.ForeignKey(
        RepairDiagnostic, on_delete=models.PROTECT, related_name='quotes',
        null=True, blank=True,
    )
    revision = models.PositiveIntegerField()

    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True,
    )

    # Frozen from `CompanySettings` when the quote is created. Never from a
    # client: a currency chosen by the caller is a price in a unit nobody agreed.
    currency = models.CharField(max_length=3)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0.00'),
    )
    tax_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal('0.00'),
    )
    total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))

    # After this instant the quote may still be READ — hiding it would make a
    # customer think it never existed — but it can no longer be approved.
    valid_until = models.DateTimeField(null=True, blank=True)

    # Written for the customer, and the only free text they see.
    customer_notes = models.TextField(max_length=2000, blank=True)
    # INTERNAL. Never leaves the internal surface.
    internal_notes = models.TextField(max_length=2000, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_quotes_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # QUOTE-DECISION: when an approved quote was reopened and stopped authorising work.
    superseded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-revision', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['repair_order', 'revision'],
                name='unique_quote_revision_per_order',
            ),
            models.CheckConstraint(
                condition=models.Q(discount_amount__gte=Decimal('0.00')),
                name='repair_quote_discount_non_negative',
            ),
            models.CheckConstraint(
                condition=models.Q(total__gte=Decimal('0.00')),
                name='repair_quote_total_non_negative',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['repair_order', 'revision']),
            models.Index(fields=['company', 'sent_at']),
        ]

    def __str__(self):
        return f'Cotización #{self.revision} · orden {self.repair_order_id}'

    @property
    def is_editable(self) -> bool:
        return self.status in self.EDITABLE_STATUSES

    @property
    def is_expired(self) -> bool:
        """
        DERIVED, never stored, and never written during a read.

        There is no scheduler in this project, and adding one so a row could
        change its own status is a lot of infrastructure for a comparison. A GET
        that mutated the database to "keep the state fresh" would also make
        reading a quote a write — which is how a report ends up changing what it
        reports on.
        """
        if self.valid_until is None:
            return False
        return timezone.now() > self.valid_until

    @property
    def can_be_decided(self) -> bool:
        """Whether a customer may still act on it."""
        return self.status == self.STATUS_SENT and not self.is_expired

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                errors['repair_order'] = ['La orden no pertenece a esta empresa.']
        if self.diagnostic_id and self.repair_order_id:
            if self.diagnostic.repair_order_id != self.repair_order_id:
                errors['diagnostic'] = ['El diagnóstico es de otra orden.']
        if self.discount_amount is not None and self.subtotal is not None:
            if self.discount_amount > self.subtotal:
                errors['discount_amount'] = [
                    'El descuento no puede superar el subtotal.'
                ]
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            stored_status = (
                RepairQuote.objects.filter(pk=self.pk)
                .values_list('status', flat=True).first()
            )
            # A quote that has left DRAFT is evidence. The domain service moves
            # its status and stamps its timestamps through `update_fields`, and
            # those transitions are allowed; editing its CONTENT is not.
            if stored_status is not None and stored_status != self.STATUS_DRAFT:
                allowed = set(kwargs.get('update_fields') or [])
                content = {
                    'subtotal', 'discount_amount', 'tax_amount', 'total',
                    'currency', 'customer_notes', 'valid_until', 'diagnostic',
                    'diagnostic_id', 'revision', 'repair_order', 'repair_order_id',
                }
                if not allowed or (allowed & content):
                    raise ValidationError(
                        'Una cotización enviada no se puede modificar. '
                        'Crea una revisión nueva.'
                    )
        self.clean()
        return super().save(*args, **kwargs)


class RepairQuoteItem(models.Model):
    """
    One line of a quote: labour, a part, or a service.

    `line_total` IS COMPUTED BY THE SERVER, always, from quantity × unit_price.
    An internal user composing a quote legitimately chooses both of those — that
    is what writing a quote is — but the multiplication is not theirs to send.

    THE `Product` LINK IS A REFERENCE, NOT A PRICE. `description` and
    `unit_price` are copied at composition time and never re-read, so a
    catalogue change tomorrow cannot alter what a customer was quoted. Linking
    a product also does NOT touch stock: no movement, no reservation. Quoting a
    part is not taking one off a shelf.
    """

    TYPE_LABOR = 'labor'
    TYPE_PART = 'part'
    TYPE_SERVICE = 'service'
    TYPE_CHOICES = [
        (TYPE_LABOR, 'Mano de obra'),
        (TYPE_PART, 'Repuesto'),
        (TYPE_SERVICE, 'Servicio'),
    ]

    quote = models.ForeignKey(
        RepairQuote, on_delete=models.CASCADE, related_name='items',
    )
    item_type = models.CharField(max_length=16, choices=TYPE_CHOICES, default=TYPE_LABOR)

    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    # Optional, and PROTECT so a quoted product cannot be deleted out from under
    # a historical quote.
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, null=True, blank=True,
        related_name='repair_quote_items',
    )
    sort_order = models.PositiveSmallIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=Decimal('0.00')),
                name='repair_quote_item_quantity_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=Decimal('0.00')),
                name='repair_quote_item_price_non_negative',
            ),
        ]
        indexes = [models.Index(fields=['quote', 'sort_order'])]

    def __str__(self):
        return f'{self.description} × {self.quantity}'

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        if not (self.description or '').strip():
            errors['description'] = ['Describe la línea.']
        if self.product_id and self.quote_id:
            if self.product.company_id != self.quote.company_id:
                errors['product'] = ['El producto no pertenece a esta empresa.']
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        # A line belongs to its quote's state. Once the quote has been sent its
        # lines are evidence, and evidence does not get edited.
        if self.quote_id:
            quote_status = (
                RepairQuote.objects.filter(pk=self.quote_id)
                .values_list('status', flat=True).first()
            )
            if quote_status is not None and quote_status != RepairQuote.STATUS_DRAFT:
                raise ValidationError(
                    'No se puede modificar la línea de una cotización enviada.'
                )
        self.clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        quote_status = (
            RepairQuote.objects.filter(pk=self.quote_id)
            .values_list('status', flat=True).first()
        )
        if quote_status is not None and quote_status != RepairQuote.STATUS_DRAFT:
            raise ValidationError(
                'No se puede borrar la línea de una cotización enviada.'
            )
        return super().delete(*args, **kwargs)


class RepairQuoteDecision(models.Model):
    """
    The customer's answer. One per quote, ever.

    A ONE-TO-ONE, and the database is what enforces it. Two taps on a slow
    connection, two devices, or a retry after a timeout must not be able to
    produce two answers to one question — and a uniqueness rule implemented in
    Python is a rule that a race can walk straight through.

    `channel` IS THE SERVER'S. A decision made through the authenticated
    customer surface is `customer_account`, full stop. A future endpoint may let
    a receptionist record "the customer approved by phone", and that will be a
    different endpoint with different authority — not a string in a body that
    anyone can set to whatever makes the record look better.

    `quoted_total` AND `currency` ARE SNAPSHOTS. The quote is already frozen, so
    they are belt and braces; but a decision that could not state what was
    agreed, on its own, would be a poor piece of evidence.
    """

    DECISION_APPROVE = 'approve'
    DECISION_REJECT = 'reject'
    DECISION_CHOICES = [
        (DECISION_APPROVE, 'Aprobada'),
        (DECISION_REJECT, 'Rechazada'),
    ]

    CHANNEL_CUSTOMER_ACCOUNT = 'customer_account'
    # QUOTE-DECISION. The customer answered from the tracking link they hold.
    CHANNEL_TRACKING_LINK = 'tracking_link'
    # QUOTE-DECISION. STAFF wrote down what the customer told them. These are
    # set by a different endpoint, behind its own capability, and always with
    # `source=staff` and `recorded_by`: the record never claims the customer
    # pressed a button they did not press.
    CHANNEL_STAFF_IN_PERSON = 'staff_in_person'
    CHANNEL_STAFF_PHONE = 'staff_phone'
    CHANNEL_STAFF_WHATSAPP = 'staff_whatsapp'
    CHANNEL_STAFF_OTHER = 'staff_other'
    CHANNEL_CHOICES = [
        (CHANNEL_CUSTOMER_ACCOUNT, 'Cuenta del cliente'),
        (CHANNEL_TRACKING_LINK, 'Enlace de seguimiento'),
        (CHANNEL_STAFF_IN_PERSON, 'Presencial'),
        (CHANNEL_STAFF_PHONE, 'Llamada'),
        (CHANNEL_STAFF_WHATSAPP, 'WhatsApp'),
        (CHANNEL_STAFF_OTHER, 'Otro'),
    ]
    #: What a staff member may name, and the channel it is stored as.
    STAFF_CHANNELS = {
        'in_person': CHANNEL_STAFF_IN_PERSON,
        'phone': CHANNEL_STAFF_PHONE,
        'whatsapp': CHANNEL_STAFF_WHATSAPP,
        'other': CHANNEL_STAFF_OTHER,
    }

    SOURCE_CUSTOMER = 'customer'
    SOURCE_STAFF = 'staff'
    SOURCE_CHOICES = [
        (SOURCE_CUSTOMER, 'El cliente'),
        (SOURCE_STAFF, 'Registrada por el personal'),
    ]

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_quote_decisions',
    )
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='quote_decisions',
    )
    quote = models.OneToOneField(
        RepairQuote, on_delete=models.PROTECT, related_name='decision',
    )
    customer = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name='repair_quote_decisions',
    )
    # The login that acted. SET_NULL so deleting an account does not delete the
    # record of a decision the business acted on.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_quote_decisions',
    )

    decision = models.CharField(max_length=16, choices=DECISION_CHOICES)
    channel = models.CharField(
        max_length=32, choices=CHANNEL_CHOICES, default=CHANNEL_CUSTOMER_ACCOUNT,
    )

    # WHO ACTED, as distinct from who decided. `customer` always decided.
    # `source=customer`: they did it themselves (`user` is their login, or empty
    # when it came through the tracking link). `source=staff`: an employee
    # recorded what the customer told them, and `recorded_by` is that employee.
    source = models.CharField(
        max_length=16, choices=SOURCE_CHOICES, default=SOURCE_CUSTOMER,
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_quote_decisions_recorded',
    )
    # Staff → file. "Called at 10:15 and accepted." Internal.
    note = models.CharField(max_length=300, blank=True, default='')
    # Customer → company. Optional, never echoed to a public timeline: free text
    # from a customer is not something a future visibility policy should be able
    # to publish by accident.
    reason = models.TextField(max_length=1000, blank=True)

    quoted_total = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)

    # Resolved through `client_ip.get_client_ip()` — the platform's single
    # authority on who the caller is (P0-B). Never `X-Forwarded-For` read by
    # hand: the leftmost entry of that header is the one an attacker writes.
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    decided_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-decided_at', '-pk']
        indexes = [
            models.Index(fields=['company', 'decided_at']),
            models.Index(fields=['repair_order']),
        ]

    def __str__(self):
        return f'{self.get_decision_display()} · cotización {self.quote_id}'

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            raise ValidationError('Una decisión del cliente no se puede modificar.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una decisión del cliente no se puede borrar.')


class RepairTrackingLink(models.Model):
    """
    SERVICE-TRACKING — the address a customer follows their repair at.

    THE TOKEN IS NOT STORED. What is stored is `uid`, a random identifier; the
    token handed to the customer is `uid` plus a MAC of it made with the
    server's secret (`tracking_services`). A copy of this table is therefore not
    a list of working links, and the link can still be rebuilt whenever a
    notification needs to carry it.

    ONE LIVE LINK PER ORDER. Rotating revokes the current one and creates
    another; revoking leaves none. Rows are kept: "this link was valid from A
    to B" is what answers "who could have seen this".

    It opens ONE order, of one company, and shows only what that order's
    customer may see. It is not an account and grants nothing else.
    """

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='repair_tracking_links',
    )
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.CASCADE, related_name='tracking_links',
    )
    uid = models.CharField(max_length=32, unique=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_tracking_links_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='repair_tracking_links_revoked',
    )
    # How often it was opened. No address, no device: knowing the link is used
    # does not require knowing by whom.
    view_count = models.PositiveIntegerField(default=0)
    last_viewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['repair_order'], condition=models.Q(revoked_at__isnull=True),
                name='one_live_tracking_link_per_order',
            ),
        ]

    def __str__(self):
        return f'seguimiento orden {self.repair_order_id}'

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None


class RepairResultCode(models.TextChoices):
    """
    How a piece of work ENDED. Platform-owned, three members, no more.

    A repair that was authorised can end three ways a shop actually
    distinguishes: it worked, it partly worked, or it did not. Anything finer —
    "replaced screen", "cleaned board" — is `work_performed`, which is prose,
    because a taxonomy of repairs is a taxonomy of every device ever made.

    NOT A LIFECYCLE STATE. `RepairStatusCode.REPAIRED` says the technician
    finished; this says what finishing amounted to. An unresolved repair is
    still `repaired` in the lifecycle sense — the bench work is over — and the
    device still has to pass quality control and be collected.
    """

    SUCCESS = 'success', 'Resuelto'
    PARTIAL = 'partial', 'Resuelto parcialmente'
    UNRESOLVED = 'unresolved', 'No resuelto'


class RepairExecution(models.Model):
    """
    THE WORK, not the order. M10 / BR-005C.

    `RepairOrder` is the ticket: who brought what in, where it is in its life,
    what the customer was told. `RepairExecution` is the bench record: when
    somebody started, what they actually did, which parts came off the shelf,
    when they stopped. Folding these together would have been half a day's less
    work and would have made "how long does a screen replacement take?"
    unanswerable — the ticket's clock starts at the counter, hours or days
    before a technician touches anything.

    IT IS NOT AN E-COMMERCE ORDER, AND IT NEVER BECOMES ONE. Nothing here is
    charged, nothing here reserves anything for sale, and no `Order` row is
    written by any code path that touches this model. The money conversation
    already happened, once, on the quote the customer approved.

    ONE OPEN EXECUTION PER ORDER, enforced in the database by a partial unique
    constraint rather than by a query-then-insert. Two technicians opening the
    same order on two tablets is not a hypothetical, and the second INSERT has
    to lose in the row, not in a race the application thinks it won.

    WHY NOT `OneToOneField`: M11's quality control can FAIL a repair and send it
    back to the bench. That second attempt is a second execution — the first one
    is finished, immutable evidence of what was done and what it cost in parts,
    and overwriting it to save a row would destroy the only record of the work
    that did not hold. The constraint below allows the history and forbids the
    ambiguity.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_executions',
    )
    # PROTECT, like every other service row: a repair order that has been worked
    # on carries stock movements, and deleting it would orphan the Kardex.
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='executions',
    )

    # Server-stamped, both of them. There is no field on any serializer that
    # lets a caller say when work began or ended — see DEC-020, and the same
    # reason: having a field is being able to fill it in, and a bench clock
    # somebody can set is not evidence.
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    # What the technician actually did. Deliberately NOT seeded from
    # `RepairDiagnostic.recommended_action`: the diagnosis is a proposal and this
    # is the record of what happened, and pre-filling one with the other is how
    # a shop ends up with a hundred repairs whose notes all say what somebody
    # intended rather than what they found.
    work_performed = models.TextField(max_length=4000, blank=True)
    result = models.CharField(
        max_length=16, choices=RepairResultCode.choices, blank=True,
    )
    internal_notes = models.TextField(max_length=2000, blank=True)

    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='repair_executions_started',
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='repair_executions_completed',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-started_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['repair_order'],
                condition=models.Q(completed_at__isnull=True),
                name='one_open_execution_per_repair_order',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'started_at']),
            models.Index(fields=['repair_order', 'started_at']),
        ]

    def __str__(self):
        return f'Trabajo · orden {self.repair_order_id}'

    @property
    def is_completed(self) -> bool:
        return self.completed_at is not None

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                raise ValidationError(
                    'La orden no pertenece a la empresa de este trabajo.'
                )

    def save(self, *args, **kwargs):
        """
        A COMPLETED EXECUTION IS EVIDENCE. It does not get edited.

        The same guarantee M9 gave a published quote, for the same reason: a
        record somebody can revise after the fact is a record nobody can rely
        on. `completed_at`, `result` and `work_performed` are what a warranty
        claim, a quality check and a dispute will all be read against.

        Stamping the completion itself is allowed through — that is the write
        that closes the row — and so is anything that touches no work field, so
        M11 can link a quality check without reopening the bench notes.
        """
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            stored = (
                RepairExecution.objects.filter(pk=self.pk)
                .values_list('completed_at', flat=True)
                .first()
            )
            if stored is not None:
                allowed = set(kwargs.get('update_fields') or [])
                content = {
                    'work_performed', 'result', 'internal_notes', 'started_at',
                    'started_by', 'started_by_id', 'completed_at', 'completed_by',
                    'completed_by_id', 'company', 'company_id', 'repair_order',
                    'repair_order_id',
                }
                if not allowed or (allowed & content):
                    raise ValidationError(
                        'Un trabajo finalizado no se puede modificar.'
                    )
        self.clean()
        return super().save(*args, **kwargs)


class PartUsage(models.Model):
    """
    ONE part, out of ONE branch's stock, for ONE repair. M10 / BR-005C.

    THIS ROW IS NOT THE INVENTORY RECORD. `StockMovement` is what happened to
    the shop's stock; this is what the repair consumed, and the two answer
    different questions — "why is this shelf one battery lighter?" versus "what
    went into this customer's phone?". They are linked one-to-one and neither
    substitutes for the other. A usage row without a movement would be a part
    that left no hole; a movement without a usage row would be a hole nobody can
    explain.

    THE BRANCH IS THE ORDER'S, NEVER THE CALLER'S. There is no branch field on
    any request that reaches here. A technician cannot say "take it from the
    other shop": there is no inter-branch transfer in this flow, so consuming
    another branch's stock would move units on paper that nobody physically
    moved. It is copied onto this row anyway, because an order's branch is a
    living field and this is history.

    EVERY PART TRACES TO AN APPROVED LINE. `quote_item` is required and must be
    a `part` line of the quote the customer approved. Not "a product in the
    catalogue" — a part somebody was told the price of and said yes to. A
    technician who needs something extra goes back through diagnosis and a new
    quote; that is slower, and it is the difference between a shop and a shop
    that surprises people with the bill.

    IDEMPOTENCY IS A COLUMN PAIR, NOT A CONVENTION. Same shape the POS sale and
    the native checkout already use: a client-minted key plus a fingerprint of
    the request, and a partial unique constraint that makes the database decide
    who won. Booking out a part is a physical fact; a network timeout must not
    be able to produce two of them.

    REVERSAL IS COMPENSATION, NEVER DELETION. `reversed_at` and
    `reversal_movement` mark this row; the original row and its original
    movement stay exactly as written. Nothing here is ever edited to a smaller
    number.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='part_usages',
    )
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='part_usages',
    )
    execution = models.ForeignKey(
        RepairExecution, on_delete=models.PROTECT, related_name='part_usages',
    )
    # Required. The traceability rule above, expressed as a NOT NULL.
    quote_item = models.ForeignKey(
        RepairQuoteItem, on_delete=models.PROTECT, related_name='part_usages',
    )
    product = models.ForeignKey(
        Product, on_delete=models.PROTECT, related_name='part_usages',
    )
    branch = models.ForeignKey(
        Branch, on_delete=models.PROTECT, related_name='part_usages',
    )

    # Integer, because stock is. `BranchStock.quantity` is a
    # PositiveIntegerField with a non-negative check constraint, and half a
    # battery is not a thing this platform can represent. A quoted part line
    # carrying a fractional quantity is refused at the service layer rather
    # than silently rounded into somebody's inventory.
    quantity = models.PositiveIntegerField()

    # The evidence link. OneToOne because a usage consumes exactly once; PROTECT
    # because the Kardex line must outlive any attempt to tidy up.
    stock_movement = models.OneToOneField(
        StockMovement, on_delete=models.PROTECT, related_name='part_usage',
    )

    # A snapshot, not a join. `Product.name` can be edited or the product
    # archived, and six months from now the question "what did you put in my
    # laptop?" still has to have an answer.
    description = models.CharField(max_length=200)

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='part_usages_recorded',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    # --- Idempotency (mirrors Order.pos_idempotency_key / .idempotency_key) ---
    idempotency_key = models.CharField(max_length=64, blank=True, default='')
    request_fingerprint = models.CharField(max_length=64, blank=True, default='')

    # --- Compensation ---
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='part_usages_reversed',
    )
    reversal_movement = models.OneToOneField(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT,
        related_name='reversed_part_usage',
    )
    reversal_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_part_usage_idempotency_key_per_company',
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name='part_usage_quantity_positive',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'created_at']),
            models.Index(fields=['repair_order', 'created_at']),
            models.Index(fields=['execution']),
            models.Index(fields=['quote_item']),
        ]

    def __str__(self):
        return f'{self.quantity} × {self.description} · orden {self.repair_order_id}'

    @property
    def is_reversed(self) -> bool:
        return self.reversed_at is not None

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                raise ValidationError(
                    'La orden no pertenece a la empresa de este consumo.'
                )
        if self.product_id and self.company_id:
            if self.product.company_id != self.company_id:
                raise ValidationError(
                    'El producto no pertenece a la empresa de este consumo.'
                )
        if self.branch_id and self.company_id:
            if self.branch.company_id != self.company_id:
                raise ValidationError(
                    'La sucursal no pertenece a la empresa de este consumo.'
                )

    def save(self, *args, **kwargs):
        """
        WHAT WAS CONSUMED IS NOT EDITABLE. Only the reversal marks it.

        A row that can be revised is a row that cannot settle an argument about
        what went into somebody's device. Correcting a mistake means writing a
        compensating movement and stamping this row as reversed — which leaves
        both facts visible, the original consumption and the correction, in the
        order they happened.
        """
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            allowed = set(kwargs.get('update_fields') or [])
            frozen = {
                'company', 'company_id', 'repair_order', 'repair_order_id',
                'execution', 'execution_id', 'quote_item', 'quote_item_id',
                'product', 'product_id', 'branch', 'branch_id', 'quantity',
                'stock_movement', 'stock_movement_id', 'description', 'actor',
                'actor_id', 'idempotency_key', 'request_fingerprint',
            }
            if not allowed or (allowed & frozen):
                raise ValidationError(
                    'Un consumo de repuesto no se puede modificar. '
                    'Regístralo como reverso.'
                )
        self.clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError(
            'Un consumo de repuesto no se puede borrar. Regístralo como reverso.'
        )


class QualityResultCode(models.TextChoices):
    """
    How ONE check on a checklist came out.

    `NOT_APPLICABLE` is a real answer and not a hedge: a checklist that asks
    about a camera is asking a laptop a question it does not have. Without it
    a technician either lies or leaves the row blank, and a blank row cannot be
    told apart from one nobody got to.
    """

    PASS = 'pass', 'Correcto'
    FAIL = 'fail', 'Falla'
    NOT_APPLICABLE = 'not_applicable', 'No aplica'


class QualityCheckStatus(models.TextChoices):
    """
    The state of ONE quality check. NOT a lifecycle state of the order.

    Deliberately a separate enum from `RepairStatusCode`. The order and the
    check move together today, but they are different objects with different
    lives — a failed check stays FAILED forever while the order goes back to the
    bench — and folding them into one vocabulary would make the second check on
    the same order impossible to describe.
    """

    IN_PROGRESS = 'in_progress', 'En curso'
    PASSED = 'passed', 'Aprobado'
    FAILED = 'failed', 'Rechazado'


class QualityChecklistTemplate(models.Model):
    """
    What a company tests, for one kind of device. M11 / BR-005D.

    WHY A TEMPLATE AND NOT A HARDCODED LIST. The checks a shop runs on a laptop
    are not the ones it runs on a games console, and a platform that shipped one
    fixed list would be a platform that only fits the shop it was written in.
    This is the smallest thing that adapts: a named list of items, owned by a
    tenant, optionally tied to a device type.

    WHY NOT MORE THAN THIS. No field types, no conditional logic, no scoring, no
    branching. A quality checklist is a list of things somebody looks at and
    marks; building a form engine to express that would be building a product
    nobody asked for.

    `device_type` NULL means "use this when nothing more specific exists". A
    company gets one of those at provisioning and can add specific ones later.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='quality_templates',
    )
    name = models.CharField(max_length=120)
    # Mirrors `Device.TYPE_CHOICES`; NULL is the fallback for every type.
    device_type = models.CharField(max_length=16, blank=True, default='', db_index=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['company', 'device_type', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'device_type'],
                condition=models.Q(is_active=True),
                name='one_active_quality_template_per_device_type',
            ),
        ]
        indexes = [models.Index(fields=['company', 'is_active'])]

    def __str__(self):
        return f'{self.name} ({self.device_type or "general"})'


class QualityChecklistTemplateItem(models.Model):
    """One line of a template. Edited freely — a check copies it, never cites it."""

    template = models.ForeignKey(
        QualityChecklistTemplate, on_delete=models.CASCADE, related_name='items',
    )
    # A stable machine code so reports can count "how often does charging fail?"
    # across companies that renamed the label.
    code = models.CharField(max_length=40)
    label = models.CharField(max_length=200)
    #: A required item must be answered before the check can pass. `not_applicable`
    #: counts as answered — it is a judgement, not a blank.
    is_required = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'pk']
        constraints = [
            models.UniqueConstraint(
                fields=['template', 'code'], name='unique_quality_item_code_per_template',
            ),
        ]

    def __str__(self):
        return self.label


class QualityCheck(models.Model):
    """
    ONE inspection of ONE repair, at ONE moment. M11 / BR-005D.

    IT IS A SNAPSHOT, NOT A VIEW OF A TEMPLATE. Its items are copied when it
    opens, so an administrator who edits the checklist tomorrow does not rewrite
    what was tested yesterday. That is the whole reason `QualityCheckItem` holds
    its own `code` and `label` rather than a foreign key to the template line.

    MORE THAN ONE PER ORDER. A failed check sends the device back to the bench
    and the next attempt is inspected again — a second check, with the first
    left exactly as it was. Same shape as `RepairExecution`, and the same
    partial unique constraint keeps exactly one of them open.

    `checked_by` IS RECORDED SEPARATELY FROM WHO DID THE WORK. M11 does not
    require them to differ: no rule in this business says a technician may not
    test their own repair, and inventing one would stop a one-person shop from
    using the module at all. But the two names are stored apart, so the day a
    company does require a second pair of eyes, the data to enforce it is
    already there. Answering that question later is impossible if the columns
    were never separate.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='quality_checks',
    )
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='quality_checks',
    )
    # The work this check is judging. PROTECT: a completed execution is the
    # evidence the check was run against.
    execution = models.ForeignKey(
        RepairExecution, on_delete=models.PROTECT, related_name='quality_checks',
    )
    # Which template it was copied from, for reporting. SET_NULL because the
    # snapshot below is the record, and a deleted template must not take a
    # historical inspection with it.
    template = models.ForeignKey(
        QualityChecklistTemplate, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='checks',
    )
    template_name = models.CharField(max_length=120, blank=True)

    status = models.CharField(
        max_length=16, choices=QualityCheckStatus.choices,
        default=QualityCheckStatus.IN_PROGRESS, db_index=True,
    )
    # Internal. The customer never sees this — see the customer serializers.
    notes = models.TextField(max_length=2000, blank=True)

    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='quality_checks_started',
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='quality_checks_completed',
    )
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-started_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['repair_order'],
                condition=models.Q(status='in_progress'),
                name='one_open_quality_check_per_repair_order',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'started_at']),
            models.Index(fields=['repair_order', 'started_at']),
            models.Index(fields=['execution']),
        ]

    def __str__(self):
        return f'Control de calidad · orden {self.repair_order_id}'

    @property
    def is_open(self) -> bool:
        return self.status == QualityCheckStatus.IN_PROGRESS

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                raise ValidationError(
                    'La orden no pertenece a la empresa de este control.'
                )

    def save(self, *args, **kwargs):
        """
        A SETTLED CHECK IS EVIDENCE. It does not get edited.

        Same guarantee M9 gave a published quote and M10 gave a finished
        execution, for the same reason: a record somebody can revise after the
        fact is a record nobody can rely on. This is what a warranty claim and a
        dispute will be read against.
        """
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            stored = (
                QualityCheck.objects.filter(pk=self.pk)
                .values_list('status', flat=True)
                .first()
            )
            if stored is not None and stored != QualityCheckStatus.IN_PROGRESS:
                allowed = set(kwargs.get('update_fields') or [])
                content = {
                    'status', 'notes', 'checked_by', 'checked_by_id',
                    'completed_by', 'completed_by_id', 'completed_at',
                    'started_at', 'company', 'company_id', 'repair_order',
                    'repair_order_id', 'execution', 'execution_id',
                    'template_name',
                }
                if not allowed or (allowed & content):
                    raise ValidationError(
                        'Un control de calidad cerrado no se puede modificar.'
                    )
        self.clean()
        return super().save(*args, **kwargs)


class QualityCheckItem(models.Model):
    """
    One thing that was looked at, and how it came out.

    `code` and `label` are COPIED from the template, not joined to it. An
    administrator who renames "Carga" to "Puerto de carga" tomorrow has not
    changed what a technician read on the screen yesterday, and a report that
    re-rendered old checks through today's template would be quietly rewriting
    history.
    """

    quality_check = models.ForeignKey(
        QualityCheck, on_delete=models.CASCADE, related_name='items',
    )
    code = models.CharField(max_length=40)
    label = models.CharField(max_length=200)
    is_required = models.BooleanField(default=True)
    result = models.CharField(
        max_length=16, choices=QualityResultCode.choices, blank=True,
    )
    # Internal. Why a check failed is a technician's note to the shop, and the
    # customer serializers have no field for it.
    notes = models.CharField(max_length=300, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        constraints = [
            models.UniqueConstraint(
                fields=['quality_check', 'code'],
                name='unique_quality_result_code_per_check',
            ),
        ]
        indexes = [models.Index(fields=['quality_check', 'sort_order'])]

    def __str__(self):
        return f'{self.label}: {self.result or "sin responder"}'

    @property
    def is_answered(self) -> bool:
        return bool(self.result)

    @property
    def is_blocking(self) -> bool:
        """A FAIL blocks a pass. `not_applicable` does not — it is an answer."""
        return self.result == QualityResultCode.FAIL


class RepairDelivery(models.Model):
    """
    The device left with somebody. M12 / BR-005E.

    ONE PER ORDER, as a `OneToOneField`, because a repair is handed over once. A
    device that comes back under warranty comes back as a NEW order citing this
    one — the shape M11's rework already established for a second attempt, and
    the shape that keeps this record from ever being rewritten.

    WHAT IS RECORDED, AND WHAT IS NOT. Who handed it over, who took it, when,
    and an optional internal note. That is the whole of it.

    `recipient_name` IS FREE TEXT AND STAYS THAT WAY. It is the name the person
    at the counter wrote down — often the customer, often a relative, sometimes
    a courier — and the platform has no way to verify any of them. Storing an
    identity document would be storing personal data to support a claim this
    software cannot actually make.

    NO SIGNATURE, NO PHOTO. DEC-016 still has no storage provider, and a
    `conformity` flag with nothing behind it would be a claim of consent nobody
    captured. When evidence exists it will be a phase, not a column snuck in
    here.

    NO PAYMENT. This platform cannot charge for a repair: `PaymentTransaction`
    is bound to an e-commerce `Order` by a non-null FK, with no tenant column
    and no generic relation. So delivery does NOT check a balance and does not
    pretend one was settled. Service payment is its own phase, and writing
    `paid = True` here to look complete would be the worst kind of lie — the
    kind a shop would believe.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_deliveries',
    )
    # OneToOne: a repair is delivered once. PROTECT because a delivered order is
    # the evidence that it was.
    repair_order = models.OneToOneField(
        RepairOrder, on_delete=models.PROTECT, related_name='delivery',
    )

    #: Whoever was at the counter. Server-stamped from the authenticated caller;
    #: there is no field for it on any serializer.
    delivered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='repair_deliveries_made',
    )
    #: The name the counter wrote down. Free text on purpose — see the class
    #: docstring. Required: "somebody took it" without a name is not a record.
    recipient_name = models.CharField(max_length=160)
    #: Internal. The customer contract has no field for it.
    notes = models.TextField(max_length=1000, blank=True)

    delivered_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    # --- Idempotency (same shape as PartUsage, the POS sale and the checkout) ---
    #
    # Handing a device over is a physical fact and the request is not
    # idempotent from the client's side: two tablets at one counter, or a
    # timeout and a second tap, must not produce two handovers of one device.
    idempotency_key = models.CharField(max_length=64, blank=True, default='')
    request_fingerprint = models.CharField(max_length=64, blank=True, default='')

    class Meta:
        ordering = ['-delivered_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_delivery_idempotency_key_per_company',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'delivered_at']),
        ]

    def __str__(self):
        return f'Entrega · orden {self.repair_order_id}'

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                raise ValidationError(
                    'La orden no pertenece a la empresa de esta entrega.'
                )
        if not (self.recipient_name or '').strip():
            raise ValidationError('Registra quién recibió el equipo.')

    def save(self, *args, **kwargs):
        """
        A HANDOVER IS EVIDENCE. It is written once and never edited.

        The same guarantee M9 gave a published quote, M10 a finished execution
        and M11 a settled check. This is the record a warranty claim and a
        dispute will be read against, and the last thing that should be
        revisable is who said they collected the device.
        """
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            raise ValidationError('Una entrega no se puede modificar.')
        self.clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una entrega no se puede borrar.')


class RepairPayment(models.Model):
    """
    Money received against a repair. M12B / BR-005F.

    A LEDGER, NOT A FLAG. `RepairOrder` has no `paid` boolean and will not get
    one: a repair can be settled with a deposit and a balance, and a boolean
    cannot describe "two hundred of five hundred". Every payment is a row, the
    balance is arithmetic over the rows, and nothing anywhere stores a total
    that could drift from the rows that produced it.

    WHY THIS IS NOT `PaymentTransaction`
    ------------------------------------
    Verified against the model rather than assumed. `PaymentTransaction.order`
    is a non-null `ForeignKey(Order, PROTECT)` and the class has NO company
    column at all — its tenancy is `order.company`, which its own docstring
    states. Making that FK nullable would leave every tenant read with nothing
    to read from, and `order_number` is globally unique, so repair payments
    would share one number space with the storefront. The notification handler
    reaches through `attempt.order` to compare against `Order.total`, write
    `order.paid`, move sale stock, empty a cart and send order e-mails; there is
    no seam in it for a payee that is not an Order.

    That is DEC-012 in one paragraph: technical service is its own domain and
    does not get represented as an e-commerce purchase. What IS shared, when an
    online flow arrives, is `store/payments/` — the provider adapter knows
    nothing about orders and never will.

    APPEND-ONLY, LIKE EVERY OTHER PIECE OF EVIDENCE HERE
    ----------------------------------------------------
    `save()` refuses to change what was received; `delete()` always raises. A
    mistake is corrected by REVERSING — the row is stamped, both facts stay
    visible in the order they happened, and the summary counts the net. That is
    the shape `PartUsage` already uses for a part that went into a device by
    mistake, and money deserves at least as much care as a battery.

    A REVERSAL IS NOT A REFUND. It says "this row should not have been written".
    Whether cash went back over the counter is between the shop and the
    customer; whether a gateway returned money needs a provider call that does
    not exist yet. Nothing here claims either.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='repair_payments',
    )
    repair_order = models.ForeignKey(
        RepairOrder, on_delete=models.PROTECT, related_name='payments',
    )

    # Decimal, never float. This is the one table where a rounding artefact
    # would be somebody's money.
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    #: Frozen from the APPROVED QUOTE at the moment of payment, never from the
    #: client. A payment in a currency other than the debt is not a payment.
    currency = models.CharField(max_length=3)

    method = models.CharField(max_length=16, choices=PaymentMethod.choices)
    #: A voucher number, an operation code, the digits a terminal printed. Free
    #: text on purpose, and NEVER card data — see `clean()`.
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(max_length=1000, blank=True)

    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='repair_payments_received',
    )
    received_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    idempotency_key = models.CharField(max_length=64, blank=True, default='')
    request_fingerprint = models.CharField(max_length=64, blank=True, default='')

    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='repair_payments_reversed',
    )
    reversal_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ['-received_at', '-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_repair_payment_idempotency_key_per_company',
            ),
            # Zero is not a payment and a negative one is a refund this platform
            # cannot perform. A reversal is a STAMP on the original row, not a
            # negative twin, so the sign never needs to vary.
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='repair_payment_amount_positive',
            ),
            # `online` belongs to a gateway flow that does not exist. Recording
            # it by hand would assert that a provider authorised something
            # nobody asked it to. The constraint is deliberate friction: the
            # phase that builds the online flow drops it in the same migration
            # that adds the attempt table, and until then the value cannot be
            # written by any path at all.
            models.CheckConstraint(
                condition=~models.Q(method=PaymentMethod.ONLINE),
                name='repair_payment_method_is_not_online_yet',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'received_at']),
            models.Index(fields=['repair_order', 'received_at']),
        ]

    def __str__(self):
        return f'{self.amount} {self.currency} — orden {self.repair_order_id}'

    @property
    def is_reversed(self) -> bool:
        return self.reversed_at is not None

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.repair_order_id and self.company_id:
            if self.repair_order.company_id != self.company_id:
                raise ValidationError(
                    'La orden no pertenece a la empresa de este pago.'
                )
        if self.amount is not None and self.amount <= 0:
            raise ValidationError('Un pago debe ser mayor que cero.')
        if self.method == PaymentMethod.ONLINE:
            raise ValidationError(
                'El pago en línea del servicio todavía no existe. Registra el '
                'medio con el que realmente se recibió el dinero.'
            )
        # A reference is a voucher number, not a card. Somebody typing sixteen
        # digits into a free-text field is a data-protection incident waiting
        # for a report to print it, and refusing here costs nothing.
        digits = ''.join(ch for ch in (self.reference or '') if ch.isdigit())
        if len(digits) >= 13:
            raise ValidationError(
                'La referencia no puede contener un número de tarjeta.'
            )

    def save(self, *args, **kwargs):
        """
        WHAT WAS RECEIVED IS NOT EDITABLE. Only the reversal marks it.

        A row that can be revised is a row that cannot settle an argument about
        money. Correcting a mistake means stamping this row as reversed, which
        leaves both facts visible — what was recorded and that it was undone —
        in the order they happened.
        """
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            allowed = set(kwargs.get('update_fields') or [])
            frozen = {
                'company', 'company_id', 'repair_order', 'repair_order_id',
                'amount', 'currency', 'method', 'reference', 'received_by',
                'received_by_id', 'received_at', 'idempotency_key',
                'request_fingerprint',
            }
            if not allowed or (allowed & frozen):
                raise ValidationError(
                    'Un pago no se puede modificar. Regístralo como reverso.'
                )
        self.clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError(
            'Un pago no se puede borrar. Regístralo como reverso.'
        )


# ---------------------------------------------------------------------------
# M12B — Centro de notificaciones
# ---------------------------------------------------------------------------
#
# FOUR THINGS THAT ARE NOT THE SAME THING, and the reason there are three
# tables instead of one:
#
#   something happened          → NotificationEvent
#   somebody should know        → Notification
#   we tried to tell them       → NotificationDelivery
#   they read it                → Notification.read_at
#
# The temptation is one table with a `sent_email` boolean. It collapses the
# moment a second recipient appears, or a second channel, or a retry — and the
# collapse is silent: you discover it when somebody gets five copies of the
# same message because a webhook was replayed.
#
# IN-APP IS THE DURABLE RECORD. A `Notification` row IS the notification. Email
# is a delivery attempt against it, and an SMTP outage must not make the event
# vanish — the quote is still available whether or not the mail server was up.


class NotificationEvent(models.Model):
    """
    Something happened in the business, recorded once.

    NOT a message. It has no title, no recipient and no channel: those are
    decisions made ABOUT it, downstream. Keeping them apart is what lets one
    event fan out to a technician and a customer without either of them
    inventing a second event.

    `event_key` IS THE IDEMPOTENCY. It is derived from the ENTITY the event is
    about, never from the request that noticed it. A payment webhook replayed
    ten times, a quote published twice by a double-click, a delivery recorded
    with the same idempotency key — all produce the same key, and the unique
    constraint turns the second attempt into a no-op instead of a second inbox
    item. Keys are built server-side; nothing a client sends reaches them.

    `payload` IS DELIBERATELY THIN. Enough to render a one-line summary and
    nothing more. It is not an audit log and not a cache of the entity: the
    real record lives in its own module behind its own authorisation, and a
    notification that carried the diagnosis would be a way to read the
    diagnosis without permission.
    """

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='notification_events',
    )
    event_type = models.CharField(max_length=64, db_index=True)

    # Server-derived, entity-shaped. See NOTIFICATION_EVENTS.
    event_key = models.CharField(max_length=200, unique=True)

    # What the event is about, so a notification can link to it without
    # storing a URL somebody could point anywhere.
    target_type = models.CharField(max_length=32, blank=True)
    target_id = models.PositiveIntegerField(null=True, blank=True)

    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'event_type', 'created_at']),
        ]

    def __str__(self):
        return f'{self.event_type} ({self.event_key})'


class Notification(models.Model):
    """
    ONE notice for ONE recipient.

    Fifteen recipients means fifteen rows, not one row holding a list. A list
    cannot be marked read by one person, cannot be counted per user, and cannot
    be scoped by the queries that make an inbox fast.

    TWO AUDIENCES THAT NEVER MIX. `user` is staff; `customer` is the buyer. The
    constraint below enforces exactly one, because a row with neither belongs
    to nobody and a row with both would be read by whichever surface asked
    first. They are served by different APIs on purpose — a single endpoint
    that switched queryset on `is_staff` is precisely the shape this project
    keeps refusing.
    """

    class Audience(models.TextChoices):
        INTERNAL = 'internal', 'Interno'
        CUSTOMER = 'customer', 'Cliente'

    class Priority(models.TextChoices):
        INFO = 'info', 'Informativa'
        ACTION = 'action', 'Requiere acción'
        WARNING = 'warning', 'Advertencia'
        CRITICAL = 'critical', 'Crítica'

    class Source(models.TextChoices):
        # M12B emits only SYSTEM. ANNOUNCEMENT exists so M12C can add composed
        # messages without a migration that rewrites every existing row — the
        # column is one character of schema now and a data migration later.
        SYSTEM = 'system', 'Evento del sistema'
        ANNOUNCEMENT = 'announcement', 'Comunicado'

    event = models.ForeignKey(
        NotificationEvent, on_delete=models.CASCADE, related_name='notifications',
        null=True, blank=True,
    )
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='notifications',
    )
    audience = models.CharField(
        max_length=16, choices=Audience.choices, db_index=True,
    )
    source = models.CharField(
        max_length=16, choices=Source.choices, default=Source.SYSTEM,
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE, related_name='notifications',
    )
    customer = models.ForeignKey(
        'store.Customer', null=True, blank=True,
        on_delete=models.CASCADE, related_name='notifications',
    )

    title = models.CharField(max_length=140)
    body = models.CharField(max_length=400, blank=True)
    priority = models.CharField(
        max_length=16, choices=Priority.choices, default=Priority.INFO,
    )

    # Structured, never a URL. The frontend builds the route; the destination
    # re-checks authority. A notification is an intention to navigate, not a
    # grant.
    target_type = models.CharField(max_length=32, blank=True)
    target_id = models.PositiveIntegerField(null=True, blank=True)

    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            # Exactly one recipient. Neither means nobody is told; both means
            # two surfaces would each think it is theirs.
            models.CheckConstraint(
                condition=(
                    models.Q(user__isnull=False, customer__isnull=True)
                    | models.Q(user__isnull=True, customer__isnull=False)
                ),
                name='notification_has_exactly_one_recipient',
            ),
            # THE DEDUPE THAT MATTERS. One person can match a recipient rule
            # twice — a technician who is also the branch's delivery staff —
            # and must still get one notice. The database decides that, not a
            # `.exists()` before a `.create()`.
            models.UniqueConstraint(
                fields=['event', 'user'],
                condition=models.Q(user__isnull=False, event__isnull=False),
                name='unique_notification_per_event_and_user',
            ),
            models.UniqueConstraint(
                fields=['event', 'customer'],
                condition=models.Q(customer__isnull=False, event__isnull=False),
                name='unique_notification_per_event_and_customer',
            ),
        ]
        indexes = [
            # The inbox query and the badge query, in that order.
            models.Index(fields=['company', 'user', 'read_at', '-created_at'],
                         name='notif_internal_inbox_idx'),
            models.Index(fields=['company', 'customer', 'read_at', '-created_at'],
                         name='notif_customer_inbox_idx'),
        ]

    def __str__(self):
        who = self.user_id or f'customer:{self.customer_id}'
        return f'{self.title} → {who}'


class NotificationDelivery(models.Model):
    """
    One attempt to carry one notification through one channel.

    Separate from the notification because delivery FAILS and notifications do
    not. An SMTP timeout is a fact about the mail server, not about whether the
    customer should know their quote is ready — and recording it on the
    notification itself would make "did this happen" and "did the email go out"
    the same question.

    NO CHANNEL ROW FOR IN-APP. The `Notification` row IS the in-app delivery;
    a row saying "we successfully wrote the row we are attached to" would be a
    tautology with an index on it.
    """

    class Channel(models.TextChoices):
        EMAIL = 'email', 'Correo'
        WHATSAPP = 'whatsapp', 'WhatsApp'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        SENT = 'sent', 'Enviada'
        # What the provider reports back afterwards (WhatsApp does; e-mail
        # does not). They only ever move forward: sent → delivered → read.
        DELIVERED = 'delivered', 'Entregada'
        READ = 'read', 'Leída'
        FAILED = 'failed', 'Fallida'
        # Nothing was wrong; there was simply nowhere to send it — a customer
        # with no e-mail, a company with no notification address configured.
        # Distinct from FAILED so a retry pass does not chase them forever.
        SKIPPED = 'skipped', 'Omitida'

    #: The message left this system. It is never sent again.
    DONE_STATUSES = ('sent', 'delivered', 'read')

    notification = models.ForeignKey(
        Notification, on_delete=models.CASCADE, related_name='deliveries',
    )
    channel = models.CharField(max_length=16, choices=Channel.choices)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True,
    )

    attempt_count = models.PositiveIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    # A short reason, never a traceback: those quote the request, and the
    # request can carry credentials.
    failure_reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # ── What a provider gives back (WHATSAPP-NOTIFY) ─────────────────────────
    # The provider's own id for the message: what its webhook quotes when it
    # reports delivery. Empty for e-mail.
    provider_message_id = models.CharField(max_length=128, blank=True, db_index=True)
    # Where it went, MASKED (`•••• 4321`). Enough for an operator to recognise
    # the number; the full one stays on the customer.
    recipient_masked = models.CharField(max_length=32, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    # When a failed attempt may be tried again. NULL on a failed row means
    # "not by itself": the failure was final, or the attempts ran out.
    next_attempt_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            # A retry updates this row; it never inserts a second one. Two rows
            # for one channel is how somebody gets the same e-mail twice.
            models.UniqueConstraint(
                fields=['notification', 'channel'],
                name='unique_delivery_per_notification_channel',
            ),
        ]
        indexes = [
            models.Index(fields=['status', 'channel']),
        ]

    def __str__(self):
        return f'{self.channel}:{self.status} (#{self.notification_id})'



# ---------------------------------------------------------------------------
# M12C — Comunicados internos
# ---------------------------------------------------------------------------
#
# A COMMUNIQUÉ IS NOT A CHAT, and it is not a notification either.
#
#   Announcement    the document somebody wrote
#   Notification    the copy that landed in one person's inbox
#
# M12B built a durable inbox and M12C composes into it. What M12B cannot hold
# is the document itself: a `Notification` says "an aviso, for a recipient". It
# does not remember who wrote the message, which audience was chosen, when it
# went out, or what the body said beyond the 400 characters it keeps as a
# preview. Storing those on the notification would mean storing them once per
# recipient, and a thousand copies of a paragraph is a thousand chances for it
# to disagree with itself.
#
# THE FULL TEXT LIVES HERE. `Notification.body` stays a preview and is NOT
# widened to hold documents — that field exists so a bell can render a line.


class Announcement(models.Model):
    """
    A deliberate internal message, composed by a person.

    PUBLISHED IS IMMUTABLE. Before publication everything is editable; after
    it, nothing is. A wrong communiqué is corrected by a NEW communiqué, the
    way a correction works on paper — because the alternative is that what
    somebody read yesterday can be made to have said something else today, and
    an inbox that can be rewritten behind you is worse than no record at all.

    `CANCELLED` means a draft was thrown away before it went out. It does NOT
    mean recall, unsend or delete: those do not exist here, and naming a state
    after them would promise something the platform cannot do.
    """

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        PUBLISHED = 'published', 'Publicado'
        CANCELLED = 'cancelled', 'Descartado'

    #: The company on whose behalf this was written, or NULL when the platform
    #: master wrote it. NULL here means "authored by the platform" and NEVER
    #: "addressed to everybody" — the audience lives in the rules below, and a
    #: missing tenant is not a broadcast.
    source_company = models.ForeignKey(
        'Company', on_delete=models.PROTECT, null=True, blank=True,
        related_name='authored_announcements',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='authored_announcements',
    )

    title = models.CharField(max_length=140)
    #: The whole text. Longer than `Notification.body` on purpose: that one is
    #: a preview, this one is the document.
    body = models.TextField(max_length=4000)
    priority = models.CharField(
        max_length=16, choices=Notification.Priority.choices,
        default=Notification.Priority.INFO,
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.DRAFT,
        db_index=True,
    )

    published_at = models.DateTimeField(null=True, blank=True)
    #: Frozen at publication. Counting rows later would answer a different
    #: question every day, because memberships change and the denominator of
    #: "how many have read it" must not move under the numerator.
    recipient_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['source_company', 'status', '-created_at']),
            models.Index(fields=['status', '-published_at']),
        ]
        constraints = [
            models.CheckConstraint(
                # A published row must carry its timestamp and a draft must not:
                # `published_at` is what every later read treats as the moment
                # the audience froze, so it may not be absent or invented.
                condition=(
                    models.Q(status='published', published_at__isnull=False)
                    | ~models.Q(status='published') & models.Q(published_at__isnull=True)
                ),
                name='announcement_published_has_a_timestamp',
            ),
        ]

    def __str__(self):
        return f'{self.title} ({self.status})'

    @property
    def is_editable(self) -> bool:
        return self.status == self.Status.DRAFT


class AnnouncementAudienceRule(models.Model):
    """
    One line of "who should get this", and it always names a company.

    NOT A JSON BLOB. The audience decides who reads an internal message, so it
    is queried, validated and audited; a dict in a text column can hold a
    branch id belonging to another tenant and nothing would notice until it
    did. Every rule is a row, every row has a tenant, and every foreign key is
    checked against it.
    """

    class Kind(models.TextChoices):
        ALL_COMPANY = 'all_company', 'Toda la empresa'
        BRANCH = 'branch', 'Sucursal'
        ROLE = 'role', 'Rol'
        CAPABILITY = 'capability', 'Capacidad'
        USER = 'user', 'Personas'

    announcement = models.ForeignKey(
        Announcement, on_delete=models.CASCADE, related_name='audience_rules',
    )
    #: NOT NULL, always. Even a platform-wide communiqué is stored as one rule
    #: per company: there is no such thing here as a rule whose tenant has to
    #: be guessed at read time.
    company = models.ForeignKey(
        'Company', on_delete=models.CASCADE, related_name='announcement_rules',
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)

    branch = models.ForeignKey(
        'Branch', on_delete=models.CASCADE, null=True, blank=True,
        related_name='announcement_rules',
    )
    role = models.ForeignKey(
        'CompanyRole', on_delete=models.CASCADE, null=True, blank=True,
        related_name='announcement_rules',
    )
    capability_code = models.CharField(max_length=64, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
        related_name='announcement_rules',
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['announcement', 'company']),
        ]
        constraints = [
            models.CheckConstraint(
                # Each kind carries exactly its own target and nothing else. A
                # BRANCH rule with a role attached is not a rule anybody wrote
                # on purpose; it is a bug that would resolve to a silently
                # different audience.
                condition=(
                    models.Q(kind='all_company', branch__isnull=True,
                             role__isnull=True, capability_code='',
                             user__isnull=True)
                    | models.Q(kind='branch', branch__isnull=False,
                               role__isnull=True, capability_code='',
                               user__isnull=True)
                    | models.Q(kind='role', role__isnull=False,
                               branch__isnull=True, capability_code='',
                               user__isnull=True)
                    | (models.Q(kind='capability', capability_code__gt='')
                       & models.Q(branch__isnull=True, role__isnull=True,
                                  user__isnull=True))
                    | models.Q(kind='user', user__isnull=False,
                               branch__isnull=True, role__isnull=True,
                               capability_code='')
                ),
                name='audience_rule_matches_its_kind',
            ),
        ]

    def __str__(self):
        return f'{self.kind}@{self.company_id} (#{self.announcement_id})'


# ---------------------------------------------------------------------------
# M12D — Evidencias fotográficas
# ---------------------------------------------------------------------------


class RepairEvidence(models.Model):
    """
    Una fotografía del estado de un equipo, en un momento del ciclo.

    LA FILA NO ES LA FOTO. Aquí viven los metadatos, la clave del objeto y el
    hash; los píxeles viven en un bucket privado. No hay `FileField`, no hay
    `ImageField` y no hay `BinaryField`: seis tests estructurales de este
    proyecto fallan si alguno aparece, y la razón está escrita desde M9 — una
    columna base64 sería una decisión de almacenamiento tomada por accidente.

    APPEND-ONLY. Nada se reemplaza. Corregir una evidencia es anularla y subir
    otra, porque una foto que puede cambiar por debajo deja de ser prueba de
    nada. Tampoco hay borrado físico desde la API: `voided_at` retira la
    evidencia de circulación y conserva el hecho de que existió.

    LA ETAPA NO ES UN ESTADO. Subir una foto no mueve `RepairOrder.status` ni
    lo mira: una evidencia DESCRIBE algo que pasó, no lo hace avanzar. Y se
    declara explícitamente en vez de deducirse de la hora, porque «antes» y
    «después» de una reparación no son dos momentos del reloj sino dos cosas
    distintas que alguien decidió fotografiar.
    """

    class Stage(models.TextChoices):
        INTAKE = 'intake', 'Ingreso'
        DIAGNOSIS = 'diagnosis', 'Diagnóstico'
        REPAIR_BEFORE = 'repair_before', 'Antes de reparar'
        REPAIR_DURING = 'repair_during', 'Durante la reparación'
        REPAIR_AFTER = 'repair_after', 'Después de reparar'
        #: El repuesto: la pieza retirada, la instalada, su serie o lote.
        PARTS = 'parts', 'Repuestos'
        QUALITY = 'quality', 'Control de calidad'
        #: El estado final del equipo, antes de que el cliente llegue.
        READY = 'ready', 'Listo para entrega'
        DELIVERY = 'delivery', 'Entrega'
        #: Un equipo que vuelve: cómo llegó en el reingreso y qué se reclamó.
        #: Son fotos NUEVAS; las del servicio original no se tocan.
        WARRANTY = 'warranty', 'Garantía / reingreso'
        OTHER = 'other', 'Otra'

    class Visibility(models.TextChoices):
        INTERNAL = 'internal', 'Interna'
        CUSTOMER = 'customer', 'Visible para el cliente'

    #: Explícita, y comprobada contra la orden al escribir. Derivarla siempre de
    #: `repair_order.company` sería correcto y haría imposible filtrar por
    #: empresa sin un JOIN en cada consulta de un módulo que lista fotos.
    company = models.ForeignKey(
        'Company', on_delete=models.CASCADE, related_name='repair_evidence',
    )
    repair_order = models.ForeignKey(
        'RepairOrder', on_delete=models.CASCADE, related_name='evidence',
    )

    stage = models.CharField(max_length=20, choices=Stage.choices, db_index=True)
    #: Lo que la foto muestra, dicho por quien la tomó: «golpe en la esquina
    #: inferior derecha al recibirlo». Es contexto de la evidencia, no el
    #: diagnóstico. Se puede corregir —queda registrado el texto anterior—; la
    #: foto no.
    caption = models.CharField(max_length=300, blank=True, default='')
    #: SIEMPRE interna al nacer. Que una foto llegue al cliente es una decisión
    #: que alguien toma, no un efecto secundario de subirla.
    visibility = models.CharField(
        max_length=16, choices=Visibility.choices, default=Visibility.INTERNAL,
        db_index=True,
    )

    #: La dirección del objeto. NO es una autorización: conocerla no permite
    #: descargarlo, porque el bucket es privado y cada acceso se comprueba.
    storage_key = models.CharField(max_length=300, unique=True)
    mime_type = models.CharField(max_length=40)
    byte_size = models.PositiveIntegerField()
    #: De los bytes FINALES, los que están en el bucket. Un hash del archivo que
    #: subió el técnico describiría algo que este sistema descarta.
    sha256 = models.CharField(max_length=64, db_index=True)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()

    #: Del upload original, y sólo para reconocer un reintento. NUNCA para
    #: deduplicar entre empresas: que dos talleres suban la misma foto no es
    #: asunto de ninguno de los dos, y responder «ya existe» lo delataría.
    source_sha256 = models.CharField(max_length=64, blank=True)
    source_byte_size = models.PositiveIntegerField(default=0)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='uploaded_evidence',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name='voided_evidence',
    )
    void_reason = models.CharField(max_length=300, blank=True)

    idempotency_key = models.CharField(max_length=120, blank=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ['stage', 'created_at']
        indexes = [
            models.Index(fields=['company', 'repair_order', 'stage']),
            models.Index(fields=['repair_order', 'visibility', 'voided_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='unique_evidence_idempotency_per_company',
            ),
            models.CheckConstraint(
                # Anular es un acto con autor y motivo. Una fila con fecha de
                # anulación y sin explicación es un borrado disfrazado.
                condition=(
                    models.Q(voided_at__isnull=True)
                    | models.Q(voided_at__isnull=False, void_reason__gt='')
                ),
                name='evidence_void_has_a_reason',
            ),
        ]

    def __str__(self):
        return f'{self.stage} #{self.pk} (orden {self.repair_order_id})'

    @property
    def is_voided(self) -> bool:
        return self.voided_at is not None


# ---------------------------------------------------------------------------
# M12F — contenido comercial del escaparate
# ---------------------------------------------------------------------------

def validate_cta_url(value):
    """
    El destino de un botón: ruta del propio sitio, http(s), `tel:` o `mailto:`.

    Misma filosofía que `validate_asset_url` y un motivo más fuerte: esto acaba
    en el `href` de un enlace que una persona va a PULSAR. `javascript:` ahí no
    es una URL rota, es ejecución de código elegida por quien edita la campaña.

    `tel:` y `mailto:` se aceptan porque una promoción que dice «llámanos» es
    normal — pero por permiso EXPLÍCITO, no porque el filtro se distraiga. Todo
    lo demás se rechaza sin excepción: no hay lista de esquemas prohibidos que
    envejezca, hay una lista de permitidos que no envejece.

    Vacío se acepta: un bloque puede no tener botón.
    """
    from django.core.exceptions import ValidationError

    if not value:
        return
    text = str(value).strip()
    message = (
        'Usa una ruta del sitio que empiece por «/», una URL http(s), '
        '«tel:» o «mailto:».'
    )
    # SEC-INFRA-01. El navegador lee `/\evil.example` como `//evil.example`, y
    # quita tabuladores y saltos de línea (`/<tab>/evil.example`). Ningún destino
    # legítimo lleva barra invertida ni caracteres de control.
    if '\\' in text or re.search(r'[\x00-\x1f\x7f]', text):
        raise ValidationError(message)
    # `//evil.example` es una URL absoluta de protocolo relativo disfrazada de
    # ruta interna. Empieza por «/» y no es del sitio.
    if text.startswith('/') and not text.startswith('//'):
        return
    if re.match(r'^https?://[^\s]+$', text, re.IGNORECASE):
        return
    if re.match(r'^tel:[+0-9()\s.-]{3,}$', text, re.IGNORECASE):
        return
    if re.match(r'^mailto:[^\s@]+@[^\s@]+\.[^\s@]+$', text, re.IGNORECASE):
        return
    raise ValidationError(message)


class StorefrontCampaignQuerySet(models.QuerySet):
    """
    Dónde vive la regla de visibilidad — en UN solo sitio.

    Que una campaña «esté activa» es una pregunta con cuatro partes y la
    respuesta tiene que ser idéntica en el escaparate público, en la vista
    previa del admin y en cualquier informe futuro. Repetir el filtro en tres
    sitios es garantizar que un día divergen y que el borrador de alguien acaba
    publicado.
    """

    def for_company(self, company):
        """Sin empresa no hay campañas. NUNCA todas."""
        if company is None:
            return self.none()
        return self.filter(company=company)

    def published(self):
        return self.filter(status=StorefrontCampaign.Status.PUBLISHED)

    def within_window(self, now=None):
        """
        Dentro de su ventana temporal.

        Fechas ausentes significan «sin límite por ese lado», que es distinto de
        «siempre visible»: el estado sigue mandando. `ends_at` es exclusivo, así
        que una campaña que termina a las 23:59 deja de verse a las 23:59:00 —
        el instante que el editor escribió es el primero en el que ya no está.
        """
        now = now or timezone.now()
        return self.filter(
            models.Q(starts_at__isnull=True) | models.Q(starts_at__lte=now),
        ).filter(
            models.Q(ends_at__isnull=True) | models.Q(ends_at__gt=now),
        )

    def active(self, company, now=None):
        """
        Lo que el público puede ver, y nada más.

        Es deliberadamente una sola llamada: quien la use no puede olvidarse de
        una de las cuatro condiciones, porque no las escribe.
        """
        return (
            self.for_company(company)
            .published()
            .within_window(now)
            .order_by('slot', '-priority', '-published_at', '-id')
        )


class StorefrontCampaign(models.Model):
    """
    Contenido comercial temporal del escaparate, editable sin desplegar.

    EL DEFECTO QUE CIERRA
    ---------------------
    La preventa del Home vivía compilada: un `<h2>` con un modelo de teléfono
    dentro. Cambiar de campaña exigía tocar código, y no cambiarla dejaba una
    promoción caducada en portada — que es peor, porque nadie despliega para
    borrar algo que ya no existe.

    NO ES UN CMS
    ------------
    No hay HTML, ni Markdown, ni CSS, ni componentes. Hay CAMPOS. Quien edita
    escribe un título y un texto; no elige cómo se pinta. Un editor que acepta
    marcado es un editor que acepta `<script>`, y el contenido lo escribe
    personal del tenant, no el equipo que audita el código.

    LA CADUCIDAD ES EL PUNTO
    ------------------------
    `ends_at` no es una comodidad: es la defensa contra «Preventa iPhone 17» un
    año después. Una campaña que termina desaparece sola.
    """

    class Slot(models.TextChoices):
        """
        DÓNDE, no CÓMO.

        Un slot nombra un sitio de la página, no una clase CSS ni una posición.
        Guardar `"mt-10 rounded-3xl"` aquí convertiría la base de datos en una
        hoja de estilos que nadie revisa.

        Sólo los cuatro que el escaparate consume hoy. Inventar cuarenta slots
        para un futuro imaginado es crear treinta y seis contratos que nadie
        cumple.
        """
        HOME_HERO = 'home_hero', 'Portada — bloque principal'
        HOME_FEATURED = 'home_featured', 'Portada — destacado'
        HOME_PROMO = 'home_promo', 'Portada — promoción'
        HOME_BOTTOM_PROMO = 'home_bottom_promo', 'Portada — promoción inferior'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        PUBLISHED = 'published', 'Publicada'
        ARCHIVED = 'archived', 'Archivada'

    #: NOT NULL a propósito. Una campaña siempre pertenece a una empresa; no
    #: existe la campaña «de la plataforma». Un `company` nulo interpretado como
    #: «todas» es exactamente el default peligroso que M12C prohibió.
    company = models.ForeignKey(
        'Company', on_delete=models.CASCADE, related_name='storefront_campaigns',
    )

    slot = models.CharField(max_length=32, choices=Slot.choices, db_index=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.DRAFT,
        db_index=True,
    )

    # -- contenido ---------------------------------------------------------
    # Los límites no son burocracia: sin ellos, veinte mil caracteres en un
    # título rompen el layout de la portada desde el panel de administración.
    badge = models.CharField(max_length=40, blank=True)
    title = models.CharField(max_length=120)
    subtitle = models.CharField(max_length=200, blank=True)
    #: `MaxLengthValidator` EXPLÍCITO. En un `TextField`, `max_length` sólo lo
    #: usa el widget del formulario: `full_clean()` no lo comprueba. Declararlo
    #: y no validarlo es peor que no declararlo — parece un límite, y quien lee
    #: el modelo cree que el layout está protegido.
    body = models.TextField(
        max_length=600, blank=True,
        validators=[MaxLengthValidator(600)],
    )

    image_url = models.CharField(
        max_length=500, blank=True, validators=[validate_asset_url],
    )

    cta_label = models.CharField(max_length=40, blank=True)
    cta_url = models.CharField(
        max_length=500, blank=True, validators=[validate_cta_url],
    )
    secondary_cta_label = models.CharField(max_length=40, blank=True)
    secondary_cta_url = models.CharField(
        max_length=500, blank=True, validators=[validate_cta_url],
    )

    #: Opcional. Enlazarla evita que el banner diga un precio y la ficha otro.
    #: `PROTECT`: borrar un producto no puede vaciar en silencio la campaña que
    #: lo anuncia.
    product = models.ForeignKey(
        'Product', on_delete=models.PROTECT, null=True, blank=True,
        related_name='storefront_campaigns',
    )

    # -- ventana temporal --------------------------------------------------
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)

    #: Desempate determinista cuando dos campañas publicadas comparten slot.
    #: Sin esto la portada mostraría la fila que la base devolviera primero, que
    #: es una respuesta distinta según el plan de consulta.
    priority = models.IntegerField(default=0)

    published_at = models.DateTimeField(null=True, blank=True)

    #: NULL significa «sembrada por el sistema», no «autor desconocido». Una
    #: campaña que crea una migración no la escribió nadie, y atribuírsela a un
    #: usuario real sería inventar un registro de auditoría. Las acciones de
    #: personas SÍ llevan actor, y además quedan en el log.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='created_storefront_campaigns',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='updated_storefront_campaigns',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StorefrontCampaignQuerySet.as_manager()

    class Meta:
        ordering = ['slot', '-priority', '-published_at', '-id']
        indexes = [
            models.Index(fields=['company', 'slot', 'status']),
            models.Index(fields=['company', 'status', 'starts_at', 'ends_at']),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(status='published', published_at__isnull=False)
                    | ~models.Q(status='published')
                ),
                name='storefront_campaign_published_has_a_timestamp',
            ),
            models.CheckConstraint(
                # Una ventana que termina antes de empezar no se ve nunca, y el
                # editor creería haber programado algo. Es un error, no un
                # estado.
                condition=(
                    models.Q(starts_at__isnull=True)
                    | models.Q(ends_at__isnull=True)
                    | models.Q(ends_at__gt=models.F('starts_at'))
                ),
                name='storefront_campaign_window_is_ordered',
            ),
        ]

    def __str__(self):
        return f'{self.title} [{self.slot}/{self.status}]'

    def clean(self):
        """
        Lo que un validador de campo no puede ver: las relaciones entre campos.

        `save()` no llama a `full_clean()`, así que esto protege al serializador
        y al formulario de admin. La defensa de verdad contra datos cruzados de
        empresa vive además en la constraint y en el servicio.
        """
        from django.core.exceptions import ValidationError

        errors = {}

        if self.product_id and self.company_id:
            # UNA EMPRESA NO PUEDE ANUNCIAR EL PRODUCTO DE OTRA. Sin esto, un
            # admin podría enlazar por id un producto ajeno y el escaparate
            # publicaría su nombre, su imagen y su precio.
            if self.product.company_id != self.company_id:
                errors['product'] = 'El producto no pertenece a esta empresa.'

        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors['ends_at'] = 'El fin debe ser posterior al inicio.'

        if self.cta_url and not self.cta_label:
            errors['cta_label'] = 'Un botón con destino necesita texto.'
        if self.cta_label and not self.cta_url:
            errors['cta_url'] = 'Un botón con texto necesita destino.'

        if errors:
            raise ValidationError(errors)

    def is_active(self, now=None):
        """La misma pregunta que `QuerySet.active`, para una fila ya cargada."""
        if self.status != self.Status.PUBLISHED:
            return False
        now = now or timezone.now()
        if self.starts_at and self.starts_at > now:
            return False
        if self.ends_at and self.ends_at <= now:
            return False
        return True


class StorefrontPageSettings(models.Model):
    """
    Contenido ESTABLE del escaparate: lo que no caduca pero cambia por empresa.

    TRES SITIOS, TRES VIDAS DISTINTAS
    ---------------------------------
        CompanySettings          identidad y políticas — quién eres
        StorefrontPageSettings   contenido permanente  — qué ofreces
        StorefrontCampaign       contenido temporal    — qué anuncias hoy

    Meterlo todo en `CompanySettings` habría mezclado el RUC con un titular de
    portada: dos cosas que cambian con frecuencias distintas, las edita gente
    distinta y fallan de formas distintas.

    TODO VACÍO POR DEFECTO
    ----------------------
    Un campo en blanco significa «usa el texto genérico de la plataforma», no
    «usa el del piloto». El copy aprobado del manual de Black Dog vive en la
    fila de Black Dog, escrito por una migración — igual que su identidad
    comercial desde la Fase 3. Una empresa nueva no hereda el titular de otra.

    SIN MARCADO
    -----------
    Texto plano. Los saltos de línea del titular son saltos de línea, no `<br>`:
    el componente los interpreta. Aceptar HTML aquí sería aceptar `<script>`
    escrito desde un panel de administración.
    """

    company = models.OneToOneField(
        'Company', on_delete=models.CASCADE, related_name='storefront_page',
    )

    #: La línea pequeña sobre el titular. Vacía cae a empresa · ciudad, que el
    #: tenant ya tiene configuradas y no hay que volver a escribir.
    hero_eyebrow = models.CharField(max_length=80, blank=True)
    #: Los saltos de línea se respetan: son composición del titular, y quien
    #: escribe «Tu Apple, / con respaldo / especializado» está decidiendo el
    #: ritmo de lectura, no insertando marcado.
    hero_title = models.CharField(max_length=160, blank=True)
    hero_subtitle = models.TextField(
        max_length=400, blank=True,
        validators=[MaxLengthValidator(400)],
    )

    #: DC2 — how the shop names its two lines of devices in a category's tabs.
    #: Empty: the platform's «Nuevos» / «Seminuevos».
    new_line_label = models.CharField(max_length=40, blank=True, default='', db_default='')
    used_line_label = models.CharField(max_length=40, blank=True, default='', db_default='')

    hero_primary_cta_label = models.CharField(max_length=40, blank=True)
    hero_primary_cta_url = models.CharField(
        max_length=500, blank=True, validators=[validate_cta_url],
    )
    hero_secondary_cta_label = models.CharField(max_length=40, blank=True)
    hero_secondary_cta_url = models.CharField(
        max_length=500, blank=True, validators=[validate_cta_url],
    )

    #: CÓMO SE VE EL HERO, decidido por la tienda y no por la plataforma.
    #:
    #: `dark` es la losa oscura con el isotipo, lo que todas las tiendas tenían.
    #: `light` es un hero claro pensado para llevar una imagen al lado del
    #: texto. Es contenido del tenant: el piloto quiere el claro, y otra tienda
    #: puede preferir el oscuro sin que nadie toque el código.
    class HeroVariant(models.TextChoices):
        DARK = 'dark', 'Oscuro'
        LIGHT = 'light', 'Claro'

    hero_variant = models.CharField(
        max_length=8, choices=HeroVariant.choices, default=HeroVariant.DARK,
    )
    #: La imagen del hero. Vacía es válido: el hero se compone sin ella. Un PNG
    #: con transparencia se muestra sin fondo sobre el color del hero.
    hero_image_url = models.CharField(
        max_length=500, blank=True, default='', validators=[validate_asset_url],
    )

    #: Imagen editorial opcional del bloque de servicio técnico en la portada.
    #: Es contenido del tenant: una tienda puede mostrar su banco de trabajo,
    #: una reparación o un recorte de producto; otra puede dejarla vacía.
    services_image_url = models.CharField(
        max_length=500, blank=True, default='', validators=[validate_asset_url],
    )
    #: Imagen opcional de la tienda/local para el bloque «Cerca de ti».
    #: No se deriva de mapas ni de terceros: la empresa sube la que tiene
    #: autorización para publicar.
    location_image_url = models.CharField(
        max_length=500, blank=True, default='', validators=[validate_asset_url],
    )

    # --- M12F.1 — la página de servicios ----------------------------------
    #
    # Se amplía ESTE modelo en vez de crear un segundo singleton: sigue siendo
    # «el contenido estable del escaparate de una empresa», y una tabla más con
    # una fila por tenant sólo añadiría fontanería. Lo que sí tiene vida propia
    # —servicios, preguntas, métricas— son entidades con sus filas.
    services_hero_title = models.CharField(max_length=160, blank=True)
    services_hero_subtitle = models.TextField(
        max_length=400, blank=True, validators=[MaxLengthValidator(400)],
    )

    #: LA NOTA DE GARANTÍA DEL SERVICIO TÉCNICO.
    #:
    #: Existe porque la página afirmaba «todos nuestros servicios incluyen 6
    #: meses de garantía» y eso contradice al manual del propio piloto, que dice
    #: que la cobertura de servicios técnicos DEPENDE del producto o reparación.
    #: Los seis meses son de los equipos seminuevos; alguien los trasladó a las
    #: reparaciones.
    #:
    #: Vacío no pinta nada. Una garantía que nadie ha escrito no se inventa.
    services_warranty_note = models.TextField(
        max_length=600, blank=True, validators=[MaxLengthValidator(600)],
    )

    #: P2 · F5a — EL DISEÑO DE LA TIENDA PÚBLICA, por empresa.
    #:
    #: `v3` es el diseño de todas las tiendas y el valor por defecto. `v4`
    #: (Manual V4, vista previa en `/v4`) lo elige el propietario desde el panel
    #: cuando adopte formalmente el manual: entonces la portada y la ficha de
    #: modelo llevan a `/v4` y la V4 se indexa. Carrito, pago, cuenta y panel
    #: siguen en V3. Volver atrás es elegir `v3` en el mismo panel.
    #:
    #: `db_default` porque 0172 corre mientras la versión anterior sigue
    #: sirviendo, y sus INSERT no nombran esta columna.
    class StorefrontDesign(models.TextChoices):
        V3 = 'v3', 'V3 (actual)'
        V4 = 'v4', 'V4 (vista previa)'

    storefront_design = models.CharField(
        max_length=2, choices=StorefrontDesign.choices,
        default=StorefrontDesign.V3, db_default=StorefrontDesign.V3,
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='updated_storefront_pages',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'configuración de portada'
        verbose_name_plural = 'configuraciones de portada'

    def __str__(self):
        return f'Portada de {self.company.name}'

    # The two hero buttons go in pairs: text without destination (or the reverse) is refused. This rule used to sit
    # in StorefrontImage.clean(), a model without these fields, so it never ran (P2 plan audit, 2026-11-16).
    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        for label_field, url_field, name in (
            ('hero_primary_cta_label', 'hero_primary_cta_url', 'principal'),
            ('hero_secondary_cta_label', 'hero_secondary_cta_url', 'secundario'),
        ):
            label = (getattr(self, label_field) or '').strip()
            url = (getattr(self, url_field) or '').strip()
            if url and not label:
                errors[label_field] = f'El botón {name} necesita texto.'
            if label and not url:
                errors[url_field] = f'El botón {name} necesita destino.'
        if errors:
            raise ValidationError(errors)


class StorefrontImage(models.Model):
    """
    Una imagen que la tienda subió desde su panel para mostrarla al público.

    ES PÚBLICA POR NATURALEZA: va en la portada. Por eso no es una evidencia —
    que es privada y se sirve tras comprobar permiso— aunque use el mismo
    almacenamiento. Lo que se guarda aquí es dónde está el objeto y de quién es;
    los campos de la tienda (hero, categoría, campaña) guardan su dirección.

    `public_id` es lo que aparece en la URL. Es aleatorio, no secuencial: no
    hay nada que proteger tras él, pero un contador dejaría enumerar cuántas
    imágenes ha subido cada tienda.
    """

    company = models.ForeignKey(
        'Company', on_delete=models.CASCADE, related_name='storefront_images',
    )
    # CATALOG-REFERENCE-01 · PR C (D-C-1) — DE DÓNDE SALE la imagen. Es del archivo, no del hueco donde se
    # coloca: vale igual para la galería de una variante, la de un acabado o una portada. Por prioridad del
    # propietario: foto propia > material autorizado por proveedor o distribuidor > banco con licencia
    # comercial > recurso demostrativo (identificado como tal en la tienda). `unknown` = subida antes de PR C o
    # por un hueco que no la pide; nunca lo elige quien sube una imagen de acabado.
    SOURCE_OWN_PHOTO = 'own_photo'
    SOURCE_SUPPLIER_AUTHORIZED = 'supplier_authorized'
    SOURCE_LICENSED_STOCK = 'licensed_stock'
    SOURCE_DEMO = 'demo'
    SOURCE_UNKNOWN = 'unknown'
    SOURCE_KIND_CHOICES = [
        (SOURCE_OWN_PHOTO, 'Foto propia'),
        (SOURCE_SUPPLIER_AUTHORIZED, 'Material autorizado por proveedor o distribuidor'),
        (SOURCE_LICENSED_STOCK, 'Banco de imágenes con licencia comercial'),
        (SOURCE_DEMO, 'Recurso demostrativo'),
        (SOURCE_UNKNOWN, 'Sin registrar'),
    ]

    public_id = models.CharField(max_length=32, unique=True, editable=False)
    storage_key = models.CharField(max_length=255, unique=True, editable=False)
    mime_type = models.CharField(max_length=32)
    byte_size = models.PositiveIntegerField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    has_alpha = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='uploaded_storefront_images',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    source_kind = models.CharField(
        max_length=24, choices=SOURCE_KIND_CHOICES, default=SOURCE_UNKNOWN, db_default=SOURCE_UNKNOWN,
    )
    #: Where the picture was obtained (a supplier's page, a stock bank's item). Shown to the public only as the source
    #: link of a CC BY / CC BY-SA credit, once the licence is verified (R25, `image_credits`). Not a slot:
    #: the reference sweep skips this model's own fields (`storefront_media.reference_fields`).
    source_url = models.CharField(max_length=500, blank=True, default='', db_default='')
    #: The licence or authorisation, in words. Empty only for an own photo (or an `unknown` upload).
    license = models.CharField(max_length=255, blank=True, default='', db_default='')
    attribution = models.CharField(max_length=255, blank=True, default='', db_default='')
    #: Who checked the licence, and when. Both empty = not verified.
    license_verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    license_verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'imagen de la tienda'
        verbose_name_plural = 'imágenes de la tienda'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.company.slug}:{self.public_id}'

    @property
    def url(self) -> str:
        """
        Ruta del propio sitio: no cambia si la tienda cambia de dominio.

        SIN barra final. El frontend quita la barra final de toda URL con una
        redirección, así que con ella cada imagen costaba dos peticiones. Quien
        reenvía a Django (Caddy, o el proxy de Next) la añade.
        """
        return f'/api/storefront/images/{self.public_id}'


class StorefrontContentQuerySet(models.QuerySet):
    """
    La misma regla de visibilidad que las campañas, para el contenido de lista.

    Menos condiciones —esto no caduca— pero la parte que importa es idéntica:
    sin empresa no hay filas, NUNCA todas.
    """

    def for_company(self, company):
        if company is None:
            return self.none()
        return self.filter(company=company)

    def published(self, company):
        return self.for_company(company).filter(is_active=True).order_by('sort_order', 'id')


class StorefrontServiceOffering(models.Model):
    """
    Un servicio que este taller ofrece. Dato del tenant, no del código.

    POR QUÉ ES UNA ENTIDAD Y NO TEXTO
    ---------------------------------
    La lista vivía DOS veces compilada: una en `/services` y otra, distinta y
    más corta, en el pie. Dos listas de lo mismo divergen — ya divergían — y
    quien las lee no sabe cuál es la buena. Una entidad da una sola fuente.

    Y hace falta poder activar, desactivar y reordenar sin desplegar: un taller
    que deja de cambiar tapas traseras no debería necesitar un despliegue para
    dejar de anunciarlo.

    EL TIEMPO ES UNA ESTIMACIÓN, Y SE LLAMA ASÍ
    -------------------------------------------
    El manual dice que «el tiempo y costo pueden variar según equipo, falla y
    disponibilidad de repuestos». Un «2–3 horas» presentado como dato es una
    promesa; presentado como estimación es información. El campo se llama
    `estimated_time_text` por eso, y la interfaz lo etiqueta.
    """

    company = models.ForeignKey(
        'Company', on_delete=models.CASCADE, related_name='storefront_services',
    )
    title = models.CharField(max_length=80)
    description = models.TextField(max_length=400, blank=True,
                                   validators=[MaxLengthValidator(400)])
    #: Texto libre corto: «iPhone · iPad». No es una relación con el catálogo
    #: porque nombra familias de equipo, no productos que el taller venda.
    devices_text = models.CharField(max_length=120, blank=True)
    #: ESTIMACIÓN. Nunca un compromiso. Vacío se acepta y no se pinta.
    estimated_time_text = models.CharField(max_length=40, blank=True)
    #: Una etiqueta corta al lado del título. Vacía no se pinta.
    highlight = models.CharField(max_length=40, blank=True)

    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='updated_storefront_services',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StorefrontContentQuerySet.as_manager()

    class Meta:
        ordering = ['sort_order', 'id']
        indexes = [models.Index(fields=['company', 'is_active', 'sort_order'])]

    def __str__(self):
        return f'{self.title} ({self.company_id})'


class StorefrontFaq(models.Model):
    """
    Una pregunta frecuente de este taller.

    Las FAQ cambian con el negocio y son EXACTAMENTE donde se colaron las
    afirmaciones que M12F.1 tuvo que retirar: la que decía que todos los
    servicios llevan seis meses de garantía vivía aquí, compilada, contradiciendo
    la política que el propio tenant tiene configurada.

    Como dato, quien la escribe es quien responde por ella.
    """

    company = models.ForeignKey(
        'Company', on_delete=models.CASCADE, related_name='storefront_faqs',
    )
    question = models.CharField(max_length=200)
    answer = models.TextField(max_length=1200, validators=[MaxLengthValidator(1200)])

    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='updated_storefront_faqs',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StorefrontContentQuerySet.as_manager()

    class Meta:
        ordering = ['sort_order', 'id']
        indexes = [models.Index(fields=['company', 'is_active', 'sort_order'])]

    def __str__(self):
        return self.question[:60]


class StorefrontTrustMetric(models.Model):
    """
    Una cifra que el taller publica sobre sí mismo.

    NACE VACÍO Y ASÍ SE QUEDA HASTA QUE ALGUIEN RESPONDA POR ELLA. Ninguna
    migración siembra métricas: la anterior versión de la página anunciaba
    «5.000+ dispositivos reparados» sin ninguna fuente dentro del proyecto, y
    trasladar esa cifra a la base de datos sería darle una credibilidad que no
    tiene por haber cambiado de sitio.

    Un tenant sin métricas no muestra el bloque. Un bloque vacío es peor que
    ninguno, y una cifra inventada es peor que las dos cosas.
    """

    company = models.ForeignKey(
        'Company', on_delete=models.CASCADE, related_name='storefront_metrics',
    )
    #: Lo grande: «+1.200», «24 h», «Nasan».
    value = models.CharField(max_length=24)
    #: Lo pequeño: qué significa.
    label = models.CharField(max_length=60)

    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='updated_storefront_metrics',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StorefrontContentQuerySet.as_manager()

    class Meta:
        ordering = ['sort_order', 'id']
        indexes = [models.Index(fields=['company', 'is_active', 'sort_order'])]

    def __str__(self):
        return f'{self.value} {self.label}'


# ---------------------------------------------------------------------------
# C2.2A.1 — comprobantes de pago electrónicos (CPE)
#
# ESTO NO ES `SalesNote` Y NO PUEDE SERLO.
#
# `SalesNote` es un documento INTERNO: se numera con `InternalSequence`, lleva
# impreso que no vale como comprobante SUNAT, y su correlativo no tiene efecto
# tributario. Un comprobante electrónico es lo contrario en las tres cosas.
#
# Reutilizar `SalesNote` habría dado validez fiscal a un papel que no la tiene, y
# reutilizar `InternalSequence` habría mezclado en un mismo contador números que
# se pueden regalar con números que la ley obliga a conservar. Son dominios
# distintos y se mantienen distintos.
# ---------------------------------------------------------------------------

def validate_fiscal_series(value: str) -> None:
    """
    Cuatro caracteres, el primero la letra que corresponda al documento.

    Anexo N.º 1 campo 8 para la factura, Anexo N.º 2 para la boleta, y
    reconfirmado por el Anexo N.º 6 vigente desde el 1.8.2026: «se espera que el
    primer carácter sea la constante F, B, C, L o G según corresponda, seguido
    por tres caracteres alfanuméricos».
    """
    from django.core.exceptions import ValidationError

    if not re.fullmatch(r'[A-Z0-9]{4}', value or ''):
        raise ValidationError(
            'La serie fiscal debe tener exactamente 4 caracteres alfanuméricos '
            'en mayúscula.'
        )


class FiscalEnvironment(models.TextChoices):
    """
    Contra qué SUNAT se trabaja.

    PRODUCCIÓN NO ES UNA OPCIÓN QUE SE ELIJA DESDE UNA PETICIÓN. Vive aquí como
    valor posible porque el modelo tiene que poder representar un documento
    emitido en producción el día que exista; habilitarla es una decisión de
    configuración del servidor y de otra fase.
    """

    BETA = 'beta', 'Pruebas (SUNAT beta)'
    PRODUCTION = 'production', 'Producción'


class FiscalDocumentType(models.TextChoices):
    """Catálogo N.º 01 de SUNAT, con lo que este dominio sabe emitir."""

    INVOICE = '01', 'Factura electrónica'
    RECEIPT = '03', 'Boleta de venta electrónica'
    CREDIT_NOTE = '07', 'Nota de crédito electrónica'
    DEBIT_NOTE = '08', 'Nota de débito electrónica'


#: Los tipos ORIGINALES (comprobantes de venta). Una nota (07/08) NO es original:
#: modifica a uno de éstos y no ocupa su lugar en la venta.
FISCAL_ORIGINAL_TYPES = (FiscalDocumentType.INVOICE, FiscalDocumentType.RECEIPT)

#: Las notas del Catálogo N.º 01.
FISCAL_NOTE_TYPES = (FiscalDocumentType.CREDIT_NOTE, FiscalDocumentType.DEBIT_NOTE)


class FiscalSeries(models.Model):
    """
    La serie fiscal de una empresa. Una autoridad de numeración SEPARADA.

    POR QUÉ NO `InternalSequence`
    -----------------------------
    Aquel módulo declara en su propia documentación que pertenece a documentos
    internos, y esa afirmación es lo que permite que una nota de venta se pueda
    anular sin consecuencias. Un correlativo fiscal asignado entra en el
    historial: no se recicla ni aunque el documento acabe rechazado.

    Mezclarlos en un contador significaría que un hueco en la numeración fiscal
    podría venir de un documento interno, y ante SUNAT un hueco hay que poder
    explicarlo.

    EL CONTADOR ES UN NÚMERO. Como en `InternalSequence`, y por el mismo motivo:
    recuperar «el siguiente» parseando una cadena formateada hace que cambiar el
    formato cambie el significado del dato.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='fiscal_series',
    )
    #: Nulo cuando la serie es de la empresa. Con valor, la sucursal la tiene
    #: propia — SUNAT admite series distintas por establecimiento.
    branch = models.ForeignKey(
        Branch, null=True, blank=True, on_delete=models.PROTECT,
        related_name='fiscal_series',
    )
    document_type = models.CharField(
        max_length=2, choices=FiscalDocumentType.choices, db_index=True,
    )
    series = models.CharField(max_length=4, validators=[validate_fiscal_series])

    #: MONOTÓNICO Y NUNCA RECICLADO. Un número entregado está gastado, aunque el
    #: documento que iba a identificar no llegase a existir. Los huecos salen
    #: más baratos que dos documentos que alguna vez compartieron identificador.
    next_number = models.PositiveBigIntegerField(default=1)

    environment = models.CharField(
        max_length=16, choices=FiscalEnvironment.choices,
        default=FiscalEnvironment.BETA,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Serie fiscal'
        verbose_name_plural = 'Series fiscales'
        constraints = [
            # La serie es única DENTRO DE LA EMPRESA Y DEL ENTORNO. No global:
            # dos empresas pueden usar F001 legítimamente, y una misma empresa
            # puede tener la F001 de pruebas y la de producción sin que sean la
            # misma fila.
            models.UniqueConstraint(
                fields=['company', 'document_type', 'series', 'environment'],
                name='fiscal_series_unique_per_company_env',
            ),
        ]
        indexes = [models.Index(fields=['company', 'document_type', 'is_active'])]

    def __str__(self) -> str:
        return f'{self.series} ({self.get_document_type_display()})'

    def clean(self):
        """La letra inicial depende del tipo de documento, y no es negociable."""
        super().clean()
        expected = {FiscalDocumentType.INVOICE: 'F', FiscalDocumentType.RECEIPT: 'B'}
        letter = expected.get(self.document_type)
        if letter and self.series and not self.series.startswith(letter):
            from django.core.exceptions import ValidationError

            raise ValidationError({
                'series': f'Una serie de tipo {self.document_type} debe empezar '
                          f'por «{letter}».',
            })


class FiscalDocumentStatus(models.TextChoices):
    """
    El recorrido de un comprobante.

    LA DISTINCIÓN QUE GOBIERNA TODO: un fallo de transporte NO es un rechazo.
    `SUBMISSION_ERROR` existe precisamente para no confundirlos. De un rechazo se
    sale corrigiendo y emitiendo otro documento; de un error de transporte se
    sale reintentando EL MISMO, con su misma serie y su mismo correlativo.

    Tratar un timeout como rechazo llevaría a emitir un segundo comprobante por
    una venta que quizá SUNAT ya registró.
    """

    PENDING = 'pending', 'Pendiente de generar'
    GENERATED = 'generated', 'XML generado'
    SIGNED = 'signed', 'Firmado'
    SUBMITTED = 'submitted', 'Enviado'
    ACCEPTED = 'accepted', 'Aceptado por SUNAT'
    ACCEPTED_WITH_OBSERVATION = 'accepted_observed', 'Aceptado con observaciones'
    REJECTED = 'rejected', 'Rechazado por SUNAT'
    #: El envío no llegó a SUNAT (conexión rechazada, excepción 0100-1999 de
    #: SUNAT): «no informado». Se reintenta EL MISMO documento.
    SUBMISSION_ERROR = 'submission_error', 'Error de envío'
    #: G5 (docs/sunat-estado-2026-11.md). Se transmitió y no hay veredicto
    #: utilizable: timeout de lectura, corte, 5xx, respuesta ilegible, fallo del
    #: adaptador a mitad de envío, intento abandonado o un CDR que no respondía
    #: por este documento. SUNAT pudo registrarlo: NO se reenvía, se reconcilia
    #: por su CDR (`getStatusCdr`).
    SUBMISSION_UNKNOWN = 'submission_unknown', 'Envío con resultado incierto'


class FiscalGrantMethod(models.TextChoices):
    """
    CÓMO se otorgó el comprobante al adquirente (artículo 15, OTORGAMIENTO).

    «Otorgar» no es «emitir»: es entregarlo o ponerlo a disposición del adquirente,
    por medios electrónicos o como representación impresa. La distinción es
    load-bearing, no académica — el artículo 14 sólo admite dar de baja la
    numeración de documentos **NO OTORGADOS**.

    Los canales se nombran de forma genérica a propósito: no se codifica esta
    tienda ni este flujo, para que la integración futura (checkout y punto de
    venta) tenga dónde encajar sin volver a tocar el modelo.
    """

    ECOMMERCE_PORTAL = 'ecommerce_portal', 'Puesto a disposición en el portal'
    EMAIL = 'email', 'Enviado por correo electrónico'
    POS_PRINT = 'pos_print', 'Impreso y entregado en mostrador'
    POS_ELECTRONIC = 'pos_electronic', 'Entregado electrónicamente en mostrador'
    MANUAL = 'manual', 'Registrado manualmente por un operador'
    API = 'api', 'Entregado por una integración'


class FiscalDocument(models.Model):
    """
    Un comprobante de pago electrónico. INMUTABLE una vez numerado.

    QUÉ SE CONGELA Y POR QUÉ
    ------------------------
    Todo lo que el documento afirma. El nombre del emisor, su RUC, el del
    adquirente, los importes y la tasa. No se leen de `Company` ni de `Order` al
    reimprimir, porque un comprobante emitido hace dos años tiene que seguir
    diciendo lo que dijo aunque la empresa se haya cambiado el nombre.

    Es la misma disciplina que C2.1 impuso al desglose, aplicada al documento
    entero.

    EL DINERO VIENE DE C2.1, NO SE RECALCULA
    ----------------------------------------
    `taxable_amount`, `tax_amount` y `total` se copian del snapshot que la venta
    congeló. Aquí no se vuelve a dividir entre 1,18: esa cuenta se hizo una vez,
    en el momento de la venta, con la tasa de ese momento.

    RELACIÓN CON `Order`: FK, NO OneToOne
    -------------------------------------
    Una venta tendrá con el tiempo más de un documento fiscal: la factura y, más
    adelante, sus notas de crédito o débito. Un `OneToOneField` haría imposible
    ese futuro sin una migración de esquema. La unicidad que sí hace falta —un
    solo comprobante ORIGINAL vigente por venta— se expresa con una restricción
    condicional, que es más precisa y no cierra la puerta.
    """

    order = models.ForeignKey(
        Order, on_delete=models.PROTECT, related_name='fiscal_documents',
    )
    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='fiscal_documents',
    )
    series_ref = models.ForeignKey(
        FiscalSeries, on_delete=models.PROTECT, related_name='documents',
    )

    document_type = models.CharField(max_length=2, choices=FiscalDocumentType.choices)
    series = models.CharField(max_length=4)
    number = models.PositiveBigIntegerField()
    issued_at = models.DateTimeField()
    environment = models.CharField(max_length=16, choices=FiscalEnvironment.choices)

    # --- NOTA (07/08): su relación con el comprobante que modifica (ERP-FISCAL-5A) ---
    #
    # Una nota apunta al comprobante ORIGINAL. El original es INMUTABLE: emitir una
    # nota no lo toca; la nota es un documento nuevo que expresa la modificación.
    # `PROTECT` para que no se pueda borrar un original que una nota referencia.
    original_document = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.PROTECT,
        related_name='notes',
    )
    #: Catálogo N.º 09 (NC) o N.º 10 (ND). El motivo de la nota.
    note_reason_code = models.CharField(max_length=2, blank=True)
    note_reason_description = models.CharField(max_length=250, blank=True)
    #: Clave de idempotencia del INTENTO de corrección. Una venta admite VARIAS
    #: notas legítimas, así que la idempotencia es por (original, clave), no por
    #: original: dos peticiones con la misma clave dan UNA nota; sin clave, cada
    #: petición crea una. Vacía en los comprobantes originales.
    note_request_key = models.CharField(max_length=64, blank=True)

    # --- emisor, congelado ---
    issuer_tax_id = models.CharField(max_length=15)
    issuer_legal_name = models.CharField(max_length=255)
    issuer_trade_name = models.CharField(max_length=255, blank=True)
    issuer_address = models.CharField(max_length=255, blank=True)

    # --- adquirente, congelado ---
    customer_doc_type = models.CharField(max_length=2)
    customer_doc_number = models.CharField(max_length=20)
    customer_legal_name = models.CharField(max_length=255)

    # --- dinero, copiado del snapshot de C2.1 ---
    currency = models.CharField(max_length=3, default='PEN')
    taxable_amount = models.DecimalField(max_digits=12, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    tax_rate = models.DecimalField(max_digits=6, decimal_places=4)

    status = models.CharField(
        max_length=24, choices=FiscalDocumentStatus.choices,
        default=FiscalDocumentStatus.PENDING, db_index=True,
    )

    # --- artefactos ---
    #
    # El XML se guarda ENTERO porque es el documento: sin él no se puede
    # reimprimir ni demostrar qué se declaró. El CDR también, porque es la
    # prueba de la aceptación. Ambos son texto de unos pocos kilobytes.
    #
    # Los hashes existen para correlacionar y para detectar alteración sin tener
    # que comparar cuerpos.
    signed_xml = models.TextField(blank=True)
    signed_xml_sha256 = models.CharField(max_length=64, blank=True)
    #: El «Valor Resumen» que exige el QR. Se lee del XML firmado, no se calcula.
    digest_value = models.CharField(max_length=128, blank=True)
    cdr_xml = models.TextField(blank=True)
    cdr_sha256 = models.CharField(max_length=64, blank=True)
    #: FISCAL-PROD-02 (H-02). La evidencia de SUNAT, BYTE A BYTE: el CDR tal cual
    #: llegó (`cdr_sha256` es su hash) y el ZIP que lo traía. `cdr_xml` queda como
    #: lectura; un CDR que no es UTF-8 no se reproduce desde el texto. Nulos en las
    #: filas anteriores a estas columnas: su texto y su hash no se reescriben.
    cdr_raw = models.BinaryField(null=True, blank=True, editable=False)
    cdr_zip = models.BinaryField(null=True, blank=True, editable=False)
    cdr_zip_sha256 = models.CharField(max_length=64, blank=True, default='', db_default='')

    # --- logotipo del emisor, congelado ---
    #: Copia propia de la imagen con la que se emitió (ver `fiscal_logo`). Vacía
    #: si la tienda no tenía logotipo: el papel sale sin él, como salió.
    logo_storage_key = models.CharField(max_length=255, blank=True, editable=False)
    logo_sha256 = models.CharField(max_length=64, blank=True, editable=False)

    sunat_response_code = models.CharField(max_length=8, blank=True)
    sunat_response_message = models.CharField(max_length=500, blank=True)

    # -- Recepción de la CDR aceptada (ERP-FISCAL-5B) --------------------------
    #
    #: CUÁNDO se recibió la CDR con estado ACEPTADA. Es la AUTORIDAD DEL PLAZO de
    #: la Comunicación de Baja: el artículo 14.1.b (RS 097-2012, sustituido en
    #: bloque por la RS 114-2019, vigente desde el 1.7.2019) manda enviarla «a más
    #: tardar hasta el sétimo día calendario contado a partir del día calendario
    #: siguiente de haber recibido la respectiva CDR con estado de aceptada» — NO
    #: desde la fecha de emisión. (Otros regímenes SÍ cuentan desde la emisión;
    #: confundirlos daría un plazo equivocado.)
    #:
    #: SE ESCRIBE UNA SOLA VEZ. Lo estampan los DOS caminos que pueden aceptar un
    #: comprobante —el envío y la reconciliación por `getStatusCdr`— y ninguna
    #: reconciliación posterior lo mueve: sobrescribirlo correría el plazo solo.
    #:
    #: `updated_at` NO sirve para esto: es `auto_now`, significa «última
    #: modificación» y cualquier guardado lo desplaza. La reconciliación, además,
    #: no deja fila de intento, así que sin este campo los comprobantes aceptados
    #: de forma asíncrona no tendrían ninguna fecha fiable.
    #:
    #: NULL en un comprobante aceptado antes de existir este campo: NO se inventa
    #: una fecha. Sin fecha demostrable, la baja FALLA CERRADO y exige revisión.
    cdr_accepted_at = models.DateTimeField(null=True, blank=True)

    # -- Otorgamiento al adquirente (ERP-FISCAL-5B) ----------------------------
    #
    #: CUÁNDO se otorgó el comprobante: entregado o puesto a disposición del
    #: adquirente (artículo 15, OTORGAMIENTO). Es un hecho DISTINTO de «emitido» y
    #: de «CDR aceptada», y es condición de la baja: el encabezado del artículo 14
    #: sólo permite dar de baja la numeración de los documentos **NO OTORGADOS**.
    #:
    #: NULL significa DESCONOCIDO, nunca «no otorgado». Un comprobante sin
    #: evidencia de otorgamiento NO se puede dar de baja: se falla cerrado. Tratar
    #: la ausencia como prueba permitiría anular la numeración de un comprobante
    #: que el cliente ya tiene en la mano — y el mostrador imprime y entrega sin
    #: que hoy quede rastro, así que la ausencia es justamente lo ambiguo.
    granted_at = models.DateTimeField(null=True, blank=True)
    granted_method = models.CharField(
        max_length=20, blank=True, choices=FiscalGrantMethod.choices)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fiscal_documents_granted',
    )
    #: Evidencia del otorgamiento, SIN secretos: el canal, el destino enmascarado,
    #: el identificador de la entrega. Nunca una credencial ni el XML entero.
    granted_evidence = models.JSONField(default=dict, blank=True)

    # -- Atestación de NO otorgamiento (ERP-FISCAL-5B) -------------------------
    #
    #: CUÁNDO alguien declaró, y se registró, que este comprobante NO se otorgó.
    #:
    #: Hace falta porque la AUSENCIA de evidencia no prueba nada: `granted_at` nulo
    #: significa DESCONOCIDO, y el artículo 14 exige que el documento no haya sido
    #: otorgado. Sin un hecho POSITIVO que lo afirme, ninguna baja sería elegible
    #: nunca —y aceptar un «no otorgado» en el cuerpo de una petición dejaría que el
    #: cliente autorizara su propia baja—. Así que la negativa también se REGISTRA:
    #: con su autor, su momento y su motivo, por una acción administrativa auditada.
    #:
    #: Es una declaración de una persona, no una deducción del sistema: quien la
    #: firma responde por ella, y queda en la bitácora para poder responder «quién
    #: dijo que no se entregó, cuándo y por qué».
    not_granted_at = models.DateTimeField(null=True, blank=True)
    not_granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fiscal_documents_attested_not_granted',
    )
    #: Por qué no se otorgó. Obligatorio cuando hay atestación: una baja sin motivo
    #: registrado no se puede auditar después.
    not_granted_reason = models.CharField(max_length=200, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Comprobante electrónico'
        verbose_name_plural = 'Comprobantes electrónicos'
        constraints = [
            # Un correlativo es único dentro de su serie. Es LA restricción del
            # dominio: dos documentos con el mismo identificador fiscal serían
            # indistinguibles ante SUNAT.
            models.UniqueConstraint(
                fields=['company', 'document_type', 'series', 'number', 'environment'],
                name='fiscal_document_unique_number',
            ),
            # Un solo comprobante ORIGINAL por venta que no esté rechazado. Un
            # rechazo sí permite volver a emitir: el documento rechazado no tiene
            # validez tributaria, así que no ocupa el sitio. Las NOTAS (07/08)
            # quedan FUERA de esta restricción: una venta admite varias notas
            # además de su comprobante original (ERP-FISCAL-5A).
            models.UniqueConstraint(
                fields=['order'],
                condition=(~models.Q(status=FiscalDocumentStatus.REJECTED)
                           & models.Q(document_type__in=['01', '03'])),
                name='fiscal_document_one_live_per_order',
            ),
            # Idempotencia de la nota: dos peticiones con la MISMA clave sobre el
            # MISMO original dan una sola nota. No impide varias notas legítimas
            # (distinta clave, o sin clave) sobre el mismo original.
            #
            # Una nota RECHAZADA libera su hueco de idempotencia, igual que un
            # comprobante rechazado libera el «único vivo por pedido»: reintentar
            # una corrección que SUNAT rechazó, con la misma clave, debe poder
            # emitir una nota nueva. Sin `~REJECTED` aquí, la restricción y el
            # servicio (que ya excluye las rechazadas al buscar la idempotente)
            # discrepaban, y ese reintento chocaba con un IntegrityError sin
            # recuperación (500). (REVIEW ERP-FISCAL-5A.)
            models.UniqueConstraint(
                fields=['original_document', 'note_request_key'],
                condition=(~models.Q(note_request_key='')
                           & ~models.Q(status=FiscalDocumentStatus.REJECTED)),
                name='fiscal_note_idempotent_per_original',
            ),
            # OTORGADO y ATESTIGUADO COMO NO OTORGADO son afirmaciones opuestas, y
            # nada impediría escribir las dos: se prohíbe en la base. Que las dos
            # coexistieran dejaría la elegibilidad de una baja a merced del orden en
            # que se leyeran los campos — y eso decide si se anula la numeración de
            # un comprobante que el cliente ya tiene.
            models.CheckConstraint(
                condition=~(models.Q(granted_at__isnull=False)
                            & models.Q(not_granted_at__isnull=False)),
                name='fiscal_document_grant_is_exclusive',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'issued_at']),
        ]

    def __str__(self) -> str:
        return f'{self.series}-{self.number}'

    @property
    def document_id(self) -> str:
        """`F001-123`, tal como va en el XML y en el nombre del archivo."""
        return f'{self.series}-{self.number}'

    @property
    def is_accepted(self) -> bool:
        """
        ¿Puede decirse que SUNAT lo aceptó?

        Existe para que ninguna pantalla tenga que decidirlo por su cuenta. Una
        interfaz que dedujera «aceptado» de que no hubo error acabaría diciendo
        ACEPTADA sobre un documento que nunca llegó a enviarse.
        """
        return self.status in (
            FiscalDocumentStatus.ACCEPTED,
            FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION,
        )


#: G5. Un CDR real ocupa unos pocos KB; esto deja margen y acota la fila. El mismo
#: tope en el código (`FiscalSubmissionAttempt.MAX_DISCARDED_CDR_BYTES`) y en la base
#: (CHECK `fiscal_attempt_discarded_cdr_bounded`).
MAX_DISCARDED_CDR_BYTES = 256 * 1024


class FiscalSubmissionAttempt(models.Model):
    """
    Un intento de envío. HISTORIAL, no «último error».

    Sobrescribir un campo `last_error` pierde justo lo que hace falta cuando algo
    va mal: cuántas veces se intentó, cuándo, y si el error de hoy es el mismo de
    ayer. Cada llamada a SUNAT deja una fila.

    UN REINTENTO NO GENERA UN DOCUMENTO NUEVO. Mismo `FiscalDocument`, misma
    serie, mismo correlativo, mismo XML firmado. Lo único nuevo es esta fila.

    QUÉ NO SE GUARDA: ni la Clave SOL, ni la contraseña del certificado, ni la
    cabecera WS-Security, ni el sobre SOAP. `safe_message` viene saneado.
    """

    document = models.ForeignKey(
        FiscalDocument, on_delete=models.CASCADE, related_name='attempts',
    )
    attempt_number = models.PositiveIntegerField()
    environment = models.CharField(max_length=16, choices=FiscalEnvironment.choices)

    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)

    #: El veredicto ya interpretado por el adaptador.
    result = models.CharField(max_length=32)
    response_code = models.CharField(max_length=8, blank=True)
    safe_message = models.CharField(max_length=500, blank=True)

    #: Huellas para correlacionar sin conservar los cuerpos. La del envío se
    #: calcula sobre el ZIP y NUNCA sobre el sobre SOAP, que lleva la clave.
    request_sha256 = models.CharField(max_length=64, blank=True)
    response_sha256 = models.CharField(max_length=64, blank=True)

    #: H-06/G5. El CDR que SUNAT devolvió y que NO respondía por este documento
    #: (otro identificador, otro emisor, otro tipo, códigos incoherentes). No es su
    #: constancia —por eso no va en el documento—, pero sí la prueba de lo que
    #: llegó, para investigarlo. ACOTADO (`MAX_DISCARDED_CDR_BYTES`, también en la
    #: base) y nunca expuesto por la API: sólo su huella aparece en un mensaje.
    discarded_cdr = models.BinaryField(null=True, blank=True, editable=False)
    discarded_cdr_sha256 = models.CharField(max_length=64, blank=True, default='', db_default='')

    created_at = models.DateTimeField(auto_now_add=True)

    MAX_DISCARDED_CDR_BYTES = MAX_DISCARDED_CDR_BYTES

    class Meta:
        verbose_name = 'Intento de envío fiscal'
        verbose_name_plural = 'Intentos de envío fiscal'
        ordering = ['document', 'attempt_number']
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'attempt_number'],
                name='fiscal_attempt_unique_number',
            ),
            models.CheckConstraint(
                # NULL (no CDR discarded) passes: a CHECK only refuses FALSE.
                condition=LessThanOrEqual(Length('discarded_cdr'), MAX_DISCARDED_CDR_BYTES),
                name='fiscal_attempt_discarded_cdr_bounded',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.document.document_id} · intento {self.attempt_number}'


class FiscalAdministrativeReviewQuerySet(models.QuerySet):
    """Append-only in bulk too: the default manager refuses `update()` and `delete()`."""

    noun = 'Una revisión administrativa'

    def update(self, **kwargs):
        raise ValueError(f'{self.noun} no se modifica: registra otra.')

    def delete(self):
        raise ValueError(f'{self.noun} no se borra.')

    def bulk_create(self, objs, *args, **kwargs):
        # One row at a time through `save` (its checks); and never `update_conflicts`/`ignore_conflicts`, which would
        # rewrite or silently skip a row. The database trigger of 0202 refuses any UPDATE or DELETE as well.
        raise ValueError(f'{self.noun} se registra de una en una, nunca en bloque.')


class FiscalAdministrativeReviewEvidenceQuerySet(FiscalAdministrativeReviewQuerySet):
    noun = 'Una evidencia de revisión administrativa'


class FiscalAdministrativeReview(models.Model):
    """
    SUNAT 1033 — a person (the platform MASTER) recorded that a document SUNAT answered 1033 for («registrado
    previamente con otros datos») was reviewed with the accountant (docs/adr-fiscal-1033-review.md).

    NOT A FISCAL VERDICT. It is not an acceptance nor a rejection: it never changes the document's status, never
    sends, never frees the number, and no rule of issuing, sending or the preflight reads it to decide anything.
    It is shown, nothing else.

    APPEND-ONLY. `save` refuses an update, `delete` refuses, and the default manager refuses bulk writes. A
    correction is a new review that names the one it corrects (`corrects`).
    """

    OUTCOME_OTHER_DOCUMENT = 'other_document'
    OUTCOME_SAME_DOCUMENT = 'same_document'
    OUTCOME_INCONCLUSIVE = 'inconclusive'
    OUTCOME_CHOICES = [
        (OUTCOME_OTHER_DOCUMENT, 'SUNAT tiene otro comprobante con este número'),
        (OUTCOME_SAME_DOCUMENT, 'SUNAT tiene este mismo comprobante'),
        (OUTCOME_INCONCLUSIVE, 'No concluyente'),
    ]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    document = models.ForeignKey(FiscalDocument, on_delete=models.PROTECT, related_name='administrative_reviews')
    #: 1, 2, 3… per document, assigned under the document's lock.
    sequence = models.PositiveIntegerField()
    #: The earlier review of THE SAME document this one corrects, if any.
    corrects = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True,
                                 related_name='corrected_by')
    outcome = models.CharField(max_length=20, choices=OUTCOME_CHOICES)
    accountant_name = models.CharField(max_length=150)
    #: Free text: «CPC 12345», «Matrícula …». Optional.
    accountant_registration = models.CharField(max_length=60, blank=True, default='')
    #: What was seen on SUNAT's portal (consulta de validez), as text.
    portal_result = models.TextField(max_length=2000)
    notes = models.TextField(max_length=2000, blank=True, default='')
    #: The document's status when the review was recorded, copied: the review did not move it.
    document_status = models.CharField(max_length=24)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    #: Copied: deleting the user keeps the authorship readable.
    reviewed_by_name = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    # `_base_manager` stays Django's plain one: deleting a user sets `reviewed_by` NULL through it (SET_NULL).
    objects = FiscalAdministrativeReviewQuerySet.as_manager()

    class Meta:
        verbose_name = 'Revisión administrativa (1033)'
        verbose_name_plural = 'Revisiones administrativas (1033)'
        ordering = ['document', 'sequence']
        constraints = [
            models.UniqueConstraint(fields=['document', 'sequence'], name='fiscal_review_unique_sequence'),
            models.CheckConstraint(
                condition=models.Q(outcome__in=['other_document', 'same_document', 'inconclusive']),
                name='fiscal_review_outcome_valid'),
            models.CheckConstraint(condition=~models.Q(accountant_name='') & ~models.Q(portal_result=''),
                                   name='fiscal_review_accountant_and_portal_required'),
            models.CheckConstraint(condition=models.Q(sequence__gte=1), name='fiscal_review_sequence_positive'),
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError('Una revisión administrativa no se modifica: registra otra.')
        if self.document.company_id != self.company_id:
            raise ValueError('La revisión y su comprobante tienen que ser de la misma empresa.')
        if self.corrects_id is not None and self.corrects.document_id != self.document_id:
            raise ValueError('Una revisión sólo corrige otra del mismo comprobante.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('Una revisión administrativa no se borra.')

    def __str__(self) -> str:
        return f'{self.document.document_id} · revisión {self.sequence}'


class FiscalAdministrativeReviewEvidence(models.Model):
    """
    A file attached to an administrative review (a PDF or a screenshot of SUNAT's portal). LA FILA NO ES EL ARCHIVO:
    the bytes live in the private evidence storage (`evidence_storage`), under a key generated on the server. The
    uploader's file name is not kept. Served only through the API, to the MASTER. Append-only.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    review = models.ForeignKey(FiscalAdministrativeReview, on_delete=models.PROTECT, related_name='evidence')
    storage_key = models.CharField(max_length=300, unique=True)
    mime_type = models.CharField(max_length=40)
    byte_size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = FiscalAdministrativeReviewEvidenceQuerySet.as_manager()

    class Meta:
        verbose_name = 'Evidencia de revisión administrativa'
        verbose_name_plural = 'Evidencias de revisión administrativa'
        ordering = ['review', 'pk']

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError('Una evidencia de revisión administrativa no se modifica.')
        if self.review.company_id != self.company_id:
            raise ValueError('La evidencia y su revisión tienen que ser de la misma empresa.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('Una evidencia de revisión administrativa no se borra.')


class FiscalSummaryStatus(models.TextChoices):
    """
    El recorrido de un Resumen Diario de Boletas (RC).

    ES DISTINTO DEL DE UNA BOLETA (ERP-FISCAL-4 §41). Una boleta se otorga y firma
    localmente y queda válida al entregarse; el resumen es el proceso ASÍNCRONO
    que la informa a SUNAT. Que un resumen esté «en proceso» no cambia el estado
    de la boleta que ya se entregó.

    `SUBMITTED` aquí SÍ tiene un significado concreto: SUNAT devolvió un TICKET y
    el resumen está en su cola de procesamiento. No es «aceptado»: el ticket sólo
    prueba recepción para procesar. Se resuelve con `getStatus(ticket)`.

    Un rechazo de resumen es de TODO el resumen, no de una boleta suelta: SUNAT no
    hace procesamiento parcial de un RC.
    """

    GENERATED = 'generated', 'Generado'
    SIGNED = 'signed', 'Firmado'
    #: SUNAT devolvió un ticket; el proceso asíncrono está en marcha.
    SUBMITTED = 'submitted', 'Enviado (ticket recibido)'
    ACCEPTED = 'accepted', 'Aceptado por SUNAT'
    ACCEPTED_WITH_OBSERVATION = 'accepted_observed', 'Aceptado con observaciones'
    REJECTED = 'rejected', 'Rechazado por SUNAT'
    #: Fallo ANTES de transmitir (no se estableció conexión): SUNAT no lo recibió.
    #: Es SEGURO reintentar el envío.
    SUBMISSION_ERROR = 'submission_error', 'Error de envío (no transmitido)'
    #: Se transmitió la petición pero NO llegó respuesta ni ticket: el resultado
    #: remoto es INCIERTO. Puede existir un ticket que nunca recibimos. NO se
    #: reenvía por el flujo normal: exige revisión manual (RC-TIMEOUT-01, §14/§17).
    SUBMISSION_UNKNOWN = 'submission_unknown', 'Envío con resultado incierto'


class FiscalDailySummary(models.Model):
    """
    Un Resumen Diario de Boletas (RC). La UNIDAD que se envía a SUNAT.

    POR QUÉ ES UN MODELO PROPIO Y NO UN JSON EN OTRO SITIO
    -----------------------------------------------------
    Su identidad (`RC-yyyyMMdd-NNN`), su ticket, su estado y —sobre todo— QUÉ
    boletas informó tienen que poder restringirse, consultarse, bloquearse y ser
    idempotentes. Un `metadata={}` no da restricción única de correlativo, ni
    impide incluir una boleta dos veces, ni bloquea una fila para reservar un
    número bajo concurrencia. Todo eso es esquema, no un diccionario.

    ALCANCE: EMPRESA + AMBIENTE + FECHA DE REFERENCIA
    ------------------------------------------------
    Un RC es un reporte del RUC: SUNAT admite varias series/establecimientos en un
    mismo resumen. Por eso se agrupa por empresa (no por sucursal); el aislamiento
    operativo por sucursal se hace en la capa de permisos, no fragmentando el RC.
    Decisión registrada en el ADR.

    INMUTABLE UNA VEZ FIRMADO. El `signed_xml` es la evidencia: al reconciliar o
    consultar NO se recalculan sus líneas buscando las boletas de hoy.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='fiscal_daily_summaries',
    )

    #: `RC-yyyyMMdd-NNN`, tal cual va en `cbc:ID` y en el nombre del archivo.
    identifier = models.CharField(max_length=32)
    #: El correlativo `NNN`. Único por RUC y día; monótono, no se recicla.
    correlativo = models.PositiveBigIntegerField()
    #: `cbc:ReferenceDate`: la fecha de emisión de las boletas informadas.
    reference_date = models.DateField(db_index=True)
    #: `cbc:IssueDate`: la fecha de GENERACIÓN del resumen. No es la anterior.
    issue_date = models.DateField()
    environment = models.CharField(
        max_length=16, choices=FiscalEnvironment.choices,
    )
    status = models.CharField(
        max_length=24, choices=FiscalSummaryStatus.choices,
        default=FiscalSummaryStatus.GENERATED, db_index=True,
    )

    signed_xml = models.TextField(blank=True)
    signed_xml_sha256 = models.CharField(max_length=64, blank=True)
    #: El ticket que devuelve `sendSummary`. Se PERSISTE antes de consultar: es la
    #: única referencia al proceso remoto y perderlo lo deja irrastreable.
    ticket = models.CharField(max_length=100, blank=True)
    #: Marca de «hay un envío en curso», puesta bajo bloqueo ANTES de la red y
    #: retirada al terminar. Impide que dos envíos simultáneos del mismo resumen
    #: creen dos tickets (§48). Nula cuando no hay envío en curso.
    submitting_since = models.DateTimeField(null=True, blank=True)

    cdr_xml = models.TextField(blank=True)
    cdr_sha256 = models.CharField(max_length=64, blank=True)
    #: FISCAL-PROD-02 (H-02). La evidencia de SUNAT, BYTE A BYTE: el CDR tal cual
    #: llegó (`cdr_sha256` es su hash) y el ZIP que lo traía. `cdr_xml` queda como
    #: lectura; un CDR que no es UTF-8 no se reproduce desde el texto. Nulos en las
    #: filas anteriores a estas columnas: su texto y su hash no se reescriben.
    cdr_raw = models.BinaryField(null=True, blank=True, editable=False)
    cdr_zip = models.BinaryField(null=True, blank=True, editable=False)
    cdr_zip_sha256 = models.CharField(max_length=64, blank=True, default='', db_default='')
    sunat_response_code = models.CharField(max_length=8, blank=True)
    sunat_response_message = models.CharField(max_length=500, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Resumen diario de boletas'
        verbose_name_plural = 'Resúmenes diarios de boletas'
        constraints = [
            # El correlativo es único por RUC, ambiente y día de GENERACIÓN
            # (RC-ID-01: el id/nombre llevan la fecha de generación —reglas
            # 2346/2220—, así que dos resúmenes generados el mismo día no pueden
            # compartir correlativo aunque informen fechas de emisión distintas).
            # Es la red de seguridad de la reserva concurrente.
            models.UniqueConstraint(
                fields=['company', 'environment', 'issue_date', 'correlativo'],
                name='fiscal_summary_unique_correlativo',
            ),
            models.UniqueConstraint(
                fields=['company', 'environment', 'identifier'],
                name='fiscal_summary_unique_identifier',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'reference_date']),
        ]

    def __str__(self) -> str:
        return self.identifier

    @property
    def document_id(self) -> str:
        return self.identifier

    @property
    def is_accepted(self) -> bool:
        return self.status in (
            FiscalSummaryStatus.ACCEPTED,
            FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION,
        )


class FiscalDailySummaryDocument(models.Model):
    """
    Una boleta DENTRO de un resumen. Congela la pertenencia (ERP-FISCAL-4 §12).

    POR QUÉ CONGELAR Y NO RECONSTRUIR
    ---------------------------------
    «Qué boletas fueron en qué resumen» no puede deducirse meses después por
    `issue_date = X`: puede haber más de un resumen del mismo día, bloques de 500,
    documentos anulados. La pertenencia se guarda cuando se arma el resumen y no
    se recalcula.

    UNA BOLETA NO SE INFORMA VIVA DOS VECES (§13), NI SE DA DE BAJA DOS VECES
    (FISCAL-ANNUL-01 PR-5). Como mucho UNA línea viva que la informa (estado 1, o 2)
    y como mucho UNA línea viva que la anula (estado 3, «baja» por resumen diario,
    RS 097-2012 art. 14.2). Que la de baja sólo exista cuando la que la informa está
    en un resumen ACEPTADO no se puede decir en una restricción (es el estado de otra
    tabla): lo exige el servicio, bajo el bloqueo de la boleta
    (`fiscal_summary_services.create_void_summary`). Cuando un resumen se rechaza, sus
    filas se marcan `superseded` y la boleta queda libre para otro.
    """

    summary = models.ForeignKey(
        FiscalDailySummary, on_delete=models.CASCADE, related_name='lines',
    )
    document = models.ForeignKey(
        FiscalDocument, on_delete=models.PROTECT, related_name='summary_inclusions',
    )
    #: El `cbc:LineID` de esta boleta dentro del resumen.
    line_id = models.PositiveIntegerField()
    #: Catálogo N.º 19. `1` = Adicionar (una boleta que se informa por primera
    #: vez); `3` = Anulado (su baja, FISCAL-ANNUL-01 PR-5). `2` Modificar no se emite.
    condition_code = models.CharField(max_length=1, default='1')
    #: Verdadero cuando su resumen quedó rechazado: libera a la boleta para poder
    #: incluirse en otro resumen sin violar la unicidad activa.
    superseded = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Boleta en resumen diario'
        verbose_name_plural = 'Boletas en resumen diario'
        ordering = ['summary', 'line_id']
        constraints = [
            models.UniqueConstraint(
                fields=['summary', 'document'],
                name='fiscal_summary_line_unique',
            ),
            models.UniqueConstraint(
                fields=['summary', 'line_id'],
                name='fiscal_summary_line_id_unique',
            ),
            # Una boleta INFORMADA, como mucho, en un resumen NO superado. Es la
            # garantía de base contra la doble inclusión activa.
            models.UniqueConstraint(
                fields=['document'],
                condition=models.Q(superseded=False) & models.Q(condition_code__in=['1', '2']),
                name='fiscal_summary_one_active_report_per_document',
            ),
            # Y DADA DE BAJA, como mucho, en un resumen NO superado (FISCAL-ANNUL-01 PR-5).
            models.UniqueConstraint(
                fields=['document'],
                condition=models.Q(superseded=False) & models.Q(condition_code='3'),
                name='fiscal_summary_one_active_void_per_document',
            ),
            models.CheckConstraint(
                condition=models.Q(condition_code__in=['1', '2', '3']),
                name='fiscal_summary_condition_code_valid',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.summary.identifier} · L{self.line_id}'


class FiscalVoidStatus(models.TextChoices):
    """
    El recorrido de una Comunicación de Baja (RA).

    Coincide hoy, estado por estado, con el del Resumen Diario, y aun así es un
    enum PROPIO: una baja no es un resumen. Son documentos distintos, con raíz,
    nomenclatura y CDR distintos (CDR-Baja), y compartir el enum ataría su
    evolución a la del resumen por parecido accidental. La misma razón por la que
    `FiscalSummaryStatus` no reutiliza `FiscalDocumentStatus`.
    """

    GENERATED = 'generated', 'XML generado'
    SIGNED = 'signed', 'Firmado'
    #: SUNAT devolvió un ticket; el proceso asíncrono está en marcha.
    SUBMITTED = 'submitted', 'Enviado (ticket recibido)'
    ACCEPTED = 'accepted', 'Aceptada por SUNAT'
    ACCEPTED_WITH_OBSERVATION = 'accepted_observed', 'Aceptada con observaciones'
    REJECTED = 'rejected', 'Rechazada por SUNAT'
    #: Fallo ANTES de transmitir: SUNAT no la recibió. Es SEGURO reintentar.
    SUBMISSION_ERROR = 'submission_error', 'Error de envío (no transmitido)'
    #: Se transmitió pero NO llegó ticket: el resultado remoto es INCIERTO. No se
    #: reenvía por el flujo normal; exige revisión manual (RC-TIMEOUT-01).
    SUBMISSION_UNKNOWN = 'submission_unknown', 'Envío con resultado incierto'


class FiscalVoidCommunication(models.Model):
    """
    Una Comunicación de Baja (RA). La UNIDAD que se envía a SUNAT.

    QUÉ ES, Y QUÉ NO
    ----------------
    Da de baja la NUMERACIÓN de comprobantes NO OTORGADOS (artículo 14 de la RS
    097-2012, sustituido en bloque por la RS 114-2019). NO es una nota: una nota
    corrige un comprobante que sigue vigente; la baja comunica que esa numeración
    no se usó. Y NO borra nada nuestro: el comprobante original conserva su
    `signed_xml`, su CDR, su serie, su número y su historia. Lo que cambia es que,
    cuando el CDR-Baja se acepta, ese comprobante queda dado de baja — un hecho
    NUEVO que se suma, no que reescribe.

    POR QUÉ ES UN MODELO PROPIO (y no un estado en `FiscalDocument`)
    ---------------------------------------------------------------
    Tiene identidad (`RA-yyyyMMdd-N`), correlativo con su propio ámbito, ticket,
    estado asíncrono y CDR propios, y agrupa UNO O MÁS comprobantes. Nada de eso
    cabe en una bandera sobre el comprobante afectado.

    AGRUPACIÓN Y `reference_date`
    ----------------------------
    El artículo 14.1.b admite incluir «uno o más documentos, siempre que todos
    hayan sido generados o emitidos en un mismo día». De ahí que `reference_date`
    sea UNA sola fecha para toda la comunicación: es ese día común. Por eso no se
    impone «una RA por comprobante», pero tampoco se mezclan días distintos.
    """

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT,
        related_name='fiscal_void_communications',
    )

    #: `RA-yyyyMMdd-N`, tal cual va en `cbc:ID`. OJO: el identificador NO lleva el
    #: RUC; el RUC aparece sólo en el nombre del archivo (`RUC-RA-yyyyMMdd-N`).
    identifier = models.CharField(max_length=32)
    #: El correlativo. Hasta 5 posiciones, único por RUC/ambiente y día de
    #: GENERACIÓN. Monótono: un número gastado no se recicla.
    correlativo = models.PositiveBigIntegerField()
    #: `cbc:ReferenceDate`: el día común en que se generaron o emitieron los
    #: comprobantes que se dan de baja (véase AGRUPACIÓN).
    reference_date = models.DateField(db_index=True)
    #: `cbc:IssueDate`: la fecha de GENERACIÓN de la comunicación. No es la
    #: anterior, y es la que va en el identificador y en el nombre del archivo.
    issue_date = models.DateField()
    environment = models.CharField(
        max_length=16, choices=FiscalEnvironment.choices,
    )
    status = models.CharField(
        max_length=24, choices=FiscalVoidStatus.choices,
        default=FiscalVoidStatus.GENERATED, db_index=True,
    )

    signed_xml = models.TextField(blank=True)
    signed_xml_sha256 = models.CharField(max_length=64, blank=True)
    #: El ticket de `sendSummary`. Se PERSISTE antes de consultar: es la única
    #: referencia al proceso remoto y perderlo lo deja irrastreable.
    ticket = models.CharField(max_length=100, blank=True)
    #: «Hay un envío en curso», puesta bajo bloqueo ANTES de la red y retirada al
    #: terminar, para que dos envíos simultáneos no creen dos tickets.
    submitting_since = models.DateTimeField(null=True, blank=True)

    #: Clave de idempotencia de la PETICIÓN. Dos clics —o dos workers— con la misma
    #: clave producen UNA sola comunicación, no dos bajas de la misma numeración.
    #: Una comunicación RECHAZADA libera su hueco, igual que una nota rechazada:
    #: reintentar una baja que SUNAT rechazó es legítimo, y bloquear la clave para
    #: siempre convertiría un rechazo en un callejón sin salida.
    request_key = models.CharField(max_length=64, blank=True)

    #: El CDR-Baja. Es un CDR distinto del de factura/nota y del de resumen.
    cdr_xml = models.TextField(blank=True)
    cdr_sha256 = models.CharField(max_length=64, blank=True)
    #: FISCAL-PROD-02 (H-02). La evidencia de SUNAT, BYTE A BYTE: el CDR tal cual
    #: llegó (`cdr_sha256` es su hash) y el ZIP que lo traía. `cdr_xml` queda como
    #: lectura; un CDR que no es UTF-8 no se reproduce desde el texto. Nulos en las
    #: filas anteriores a estas columnas: su texto y su hash no se reescriben.
    cdr_raw = models.BinaryField(null=True, blank=True, editable=False)
    cdr_zip = models.BinaryField(null=True, blank=True, editable=False)
    cdr_zip_sha256 = models.CharField(max_length=64, blank=True, default='', db_default='')
    sunat_response_code = models.CharField(max_length=8, blank=True)
    sunat_response_message = models.CharField(max_length=500, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Comunicación de baja'
        verbose_name_plural = 'Comunicaciones de baja'
        constraints = [
            # Mismo criterio que el resumen: el correlativo es único por RUC,
            # ambiente y día de GENERACIÓN, porque es esa fecha la que viaja en el
            # identificador y en el nombre del archivo.
            models.UniqueConstraint(
                fields=['company', 'environment', 'issue_date', 'correlativo'],
                name='fiscal_void_unique_correlativo',
            ),
            models.UniqueConstraint(
                fields=['company', 'environment', 'identifier'],
                name='fiscal_void_unique_identifier',
            ),
            # Idempotencia de la petición: una clave, una comunicación. Se excluye
            # la clave vacía (quien no la manda no compite con nadie) y se excluye
            # la RECHAZADA, para que un rechazo de SUNAT no deje la clave quemada.
            models.UniqueConstraint(
                fields=['company', 'environment', 'request_key'],
                condition=(~models.Q(request_key='')
                           & ~models.Q(status=FiscalVoidStatus.REJECTED)),
                name='fiscal_void_idempotent_request',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['company', 'reference_date']),
        ]

    def __str__(self) -> str:
        return self.identifier

    @property
    def document_id(self) -> str:
        return self.identifier

    @property
    def is_accepted(self) -> bool:
        return self.status in (
            FiscalVoidStatus.ACCEPTED,
            FiscalVoidStatus.ACCEPTED_WITH_OBSERVATION,
        )


class FiscalVoidCommunicationDocument(models.Model):
    """
    Un comprobante DENTRO de una Comunicación de Baja: congela la pertenencia.

    «Qué comprobantes fueron en qué baja» no se deduce después por fecha: puede
    haber varias bajas del mismo día. La pertenencia se guarda al armarla y no se
    recalcula, igual que en el resumen.

    UN COMPROBANTE NO ENTRA VIVO EN DOS BAJAS. La restricción única parcial sobre
    `document` (mientras no esté `superseded`) lo impide en la base. Si la baja
    queda RECHAZADA, sus filas se marcan `superseded` y esos comprobantes pueden
    volver a intentarse en una baja nueva — pero eso debe ser una decisión
    registrada, no un borrado silencioso de la intención.
    """

    void_communication = models.ForeignKey(
        FiscalVoidCommunication, on_delete=models.CASCADE, related_name='lines',
    )
    document = models.ForeignKey(
        FiscalDocument, on_delete=models.PROTECT, related_name='void_inclusions',
    )
    #: El `cbc:LineID` de este comprobante dentro de la comunicación.
    line_id = models.PositiveIntegerField()
    #: `sac:VoidReasonDescription`: el motivo, obligatorio y an..100 según el
    #: Anexo N.º 9. Es texto libre: no hay catálogo de motivos de baja.
    void_reason = models.CharField(max_length=100)
    #: Verdadero cuando su comunicación quedó rechazada: libera al comprobante
    #: para poder intentarse en otra sin violar la unicidad activa.
    superseded = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Comprobante en comunicación de baja'
        verbose_name_plural = 'Comprobantes en comunicación de baja'
        ordering = ['void_communication', 'line_id']
        constraints = [
            models.UniqueConstraint(
                fields=['void_communication', 'document'],
                name='fiscal_void_line_unique',
            ),
            models.UniqueConstraint(
                fields=['void_communication', 'line_id'],
                name='fiscal_void_line_id_unique',
            ),
            models.UniqueConstraint(
                fields=['document'],
                condition=models.Q(superseded=False),
                name='fiscal_void_one_active_per_document',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.void_communication.identifier} · L{self.line_id}'



class FiscalAnnulmentStatus(models.TextChoices):
    """
    FISCAL-ANNUL-01 — the path of a request to annul or adjust an issued document (ADR §5).

    SEPARATE FROM THE DOCUMENT'S AND FROM ITS ARTIFACT'S. It is DERIVED from the artifact the request created (a
    `FiscalVoidCommunication` or a credit note), by one exhaustive table (`fiscal_annulment_services.STATUS_FROM_*`):
    the request never says something its artifact does not. Only `ACCEPTED` lets anybody say «annulled».
    """

    REQUESTED = 'solicitada', 'Solicitada'
    VALIDATION_PENDING = 'validacion_pendiente', 'Validación pendiente'
    READY_TO_SEND = 'lista_para_envio', 'Lista para envío'
    SENT = 'enviada', 'Enviada'
    AWAITING_RESPONSE = 'pendiente_respuesta', 'Pendiente de respuesta'
    ACCEPTED = 'aceptada', 'Aceptada por SUNAT'
    REJECTED = 'rechazada', 'Rechazada por SUNAT'
    UNCERTAIN = 'incierta', 'Resultado incierto'
    NEEDS_INTERVENTION = 'requiere_intervencion', 'Requiere intervención'
    #: Withdrawn by a person, with a reason, before anything reached SUNAT. Its RA number or note number stays spent.
    DISCARDED = 'descartada', 'Descartada'


#: A request that is still open: one per document at most (`fiscal_annulment_one_open_per_document`).
FISCAL_ANNULMENT_OPEN_STATES = (
    FiscalAnnulmentStatus.REQUESTED, FiscalAnnulmentStatus.VALIDATION_PENDING,
    FiscalAnnulmentStatus.READY_TO_SEND, FiscalAnnulmentStatus.SENT,
    FiscalAnnulmentStatus.AWAITING_RESPONSE, FiscalAnnulmentStatus.UNCERTAIN,
)


class FiscalAnnulmentRequest(models.Model):
    """
    FISCAL-ANNUL-01 — a person asked to annul or adjust an issued electronic document (ADR §4).

    THE SERVER DECIDES THE MECHANISM (`fiscal_annulment_rules.decide`): a void communication (RA), a full-reversal
    credit note, or a block with its reason. The decision and the facts it was taken on are FROZEN here
    (`decision_inputs`); executing never re-chooses silently. The request LINKS the artifact the existing services
    create (`void_communication` or `credit_note`); it never copies it, and it never deletes anything.

    Commercial consequences (refund, stock, serials, commission) are listed in the preview and never executed here.
    """

    MECHANISM_RA = 'ra'
    MECHANISM_SUMMARY_VOID = 'rc_void'
    MECHANISM_CREDIT_NOTE = 'credit_note'
    MECHANISM_BLOCKED = 'blocked'
    MECHANISM_CHOICES = [
        (MECHANISM_RA, 'Comunicación de baja'),
        (MECHANISM_SUMMARY_VOID, 'Baja por resumen diario'),
        (MECHANISM_CREDIT_NOTE, 'Nota de crédito'),
        (MECHANISM_BLOCKED, 'Sin ruta automática'),
    ]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    #: The sale's branch, copied to filter by it. Scope still comes from the document.
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    document = models.ForeignKey(FiscalDocument, on_delete=models.PROTECT, related_name='annulment_requests')
    environment = models.CharField(max_length=16, choices=FiscalEnvironment.choices)
    intent = models.CharField(max_length=24)
    reason_text = models.CharField(max_length=100)
    request_key = models.CharField(max_length=64)
    mechanism = models.CharField(max_length=16, choices=MECHANISM_CHOICES)
    decision_rule = models.CharField(max_length=8)
    decision_inputs = models.JSONField(default=dict)
    note_reason_code = models.CharField(max_length=2, blank=True, default='')
    blocker_code = models.CharField(max_length=40, blank=True, default='')
    blocker_detail = models.CharField(max_length=500, blank=True, default='')
    #: Why a request with a mechanism stopped for a person: `delivery_evidence`, `deadline_passed`,
    #: `credentials_refused`, `state_uncertain`, `attestation_missing`, `note_in_flight`, `service_refused`.
    intervention_code = models.CharField(max_length=40, blank=True, default='')
    status = models.CharField(max_length=24, choices=FiscalAnnulmentStatus.choices,
                              default=FiscalAnnulmentStatus.REQUESTED)
    void_communication = models.ForeignKey(
        FiscalVoidCommunication, on_delete=models.PROTECT, null=True, blank=True, related_name='annulment_requests')
    credit_note = models.ForeignKey(
        FiscalDocument, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    #: PR-5: the boleta's «anulado» line (condition 3) in the daily summary that voids it.
    summary_line = models.ForeignKey(
        'FiscalDailySummaryDocument', on_delete=models.PROTECT, null=True, blank=True,
        related_name='annulment_requests')
    sunat_code = models.CharField(max_length=10, blank=True, default='')
    sunat_message = models.CharField(max_length=500, blank=True, default='')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+')
    #: Copied: deleting the user keeps the authorship readable.
    requested_by_name = models.CharField(max_length=150)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Solicitud de anulación o ajuste'
        verbose_name_plural = 'Solicitudes de anulación o ajuste'
        ordering = ['-pk']
        indexes = [models.Index(fields=['company', 'status'])]
        constraints = [
            # Idempotency: the same key in the same company and environment is the same request.
            models.UniqueConstraint(fields=['company', 'environment', 'request_key'],
                                    name='fiscal_annulment_idempotent_request'),
            # No double annulment: one OPEN request per document.
            models.UniqueConstraint(
                fields=['document'],
                condition=models.Q(status__in=['solicitada', 'validacion_pendiente', 'lista_para_envio', 'enviada',
                                               'pendiente_respuesta', 'incierta']),
                name='fiscal_annulment_one_open_per_document'),
            models.CheckConstraint(
                condition=(models.Q(mechanism='blocked') & ~models.Q(blocker_code=''))
                | (~models.Q(mechanism='blocked') & models.Q(blocker_code='')),
                name='fiscal_annulment_blocked_has_a_reason'),
            models.CheckConstraint(
                condition=~(models.Q(void_communication__isnull=False) & models.Q(credit_note__isnull=False))
                & ~(models.Q(void_communication__isnull=False) & models.Q(summary_line__isnull=False))
                & ~(models.Q(credit_note__isnull=False) & models.Q(summary_line__isnull=False)),
                name='fiscal_annulment_one_artifact'),
            models.CheckConstraint(condition=~models.Q(request_key='') & ~models.Q(reason_text=''),
                                   name='fiscal_annulment_key_and_reason_required'),
        ]

    def __str__(self) -> str:
        return f'{self.document.document_id} · {self.get_mechanism_display()} · {self.status}'


class FiscalAnnulmentEventQuerySet(models.QuerySet):
    """Append-only in bulk too."""

    def update(self, **kwargs):
        raise ValueError('Un evento de anulación no se modifica.')

    def delete(self):
        raise ValueError('Un evento de anulación no se borra.')


class FiscalAnnulmentEvent(models.Model):
    """FISCAL-ANNUL-01 — one step of a request, append-only: who moved it, from what, to what, and why."""

    request = models.ForeignKey(FiscalAnnulmentRequest, on_delete=models.PROTECT, related_name='events')
    sequence = models.PositiveIntegerField()
    from_status = models.CharField(max_length=24, blank=True, default='')
    to_status = models.CharField(max_length=24)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    actor_name = models.CharField(max_length=150, blank=True, default='')
    #: Ids, codes and states only: never a customer's data.
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    # `_base_manager` stays Django's plain one: deleting a user sets `actor` NULL through it (SET_NULL).
    objects = FiscalAnnulmentEventQuerySet.as_manager()

    class Meta:
        ordering = ['request', 'sequence']
        constraints = [
            models.UniqueConstraint(fields=['request', 'sequence'], name='fiscal_annulment_event_unique_sequence'),
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError('Un evento de anulación no se modifica: registra otro.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('Un evento de anulación no se borra.')

class FiscalDocumentMailDelivery(models.Model):
    """
    FISCAL-MAIL-COPY — the outbox of the internal copy of a settled electronic document.

        ONE SETTLED DOCUMENT IS ONE AUTOMATIC COPY.

    When SUNAT settles a production document (01/07/08 accepted by its CDR, a boleta in an
    accepted daily summary), a row of kind `copy` is written for it — only when the company
    configured `CompanySettings.fiscal_copy_email`. The partial UNIQUE on the document is what
    makes a second acceptance, a reconciliation or a retry unable to send a second copy. A
    resend asked for by a person is a row of its own (`copy_manual`) and may repeat.

    THE RECIPIENT IS FIXED PER ROW, SEALED (owner, 2026-12-05). The address configured when the
    row is written (on settle, or on a manual resend) is sealed with the secret store
    (`integrations.secret_store`, bound to this row by `seal_id`) in `sealed_recipient`; retries
    go there, not to whatever is configured later. A company that cleared the setting since
    gets SKIPPED («correo de copia retirado»). `recipient_masked` and `recipient_digest` are
    what screens and audits show; the address is never stored in clear.

    THE TARGET is a document (01/03/07/08) or a void communication (RA) accepted by SUNAT —
    exactly one of the two.

    `last_error` says what KIND of failure happened (and an SMTP code), never the server's
    message: a refusal quotes the recipient.
    """

    class Kind(models.TextChoices):
        COPY = 'copy', 'Copia automática'
        COPY_MANUAL = 'copy_manual', 'Copia reenviada a mano'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        SENT = 'sent', 'Enviada'
        FAILED = 'failed', 'Fallida'
        SKIPPED = 'skipped', 'Omitida'

    MAX_ERROR = 300

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    document = models.ForeignKey(
        FiscalDocument, null=True, blank=True, on_delete=models.CASCADE, related_name='mail_deliveries')
    void_communication = models.ForeignKey(
        FiscalVoidCommunication, null=True, blank=True, on_delete=models.CASCADE, related_name='mail_deliveries')
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.COPY)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    recipient_masked = models.CharField(max_length=254, blank=True)
    recipient_digest = models.CharField(max_length=64, blank=True)
    #: The recipient, sealed for THIS row (`fiscal_mail_copy.open_recipient`). Empty only on a row whose
    #: recipient could not be sealed (no root key): that row is FAILED and never sent.
    sealed_recipient = models.TextField(blank=True, editable=False)
    seal_id = models.UUIDField(default=uuid.uuid4, editable=False)
    #: The file names that went, in order. Never their content.
    attachments = models.JSONField(default=list, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    #: The lease of the process sending it right now (NULL: nobody). The send runs with no lock and no
    #: transaction open; a lease older than `fiscal_mail_copy.CLAIM_LEASE` belongs to a process that died.
    claimed_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=MAX_ERROR, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Copia de comprobante por correo'
        verbose_name_plural = 'Copias de comprobantes por correo'
        ordering = ['-pk']
        constraints = [
            models.UniqueConstraint(
                fields=['document'], condition=models.Q(kind='copy'),
                name='fiscal_mail_one_automatic_copy_per_document',
            ),
            models.UniqueConstraint(
                fields=['void_communication'], condition=models.Q(kind='copy'),
                name='fiscal_mail_one_automatic_copy_per_void',
            ),
            models.CheckConstraint(
                condition=(models.Q(document__isnull=False, void_communication__isnull=True)
                           | models.Q(document__isnull=True, void_communication__isnull=False)),
                name='fiscal_mail_one_target',
            ),
        ]
        indexes = [models.Index(fields=['company', 'status'])]

    def __str__(self) -> str:
        return f'{self.kind}:{self.document_id or "RA" + str(self.void_communication_id)}:{self.status}'


# ---------------------------------------------------------------------------
# H4.1 — alta de personal por invitación
# ---------------------------------------------------------------------------

class StaffInvitation(models.Model):
    """
    Una invitación para que una persona se incorpore al personal de una empresa.

    POR QUÉ EXISTE ESTE MODELO Y NO SE REUTILIZA `AccountToken`
    -----------------------------------------------------------
    `AccountToken` es la primitiva correcta —un solo uso, caduca, sólo guarda el
    hash— y este modelo usa EXACTAMENTE su mecanismo: `make_raw_token()` y
    `hash_token()`, las mismas funciones. Lo que no encaja es su forma: exige un
    `user`, y una invitación se dirige a un CORREO que todavía puede no tener
    cuenta. Hacer nulo aquel campo tocaría el modelo del que dependen la
    verificación de correo y el restablecimiento de contraseña.

    Así que la invitación es su propio portador del token, con el mismo
    mecanismo y una sola implementación del hash.

    INVITAR NO ES DAR ACCESO
    ------------------------
    Crear una invitación NO crea `Membership`. Mientras nadie acepte, la persona
    no puede entrar a la empresa. Esa separación es lo que permite revocar una
    invitación sin dejar rastro de acceso, y lo que impide que un correo escrito
    con un dedo torcido conceda entrada a un desconocido.

    QUÉ SE CONGELA Y QUÉ NO
    -----------------------
    La invitación guarda el rol, el área y las sucursales PREVISTOS. No son el
    acceso: son la propuesta. Al aceptar se crean las filas reales, y si para
    entonces el rol fue desactivado, la aceptación falla en vez de conceder algo
    que la empresa ya retiró.
    """

    STATUS_PENDING = 'pending'
    STATUS_ACCEPTED = 'accepted'
    STATUS_REVOKED = 'revoked'
    #: No hay estado `expired` almacenado: la caducidad la decide `expires_at`
    #: comparado con la hora actual. Un estado guardado exigiría alguien que lo
    #: escribiera, y una invitación caducada sin ese proceso seguiría figurando
    #: como pendiente — mintiendo.
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pendiente'),
        (STATUS_ACCEPTED, 'Aceptada'),
        (STATUS_REVOKED, 'Revocada'),
    ]

    DEFAULT_TTL_DAYS = 7

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='staff_invitations',
    )
    #: Normalizado en minúsculas al guardar. Es la identidad de acceso; el
    #: nombre visible NO lo es, porque dos personas pueden llamarse igual.
    email = models.EmailField()
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)

    #: El rol y el área PREVISTOS. `PROTECT` en el rol: borrar un rol que una
    #: invitación pendiente promete dejaría una propuesta imposible de cumplir.
    role = models.ForeignKey(
        CompanyRole, on_delete=models.PROTECT, related_name='staff_invitations',
    )
    area = models.ForeignKey(
        CompanyArea, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='staff_invitations',
    )
    branch_access_mode = models.CharField(
        max_length=16, choices=Membership.ACCESS_MODE_CHOICES,
        default=Membership.ACCESS_MODE_ALL,
    )
    #: Las sucursales previstas cuando el modo es `selected`. Se guardan como
    #: identificadores y se vuelven a validar contra la empresa al aceptar: una
    #: sucursal puede desaparecer entre la invitación y la aceptación.
    branch_ids = models.JSONField(default=list, blank=True)

    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='staff_invitations_sent',
    )
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING,
        db_index=True,
    )

    #: SÓLO EL HASH. El token en claro se envía por correo y no se persiste
    #: nunca: quien comprometa la base de datos no debe poder aceptar
    #: invitaciones sin acceso también al buzón.
    token_hash = models.CharField(max_length=64, db_index=True)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    #: La membresía que resultó. Nula mientras nadie acepte.
    membership = models.ForeignKey(
        Membership, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='from_invitations',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Invitación de personal'
        verbose_name_plural = 'Invitaciones de personal'
        ordering = ['-created_at']
        constraints = [
            # UNA SOLA INVITACIÓN PENDIENTE por empresa y correo. Sin esto, un
            # doble clic dejaría dos tokens vivos para la misma persona y
            # aceptar uno no invalidaría el otro.
            models.UniqueConstraint(
                fields=['company', 'email'],
                condition=models.Q(status='pending'),
                name='staff_invitation_one_pending_per_email',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['token_hash']),
        ]

    def __str__(self) -> str:
        return f'{self.email} → {self.company}'

    def save(self, *args, **kwargs):
        # El correo es identidad de acceso: `Ana@X.com` y `ana@x.com` son la
        # misma persona, y guardarlos distinto crearía dos invitaciones para una.
        self.email = (self.email or '').strip().lower()
        super().save(*args, **kwargs)

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    @property
    def is_usable(self) -> bool:
        """Pendiente y dentro de plazo. Lo único que permite aceptar."""
        return self.status == self.STATUS_PENDING and not self.is_expired

    @property
    def display_status(self) -> str:
        """
        El estado tal como debe leerse, con la caducidad calculada.

        Existe para que ninguna pantalla tenga que deducirlo: una interfaz que
        comparase fechas por su cuenta acabaría mostrando «pendiente» sobre una
        invitación muerta.
        """
        if self.status == self.STATUS_PENDING and self.is_expired:
            return 'expired'
        return self.status

    @property
    def full_name(self) -> str:
        return f'{self.first_name} {self.last_name}'.strip()


# ---------------------------------------------------------------------------
# Impresión en la tienda — PAYMENT-FISCAL-PRINT-01
# ---------------------------------------------------------------------------
#
# EL NAVEGADOR NO IMPRIME. Un teléfono que cobra en el mostrador no tiene una
# impresora térmica conectada ni debe abrir un diálogo de impresión. Lo que hay
# es una cola: el servidor decide QUÉ se imprime y DÓNDE, y un programa pequeño
# dentro de la red de la tienda —el agente— recoge los trabajos de SU sucursal y
# se los entrega a la impresora.
#
# TODO ES DE UNA SUCURSAL. Una impresora está en un local; un agente también; un
# trabajo va a una impresora. Ninguno cruza a otra sucursal ni a otra empresa.


class Printer(models.Model):
    """
    Una impresora térmica de un local, a la que llega su agente.

    `network`: por la red del local, a `host`:`port`. `local_queue`: conectada
    (por USB) al equipo del agente, que la tiene en su configuración local por el
    id de esta fila. Una local no tiene dirección: el servidor no sabe ni guarda
    el nombre de la cola del equipo (WIN-003C, PRINT-USB-MODEL).
    """

    class Connection(models.TextChoices):
        NETWORK = 'network', 'Red (cable o Wi-Fi, puerto 9100)'
        LOCAL_QUEUE = 'local_queue', 'En el equipo del agente (USB)'

    class Role(models.TextChoices):
        # LABEL-04: qué imprime. Un ticket sólo va a una de tickets y un lote de
        # etiquetas sólo a una de etiquetas; cada local tiene, a lo sumo, una
        # automática de cada rol.
        TICKET = 'ticket', 'Tickets (ESC/POS)'
        LABEL = 'label', 'Etiquetas / stickers (TSPL)'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='printers')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='printers')
    name = models.CharField(max_length=120)
    connection = models.CharField(
        max_length=20, choices=Connection.choices, default=Connection.NETWORK)
    #: Dirección EN LA RED DEL LOCAL. Sólo el agente llega a ella; el servidor
    #: nunca abre una conexión hacia aquí. Vacía, y sólo vacía, en `local_queue`.
    host = models.CharField(max_length=255, blank=True)
    port = models.PositiveIntegerField(default=9100)
    paper_width_mm = models.PositiveSmallIntegerField(default=80)
    #: THERMAL-512: the dots the head prints across (`printing.escpos.PRINT_WIDTHS`): 576 (48 columns) or
    #: 512 (42 columns) on 80 mm, 384 (32 columns) on 58 mm. 0: by its roll (576 on 80 mm, 384 on 58 mm),
    #: what every printer printed before. `db_default`: the code before 0179 creates printers without it.
    print_width_dots = models.PositiveSmallIntegerField(default=0, db_default=0)
    #: Página de códigos con la que la impresora entiende los acentos.
    encoding = models.CharField(max_length=20, default='cp858')
    #: Recibe los tickets que se imprimen solos al confirmarse una venta.
    auto_print = models.BooleanField(default=True)
    # `db_default`: las filas que ya existen son de tickets, y el código anterior
    # sigue creando impresoras sin nombrar esta columna (LABEL-04).
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.TICKET, db_default=Role.TICKET)
    #: LABEL-04: el rollo de etiquetas cargado ahora, «30x20» (mm). Sólo se imprimen
    #: solas las etiquetas de ese tamaño; las demás esperan a que se cambie el rollo.
    #: Vacío: no se sabe, y nada sale solo. Sólo para impresoras de etiquetas.
    label_roll = models.CharField(max_length=9, blank=True, default='', db_default='')
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['branch_id', 'name']
        constraints = [
            models.UniqueConstraint(fields=['branch', 'name'], name='printer_unique_name_per_branch'),
            # Una sola impresora automática por local Y ROL: si hubiera dos de
            # tickets, cada venta saldría dos veces (LABEL-04: la de etiquetas
            # es otra).
            models.UniqueConstraint(
                fields=['branch', 'role'], condition=models.Q(is_active=True, auto_print=True),
                name='printer_one_auto_per_branch_role'),
            # Una de red tiene dirección; una local no. Nunca una IP inventada
            # para una USB, ni una de red sin dirección.
            models.CheckConstraint(
                condition=(models.Q(connection='network') & ~models.Q(host=''))
                | (models.Q(connection='local_queue') & models.Q(host='')),
                name='printer_host_matches_connection'),
            # THERMAL-512: a width some printer prints, or 0 (by its roll).
            models.CheckConstraint(
                condition=models.Q(print_width_dots__in=(0, 576, 512, 384)),
                name='printer_print_width_known'),
        ]

    def __str__(self):
        if self.connection == self.Connection.LOCAL_QUEUE:
            return f'{self.name} (equipo del agente)'
        return f'{self.name} ({self.host}:{self.port})'


class PrintAgent(models.Model):
    """
    El programa que corre en el local y habla con las impresoras.

    Se identifica con un token que se enseña UNA vez, al crearlo; aquí sólo queda
    su huella. Vale para una sucursal y para nada más: no es una sesión de
    usuario y no abre ninguna pantalla del panel.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='print_agents')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='print_agents')
    name = models.CharField(max_length=120)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    #: Los primeros caracteres, para reconocerlo en una lista sin poder usarlo.
    token_hint = models.CharField(max_length=12, editable=False)
    is_active = models.BooleanField(default=True, db_index=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    #: Las conexiones que el agente dijo atender en su última petición, separadas
    #: por comas (`network,local_queue`). Vacío: un agente anterior a WIN-003C,
    #: que sólo atiende `network`. Sólo informa al panel; lo que se entrega lo
    #: decide cada petición.
    # `db_default`: 0173 se aplica antes del código nuevo, y el anterior sigue
    # creando agentes sin nombrar estas columnas (auditoría de #333).
    last_connections = models.CharField(max_length=64, blank=True, default='', db_default='')
    #: Los ids de impresora que declaró (separados por comas); vacío: cualquiera
    #: de su sucursal con esas conexiones. Sólo para decir en el panel si una
    #: impresora concreta tiene a alguien escuchando.
    last_printers = models.CharField(max_length=1000, blank=True, default='', db_default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['branch_id', 'name']

    def __str__(self):
        return f'{self.name} · {self.token_hint}…'

    @property
    def connections(self) -> tuple:
        return tuple(c for c in self.last_connections.split(',') if c) or ('network',)

    def serves(self, printer) -> bool:
        """¿Dijo este agente, en su última petición, que atiende esta impresora?"""
        if printer.connection not in self.connections:
            return False
        declared = {p for p in self.last_printers.split(',') if p}
        return not declared or str(printer.pk) in declared


class PrintJob(models.Model):
    """
    Un ticket que tiene que salir por una impresora concreta.

    IDEMPOTENTE POR CLAVE. La misma venta confirmada dos veces —una notificación
    de pago repetida, un reintento— produce un solo trabajo, porque la clave se
    deriva del documento y no de la petición.

    SE ENTREGA AL MENOS UNA VEZ. El agente lo reclama con un plazo; si no
    confirma a tiempo, vuelve a la cola. Que el papel no salga dos veces lo
    garantiza el agente, que recuerda lo que ya imprimió.
    """

    class Kind(models.TextChoices):
        FISCAL_TICKET = 'fiscal_ticket', 'Comprobante electrónico (80 mm)'
        SALES_NOTE_TICKET = 'sales_note_ticket', 'Nota de venta (80 mm)'
        LABEL_BATCH = 'label_batch', 'Lote de etiquetas'
        # SALES-QUOTE-01: a commercial quote on the roll. It has no order: a quote never charged anything.
        SALES_QUOTE_TICKET = 'sales_quote_ticket', 'Cotización (80 mm)'
        # TRADE-IN VALUATION PRO · 5b: a trade-in quote's roll (no order, no sale).
        TRADE_IN_QUOTE_TICKET = 'trade_in_quote_ticket', 'Cotización de recepción (80 mm)'

    class Status(models.TextChoices):
        PENDING = 'pending', 'En cola'
        PRINTING = 'printing', 'Enviado a la impresora'
        PRINTED = 'printed', 'Impreso'
        FAILED = 'failed', 'Falló'
        CANCELLED = 'cancelled', 'Cancelado'

    class Reason(models.TextChoices):
        AUTO = 'auto', 'Automático, al confirmarse la venta'
        MANUAL = 'manual', 'Reimpresión pedida por una persona'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='print_jobs')
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name='print_jobs')
    printer = models.ForeignKey(Printer, on_delete=models.PROTECT, related_name='jobs')
    kind = models.CharField(max_length=30, choices=Kind.choices)
    reason = models.CharField(max_length=10, choices=Reason.choices, default=Reason.AUTO)
    # LABEL-04: un ticket tiene pedido; un lote de etiquetas, no (tiene su lote).
    order = models.ForeignKey(Order, on_delete=models.PROTECT, null=True, blank=True, related_name='print_jobs')
    label_batch = models.ForeignKey(
        'LabelBatch', on_delete=models.PROTECT, null=True, blank=True, related_name='print_jobs')
    #: El tamaño de las etiquetas de ESTE trabajo («30x20»): un lote con tamaños
    #: distintos son varios trabajos, uno por rollo.
    label_size = models.CharField(max_length=9, blank=True, default='', db_default='')
    #: LABEL-04: a big batch is cut into parts the agent can take (`label_printing.JOB_BYTES`).
    label_part = models.PositiveSmallIntegerField(default=0, db_default=0)
    fiscal_document = models.ForeignKey(
        'FiscalDocument', on_delete=models.PROTECT, null=True, blank=True, related_name='print_jobs')
    sales_note = models.ForeignKey(
        'SalesNote', on_delete=models.PROTECT, null=True, blank=True, related_name='print_jobs')
    # SALES-QUOTE-01: the quote a `sales_quote_ticket` prints (and nothing else carries one).
    sales_quote = models.ForeignKey(
        'SalesQuote', on_delete=models.PROTECT, null=True, blank=True, db_default=None,
        related_name='print_jobs')
    # TRADE-IN VALUATION PRO · 5b: the trade-in quote revision a `trade_in_quote_ticket` prints (nothing else has one).
    trade_in_quote = models.ForeignKey(
        'TradeInQuote', on_delete=models.PROTECT, null=True, blank=True, db_default=None,
        related_name='print_jobs')
    idempotency_key = models.CharField(max_length=120)
    #: Identificador que no se repite entre bases de datos. El agente lo apunta
    #: en su diario: el número de fila sí se repite si la base se restaura o si
    #: el agente pasa de un servidor de pruebas al de verdad.
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    #: No se entrega antes de este momento: la espera entre un intento fallido
    #: y el siguiente.
    available_at = models.DateTimeField(null=True, blank=True)
    claimed_by = models.ForeignKey(
        PrintAgent, on_delete=models.SET_NULL, null=True, blank=True, related_name='jobs')
    #: Cambia en cada entrega: sólo quien tiene el de la entrega vigente puede
    #: cerrar el trabajo.
    claim_token = models.CharField(max_length=64, blank=True, editable=False)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    printed_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    #: Falló SIN saberse si el papel salió (el agente lo dijo con
    #: `queued_not_printed`). Reenviarlo exige confirmar que no salió. WIN-003C.
    # `db_default`: el código anterior sigue encolando tickets mientras 0173 se
    # aplica, o tras una vuelta atrás sólo del código (auditoría de #333).
    uncertain = models.BooleanField(default=False, db_default=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['pk']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'idempotency_key'], name='print_job_idempotency_per_company'),
            # LABEL-04: un ticket es de un pedido; un lote de etiquetas, de su lote.
            # SALES-QUOTE-01: una cotización, de su cotización (sin pedido: no cobró nada).
            models.CheckConstraint(
                condition=(models.Q(kind='label_batch') & models.Q(label_batch__isnull=False)
                           & models.Q(order__isnull=True) & models.Q(sales_quote__isnull=True)
                           & models.Q(trade_in_quote__isnull=True))
                | (models.Q(kind='sales_quote_ticket') & models.Q(sales_quote__isnull=False)
                   & models.Q(order__isnull=True) & models.Q(label_batch__isnull=True)
                   & models.Q(trade_in_quote__isnull=True))
                | (models.Q(kind='trade_in_quote_ticket') & models.Q(trade_in_quote__isnull=False)
                   & models.Q(order__isnull=True) & models.Q(label_batch__isnull=True)
                   & models.Q(sales_quote__isnull=True))
                | (~models.Q(kind__in=['label_batch', 'sales_quote_ticket', 'trade_in_quote_ticket'])
                   & models.Q(order__isnull=False) & models.Q(label_batch__isnull=True)
                   & models.Q(sales_quote__isnull=True) & models.Q(trade_in_quote__isnull=True)),
                name='print_job_target_matches_kind_v3'),
        ]
        indexes = [models.Index(fields=['branch', 'status', 'id'])]

    def __str__(self):
        target = f'lote {self.label_batch_id}' if self.label_batch_id else f'pedido {self.order_id}'
        return f'{self.get_kind_display()} · {target} · {self.get_status_display()}'


class CompanyMessagingSettings(models.Model):
    """
    How ONE company sends WhatsApp notices. WHATSAPP-NOTIFY.

        NO SECRET LIVES IN THIS TABLE.

    The access token, the app secret and the webhook verify token are read from
    the process environment. What is stored here is the NAME of the variable
    that holds each one — a reference, set by whoever operates the deployment
    (`manage.py configure_whatsapp`), never by a tenant through the API. A
    database dump, an admin screen or an API response therefore cannot leak a
    credential, and a tenant cannot point their configuration at somebody
    else's variable.

    What a tenant administrator DOES control: whether notices are sent, which
    approved template is used for each event, and the calling code assumed for
    numbers written without one.
    """

    PROVIDER_CLOUD_API = 'cloud_api'
    PROVIDER_CHOICES = [(PROVIDER_CLOUD_API, 'WhatsApp Cloud API (Meta)')]

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name='messaging_settings',
    )
    whatsapp_enabled = models.BooleanField(default=False)
    whatsapp_provider = models.CharField(
        max_length=24, choices=PROVIDER_CHOICES, default=PROVIDER_CLOUD_API,
    )
    # Identifiers, not secrets: they travel in every request URL.
    whatsapp_phone_number_id = models.CharField(max_length=40, blank=True)
    whatsapp_business_account_id = models.CharField(max_length=40, blank=True)

    # NAMES of environment variables. See the class docstring.
    whatsapp_access_token_env = models.CharField(max_length=64, blank=True)
    whatsapp_app_secret_env = models.CharField(max_length=64, blank=True)
    whatsapp_verify_token_env = models.CharField(max_length=64, blank=True)

    # Digits only, no "+". Empty means: only numbers written with their
    # country code can be messaged. Nothing here assumes a country.
    default_calling_code = models.CharField(max_length=4, blank=True)
    template_language = models.CharField(max_length=10, default='es')
    # {event code: approved template name}. An event without a template is not
    # sent: there is no free-text fallback outside the 24-hour window.
    whatsapp_templates = models.JSONField(default=dict, blank=True)

    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        verbose_name = 'Configuración de mensajería'
        verbose_name_plural = 'Configuraciones de mensajería'

    def __str__(self):
        return f'Mensajería de {self.company_id}'


class StockUnit(models.Model):
    """
    ONE physical device of a serialized product. SERIALIZED-STOCK.

        A UNIT IS STOCK, NOT A SECOND INVENTORY.

    `BranchStock.quantity` remains the only number that decides whether
    something can be sold. For a serialized product that number equals, at all
    times, the count of AVAILABLE units of that branch — every change goes
    through `stock_unit_services`, which moves the unit and writes the Kardex
    line through the same single writer as any other stock.

    Never written directly. A row created or edited outside the service breaks
    the equality above, and nothing would notice until a sale failed.

    IDENTIFIERS ARE NULL WHEN ABSENT, never "N/A": a placeholder is a value,
    and two units with the same placeholder would collide on the constraints
    that exist precisely to stop the same device from entering twice.

    A SOLD UNIT STAYS. Its row is the record that this IMEI left in that sale,
    and a device that comes back returns as the SAME row.
    """

    class Status(models.TextChoices):
        AVAILABLE = 'available', 'Disponible'
        RESERVED = 'reserved', 'Apartado'
        SOLD = 'sold', 'Vendido'
        WRITTEN_OFF = 'written_off', 'Dado de baja'
        # INV-UNIT-CORRECT-01: it should never have entered. Out of stock by a correction line; its identifiers stay
        # on the row as the record and no longer occupy anything (docs/adr-unit-correction.md §6).
        VOIDED = 'voided', 'Anulado'
        # SERIAL-TRANSFER-01: dispatched and not yet received. On NO shelf: `branch` is still the origin until the
        # destination reads it and receives the transfer (docs/adr-serial-transfer.md §3.2).
        IN_TRANSIT = 'in_transit', 'En tránsito'

    class Condition(models.TextChoices):
        NEW = 'new', 'Nuevo'
        OPEN_BOX = 'open_box', 'Caja abierta'
        REFURBISHED = 'refurbished', 'Reacondicionado'
        USED = 'used', 'Usado'

    # USED-READY-01 — whether somebody checked THIS used device. NOT a status: the shelf count
    # (`BranchStock.quantity == count(AVAILABLE)`) never looks at it (docs/adr-trade-in.md §3.2). It only
    # decides where a device of the USED line may be sold: online only once approved (and published), and at
    # the till only once approved. A new device ignores it.
    class Inspection(models.TextChoices):
        PENDING = 'pending', 'Pendiente de inspección'
        APPROVED = 'approved', 'Inspección aprobada'
        REJECTED = 'rejected', 'Inspección rechazada'

    class FunctionalState(models.TextChoices):
        FULL = 'full', 'Sin fallas declaradas'
        WITH_FAULTS = 'with_faults', 'Con fallas declaradas'

    # USED-INTAKE-01 — the result of checking ONE part of a used device (screen, Face ID / Touch ID, cameras). The
    # trade-in assessment's closed vocabulary of a technical check (`TradeInFactor.CHECK_OUTCOMES`), same codes and
    # words, so a device read at the counter and one read at reception say the same thing. '' = «por inspeccionar».
    class InspectionCheck(models.TextChoices):
        WORKS = 'works', 'Funciona'
        DETAIL = 'detail', 'Con detalle'
        NOT_WORKING = 'not_working', 'No funciona'
        REPLACED = 'replaced', 'Reemplazado'
        NOT_VERIFIED = 'not_verified', 'Sin verificar'
        NOT_APPLICABLE = 'not_applicable', 'No aplica'

    # USED-INTAKE-01 — what is known of the device's repair history. '' = «por inspeccionar».
    class RepairHistory(models.TextChoices):
        NONE = 'none', 'Sin reparaciones'
        REPAIRED = 'repaired', 'Con reparaciones'
        NOT_VERIFIED = 'not_verified', 'Sin verificar'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='stock_units')
    branch = models.ForeignKey('store.Branch', on_delete=models.PROTECT, related_name='stock_units')
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='stock_units')

    # SERIAL-OPTIONAL-01 — NULL when the device entered by its IMEI alone (a product «lleva IMEI» and a valid IMEI
    # was given): the IMEI is unique in the whole company, so the device is still exactly one row. Never a
    # placeholder. Read it through `identifier` wherever a person is told which device it is.
    serial_number = models.CharField(max_length=40, null=True, blank=True)
    imei = models.CharField(max_length=15, null=True, blank=True)
    imei2 = models.CharField(max_length=15, null=True, blank=True)
    # LABEL-02 (docs/adr-inventory-labels.md D4) — the stable INTERNAL code of this
    # device: `<company prefix><9 random digits><Luhn digit>`, e.g. `U4827193056`.
    # Assigned once by `receive_units` (`unit_codes.assign_label_code`) and never
    # changed; random so it reveals nothing about how many devices came in, and
    # never derived from the IMEI or the serial. Null only for devices received
    # before LABEL-02, until `assign_unit_codes` fills them. Staff-only: no
    # public payload carries it.
    label_code = models.CharField(max_length=24, null=True, blank=True, editable=False)

    condition = models.CharField(max_length=16, choices=Condition.choices, default=Condition.NEW)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.AVAILABLE, db_index=True,
    )

    # What this unit cost, when known: its SPECIFIC cost (DC1). Every Kardex
    # line that moves it carries it, and a sale line is valued at it. Shown
    # only to `costs.view`; never rewritten once the unit is sold.
    cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    # CATALOG-REFERENCE-01 · PR F (D-F-3) — who sold the shop THIS device, when known. Written once, by the
    # reception (`stock_unit_services.receive_units`), and only with a supplier of the unit's company. Staff
    # only, and only to who already sees suppliers or costs; never public. NULL: not stated (every device
    # received before PR F, and the previous release keeps inserting while this migrates).
    supplier = models.ForeignKey(
        'store.Supplier', null=True, blank=True, on_delete=models.PROTECT, related_name='stock_units',
    )
    # SERIAL-PICK-01: a device has NO price of its own. It is sold at the
    # product's price, at the till and on the web (the owner's decision).
    # DC2 amends it for USED devices on the web: each one is priced on its own
    # (`sale_price`), and a used unit without one is not offered online.

    # --- DEVICE-COMMERCE-01 · DC2 ---------------------------------------
    #: What the public calls this device. Opaque: the pk would tell anybody
    #: how many devices the shop has received.
    # `db_default`: a volatile default fills every existing row with its own
    # value, and the previous release keeps inserting units while this migrates.
    public_id = models.UUIDField(default=uuid.uuid4, db_default=RandomUUID(), unique=True, editable=False)
    #: Battery health in %, as MEASURED. NULL is «no informado», never a guess.
    battery_health = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(100)],
    )
    cosmetic_grade = models.ForeignKey(
        'store.CosmeticGrade', null=True, blank=True, on_delete=models.PROTECT, related_name='units',
    )
    #: Shown to buyers. `notes` stays internal.
    public_notes = models.CharField(max_length=500, blank=True, default='', db_default='')
    #: The price of THIS device (used units, online). New units sell at their
    #: variant's price.
    sale_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    # A WEB HOLD (status RESERVED): a buyer's cart holds this very device.
    # `hold_key` is the SHA-256 of the cart's key, never the key; `hold_until`
    # is when it goes back to the shelf unless an order is paid;
    # `hold_price` is the price the buyer was shown, frozen at that moment;
    # `hold_order` is the pending order that carries it once checked out.
    # A staff reservation («apartado») has an empty `hold_key` and no expiry.
    hold_key = models.CharField(max_length=64, blank=True, default='', db_default='')
    hold_until = models.DateTimeField(null=True, blank=True)
    hold_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    hold_order = models.ForeignKey(
        'store.Order', null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    # DC2 review. `hold_origin`: a keyed hash of where the hold came from
    # (`order_risk.origin_hash`, never the address), so one origin cannot hold
    # a whole shelf through many carts. `hold_started_at`: when the cart took
    # it — a checkout extends the hold, but never past this plus the cart's
    # and the order's minutes.
    hold_origin = models.CharField(max_length=64, blank=True, default='', db_default='')
    hold_started_at = models.DateTimeField(null=True, blank=True)

    # --- USED-READY-01 ------------------------------------------------------
    # Meaningful only for a device of the USED line (`product.condition_line`). Every device enters
    # `pending` and unpublished (`db_default`: the previous release keeps inserting while this migrates,
    # and what it inserts must not reach the web either). Written only by `used_unit_services`.
    inspection_status = models.CharField(
        max_length=10, choices=Inspection.choices, default=Inspection.PENDING, db_default=Inspection.PENDING,
    )
    #: Staff only: why it was rejected, or what the inspection noted.
    inspection_note = models.CharField(max_length=300, blank=True, default='', db_default='')
    inspected_at = models.DateTimeField(null=True, blank=True)
    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    #: The device ITSELF is on the web. Never set by an import or a reception: a decision of its own.
    published_online = models.BooleanField(default=False, db_default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    #: This device's warranty in days. NULL = the company's warranty policy; 0 = sold without warranty.
    warranty_days = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MaxValueValidator(3650)])
    #: '' = not stated. «Con fallas» goes with `defects`, which says which.
    functional_state = models.CharField(
        max_length=12, choices=FunctionalState.choices, blank=True, default='', db_default='',
    )
    #: Public: what does not work or is damaged, in the shop's words.
    defects = models.CharField(max_length=500, blank=True, default='', db_default='')
    #: Public: what comes in the box (charger, cable, box…).
    accessories = models.CharField(max_length=300, blank=True, default='', db_default='')
    # --- USED-INTAKE-01 -----------------------------------------------------
    # The per-device inspection of a used device, part by part. Staff only (never in a public payload), optional on
    # every door, written through `stock_unit_services` like the four fields above. '' = not stated yet («por
    # inspeccionar»), never a guess: a reception of «3 unidades» never copies one device's reading onto another.
    # `db_default`: the previous release keeps inserting units while 0217 migrates. None of them decides the
    # inspection or the publication: those keep their own doors (`used_unit_services`).
    screen_state = models.CharField(
        max_length=16, choices=InspectionCheck.choices, blank=True, default='', db_default='',
    )
    #: Face ID or Touch ID, whichever the device has.
    biometrics_state = models.CharField(
        max_length=16, choices=InspectionCheck.choices, blank=True, default='', db_default='',
    )
    cameras_state = models.CharField(
        max_length=16, choices=InspectionCheck.choices, blank=True, default='', db_default='',
    )
    repairs = models.CharField(max_length=16, choices=RepairHistory.choices, blank=True, default='', db_default='')
    #: Staff only: which repairs or replaced parts, in the shop's words.
    repairs_detail = models.CharField(max_length=300, blank=True, default='', db_default='')

    received_at = models.DateTimeField(default=timezone.now)
    sold_at = models.DateTimeField(null=True, blank=True)
    # The sale it left in. PROTECT: an order that sold a unit is its history.
    order = models.ForeignKey(
        'store.Order', null=True, blank=True, on_delete=models.PROTECT, related_name='stock_units',
    )

    notes = models.CharField(max_length=300, blank=True)
    # INV-UNIT-CORRECT-01 — «Anular ingreso»: when, by whom and why. Set once, with status VOIDED.
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    void_reason = models.CharField(max_length=300, blank=True, default='', db_default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-received_at', '-pk']
        constraints = [
            # The same device cannot be in a company's stock twice — in any
            # state, because "sold" is exactly the state that must not be
            # forgotten when somebody tries to receive it again.
            #
            # INV-UNIT-CORRECT-01: among devices that are not VOIDED. A voided row («it never should have entered»)
            # keeps its identifiers as the record and frees them; a written-off one still holds them.
            models.UniqueConstraint(
                fields=['company', 'product', 'serial_number'], condition=~models.Q(status='voided'),
                name='unique_stock_unit_serial_per_product',
            ),
            models.UniqueConstraint(
                fields=['company', 'imei'], condition=models.Q(imei__isnull=False) & ~models.Q(status='voided'),
                name='unique_stock_unit_imei_per_company',
            ),
            models.UniqueConstraint(
                fields=['company', 'imei2'], condition=models.Q(imei2__isnull=False) & ~models.Q(status='voided'),
                name='unique_stock_unit_imei2_per_company',
            ),
            models.CheckConstraint(
                condition=~models.Q(status='voided') | models.Q(voided_at__isnull=False),
                name='stock_unit_voided_has_date',
            ),
            models.CheckConstraint(
                condition=~models.Q(imei='') & ~models.Q(imei2='') & ~models.Q(serial_number=''),
                name='stock_unit_identifiers_null_not_blank',
            ),
            # LABEL-02 — one device per internal code inside a company.
            models.UniqueConstraint(
                fields=['company', 'label_code'], condition=models.Q(label_code__isnull=False),
                name='unique_stock_unit_label_code_per_company',
            ),
            models.CheckConstraint(
                condition=~models.Q(label_code=''), name='stock_unit_label_code_null_not_blank',
            ),
            models.CheckConstraint(
                condition=models.Q(battery_health__isnull=True) | models.Q(battery_health__lte=100),
                name='stock_unit_battery_health_percent',
            ),
            # USED-READY-01 — a device is on the web only once inspected and approved…
            models.CheckConstraint(
                condition=models.Q(published_online=False) | models.Q(inspection_status='approved'),
                name='stock_unit_published_is_inspected',
            ),
            models.CheckConstraint(
                condition=models.Q(inspection_status__in=['pending', 'approved', 'rejected']),
                name='stock_unit_inspection_status_valid',
            ),
            # …and a decision says when it was taken.
            models.CheckConstraint(
                condition=models.Q(inspection_status='pending') | models.Q(inspected_at__isnull=False),
                name='stock_unit_inspection_decided_has_date',
            ),
            models.CheckConstraint(
                condition=models.Q(functional_state__in=['', 'full', 'with_faults']),
                name='stock_unit_functional_state_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(warranty_days__isnull=True) | models.Q(warranty_days__lte=3650),
                name='stock_unit_warranty_days_range',
            ),
            # USED-INTAKE-01 — the closed vocabularies, also against a write that skips the service.
            models.CheckConstraint(
                condition=models.Q(screen_state__in=['', 'works', 'detail', 'not_working', 'replaced', 'not_verified',
                                                     'not_applicable']),
                name='stock_unit_screen_state_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(biometrics_state__in=['', 'works', 'detail', 'not_working', 'replaced',
                                                         'not_verified', 'not_applicable']),
                name='stock_unit_biometrics_state_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(cameras_state__in=['', 'works', 'detail', 'not_working', 'replaced', 'not_verified',
                                                      'not_applicable']),
                name='stock_unit_cameras_state_valid',
            ),
            models.CheckConstraint(
                condition=models.Q(repairs__in=['', 'none', 'repaired', 'not_verified']),
                name='stock_unit_repairs_valid',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'branch', 'product', 'status'], name='stock_unit_scope_idx'),
            models.Index(fields=['company', 'serial_number'], name='stock_unit_serial_idx'),
        ]

    def __str__(self):
        return f'{self.identifier} ({self.get_status_display()})'

    @property
    def identifier(self) -> str:
        """What names this device to a person: its serial, or its IMEI when it entered without one."""
        return self.serial_number or self.imei or self.label_code or f'#{self.pk}'


class ExternalIdentity(models.Model):
    """
    "This account can also be entered with that Google account." GOOGLE-AUTH.

        THE IDENTITY IS `subject`, NOT THE E-MAIL.

    An e-mail address can be reassigned by whoever runs the domain; the
    provider's subject identifier cannot. `email_at_link` is kept for a person
    reading the record, and nothing authenticates against it.

    NOTHING ELSE FROM THE PROVIDER IS STORED. No access token, no refresh
    token, no ID token, no picture: this platform never calls Google on the
    user's behalf, so it has no use for a credential that could.
    """

    PROVIDER_GOOGLE = 'google'
    PROVIDER_CHOICES = [(PROVIDER_GOOGLE, 'Google')]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='external_identities',
    )
    provider = models.CharField(max_length=16, choices=PROVIDER_CHOICES)
    subject = models.CharField(max_length=255)
    email_at_link = models.EmailField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_login_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # One provider account opens exactly one account here…
            models.UniqueConstraint(
                fields=['provider', 'subject'], name='unique_external_identity_subject',
            ),
            # …and an account here has at most one identity per provider.
            models.UniqueConstraint(
                fields=['user', 'provider'], name='unique_external_identity_per_user',
            ),
        ]

    def __str__(self):
        return f'{self.provider}:{self.user_id}'



class OrderUnit(models.Model):
    """
    SERIAL-PICK-01 · the device a PERSON identified as the one of a sale.

    Which unit left in which order, how it was identified — read by a scanner,
    or typed by hand when the scanner would not read — by whom and when. It is
    the ONLY thing a document reads to name a device: the note, the ticket and
    the receipt print what somebody identified, never what the system assumed.

    `StockUnit.order` is a different fact. It says a unit is out of the shelf
    FOR an order: at the till that is the same moment; for a web order the
    payment sets a unit aside, and no row exists here until it is handed over.

    A row STAYS when its unit is returned after it left: the paper of that sale
    named that device and must name it again on a reprint. `left_at` is that
    moment — a till sale at once, a web order when it is sent or handed over —
    and from then on the row is not taken back, whatever status the order is
    moved to. A device returned BEFORE it left is no longer the one of that
    order, and its row goes.

    `legacy` marks what was sold under the previous rule («the oldest of the
    branch»), recorded as such when this one arrived. Nobody identified those.
    """

    class Method(models.TextChoices):
        SCANNER = 'scanner', 'Lector'
        MANUAL = 'manual', 'Ingreso manual'
        LEGACY = 'legacy', 'Asignado por el sistema (regla anterior)'
        # DC2: the buyer chose this very device online, and paid for it.
        BUYER = 'buyer', 'Elegido por el comprador'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='order_units')
    order = models.ForeignKey('store.Order', on_delete=models.PROTECT, related_name='identified_units')
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='+')
    unit = models.ForeignKey('store.StockUnit', on_delete=models.PROTECT, related_name='sale_records')
    method = models.CharField(max_length=12, choices=Method.choices)
    identified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    identified_at = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['identified_at', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['order', 'unit'], name='unique_order_unit'),
        ]
        indexes = [
            models.Index(fields=['order', 'product'], name='order_unit_line_idx'),
        ]

    def __str__(self):
        return f'pedido {self.order_id} · equipo {self.unit_id} ({self.method})'


class IntegrationConfig(models.Model):
    """
    INTEGRATIONS-CONSOLE — one provider's configuration, as the console stores it.

    Two rows per provider (and per company, for a company-scoped one):

        active   what the running system resolves and uses;
        draft    what a platform master is preparing and has not activated.

    A draft never replaces the active row by being saved. It has to be tested and
    then activated, so that a mistyped credential cannot take a working
    integration down.

    WHAT IS NOT HERE: a secret in the clear. `sealed_secrets` is the text the
    secret store produced for THIS row; `secret_meta` keeps what the console may
    show about each secret — that it exists, its last four characters, when and
    who — and nothing that helps to rebuild it. The key that opens the sealed
    text is a value of the deployment, never a row of this database.

    `company` NULL means the platform itself.
    """

    SLOT_ACTIVE = 'active'
    SLOT_DRAFT = 'draft'
    SLOT_CHOICES = [(SLOT_ACTIVE, 'Activa'), (SLOT_DRAFT, 'Borrador')]

    provider = models.CharField(max_length=40, db_index=True)
    company = models.ForeignKey(
        Company, null=True, blank=True, on_delete=models.PROTECT, related_name='integration_configs',
    )
    slot = models.CharField(max_length=8, choices=SLOT_CHOICES)
    #: Only meaningful on the active row: a disabled integration resolves to nothing.
    enabled = models.BooleanField(default=False)
    # Still what runs — what is already in flight keeps being answered with it —
    # but taking NOTHING NEW. For a payment gateway: no new payment is opened,
    # and the ones already open are still confirmed by their notification or by
    # asking. `db_default` too: the release before this column keeps writing rows.
    paused = models.BooleanField(default=False, db_default=False)
    public = models.JSONField(default=dict, blank=True)
    sealed_secrets = models.TextField(blank=True)
    secret_meta = models.JSONField(default=dict, blank=True)
    #: The stored values passed their test and have not changed since.
    validated = models.BooleanField(default=False)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_status = models.CharField(max_length=40, blank=True)
    last_test_message = models.CharField(max_length=300, blank=True)
    #: Optimistic concurrency: every write names the version it read.
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'company', 'slot'], condition=models.Q(company__isnull=False),
                name='unique_integration_config_per_company',
            ),
            models.UniqueConstraint(
                fields=['provider', 'slot'], condition=models.Q(company__isnull=True),
                name='unique_integration_config_platform',
            ),
        ]

    def __str__(self):
        return f'{self.provider}:{self.company_id or "platform"}:{self.slot}'


class FiscalCredentialStatus(models.TextChoices):
    DRAFT = 'draft', 'Borrador'
    ACTIVE = 'active', 'Activa'
    RETIRED = 'retired', 'Reemplazada'
    REVOKED = 'revoked', 'Revocada'


class FiscalCredential(models.Model):
    """
    G6 — ONE VERSION of a company's own SUNAT identity in one environment: the SOL user and
    password and the signing certificate (docs/adr-g6-fiscal-credentials-per-company.md).

    The rows of a company and environment ARE the rotation history: one draft being
    prepared, at most one active, and the retired or revoked ones before it. A version that
    stops being active LOSES ITS SECRETS in the same write (a check constraint refuses
    anything else): the history keeps who, when and which certificate, never a key.

    WHAT IS NOT HERE: a secret in the clear. `sealed_secrets` is what the secret store sealed
    for THIS row (its context names the company, the environment and `seal_id`), `secret_meta` says only
    that each secret exists, since when and by whom, and the `certificate_*` columns are the
    certificate's public metadata.

    Whether issuing uses these rows is decided by `fiscal_config.resolve_credentials`, behind
    `FISCAL_COMPANY_CREDENTIALS_ENABLED` (off by default).
    """

    PROVIDER_SUNAT_SEE = 'sunat_see'
    PROVIDER_CHOICES = [(PROVIDER_SUNAT_SEE, 'SUNAT · SEE del contribuyente')]
    END_ROTATED = 'rotated'
    END_REVOKED = 'revoked'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='fiscal_credentials')
    environment = models.CharField(max_length=16, choices=FiscalEnvironment.choices, default=FiscalEnvironment.BETA)
    provider = models.CharField(max_length=32, choices=PROVIDER_CHOICES, default=PROVIDER_SUNAT_SEE)
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=FiscalCredentialStatus.choices,
                              default=FiscalCredentialStatus.DRAFT)
    #: The company's RUC when the draft was made. Activating and every signature ask again.
    ruc = models.CharField(max_length=11)
    sol_user = models.CharField(max_length=64)
    #: Binds the sealed text to this row: pasted into another, it opens and is refused.
    seal_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    sealed_secrets = models.TextField(blank=True)
    secret_meta = models.JSONField(default=dict, blank=True)
    certificate_fingerprint = models.CharField(max_length=64, blank=True)
    certificate_not_before = models.DateTimeField(null=True, blank=True)
    certificate_not_after = models.DateTimeField(null=True, blank=True)
    certificate_self_signed = models.BooleanField(null=True, blank=True)
    certificate_ruc_in_subject = models.BooleanField(null=True, blank=True)
    #: The last LOCAL verification (no network) passed on exactly this row_version.
    validated = models.BooleanField(default=False)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    last_verified_status = models.CharField(max_length=20, blank=True)
    last_verified_message = models.CharField(max_length=300, blank=True)
    #: Optimistic concurrency: every write names the row_version it read.
    row_version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    activated_at = models.DateTimeField(null=True, blank=True)
    activated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='+')
    end_reason = models.CharField(max_length=20, blank=True)

    class Meta:
        verbose_name = 'Credencial fiscal de empresa'
        verbose_name_plural = 'Credenciales fiscales de empresa'
        constraints = [
            models.UniqueConstraint(fields=['company', 'environment', 'version'],
                                    name='fiscal_credential_unique_version'),
            models.UniqueConstraint(fields=['company', 'environment'], condition=models.Q(status='active'),
                                    name='fiscal_credential_one_active'),
            models.UniqueConstraint(fields=['company', 'environment'], condition=models.Q(status='draft'),
                                    name='fiscal_credential_one_draft'),
            # P6 (owner, 2026-11-30): one RUC runs for ONE company per environment of the installation.
            # The backstop of `fiscal_credentials.ruc_taken`, which also checks the companies' records.
            models.UniqueConstraint(fields=['ruc', 'environment'], condition=models.Q(status='active'),
                                    name='fiscal_credential_one_active_per_ruc'),
            models.CheckConstraint(condition=models.Q(status__in=['draft', 'active', 'retired', 'revoked']),
                                   name='fiscal_credential_status_valid'),
            models.CheckConstraint(condition=models.Q(environment__in=['beta', 'production']),
                                   name='fiscal_credential_environment_valid'),
            models.CheckConstraint(condition=models.Q(provider__in=['sunat_see']),
                                   name='fiscal_credential_provider_valid'),
            # A version that no longer runs keeps no secret.
            models.CheckConstraint(condition=models.Q(status__in=['draft', 'active']) | models.Q(sealed_secrets=''),
                                   name='fiscal_credential_ended_without_secrets'),
        ]

    def __str__(self):
        return f'{self.company_id}:{self.environment}:v{self.version}:{self.status}'


class MeasurementContext(models.Model):
    """
    ANALYTICS-MARKETING — what a buyer's browser ACCEPTED and how the measurement
    providers know it, at the moment they started paying.

    Written when a checkout starts and read once, when the gateway confirms the
    payment: it is what lets the server send the purchase to Google, Meta or
    TikTok — and what forbids it. Refusing in the browser is refusing here.

    TEMPORARY, AND AS SMALL AS THE CONSENT. No row at all for a buyer who accepted
    nothing. The address and the browser's user agent are stored only with
    marketing consent (Meta and TikTok are the ones that take them). The row is
    deleted as soon as every conversion of the order reached a final state, and
    by `send_pending_conversions` after a week in any case.

    It carries nothing about the PERSON: no name, e-mail, phone or document.
    """

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name='measurement_context')
    analytics = models.BooleanField(default=False)
    marketing = models.BooleanField(default=False)
    ga_client_id = models.CharField(max_length=64, blank=True)
    ga_session_id = models.CharField(max_length=32, blank=True)
    fbp = models.CharField(max_length=128, blank=True)
    fbc = models.CharField(max_length=255, blank=True)
    ttp = models.CharField(max_length=128, blank=True)
    ttclid = models.CharField(max_length=255, blank=True)
    user_agent = models.CharField(max_length=400, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'order {self.order_id}: analytics={self.analytics} marketing={self.marketing}'


class ConversionDelivery(models.Model):
    """
    ANALYTICS-MARKETING — the outbox of conversions sent from the server.

        ONE SALE IS ONE CONVERSION PER PROVIDER.

    The row is written in the transaction that makes the order paid, so it is
    exactly as durable as the payment; the UNIQUE constraint is what makes a
    replayed notification, a second worker or a retry unable to produce a second
    one. `event_id` is the same value the browser uses for its own copy of the
    event: that is how Meta and TikTok discard the duplicate.

    It records WHAT KIND of failure happened and the provider's own code — never
    its message, which can quote the access token.
    """

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pendiente'
        SENDING = 'sending', 'Enviándose'
        SENT = 'sent', 'Enviada'
        FAILED = 'failed', 'Fallida'
        SKIPPED = 'skipped', 'Omitida'

    FINAL = (Status.SENT, Status.FAILED, Status.SKIPPED)

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='conversions')
    provider = models.CharField(max_length=32)
    event = models.CharField(max_length=32, default='purchase')
    event_id = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempt_count = models.PositiveIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    failure_kind = models.CharField(max_length=32, blank=True)
    provider_code = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['order', 'provider', 'event'], name='unique_conversion_per_order_provider_event'),
        ]

    def __str__(self):
        return f'{self.provider}:{self.event}:{self.order_id}:{self.status}'


class OrderRiskAssessment(models.Model):
    """
    CLIENT-SEC-01 · what the shop noticed about an online order, and what a
    person decided after looking.

    ADVICE, NOT A VERDICT. Nothing here cancels, refunds, or changes whether an
    order is paid; the one thing it can hold back — sending or handing over an
    order that is waiting for its review — is a company option that is off
    unless the company turns it on (`CompanySettings.hold_orders_pending_review`).

    WHAT IS KEPT, AND WHAT IS NOT. `signals` is a list of CODES
    (`order_risk.SIGNALS`): which rules noticed something, never the value that
    made them notice. No phone, no address, no document. `ip_hash` is a keyed
    hash of the address the order came from, good for one question — «is this
    the same origin as that other order?» — and for nothing else: the address
    itself is not stored, and neither is the browser.

    NO ROW MEANS «NOT ASSESSED»: a sale at the till, an order older than this
    table, or one whose assessment failed. It never means «low».
    """

    class Level(models.TextChoices):
        LOW = 'low', 'Bajo'
        MEDIUM = 'medium', 'Medio'
        HIGH = 'high', 'Alto'

    class ReviewStatus(models.TextChoices):
        NOT_REQUIRED = 'not_required', 'No requiere revisión'
        PENDING = 'pending', 'Por revisar'
        APPROVED = 'approved', 'Aprobado'
        REJECTED = 'rejected', 'Rechazado'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='order_risk_assessments')
    order = models.OneToOneField('store.Order', on_delete=models.PROTECT, related_name='risk_assessment')
    level = models.CharField(max_length=8, choices=Level.choices, default=Level.LOW)
    score = models.PositiveSmallIntegerField(default=0)
    signals = models.JSONField(default=list, blank=True)
    ip_hash = models.CharField(max_length=64, blank=True, default='')
    review_status = models.CharField(
        max_length=16, choices=ReviewStatus.choices, default=ReviewStatus.NOT_REQUIRED,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(fields=['company', 'review_status'], name='order_risk_review_idx'),
            models.Index(fields=['company', 'ip_hash', 'created_at'], name='order_risk_origin_idx'),
        ]

    def __str__(self):
        return f'pedido {self.order_id} · {self.level} ({self.review_status})'

    def save(self, *args, **kwargs):
        # The assessment is the order's company's, never somebody else's: the
        # panel and the app find it through the order, and so must every filter.
        if self.order_id is not None and self.order.company_id != self.company_id:
            raise ValueError('La evaluación tiene que ser de la empresa del pedido.')
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# DELIVERY-01 (base) — carriers, the buyer's address book, and the delivery
# record of an order. ADDITIVE: `Order` keeps its own delivery columns, and
# every document, e-mail and contract that read them still reads them.
# ---------------------------------------------------------------------------

class Carrier(models.Model):
    """
    A carrier ONE company works with: Shalom, Olva, the local motorcycle courier.

    A company's own list — nothing is seeded, and no carrier's name lives in the
    code. `kind` says how the goods reach the buyer: at the carrier's AGENCY,
    where the buyer collects them, or at the buyer's door (`courier`).

    `tracking_url_template` is where a waybill can be followed, with `{guia}`
    where the waybill number goes. https only, and no other placeholder: the
    result is shown to a buyer as a link.

    Deactivated, never deleted: orders name the carrier they left with.
    """

    class Kind(models.TextChoices):
        AGENCY = 'agency', 'Recojo en agencia'
        COURIER = 'courier', 'Entrega a domicilio'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='carriers')
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    tracking_url_template = models.CharField(max_length=300, blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [
            # «Shalom» and «SHALOM» are one carrier of a company.
            models.UniqueConstraint(
                models.functions.Lower('name'), 'company', name='unique_carrier_name_per_company_ci',
            ),
        ]

    def __str__(self):
        return f'{self.name} ({self.company_id})'


class CustomerAddress(models.Model):
    """
    One entry of a buyer's address book IN ONE COMPANY.

    It hangs from the buyer's `Customer` of that company, so two shops keep two
    books on one person and neither reads the other's. An entry is either an
    ADDRESS (a door) or an AGENCY (a carrier's office where the buyer collects),
    and says who receives there — who may be somebody other than the buyer.

    One default among a customer's ACTIVE entries, guaranteed by the database.
    Deactivated, never deleted. An order copies what it needs when it is made
    (`OrderDelivery`), so editing or removing an entry never rewrites an order.
    """

    class Kind(models.TextChoices):
        ADDRESS = 'address', 'Dirección'
        AGENCY = 'agency', 'Agencia'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='customer_addresses')
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='addresses')
    label = models.CharField(max_length=60, blank=True, default='')
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.ADDRESS)

    recipient_name = models.CharField(max_length=255)
    recipient_document_type = models.CharField(max_length=10, choices=DocumentType.choices, blank=True, default='')
    recipient_document_number = models.CharField(max_length=20, blank=True, default='')
    recipient_phone = models.CharField(max_length=30, blank=True, default='')

    address_line = models.CharField(max_length=300, blank=True, default='')
    district = models.CharField(max_length=100, blank=True, default='')
    city = models.CharField(max_length=100, blank=True, default='')
    department = models.CharField(max_length=100, blank=True, default='')
    reference = models.CharField(max_length=250, blank=True, default='')

    carrier = models.ForeignKey(Carrier, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    agency_name = models.CharField(max_length=120, blank=True, default='')
    agency_locality = models.CharField(max_length=120, blank=True, default='')

    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_default', 'pk']
        indexes = [models.Index(fields=['customer', 'is_active'], name='customer_address_book_idx')]
        constraints = [
            models.UniqueConstraint(
                fields=['customer'], condition=models.Q(is_default=True, is_active=True),
                name='one_default_address_per_customer',
            ),
        ]

    def __str__(self):
        return f'dirección {self.pk} · cliente {self.customer_id} ({self.kind})'

    def save(self, *args, **kwargs):
        # The book is the customer's company's: every filter finds it by both.
        if self.customer_id is not None and self.customer.company_id != self.company_id:
            raise ValueError('La dirección tiene que ser de la empresa de su cliente.')
        return super().save(*args, **kwargs)


class OrderDelivery(models.Model):
    """
    How ONE order is delivered, as a record of its own — the historical snapshot.

    Made with the order, from the order's own columns, and from then on it is
    where staff write what the order's columns never had: who receives, which
    carrier and agency, the freight, the waybill and where to follow it.

    WHAT IT IS NOT. It does not replace `Order.delivery_method` or the order's
    address columns: documents, e-mails and the checkout contracts read those,
    and nothing here changes them. And `freight_amount` is INFORMATION — what
    the carrier charges and who pays it — never part of an order's total.

    COPIES, NOT LINKS. `carrier_name` and the address fields are text copied
    here; `carrier` only says where the copy came from, and nothing points at
    the buyer's book. A carrier renamed or switched off, an address edited or
    removed from a buyer's book — the record of an order that already left
    says what it said.

    No row means the order has no delivery record: a sale at the till, or an
    order older than this table that had no delivery method.
    """

    class Mode(models.TextChoices):
        PICKUP_STORE = 'pickup_store', 'Recojo en tienda'
        LOCAL_DELIVERY = 'local_delivery', 'Delivery local'
        NATIONAL_ADDRESS = 'national_address', 'Envío nacional a domicilio'
        AGENCY_PICKUP = 'agency_pickup', 'Recojo en agencia'

    class FreightPaidBy(models.TextChoices):
        CUSTOMER_AT_DESTINATION = 'customer_at_destination', 'El cliente, al recibir'
        STORE = 'store', 'La tienda'

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='order_deliveries')
    order = models.OneToOneField('store.Order', on_delete=models.PROTECT, related_name='delivery_record')
    mode = models.CharField(max_length=20, choices=Mode.choices, blank=True, default='')

    recipient_name = models.CharField(max_length=255, blank=True, default='')
    recipient_document_type = models.CharField(max_length=10, choices=DocumentType.choices, blank=True, default='')
    recipient_document_number = models.CharField(max_length=20, blank=True, default='')
    recipient_phone = models.CharField(max_length=30, blank=True, default='')

    address_line = models.CharField(max_length=300, blank=True, default='')
    district = models.CharField(max_length=100, blank=True, default='')
    city = models.CharField(max_length=100, blank=True, default='')
    department = models.CharField(max_length=100, blank=True, default='')
    reference = models.CharField(max_length=250, blank=True, default='')

    carrier = models.ForeignKey(Carrier, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    carrier_name = models.CharField(max_length=80, blank=True, default='')
    agency_name = models.CharField(max_length=120, blank=True, default='')
    agency_locality = models.CharField(max_length=120, blank=True, default='')

    freight_amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal('0'))],
    )
    freight_paid_by = models.CharField(max_length=30, choices=FreightPaidBy.choices, blank=True, default='')
    waybill_number = models.CharField(max_length=60, blank=True, default='')
    tracking_code = models.CharField(max_length=80, blank=True, default='')
    tracking_url = models.CharField(max_length=500, blank=True, default='')
    # Whose link that is. False: DERIVED from the carrier's page and the
    # waybill, so it moves with them and is empty without them. True: somebody
    # TYPED it, and only typing it again changes it.
    tracking_url_typed = models.BooleanField(default=False)
    shipped_at = models.DateTimeField(null=True, blank=True)

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'entrega del pedido {self.order_id} ({self.mode or "sin modalidad"})'

    def save(self, *args, **kwargs):
        if self.order_id is not None and self.order.company_id != self.company_id:
            raise ValueError('La entrega tiene que ser de la empresa del pedido.')
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# DEVICE-COMMERCE-01 · DC2 — models, options and variants
# ---------------------------------------------------------------------------
#
# A MODEL GROUPS PRODUCTS; IT HOLDS NO STOCK. «iPhone 16» is a `ProductModel`;
# «iPhone 16 256 GB Negro» and «iPhone 16 128 GB Azul (seminuevo)» are
# `Product`s that point at it and name their options. Every rule of stock,
# price, Kardex, cart, POS and fiscal lines keeps reading the product, so a
# variant is sold, counted and invoiced exactly like any other article.
#
# EVERYTHING BELONGS TO ONE COMPANY. Options and grades are the company's own
# words: nothing here knows a brand, a model name or a colour of anybody's.

_SWATCH_HEX = re.compile(r'^#[0-9A-Fa-f]{6}$')


def validate_swatch_hex(value):
    from django.core.exceptions import ValidationError

    if value and not _SWATCH_HEX.match(value):
        raise ValidationError('El color se escribe como #RRGGBB (por ejemplo, #1F2937).')


class ProductModel(models.Model):
    """One model of the catalogue («modelo»), offered as several variants."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='product_models')
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, related_name='product_models',
    )
    name = models.CharField(max_length=160)
    #: CATALOG-COMMERCIAL-01 · A1b (DEC-CATALOG-NAME-01): `name` folded — lower case, no accents, one
    #: space between words — so «iPhone  17» and «IPHONE 17» are ONE model of a company. Written by
    #: `save()` from `name`, never by hand. Empty (db_default) or stale only for a row an OLDER release
    #: inserted or renamed on this schema (a bulk `update()` such as publish/hide does not touch it either):
    #: the partial UNIQUE leaves blank rows out, `check_model_names` lists blank and stale rows and `--fill`
    #: repairs them (the runbook step after any such window).
    normalized_name = models.CharField(max_length=160, blank=True, default='', db_default='', db_index=True)
    slug = models.SlugField(max_length=120)
    description = models.TextField(blank=True, default='')
    #: The model's cover for lists; each variant shows its own gallery.
    image_url = models.CharField(max_length=500, blank=True, default='', validators=[validate_asset_url])
    is_published_online = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    #: CATALOG-REFERENCE-01 · PR E: the company shows this model first in the public list (then `sort_order`).
    #: False for every model before PR E (db_default), so a company that never marks one sees the same order.
    is_featured = models.BooleanField(default=False, db_default=False)
    #: VARIANT-SAFE-01: False = the company no longer offers this model: it leaves the public shop (its list and its
    #: page). Its variants keep their own state. True for every model before (db_default), so nothing changes.
    is_active = models.BooleanField(default=True, db_default=True)
    #: CATALOG-REFERENCE-01 · PR B: the `ReferenceModel.key` this model was imported from (or linked to), so a
    #: re-import finds it even after the company renamed it. '' = not linked (every model before PR B). Written
    #: only by `catalog_reference_import`; never shown to the public.
    reference_key = models.CharField(max_length=64, blank=True, default='', db_default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'name', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'slug'], name='unique_product_model_slug_per_company'),
            models.UniqueConstraint(
                fields=['company', 'normalized_name'], condition=~models.Q(normalized_name=''),
                name='unique_product_model_normalized_name_per_company',
            ),
            models.UniqueConstraint(
                fields=['company', 'reference_key'], condition=~models.Q(reference_key=''),
                name='unique_product_model_reference_key_per_company',
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.category_id and self.company_id and self.category.company_id != self.company_id:
            raise ValidationError({'category': 'La categoría no pertenece a la empresa de este modelo.'})

    def save(self, *args, **kwargs):
        from .device_catalog import CatalogError, model_name_holder, normalize_model_name

        self.clean()
        if len(normalize_model_name(self.name, limit=None)) > 160:
            raise CatalogError('El nombre del modelo admite hasta 160 caracteres.', field='name')
        self.normalized_name = normalize_model_name(self.name)
        # Every write holds the rule, including the first save of a row the previous release left without
        # a key: if ANOTHER model of the company folds equal (keyed, or blank and folded here), this save is
        # refused naming it. Nothing is renamed, merged or deleted by code; a person decides.
        holder = model_name_holder(self.company_id, self.name, exclude_pk=self.pk)
        if holder is not None:
            raise CatalogError(
                f'Ya existe el modelo «{holder.name}»: los nombres se comparan sin mayúsculas, acentos ni espacios '
                'de más. Usa ese modelo o elige otro nombre.', field='name', code='duplicate')
        if kwargs.get('update_fields') is not None and 'normalized_name' not in kwargs['update_fields']:
            # Whatever the caller saves, the key goes with it (a row the previous release left blank or stale).
            kwargs['update_fields'] = list(kwargs['update_fields']) + ['normalized_name']
        return super().save(*args, **kwargs)


class VariantAttribute(models.Model):
    """What variants of a model differ by, in the company's words («Capacidad», «Color»)."""

    KIND_TEXT = 'text'
    KIND_COLOR = 'color'
    KIND_CHOICES = [(KIND_TEXT, 'Texto'), (KIND_COLOR, 'Color')]

    # CATALOG-COMMERCIAL-01 · A1 — WHAT the attribute means, so the catalogue
    # (and, later, the text recogniser) can tell a capacity from a colour or a
    # region whatever the company calls it. A closed technical vocabulary that
    # names no maker and no shop: the VALUES («256 GB», «J/A») stay the
    # company's own options. At most one attribute per role per company,
    # except `other`, which is free.
    ROLE_CAPACITY = 'capacity'
    ROLE_COLOR = 'color'
    ROLE_SIM = 'sim'
    ROLE_REGION = 'region'
    ROLE_OTHER = 'other'
    ROLE_CHOICES = [
        (ROLE_CAPACITY, 'Capacidad'), (ROLE_COLOR, 'Color'), (ROLE_SIM, 'SIM'),
        (ROLE_REGION, 'Región'), (ROLE_OTHER, 'Otro'),
    ]
    #: The order the roles read in (a purchase page, the palette screen, a name).
    ROLE_ORDER = (ROLE_CAPACITY, ROLE_COLOR, ROLE_SIM, ROLE_REGION, ROLE_OTHER)

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='variant_attributes')
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=8, choices=KIND_CHOICES, default=KIND_TEXT)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=ROLE_OTHER, db_default=ROLE_OTHER)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'name', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'name'], name='unique_variant_attribute_per_company'),
            models.UniqueConstraint(
                fields=['company', 'role'], condition=~models.Q(role='other'),
                name='unique_variant_attribute_role_per_company',
            ),
        ]

    def __str__(self):
        return self.name


class VariantOption(models.Model):
    """One value of an attribute («256 GB», «Azul»). A colour carries its swatch."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='variant_options')
    attribute = models.ForeignKey(VariantAttribute, on_delete=models.PROTECT, related_name='options')
    label = models.CharField(max_length=60)
    sort_order = models.PositiveIntegerField(default=0)
    swatch_hex = models.CharField(max_length=7, blank=True, default='', validators=[validate_swatch_hex])
    #: CATALOG FASE 1.2 · Y: the swatch is an APPROXIMATION a person chose, pending commercial validation (never an
    #: official code). Said only in the panel; the shop draws the colour and says nothing of it.
    swatch_is_approximate = models.BooleanField(default=False, db_default=False)
    #: CATALOG-REFERENCE-01 · PR B: `<role>:<ReferenceOption.key>` of the reference option this one IS, so a
    #: re-import reuses it even after the company renamed it (D-REF-3). '' = not linked.
    reference_key = models.CharField(max_length=80, blank=True, default='', db_default='')

    class Meta:
        ordering = ['sort_order', 'label', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['attribute', 'label'], name='unique_variant_option_per_attribute'),
            models.UniqueConstraint(
                fields=['company', 'attribute', 'reference_key'], condition=~models.Q(reference_key=''),
                name='unique_variant_option_reference_key_per_attribute',
            ),
        ]

    def __str__(self):
        return self.label

    def clean(self):
        from django.core.exceptions import ValidationError

        validate_swatch_hex(self.swatch_hex)
        if self.attribute_id and self.company_id and self.attribute.company_id != self.company_id:
            raise ValidationError({'attribute': 'El atributo no pertenece a la empresa de esta opción.'})

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class ProductVariantOption(models.Model):
    """
    «This product is the 256 GB one.» One option PER ATTRIBUTE per product.

    `attribute` repeats `option.attribute` on purpose: it is what lets the
    database refuse a product with two capacities.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    # VARIANT-SAFE-01: CASCADE ON PURPOSE. These rows ARE the variant (its options), with no meaning of their own;
    # `variant_lifecycle.delete_variant` deletes them explicitly, inside its transaction and under the product's
    # lock, before the product. Deleting a `Product` any other way is closed (Django admin, the API, the guard test).
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='variant_options')
    attribute = models.ForeignKey(VariantAttribute, on_delete=models.PROTECT, related_name='+')
    option = models.ForeignKey(VariantOption, on_delete=models.PROTECT, related_name='product_links')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['product', 'attribute'], name='unique_variant_attribute_per_product'),
        ]

    def save(self, *args, **kwargs):
        if not (self.product.company_id == self.company_id == self.option.company_id
                and self.option.attribute_id == self.attribute_id):
            raise ValueError('El producto, la opción y su atributo tienen que ser de la misma empresa.')
        return super().save(*args, **kwargs)


class ModelOption(models.Model):
    """
    CATALOG-COMMERCIAL-01 · A1 — «This model admits this option»: the PALETTE
    of a model (ADR §5.7, decision 1). The set of rows of one model says which
    capacities, colours, SIM types and regions its variants may combine; a
    model with no rows has no palette and accepts any option of the company,
    as before.

    Written ONLY by `model_palette` (`set_palette`, `add_to_palette`; its `sort_order` by
    `set_option_order`, PR E). Deleting a row never touches
    a variant that already uses the option: it is reported as outside the
    palette, never rewritten (history is kept, ADR §5).
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    model = models.ForeignKey(ProductModel, on_delete=models.CASCADE, related_name='palette')
    option = models.ForeignKey(VariantOption, on_delete=models.PROTECT, related_name='model_links')
    #: CATALOG-REFERENCE-01 · PR E: the place of this option among the model's options of the same attribute
    #: (e.g. its colours), 1-based; 0 = not placed (every row before PR E, and one added after an order was
    #: saved): those follow the placed ones in the company's own order. Written only by
    #: `model_palette.set_option_order`.
    sort_order = models.PositiveIntegerField(default=0, db_default=0)
    #: CATALOG FASE 1.2 · Y: this MODEL's own swatch for this colour (a company colour is shared by every model and
    #: generation that has it). '' = the company's (`VariantOption.swatch_hex`). Written only by
    #: `model_palette.set_model_swatch`; resolved by `device_catalog.resolved_swatch`.
    swatch_hex = models.CharField(max_length=7, blank=True, default='', db_default='',
                                  validators=[validate_swatch_hex])
    #: That swatch is an approximation pending commercial validation (panel only). False whenever `swatch_hex` is ''.
    swatch_is_approximate = models.BooleanField(default=False, db_default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['model', 'option'], name='unique_model_option_per_model'),
        ]
        indexes = [
            models.Index(fields=['company', 'model'], name='model_option_company_model_idx'),
        ]

    def save(self, *args, **kwargs):
        if not (self.model.company_id == self.company_id == self.option.company_id):
            raise ValueError('El modelo y la opción tienen que ser de la misma empresa.')
        validate_swatch_hex(self.swatch_hex)
        return super().save(*args, **kwargs)


class ModelOptionExclusion(models.Model):
    """
    CATALOG-REFERENCE-01 · PR B — «In this model these two options of the palette never go together» (a SIM
    type that does not exist in a region). One row per unordered pair, stored with `option_a < option_b`.

    The palette is still a flat set; the exclusions take impossible pairs out of it. A model without rows
    behaves exactly as before. Read by `model_palette.check_variant` and `payload`; written ONLY by
    `model_palette.add_exclusions` (options of the model's palette, of two different attributes, one company).
    A variant that already is an excluded combination is never rewritten.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    model = models.ForeignKey(ProductModel, on_delete=models.CASCADE, related_name='option_exclusions')
    option_a = models.ForeignKey(VariantOption, on_delete=models.CASCADE, related_name='+')
    option_b = models.ForeignKey(VariantOption, on_delete=models.CASCADE, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['model', 'option_a', 'option_b'], name='unique_model_option_exclusion'),
            models.CheckConstraint(condition=models.Q(option_a__lt=models.F('option_b')),
                                   name='model_option_exclusion_ordered_pair'),
        ]

    def save(self, *args, **kwargs):
        if not (self.model.company_id == self.company_id == self.option_a.company_id == self.option_b.company_id):
            raise ValueError('El modelo y las opciones tienen que ser de la misma empresa.')
        return super().save(*args, **kwargs)


class ModelFinishImage(models.Model):
    """
    CATALOG-REFERENCE-01 · PR C (D-C-1) — one picture of a REAL FINISH: a model in one colour.

    Every variant of that colour (any capacity, SIM or region) shows these pictures when it has none of its own,
    so a photo is uploaded once per finish, not once per variant. A finish without pictures shows the neutral
    «Imagen pendiente» marker on the shop — never another colour's photo, never the model's cover.

    Like `ProductImage`, THE ROW IS NOT THE FILE: the pixels (and where they come from, their licence) are a
    `StorefrontImage`; `image_url` holds its address, so the reference sweep counts this slot without knowing it.
    Written ONLY by `finish_media`.
    """

    #: CATALOG FASE 1.2 · Y: which view of the object the picture is. '' = not said (every picture before 0185).
    VIEW_MAIN = 'main'
    VIEW_FRONT = 'front'
    VIEW_BACK = 'back'
    VIEW_SIDE = 'side'
    VIEW_OTHER = 'other'
    VIEW_CHOICES = [
        (VIEW_MAIN, 'Principal'),
        (VIEW_FRONT, 'Frontal'),
        (VIEW_BACK, 'Posterior'),
        (VIEW_SIDE, 'Lateral'),
        (VIEW_OTHER, 'Otra'),
    ]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    model = models.ForeignKey(ProductModel, on_delete=models.CASCADE, related_name='finish_images')
    color_option = models.ForeignKey(VariantOption, on_delete=models.PROTECT, related_name='finish_images')
    image_url = models.CharField(max_length=255, validators=[validate_asset_url])
    #: For people who do not see the picture. Empty means «<model> <colour>».
    alt_text = models.CharField(max_length=160, blank=True, default='')
    view = models.CharField(max_length=8, choices=VIEW_CHOICES, blank=True, default='', db_default='')
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    sort_order = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'id']
        indexes = [models.Index(fields=['company', 'model'], name='finish_image_company_model_idx')]
        constraints = [
            models.UniqueConstraint(
                fields=['model', 'color_option'], condition=models.Q(is_primary=True),
                name='one_primary_finish_image_per_colour',
            ),
        ]

    def __str__(self):
        return f'{self.model_id}:{self.color_option_id}:{self.sort_order}'

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (self.model.company_id == self.company_id == self.color_option.company_id):
            raise ValidationError({'color_option': 'El modelo, el color y la imagen tienen que ser de la misma empresa.'})
        if self._state.adding:
            # Checked when the picture is PLACED, never again: an attribute whose role or kind changes later, or a
            # colour taken out of the palette, keeps its pictures editable, reorderable and removable.
            from .finish_media import colour_attribute_ids

            if self.color_option.attribute_id not in colour_attribute_ids(self.company_id):
                raise ValidationError({'color_option': 'Esa opción no es un color.'})
            # A model with a palette admits only its colours.
            palette = ModelOption.objects.filter(model_id=self.model_id)
            if palette.exists() and not palette.filter(option_id=self.color_option_id).exists():
                raise ValidationError({'color_option': 'Ese color no está entre las opciones de este modelo.'})

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class AccessoryCompatibility(models.Model):
    """
    P2 · F3 — «This accessory fits this model», in the order the shop shows them.

    An accessory is a `Product` WITHOUT `product_model` (see `Product.product_model`): a variant
    is a device, never an accessory. The model, the accessory and the row belong to ONE company.
    Written ONLY by `accessory_compat.set_for_model` (whole ordered list, audited). The public
    page reads it through `accessory_compat.for_model_public`, which shows only what the shop sells.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    model = models.ForeignKey(ProductModel, on_delete=models.CASCADE, related_name='accessory_links')
    # VARIANT-SAFE-01: PROTECT — a configured compatibility is commercial data (`variant_lifecycle` blocker).
    accessory = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='compatible_model_links')
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['model', 'accessory'], name='unique_accessory_per_model'),
        ]
        indexes = [
            models.Index(fields=['company', 'model'], name='accessory_compat_company_idx'),
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        if not (self.model.company_id == self.company_id == self.accessory.company_id):
            raise ValidationError('El modelo y el accesorio tienen que ser de la misma empresa.')
        if self.accessory.product_model_id is not None:
            raise ValidationError({'accessory': 'Una variante de un modelo es un equipo, no un accesorio.'})

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class CatalogAlias(models.Model):
    """
    CATALOG-COMMERCIAL-01 · A2 (DEC-CATALOG-ALIAS-01) — how a SUPPLIER writes something of THIS
    company's catalogue: «IPH» for a word of the model names, «IPH 17 PM» for a whole model, «LLA» for
    the region option «LL/A». One alias, one meaning per company and scope.

      * `model_word` — one word of a model name → `replacement` (one folded word). Applied only when the
                       exact name finds nothing: an exact name is never re-read through an alias.
      * `model`      — a whole model name → `model`.
      * `option`     — an option text → `option` (any role); it resolves inside the model's palette.

    Written ONLY by `catalog_aliases` (explicit, audited, `products.manage`). Reading a list, a file or a
    pasted text never writes here, and never creates a model, an option, a variant, an offer or stock.
    `alias_key` is `configuration_resolver.phrase_key(alias)`: folded (no case, no accents) and tokenised
    the way the resolver reads a text. Deleting the target deletes the alias: an alias has no meaning
    without it (nothing deletes options or models today).
    """

    SCOPE_MODEL_WORD = 'model_word'
    SCOPE_MODEL = 'model'
    SCOPE_OPTION = 'option'
    SCOPE_CHOICES = [
        (SCOPE_MODEL_WORD, 'Palabra del nombre del modelo'), (SCOPE_MODEL, 'Modelo'), (SCOPE_OPTION, 'Opción'),
    ]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    scope = models.CharField(max_length=12, choices=SCOPE_CHOICES)
    alias = models.CharField(max_length=60)
    alias_key = models.CharField(max_length=60)
    model = models.ForeignKey(ProductModel, null=True, blank=True, on_delete=models.CASCADE, related_name='aliases')
    option = models.ForeignKey(VariantOption, null=True, blank=True, on_delete=models.CASCADE, related_name='aliases')
    replacement = models.CharField(max_length=60, blank=True, default='')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['scope', 'alias_key', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'scope', 'alias_key'], name='unique_catalog_alias_per_scope'),
            models.CheckConstraint(condition=~models.Q(alias_key=''), name='catalog_alias_key_not_blank'),
            models.CheckConstraint(
                condition=(
                    models.Q(scope='model', model__isnull=False, option__isnull=True, replacement='')
                    | models.Q(scope='option', option__isnull=False, model__isnull=True, replacement='')
                    | (models.Q(scope='model_word', model__isnull=True, option__isnull=True)
                       & ~models.Q(replacement=''))
                ),
                name='catalog_alias_target_matches_scope',
            ),
        ]

    def __str__(self):
        return self.alias

    def save(self, *args, **kwargs):
        target = self.model if self.model_id else (self.option if self.option_id else None)
        if target is not None and target.company_id != self.company_id:
            raise ValueError('El alias y su destino tienen que ser de la misma empresa.')
        return super().save(*args, **kwargs)


class ReferenceModel(models.Model):
    """
    CATALOG-REFERENCE-01 · PR B — one model of the manufacturers' REFERENCE catalogue (ADR §4, AGENTS §2 second
    exception). PLATFORM data: no company, read-only for tenants. Written ONLY by `catalog_reference_load` (the
    `load_reference_catalog` command, audited), from a file of `backend/catalog_reference/` that
    `catalog_reference.validate` accepted. Every name lives in that file, never in code.

    `sim_entries` keeps the file's `sim` entries as they are, each with the region key derived from its text
    (`catalog_reference.region_key`): each entry is one SIM × region pair that EXISTS for this model, and the
    importer excludes every other pair. A row that left the file is never deleted: `in_dataset` goes False and the
    load reports it as a candidate to retire.
    """

    COMPLETENESS_CHOICES = [('complete', 'Completo'), ('partial', 'Parcial'), ('pending_review', 'Pendiente de revisión')]

    key = models.SlugField(max_length=64, unique=True)
    manufacturer = models.CharField(max_length=60)
    family = models.CharField(max_length=60)
    name = models.CharField(max_length=160)
    line = models.CharField(max_length=20)
    generation = models.CharField(max_length=40)
    announced = models.DateField(null=True, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    completeness = models.CharField(max_length=16, choices=COMPLETENESS_CHOICES)
    missing = models.JSONField(default=list, blank=True)
    sources = models.JSONField(default=list)
    verified_at = models.DateField()
    dataset_version = models.CharField(max_length=40)
    notes = models.TextField(blank=True, default='')
    sim_entries = models.JSONField(default=list, blank=True)
    in_dataset = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['manufacturer', 'family', 'sort_order', 'key']

    def __str__(self):
        return self.name


class ReferenceOption(models.Model):
    """
    One value a reference model is offered in: a capacity, a colour, a SIM type or a region group. `role` is the
    vocabulary of `VariantAttribute.ROLE_*`; `key` is stable within the role (a capacity `<n>gb`, the file's colour
    and SIM keys, a region key derived from its text). `official` keeps the exact strings of the source (a colour's
    en / es-419 / es-ES names; a SIM's configuration texts; a region's full texts). PLATFORM data, as `ReferenceModel`.
    """

    model = models.ForeignKey(ReferenceModel, on_delete=models.CASCADE, related_name='options')
    role = models.CharField(max_length=10, choices=VariantAttribute.ROLE_CHOICES)
    key = models.SlugField(max_length=64)
    label_en = models.CharField(max_length=120)
    label_es = models.CharField(max_length=120)
    official = models.JSONField(default=dict, blank=True)
    capacity_gb = models.PositiveIntegerField(null=True, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    in_dataset = models.BooleanField(default=True)

    class Meta:
        ordering = ['model', 'role', 'sort_order', 'key']
        constraints = [
            models.UniqueConstraint(fields=['model', 'role', 'key'], name='unique_reference_option_per_model'),
        ]

    def __str__(self):
        return f'{self.role}:{self.key}'

    @property
    def reference_key(self) -> str:
        """What a company's `VariantOption.reference_key` holds for this option (shared by every model)."""
        return f'{self.role}:{self.key}'


class ReferenceModelNumber(models.Model):
    """A model number of a reference model and the regions the source gives it ('' when it gives none)."""

    model = models.ForeignKey(ReferenceModel, on_delete=models.CASCADE, related_name='model_numbers')
    number = models.CharField(max_length=20)
    regions = models.TextField(blank=True, default='')
    sort_order = models.PositiveIntegerField(default=0)
    in_dataset = models.BooleanField(default=True)

    class Meta:
        ordering = ['model', 'sort_order', 'number']
        constraints = [
            models.UniqueConstraint(fields=['model', 'number'], name='unique_reference_model_number'),
        ]

    def __str__(self):
        return self.number


class CosmeticGrade(models.Model):
    """
    A step of the company's own scale for how a used device LOOKS («Como nuevo»,
    «Muy bueno»…). Independent from its battery. No scale is written into a
    company that exists: `seed_cosmetic_grades` offers the default to whoever
    asks for it, and a new company gets it at its bootstrap.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='cosmetic_grades')
    code = models.SlugField(max_length=40)
    label = models.CharField(max_length=60)
    description = models.CharField(max_length=300, blank=True, default='')
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'label', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'], name='unique_cosmetic_grade_per_company'),
        ]

    def __str__(self):
        return self.label


class UnitPhoto(models.Model):
    """
    A PUBLIC picture of one device (a used phone's real photos).

    Same pipeline as a product gallery (`storefront_media`: re-encoded from
    pixels, owned by one company, swept when nothing shows it). Never the
    private evidence store: these are meant to be seen by anybody.
    """

    # UNIT-PHOTO-02 — which side of THIS device the photo shows. `defect` carries `defect_note` (what is seen).
    VIEW_MAIN = 'main'
    VIEW_FRONT = 'front'
    VIEW_BACK = 'back'
    VIEW_LEFT = 'left'
    VIEW_RIGHT = 'right'
    VIEW_TOP = 'top'
    VIEW_BOTTOM = 'bottom'
    VIEW_DEFECT = 'defect'
    VIEW_OTHER = 'other'
    VIEW_CHOICES = [
        (VIEW_MAIN, 'Principal'),
        (VIEW_FRONT, 'Frontal'),
        (VIEW_BACK, 'Posterior'),
        (VIEW_LEFT, 'Lateral izquierdo'),
        (VIEW_RIGHT, 'Lateral derecho'),
        (VIEW_TOP, 'Borde superior'),
        (VIEW_BOTTOM, 'Borde inferior'),
        (VIEW_DEFECT, 'Defecto'),
        (VIEW_OTHER, 'Otra'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='+')
    unit = models.ForeignKey('store.StockUnit', on_delete=models.CASCADE, related_name='photos')
    image_url = models.CharField(max_length=255, validators=[validate_asset_url])
    alt_text = models.CharField(max_length=160, blank=True, default='')
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    sort_order = models.PositiveIntegerField(default=0)
    view = models.CharField(max_length=8, choices=VIEW_CHOICES, default=VIEW_OTHER, db_default=VIEW_OTHER)
    #: What a `defect` photo shows («Rayón en la esquina superior»). Read by the buyer. Empty on any other view.
    defect_note = models.CharField(max_length=160, blank=True, default='', db_default='')
    #: The photo a card, a cart line and an order line show first. At most one per device (constraint below).
    is_primary = models.BooleanField(default=False, db_default=False)
    #: «Confirmo que esta foto es de este equipo exacto»: who said it and when. Both empty = not attested, and an
    #: unattested photo is never public (`unit_media.public_photos_q`). A replaced file clears it.
    attested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    attested_at = models.DateTimeField(null=True, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # MEDIA-OPT-01 · C+D — what the sold-device photo policy did to THIS photo's file (`used_photo_retention`): the
    # file as uploaded, a compact copy after the sale, or the history thumbnail of the primary photo after the term.
    STAGE_ORIGINAL = 'original'
    STAGE_COMPACT = 'compact'
    STAGE_THUMBNAIL = 'thumbnail'
    STAGE_CHOICES = [(STAGE_ORIGINAL, 'Original'), (STAGE_COMPACT, 'Compacta'), (STAGE_THUMBNAIL, 'Miniatura')]
    retention_stage = models.CharField(max_length=10, choices=STAGE_CHOICES, default=STAGE_ORIGINAL,
                                       db_default=STAGE_ORIGINAL)
    #: Bytes of the file as uploaded, written the first time the policy replaces it. NULL = never replaced.
    original_byte_size = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        indexes = [models.Index(fields=['company', 'unit'])]
        constraints = [
            models.UniqueConstraint(fields=['unit'], condition=models.Q(is_primary=True),
                                    name='unit_photo_one_primary_per_unit'),
        ]

    def save(self, *args, **kwargs):
        if self.unit.company_id != self.company_id:
            raise ValueError('La foto y el equipo son de empresas distintas.')
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# DEVICE-COMMERCE-01 · DC3 — suppliers and «bajo pedido»
# ---------------------------------------------------------------------------

class Supplier(models.Model):
    """
    Who the shop buys from, per company. Never deleted once it has an offer
    (PROTECT): it is switched off (`is_active`). The document is optional and,
    when given, validated like a customer's (`identity_validation`).
    """

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='suppliers')
    name = models.CharField(max_length=200)
    document_type = models.CharField(max_length=10, choices=DocumentType.choices, blank=True, default='')
    document_number = models.CharField(max_length=20, blank=True, default='')
    contact_name = models.CharField(max_length=150, blank=True, default='')
    phone = models.CharField(max_length=30, blank=True, default='')
    email = models.EmailField(blank=True, default='')
    notes = models.TextField(max_length=1000, blank=True, default='')
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'pk']
        constraints = [
            # The weekly file names a supplier by its name: one name, one supplier.
            models.UniqueConstraint(Lower('name'), 'company', name='unique_supplier_name_per_company'),
        ]

    def __str__(self):
        return self.name


class SupplierOffer(models.Model):
    """
    What a supplier offers of ONE sellable variant (a `Product`), for a while.

    `commercial_price` is what the shop CHARGES for it sold on order — frozen
    on the order line at checkout. `agreed_cost` is what the shop pays the
    supplier (only `costs.view` sees or writes it; NULL = not stated).
    `confirmed_quantity` is the cap the supplier confirmed: NULL = not
    confirmed, and an unconfirmed offer sells nothing. `committed_quantity`
    is what paid orders took from it; the database refuses more than the cap.
    Valid from `valid_from` through `valid_until` (both included, the shop's
    days). Never deleted once an order names it (PROTECT): deactivated, with
    its history in the audit trail.
    """

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='supplier_offers')
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='offers')
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='supplier_offers')
    agreed_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    commercial_price = models.DecimalField(max_digits=10, decimal_places=2)
    confirmed_quantity = models.PositiveIntegerField(null=True, blank=True)
    committed_quantity = models.PositiveIntegerField(default=0, db_default=0)
    #: INV-SNAPSHOT-01 — whether the supplier stated how many are left. False: the
    #: availability is not confirmed — nothing more sells (`valid_offer_q`), while what
    #: was already committed keeps its course (`confirmed_quantity` then equals it).
    availability_confirmed = models.BooleanField(default=True, db_default=True)
    valid_from = models.DateField()
    valid_until = models.DateField()
    lead_time_days = models.PositiveSmallIntegerField()
    is_active = models.BooleanField(default=True)
    deactivated_reason = models.CharField(max_length=200, blank=True, default='')
    #: B0 (docs/adr-catalog-commercial.md §7) — the supplier's last DECLARATION registered by a list:
    #: the quantity it stated (NULL with a date = «sin cantidad»), the date of its message, and what
    #: this offer had committed at that message's cut-off. A list that repeats it (same quantity,
    #: message not later) changes nothing: what was sold since is never put back on sale.
    last_declared_quantity = models.PositiveIntegerField(null=True, blank=True)
    declared_message_date = models.DateField(null=True, blank=True)
    committed_at_declaration = models.PositiveIntegerField(null=True, blank=True)
    #: B0 — the last VERIFIABLE confirmation: a later message, changed content or an operator's
    #: explicit, audited confirmation. Never an identical re-paste.
    last_confirmed_at = models.DateTimeField(null=True, blank=True)
    last_confirmed_job = models.ForeignKey('store.BulkImportJob', null=True, blank=True, on_delete=models.SET_NULL,
                                           related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-valid_until', 'pk']
        indexes = [models.Index(fields=['company', 'product', 'is_active'])]
        constraints = [
            # A commitment needs a confirmed quantity that covers it. Spelled with
            # `isnull=False` on purpose: `NULL >= 1` is NULL, and a CHECK lets NULL
            # pass — an unconfirmed offer could otherwise hold a commitment.
            models.CheckConstraint(
                condition=models.Q(committed_quantity=0) | models.Q(
                    confirmed_quantity__isnull=False, confirmed_quantity__gte=models.F('committed_quantity')),
                name='supplier_offer_never_overcommitted',
            ),
            # A confirmed availability always has a quantity; no quantity is never «confirmed».
            models.CheckConstraint(
                condition=models.Q(confirmed_quantity__isnull=False) | models.Q(availability_confirmed=False),
                name='supplier_offer_confirmed_has_quantity',
            ),
            models.CheckConstraint(
                condition=models.Q(valid_until__gte=models.F('valid_from')),
                name='supplier_offer_valid_window',
            ),
            # ONE offer per key (the Excel's key): two previews of one file, or two
            # people applying at once, never double what can be sold on order.
            models.UniqueConstraint(
                fields=['company', 'supplier', 'product', 'valid_from', 'valid_until'],
                name='unique_supplier_offer_window',
            ),
        ]

    @property
    def remaining(self) -> int:
        if self.confirmed_quantity is None or not self.availability_confirmed:
            return 0
        return max(self.confirmed_quantity - self.committed_quantity, 0)

    def save(self, *args, **kwargs):
        # No stated quantity is never a confirmed availability, whoever creates the row.
        if self.confirmed_quantity is None:
            self.availability_confirmed = False
        super().save(*args, **kwargs)

    @property
    def remaining_known(self):
        """What is left to sell, or None when the supplier did not confirm it — never shown as 0."""
        return self.remaining if self.availability_confirmed and self.confirmed_quantity is not None else None

    def __str__(self):
        return f'{self.supplier} · {self.product} ({self.valid_from}–{self.valid_until})'


class InventoryAISettings(models.Model):
    """
    INV-SWITCH-01 — whether a company lets its inventory imports use AI. Off
    until an administrator with the whole company in scope turns it on; even
    on, `store.inventory_ai.decide` still asks the platform switch, the person,
    the provider and its quota. A row exists only once someone changed it.
    """

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='inventory_ai_settings')
    enabled = models.BooleanField(default=False)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'InventoryAISettings[{self.company_id}] enabled={self.enabled}'


class InventoryAIUsage(models.Model):
    """
    INV-AI-01 — one call to an AI provider: who, when, how much text, whether
    it worked and what it cost. Never the text itself. Quotas, the monthly
    budget and the circuit breaker are counted from these rows.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='inventory_ai_usage')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    at = models.DateTimeField(default=timezone.now, db_index=True)
    chars = models.PositiveIntegerField()
    #: None while the call is in progress: its row holds the most it may cost (a reserve).
    ok = models.BooleanField(null=True)
    cost_usd = models.DecimalField(max_digits=8, decimal_places=4, default=0)

    class Meta:
        indexes = [models.Index(fields=['company', 'at']), models.Index(fields=['user', 'at'])]


class SupplierProductRef(models.Model):
    """
    SUPPLIER-DEVICE-FLOW-02 — a supplier's OWN code for one of the shop's
    variants, as their weekly list writes it.

    The weekly Excel finds a variant by the system code, then a barcode or
    SKU, then this mapping, then model and options. A mapping is written when
    a row carrying a supplier code matched without doubt by another key, or
    when a person picks the variant of a row nobody could match; the next
    file is then matched by the code alone. One code of one supplier names ONE
    variant of the company; a variant may carry codes of several suppliers.
    Each supplier is independent: the same code of two suppliers is two rows.
    """

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='supplier_product_refs')
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='product_refs')
    supplier_code = models.CharField(max_length=120)
    # VARIANT-SAFE-01: PROTECT — a supplier's code mapped by a person is commercial data (`variant_lifecycle` blocker).
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name='supplier_refs')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['supplier_id', 'supplier_code', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'supplier', 'supplier_code'],
                                    name='unique_supplier_product_ref'),
        ]

    def __str__(self):
        return f'{self.supplier} · {self.supplier_code} → {self.product}'


# ---------------------------------------------------------------------------
# FINANCE-OBLIGATIONS-01 · FIN-B1 — fixed payments, obligations and their ledger
# ---------------------------------------------------------------------------
#
# docs/adr-finance-obligations.md §3. A RULE IS NOT A DEBT: each period it
# produces is an `Obligation` of its own, with a stable identity (rule, index)
# that a second generator cannot duplicate. THE BALANCE IS NEVER STORED: it is
# arithmetic over the payments that were not reversed and the adjustments, the
# same way `RepairPayment` works. Nothing confirmed is ever deleted. Nothing in
# here sends a message to anybody (FINANCE-MANUAL-REMINDERS-01).


def looks_like_card_number(text) -> bool:
    """
    Whether a free-text reference carries a payment card number (PAN): a run of
    13–19 digits that passes the Luhn check. What the rule protects against is a
    card number ending up in a report; a bank CCI (20 digits) or an operation
    number is a legitimate reference and passes. Digits are read with spaces and
    dashes ignored, the way a PAN is usually typed.
    """
    digits = ''.join(ch for ch in (text or '') if ch.isdigit())
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char)
        if position % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


class FinanceDirection(models.TextChoices):
    PAYABLE = 'payable', 'Por pagar'
    RECEIVABLE = 'receivable', 'Por cobrar'


class FinanceCategory(models.Model):
    """A company's own way of grouping obligations. Never global, never seeded."""

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='finance_categories')
    direction = models.CharField(max_length=12, choices=FinanceDirection.choices)
    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['direction', 'name', 'pk']
        constraints = [
            models.UniqueConstraint(Lower('name'), 'company', 'direction', name='unique_finance_category_name'),
        ]

    def __str__(self):
        return self.name


class RecurringObligationRule(models.Model):
    """
    What the company pays every period: rent, internet, a subscription.

    THE CALENDAR IS COMPUTED, never accumulated: period `n` is derived from
    `anchor_date` and `n` (`store.finance.calendar`), so a 31st falls on the
    28th in February and back on the 31st in March. `frequency`, `anchor_date`
    and `due_day` are frozen once a period exists — changing the calendar is
    ending this rule and starting another, so a period's identity never moves.
    `amount` may change and affects only periods generated afterwards.
    """

    FREQ_WEEKLY = 'weekly'
    FREQ_MONTHLY = 'monthly'
    FREQ_QUARTERLY = 'quarterly'
    FREQ_YEARLY = 'yearly'
    FREQUENCY_CHOICES = [
        (FREQ_WEEKLY, 'Semanal'),
        (FREQ_MONTHLY, 'Mensual'),
        (FREQ_QUARTERLY, 'Trimestral'),
        (FREQ_YEARLY, 'Anual'),
    ]

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='finance_rules')
    branch = models.ForeignKey('store.Branch', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='finance_rules')
    concept = models.CharField(max_length=140)
    category = models.ForeignKey(FinanceCategory, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='rules')
    payee_supplier = models.ForeignKey('store.Supplier', null=True, blank=True, on_delete=models.PROTECT,
                                       related_name='finance_rules')
    payee_name = models.CharField(max_length=140, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default='PEN')
    frequency = models.CharField(max_length=10, choices=FREQUENCY_CHOICES)
    anchor_date = models.DateField()
    #: Day of the month (1–31) or, for weekly rules, of the week (0 = Monday … 6 = Sunday).
    due_day = models.PositiveSmallIntegerField()
    end_date = models.DateField(null=True, blank=True)
    #: The first period index the generator may create (`generate_from` of the ADR, as an index).
    generate_from_index = models.PositiveIntegerField(default=0)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='+')
    planned_method = models.CharField(max_length=16, choices=PaymentMethod.choices, blank=True)
    reference = models.CharField(max_length=80, blank=True)
    notes = models.TextField(max_length=1000, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['concept', 'pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='finance_rule_amount_positive'),
            models.CheckConstraint(
                condition=(models.Q(frequency='weekly', due_day__lte=6)
                           | (~models.Q(frequency='weekly') & models.Q(due_day__gte=1, due_day__lte=31))),
                name='finance_rule_due_day_in_range',
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__isnull=True) | models.Q(end_date__gte=models.F('anchor_date')),
                name='finance_rule_end_after_anchor',
            ),
        ]

    def __str__(self):
        return self.concept


class RulePause(models.Model):
    """An interval in which a rule generates nothing. History, not a flag."""

    rule = models.ForeignKey(RecurringObligationRule, on_delete=models.PROTECT, related_name='pauses')
    paused_from = models.DateField()
    resumed_on = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=300)
    paused_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='+')
    resumed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['rule_id', 'paused_from', 'pk']
        constraints = [
            # One open pause per rule: pausing a paused rule is not a second pause.
            models.UniqueConstraint(fields=['rule'], condition=models.Q(resumed_on__isnull=True),
                                    name='unique_open_pause_per_rule'),
            models.CheckConstraint(
                condition=models.Q(resumed_on__isnull=True) | models.Q(resumed_on__gte=models.F('paused_from')),
                name='finance_pause_resumes_after_it_starts',
            ),
            models.CheckConstraint(condition=~models.Q(reason=''), name='finance_pause_has_reason'),
        ]


class Obligation(models.Model):
    """
    One period of a fixed payment, or one debt. docs/adr-finance-obligations.md §3.4.

    The STATE a screen shows (pending, due soon, overdue, partially paid, paid,
    voided) is derived from `lifecycle`, the balance and the company's local
    date — never stored. `lifecycle` changes only inside the locked transaction
    of a payment, an adjustment or a void (`store.finance.services`), and an
    overdue obligation stays `open` for as long as it is owed: nothing expires.
    """

    ORIGIN_FIXED = 'fixed'
    ORIGIN_SUPPLIER_DOCUMENT = 'supplier_document'
    ORIGIN_MANUAL = 'manual'
    ORIGIN_REPAIR = 'repair'
    ORIGIN_CHOICES = [
        (ORIGIN_FIXED, 'Pago fijo'),
        (ORIGIN_SUPPLIER_DOCUMENT, 'Documento de proveedor'),
        (ORIGIN_MANUAL, 'Manual'),
        (ORIGIN_REPAIR, 'Reparación'),
    ]

    LIFECYCLE_OPEN = 'open'
    LIFECYCLE_SETTLED = 'settled'
    LIFECYCLE_VOIDED = 'voided'
    LIFECYCLE_CHOICES = [
        (LIFECYCLE_OPEN, 'Abierta'),
        (LIFECYCLE_SETTLED, 'Pagada'),
        (LIFECYCLE_VOIDED, 'Anulada'),
    ]

    VOID_MANUAL = 'manual'
    VOID_NEVER_DUE = 'never_due'
    VOID_KIND_CHOICES = [
        (VOID_MANUAL, 'Anulación manual'),
        (VOID_NEVER_DUE, 'Nunca llegó a deberse'),
    ]

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='obligations')
    branch = models.ForeignKey('store.Branch', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='obligations')
    direction = models.CharField(max_length=12, choices=FinanceDirection.choices)
    origin_type = models.CharField(max_length=20, choices=ORIGIN_CHOICES)
    origin_key = models.CharField(max_length=120, blank=True)
    rule = models.ForeignKey(RecurringObligationRule, null=True, blank=True, on_delete=models.PROTECT,
                             related_name='periods')
    period_index = models.PositiveIntegerField(null=True, blank=True)
    period_start = models.DateField(null=True, blank=True)
    supplier = models.ForeignKey('store.Supplier', null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='obligations')
    customer = models.ForeignKey('store.Customer', null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='obligations')
    #: FIN-E. The repair a `repair` receivable stands for: IDENTITY only. The amount, what was
    #: paid and the balance are read from the repair's own quote and payment ledger.
    repair_order = models.OneToOneField('store.RepairOrder', null=True, blank=True, on_delete=models.PROTECT,
                                        related_name='receivable')
    payee_name = models.CharField(max_length=140, blank=True)
    category = models.ForeignKey(FinanceCategory, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='obligations')
    concept = models.CharField(max_length=140)
    #: FIN-E. Why a receivable was entered by hand (required there, empty elsewhere).
    creation_reason = models.CharField(max_length=300, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='+')
    planned_method = models.CharField(max_length=16, choices=PaymentMethod.choices, blank=True)
    notes = models.TextField(max_length=1000, blank=True)
    #: Internal, non-sensitive (`OB-000123`). The only reference a message may carry.
    reference = models.CharField(max_length=32)
    #: The user's own text (a contract, a meter number). Never part of a message.
    external_reference = models.CharField(max_length=80, blank=True)
    #: Null only for `repair`, whose amount is derived from the repair's ledger (FIN-E).
    amount_original = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default='PEN')
    issue_date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    lifecycle = models.CharField(max_length=10, choices=LIFECYCLE_CHOICES, default=LIFECYCLE_OPEN)
    settled_at = models.DateTimeField(null=True, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='+')
    void_reason = models.CharField(max_length=300, blank=True)
    void_kind = models.CharField(max_length=10, choices=VOID_KIND_CHOICES, blank=True)
    # «En disputa» (D11): no collection message is prepared; nothing else changes.
    disputed_at = models.DateTimeField(null=True, blank=True)
    disputed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    dispute_reason = models.CharField(max_length=300, blank=True)
    dispute_resolved_at = models.DateTimeField(null=True, blank=True)
    dispute_resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                            on_delete=models.SET_NULL, related_name='+')
    dispute_resolution = models.CharField(max_length=300, blank=True)
    #: «Generar / incluir este período»: owed although a pause covers its due date.
    owed_despite_pause_at = models.DateTimeField(null=True, blank=True)
    owed_despite_pause_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                              on_delete=models.SET_NULL, related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=64, blank=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ['due_date', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['rule', 'period_index'], condition=models.Q(rule__isnull=False),
                                    name='unique_obligation_rule_period_index'),
            models.UniqueConstraint(fields=['rule', 'period_start'], condition=models.Q(rule__isnull=False),
                                    name='unique_obligation_rule_period_start'),
            models.UniqueConstraint(fields=['company', 'origin_key'], condition=~models.Q(origin_key=''),
                                    name='unique_obligation_origin_key'),
            models.UniqueConstraint(fields=['company', 'idempotency_key'], condition=~models.Q(idempotency_key=''),
                                    name='unique_obligation_idempotency_key'),
            models.UniqueConstraint(fields=['company', 'reference'], name='unique_obligation_reference'),
            models.CheckConstraint(
                condition=models.Q(origin_type='repair') | models.Q(amount_original__gt=0),
                name='obligation_amount_positive',
            ),
            models.CheckConstraint(
                condition=~models.Q(origin_type='fixed')
                | models.Q(rule__isnull=False, period_index__isnull=False, period_start__isnull=False),
                name='obligation_fixed_has_period',
            ),
            # FIN-E: a repair receivable is a customer's, linked to its repair and amount-less (the
            # amount is derived); every other origin has its own amount and no repair.
            models.CheckConstraint(
                condition=(
                    models.Q(origin_type='repair', repair_order__isnull=False, direction='receivable',
                             customer__isnull=False, amount_original__isnull=True)
                    | (~models.Q(origin_type='repair') & models.Q(repair_order__isnull=True,
                                                                   amount_original__isnull=False))
                ),
                name='obligation_repair_link',
            ),
            models.CheckConstraint(
                condition=~models.Q(direction='receivable') | models.Q(customer__isnull=False),
                name='obligation_receivable_has_customer',
            ),
            models.CheckConstraint(
                condition=~models.Q(origin_type='manual', direction='receivable') | ~models.Q(creation_reason=''),
                name='obligation_manual_receivable_has_reason',
            ),
            models.CheckConstraint(
                condition=models.Q(voided_at__isnull=True) | (~models.Q(void_reason='') & ~models.Q(void_kind='')),
                name='obligation_void_has_reason',
            ),
            models.CheckConstraint(
                condition=models.Q(disputed_at__isnull=True) | ~models.Q(dispute_reason=''),
                name='obligation_dispute_has_reason',
            ),
            models.CheckConstraint(
                condition=models.Q(dispute_resolved_at__isnull=True)
                | (models.Q(disputed_at__isnull=False) & ~models.Q(dispute_resolution='')),
                name='obligation_dispute_resolution_has_reason',
            ),
            models.CheckConstraint(
                condition=models.Q(lifecycle='voided', voided_at__isnull=False)
                | (~models.Q(lifecycle='voided') & models.Q(voided_at__isnull=True)),
                name='obligation_voided_iff_stamped',
            ),
        ]
        indexes = [
            models.Index(fields=['company', 'lifecycle', 'due_date']),
            models.Index(fields=['company', 'direction', 'lifecycle']),
        ]

    def __str__(self):
        return f'{self.reference} {self.concept}'

    @property
    def is_disputed(self) -> bool:
        return self.disputed_at is not None and self.dispute_resolved_at is None

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Una obligación no se borra: se anula con motivo.')


class ObligationPayment(models.Model):
    """
    Money paid (or collected) against one obligation. Append-only, like
    `RepairPayment`: a mistake is a REVERSAL stamped on the row, never an edit
    or a delete, and never a negative twin.
    """

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='obligation_payments')
    obligation = models.ForeignKey(Obligation, on_delete=models.PROTECT, related_name='payments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    method = models.CharField(max_length=16, choices=PaymentMethod.choices)
    paid_on = models.DateField()
    reference = models.CharField(max_length=80, blank=True)
    notes = models.TextField(max_length=1000, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    recorded_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=64, blank=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+')
    reversal_reason = models.CharField(max_length=300, blank=True)

    FROZEN = frozenset({
        'company', 'company_id', 'obligation', 'obligation_id', 'amount', 'currency', 'method', 'paid_on',
        'reference', 'notes', 'recorded_by', 'recorded_by_id', 'recorded_at', 'idempotency_key',
        'request_fingerprint',
    })

    class Meta:
        ordering = ['paid_on', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'idempotency_key'], condition=~models.Q(idempotency_key=''),
                                    name='unique_obligation_payment_idempotency_key'),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='obligation_payment_amount_positive'),
            models.CheckConstraint(condition=~models.Q(method='online'), name='obligation_payment_not_online'),
            models.CheckConstraint(
                condition=models.Q(reversed_at__isnull=True) | ~models.Q(reversal_reason=''),
                name='obligation_payment_reversal_has_reason',
            ),
        ]
        indexes = [models.Index(fields=['obligation', 'reversed_at'])]

    @property
    def is_reversed(self) -> bool:
        return self.reversed_at is not None

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.obligation_id and self.company_id and self.obligation.company_id != self.company_id:
            raise ValidationError('La obligación no pertenece a la empresa de este pago.')
        if self.amount is not None and self.amount <= 0:
            raise ValidationError('Un pago debe ser mayor que cero.')
        if looks_like_card_number(self.reference):
            raise ValidationError('La referencia no puede contener un número de tarjeta.')

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            allowed = set(kwargs.get('update_fields') or [])
            if not allowed or (allowed & self.FROZEN):
                raise ValidationError('Un pago no se puede modificar. Regístralo como reverso.')
        self.clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Un pago no se puede borrar. Regístralo como reverso.')


class ObligationAdjustment(models.Model):
    """
    A change to what is owed, with its reason. Append-only: a wrong adjustment
    is compensated by another one, never edited. The SIGN is the kind, never
    the number — there is no negative amount anywhere in this ledger.
    """

    KIND_INCREASE = 'increase'
    KIND_DECREASE = 'decrease'
    KIND_WRITE_OFF = 'write_off'
    KIND_CHOICES = [
        (KIND_INCREASE, 'Cargo adicional'),
        (KIND_DECREASE, 'Descuento o corrección'),
        (KIND_WRITE_OFF, 'Castigo (incobrable)'),
    ]

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='obligation_adjustments')
    obligation = models.ForeignKey(Obligation, on_delete=models.PROTECT, related_name='adjustments')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    #: True when this is «cambiar el importe de este período» (one period, never retroactive).
    is_amount_change = models.BooleanField(default=False)
    previous_effective = models.DecimalField(max_digits=12, decimal_places=2)
    new_effective = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.CharField(max_length=64, blank=True)
    request_fingerprint = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ['created_at', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['company', 'idempotency_key'], condition=~models.Q(idempotency_key=''),
                                    name='unique_obligation_adjustment_idempotency_key'),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='obligation_adjustment_amount_positive'),
            models.CheckConstraint(condition=~models.Q(reason=''), name='obligation_adjustment_has_reason'),
        ]

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        if self.pk is not None:
            raise ValidationError('Un ajuste no se puede modificar. Registra otro que lo compense.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError

        raise ValidationError('Un ajuste no se puede borrar. Registra otro que lo compense.')


# ---------------------------------------------------------------------------
# LABEL-A (LABEL-AUTO-01) — what is to be printed, and what was printed.
# docs/adr-inventory-labels.md D8/D9. A batch is made INSIDE the transaction of a confirmed physical
# entry (`label_batches`), so a rolled-back reception has none. Templates and the logo are LABEL-C.
# ---------------------------------------------------------------------------

class LabelBatch(models.Model):
    """The labels one physical entry (or one reprint) asks for. Tenant-scoped; never deleted."""

    AUTO, MANUAL, REPRINT = 'auto', 'manual', 'reprint'
    REASON_CHOICES = [(AUTO, 'Automático'), (MANUAL, 'Manual'), (REPRINT, 'Reimpresión')]
    READY, PRINTED, VOID = 'ready', 'printed', 'void'
    STATUS_CHOICES = [(READY, 'Lista para imprimir'), (PRINTED, 'Impresa'), (VOID, 'Anulada')]

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='label_batches')
    branch = models.ForeignKey('store.Branch', on_delete=models.PROTECT, related_name='label_batches')
    reason = models.CharField(max_length=10, choices=REASON_CHOICES, default=AUTO)
    #: `auto:label:movement:<pk>` / `auto:label:job:<pk>:branch:<pk>`: one batch per physical entry.
    source_key = models.CharField(max_length=120, blank=True, default='')
    movement = models.ForeignKey('store.StockMovement', null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='label_batches')
    parent_batch = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='reprints')
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=READY)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    printed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['company', 'branch', 'status'], name='labelbatch_scope_status')]
        constraints = [
            models.UniqueConstraint(fields=['company', 'source_key'], condition=~models.Q(source_key=''),
                                    name='unique_label_batch_source_key'),
            models.CheckConstraint(condition=~models.Q(reason='auto') | ~models.Q(source_key=''),
                                   name='label_batch_auto_has_source_key'),
        ]

    def __str__(self):
        return f'Lote de etiquetas {self.pk} ({self.reason})'


class LabelBatchItem(models.Model):
    """One line of a batch: ONE device (copies 1, with its unit) or a QUANTITY of a product (no unit)."""

    batch = models.ForeignKey(LabelBatch, on_delete=models.CASCADE, related_name='items')
    unit = models.ForeignKey('store.StockUnit', null=True, blank=True, on_delete=models.PROTECT,
                             related_name='label_items')
    product = models.ForeignKey('store.Product', on_delete=models.PROTECT, related_name='label_items')
    copies = models.PositiveIntegerField(default=1)
    #: A unit that cannot be labelled right now is flagged, never dropped.
    needs_review = models.BooleanField(default=False)
    review_reason = models.CharField(max_length=40, blank=True, default='')

    class Meta:
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(copies__gte=1), name='label_item_copies_positive'),
            # A device row (with a unit) is exactly one copy. A QUANTITY row (no unit) may legally have
            # copies=1, e.g. the last chunk of a split or an entry of a single accessory.
            models.CheckConstraint(condition=models.Q(unit__isnull=True) | models.Q(copies=1),
                                   name='label_item_device_one_copy'),
            models.UniqueConstraint(fields=['batch', 'unit'], condition=models.Q(unit__isnull=False),
                                    name='unique_label_item_batch_unit'),
        ]


class LabelPrintEvent(models.Model):
    """That a batch was printed or downloaded, by whom and how many. Never an IMEI or a serial."""

    PDF, PRINTER = 'pdf', 'printer'
    CHANNEL_CHOICES = [(PDF, 'PDF'), (PRINTER, 'Impresora')]

    company = models.ForeignKey('store.Company', on_delete=models.PROTECT, related_name='label_print_events')
    batch = models.ForeignKey(LabelBatch, on_delete=models.PROTECT, related_name='print_events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name='+')
    channel = models.CharField(max_length=8, choices=CHANNEL_CHOICES)
    copies = models.PositiveIntegerField()
    reason = models.CharField(max_length=200, blank=True, default='')
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-at', '-pk']
        constraints = [models.CheckConstraint(condition=models.Q(copies__gte=1), name='label_print_copies_positive')]


# ---------------------------------------------------------------------------
# FIN-REMIND-01 — internal reminders of fixed payments (docs/adr-finance-obligations.md §7.1)
#
# A reminder is a NOTICE: reading, snoozing or dismissing one never touches a
# balance, a state or a payment. These two tables only decide WHEN and TO WHOM.
# ---------------------------------------------------------------------------

def default_reminder_offsets():
    return [7, 3, 1, 0]


def default_reminder_email_offsets():
    return [1, 0]


class FinanceReminderPolicy(models.Model):
    """When a company is reminded of what it must pay. One row per company, created on first use."""

    MAX_OFFSET = 60

    company = models.OneToOneField('store.Company', on_delete=models.CASCADE, related_name='finance_reminder_policy')
    enabled = models.BooleanField(default=True)
    #: Days BEFORE the due date on which a reminder is due (0 = the due day itself). Each at most once per period.
    offsets = models.JSONField(default=default_reminder_offsets)
    #: Once overdue: a reminder the day after, then one every `overdue_every_days`, at most `overdue_max` in all.
    overdue_every_days = models.PositiveSmallIntegerField(default=7)
    overdue_max = models.PositiveSmallIntegerField(default=4)
    #: Second channel. Off by default: a company opts in, and only the offsets below (and overdue) are mailed.
    email_enabled = models.BooleanField(default=False)
    email_offsets = models.JSONField(default=default_reminder_email_offsets)
    email_overdue = models.BooleanField(default=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Recordatorios de {self.company_id}'


class ObligationReminderSnooze(models.Model):
    """«Posponer aviso»: ONE person stops hearing about ONE obligation until a date. The debt is untouched."""

    company = models.ForeignKey('store.Company', on_delete=models.CASCADE, related_name='+')
    obligation = models.ForeignKey(Obligation, on_delete=models.CASCADE, related_name='reminder_snoozes')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    #: Silent through this day (company-local); the first run after it sends ONE «aviso pospuesto».
    until = models.DateField()
    fired_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['obligation', 'user'], name='unique_obligation_snooze_per_user'),
        ]


class CompanyLegalPolicy(models.Model):
    """
    LEGAL-POLICIES-01 — one public legal document of one company.

    Three documents per company (`KINDS`): the privacy policy, the cookie policy and
    the WhatsApp/CRM privacy policy. Each is that company's own text: nothing of the
    pilot lives in code, so a second tenant never shows somebody else's RUC.

    DRAFT AND PUBLISHED ARE TWO FIELDS
    ----------------------------------
    The panel saves `draft_text`; only an explicit «Publicar» copies it into
    `published_text`, which is the ONLY field the public page reads. An unfinished
    edit is never a published legal statement, and withdrawing a publication leaves
    the draft untouched.

    PLAIN TEXT
    ----------
    No HTML, no Markdown engine: the storefront turns «# », «## », «- » and blank
    lines into headings, list items and paragraphs, as React elements. Text is
    always escaped; a `<script>` typed into the panel is shown as text.

    Rows are created on first save. No row, or an empty `published_text`, means
    «not published»: the public page answers with its controlled fallback.
    """

    PRIVACY = 'privacy'
    COOKIES = 'cookies'
    WHATSAPP = 'whatsapp'
    KIND_CHOICES = [
        (PRIVACY, 'Política de privacidad'),
        (COOKIES, 'Política de cookies'),
        (WHATSAPP, 'Política de WhatsApp y CRM'),
    ]
    KINDS = (PRIVACY, COOKIES, WHATSAPP)
    MAX_LENGTH = 40000

    company = models.ForeignKey('Company', on_delete=models.CASCADE, related_name='legal_policies')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    draft_text = models.TextField(blank=True, default='', db_default='', max_length=MAX_LENGTH)
    published_text = models.TextField(blank=True, default='', db_default='', max_length=MAX_LENGTH)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['company', 'kind'], name='unique_legal_policy_per_company_kind'),
        ]

    def __str__(self):
        return f'{self.company_id}:{self.kind}'


class ReceiptDraft(models.Model):
    """
    INV-DRAFT-01 — the unfinished «Recibir mercadería» of ONE person in ONE company, kept on the server so a reload
    does not lose the devices already scanned. Never in the browser's storage: it holds serials and IMEI.

    It is a note, not an operation: it creates no stock, Kardex line, unit, label or audit line. It expires
    `RECEIPT_DRAFT_TTL_SECONDS` after the last save (24 h by default): read after that it is deleted and never given
    back, and `purge_receipt_drafts` sweeps the ones nobody read. Confirming the reception or discarding it deletes it.
    """

    company = models.ForeignKey('Company', on_delete=models.PROTECT, related_name='+')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    branch = models.ForeignKey('Branch', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    payload = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['company', 'user'], name='unique_receipt_draft_per_company_user'),
        ]

    def __str__(self):
        return f'{self.company_id}:{self.user_id}'


class ExternalFiscalReceipt(models.Model):
    """
    NOTE-NOT-SUBSTITUTE — a boleta or factura issued OUTSIDE the system.

    While the system's electronic invoicing is off (production today), each
    sale gets its receipt through another SUNAT channel (SEE-SOL, the SUNAT
    app, another provider) at payment or delivery, whichever comes first (RCP
    art. 5). This row is what a person TYPES about that receipt so the owner
    can reconcile: type, series, number, issue date, channel and a verifiable
    reference. docs/nota-de-venta-verificacion-tributaria.md.

    IT IS A STATEMENT, NOT EVIDENCE OF ACCEPTANCE. The system never talked to
    SUNAT about it: there is no status «aceptado», no CDR, no XML and nothing
    here is ever printed or sent as the receipt. A sale with one reads
    «comprobante externo registrado», never «aceptado por SUNAT».

    APPEND-ONLY IN SPIRIT. A wrong registration is VOIDED with a reason, never
    edited or deleted: the audit log and the row keep both facts. The database
    holds the two rules that matter: one live registration per sale, and one
    live registration per company + type + series + number.
    """

    STATUS_REGISTERED = 'registered'
    STATUS_VOID = 'void'
    STATUS_CHOICES = [(STATUS_REGISTERED, 'Registrado'), (STATUS_VOID, 'Anulado')]

    #: Only the two originals a sale needs. Notes (07/08) are not registered here.
    DOCUMENT_TYPE_CHOICES = [
        (FiscalDocumentType.INVOICE, 'Factura (01)'),
        (FiscalDocumentType.RECEIPT, 'Boleta de venta (03)'),
    ]

    class Channel(models.TextChoices):
        SUNAT_SOL = 'sunat_sol', 'SUNAT · SEE-SOL (Clave SOL)'
        SUNAT_APP = 'sunat_app', 'SUNAT · aplicativo (App Emprender u otro de SUNAT)'
        OTHER_PROVIDER = 'other_provider', 'Otro proveedor (OSE, PSE o facturador)'
        OTHER = 'other', 'Otro medio'

    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='external_fiscal_receipts',
    )
    order = models.ForeignKey(
        Order, on_delete=models.PROTECT, related_name='external_fiscal_receipts',
    )
    document_type = models.CharField(max_length=2, choices=DOCUMENT_TYPE_CHOICES)
    series = models.CharField(max_length=4)
    number = models.PositiveIntegerField()
    issue_date = models.DateField()
    channel = models.CharField(max_length=20, choices=Channel.choices)
    #: What lets somebody find it again: the SOL query, a URL, a file name, an id.
    reference = models.CharField(max_length=500)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_REGISTERED)
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='external_fiscal_receipts_registered',
    )
    registered_at = models.DateTimeField(auto_now_add=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='external_fiscal_receipts_voided',
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-registered_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'document_type', 'series', 'number'],
                condition=models.Q(status='registered'),
                name='external_receipt_unique_number',
            ),
            models.UniqueConstraint(
                fields=['order'], condition=models.Q(status='registered'),
                name='external_receipt_one_live_per_order',
            ),
            models.CheckConstraint(
                condition=models.Q(document_type__in=['01', '03']),
                name='external_receipt_original_types',
            ),
            models.CheckConstraint(condition=models.Q(number__gte=1), name='external_receipt_number_positive'),
            models.CheckConstraint(
                condition=models.Q(status='registered') | ~models.Q(void_reason=''),
                name='external_receipt_void_has_reason',
            ),
        ]

    def __str__(self):
        return f'{self.document_type} {self.document_id} ({self.get_status_display()})'

    @property
    def document_id(self) -> str:
        return f'{self.series}-{self.number}'

    @property
    def is_live(self) -> bool:
        return self.status == self.STATUS_REGISTERED


# ---------------------------------------------------------------------------
# MEDIA-OPT-01 · C+D — sold used-device photos: holds and the record of what was done
# ---------------------------------------------------------------------------

class UnitEvidenceHold(models.Model):
    """
    A hold on ONE device's photos (docs/adr-media-retention.md §4, check 6): a dispute, a legal obligation, an open
    warranty matter or an administrative decision. While it is active (`released_at` NULL) the sold-device photo
    policy neither compacts nor removes any photo of the device. Placed and released with a reason, by somebody who
    holds `inventory.units.evidence_hold` (an explicit grant), and audited. Never deleted: released.
    """

    KIND_DISPUTE = 'dispute'
    KIND_LEGAL = 'legal'
    KIND_WARRANTY = 'warranty'
    KIND_ADMINISTRATIVE = 'administrative'
    KIND_CHOICES = [(KIND_DISPUTE, 'Disputa o reclamo'), (KIND_LEGAL, 'Obligación legal'),
                    (KIND_WARRANTY, 'Garantía'), (KIND_ADMINISTRATIVE, 'Retención administrativa')]

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    unit = models.ForeignKey('store.StockUnit', on_delete=models.PROTECT, related_name='evidence_holds')
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    reason = models.CharField(max_length=300)
    placed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='+')
    placed_at = models.DateTimeField(default=timezone.now)
    release_reason = models.CharField(max_length=300, blank=True, default='', db_default='')
    released_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='+')
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-placed_at', '-pk']
        constraints = [
            models.UniqueConstraint(fields=['unit'], condition=models.Q(released_at__isnull=True),
                                    name='unit_evidence_hold_one_active'),
            models.CheckConstraint(condition=~models.Q(reason=''), name='unit_evidence_hold_has_reason'),
            models.CheckConstraint(condition=models.Q(released_at__isnull=True) | ~models.Q(release_reason=''),
                                   name='unit_evidence_hold_release_has_reason'),
        ]

    def save(self, *args, **kwargs):
        if self.unit.company_id != self.company_id:
            raise ValueError('La retención y el equipo son de empresas distintas.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('Una retención no se borra: se libera, con motivo.')


class MediaRetentionRun(models.Model):
    """One APPLIED pass of the sold-device photo policy (a simulation writes nothing). `summary` per company id."""

    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    summary = models.JSONField(default=dict)
    error = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        ordering = ['-started_at', '-pk']


class MediaRetentionEvent(models.Model):
    """
    What one pass did to one photo (docs/adr-media-retention.md §5): company, device, photo, the file before and
    after, bytes before and after, the sale date, the eligibility date and the outcome. Never a private address, a
    customer or an identifier of the device beyond its row.
    """

    ACTION_COMPACTED = 'compacted'
    ACTION_THUMBNAIL = 'thumbnail'
    ACTION_PURGED = 'purged'
    ACTION_ERROR = 'error'
    ACTION_CHOICES = [(ACTION_COMPACTED, 'Compactada'), (ACTION_THUMBNAIL, 'Miniatura de historial'),
                      (ACTION_PURGED, 'Eliminada'), (ACTION_ERROR, 'Error')]

    run = models.ForeignKey(MediaRetentionRun, on_delete=models.PROTECT, related_name='events')
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='+')
    unit = models.ForeignKey('store.StockUnit', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    photo_id = models.PositiveBigIntegerField()
    view = models.CharField(max_length=8, blank=True, default='')
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    file_before = models.CharField(max_length=32, blank=True, default='')
    file_after = models.CharField(max_length=32, blank=True, default='')
    bytes_before = models.PositiveIntegerField(default=0)
    bytes_after = models.PositiveIntegerField(default=0)
    sold_at = models.DateTimeField(null=True, blank=True)
    eligible_on = models.DateField(null=True, blank=True)
    detail = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['company', 'created_at'])]

    @property
    def bytes_freed(self) -> int:
        return max(0, self.bytes_before - self.bytes_after)

