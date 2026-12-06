"""
Review of the trade-in photos (F): the evidence pipeline must not run out of memory on a small file.

`_strip` copied the pixels through `list(image.getdata())` — one Python tuple per pixel — at FULL resolution, before
`_resize`. A 60 MP photo (under the old limit) asked for several GB. The pipeline now resizes BEFORE it strips, strips
with `Image.frombytes` (one buffer, no tuples) and refuses anything above a lower pixel limit, or above Pillow's own
`Image.MAX_IMAGE_PIXELS`, before decoding. These callers are every evidence upload: service evidence and trade-in
photos.
"""
import io
import struct
import zlib
from unittest import mock

from django.test import SimpleTestCase, override_settings
from PIL import Image, PngImagePlugin

from store import evidence_images as pipeline


def _png_declaring(width, height):
    """A tiny valid PNG whose header claims `width` x `height`: a decompression bomb, a few hundred bytes."""
    buf = io.BytesIO()
    Image.new('RGB', (1, 1), (10, 20, 30)).save(buf, 'PNG')
    raw = bytearray(buf.getvalue())
    start = raw.index(b'IHDR')
    raw[start + 4:start + 12] = struct.pack('>II', width, height)
    crc = zlib.crc32(bytes(raw[start:start + 17])) & 0xFFFFFFFF
    raw[start + 17:start + 21] = struct.pack('>I', crc)
    return bytes(raw)


def _photo_with_gps(width, height):
    image = Image.new('RGB', (width, height))
    image.putdata([((x * 7) % 256, (x * 13) % 256, (x * 29) % 256) for x in range(width * height)])
    exif = Image.Exif()
    exif[0x010F] = 'CameraMaker'                                  # Make
    exif[0x8825] = {1: 'S', 2: (12.0, 3.0, 0.0)}                  # GPSInfo
    buf = io.BytesIO()
    image.save(buf, 'JPEG', quality=90, exif=exif)
    return buf.getvalue()


class PixelLimitTest(SimpleTestCase):
    def test_the_default_limit_is_lower_than_before_but_keeps_a_48_mp_phone_photo(self):
        self.assertLessEqual(pipeline.max_pixels(), 50_000_000)
        self.assertGreaterEqual(pipeline.max_pixels(), 8064 * 6048)

    def test_a_small_png_that_declares_a_huge_size_is_refused_before_it_is_decoded(self):
        raw = _png_declaring(9000, 9000)                         # 81 MP, a few hundred bytes
        self.assertLess(len(raw), 1024)
        with mock.patch.object(PngImagePlugin.PngImageFile, 'load', side_effect=AssertionError('decoded')):
            with self.assertRaisesMessage(pipeline.EvidenceImageError, 'dimensiones desproporcionadas'):
                pipeline.process(raw)

    def test_beyond_pillows_own_bomb_limit_it_is_the_same_clear_refusal(self):
        raw = _png_declaring(20000, 20000)                       # 400 MP: Pillow refuses it on open
        with override_settings(SERVICE_EVIDENCE_MAX_PIXELS=10**12):
            with self.assertRaisesMessage(pipeline.EvidenceImageError, 'dimensiones desproporcionadas'):
                pipeline.process(raw)

    def test_pillows_limit_wins_when_the_setting_is_higher(self):
        raw = _png_declaring(100, 100)
        with override_settings(SERVICE_EVIDENCE_MAX_PIXELS=10**12), \
                mock.patch.object(Image, 'MAX_IMAGE_PIXELS', 5_000):
            with self.assertRaisesMessage(pipeline.EvidenceImageError, 'dimensiones desproporcionadas'):
                pipeline.process(raw)


class StripAfterResizeTest(SimpleTestCase):
    def test_the_pixels_are_never_copied_one_tuple_at_a_time(self):
        with mock.patch.object(Image.Image, 'getdata', side_effect=AssertionError('getdata')):
            result = pipeline.process(_photo_with_gps(800, 600))
        self.assertEqual((result.width, result.height), (800, 600))

    @override_settings(SERVICE_EVIDENCE_MAX_EDGE=400)
    def test_the_strip_runs_on_the_resized_image(self):
        seen = []
        real = pipeline._strip

        def spy(image):
            seen.append(image.size)
            return real(image)

        with mock.patch.object(pipeline, '_strip', side_effect=spy):
            result = pipeline.process(_photo_with_gps(1200, 900))
        self.assertEqual(seen, [(400, 300)])
        self.assertEqual((result.width, result.height), (400, 300))

    def test_a_normal_photo_still_passes_and_loses_its_exif_and_gps(self):
        raw = _photo_with_gps(1000, 750)
        self.assertIn(0x8825, Image.open(io.BytesIO(raw)).getexif())
        result = pipeline.process(raw)
        out = Image.open(io.BytesIO(result.content))
        self.assertEqual(out.format, 'WEBP')
        self.assertEqual(dict(out.getexif()), {})
        self.assertNotIn('exif', out.info)
        self.assertNotIn(b'CameraMaker', result.content)

    def test_a_transparent_png_is_still_flattened_on_white(self):
        image = Image.new('RGBA', (2000, 1000), (0, 0, 0, 0))
        buf = io.BytesIO()
        image.save(buf, 'PNG')
        result = pipeline.process(buf.getvalue())
        out = Image.open(io.BytesIO(result.content)).convert('RGB')
        self.assertEqual(out.getpixel((10, 10)), (255, 255, 255))
