"""
R25 IMG-FORMAT-STRICT-01: an uploaded or stored image is decoded only by the Pillow decoders its pipeline accepts.

`Image.open(raw)` without `formats=` hands the bytes to every registered plugin (PSD, TIFF, FLI, ICO, EPS, TGA…)
until one claims them, and only THEN did the pipelines look at `image.format`. A format a pipeline was going to refuse
anyway was still parsed by its decoder, and the plugins without a magic-byte check (TGA, IM, SPIDER…) parsed any file
nobody else claimed. These tests ask the decoders themselves which of them ran.

The messages for a refused format are the ones the pipelines gave before: the format is named from its first 16
bytes (the plugins' `accept`), never by running its decoder.
"""
import io
import struct
import zlib
from contextlib import contextmanager
from unittest import mock, skipUnless

from django.test import SimpleTestCase
from PIL import Image, UnidentifiedImageError

from store import evidence_images, fiscal_logo, image_formats, storefront_media
from store.labels.compose import Logo
from store.printing import escpos

UPLOAD_DECODERS = {'JPEG', 'PNG', 'WEBP', 'HEIF'}

#: Formats Pillow writes and decodes, that no pipeline accepts. TGA and IM have no magic-byte check (nor do IMT,
#: IPTC, PCD and SPIDER): their decoders used to parse any file nobody else claimed.
FOREIGN = ('GIF', 'BMP', 'TIFF', 'ICO', 'TGA', 'PCX', 'PPM', 'SGI', 'IM', 'DDS')
#: The ones Pillow can name from their first bytes, so the pipelines keep naming them as before.
NAMED = ('GIF', 'BMP', 'TIFF', 'ICO')


@contextmanager
def decoders_run():
    """Every Pillow decoder that is asked to parse the bytes, by format id."""
    Image.init()
    ran = []
    patched = {}
    for name, (factory, accept) in list(Image.OPEN.items()):
        def spy(fp, filename=None, *args, _factory=factory, _name=name, **kwargs):
            ran.append(_name)
            return _factory(fp, filename, *args, **kwargs)
        patched[name] = (spy, accept)
    with mock.patch.dict(Image.OPEN, patched):
        yield ran


@contextmanager
def open_calls():
    """The `formats=` of every `Image.open` call."""
    calls = []
    real = Image.open

    def spy(fp, mode='r', formats=None):
        calls.append(None if formats is None else tuple(formats))
        return real(fp, mode, formats)
    with mock.patch.object(Image, 'open', spy):
        yield calls


def encoded(fmt, mode='RGB', size=(48, 32), colour=(30, 40, 50)):
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, fmt)
    return out.getvalue()


def png_with_alpha(size=(60, 40)):
    image = Image.new('RGBA', size, (0, 0, 0, 0))
    for x in range(10, 50):
        for y in range(8, 32):
            image.putpixel((x, y), (20, 20, 20, 255))
    out = io.BytesIO()
    image.save(out, 'PNG')
    return out.getvalue()


def webp_with_alpha(size=(60, 40)):
    out = io.BytesIO()
    Image.open(io.BytesIO(png_with_alpha(size))).save(out, 'WEBP', quality=90)
    return out.getvalue()


def mpo(size=(60, 40)):
    out = io.BytesIO()
    first = Image.new('RGB', size, (20, 30, 40))
    second = Image.new('RGB', size, (40, 30, 20))
    first.save(out, 'MPO', save_all=True, append_images=[second])
    return out.getvalue()


def heic(size=(60, 40)):
    import pillow_heif

    out = io.BytesIO()
    pillow_heif.from_pillow(Image.new('RGB', size, (20, 30, 40))).save(out, format='HEIF', quality=90)
    return out.getvalue()


def png_declaring(width, height):
    """A tiny valid PNG whose header claims `width` x `height`: a decompression bomb of a few hundred bytes."""
    raw = bytearray(encoded('PNG', size=(1, 1)))
    start = raw.index(b'IHDR')
    raw[start + 4:start + 12] = struct.pack('>II', width, height)
    crc = zlib.crc32(bytes(raw[start:start + 17])) & 0xFFFFFFFF
    raw[start + 17:start + 21] = struct.pack('>I', crc)
    return bytes(raw)


def accepted_uploads():
    """Every input both upload pipelines accept, by name."""
    cases = {
        'JPEG': encoded('JPEG'),
        'PNG (alpha)': png_with_alpha(),
        'PNG (palette)': encoded('PNG', mode='P'),
        'WEBP (alpha)': webp_with_alpha(),
        'MPO': mpo(),
    }
    if evidence_images.HEIF_SUPPORTED:
        cases['HEIC'] = heic()
    return cases


