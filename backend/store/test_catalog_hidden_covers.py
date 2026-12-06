"""
CATALOG-COVER-GAP — `catalog_hidden_covers`: a READ-ONLY report of every cover the shop stops showing with
COVER-LICENCE-GATE (#489), with what the owner needs to replace them in order: model, colour (for a per-finish
picture), published, source (host, or «subida al panel»), licence status, units in stock, units sold in the last N
days and a priority (published with stock or sales first, then published, then the rest).

It runs on production BEFORE this file is deployed (piped into `manage.py shell`), so it must import nothing the
production image lacks: the shop's rule is reproduced and pinned here to `storefront_media.shop_public_id` and
`device_catalog.public_covers`.
"""
import ast
import csv
import io
from datetime import timedelta
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.db import InternalError, connection
from django.test import TransactionTestCase
from django.utils import timezone

from store import device_catalog, storefront_media
from store.models import (
    AdminAuditLog, Company, ModelFinishImage, Product, ProductModel, StockMovement, StorefrontImage,
)
from store.test_finish_images import FinishApiBase
from store.test_storefront_media import png_with_transparency
from store.tests import _p3_company

COMMAND_FILE = Path(__file__).resolve().parent / 'management' / 'commands' / 'catalog_hidden_covers.py'
EXTERNAL = 'https://store.cdn-fabricante.example/fotos/telefono-x.png?firma=secreta'


class HiddenCoversShop(FinishApiBase):
    """«Teléfono X» (published, Negro new in stock) plus models covering every kind of cover."""

    def setUp(self):
        super().setUp()
        ProductModel.objects.filter(pk=self.model.pk).update(is_published_online=True, is_active=True)
        self.receive(self.new128)
        self.cover(self.model, EXTERNAL)

    # -- helpers ---------------------------------------------------------------------------------------------------

    def cover(self, model, address):
        ProductModel.objects.filter(pk=model.pk).update(image_url=address)

    def file(self, *, verified, kind=StorefrontImage.SOURCE_OWN_PHOTO, company=None):
        stored = storefront_media.store(company=company or self.company, actor=self.staff, raw=png_with_transparency(),
                                        provenance={'source_kind': kind, 'license': 'Licencia secreta de prueba'})
        if verified:
            StorefrontImage.objects.filter(pk=stored.pk).update(license_verified_at=timezone.now())
        return stored

    def model_named(self, name, *, published=True):
        model = device_catalog.create_model(company=self.company, name=name)
        ProductModel.objects.filter(pk=model.pk).update(is_published_online=published, is_active=True)
        model.refresh_from_db()
        return model

    def sell(self, product, quantity, *, days_ago=1, kind=StockMovement.SALE_EXIT):
        movement = StockMovement.objects.create(
            company=self.company, branch=self.branch, product=product, movement_type=kind, quantity=quantity,
            stock_before=10, stock_after=10, reason='Prueba')
        StockMovement.objects.filter(pk=movement.pk).update(created_at=timezone.now() - timedelta(days=days_ago))

    def run_report(self, *args, company=None):
        out, err = io.StringIO(), io.StringIO()
        call_command('catalog_hidden_covers', '--company', (company or self.company).slug, *args, stdout=out,
                     stderr=err)
        return out.getvalue(), err.getvalue()

    def rows(self, *args):
        out, _err = self.run_report(*args)
        return list(csv.DictReader(io.StringIO(out)))

    def row(self, model, nivel='modelo'):
        [found] = [r for r in self.rows() if r['slug_modelo'] == model.slug and r['nivel'] == nivel]
        return found


