"""
USED-DEVICES-FLOW — the staff's walk with ONE used device, and what the public may never see of it.

What these tests hold (docs/auditoria-seminuevos-2026-12.md):

  * the unit photo door (`…/units/<id>/photos/`) refuses what is not a photo whatever it is called or declared — an
    SVG with a script, an HTML page named .png, a GIF, a text declared as JPEG, an oversized file — and stores NOTHING
    when it refuses; a polyglot (a real JPEG with an HTML page after its end) is re-encoded from its pixels and the
    payload never reaches the stored file;
  * a camera JPEG loses its EXIF (GPS, make) on the way: the served file carries no metadata;
  * who uploads (`inventory.adjust`) and who confirms (`inventory.units.inspect`) are two authorities: a reader
    uploads nothing, an inspector without `inventory.adjust` uploads nothing, a stocker confirms nothing; another
    company's device answers 404 to every door;
  * the texts the BUYER reads about one device — its photos' alternative text and defect note, «Detalles para el
    comprador», «Defectos», «Accesorios» — never carry a full IMEI (any run of 14+ digits) nor the device's own serial:
    refused with `private_identifier` on the panel, on a reception and on an import row; ordinary text passes;
  * the whole walk through the API: register → evaluate → photograph → publish refused with every reason → price →
    approve → confirm the photos → publish → the public card shows only THIS device's confirmed photos, never its
    full IMEI or serial.
"""
import atexit
import io
import json
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from store import stock_unit_services as units
from store import used_unit_services as used_units
from store.models import StockUnit, StorefrontImage, UnitPhoto
from store.stock_unit_services import StockUnitError
from store.test_device_commerce import _client
from store.test_storefront_media import jpeg, png_with_transparency
from store.test_used_ready import UsedShop
from store.tests import _p2d_member
from store.unit_privacy import PRIVATE_IDENTIFIER, private_identifier_in

UNITS = '/api/admin/inventory/units/'
_ROOT = tempfile.mkdtemp(prefix='used-devices-flow-')
# Forked parallel workers share _ROOT; only the creating process removes it, at exit (test_parallel_tempdir_guard).
atexit.register(shutil.rmtree, _ROOT, True)


def _file(content, name, content_type):
    return SimpleUploadedFile(name, content, content_type=content_type)


def _fetch(url):
    res = APIClient().get(url if url.endswith('/') else url + '/')
    body = b''.join(res.streaming_content) if getattr(res, 'streaming', False) else res.content
    return res, body


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT,
                   ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class FlowShop(UsedShop, TestCase):
    def setUp(self):
        self.build('used-flow')
        [self.unit] = self.receive(self.used128)

    def post_photo(self, content, name='foto.jpg', content_type='image/jpeg', user=None, **data):
        return _client(user or self.staff).post(f'{UNITS}{self.unit.pk}/photos/',
                                                {'file': _file(content, name, content_type), **data},
                                                format='multipart')

    def stored_count(self):
        return StorefrontImage.objects.filter(company=self.company).count()


# ---------------------------------------------------------------------------
# Hostile files at the unit photo door
# ---------------------------------------------------------------------------

