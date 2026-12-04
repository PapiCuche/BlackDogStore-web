"""
CATALOG-VISUAL (docs/auditoria-catalogo-visual-2026-12.md) — two things the audit found without a test of their own:

  * `catalog_photo_inventory`: a READ-ONLY report, per model and finish, of what a company's catalogue has
    (capacities, colours, SIM, regions, variants, publication) and which finish photos exist, where they come from and
    which are still missing on the shop. It must write nothing and print no secret or personal data (no person, no
    licence text, no address of a picture), so the main session can run it on production.
  * the finish-image upload refuses hostile files at ITS route (wrong type, SVG with a script, HTML named PNG, a cut
    PNG, a GIF, an oversized file) without leaving a file behind, and keeps a polyglot only as re-encoded pixels.
"""
import csv
import io
import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.db import InternalError, connection

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from store import device_catalog, model_palette, storefront_media
from store.models import AdminAuditLog, Company, ModelFinishImage, ProductModel, StorefrontImage
from store.test_finish_images import _ROOT, FinishApiBase, OWN, SUPPLIER
from store.test_storefront_media import png_with_transparency
from store.tests import _p2d_member, _p3_company

PNG_HEADER = b'\x89PNG\r\n\x1a\n'
SCRIPT = b"<html><script>alert('catvis')</script></html>"


def files_on_disk() -> int:
    """Every file under the storage root this module's tests write to (`EVIDENCE_STORAGE_ROOT`)."""
    return sum(len(names) for _dir, _dirs, names in os.walk(_ROOT))


def animated(fmt: str) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    frames = [Image.new('RGBA', (20, 20), colour) for colour in ((255, 0, 0, 255), (0, 0, 255, 255))]
    frames[0].save(out, format=fmt, save_all=True, append_images=frames[1:], duration=100, loop=0)
    return out.getvalue()