class HiddenCoverRowsTest(HiddenCoversShop):
    def test_an_external_cover_is_listed_with_its_host_only(self):
        row = self.row(self.model)
        self.assertEqual(row['modelo'], 'Teléfono X')
        self.assertEqual(row['color'], '')
        self.assertEqual(row['publicado'], 'sí')
        self.assertEqual(row['origen'], 'store.cdn-fabricante.example')
        self.assertEqual(row['licencia'], 'sin licencia (dirección externa)')
        self.assertEqual(row['tipo_archivo'], '')

    def test_an_upload_nobody_verified_is_listed_as_uploaded_from_the_panel(self):
        model = self.model_named('Teléfono Sin Verificar')
        self.cover(model, self.file(verified=False, kind=StorefrontImage.SOURCE_SUPPLIER_AUTHORIZED).url)
        row = self.row(model)
        self.assertEqual(row['origen'], 'subida al panel')
        self.assertEqual(row['licencia'], 'sin verificar')
        self.assertEqual(row['tipo_archivo'], 'supplier_authorized')

    def test_a_verified_upload_of_the_company_is_served_and_not_listed(self):
        model = self.model_named('Teléfono Verificado')
        self.cover(model, self.file(verified=True).url)
        self.assertEqual([r for r in self.rows() if r['slug_modelo'] == model.slug], [])

    def test_a_verified_file_written_under_another_host_is_listed(self):
        model = self.model_named('Teléfono Otro Host')
        self.cover(model, f'https://espejo.example{self.file(verified=True).url}')
        row = self.row(model)
        self.assertEqual(row['origen'], 'espejo.example')
        self.assertEqual(row['licencia'], 'verificada, pero con otro dominio delante')

    def test_a_file_of_another_company_is_listed_as_not_ours(self):
        other = _p3_company('pc-ocultas-ajena', 'Ajena')
        model = self.model_named('Teléfono Archivo Ajeno')
        self.cover(model, self.file(verified=True, company=other).url)
        row = self.row(model)
        self.assertEqual(row['origen'], 'subida al panel')
        self.assertEqual(row['licencia'], 'archivo inexistente o de otra empresa')

    def test_a_model_without_cover_is_not_listed(self):
        model = self.model_named('Teléfono Sin Portada')
        self.assertEqual([r for r in self.rows() if r['slug_modelo'] == model.slug], [])

    def test_a_finish_picture_only_the_host_rule_hides_is_listed_with_its_colour(self):
        stored = self.file(verified=True)
        ModelFinishImage.objects.create(
            company=self.company, model=self.model, color_option=self.black, width=1, height=1, is_primary=True,
            image_url=f'https://espejo.example{stored.url}')
        row = self.row(self.model, nivel='acabado')
        self.assertEqual((row['color'], row['origen']), ('Negro', 'espejo.example'))
        self.assertEqual(row['licencia'], 'verificada, pero con otro dominio delante')

    def test_a_variant_picture_only_the_host_rule_hides_is_listed_with_its_colour_and_name(self):
        stored = self.file(verified=True)
        Product.objects.filter(pk=self.new256.pk).update(image_url=f'https://espejo.example{stored.url}')
        row = self.row(self.model, nivel='variante')
        self.assertEqual((row['color'], row['variante']), ('Negro', 'Teléfono X 256 GB Negro'))

    def test_pictures_hidden_before_489_are_not_this_report(self):
        # An unverified finish photo and an external variant picture were already hidden by IMG-GATE-01.
        ModelFinishImage.objects.create(
            company=self.company, model=self.model, color_option=self.black, width=1, height=1, is_primary=True,
            image_url=self.file(verified=False).url)
        Product.objects.filter(pk=self.new256.pk).update(image_url=EXTERNAL)
        self.assertEqual({r['nivel'] for r in self.rows()}, {'modelo'})

    def test_another_companys_covers_never_appear(self):
        other = _p3_company('pc-ocultas-otra', 'Otra tienda')
        foreign = device_catalog.create_model(company=other, name='Modelo ajeno')
        self.cover(foreign, 'https://ajeno.example/x.png')
        self.assertNotIn('Modelo ajeno', self.run_report()[0])

    def test_an_unknown_company_is_an_error(self):
        with self.assertRaisesRegex(CommandError, 'No existe la empresa'):
            call_command('catalog_hidden_covers', '--company', 'no-existe', stdout=io.StringIO())