class HostileFileTest(FlowShop):
    def test_what_is_not_a_photo_is_refused_whatever_it_is_called_and_nothing_is_stored(self):
        gif = io.BytesIO()
        Image.new('P', (10, 10)).save(gif, format='GIF')
        cases = [
            ('script.svg', b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
             'image/svg+xml'),
            ('equipo.svg', b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
             'image/png'),
            ('pagina.png', b'<html><body><script>alert(1)</script></body></html>', 'image/png'),
            ('texto.jpg', b'esto no es una foto', 'image/jpeg'),
            ('animado.gif', gif.getvalue(), 'image/gif'),
            ('programa.jpg', b'MZ\x90\x00' + b'\x00' * 64, 'image/jpeg'),
        ]
        for name, content, content_type in cases:
            with self.subTest(name=name):
                res = self.post_photo(content, name, content_type)
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual(res.json().get('field'), 'file')
        self.assertEqual((self.stored_count(), UnitPhoto.objects.filter(unit=self.unit).count()), (0, 0))

    def test_a_polyglot_is_re_encoded_and_its_payload_never_reaches_the_stored_file(self):
        payload = b'<html><script>alert(document.cookie)</script></html>PK\x03\x04zip-tail'
        res = self.post_photo(jpeg((160, 120)) + payload, 'equipo.jpg')
        self.assertEqual(res.status_code, 200, res.content)
        [photo] = res.json()['photos']
        served, body = _fetch(photo['url'])
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served['Content-Type'], 'image/jpeg')
        self.assertEqual(served.get('X-Content-Type-Options'), 'nosniff')
        self.assertNotIn(b'<script', body)
        self.assertNotIn(b'zip-tail', body)
        self.assertEqual(Image.open(io.BytesIO(body)).format, 'JPEG')

    @override_settings(STOREFRONT_IMAGE_MAX_UPLOAD_BYTES=2000)
    def test_an_oversized_file_is_refused_before_it_is_stored(self):
        res = self.post_photo(png_with_transparency((600, 600)), 'grande.png', 'image/png')
        self.assertEqual(res.status_code, 400)
        self.assertIn('pesa', res.json()['detail'].lower())
        self.assertEqual(self.stored_count(), 0)

    def test_a_camera_photo_loses_its_gps_and_camera_metadata(self):
        exif = Image.Exif()
        exif[0x010F] = 'Fabricante de la cámara'          # Make
        exif[0x0110] = 'Modelo de la cámara'              # Model
        exif[0xA431] = 'SERIE-DE-LA-CAMARA-123'           # BodySerialNumber
        exif[0x8825] = {1: 'S', 2: (12.0, 3.0, 0.0), 3: 'W', 4: (77.0, 2.0, 0.0)}   # GPS: Lima
        original = jpeg((200, 150), exif=exif)
        self.assertGreater(len(Image.open(io.BytesIO(original)).getexif()), 0)   # the fixture does carry it
        res = self.post_photo(original, 'IMG_0001.jpg')
        self.assertEqual(res.status_code, 200, res.content)
        [photo] = res.json()['photos']
        _served, body = _fetch(photo['url'])
        stored = Image.open(io.BytesIO(body))
        self.assertEqual(len(stored.getexif()), 0)
        self.assertNotIn('exif', stored.info)
        for marker in (b'GPS', b'SERIE-DE-LA-CAMARA', 'Fabricante'.encode()):
            self.assertNotIn(marker, body)
        self.assertNotIn('IMG_0001', photo['url'])


# ---------------------------------------------------------------------------
# Authority and companies
# ---------------------------------------------------------------------------

class PhotoAuthorityTest(FlowShop):
    def test_uploading_needs_inventory_adjust_and_confirming_needs_the_inspection_capability(self):
        reader, _ = _p2d_member(self.company, 'used-flow_reader', ['company.view', 'inventory.view'])
        for user in (reader, self.inspector):
            with self.subTest(user=user.username):
                res = self.post_photo(jpeg(), user=user)
                self.assertEqual(res.status_code, 403, res.content)
        self.assertEqual(self.stored_count(), 0)
        photo_id = self.post_photo(jpeg()).json()['photos'][0]['id']
        res = _client(self.stocker).post(f'{UNITS}{self.unit.pk}/photos/{photo_id}/attestation/',
                                         {'attested': True}, format='json')
        self.assertEqual(res.status_code, 403, res.content)
        self.assertIsNone(UnitPhoto.objects.get(pk=photo_id).attested_at)
        res = _client(reader).delete(f'{UNITS}{self.unit.pk}/photos/{photo_id}/')
        self.assertEqual(res.status_code, 403)
        self.assertTrue(UnitPhoto.objects.filter(pk=photo_id).exists())

    def test_another_company_neither_sees_uploads_replaces_reorders_nor_deletes_these_photos(self):
        photo_id = self.post_photo(jpeg()).json()['photos'][0]['id']
        other = UsedShop()
        other.build('used-flow-ajena')
        inspector_b = other.inspector
        for method, path, body, user in (
            ('post', f'{UNITS}{self.unit.pk}/photos/', {'file': _file(jpeg(), 'b.jpg', 'image/jpeg')}, other.staff),
            ('post', f'{UNITS}{self.unit.pk}/photos/',
             {'file': _file(jpeg(), 'b.jpg', 'image/jpeg'), 'replace': str(photo_id)}, other.staff),
            ('patch', f'{UNITS}{self.unit.pk}/photos/{photo_id}/', {'view': 'back'}, other.staff),
            ('delete', f'{UNITS}{self.unit.pk}/photos/{photo_id}/', None, other.staff),
            ('post', f'{UNITS}{self.unit.pk}/photos/order/', {'order': [photo_id]}, other.staff),
            ('post', f'{UNITS}{self.unit.pk}/photos/{photo_id}/attestation/', {'attested': True}, inspector_b),
            ('post', f'{UNITS}{self.unit.pk}/inspection/', {'decision': 'approved'}, inspector_b),
            ('post', f'{UNITS}{self.unit.pk}/publication/', {'published': True}, other.staff),
        ):
            with self.subTest(method=method, path=path):
                fmt = 'multipart' if body and 'file' in body else 'json'
                res = getattr(_client(user), method)(path, body, format=fmt)
                self.assertEqual(res.status_code, 404, res.content)
        photo = UnitPhoto.objects.get(pk=photo_id)
        self.assertEqual((photo.view, photo.attested_at), ('other', None))
        self.assertEqual(StorefrontImage.objects.filter(company=other.company).count(), 0)
        listing = _client(other.staff).get(UNITS).json()
        self.assertNotIn(self.unit.imei, json.dumps(listing))