class FinishUploadHardeningTest(FinishApiBase):
    def setUp(self):
        super().setUp()
        self.on_disk = files_on_disk()

    def assertNothingLeft(self):
        self.assertEqual(StorefrontImage.objects.filter(company=self.company).count(), 0)
        self.assertEqual(ModelFinishImage.objects.count(), 0)
        self.assertEqual(files_on_disk(), self.on_disk, 'a refused upload left a file in storage')

    def post(self, file, **extra):
        body = {'file': file, 'color_option_id': self.black.pk, **OWN, **extra}
        with self.captureOnCommitCallbacks(execute=True):
            return self.api.post(self.url(), body, format='multipart')

    def test_hostile_files_are_refused_and_leave_nothing_behind(self):
        gif = bytes.fromhex('47494638396101000100800000ffffff00000021f90401000000002c00000000010001000002024401003b')
        cases = [
            ('texto.png', b'esto no es una imagen', 'image/png'),
            ('dibujo.svg', b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', 'image/svg+xml'),
            ('dibujo.png', b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', 'image/png'),
            ('pagina.png', SCRIPT, 'image/png'),
            ('cortada.png', PNG_HEADER + SCRIPT, 'image/png'),
            ('punto.gif', gif, 'image/gif'),
            ('animada.png', animated('PNG'), 'image/png'),
            ('animada.webp', animated('WEBP'), 'image/webp'),
        ]
        for name, raw, content_type in cases:
            with self.subTest(name=name):
                res = self.post(SimpleUploadedFile(name, raw, content_type=content_type))
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual(res.json()['field'], 'file')
        self.assertNothingLeft()

    @override_settings(STOREFRONT_IMAGE_MAX_PIXELS=5000)
    def test_disproportionate_dimensions_are_refused_from_the_header(self):
        res = self.post(SimpleUploadedFile('gigante.png', png_with_transparency((200, 200)), content_type='image/png'))
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('dimensiones', res.json()['detail'])
        self.assertNothingLeft()

    @override_settings(STOREFRONT_IMAGE_MAX_UPLOAD_BYTES=4000)
    def test_an_oversized_file_is_refused_before_it_is_read(self):
        res = self.post(SimpleUploadedFile('enorme.png', png_with_transparency((400, 400)) + bytes(5000),
                                           content_type='image/png'))
        self.assertEqual(res.status_code, 413, res.content)
        self.assertNothingLeft()

    def test_a_polyglot_is_kept_only_as_re_encoded_pixels(self):
        res = self.post(SimpleUploadedFile('poliglota.png', png_with_transparency() + SCRIPT, content_type='image/png'))
        self.assertEqual(res.status_code, 201, res.content)
        url = res.json()['url']
        served = APIClient().get(url if url.endswith('/') else url + '/', HTTP_HOST=self.host)
        self.assertEqual(served.status_code, 200)
        body = b''.join(served.streaming_content) if getattr(served, 'streaming', False) else served.content
        self.assertEqual(served['Content-Type'], 'image/png')
        self.assertEqual(served['X-Content-Type-Options'], 'nosniff')
        self.assertTrue(body.startswith(PNG_HEADER))
        self.assertNotIn(b'<script', body)
        self.assertNotIn(b'alert', body)


class InventoryShop(FinishApiBase):
    """`FinishShop`'s «Teléfono X» (Negro 128 GB and 256 GB new, Azul used) with photos, and another company."""

    def setUp(self):
        super().setUp()
        self.receive(self.new128)
        # Negro: a verified own photo and a supplier picture nobody verified yet. Azul: nothing.
        self.published(self.black, alt_text='Negro principal')
        self.uploaded(self.black, SUPPLIER)
        ProductModel.objects.filter(pk=self.model.pk).update(
            image_url='https://cdn.fabricante.example/fotos/telefono-x.png?firma=secreta')
        # Another company with its own photos: never in this report.
        self.other = _p3_company('pc-otra-inventario', 'Otra tienda')
        other_staff, _ = _p2d_member(self.other, 'pc_otra_inv_staff', ['company.view', 'products.view'])
        colour = device_catalog.create_attribute(company=self.other, name='Color', kind='color', role='color')
        option = device_catalog.create_option(company=self.other, attribute_id=colour.pk, label='Rojo', swatch_hex='#AA0000')
        other_model = device_catalog.create_model(company=self.other, name='Modelo ajeno')
        model_palette.set_palette(other_model, option_ids=[option.pk], actor=other_staff)
        stored = storefront_media.store(company=self.other, actor=other_staff, raw=png_with_transparency())
        ModelFinishImage.objects.create(company=self.other, model=other_model, color_option=option,
                                        image_url=stored.url, width=1, height=1, is_primary=True)

    def run_report(self, *args):
        out, err = io.StringIO(), io.StringIO()
        call_command('catalog_photo_inventory', '--company', self.company.slug, *args, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def report(self):
        return json.loads(self.run_report('--json')[0])


class CatalogPhotoInventoryTest(InventoryShop):
    def test_one_row_per_model_with_its_options_variants_and_finishes(self):
        data = self.report()
        self.assertEqual(data['company'], self.company.slug)
        self.assertTrue(data['read_only'])
        [model] = data['models']
        self.assertEqual(model['name'], 'Teléfono X')
        self.assertEqual(model['slug'], self.model.slug)
        self.assertEqual(model['capacities'], ['128 GB', '256 GB'])
        self.assertEqual(sorted(model['colours']), ['Azul', 'Negro'])
        self.assertEqual(model['variants'], {'total': 3, 'new': 2, 'used': 1, 'active': 3,
                                             'published': model['variants']['published'], 'with_stock': 1})
        self.assertIn('published', model)
        finishes = {row['colour']: row for row in model['finishes']}
        black = finishes['Negro']
        self.assertEqual((black['photos'], black['public_photos'], black['unverified']), (2, 1, 1))
        self.assertEqual(black['by_source'], {'own_photo': 1, 'supplier_authorized': 1, 'licensed_stock': 0,
                                              'demo': 0, 'unknown': 0})
        self.assertEqual((black['with_license_text'], black['with_attribution'], black['with_source_url']), (1, 1, 1))
        self.assertTrue(black['has_primary'])
        self.assertEqual(black['status'], 'ok')
        self.assertEqual(finishes['Azul']['photos'], 0)
        self.assertEqual(finishes['Azul']['status'], 'missing')
        self.assertEqual(model['missing_colours'], ['Azul'])

    def test_a_finish_whose_photos_nobody_verified_is_pending_verification(self):
        self.uploaded(self.blue, SUPPLIER)
        finishes = {row['colour']: row for row in self.report()['models'][0]['finishes']}
        self.assertEqual(finishes['Azul']['status'], 'pending_verification')
        self.assertEqual(self.report()['models'][0]['missing_colours'], ['Azul'])

    def test_the_cover_says_only_where_it_lives(self):
        cover = self.report()['models'][0]['cover']
        self.assertEqual(cover, {'kind': 'external', 'host': 'cdn.fabricante.example'})

    def test_the_summary_counts_the_whole_catalogue(self):
        summary = self.report()['summary']
        self.assertEqual(summary['models'], 1)
        self.assertEqual(summary['finishes'], 2)
        self.assertEqual(summary['finishes_with_public_photo'], 1)
        self.assertEqual(summary['finishes_missing_public_photo'], 1)
        self.assertEqual(summary['photos'], 2)
        self.assertEqual(summary['photos_unverified'], 1)
        self.assertEqual(summary['covers_external'], 1)

    def test_it_writes_nothing_and_prints_no_person_licence_or_address(self):
        audits, files = AdminAuditLog.objects.count(), StorefrontImage.objects.count()
        for args in (('--json',), ()):
            out, err = self.run_report(*args)
            text = out + err
            for secret in (self.staff.username, self.staff.email or '@', 'Autorización escrita', 'Distribuidor S.A.',
                           'distribuidor.example', '/api/storefront/images/', 'firma=secreta', '/fotos/',
                           'Modelo ajeno', 'Rojo'):
                if secret:
                    self.assertNotIn(secret, text, (args, secret))
        self.assertEqual(AdminAuditLog.objects.count(), audits)
        self.assertEqual(StorefrontImage.objects.count(), files)

    def test_the_text_output_names_each_missing_finish(self):
        out, _err = self.run_report()
        self.assertIn('Teléfono X', out)
        self.assertIn('Azul', out)
        self.assertIn('sin foto', out)

    def test_an_unknown_company_is_an_error(self):
        with self.assertRaises(CommandError):
            call_command('catalog_photo_inventory', '--company', 'no-existe', stdout=io.StringIO())

    def test_the_count_of_queries_does_not_grow_with_the_catalogue(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from store.catalog_photo_inventory import inventory

        with CaptureQueriesContext(connection) as small:
            inventory(self.company)
        second = device_catalog.create_model(company=self.company, name='Teléfono Y')
        model_palette.set_palette(second, option_ids=[self.gb128.pk, self.black.pk, self.blue.pk], actor=self.staff)
        self.published(self.blue, model=second)
        self.published(self.black, model=second)
        with CaptureQueriesContext(connection) as large:
            report = inventory(self.company)
        self.assertEqual(len(report['models']), 2)
        self.assertEqual(len(large), len(small))



# ---------------------------------------------------------------------------------------------------------------------
# The SQL script (`backend/scripts/catalog_photo_inventory.sql`) says what the command says
# ---------------------------------------------------------------------------------------------------------------------

SQL_FILE = Path(settings.BASE_DIR) / 'scripts' / 'catalog_photo_inventory.sql'
#: The SQL's columns, as the command's JSON is mapped onto them (`command_rows`). Every one is compared.
SQL_COLUMNS = (
    'model', 'slug', 'published', 'from_reference', 'cover', 'capacities', 'colours', 'sims', 'regions', 'variants',
    'new_variants', 'used_variants', 'active_variants', 'published_variants', 'variants_with_stock', 'finish',
    'in_palette', 'finish_new_variants', 'finish_published_new_variants', 'photos', 'public_photos', 'unverified',
    'own_photo', 'supplier_authorized', 'licensed_stock', 'demo', 'unknown_source', 'with_license_text',
    'with_attribution', 'with_source_url', 'has_primary', 'status',
)
_INTEGERS = {'variants', 'new_variants', 'used_variants', 'active_variants', 'published_variants',
             'variants_with_stock', 'finish_new_variants', 'finish_published_new_variants', 'photos', 'public_photos',
             'unverified', 'own_photo', 'supplier_authorized', 'licensed_stock', 'demo', 'unknown_source',
             'with_license_text', 'with_attribution', 'with_source_url'}
_BOOLEANS = {'published', 'from_reference', 'in_palette', 'has_primary'}


def report_query() -> str:
    """The report statement of the file, exactly as written between its markers."""
    text = SQL_FILE.read_text()
    return text.split('-- REPORT BEGIN', 1)[1].split('-- REPORT END', 1)[0]


def command_rows(report) -> dict:
    """The command's JSON as the SQL's rows: {(slug, finish): {column: value}}."""
    rows = {}
    for model in report['models']:
        cover, v = model['cover'], model['variants']
        base = {
            'model': model['name'], 'slug': model['slug'], 'published': model['published'],
            'from_reference': model['from_reference'],
            'cover': f'external {cover["host"]}' if cover['kind'] == 'external' else cover['kind'],
            **{key: ', '.join(model[key]) or None for key in ('capacities', 'colours', 'sims', 'regions')},
            'variants': v['total'], 'new_variants': v['new'], 'used_variants': v['used'], 'active_variants': v['active'],
            'published_variants': v['published'], 'variants_with_stock': v['with_stock'],
        }
        if not model['finishes']:
            rows[(model['slug'], None)] = {
                **base, 'finish': None, 'in_palette': False, 'finish_new_variants': 0,
                'finish_published_new_variants': 0, 'photos': 0, 'public_photos': 0, 'unverified': 0,
                'own_photo': 0, 'supplier_authorized': 0, 'licensed_stock': 0, 'demo': 0, 'unknown_source': 0,
                'with_license_text': 0, 'with_attribution': 0, 'with_source_url': 0, 'has_primary': False,
                'status': 'no_colour'}
        for finish in model['finishes']:
            by_source = finish['by_source']
            rows[(model['slug'], finish['colour'])] = {
                **base, 'finish': finish['colour'], 'in_palette': finish['in_palette'],
                'finish_new_variants': finish['new_variants'],
                'finish_published_new_variants': finish['published_new_variants'],
                'photos': finish['photos'], 'public_photos': finish['public_photos'], 'unverified': finish['unverified'],
                'own_photo': by_source['own_photo'], 'supplier_authorized': by_source['supplier_authorized'],
                'licensed_stock': by_source['licensed_stock'], 'demo': by_source['demo'],
                'unknown_source': by_source['unknown'], 'with_license_text': finish['with_license_text'],
                'with_attribution': finish['with_attribution'], 'with_source_url': finish['with_source_url'],
                'has_primary': finish['has_primary'], 'status': finish['status']}
    return rows


def keyed(rows) -> dict:
    return {(row['slug'], row['finish']): {column: row[column] for column in SQL_COLUMNS} for row in rows}


def hostile_catalogue(slug):
    """
    A catalogue that exercises every rule the SQL repeats: no `color` ROLE (the `color` KIND is the dimension), demo,
    licensed, unknown and own sources, verified or not, a picture whose address is not a managed one, inactive, used
    and unpublished variants, stock, a model without colours, one without variants, and covers whose host the SQL must
    read like `urlsplit` (user information, port, upper case, `//host`, a managed address on another host, upper-case
    hex, a `javascript:` address).
    """
    from django.contrib.auth import get_user_model
    from django.utils import timezone
    from django.utils.text import slugify
    from decimal import Decimal

    from store.models import BranchStock, Product, ProductVariantOption

    company = _p3_company(slug, 'Catálogo hostil')
    actor = get_user_model().objects.create_user(username=f'{slug}-actor', password='x')
    tone = device_catalog.create_attribute(company=company, name='Tono', kind='color')          # role `other`
    capacity = device_catalog.create_attribute(company=company, name='Capacidad', role='capacity')
    sim = device_catalog.create_attribute(company=company, name='SIM', role='sim')
    region = device_catalog.create_attribute(company=company, name='Región', role='region')
    material = device_catalog.create_attribute(company=company, name='Material')                # in no list

    def opt(attribute, label, sort, swatch=''):
        return device_catalog.create_option(company=company, attribute_id=attribute.pk, label=label,
                                            swatch_hex=swatch, sort_order=sort)

    grafito, arena = opt(tone, 'Grafito', 0, '#333333'), opt(tone, 'Arena', 1, '#C8B79E')
    lima, niebla, rosa = opt(tone, 'Lima', 2, '#B5D334'), opt(tone, 'Niebla', 3, '#DDDDDD'), opt(tone, 'Rosa', 4, '#F4A6C0')
    g64, g1t = opt(capacity, '64 GB', 0), opt(capacity, '1 TB', 1)
    # Same position, mixed case: both sides order by the lower-cased label, then the label («Dual», then «eSIM»).
    esim, dual = opt(sim, 'eSIM', 0), opt(sim, 'Dual', 0)
    eu = opt(region, 'Europa', 0)
    alu = opt(material, 'Aluminio', 0)

    one = device_catalog.create_model(company=company, name='Hostil Uno', is_published_online=True)
    model_palette.set_palette(one, option_ids=[grafito.pk, arena.pk, lima.pk, niebla.pk, g64.pk, g1t.pk, esim.pk,
                                               dual.pk, eu.pk, alu.pk], actor=actor)
    two = device_catalog.create_model(company=company, name='Hostil Dos', is_published_online=True)
    three = device_catalog.create_model(company=company, name='Hostil Tres', is_published_online=False)
    four = device_catalog.create_model(company=company, name='Hostil Cuatro', is_published_online=True)
    five = device_catalog.create_model(company=company, name='Hostil Cinco', is_published_online=True)
    extra = {name: device_catalog.create_model(company=company, name=name, is_published_online=True)
             for name in ('Hostil Seis', 'Hostil Siete', 'Hostil Ocho', 'Hostil Nueve', 'Hostil Diez', 'Hostil Once')}

    def variant(model, name, options, *, line='new', active=True, published=True, stock=0):
        if model == one and alu not in options:
            options = [*options, alu]       # every variant of a model carries the same attributes
        product = Product.objects.create(company=company, name=name, slug=slugify(name), price=Decimal('10.00'),
                                         inventory=0, is_active=True, is_published_online=published)
        device_catalog.set_variant(product, model_id=model.pk, condition_line=line,
                                   option_ids=[option.pk for option in options])
        Product.objects.filter(pk=product.pk).update(is_active=active)
        if stock:
            BranchStock.objects.create(branch=company.default_inventory_branch, product=product, quantity=stock)
        return product

    variant(one, 'Hostil Uno 64 Grafito', [g64, grafito, esim, eu], stock=2)
    variant(one, 'Hostil Uno 1TB Grafito', [g1t, grafito, dual, eu], published=False)
    variant(one, 'Hostil Uno 64 Arena usado', [g64, arena, esim, eu], line='used', stock=1)
    # A colour only an INACTIVE variant has, outside the palette (data from before the palette): no finish.
    legacy = variant(one, 'Hostil Uno 64 Rosa', [g64, niebla, esim, eu], active=False)
    ProductVariantOption.objects.filter(product=legacy, attribute=tone).update(option=rosa)
    variant(one, 'Hostil Uno 64 Lima', [g64, lima, esim, eu, alu])
    variant(two, 'Hostil Dos 64', [g64, esim])
    variant(four, 'Hostil Cuatro 1TB', [g1t], published=False)

    def photo(colour, kind, *, verified, primary=False, license='', attribution='', source_url=''):
        stored = storefront_media.store(company=company, actor=actor, raw=png_with_transparency(),
                                        provenance={'source_kind': kind, 'license': license,
                                                    'attribution': attribution, 'source_url': source_url})
        if verified:
            StorefrontImage.objects.filter(pk=stored.pk).update(license_verified_at=timezone.now())
        return ModelFinishImage.objects.create(company=company, model=one, color_option=colour, image_url=stored.url,
                                               width=1, height=1, is_primary=primary)

    photo(grafito, 'demo', verified=True, primary=True, license='Recurso de prueba', attribution='Autor de prueba',
          source_url='https://banco.example/x')
    photo(arena, 'licensed_stock', verified=True, primary=True, license='Licencia de prueba')
    photo(arena, 'unknown', verified=False)
    odd = photo(arena, 'own_photo', verified=True)
    # The same file named with upper-case hex: not a managed address, so no provenance and never public.
    ModelFinishImage.objects.filter(pk=odd.pk).update(
        image_url=odd.image_url.replace(storefront_media.managed_public_id(odd.image_url),
                                        storefront_media.managed_public_id(odd.image_url).upper()))
    photo(lima, 'own_photo', verified=False, primary=True)

    covers = {
        one: 'https://user:secret@Evil.Example.COM:8443/x.png?firma=1',
        two: '//cdn.example.org/a.png',
        # A managed-looking path on ANOTHER host is that host's picture, never one of ours (review of #489).
        three: f'https://cdn.example.net/api/storefront/images/{"a" * 32}?v=1',
        four: f'/api/storefront/images/{"A" * 32}',
        five: 'javascript:alert(1)',
        # Whitespace at both ends is trimmed on both sides (urlsplit drops it); then it is the shop's own path.
        extra['Hostil Seis']: f'  /api/storefront/images/{"b" * 32}\n',
        extra['Hostil Siete']: 'https://[2001:DB8::1]:8443/x.png',
        extra['Hostil Ocho']: 'https://cdn.example.org/b.png\n',
        extra['Hostil Nueve']: f'https://attacker.example/api/storefront/images/{"c" * 32}',
        # Brackets that are not an IPv6 address: `urlsplit` refuses them (ValueError), so both sides say `other`.
        extra['Hostil Diez']: 'https://[foo]/x.png',
        extra['Hostil Once']: 'https://[1.2.3.4]/x.png',
    }
    for model, address in covers.items():
        ProductModel.objects.filter(pk=model.pk).update(image_url=address)
    ProductModel.objects.filter(pk=three.pk).update(reference_key='ref-hostil-tres')
    ProductModel.objects.filter(pk=five.pk).update(is_active=False)
    return company


@skipUnless(connection.vendor == 'postgresql', 'the SQL script is PostgreSQL')
class CatalogPhotoInventorySqlTest(InventoryShop):
    """The report statement of the file, on the test database, row for row and column for column."""

    def sql_rows(self, company):
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('catvis.company', %s, true)", [company.slug])
            cursor.execute(report_query())
            names = [column.name for column in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

    def assertAgrees(self, company):
        out = io.StringIO()
        call_command('catalog_photo_inventory', '--company', company.slug, '--json', stdout=out)
        expected = command_rows(json.loads(out.getvalue()))
        found = keyed(self.sql_rows(company))
        self.assertEqual(set(found), set(expected))
        for key, row in expected.items():
            self.assertEqual(found[key], row, key)
        return found

    def test_the_file_is_read_only_and_writes_nothing(self):
        text = SQL_FILE.read_text()
        self.assertIn('BEGIN TRANSACTION READ ONLY;', text)
        self.assertTrue(text.rstrip().endswith('ROLLBACK;'))
        for word in ('INSERT', 'UPDATE', 'DELETE', 'ALTER', 'DROP', 'TRUNCATE', 'GRANT', 'COMMIT', 'CREATE', 'COPY'):
            self.assertNotRegex(text, rf'(?m)^[^-\n]*\b{word}\b', word)

    def test_the_sql_agrees_with_the_command_on_the_shop(self):
        self.uploaded(self.blue, SUPPLIER)
        found = self.assertAgrees(self.company)
        self.assertEqual(found[(self.model.slug, 'Negro')]['status'], 'ok')
        self.assertEqual(found[(self.model.slug, 'Azul')]['status'], 'pending_verification')

    def test_the_sql_agrees_with_the_command_on_a_hostile_catalogue(self):
        company = hostile_catalogue('pc-hostil-sql')
        found = self.assertAgrees(company)
        statuses = {key: row['status'] for key, row in found.items()}
        self.assertEqual(statuses[('hostil-uno', 'Grafito')], 'demo_only')
        self.assertEqual(statuses[('hostil-uno', 'Arena')], 'ok')
        self.assertEqual(statuses[('hostil-uno', 'Lima')], 'pending_verification')
        self.assertEqual(statuses[('hostil-uno', 'Niebla')], 'missing')
        self.assertNotIn(('hostil-uno', 'Rosa'), statuses, 'a colour only an inactive variant has is no finish')
        self.assertEqual(statuses[('hostil-dos', None)], 'no_colour')
        covers = {slug: row['cover'] for (slug, _finish), row in found.items()}
        self.assertEqual(covers, {'hostil-uno': 'external evil.example.com', 'hostil-dos': 'external cdn.example.org',
                                  'hostil-tres': 'external cdn.example.net', 'hostil-cuatro': 'other',
                                  'hostil-cinco': 'other', 'hostil-seis': 'managed',
                                  'hostil-siete': 'external 2001:db8::1', 'hostil-ocho': 'external cdn.example.org',
                                  'hostil-nueve': 'external attacker.example', 'hostil-diez': 'other',
                                  'hostil-once': 'other'})
        self.assertEqual(found[('hostil-uno', 'Grafito')]['sims'], 'Dual, eSIM')

    def test_it_never_selects_a_person_a_licence_text_or_an_address(self):
        company = hostile_catalogue('pc-hostil-pii')
        text = json.dumps(self.sql_rows(company), default=str)
        for secret in ('pc-hostil-pii-actor', 'Licencia de prueba', 'Autor de prueba', 'banco.example', 'secret',
                       'firma', '/api/storefront/images/', 'javascript'):
            self.assertNotIn(secret, text)


@skipUnless(connection.vendor == 'postgresql', 'the SQL script and READ ONLY transactions are PostgreSQL')
@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT)
class CatalogPhotoInventoryReadOnlyTest(TransactionTestCase):
    """
    Outside a test transaction, as on production: the command's transaction is READ ONLY (a write inside it is refused
    by the database), and the FILE itself, run by `psql` with its BEGIN/ROLLBACK and an unknown-slug guard, agrees
    with the command.
    """

    def psql(self, slug):
        if not shutil.which('psql'):
            # In CI the runner has psql: a missing one is a broken runner, never a silent skip.
            if os.environ.get('CI'):
                self.fail('psql is not installed on this CI runner')
            self.skipTest('psql is not installed')
        db = connection.settings_dict
        env = {**os.environ, 'PGHOST': db.get('HOST') or 'localhost', 'PGPORT': str(db.get('PORT') or 5432),
               'PGUSER': db.get('USER') or '', 'PGPASSWORD': db.get('PASSWORD') or '', 'PGDATABASE': db['NAME'],
               'PGOPTIONS': '-c default_transaction_read_only=on'}
        return subprocess.run(['psql', '--csv', '-X', '-q', '-v', f'company={slug}', '-f', str(SQL_FILE)],
                              env=env, capture_output=True, text=True, timeout=60)

    def test_a_write_inside_the_command_is_refused_by_the_database(self):
        company = _p3_company('pc-solo-lectura', 'Solo lectura')

        def writes(found):
            Company.objects.filter(pk=found.pk).update(name='Escrito')
            return {}

        with patch('store.management.commands.catalog_photo_inventory.inventory', side_effect=writes):
            with self.assertRaisesRegex(InternalError, 'read-only'):
                call_command('catalog_photo_inventory', '--company', company.slug, stdout=io.StringIO())
        company.refresh_from_db()
        self.assertEqual(company.name, 'Solo lectura')

    def test_the_file_run_by_psql_agrees_with_the_command(self):
        company = hostile_catalogue('pc-hostil-psql')
        run = self.psql(company.slug)
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = []
        for row in csv.DictReader(line for line in io.StringIO(run.stdout) if line.strip()):
            converted = {}
            for column, value in row.items():
                if column in _INTEGERS:
                    converted[column] = int(value)
                elif column in _BOOLEANS:
                    converted[column] = value == 't'
                else:
                    converted[column] = value if value != '' else None
            rows.append(converted)
        out = io.StringIO()
        call_command('catalog_photo_inventory', '--company', company.slug, '--json', stdout=out)
        self.assertEqual(keyed(rows), command_rows(json.loads(out.getvalue())))

    def test_an_unknown_company_is_an_error_not_an_empty_report(self):
        run = self.psql('no-existe-esta-empresa')
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('No existe la empresa', run.stderr)
        self.assertEqual(run.stdout.strip(), '')