class HiddenCoverSignalsTest(HiddenCoversShop):
    def test_stock_and_net_sales_in_the_window(self):
        self.sell(self.new128, 3)
        self.sell(self.new256, 1, kind=StockMovement.CUSTOMER_RETURN)
        self.sell(self.new128, 5, days_ago=120)          # outside the window
        row = self.row(self.model)
        self.assertEqual(row['unidades_en_stock'], '1')
        self.assertEqual(row['vendidas_90_dias'], '2')

    def test_the_window_is_configurable(self):
        self.sell(self.new128, 5, days_ago=120)
        [row] = [r for r in self.rows('--days', '180')
                 if r['nivel'] == 'modelo' and r['slug_modelo'] == self.model.slug]
        self.assertEqual(row['vendidas_180_dias'], '5')

    def test_priority_published_with_stock_or_sales_then_published_then_the_rest(self):
        bare = self.model_named('Teléfono Publicado Sin Stock')
        hidden = self.model_named('Teléfono Oculto', published=False)
        self.cover(bare, 'https://a.example/1.png')
        self.cover(hidden, 'https://a.example/2.png')
        rows = [r for r in self.rows() if r['nivel'] == 'modelo']
        self.assertEqual([(r['modelo'], r['prioridad']) for r in rows], [
            ('Teléfono X', '1'), ('Teléfono Publicado Sin Stock', '2'), ('Teléfono Oculto', '3')])
        self.assertEqual(rows[2]['publicado'], 'no')

    def test_a_deactivated_model_is_not_published(self):
        ProductModel.objects.filter(pk=self.model.pk).update(is_active=False)
        row = self.row(self.model)
        self.assertEqual((row['publicado'], row['prioridad']), ('no', '3'))


class HiddenCoverOutputTest(HiddenCoversShop):
    def test_csv_on_stdout_and_a_spanish_summary_on_stderr(self):
        self.model_named('Teléfono Dos')        # no cover: not counted
        out, err = self.run_report()
        self.assertTrue(out.startswith('prioridad,nivel,modelo,slug_modelo,color,variante,publicado,origen,licencia,'
                                       'tipo_archivo,unidades_en_stock,vendidas_90_dias'))
        self.assertIn('Portadas ocultas por #489', err)
        self.assertIn('1 portada(s) oculta(s)', err)
        self.assertIn('prioridad 1: 1', err)
        self.assertIn('store.cdn-fabricante.example 1', err)
        self.assertIn('Sólo lectura', err)
        self.assertNotIn('Portadas ocultas', out)

    def test_it_writes_nothing_and_prints_no_person_licence_or_address(self):
        model = self.model_named('Teléfono Sin Verificar')
        self.cover(model, self.file(verified=False).url)
        audits, files, covers = (AdminAuditLog.objects.count(), StorefrontImage.objects.count(),
                                 dict(ProductModel.objects.values_list('pk', 'image_url')))
        out, err = self.run_report()
        for secret in (self.staff.username, 'Licencia secreta', 'firma=secreta', '/fotos/', '/api/storefront/images/'):
            self.assertNotIn(secret, out + err)
        self.assertEqual(AdminAuditLog.objects.count(), audits)
        self.assertEqual(StorefrontImage.objects.count(), files)
        self.assertEqual(dict(ProductModel.objects.values_list('pk', 'image_url')), covers)