class HelperTest(SimpleTestCase):
    def test_only_registered_decoders_are_asked_for(self):
        # MPO and HEIC are what Pillow REPORTS (from the JPEG and HEIF decoders), not decoder ids: asking for them
        # would raise KeyError inside `Image.open`.
        self.assertNotIn('MPO', image_formats.decoders(['JPEG', 'MPO']))
        self.assertEqual(image_formats.decoders(['jpeg', 'MPO', 'HEIC', 'NOPE', 'PNG']), ('JPEG', 'PNG'))
        if evidence_images.HEIF_SUPPORTED:
            self.assertEqual(image_formats.decoders(['HEIF']), ('HEIF',))

    def test_without_the_heif_plugin_heif_is_simply_absent(self):
        with mock.patch.dict(Image.OPEN):
            Image.OPEN.pop('HEIF', None)
            self.assertEqual(image_formats.decoders(image_formats.UPLOAD_DECODERS), ('JPEG', 'PNG', 'WEBP'))
            with self.assertRaises(UnidentifiedImageError):
                image_formats.open_image(b'\x00\x00\x00\x1cftypheic' + b'\x00' * 64, image_formats.UPLOAD_DECODERS)
            # The rest keeps working.
            self.assertEqual(image_formats.open_image(encoded('PNG'), image_formats.UPLOAD_DECODERS).format, 'PNG')

    def test_the_upload_decoders_cover_every_format_the_pipelines_accept(self):
        self.assertEqual(set(image_formats.UPLOAD_DECODERS), UPLOAD_DECODERS)
        for name, raw in accepted_uploads().items():
            with self.subTest(name=name):
                image = image_formats.open_image(raw, image_formats.UPLOAD_DECODERS)
                self.assertIn(image.format, evidence_images.ACCEPTED_INPUT_FORMATS)
                self.assertIn(image.format, storefront_media._FORMATS)

    def test_a_refused_format_is_named_without_running_its_decoder(self):
        for fmt in NAMED:
            with self.subTest(fmt=fmt), decoders_run() as ran:
                with self.assertRaises(image_formats.RefusedFormat) as caught:
                    image_formats.open_image(encoded(fmt), image_formats.UPLOAD_DECODERS)
                self.assertEqual(caught.exception.format, fmt)
                self.assertEqual(ran, [])

    def test_what_no_plugin_recognises_is_unidentified(self):
        with decoders_run() as ran, self.assertRaises(UnidentifiedImageError) as caught:
            image_formats.open_image(b'esto no es una imagen' * 4, image_formats.UPLOAD_DECODERS)
        self.assertNotIsInstance(caught.exception, image_formats.RefusedFormat)
        self.assertEqual(ran, [])

    def test_the_decompression_bomb_is_still_pillows_error(self):
        with self.assertRaises(Image.DecompressionBombError):
            image_formats.open_image(png_declaring(30_000, 30_000), image_formats.UPLOAD_DECODERS)


class UploadPipelinesTest(SimpleTestCase):
    """Storefront (panel, catalogue, finishes, unit photos, imports) and evidence (service, trade-in)."""

    def test_a_foreign_format_is_refused_without_its_decoder_being_run(self):
        pipelines = (('storefront', storefront_media.process, storefront_media.StorefrontImageError),
                     ('evidence', evidence_images.process, evidence_images.EvidenceImageError))
        for fmt in FOREIGN:
            raw = encoded(fmt)
            for name, process, error in pipelines:
                with self.subTest(pipeline=name, fmt=fmt), decoders_run() as ran:
                    with self.assertRaises(error):
                        process(raw)
                    self.assertTrue(set(ran) <= UPLOAD_DECODERS, ran)

    def test_a_file_that_is_not_an_image_reaches_no_decoder(self):
        for process, error in ((storefront_media.process, storefront_media.StorefrontImageError),
                               (evidence_images.process, evidence_images.EvidenceImageError)):
            with self.subTest(process=process.__module__), decoders_run() as ran:
                with self.assertRaisesMessage(error, 'Ese archivo no es una imagen que podamos leer.'):
                    process(b'esto no es una imagen, aunque se llame foto.jpg' * 4)
                self.assertEqual(ran, [])

    def test_every_upload_open_names_its_decoders(self):
        for process in (storefront_media.process, evidence_images.process):
            with self.subTest(process=process.__module__), open_calls() as calls:
                process(encoded('JPEG'))
            self.assertTrue(calls)
            self.assertNotIn(None, calls, 'an Image.open without formats=')

    def test_the_messages_for_a_refused_format_are_kept(self):
        for fmt in NAMED:
            with self.subTest(fmt=fmt):
                with self.assertRaisesMessage(storefront_media.StorefrontImageError,
                                              'Sube la imagen en PNG, JPEG, WebP o HEIC.'):
                    storefront_media.process(encoded(fmt))
                with self.assertRaisesMessage(evidence_images.EvidenceImageError,
                                              f'Formato no admitido para evidencias: {fmt}.'):
                    evidence_images.process(encoded(fmt))

    def test_the_accepted_formats_still_pass(self):
        for name, raw in accepted_uploads().items():
            with self.subTest(name=name):
                stored = storefront_media.process(raw)
                self.assertIn(stored.mime_type, ('image/png', 'image/jpeg', 'image/webp'))
                evidence = evidence_images.process(raw)
                self.assertEqual(evidence.mime_type, 'image/webp')

    def test_a_png_keeps_its_transparency(self):
        stored = storefront_media.process(png_with_alpha())
        self.assertEqual(stored.mime_type, 'image/png')
        self.assertTrue(stored.has_alpha)

    def test_an_animation_is_still_refused(self):
        frames = [Image.new('RGB', (20, 20), colour) for colour in ((255, 0, 0), (0, 0, 255))]
        out = io.BytesIO()
        frames[0].save(out, 'WEBP', save_all=True, append_images=frames[1:])
        with self.assertRaisesMessage(storefront_media.StorefrontImageError, 'No se admiten imágenes animadas.'):
            storefront_media.process(out.getvalue())

    def test_a_decompression_bomb_is_still_refused_before_decoding(self):
        bomb = png_declaring(30_000, 30_000)
        with self.assertRaises(storefront_media.StorefrontImageError):
            storefront_media.process(bomb)
        with self.assertRaisesMessage(evidence_images.EvidenceImageError, evidence_images._BOMB):
            evidence_images.process(bomb)


