"""
MEDIA-OPT-01 · PR A (docs/adr-media-retention.md §3) — what the public image pipeline does with a new upload.

  * D-MED-1: a HEIC/HEIF photo (an iPhone's factory setting) is accepted by the public pipeline and stored as JPEG,
    from its pixels, without metadata. The input format never reaches the storage.
  * D-MED-2: in the GALLERIES (a product's, a device's) and the storefront's web-only slots (the generic upload with
    `purpose=web`: hero, categories, campaigns), a PNG is stored as lossless WebP when that is smaller: the same
    visible pixels, the same transparency. Without `purpose=web` (the document logo) it stays PNG: a logo travels in
    e-mails and on paper. The bulk load stays PNG too (200 pictures in one request).
  * D-MED-3: the quality and the longest side are the company's, inside the platform's bounds; without them, the
    platform's.
"""
import atexit
import io
import random
import shutil
import tempfile
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from store import storefront_media
from store.models import CompanySettings, StorefrontImage
from store.test_storefront_media import jpeg, png_with_transparency
from store.tests import _p2d_member, _p3_company

_ROOT = tempfile.mkdtemp(prefix='media-opt-')
# Only the process that created it removes it, at exit (see test_parallel_tempdir_guard).
atexit.register(shutil.rmtree, _ROOT, True)

UPLOAD = '/api/admin/storefront/images/'


def heic(size=(200, 150), colour=(30, 140, 90)):
    import pillow_heif

    image = Image.new('RGB', size, colour)
    exif = Image.Exif()
    exif[0x010F] = 'Cámara del dueño'   # Make
    out = io.BytesIO()
    pillow_heif.from_pillow(image).save(out, format='HEIF', quality=90, exif=exif.tobytes())
    return out.getvalue()


def opaque_png(size=(160, 120)):
    """A screenshot-like picture: flat colours and a few sharp shapes (what PNG is used for)."""
    image = Image.new('RGB', size, (245, 245, 245))
    for x in range(20, 140):
        for y in range(30, 50):
            image.putpixel((x, y), (20, 20, 20))
    out = io.BytesIO()
    image.save(out, format='PNG')
    return out.getvalue()


def noisy_jpeg(size=(900, 600), seed=7):
    """A photo-like picture: noise, so the quality really changes the weight."""
    rng = random.Random(seed)
    image = Image.frombytes('RGB', size, bytes(rng.randrange(256) for _ in range(size[0] * size[1] * 3)))
    out = io.BytesIO()
    image.save(out, format='JPEG', quality=95)
    return out.getvalue()


def pixels(content: bytes, mode='RGBA'):
    return list(Image.open(io.BytesIO(content)).convert(mode).getdata())


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT)
class MediaOptBase(TestCase):
    def setUp(self):
        cache.clear()
        self.company = _p3_company('mopt-tienda', 'Tienda Optimizada')
        self.manager, _ = _p2d_member(self.company, 'mopt_gestor', ['company.view', 'company.manage'])

    def stored_bytes(self, image: StorefrontImage) -> bytes:
        from store import evidence_storage

        with evidence_storage.open_stream(image.storage_key) as handle:
            return handle.read()

    def settings_row(self, **values):
        CompanySettings.objects.filter(company=self.company).update(**values)


class HeicUploadTest(MediaOptBase):
    def test_a_heic_photo_is_accepted_and_stored_as_jpeg_without_metadata(self):
        client = APIClient()
        client.force_authenticate(self.manager)
        res = client.post(f'{UPLOAD}?company={self.company.pk}',
                          {'file': SimpleUploadedFile('IMG_0001.HEIC', heic(), content_type='image/heic')},
                          format='multipart')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['mime_type'], 'image/jpeg')
        self.assertEqual((res.data['width'], res.data['height']), (200, 150))
        image = StorefrontImage.objects.get(public_id=res.data['id'])
        self.assertTrue(image.storage_key.endswith('.jpg'))
        stored = Image.open(io.BytesIO(self.stored_bytes(image)))
        self.assertEqual(stored.format, 'JPEG')
        self.assertEqual(len(stored.getexif()), 0, 'the HEIC metadata reached the storage')

    def test_a_heic_photo_is_stored_as_jpeg_in_a_gallery_too(self):
        image = storefront_media.store(company=self.company, actor=None, raw=heic(), audit=False, prefer_webp=True)
        self.assertEqual(image.mime_type, 'image/jpeg')


