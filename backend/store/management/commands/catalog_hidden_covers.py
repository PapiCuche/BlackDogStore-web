"""
CATALOG-COVER-GAP — READ-ONLY report of every cover the shop stops showing with COVER-LICENCE-GATE (#489).

    python manage.py catalog_hidden_covers --company <slug> [--days 90] > portadas-ocultas.csv

CSV on stdout (one row per hidden cover, replacement priority first), a short Spanish summary on stderr. What #489
hides, and therefore what this lists:

  * `modelo`   — a model's cover (`ProductModel.image_url`) that is not a licence-verified upload of the company
                 at the shop's own path: an external address, an upload nobody verified, a file of another company
                 or a verified file written under another host. Before #489 the shop served every cover as saved.
  * `acabado`  — a finish picture (`ModelFinishImage`) and
  * `variante` — a new device variant's picture (`Product.image_url`, `ProductImage`) that names a verified file of
                 the company under another host: served before #489, hidden by its host rule. Pictures nobody
                 verified were already hidden before #489 (IMG-GATE-01) and are not this report
                 (`catalog_photo_inventory` counts them).

Per row: priority (1 published with stock or sales, 2 published, 3 the rest), level, model, colour, variant,
published, source (the HOST, or «subida al panel»), licence status, the file's source kind, units in stock (every
branch) and units sold in the last N days (sale exits minus cancelled and customer returns, from the Kardex).

READ-ONLY: on PostgreSQL, outside a transaction, it runs inside a READ ONLY transaction, so even a mistake in it could
not write. It prints no person, no licence or attribution text and no address — only the host of an external one.

SELF-CONTAINED ON PURPOSE: it imports only what production had before #489, so it can be piped into
`manage.py shell` on an image that does not carry this file (see `docs/auditoria-catalogo-visual-2026-12.md` §5). The
shop's rule is reproduced here (`_shop_public_id`) and pinned to `storefront_media.shop_public_id` and
`device_catalog.public_covers` by `store.test_catalog_hidden_covers`.
"""
import csv
import re
from collections import Counter
from datetime import timedelta
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Sum
from django.utils import timezone

from store.finish_media import colour_attribute_ids
from store.models import (
    BranchStock, Company, ModelFinishImage, Product, ProductImage, ProductModel, ProductVariantOption, StockMovement,
    StorefrontImage,
)
from store.storefront_media import managed_public_id

#: `storefront_media.shop_public_id` (#489): the shop serves its own path at the START of the address only.
_SHOP_ADDRESS = re.compile(r'^/api/storefront/images/([0-9a-f]{32})(?:/|$|[?#])')
_TRIM = ' \t\n\r\f\v'

LEVELS = ('modelo', 'variante', 'acabado')
UPLOADED = 'subida al panel'
EXTERNAL = 'sin licencia (dirección externa)'
UNMANAGED = 'sin licencia (dirección no administrada)'
NOT_OURS = 'archivo inexistente o de otra empresa'
UNVERIFIED = 'sin verificar'
OTHER_HOST = 'verificada, pero con otro dominio delante'


def _shop_public_id(value):
    match = _SHOP_ADDRESS.match(str(value or '').strip(_TRIM))
    return match.group(1) if match else None


def _host(address: str) -> str:
    try:
        return (urlsplit(address).hostname or '').lower()
    except ValueError:
        return ''


def _yes(value) -> str:
    return 'sí' if value else 'no'


