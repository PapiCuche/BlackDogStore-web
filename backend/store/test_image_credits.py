"""
R25 · IMAGE-CREDITS-01 (D-PRC-9) — visible author and licence credits for CC BY / CC BY-SA pictures.

What is fixed here:

  * the licence text is read with a STRICT allowlist: CC BY and CC BY-SA, versions 2.0, 2.5, 3.0 and 4.0. The deed
    address is built from the allowlist, never copied from what staff typed. NC/ND forms, other versions and anything
    that is not Creative Commons give no credit;
  * a credit exists only for a picture the shop already shows (licence verified by a person) whose licence requires
    attribution. Nothing is verified or published by this feature;
  * the guard: verifying the licence of a CC BY* picture is refused (400, under its field) without its author and its
    source address, and NC/ND or unrecognised CC forms are refused outright. Uploading and editing stay as they were;
  * a CC BY* file that cannot be credited is never on the shop, even if it was verified before the guard existed;
  * the public payloads add `credit` (null when none) and nothing else of the provenance;
  * `GET /api/storefront/image-credits/` lists the credited pictures the shop shows, for the host's company only.
"""
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from store import device_catalog, image_credits, storefront_media
from store.models import StorefrontImage
from store.test_device_commerce import DeviceShop, _client
from store.test_finish_images import _ROOT, OWN, SUPPLIER, FinishApiBase

BY_SA_4 = 'https://creativecommons.org/licenses/by-sa/4.0/'
#: Fictional author and source: the shape production stores (licence with its deed address in parentheses).
CC_BY_SA = {'source_kind': 'licensed_stock',
            'license': f'CC BY-SA 4.0 ({BY_SA_4})',
            'source_url': 'https://commons.example.org/wiki/File:Telefono_azul.jpg',
            'attribution': 'Autor: Ana Fotógrafa · Adaptación: fondo eliminado y WebP (Tienda)'}
EXPECTED_CREDIT = {
    'author_text': 'Autor: Ana Fotógrafa · Adaptación: fondo eliminado y WebP (Tienda)',
    'license_name': 'CC BY-SA 4.0',
    'license_url': BY_SA_4,
    'source_url': 'https://commons.example.org/wiki/File:Telefono_azul.jpg',
    'share_alike': True,
}


#: Re-review of #553: an explicit CC BY mention next to a public-domain or CC0 one is still the attribution family.
MIXED = ('CC BY-SA 4.0, based on a public domain work', 'Public domain / CC BY-SA 4.0', 'CC BY 4.0 (antes CC0)')
#: Delta review of #553: a bare «BY-SA x.y» anywhere in the text is the family too.
BARE_BY = ('Licencia BY-SA 4.0', 'Wikimedia Commons BY-SA 4.0', 'Licensed under BY-SA 4.0', 'dual: GFDL and BY-SA 3.0')
#: Re-review of #553: texts that merely contain «by», «reconocimiento» or «atribución» and a number are not.
NOT_CC = ('Autorizado por el proveedor; reconocimiento de marca Apple 2.0',
          'Licencia del proveedor (atribución: no exigida) 2.0', 'Autorización by 2/2026',
          'Distribuidor autorizado by 3 años')