class ReviewFixesTest(MediaOptBase):
    def test_a_transparent_heic_is_png_unless_webp_is_asked(self):
        # Review of #528: the document logo (no `prefer_webp`) never becomes WebP, even from a HEIC with alpha.
        import pillow_heif

        image = Image.new('RGBA', (120, 80), (0, 0, 0, 0))
        image.paste((200, 30, 30, 255), (30, 20, 90, 60))
        out = io.BytesIO()
        pillow_heif.from_pillow(image).save(out, format='HEIF', quality=-1)
        plain = storefront_media.process(out.getvalue())
        self.assertEqual((plain.mime_type, plain.has_alpha), ('image/png', True))
        self.assertEqual(storefront_media.process(out.getvalue(), prefer_webp=True).mime_type, 'image/webp')

    def test_the_finish_import_hashes_what_the_company_stores(self):
        # Review of #528: with a company quality, the stored form differs from the platform's; the duplicate check
        # of the colour-image import must know the stored form's hash.
        import hashlib

        from store import finish_manifest

        self.settings_row(image_quality=70)
        raw = noisy_jpeg()
        stored = storefront_media.store(company=self.company, actor=None, raw=raw, audit=False)
        _source, digests = finish_manifest._hashes(raw, company=self.company)
        self.assertIn(hashlib.sha256(self.stored_bytes(stored)).hexdigest(), digests)


class LosslessWebpTest(MediaOptBase):
    def test_a_gallery_png_cut_out_is_stored_as_lossless_webp_with_the_same_pixels(self):
        raw = png_with_transparency((300, 200))
        image = storefront_media.store(company=self.company, actor=None, raw=raw, audit=False, prefer_webp=True)
        self.assertEqual(image.mime_type, 'image/webp')
        self.assertTrue(image.storage_key.endswith('.webp'))
        self.assertTrue(image.has_alpha)
        self.assertEqual(pixels(self.stored_bytes(image)), pixels(raw), 'lossless means the very same pixels')

    def test_an_opaque_gallery_png_is_stored_as_lossless_webp(self):
        raw = opaque_png()
        image = storefront_media.store(company=self.company, actor=None, raw=raw, audit=False, prefer_webp=True)
        self.assertEqual(image.mime_type, 'image/webp')
        self.assertFalse(image.has_alpha)
        self.assertEqual(pixels(self.stored_bytes(image), 'RGB'), pixels(raw, 'RGB'))

    def test_the_webp_is_kept_only_when_it_weighs_less(self):
        raw = png_with_transparency((300, 200))
        as_png = storefront_media.process(raw)
        with mock.patch.object(storefront_media, '_lossless_webp', return_value=b'x' * (len(as_png.content) + 1)):
            processed = storefront_media.process(raw, prefer_webp=True)
        self.assertEqual(processed.mime_type, 'image/png')
        self.assertEqual(processed.content, as_png.content)

    def test_a_gallery_jpeg_stays_jpeg(self):
        # A JPEG has already lost what it lost: turning it into WebP would be a second lossy pass, not a saving.
        image = storefront_media.store(company=self.company, actor=None, raw=jpeg(), audit=False, prefer_webp=True)
        self.assertEqual(image.mime_type, 'image/jpeg')

    def test_the_generic_upload_keeps_png(self):
        # Logos and document images go through it: a logo travels in e-mails, and not every client shows WebP.
        image = storefront_media.store(company=self.company, actor=None, raw=png_with_transparency(), audit=False)
        self.assertEqual(image.mime_type, 'image/png')

    def test_the_galleries_ask_for_webp(self):
        # Each gallery's own tests store through it; here, that every gallery writer asks for WebP.
        # The bulk load (`import_media`) does not: up to 200 pictures in one request, ~1 s each in lossless WebP.
        from store import product_media, unit_media

        for module, writers in ((product_media, 1), (unit_media, 2)):
            with self.subTest(module=module.__name__):
                with open(module.__file__, encoding='utf-8') as handle:
                    source = handle.read()
                self.assertEqual(source.count('storefront_media.store('), writers)
                self.assertEqual(source.count('prefer_webp=True'), writers,
                                 f'{module.__name__} stores without asking for WebP')


