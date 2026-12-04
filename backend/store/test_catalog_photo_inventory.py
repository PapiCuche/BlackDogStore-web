"""
CATALOG-VISUAL (docs/auditoria-catalogo-visual-2026-12.md) — two things the audit found without a test of their own:

  * `catalog_photo_inventory`: a READ-ONLY report, per model and finish, of what a company's catalogue has
    (capacities, colours, SIM, regions, variants, publication) and which finish photos exist, where they come from and
    which are still missing on the shop. It must write nothing and print no secret or personal data (no person, no
    licence text, no address of a picture), so the main session can run it on production.
  * the finish-image upload refuses hostile files at ITS route (wrong type, SVG with a script, HTML named PNG, a cut
    PNG, a GIF, an oversized file) without leaving a file behind, and keeps a polyglot only as re-encoded pixels.
"""
import io
import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import override_settings
from rest_framework.test import APIClient

from store import device_catalog, model_palette, storefront_media
from store.models import AdminAuditLog, ModelFinishImage, ProductModel, StorefrontImage
from store.test_finish_images import FinishApiBase, OWN, SUPPLIER
from store.test_storefront_media import png_with_transparency
from store.tests import _p2d_member, _p3_company

PNG_HEADER = b'\x89PNG\r\n\x1a\n'
SCRIPT = b"<html><script>alert('catvis')</script></html>"


class FinishUploadHardeningTest(FinishApiBase):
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
        ]
        for name, raw, content_type in cases:
            with self.subTest(name=name):
                res = self.post(SimpleUploadedFile(name, raw, content_type=content_type))
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual(res.json()['field'], 'file')
        self.assertEqual(StorefrontImage.objects.filter(company=self.company).count(), 0)
        self.assertEqual(ModelFinishImage.objects.count(), 0)

    @override_settings(STOREFRONT_IMAGE_MAX_UPLOAD_BYTES=4000)
    def test_an_oversized_file_is_refused_before_it_is_read(self):
        res = self.post(SimpleUploadedFile('enorme.png', png_with_transparency((400, 400)) + bytes(5000),
                                           content_type='image/png'))
        self.assertEqual(res.status_code, 413, res.content)
        self.assertEqual(StorefrontImage.objects.filter(company=self.company).count(), 0)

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


class CatalogPhotoInventorySqlTest(InventoryShop):
    """`backend/scripts/catalog_photo_inventory.sql` (for a database without the command yet) says what the command says."""

    def rows(self):
        from pathlib import Path

        from django.conf import settings
        from django.db import connection

        text = (Path(settings.BASE_DIR) / 'scripts' / 'catalog_photo_inventory.sql').read_text()
        self.assertIn('BEGIN TRANSACTION READ ONLY;', text)
        self.assertIn('ROLLBACK;', text)
        for word in ('INSERT', 'UPDATE', 'DELETE', 'ALTER', 'DROP', 'TRUNCATE', 'GRANT', 'COMMIT'):
            self.assertNotRegex(text, rf'(?im)^[^-]*\b{word}\b', word)
        query = '\n'.join(line for line in text.splitlines()
                          if not line.startswith(('--', '\\')) and line.strip() not in ('BEGIN TRANSACTION READ ONLY;',
                                                                                        'ROLLBACK;'))
        with connection.cursor() as cursor:
            cursor.execute(query.replace(":'company'", '%s').rstrip().rstrip(';'), [self.company.slug])
            names = [column.name for column in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

    def test_the_sql_agrees_with_the_command(self):
        self.uploaded(self.blue, SUPPLIER)
        report = self.report()['models'][0]
        rows = {row['finish']: row for row in self.rows()}
        self.assertEqual(set(rows), {row['colour'] for row in report['finishes']})
        for finish in report['finishes']:
            row = rows[finish['colour']]
            self.assertEqual((row['photos'], row['public_photos'], row['unverified'], row['status']),
                             (finish['photos'], finish['public_photos'], finish['unverified'], finish['status']))
            self.assertEqual(row['own_photo'], finish['by_source']['own_photo'])
            self.assertEqual(row['supplier_authorized'], finish['by_source']['supplier_authorized'])
        any_row = next(iter(rows.values()))
        self.assertEqual(any_row['capacities'], ', '.join(report['capacities']))
        self.assertEqual((any_row['variants'], any_row['variants_with_stock']),
                         (report['variants']['total'], report['variants']['with_stock']))
        self.assertEqual(any_row['cover'], 'external cdn.fabricante.example')

    def test_it_never_selects_a_person_a_licence_text_or_an_address(self):
        for row in self.rows():
            text = ' '.join(str(value) for value in row.values())
            for secret in (self.staff.username, 'Autorización escrita', 'Distribuidor S.A.', 'distribuidor.example',
                           '/api/storefront/images/', 'firma=secreta', 'Modelo ajeno'):
                self.assertNotIn(secret, text)