class StoredReadersTest(SimpleTestCase):
    """What the shop already has: StorefrontImage files (PNG, JPEG, WebP) and the frozen PNG logo."""

    def stored_outputs(self):
        """Every kind of file `storefront_media.process` writes, as the readers find them in storage."""
        outputs = {
            'PNG (panel cut-out)': storefront_media.process(png_with_alpha()),
            'WEBP (gallery cut-out, lossless)': storefront_media.process(png_with_alpha(), prefer_webp=True),
            'WEBP (lossy upload)': storefront_media.process(webp_with_alpha()),
            'JPEG (photo)': storefront_media.process(encoded('JPEG')),
            'JPEG (from MPO)': storefront_media.process(mpo()),
        }
        if evidence_images.HEIF_SUPPORTED:
            outputs['JPEG (from HEIC)'] = storefront_media.process(heic())
        self.assertEqual({o.mime_type for o in outputs.values()}, {'image/png', 'image/webp', 'image/jpeg'})
        return outputs

    def test_every_stored_format_round_trips_through_the_readers(self):
        for name, stored in self.stored_outputs().items():
            with self.subTest(name=name):
                # The document logo (fiscal_logo) and the frozen copy it writes.
                frozen = fiscal_logo._normalised(stored.content)
                self.assertEqual(Image.open(io.BytesIO(frozen)).format, 'PNG')
                # Labels and the thermal roll read that frozen PNG.
                logo, warning = Logo.from_png(frozen)
                self.assertIsNotNone(logo)
                self.assertIsNone(warning)
                self.assertIsNotNone(escpos._raster(frozen, max_width=200, max_height=100, enlarge=False))
                # The retention of used-unit photos stores a stored file again through the same pipeline.
                self.assertEqual(storefront_media.process(stored.content).mime_type, stored.mime_type)

    def test_each_reader_names_its_own_decoders(self):
        stored = storefront_media.process(webp_with_alpha()).content          # fixtures built outside the spy
        frozen = fiscal_logo._normalised(storefront_media.process(png_with_alpha()).content)
        cases = (
            ('fiscal_logo', lambda: fiscal_logo._normalised(stored), {'PNG', 'JPEG', 'WEBP'}),
            ('labels', lambda: Logo.from_png(frozen), {'PNG'}),
            ('escpos', lambda: escpos._raster(frozen, max_width=200, max_height=100, enlarge=False), {'PNG'}),
        )
        for name, read, allowed in cases:
            with self.subTest(reader=name), open_calls() as calls:
                read()
            self.assertEqual(len(calls), 1, calls)
            self.assertIsNotNone(calls[0], 'an Image.open without formats=')
            self.assertTrue(set(calls[0]) <= allowed, calls[0])

    def test_the_evidence_pipeline_rereads_its_own_webp_only(self):
        with open_calls() as calls:
            evidence_images.process(encoded('JPEG'))
        self.assertEqual(calls[-1], ('WEBP',))

    def test_a_foreign_file_reaches_no_decoder_and_never_stops_a_document(self):
        gif = encoded('GIF', colour=(0, 0, 0))
        with decoders_run() as ran:
            with self.assertRaises(Exception):
                fiscal_logo._normalised(gif)
            self.assertEqual(Logo.from_png(gif)[0], None)
            self.assertIsNotNone(Logo.from_png(gif)[1])
            self.assertIsNone(escpos._raster(gif, max_width=200, max_height=100, enlarge=False))
        self.assertEqual(ran, [])

    def test_the_label_and_roll_logo_is_png_only(self):
        # The frozen copy is always PNG (`fiscal_logo._normalised`): a JPEG there is not ours.
        jpeg = encoded('JPEG', colour=(0, 0, 0))
        self.assertIsNone(Logo.from_png(jpeg)[0])
        self.assertIsNone(escpos._raster(jpeg, max_width=200, max_height=100, enlarge=False))


@skipUnless(evidence_images.HEIF_SUPPORTED, 'pillow-heif is not installed')
class HeifRegistrationTest(SimpleTestCase):
    def test_pillow_heif_registers_the_heif_decoder(self):
        Image.init()
        self.assertIn('HEIF', Image.OPEN)