class WebOnlySlotUploadTest(MediaOptBase):
    def post(self, **extra):
        client = APIClient()
        client.force_authenticate(self.manager)
        body = {'file': SimpleUploadedFile('recorte.png', png_with_transparency((300, 200)), content_type='image/png'),
                **extra}
        return client.post(f'{UPLOAD}?company={self.company.pk}', body, format='multipart')

    def test_a_web_only_slot_stores_its_cut_out_as_webp(self):
        res = self.post(purpose='web')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['mime_type'], 'image/webp')
        self.assertTrue(res.data['has_alpha'])

    def test_without_the_purpose_the_upload_keeps_png(self):
        for extra in ({}, {'purpose': 'document'}, {'purpose': 'WEB '}):
            with self.subTest(extra=extra):
                res = self.post(**extra)
                self.assertEqual(res.status_code, 201, res.data)
                self.assertEqual(res.data['mime_type'], 'image/png')


class CompanyQualityTest(MediaOptBase):
    def test_the_company_quality_changes_the_weight_of_a_photo(self):
        raw = noisy_jpeg()
        self.settings_row(image_quality=95)
        high = storefront_media.store(company=self.company, actor=None, raw=raw, audit=False)
        self.settings_row(image_quality=70)
        low = storefront_media.store(company=self.company, actor=None, raw=raw, audit=False)
        self.assertLess(low.byte_size, high.byte_size)

    def test_without_a_company_value_the_platform_quality_applies(self):
        raw = noisy_jpeg()
        self.settings_row(image_quality=None)
        default = storefront_media.store(company=self.company, actor=None, raw=raw, audit=False)
        self.assertEqual(default.byte_size, len(storefront_media.process(raw).content))

    def test_the_company_longest_side_shrinks_a_large_photo(self):
        self.settings_row(image_max_edge=1200)
        image = storefront_media.store(company=self.company, actor=None, raw=noisy_jpeg((2000, 1000)), audit=False)
        self.assertEqual((image.width, image.height), (1200, 600))

    def test_a_small_picture_is_never_enlarged(self):
        self.settings_row(image_max_edge=1200)
        image = storefront_media.store(company=self.company, actor=None, raw=jpeg((300, 200)), audit=False)
        self.assertEqual((image.width, image.height), (300, 200))

    def test_another_company_keeps_its_own_values(self):
        other = _p3_company('mopt-otra', 'Otra Tienda')
        self.settings_row(image_max_edge=1200)
        image = storefront_media.store(company=other, actor=None, raw=noisy_jpeg((2000, 1000)), audit=False)
        self.assertEqual((image.width, image.height), (2000, 1000))


class CompanyImageSettingsApiTest(MediaOptBase):
    def patch(self, body, user=None):
        client = APIClient()
        client.force_authenticate(user or self.manager)
        return client.patch(f'/api/admin/company-settings/?company={self.company.pk}', body, format='json')

    def test_the_company_writes_its_quality_and_longest_side(self):
        res = self.patch({'image_quality': '82', 'image_max_edge': '1600'})
        self.assertEqual(res.status_code, 200, res.content)
        row = CompanySettings.objects.get(company=self.company)
        self.assertEqual((row.image_quality, row.image_max_edge), (82, 1600))
        self.assertEqual(self.patch({'image_quality': '', 'image_max_edge': ''}).status_code, 200)
        row.refresh_from_db()
        self.assertEqual((row.image_quality, row.image_max_edge), (None, None))

    def test_values_outside_the_platform_bounds_are_refused(self):
        for body in ({'image_quality': '69'}, {'image_quality': '96'}, {'image_max_edge': '1199'},
                     {'image_max_edge': '2401'}, {'image_quality': 'alta'}):
            with self.subTest(body=body):
                self.assertEqual(self.patch(body).status_code, 400)

    def test_reading_the_settings_is_not_enough_to_change_them(self):
        reader, _ = _p2d_member(self.company, 'mopt_lector', ['company.view'])
        self.assertEqual(self.patch({'image_quality': '80'}, user=reader).status_code, 403)
        self.assertIsNone(CompanySettings.objects.get(company=self.company).image_quality)