# ---------------------------------------------------------------------------
# What the buyer reads never carries the device's full identity
# ---------------------------------------------------------------------------

class PrivateIdentifierRuleTest(TestCase):
    IMEI = '356938035643809'
    SERIAL = 'F2LXK0ABCD12'

    def private(self, text):
        return private_identifier_in(text, identifiers=[self.SERIAL, self.IMEI, None, ''])

    def test_a_full_imei_of_any_device_is_private(self):
        for text in ('IMEI 356938035643809', 'imei: 35 693803 564380 9', '35-693803-564380-9',
                     'MEID 35693803564380', 'IMEISV 35-209900-176148-23', 'S/ 12345678901234',
                     'Otro equipo: 35 209900 176148 1'):
            with self.subTest(text=text):
                self.assertTrue(private_identifier_in(text), text)

    def test_separators_invisible_characters_and_full_width_digits_do_not_hide_it(self):
        for text in ('35,693803,564380,9', '35|693803|564380|9', '35:693803_564380.9', '3569380\u200b35643809',
                     '35\u00a0693803\u00a0564380\u00a09', '35693803\n5643809', '３５６９３８０３５６４３８０９',
                     '35 - 693803 - 564380 - 9'.replace(' - ', '- ')):
            with self.subTest(text=repr(text)):
                self.assertTrue(private_identifier_in(text), repr(text))

    def test_a_part_of_the_devices_own_imei_or_serial_is_private(self):
        for text in ('IMEI parcial 3569380356438', 'termina en 35643809', 'código 5643809',
                     'serie F2LXK0', 'Serie: f2lx-k0ab', 'etiqueta ABCD12', 'F2LX\u200bK0ABCD12',
                     'IMEI 3569 3803 5643 809'):
            with self.subTest(text=repr(text)):
                self.assertTrue(self.private(text), repr(text))

    def test_ordinary_text_lists_prices_dates_and_phones_are_not(self):
        for text in ('', 'Cargador 20 W y caja original', 'Rayón de 2 mm en la esquina', 'Batería al 87 %',
                     'Garantía 90 días, boleta 0001-000123', 'Últimos dígitos •••• 3809', 'Modelo A2633',
                     'Teléfono +51 999 888 777', 'Precios: 1899 2099 2299 2499', '64 128 256 512 1024',
                     'Del 01/12/2026 al 31/12/2026', '01/12/2026-31/12/2026', 'Tel. 999 888 777, 999 888 776',
                     'IMEI termina en 3809', 'Funda F2L negra'):
            with self.subTest(text=text):
                self.assertFalse(self.private(text), text)

    def test_a_short_serial_is_not_searched_inside_ordinary_words(self):
        self.assertFalse(private_identifier_in('Funda azul', identifiers=['AZUL']))

    def test_the_refusal_says_why_without_repeating_the_number(self):
        from store.unit_privacy import message, private_identifier_reason

        self.assertEqual(private_identifier_reason('IMEI 356938035643809'), 'long_number')
        self.assertEqual(private_identifier_reason('serie F2LXK0', identifiers=[self.SERIAL]), 'own_identifier')
        self.assertEqual(private_identifier_reason('Caja y cable'), '')
        text = message('«Defectos»', 'long_number')
        self.assertIn('el texto contiene un número largo que parece un IMEI o una serie', text)
        self.assertNotIn('3569', text)