def hidden_covers(company, days: int) -> list[dict]:
    """Every cover #489 hides for `company`, as report rows (priority order). A fixed number of queries."""
    models = {pk: (name, slug, bool(published and active), address) for pk, name, slug, published, active, address in
              ProductModel.objects.filter(company=company).values_list(
                  'pk', 'name', 'slug', 'is_published_online', 'is_active', 'image_url')}
    products = {pk: (model_id, name, line, bool(active and published), address)
                for pk, model_id, name, line, active, published, address in Product.objects.filter(
                    company=company, product_model__isnull=False).values_list(
                    'pk', 'product_model_id', 'name', 'condition_line', 'is_active', 'is_published_online',
                    'image_url')}
    dimension = colour_attribute_ids(company.pk)
    colour_of: dict[int, tuple[int, str]] = {}
    if dimension:
        for product_id, option_id, label in ProductVariantOption.objects.filter(
                company=company, product_id__in=products, attribute_id__in=dimension).order_by(
                'product_id', 'pk').values_list('product_id', 'option_id', 'option__label'):
            colour_of.setdefault(product_id, (option_id, label))

    # Candidates: (level, model id, colour label, variant name, address, product ids whose signals count).
    candidates = []
    for model_id, (_name, _slug, _published, address) in models.items():
        candidates.append(('modelo', model_id, '', '', address,
                           [pk for pk, row in products.items() if row[0] == model_id]))
    new = {pk: row for pk, row in products.items() if row[2] == Product.CONDITION_NEW}
    for pk, (model_id, name, _line, _published, address) in new.items():
        candidates.append(('variante', model_id, colour_of.get(pk, (None, ''))[1], name, address, [pk]))
    for product_id, address in ProductImage.objects.filter(product_id__in=new).values_list('product_id', 'image_url'):
        model_id, name = new[product_id][0], new[product_id][1]
        candidates.append(('variante', model_id, colour_of.get(product_id, (None, ''))[1], name, address,
                           [product_id]))
    for model_id, option_id, label, address in ModelFinishImage.objects.filter(company=company).values_list(
            'model_id', 'color_option_id', 'color_option__label', 'image_url'):
        candidates.append(('acabado', model_id, label, '', address,
                           [pk for pk, row in new.items() if row[0] == model_id
                            and colour_of.get(pk, (None,))[0] == option_id]))

    ids = {managed_public_id(str(c[4] or '')) for c in candidates} - {None}
    files = ({public_id: (verified_at is not None, kind) for public_id, verified_at, kind in
              StorefrontImage.objects.filter(company=company, public_id__in=ids).values_list(
                  'public_id', 'license_verified_at', 'source_kind')} if ids else {})

    stock = Counter({pk: total or 0 for pk, total in BranchStock.objects.filter(product_id__in=products).values(
        'product_id').annotate(total=Sum('quantity')).values_list('product_id', 'total')})
    sold: Counter = Counter()
    returns = (StockMovement.ORDER_CANCEL_RETURN, StockMovement.CUSTOMER_RETURN)
    for pk, kind, total in StockMovement.objects.filter(
            company=company, product_id__in=products, created_at__gte=timezone.now() - timedelta(days=days),
            movement_type__in=(StockMovement.SALE_EXIT, *returns)).values('product_id', 'movement_type').annotate(
            total=Sum('quantity')).values_list('product_id', 'movement_type', 'total'):
        sold[pk] += -(total or 0) if kind in returns else (total or 0)

    rows = []
    for level, model_id, colour, variant, raw, signal_products in candidates:
        address = str(raw or '').strip(_TRIM)
        if not address:
            continue
        shop_id, named = _shop_public_id(address), managed_public_id(address)
        verified, kind = files.get(named, (False, ''))
        if shop_id and shop_id in files and files[shop_id][0]:
            continue                                    # served by the shop
        if level != 'modelo' and not (named in files and verified):
            continue                                    # already hidden before #489 (IMG-GATE-01)
        if named is None:
            licence = EXTERNAL if _host(address) else UNMANAGED
        elif named not in files:
            licence = NOT_OURS
        elif not verified:
            licence = UNVERIFIED
        else:
            licence = OTHER_HOST
        name, slug, model_published, _cover = models[model_id]
        if level == 'variante':
            published = model_published and products[signal_products[0]][3]
        else:
            published = model_published
        in_stock = sum(stock[pk] for pk in signal_products)
        sales = max(sum(sold[pk] for pk in signal_products), 0)
        rows.append({
            'prioridad': 1 if published and (in_stock or sales) else 2 if published else 3,
            'nivel': level, 'modelo': name, 'slug_modelo': slug, 'color': colour, 'variante': variant,
            'publicado': _yes(published),
            'origen': UPLOADED if shop_id else (_host(address) or 'otra dirección'),
            'licencia': licence, 'tipo_archivo': kind if named in files else '',
            'unidades_en_stock': in_stock, 'vendidas': sales,
        })
    rows.sort(key=lambda r: (r['prioridad'], -r['vendidas'], -r['unidades_en_stock'], r['modelo'].lower(),
                             r['slug_modelo'], LEVELS.index(r['nivel']), r['color'].lower(), r['variante'].lower()))
    return rows