class LicenceAllowlistTest(SimpleTestCase):
    def test_a_cc_by_mention_beside_public_domain_is_still_the_family_and_is_refused(self):
        for text in MIXED:
            with self.subTest(text):
                self.assertTrue(image_credits.is_creative_commons_attribution(text))
                self.assertIsNone(image_credits.recognise(text))
                self.assertEqual(image_credits.verification_refusal(text, '', '')[:2],
                                 ('license', 'license_unrecognised'))
                self.assertTrue(image_credits.blocks_shop(text, 'Autor: X', 'https://example.org/f'))

    def test_a_bare_by_with_a_version_anywhere_is_the_family(self):
        for text in BARE_BY:
            with self.subTest(text):
                self.assertTrue(image_credits.is_creative_commons_attribution(text))
                self.assertIsNotNone(image_credits.verification_refusal(text, '', ''))
                self.assertTrue(image_credits.blocks_shop(text, '', ''))

    def test_by_or_long_names_away_from_a_version_are_not_the_family(self):
        for text in NOT_CC:
            with self.subTest(text):
                self.assertFalse(image_credits.is_creative_commons_attribution(text))
                self.assertIsNone(image_credits.verification_refusal(text, '', ''))
                self.assertFalse(image_credits.blocks_shop(text, '', ''))

    def test_recognised_forms(self):
        cases = {
            f'CC BY-SA 4.0 ({BY_SA_4})': ('CC BY-SA 4.0', BY_SA_4, True),
            'cc-by-sa 3.0': ('CC BY-SA 3.0', 'https://creativecommons.org/licenses/by-sa/3.0/', True),
            'CC BY 2.0': ('CC BY 2.0', 'https://creativecommons.org/licenses/by/2.0/', False),
            '  CC   by  2.5 ': ('CC BY 2.5', 'https://creativecommons.org/licenses/by/2.5/', False),
            'CC_BY_4.0': ('CC BY 4.0', 'https://creativecommons.org/licenses/by/4.0/', False),
            'Creative Commons Atribución-CompartirIgual 4.0 Internacional':
                ('CC BY-SA 4.0', BY_SA_4, True),
            'Creative Commons Attribution 3.0 Unported':
                ('CC BY 3.0', 'https://creativecommons.org/licenses/by/3.0/', False),
            'CC BY 4.0 https://creativecommons.org/licenses/by/4.0/deed.es':
                ('CC BY 4.0', 'https://creativecommons.org/licenses/by/4.0/', False),
            'CC BY-SA 4.0 (http://creativecommons.org/licenses/by-sa/4.0/legalcode)': ('CC BY-SA 4.0', BY_SA_4, True),
            # Review of #553: the long names and the bare short form, without the «CC» prefix.
            'BY-SA 4.0': ('CC BY-SA 4.0', BY_SA_4, True),
            'Attribution 4.0 International': ('CC BY 4.0', 'https://creativecommons.org/licenses/by/4.0/', False),
            'Atribución-CompartirIgual 4.0': ('CC BY-SA 4.0', BY_SA_4, True),
            'Attribution-ShareAlike 4.0 International': ('CC BY-SA 4.0', BY_SA_4, True),
            # Typographic dashes (U+2010…U+2015, U+2212) read as a hyphen.
            'CC BY\u2010SA 4.0': ('CC BY-SA 4.0', BY_SA_4, True),
            'CC BY\u2013SA 3.0': ('CC BY-SA 3.0', 'https://creativecommons.org/licenses/by-sa/3.0/', True),
            'CC BY\u2212SA 2.5': ('CC BY-SA 2.5', 'https://creativecommons.org/licenses/by-sa/2.5/', True),
        }
        for text, (name, url, share_alike) in cases.items():
            with self.subTest(text):
                found = image_credits.recognise(text)
                self.assertIsNotNone(found)
                self.assertEqual((found.name, found.url, found.share_alike), (name, url, share_alike))
                self.assertTrue(image_credits.is_creative_commons_attribution(text))

    def test_attribution_cc_forms_outside_the_allowlist_are_not_recognised(self):
        for text in ('CC BY-NC 4.0', 'CC BY-ND 4.0', 'CC BY-NC-SA 4.0', 'CC BY-NC-ND 3.0', 'cc by nc 2.0',
                     'CC BY 1.0', 'CC BY-SA 3.0 DE', 'CC BY', 'Creative Commons', 'CC BY-SA 5.0',
                     # The deed address in the text must be the one of the same licence, on creativecommons.org.
                     'CC BY 4.0 (https://evil.example/licenses/by/4.0/)',
                     'CC BY 4.0 (https://creativecommons.org/licenses/by-sa/4.0/)',
                     'CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/?x=<script>)',
                     'CC BY 4.0 (javascript:alert(1))',
                     'CC BY 4.0 <a href="https://evil.example">x</a>',
                     # Review of #553: NC/ND long names and bare short forms are the family too (fail-safe).
                     'Attribution-NonCommercial 4.0 International', 'BY-NC 4.0', 'by-nd 3.0',
                     'Reconocimiento-NoComercial 3.0', 'Atribución-SinObraDerivada 4.0', 'CC BY\u2014NC 4.0'):
            with self.subTest(text):
                self.assertIsNone(image_credits.recognise(text))
                self.assertTrue(image_credits.is_creative_commons_attribution(text))

    def test_nc_and_nd_are_flagged_as_restricted(self):
        for text in ('CC BY-NC 4.0', 'CC BY-ND 4.0', 'CC BY-NC-SA 4.0', 'Creative Commons Atribución-NoComercial 4.0',
                     'Attribution-NonCommercial 4.0 International', 'BY-NC 4.0', 'Atribución-SinObraDerivada 4.0',
                     'CC BY\u2014NC 4.0'):
            with self.subTest(text):
                self.assertTrue(image_credits.is_restricted(text))
        for text in ('CC BY-SA 4.0', 'CC BY 2.0', 'CC0 1.0'):
            with self.subTest(text):
                self.assertFalse(image_credits.is_restricted(text))

    def test_licences_without_attribution_are_not_creative_commons_attribution(self):
        for text in ('CC0 1.0', 'CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/)',
                     'Creative Commons Zero', 'Unsplash License', 'Autorización escrita del distribuidor, 2026-11',
                     'Recurso de demostración interno', 'Dominio público', '',
                     # Review of #553: «cc» alone is a copy line, not a licence.
                     'Autorización por correo, cc gerencia', 'Autorización escrita, CC: compras'):
            with self.subTest(text):
                self.assertIsNone(image_credits.recognise(text))
                self.assertFalse(image_credits.is_creative_commons_attribution(text))

    def test_the_credit_built_from_the_provenance(self):
        self.assertEqual(image_credits.credit_from(CC_BY_SA['license'], f"  {CC_BY_SA['attribution']}  ",
                                                   CC_BY_SA['source_url']), EXPECTED_CREDIT)

    def test_no_credit_when_the_licence_needs_none_or_is_not_allowlisted(self):
        for license_text in ('CC0 1.0', 'Unsplash License', 'CC BY-NC 4.0', ''):
            with self.subTest(license_text):
                self.assertIsNone(image_credits.credit_from(license_text, 'Autor: X', 'https://example.org/f'))

    def test_a_source_address_that_is_not_a_web_page_is_not_shown(self):
        for address in ('javascript:alert(1)', 'data:text/html,x', 'ftp://example.org/f', '//example.org/f'):
            with self.subTest(address):
                self.assertIsNone(image_credits.credit_from('CC BY 4.0', 'Autor: X', address)['source_url'])

    def test_the_shop_never_shows_a_cc_by_file_it_cannot_credit(self):
        cases = [
            ('CC BY-SA 4.0', 'Autor: X', 'https://example.org/f', False),
            ('CC BY-SA 4.0', '', 'https://example.org/f', True),
            ('CC BY-SA 4.0', 'Autor: X', '', True),
            ('CC BY-NC 4.0', 'Autor: X', 'https://example.org/f', True),
            ('CC BY 1.0', 'Autor: X', 'https://example.org/f', True),
            ('CC0 1.0', '', '', False),
            ('Unsplash License', '', '', False),
            ('', '', '', False),
            ('Autorización por correo, cc gerencia', '', '', False),
            ('Attribution-ShareAlike 4.0 International', '', 'https://example.org/f', True),
        ]
        for license_text, attribution, source_url, blocked in cases:
            with self.subTest(license_text, attribution=attribution, source_url=source_url):
                self.assertEqual(image_credits.blocks_shop(license_text, attribution, source_url), blocked)


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT,
                   ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class VerificationGuardTest(FinishApiBase):
    def patch(self, image, body):
        with self.captureOnCommitCallbacks(execute=True):
            return self.api.patch(self.url(f'{image["id"]}/'), body, format='json')

    def stored(self, image):
        return StorefrontImage.objects.get(public_id=image['url'].rsplit('/', 1)[-1])

    def test_uploading_a_cc_by_picture_without_credit_is_still_allowed_and_stays_unverified(self):
        image = self.uploaded(self.blue, {**CC_BY_SA, 'attribution': '', 'source_url': ''})
        self.assertFalse(image['source']['license_verified'])
        self.assertFalse(image['public'])

    def test_verifying_without_the_author_is_refused_under_its_field(self):
        image = self.uploaded(self.blue, {**CC_BY_SA, 'attribution': ''})
        res = self.patch(image, {'license_verified': True})
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual((res.json()['field'], res.json()['code']), ('attribution', 'credit_required'))
        self.assertIn('autor', res.json()['detail'])
        self.assertIsNone(self.stored(image).license_verified_at)

    def test_verifying_without_the_source_is_refused_under_its_field(self):
        image = self.uploaded(self.blue, {**CC_BY_SA, 'source_url': ''})
        res = self.patch(image, {'license_verified': True})
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual((res.json()['field'], res.json()['code']), ('source_url', 'credit_required'))
        self.assertIsNone(self.stored(image).license_verified_at)

    def test_completing_the_credit_in_the_same_request_allows_verifying(self):
        image = self.uploaded(self.blue, {**CC_BY_SA, 'attribution': '', 'source_url': ''})
        res = self.patch(image, {'attribution': CC_BY_SA['attribution'], 'source_url': CC_BY_SA['source_url'],
                                 'license_verified': True})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()['source']['license_verified'])
        self.assertTrue(res.json()['public'])

    def test_a_complete_credit_is_verified_as_before(self):
        image = self.uploaded(self.blue, CC_BY_SA)
        self.assertEqual(self.patch(image, {'license_verified': True}).status_code, 200)
        self.assertEqual(self.stored(image).license_verified_by, self.staff)

    def test_nc_nd_and_unrecognised_cc_forms_are_refused(self):
        for license_text, code in (('CC BY-NC 4.0', 'license_restricted'), ('CC BY-ND 4.0', 'license_restricted'),
                                   ('CC BY 1.0', 'license_unrecognised'),
                                   ('CC BY-SA 3.0 DE', 'license_unrecognised')):
            with self.subTest(license_text):
                image = self.uploaded(self.blue, {**CC_BY_SA, 'license': license_text})
                res = self.patch(image, {'license_verified': True})
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual((res.json()['field'], res.json()['code']), ('license', code))
                self.assertIsNone(self.stored(image).license_verified_at)

    def test_a_cc_by_mention_beside_public_domain_cannot_be_verified(self):
        for text in MIXED:
            with self.subTest(text):
                image = self.uploaded(self.blue, {**CC_BY_SA, 'license': text, 'attribution': '', 'source_url': ''})
                res = self.patch(image, {'license_verified': True})
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual(res.json()['field'], 'license')
                self.assertIsNone(self.stored(image).license_verified_at)

    def test_a_cc_by_mention_beside_public_domain_verified_earlier_is_not_shown(self):
        public = _client(host=self.host)
        for text in MIXED:
            with self.subTest(text):
                image = self.uploaded(self.blue, {**CC_BY_SA, 'license': text, 'attribution': ''})
                StorefrontImage.objects.filter(public_id=image['url'].rsplit('/', 1)[-1]).update(
                    license_verified_at=timezone.now())
                body = public.get(f'/api/catalog/models/{self.model.slug}/').json()
                self.assertNotIn(image['url'], str(body))
                self.assertFalse(self.listing()[self.blue.pk]['images'][-1]['public'])

    def test_a_bare_by_with_a_version_cannot_be_verified_without_its_author(self):
        for text in BARE_BY:
            with self.subTest(text):
                image = self.uploaded(self.blue, {**CC_BY_SA, 'license': text, 'attribution': ''})
                res = self.patch(image, {'license_verified': True})
                self.assertEqual(res.status_code, 400, res.content)
                self.assertIsNone(self.stored(image).license_verified_at)

    def test_non_cc_texts_with_by_or_a_number_verify_as_before(self):
        for text in NOT_CC:
            with self.subTest(text):
                image = self.uploaded(self.blue, {'source_kind': 'supplier_authorized', 'license': text})
                self.assertEqual(self.patch(image, {'license_verified': True}).status_code, 200)

    def test_licences_without_attribution_verify_as_before(self):
        for provenance in (OWN, SUPPLIER, {'source_kind': 'licensed_stock', 'license': 'CC0 1.0'},
                           {'source_kind': 'licensed_stock', 'license': 'Unsplash License'}):
            with self.subTest(provenance):
                image = self.uploaded(self.blue, provenance)
                self.assertEqual(self.patch(image, {'license_verified': True}).status_code, 200)

    def test_the_guard_also_covers_a_variants_own_gallery(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from store import product_media
        from store.test_storefront_media import png_with_transparency

        own = product_media.add_image(product=self.new128, actor=self.staff, uploaded=SimpleUploadedFile(
            'propia.png', png_with_transparency(), content_type='image/png'))
        url = f'/api/admin/products/{own.product_id}/images/{own.pk}/{self.q}'
        with self.captureOnCommitCallbacks(execute=True):
            res = self.api.patch(url, {**CC_BY_SA, 'attribution': '', 'license_verified': True}, format='json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(res.json()['field'], 'attribution')
        self.assertIsNone(StorefrontImage.objects.get(
            public_id=own.image_url.rsplit('/', 1)[-1]).license_verified_at)
        with self.captureOnCommitCallbacks(execute=True):
            res = self.api.patch(url, {**CC_BY_SA, 'license_verified': True}, format='json')
        self.assertEqual(res.status_code, 200, res.content)


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT,
                   ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class PublicCreditTest(FinishApiBase):
    def setUp(self):
        super().setUp()
        self.new128blue = self.variant('Teléfono X 128 GB Azul', 'tx-128-azul', '3100.00', [self.gb128, self.blue])
        self.public = _client(host=self.host)

    def detail(self):
        res = self.public.get(f'/api/catalog/models/{self.model.slug}/')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def product_api(self, product):
        res = self.public.get(f'/api/products/?slug={product.slug}')
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        return (body['results'] if isinstance(body, dict) else body)[0]

    def test_a_verified_cc_by_sa_picture_carries_its_credit_on_every_gallery(self):
        self.published(self.blue, CC_BY_SA)
        body = self.detail()
        self.assertEqual(body['finish_images'][str(self.blue.pk)][0]['credit'], EXPECTED_CREDIT)
        row = {row['product_id']: row for row in body['variants']}[self.new128blue.pk]
        self.assertEqual(row['gallery'][0]['credit'], EXPECTED_CREDIT)
        self.assertEqual(self.product_api(self.new128blue)['images'][0]['credit'], EXPECTED_CREDIT)

    def test_shop_files_give_a_credit_only_to_a_verified_file(self):
        from store import finish_media

        image = self.uploaded(self.blue, CC_BY_SA)
        public_id = image['url'].rsplit('/', 1)[-1]
        found = finish_media.shop_files([image['url']], {self.company.pk})[(self.company.pk, public_id)]
        self.assertEqual((found.verified, found.credit), (False, None))
        self.verify(image)
        found = finish_media.shop_files([image['url']], {self.company.pk})[(self.company.pk, public_id)]
        self.assertEqual((found.verified, found.credit), (True, EXPECTED_CREDIT))

    def test_the_mobile_api_adds_the_credit_and_keeps_its_keys(self):
        self.published(self.blue, CC_BY_SA)
        res = self.public.get(f'/api/v1/storefront/{self.company.slug}/products/{self.new128blue.slug}/')
        self.assertEqual(res.status_code, 200, res.content)
        image = res.json()['images'][0]
        self.assertEqual(sorted(image), ['alt_text', 'credit', 'height', 'is_primary', 'url', 'width'])
        self.assertEqual(image['credit'], EXPECTED_CREDIT)

    def test_a_picture_without_required_attribution_has_a_null_credit(self):
        self.published(self.black, SUPPLIER)
        self.published(self.blue, {'source_kind': 'licensed_stock', 'license': 'CC0 1.0'})
        body = self.detail()
        self.assertIsNone(body['finish_images'][str(self.black.pk)][0]['credit'])
        self.assertIsNone(body['finish_images'][str(self.blue.pk)][0]['credit'])

    def test_an_unverified_cc_picture_stays_off_the_shop_and_gives_no_credit(self):
        image = self.uploaded(self.blue, CC_BY_SA)
        body = self.detail()
        self.assertNotIn(image['url'], str(body))
        self.assertNotIn('Ana Fotógrafa', str(body))

    def test_nothing_else_of_the_provenance_leaks(self):
        self.published(self.blue, CC_BY_SA)
        stored = StorefrontImage.objects.get(source_url=CC_BY_SA['source_url'])
        text = str(self.detail()) + str(self.product_api(self.new128blue))
        for leak in (CC_BY_SA['license'], stored.storage_key, 'licensed_stock', 'source_kind',
                     'license_verified', self.staff.username, "'license':", "'attribution':"):
            with self.subTest(leak):
                self.assertNotIn(leak, text)
        self.assertEqual(sorted(self.detail()['finish_images'][str(self.blue.pk)][0]),
                         ['alt_text', 'credit', 'height', 'is_demo', 'is_primary', 'url', 'view', 'width'])

    def test_a_cc_file_verified_before_the_guard_without_credit_is_not_shown(self):
        image = self.uploaded(self.blue, {**CC_BY_SA, 'attribution': ''})
        StorefrontImage.objects.filter(public_id=image['url'].rsplit('/', 1)[-1]).update(
            license_verified_at=timezone.now(), license_verified_by=self.staff)
        body = self.detail()
        self.assertNotIn(image['url'], str(body))
        self.assertEqual(device_catalog.variant_picture(self.new128blue), ('', True, False))
        # The panel says the same: not on the shop, and why.
        row = self.listing()[self.blue.pk]['images'][0]
        self.assertFalse(row['public'])
        self.assertIn('autor', row['hidden_reason'])
        # The licensing report counts it as not verified for the shop either.
        from store import catalog_image_sources
        report = catalog_image_sources.finish_coverage(self.company)
        self.assertEqual(report['summary']['verified_photo'], 0)

    def test_a_credited_cover_says_its_credit_on_the_model_page(self):
        from store.models import ProductModel
        from store.test_storefront_media import png_with_transparency

        stored = storefront_media.store(company=self.company, actor=self.staff, raw=png_with_transparency(),
                                        provenance={k: v for k, v in CC_BY_SA.items()})
        StorefrontImage.objects.filter(pk=stored.pk).update(license_verified_at=timezone.now())
        ProductModel.objects.filter(pk=self.model.pk).update(image_url=stored.url)
        body = self.detail()
        self.assertEqual(body['image_url'], stored.url)
        self.assertEqual(body['image_credit'], EXPECTED_CREDIT)


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT,
                   ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class CreditsPageTest(FinishApiBase):
    URL = '/api/storefront/image-credits/'

    def setUp(self):
        super().setUp()
        self.new128blue = self.variant('Teléfono X 128 GB Azul', 'tx-128-azul', '3100.00', [self.gb128, self.blue])
        self.public = _client(host=self.host)

    def credits(self, host=None):
        res = _client(host=host or self.host).get(self.URL)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['credits']

    def test_empty_when_no_credited_picture_is_shown(self):
        self.published(self.black, SUPPLIER)
        self.uploaded(self.blue, CC_BY_SA)            # not verified: not on the shop
        self.assertEqual(self.credits(), [])

    def test_lists_each_credited_picture_the_shop_shows_once(self):
        image = self.published(self.blue, CC_BY_SA)
        self.assertEqual(self.credits(), [{
            'model_name': 'Teléfono X', 'model_slug': self.model.slug, 'colour': 'Azul', 'url': image['url'],
            'credit': EXPECTED_CREDIT,
        }])

    def test_a_picture_of_a_colour_no_public_variant_has_is_not_listed(self):
        from store.models import Product

        self.published(self.blue, CC_BY_SA)
        Product.objects.filter(pk=self.new128blue.pk).update(is_published_online=False)
        self.assertEqual(self.credits(), [])

    def test_a_variant_the_shop_sells_is_listed_even_if_its_model_is_not_published(self):
        # Review of #553: `/api/products/` shows the new variants of an unpublished or inactive model with their
        # finish picture, so their credit is listed too — without a link to a model page that does not exist.
        from store.models import ProductModel

        image = self.published(self.blue, CC_BY_SA)
        for change in ({'is_published_online': False}, {'is_active': False}):
            with self.subTest(change):
                ProductModel.objects.filter(pk=self.model.pk).update(**{'is_published_online': True,
                                                                         'is_active': True, **change})
                product = self.public.get(f'/api/products/?slug={self.new128blue.slug}').json()
                rows = product['results'] if isinstance(product, dict) else product
                self.assertEqual(rows[0]['images'][0]['credit'], EXPECTED_CREDIT)
                self.assertEqual(self.credits(), [{
                    'model_name': self.new128blue.name, 'model_slug': None, 'colour': 'Azul', 'url': image['url'],
                    'credit': EXPECTED_CREDIT,
                }])

    def test_the_query_count_does_not_grow_with_the_catalogue(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.published(self.blue, CC_BY_SA)
        client = _client(host=self.host)
        client.get(self.URL)                      # warms the configuration caches
        with CaptureQueriesContext(connection) as small:
            client.get(self.URL)
        from store.tests import _prod

        second = device_catalog.create_model(company=self.company, name='Teléfono Z')
        for index, colour in enumerate((self.black, self.blue)):
            product = _prod(self.company, f'Teléfono Z {index}', f'tz-{index}', price='900.00', inventory=0)
            device_catalog.set_variant(product, model_id=second.pk, condition_line='new',
                                       option_ids=[self.gb128.pk, colour.pk])
            self.published(colour, CC_BY_SA, model=second)
        with CaptureQueriesContext(connection) as large:
            body = client.get(self.URL).json()
        self.assertEqual(len(body['credits']), 3)
        self.assertEqual(len(large), len(small))
        with self.assertNumQueries(len(small)):
            client.get(self.URL)

    def test_scoped_to_the_hosts_company(self):
        self.published(self.blue, CC_BY_SA)
        other = OtherShop()
        other.build('creditos-otra')
        self.assertEqual(self.credits(host=other.host), [])
        # The client cannot choose another company.
        res = _client(host=other.host).get(f'{self.URL}?company={self.company.pk}&company_slug={self.company.slug}')
        self.assertEqual(res.json()['credits'], [])

    @override_settings(DEFAULT_STOREFRONT_COMPANY_SLUG='')
    def test_an_unresolved_host_gets_an_empty_list(self):
        self.published(self.blue, CC_BY_SA)
        self.assertEqual(self.credits(host='nadie.tienda.pe'), [])


class OtherShop(DeviceShop):
    """A second company with its own model and host, nothing credited."""