class PrivateTextTest(FlowShop):
    def test_photo_texts_refuse_a_full_imei_or_the_serial_and_store_nothing(self):
        for data in ({'alt_text': f'Equipo con IMEI {self.unit.imei}'},
                     {'view': 'defect', 'defect_note': f'Rayón cerca de la serie {self.unit.serial_number}'},
                     {'alt_text': 'Bandeja SIM 35 693803 564380 9'}):
            with self.subTest(data=data):
                res = self.post_photo(jpeg(), **data)
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual(res.json()['code'], PRIVATE_IDENTIFIER)
                self.assertIn(res.json()['field'], ('alt_text', 'defect_note'))
        self.assertEqual(self.stored_count(), 0)
        photo_id = self.post_photo(jpeg(), alt_text='Frente con la pantalla encendida').json()['photos'][0]['id']
        res = _client(self.staff).patch(f'{UNITS}{self.unit.pk}/photos/{photo_id}/',
                                        {'alt_text': f'IMEI {self.unit.imei}'}, format='json')
        self.assertEqual((res.status_code, res.json()['code']), (400, PRIVATE_IDENTIFIER))
        self.assertEqual(UnitPhoto.objects.get(pk=photo_id).alt_text, 'Frente con la pantalla encendida')

    def test_the_listing_texts_refuse_a_full_imei_or_the_serial(self):
        for field, value in (('public_notes', f'IMEI {self.unit.imei}'),
                             ('defects', f'Pantalla cambiada, serie {self.unit.serial_number}'),
                             ('accessories', 'Caja con etiqueta 356938035643809')):
            with self.subTest(field=field):
                res = _client(self.staff).patch(f'{UNITS}{self.unit.pk}/', {field: value}, format='json')
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual((res.json()['code'], res.json()['field']), (PRIVATE_IDENTIFIER, field))
        res = _client(self.staff).patch(f'{UNITS}{self.unit.pk}/', {
            'public_notes': 'Equipo revisado, batería al 87 %', 'defects': 'Rayón leve en el marco',
            'accessories': 'Caja y cable', 'functional_state': 'with_faults'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_reception_row_refuses_them_too(self):
        value = next(self._imei)
        with self.assertRaises(StockUnitError) as caught:
            units.receive_units(branch=self.branch, product=self.used128, actor=self.staff, reason='Compra', units=[
                {'serial_number': 'SERQAPRIV01', 'imei': value, 'public_notes': f'IMEI {value}'}])
        self.assertEqual((caught.exception.code, caught.exception.field), (PRIVATE_IDENTIFIER, 'public_notes'))
        with self.assertRaises(StockUnitError) as caught:
            units.receive_units(branch=self.branch, product=self.used128, actor=self.staff, reason='Compra', units=[
                {'serial_number': 'SERQAPRIV01', 'imei': value, 'defects': 'Etiqueta SERQAPRIV01 despegada'}])
        self.assertEqual((caught.exception.code, caught.exception.field), (PRIVATE_IDENTIFIER, 'defects'))
        self.assertFalse(StockUnit.objects.filter(imei=value).exists())


# ---------------------------------------------------------------------------
# The whole walk, through the API
# ---------------------------------------------------------------------------

class StaffWalkTest(FlowShop):
    def test_register_evaluate_photograph_price_approve_confirm_publish_and_the_buyer_sees_only_this_device(self):
        unit = self.unit
        self.assertEqual((unit.inspection_status, unit.published_online), ('pending', False))
        evaluated = _client(self.staff).patch(f'{UNITS}{unit.pk}/', {
            'battery_health': 86, 'cosmetic_grade': self.grade.pk, 'functional_state': 'with_faults',
            'defects': 'Rayón leve en el marco izquierdo', 'accessories': 'Caja y cable',
            'public_notes': 'Revisado por la tienda'}, format='json')
        self.assertEqual(evaluated.status_code, 200, evaluated.content)

        front = self.post_photo(jpeg((300, 200)), view='main', alt_text='Frente con la pantalla encendida')
        back = self.post_photo(jpeg((300, 200)), view='back')
        defect = self.post_photo(jpeg((300, 200)), view='defect', defect_note='Rayón leve en el marco izquierdo')
        wrong = self.post_photo(jpeg((300, 200)), view='left')
        ids = [r.json()['photos'][-1]['id'] for r in (front, back, defect, wrong)]
        # The wrong photo is identified and deleted; the rest reordered: defect before back.
        self.assertEqual(_client(self.staff).delete(f'{UNITS}{unit.pk}/photos/{ids[3]}/').status_code, 200)
        order = [ids[0], ids[2], ids[1]]
        res = _client(self.staff).post(f'{UNITS}{unit.pk}/photos/order/', {'order': order}, format='json')
        self.assertEqual([p['id'] for p in res.json()['photos']], order)

        res = _client(self.staff).post(f'{UNITS}{unit.pk}/publication/', {'published': True}, format='json')
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json()['reasons'], ['no_price', 'not_inspected', 'photo_not_attested'])

        self.assertEqual(_client(self.stocker).patch(f'{UNITS}{unit.pk}/', {'sale_price': '1899.00'},
                                                     format='json').status_code, 403)
        self.assertEqual(_client(self.staff).patch(f'{UNITS}{unit.pk}/', {'sale_price': '1899.00'},
                                                   format='json').status_code, 200)
        res = _client(self.staff).post(f'{UNITS}{unit.pk}/publication/', {'published': True}, format='json')
        self.assertEqual(res.json()['reasons'], ['not_inspected', 'photo_not_attested'])

        self.assertEqual(_client(self.inspector).post(f'{UNITS}{unit.pk}/inspection/', {'decision': 'approved'},
                                                      format='json').status_code, 200)
        res = _client(self.staff).post(f'{UNITS}{unit.pk}/publication/', {'published': True}, format='json')
        self.assertEqual(res.json()['reasons'], ['photo_not_attested'])

        for photo_id in (ids[0], ids[2]):          # the back photo stays unconfirmed: never public
            self.assertEqual(_client(self.inspector).post(f'{UNITS}{unit.pk}/photos/{photo_id}/attestation/',
                                                          {'attested': True}, format='json').status_code, 200)
        res = _client(self.staff).post(f'{UNITS}{unit.pk}/publication/', {'published': True}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()['web']['offered'], res.json()['web'])

        page = _client(host=self.host).get(f'/api/catalog/models/{self.model.slug}/')
        self.assertEqual(page.status_code, 200)
        [card] = [c for c in page.json()['used_units'] if c['id'] == str(unit.public_id)]
        own = {p['url'] for p in res.json()['photos'] if p['id'] in (ids[0], ids[2])}
        self.assertEqual([p['url'] for p in card['photos']], [p['url'] for p in res.json()['photos']
                                                              if p['id'] in (ids[0], ids[2])])
        self.assertEqual({p['url'] for p in card['photos']}, own)
        self.assertEqual(card['photos'][1]['view_label'], 'Defecto: Rayón leve en el marco izquierdo')
        text = json.dumps(page.json())
        for private in (unit.imei, unit.serial_number, 'attested_by', 'uploaded_by', 'cost'):
            self.assertNotIn(private, text)
        self.assertEqual(card['imei_hint'], f'•••• {unit.imei[-4:]}')
        self.assertEqual(used_units.web_problems(StockUnit.objects.select_related('product').get(pk=unit.pk)), [])


class ExistingTextsTest(FlowShop):
    def test_a_legacy_text_does_not_block_editing_other_fields_and_the_report_lists_it_by_id_only(self):
        import io as _io

        from django.core.management import call_command

        leak = f'IMEI {self.unit.imei}'
        StockUnit.objects.filter(pk=self.unit.pk).update(public_notes=leak)       # written before the rule
        photo_id = self.post_photo(jpeg()).json()['photos'][0]['id']
        UnitPhoto.objects.filter(pk=photo_id).update(alt_text=leak)
        # N9: an edit that does not touch the old text is not refused because of it.
        res = _client(self.staff).patch(f'{UNITS}{self.unit.pk}/', {'public_notes': leak, 'battery_health': 90},
                                        format='json')
        self.assertEqual(res.status_code, 200, res.content)
        res = _client(self.staff).patch(f'{UNITS}{self.unit.pk}/photos/{photo_id}/', {'is_primary': True,
                                        'alt_text': leak}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        # Changing it to another private text is refused.
        res = _client(self.staff).patch(f'{UNITS}{self.unit.pk}/', {'public_notes': leak + ' bis'}, format='json')
        self.assertEqual((res.status_code, res.json()['code']), (400, PRIVATE_IDENTIFIER))

        out = _io.StringIO()
        call_command('check_unit_public_texts', '--company', self.company.slug, '--json', stdout=out)
        report = json.loads(out.getvalue())
        self.assertEqual(report['company'], self.company.slug)
        self.assertEqual(report['units'], [{'id': self.unit.pk, 'fields': ['public_notes']}])
        self.assertEqual(report['photos'], [{'id': photo_id, 'unit_id': self.unit.pk, 'fields': ['alt_text']}])
        self.assertEqual((report['units_count'], report['photos_count']), (1, 1))
        self.assertNotIn(self.unit.imei, out.getvalue())
        text = _io.StringIO()
        call_command('check_unit_public_texts', '--company', self.company.slug, stdout=text)
        self.assertIn(str(self.unit.pk), text.getvalue())
        self.assertNotIn(self.unit.imei, text.getvalue())
        # Read-only: nothing changed.
        self.assertEqual(StockUnit.objects.get(pk=self.unit.pk).public_notes, leak)

    def test_an_unknown_company_is_an_error(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            call_command('check_unit_public_texts', '--company', 'no-existe')