class Command(BaseCommand):
    help = 'Lista de sólo lectura de las portadas que la tienda deja de mostrar con #489 (CSV y resumen).'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Slug de la empresa.')
        parser.add_argument('--days', type=int, default=90, help='Ventana de ventas en días (90 por omisión).')

    def handle(self, *args, **options):
        days = options['days']
        if days < 1:
            raise CommandError('--days debe ser 1 o más.')
        outermost = not connection.in_atomic_block
        with transaction.atomic():
            if outermost and connection.vendor == 'postgresql':
                # Defence in depth: the database itself refuses any write for the rest of this transaction.
                with connection.cursor() as cursor:
                    cursor.execute('SET TRANSACTION READ ONLY')
            company = Company.objects.filter(slug=options['company']).first()
            if company is None:
                raise CommandError(f'No existe la empresa «{options["company"]}».')
            rows = hidden_covers(company, days)
        sold_column = f'vendidas_{days}_dias'
        writer = csv.writer(self.stdout, lineterminator='\n')
        writer.writerow(['prioridad', 'nivel', 'modelo', 'slug_modelo', 'color', 'variante', 'publicado', 'origen',
                         'licencia', 'tipo_archivo', 'unidades_en_stock', sold_column])
        for r in rows:
            writer.writerow([r['prioridad'], r['nivel'], r['modelo'], r['slug_modelo'], r['color'], r['variante'],
                             r['publicado'], r['origen'], r['licencia'], r['tipo_archivo'], r['unidades_en_stock'],
                             r['vendidas']])
        # Plain text: the summary is information, not an error (no red on a terminal).
        self.stderr.write(self._summary(company, rows, days), style_func=lambda text: text)

    @staticmethod
    def _summary(company, rows, days) -> str:
        levels = Counter(r['nivel'] for r in rows)
        priority = Counter(r['prioridad'] for r in rows)
        hosts = Counter(r['origen'] for r in rows)
        licences = Counter(r['licencia'] for r in rows)
        published_models = len({r['slug_modelo'] for r in rows if r['nivel'] == 'modelo' and r['publicado'] == 'sí'})
        lines = [
            f'Portadas ocultas por #489 en «{company.slug}» ({timezone.localdate():%Y-%m-%d}). Sólo lectura.',
            f'- {len(rows)} portada(s) oculta(s): {levels["modelo"]} de modelo, {levels["variante"]} de variante, '
            f'{levels["acabado"]} de acabado; {published_models} modelo(s) publicado(s) se quedan sin portada.',
            f'- Reemplazo: prioridad 1: {priority[1]} (publicado y con stock o ventas en {days} días) · '
            f'prioridad 2: {priority[2]} (publicado) · prioridad 3: {priority[3]} (el resto).',
            '- Origen: ' + (', '.join(f'{host} {count}' for host, count in hosts.most_common()) or '—') + '.',
            '- Licencia: ' + (', '.join(f'{name} {count}' for name, count in licences.most_common()) or '—') + '.',
            '- Nada se borra: cada dirección sigue guardada en el panel. Para volver a mostrar una portada, sube una '
            'foto con licencia verificada y usa «Usar como portada del modelo».',
        ]
        return '\n'.join(lines)
