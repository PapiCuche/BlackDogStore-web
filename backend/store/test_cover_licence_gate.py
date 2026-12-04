"""
COVER-LICENCE-GATE (docs/auditoria-catalogo-visual-2026-12.md §1, review of #488) — the model's COVER follows the rule
every other device picture already follows (owner, 2026-11-23: «Las nuevas fotografías requieren procedencia y
autorización comprobables antes de publicarse»; IMG-GATE-01): the shop shows it only when it is a managed upload of
the model's own company whose licence somebody verified. An external address (a manufacturer's CDN, another shop), an
upload nobody verified or another company's file is NOT served: `image_url` is '' in the public list and the public
page, so every surface built on them (cards, OpenGraph, JSON-LD, the page of a model without a line) shows its
placeholder. A verified demo resource is served and said (`image_is_demo`).

The panel keeps saving any cover (the company may keep a reference address while it obtains a licence): the panel
says whether the shop shows it (`cover_public`). A verified cover comes from «Usar como portada del modelo» on a
variant photo whose licence was verified (the licence is the file's, wherever it is shown).
"""
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.utils import timezone

from store import device_catalog, storefront_media
from store.models import ProductModel, StorefrontImage
from store.test_device_commerce import _client, _prod
from store.test_finish_images import FinishApiBase
from store.test_storefront_media import png_with_transparency
from store.tests import _p2d_member, _p3_company

EXTERNAL = 'https://store.example-cdn.invalid/fotos/telefono-x.png'


class CoverGateBase(FinishApiBase):
    def setUp(self):
        super().setUp()
        self.receive(self.new128)
        self.public = _client(host=self.host)

    def cover(self, address):
        ProductModel.objects.filter(pk=self.model.pk).update(image_url=address)

    def file(self, *, verified, kind=StorefrontImage.SOURCE_OWN_PHOTO, company=None):
        stored = storefront_media.store(company=company or self.company, actor=self.staff, raw=png_with_transparency(),
                                        provenance={'source_kind': kind, 'license': 'Licencia de prueba'})
        if verified:
            StorefrontImage.objects.filter(pk=stored.pk).update(license_verified_at=timezone.now())
        return stored.url

    def detail(self):
        res = self.public.get(f'/api/catalog/models/{self.model.slug}/')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def card(self):
        res = self.public.get('/api/catalog/models/')
        self.assertEqual(res.status_code, 200, res.content)
        [card] = [row for row in res.json()['results'] if row['slug'] == self.model.slug]
        return card


class PublicCoverGateTest(CoverGateBase):
    def test_an_external_cover_is_never_served(self):
        self.cover(EXTERNAL)
        self.assertEqual(self.detail()['image_url'], '')
        self.assertEqual(self.card()['image_url'], '')
        self.assertNotIn('example-cdn', str(self.detail()) + str(self.card()))

    def test_an_upload_nobody_verified_is_not_served(self):
        self.cover(self.file(verified=False))
        self.assertEqual(self.detail()['image_url'], '')
        self.assertEqual(self.card()['image_url'], '')

    def test_a_verified_upload_of_the_company_is_served(self):
        address = self.file(verified=True)
        self.cover(address)
        self.assertEqual(self.detail()['image_url'], address)
        self.assertEqual(self.card()['image_url'], address)
        # Not a demo: the key is absent, so every page and card keeps its known shape.
        self.assertNotIn('image_is_demo', self.detail())
        self.assertNotIn('image_is_demo', self.card())

    def test_a_verified_demo_resource_is_served_and_said(self):
        address = self.file(verified=True, kind=StorefrontImage.SOURCE_DEMO)
        self.cover(address)
        self.assertEqual((self.detail()['image_url'], self.detail()['image_is_demo']), (address, True))
        self.assertEqual((self.card()['image_url'], self.card()['image_is_demo']), (address, True))

    def test_another_companys_file_is_never_served_even_verified(self):
        other = _p3_company('pc-portada-otra', 'Otra')
        self.cover(self.file(verified=True, company=other))
        self.assertEqual(self.detail()['image_url'], '')
        self.assertEqual(self.card()['image_url'], '')

    def test_unverifying_hides_it_again(self):
        address = self.file(verified=True)
        self.cover(address)
        StorefrontImage.objects.filter(public_id=storefront_media.managed_public_id(address)).update(
            license_verified_at=None)
        self.assertEqual(self.card()['image_url'], '')

    def test_the_list_reads_the_licences_once_for_every_card(self):
        self.cover(self.file(verified=True))
        with CaptureQueriesContext(connection) as one:
            self.card()
        for n in range(3):
            model = device_catalog.create_model(company=self.company, name=f'Otro {n}', is_published_online=True)
            ProductModel.objects.filter(pk=model.pk).update(image_url=self.file(verified=True))
            product = _prod(self.company, f'Otro {n} 128', f'otro-{n}-128', price='1000.00', inventory=0)
            device_catalog.set_variant(product, model_id=model.pk, option_ids=[self.gb128.pk, self.black.pk])
        self.assertEqual(len(self.public.get('/api/catalog/models/').json()['results']), 4)
        with CaptureQueriesContext(connection) as four:
            self.card()
        self.assertEqual(len(four), len(one))


class AdminCoverStateTest(CoverGateBase):
    def admin_detail(self, api=None):
        res = (api or self.api).get(f'/api/admin/catalog/models/{self.model.pk}/{self.q}')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_the_panel_keeps_any_cover_and_says_whether_the_shop_shows_it(self):
        for address, public in ((EXTERNAL, False), (self.file(verified=False), False), (self.file(verified=True), True),
                                ('', False)):
            with self.subTest(address=address):
                self.cover(address)
                body = self.admin_detail()
                self.assertEqual(body['image_url'], address)       # saved as it is: a reference address stays
                self.assertEqual(body['cover_public'], public)

    def test_a_cover_can_still_be_saved_as_an_external_reference(self):
        with self.captureOnCommitCallbacks(execute=True):
            res = self.api.patch(f'/api/admin/catalog/models/{self.model.pk}/{self.q}', {'image_url': EXTERNAL},
                                 format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['image_url'], EXTERNAL)
        self.assertFalse(res.json()['cover_public'])
        self.assertEqual(self.detail()['image_url'], '')

    def test_a_viewer_reads_the_state_too(self):
        viewer, _ = _p2d_member(self.company, 'pc_portada_ver', ['company.view', 'products.view'])
        self.cover(EXTERNAL)
        self.assertFalse(self.admin_detail(_client(viewer))['cover_public'])