class SameRuleAsTheShopTest(HiddenCoversShop):
    """The command reproduces the shop's rule (so it runs before #489 is deployed): pinned to the real one."""

    ADDRESSES = [
        '', '   ', '/api/storefront/images/{id}', ' /api/storefront/images/{id}/ ', '/api/storefront/images/{id}?v=2',
        '/api/storefront/images/{id}#x', 'https://espejo.example/api/storefront/images/{id}',
        '//espejo.example/api/storefront/images/{id}', '/api/storefront/images/{id}extra',
        '/api/storefront/images/{upper}', 'x/api/storefront/images/{id}', '\t/api/storefront/images/{id}\n',
    ]

    def test_the_public_id_rule_is_the_shops(self):
        from store.management.commands.catalog_hidden_covers import _shop_public_id

        hexid = 'ab' * 16
        for template in self.ADDRESSES:
            address = template.format(id=hexid, upper=hexid.upper())
            self.assertEqual(_shop_public_id(address), storefront_media.shop_public_id(address), repr(address))

    def test_every_listed_model_is_one_the_shop_does_not_serve_and_vice_versa(self):
        verified, unverified = self.file(verified=True), self.file(verified=False)
        demo = self.file(verified=True, kind=StorefrontImage.SOURCE_DEMO)
        for index, template in enumerate(self.ADDRESSES):
            for name, stored in (('v', verified), ('u', unverified), ('d', demo)):
                model = self.model_named(f'Regla {index}{name}')
                self.cover(model, template.format(id=stored.public_id, upper=stored.public_id.upper()))
        models = list(ProductModel.objects.filter(company=self.company))
        served = {pk for pk, (address, _demo) in device_catalog.public_covers(models).items() if address}
        listed = {r['slug_modelo'] for r in self.rows() if r['nivel'] == 'modelo'}
        expected = {m.slug for m in models if m.image_url.strip() and m.pk not in served}
        self.assertEqual(listed, expected)


class RunsWithoutThisFileDeployedTest(HiddenCoversShop):
    """Piped into `manage.py shell` on an image without this file: self-contained, the same output."""

    #: What production (R18.1) already has. Anything else would fail there with an ImportError.
    ALLOWED_IMPORTS = {
        'csv', 'datetime', 'collections', 're', 'urllib.parse', 'django.core.management.base', 'django.db',
        'django.db.models', 'django.utils', 'store.models', 'store.finish_media', 'store.storefront_media',
        '__future__', 'sys',
    }
    ALLOWED_NAMES = {
        'store.finish_media': {'colour_attribute_ids'},
        'store.storefront_media': {'managed_public_id'},
    }

    def test_it_imports_only_what_production_already_has(self):
        tree = ast.parse(COMMAND_FILE.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name, self.ALLOWED_IMPORTS)
            elif isinstance(node, ast.ImportFrom):
                self.assertIn(node.module, self.ALLOWED_IMPORTS)
                if node.module in self.ALLOWED_NAMES:
                    self.assertLessEqual({a.name for a in node.names}, self.ALLOWED_NAMES[node.module])

    def test_the_source_piped_into_a_shell_gives_the_same_report(self):
        namespace = {'__name__': 'piped'}
        exec(compile(COMMAND_FILE.read_text(), 'piped', 'exec'), namespace)
        out, err = io.StringIO(), io.StringIO()
        call_command(namespace['Command'](), company=self.company.slug, stdout=out, stderr=err)
        self.assertEqual(out.getvalue(), self.run_report()[0])


@skipUnless(connection.vendor == 'postgresql', 'READ ONLY transactions are PostgreSQL')
class HiddenCoversReadOnlyTest(TransactionTestCase):
    """Outside a test transaction, as on production: a write inside the command is refused by the database."""

    def test_a_write_inside_the_command_is_refused(self):
        company = _p3_company('pc-ocultas-lectura', 'Solo lectura')

        def writes(found, *_args, **_kwargs):
            Company.objects.filter(pk=found.pk).update(name='Escrito')
            return []

        with patch('store.management.commands.catalog_hidden_covers.hidden_covers', side_effect=writes):
            with self.assertRaisesRegex(InternalError, 'read-only'):
                call_command('catalog_hidden_covers', '--company', company.slug, stdout=io.StringIO(),
                             stderr=io.StringIO())
        company.refresh_from_db()
        self.assertEqual(company.name, 'Solo lectura')

