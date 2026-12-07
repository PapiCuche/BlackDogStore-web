"""
TRADE-IN V2 · slice F (docs/adr-trade-in-v2-cotizador.md §3.4, §5.1) — private condition photos of an assessment.

What these tests hold:
  * a photo is decoded by the server (the decoder decides the type), re-encoded from its pixels — no EXIF, no GPS —
    reduced and compressed; anything that is not an image, too large or of absurd dimensions is refused;
  * it lives in the PRIVATE evidence storage under a key the server makes; it is served only to staff who may read the
    assessment, in its company and in a branch they reach, never cached, never public;
  * the required shots (front, back, edges, screen on, and damage evidence when an answer reports damage) are said by
    the server and, when the company's policy asks for them, a calculation without them is refused;
  * a photo that may show an identifier (the IMEI screen) is refused by the API and by the database until D6;
  * the calculation freezes the photos by id and hash; the customer's papers and public page never show them;
  * a photo removed from a draft leaves its row (with its hash) and loses its object; photos of assessments cancelled
    long ago are purged by a command (dry run by default);
  * nothing is bought, paid or received.
"""
import io
import json
import shutil
import tempfile
from datetime import timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone
from PIL import Image

from store import evidence_storage
from store import test_trade_in_assessment as base
from store import trade_in_photos as photos
from store import trade_in_quote as quotes
from store import trade_in_quote_documents as documents
from store import trade_in_quote_public as public
from store import trade_in_tariff as tariff
from store.models import (
    AdminAuditLog,
    Order,
    StockMovement,
    StockUnit,
    TradeInAssessment,
    TradeInAssessmentPhoto,
)

URL = base.URL
_ROOT = tempfile.mkdtemp(prefix='tradein-photos-')


def jpeg(size=(64, 48), gps=True) -> bytes:
    image = Image.new('RGB', size, (120, 30, 200))
    exif = Image.Exif()
    exif[0x010F] = 'Cámara del cliente'
    if gps:
        exif[0x8825] = {1: 'S', 2: (12.0, 3.0, 0.0)}
    buffer = io.BytesIO()
    image.save(buffer, format='JPEG', exif=exif)
    return buffer.getvalue()


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT)
class PhotoBase(base.AssessmentBase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_ROOT, ignore_errors=True)

    def upload(self, assessment_id, view='front', content=None, name='foto.jpg', user=None, expect=201, **extra):
        file = SimpleUploadedFile(name, jpeg() if content is None else content, content_type='image/jpeg')
        res = self.api(user or self.valuer).post(f'{URL}assessments/{assessment_id}/photos/',
                                                 {'file': file, 'view': view, **extra}, format='multipart')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def fetch(self, assessment_id, photo_id, user=None):
        return self.api(user or self.valuer).get(f'{URL}assessments/{assessment_id}/photos/{photo_id}/')

    def full_set(self, assessment_id, views=('front', 'back', 'edges', 'screen_on')):
        return [self.upload(assessment_id, view) for view in views]


class UploadTest(PhotoBase):
    def test_the_server_re_encodes_it_without_exif_or_gps_and_serves_it_privately(self):
        created = self.opened()
        photo = self.upload(created['id'], 'front', note='Sin rayones visibles')
        self.assertEqual((photo['view'], photo['mime_type']), ('front', 'image/webp'))
        self.assertRegex(photo['sha256'], r'^[0-9a-f]{64}$')
        stored = TradeInAssessmentPhoto.objects.get(pk=photo['id'])
        self.assertTrue(stored.storage_key.startswith(f'companies/{self.company.pk}/trade-in/{created["id"]}/'))
        self.assertNotIn('foto', stored.storage_key)                    # never the uploader's file name
        res = self.fetch(created['id'], photo['id'])
        self.assertEqual(res.status_code, 200)
        body = b''.join(res.streaming_content) if res.streaming else res.content
        self.assertEqual(res['Content-Type'], 'image/webp')
        self.assertIn('no-store', res['Cache-Control'])
        self.assertEqual(res['X-Content-Type-Options'], 'nosniff')
        served = Image.open(io.BytesIO(body))
        self.assertNotIn(0x8825, served.getexif())
        self.assertEqual(len(served.getexif()), 0)
        import hashlib
        self.assertEqual(hashlib.sha256(body).hexdigest(), photo['sha256'])

    def test_what_is_not_an_image_is_refused_whatever_its_name(self):
        created = self.opened()
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        for content, name in ((b'no soy una foto', 'foto.jpg'), (svg, 'foto.svg'), (b'GIF89a' + b'\x00' * 40, 'a.gif'),
                              (b'', 'vacia.jpg')):
            with self.subTest(name=name):
                res = self.upload(created['id'], content=content, name=name, expect=400)
                self.assertEqual(res['field'], 'file')
        self.assertFalse(TradeInAssessmentPhoto.objects.exists())

    def test_size_and_dimensions_have_their_limits(self):
        created = self.opened()
        too_big = b'\xff\xd8' + b'0' * (photos.MAX_UPLOAD_BYTES + 1)
        res = self.upload(created['id'], content=too_big, expect=413)
        self.assertEqual(res['code'], 'file_too_large')
        with override_settings(SERVICE_EVIDENCE_MAX_PIXELS=1000):
            res = self.upload(created['id'], content=jpeg(size=(100, 100)), expect=400)
            self.assertEqual(res['field'], 'file')

    def test_a_photo_that_may_show_an_identifier_is_refused_until_d6(self):
        created = self.opened()
        self.assertEqual(self.upload(created['id'], 'identity', expect=409)['code'], 'identifier_photo_blocked')
        res = self.upload(created['id'], 'front', may_show_identifier='true', expect=409)
        self.assertEqual(res['code'], 'identifier_photo_blocked')
        assessment = TradeInAssessment.objects.get(pk=created['id'])
        for over in ({'view': 'identity'}, {'view': 'front', 'may_show_identifier': True}):
            with self.subTest(over=over), self.assertRaises(IntegrityError), transaction.atomic():
                TradeInAssessmentPhoto.objects.create(
                    company=self.company, assessment=assessment, storage_key=f'x/{over}', mime_type='image/webp',
                    byte_size=1, width=1, height=1, sha256='0' * 64, **over)

    def test_an_unknown_view_or_too_many_photos_are_refused(self):
        created = self.opened()
        self.assertEqual(self.upload(created['id'], 'selfie', expect=400)['field'], 'view')
        with mock.patch.object(photos, 'MAX_PER_ASSESSMENT', 2):
            self.upload(created['id'], 'front')
            self.upload(created['id'], 'back')
            self.assertEqual(self.upload(created['id'], 'edges', expect=409)['code'], 'too_many_photos')

    def test_a_note_never_carries_an_identifier(self):
        created = self.opened()
        res = self.upload(created['id'], 'front', note='IMEI 356938035643809', expect=400)
        self.assertEqual(res['field'], 'note')

    def test_the_factor_is_one_of_this_assessments_questions_and_never_an_identifier(self):
        """#511 review (LOW): the free `factor` text is checked like the note, and must name a question of this
        assessment."""
        created = self.opened()
        photo = self.upload(created['id'], 'front', factor='pantalla')
        self.assertEqual(TradeInAssessmentPhoto.objects.get(pk=photo['id']).factor_code, 'pantalla')
        res = self.upload(created['id'], 'back', factor='IMEI 356938035643809', expect=400)
        self.assertEqual(res['field'], 'factor')
        res = self.upload(created['id'], 'back', factor='no-existe', expect=400)
        self.assertEqual((res['field'], res['code']), ('factor', 'invalid_factor'))
        self.upload(created['id'], 'back', factor='')                                    # no question: allowed

    def test_the_audit_names_the_photo_never_the_storage_key(self):
        created = self.opened()
        photo = self.upload(created['id'], 'front')
        row = AdminAuditLog.objects.get(action='trade_in_photo_added')
        self.assertEqual((row.metadata['photo_id'], row.metadata['view']), (photo['id'], 'front'))
        self.assertNotIn('companies/', json.dumps(row.metadata))


class PrivacyTest(PhotoBase):
    def test_another_company_or_branch_answers_404_and_no_capability_403(self):
        created = self.opened(check=self.clear_check(branch=self.far))
        photo = self.upload(created['id'], 'front')
        for user in (self.stranger, self.near_only):
            with self.subTest(user=user.username):
                self.assertEqual(self.fetch(created['id'], photo['id'], user=user).status_code, 404)
                self.assertEqual(self.api(user).get(f'{URL}assessments/{created["id"]}/photos/').status_code, 404)
                self.upload(created['id'], 'back', user=user, expect=404)
        self.assertEqual(self.fetch(created['id'], photo['id'], user=self.admin).status_code, 403)
        self.upload(created['id'], 'back', user=self.reader, expect=403)
        # A reader of the assessment sees it.
        self.assertEqual(self.fetch(created['id'], photo['id'], user=self.reader).status_code, 200)
        other = self.opened()
        self.assertEqual(self.fetch(other['id'], photo['id']).status_code, 404)     # not this assessment's photo

    def test_never_on_the_customers_papers_or_public_page(self):
        done = self.calculated()
        photo = self.upload(done['id'], 'front')
        done = self.post(f'assessments/{done["id"]}/calculate/', {}, expect=200)
        quote = quotes.generate(actor=self.valuer, company=self.company,
                                assessment=TradeInAssessment.objects.get(pk=done['id']))
        quote = quotes.issue(actor=self.valuer, company=self.company, quote=quote)
        quote.refresh_from_db()
        self.assertEqual([p['sha256'] for p in quote.calculation['photos']], [photo['sha256']])
        blob = json.dumps(documents.build_context(quote, show_price=True), default=str)
        self.assertNotIn(photo['sha256'], blob)
        self.assertNotIn('photos', blob)
        self.assertNotIn(photo['sha256'], json.dumps(public.public_view(quote), default=str))


class RequiredShotsTest(PhotoBase):
    def test_the_server_says_which_shots_are_required_and_damage_adds_its_evidence(self):
        created = self.answered({'pantalla': 'works', 'bateria': '90'})
        body = self.api(self.valuer).get(f'{URL}assessments/{created["id"]}/').json()
        self.assertEqual(body['photos_required'], {'required': ['front', 'back', 'edges', 'screen_on'],
                                                   'missing': ['front', 'back', 'edges', 'screen_on']})
        self.full_set(created['id'])
        self.post(f'assessments/{created["id"]}/answers/', {'answers': {'pantalla': 'detail'}}, method='put', expect=200)
        body = self.api(self.valuer).get(f'{URL}assessments/{created["id"]}/').json()
        self.assertEqual(body['photos_required']['missing'], ['damage'])
        self.assertEqual([p['view'] for p in body['photos']], ['front', 'back', 'edges', 'screen_on'])

    def test_a_policy_that_asks_for_them_refuses_a_calculation_without_them(self):
        tariff.update_policy(actor=self.boss, company=self.company, data={'require_condition_photos': True})
        created = self.answered({'pantalla': 'detail', 'bateria': '90'})
        res = self.post(f'assessments/{created["id"]}/calculate/', {}, expect=400)
        self.assertEqual((res['code'], res['views']), ('photos_missing', ['front', 'back', 'edges', 'screen_on',
                                                                          'damage']))
        preview = self.api(self.valuer).post(f'{URL}assessments/{created["id"]}/preview/', {}, format='json').json()
        self.assertEqual(preview['photos_missing'], ['front', 'back', 'edges', 'screen_on', 'damage'])
        uploaded = self.full_set(created['id'], ('front', 'back', 'edges', 'screen_on', 'damage'))
        done = self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        self.assertEqual(done['calculation']['photos'],
                         [{'id': p['id'], 'view': p['view'], 'sha256': p['sha256']} for p in uploaded])
        self.assertIn('require_condition_photos', self.api(self.boss).get(f'{URL}policy/').json())

    def test_without_the_policy_a_calculation_goes_on_and_freezes_what_there_is(self):
        created = self.answered()
        done = self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        self.assertEqual(done['calculation']['photos'], [])


class RemoveAndPurgeTest(PhotoBase):
    def test_removing_a_photo_keeps_its_row_drops_its_object_and_sends_a_calculation_back_to_draft(self):
        done = self.calculated()
        photo = self.upload(done['id'], 'front')
        self.assertEqual(TradeInAssessment.objects.get(pk=done['id']).status, 'draft')        # a new photo: recalc
        self.post(f'assessments/{done["id"]}/calculate/', {}, expect=200)
        key = TradeInAssessmentPhoto.objects.get(pk=photo['id']).storage_key
        # The object leaves the storage once the removal commits (a rolled-back removal keeps it).
        with self.captureOnCommitCallbacks(execute=True):
            res = self.api(self.valuer).delete(f'{URL}assessments/{done["id"]}/photos/{photo["id"]}/',
                                               {'reason': 'Foto movida'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        row = TradeInAssessmentPhoto.objects.get(pk=photo['id'])
        self.assertIsNotNone(row.deleted_at)
        self.assertEqual(row.sha256, photo['sha256'])
        self.assertFalse(evidence_storage.get_storage().exists(key))
        self.assertEqual(self.fetch(done['id'], photo['id']).status_code, 404)
        self.assertEqual(TradeInAssessment.objects.get(pk=done['id']).status, 'draft')
        self.assertEqual(self.api(self.valuer).get(f'{URL}assessments/{done["id"]}/photos/').json()['results'], [])

    def test_a_quoted_assessment_keeps_its_photos(self):
        done = self.calculated()
        photo = self.upload(done['id'], 'front')
        self.post(f'assessments/{done["id"]}/calculate/', {}, expect=200)
        quotes.generate(actor=self.valuer, company=self.company, assessment=TradeInAssessment.objects.get(pk=done['id']))
        res = self.api(self.valuer).delete(f'{URL}assessments/{done["id"]}/photos/{photo["id"]}/', {'reason': 'x'},
                                           format='json')
        self.assertEqual((res.status_code, res.json()['code']), (409, 'not_editable'))
        self.upload(done['id'], 'back', expect=409)
        self.assertEqual(self.fetch(done['id'], photo['id']).status_code, 200)

    def test_photos_of_assessments_cancelled_long_ago_are_purged_dry_run_first(self):
        old = self.opened()
        old_photo = self.upload(old['id'], 'front')
        self.post(f'assessments/{old["id"]}/cancel/', {'reason': 'El cliente se fue'}, expect=200)
        TradeInAssessment.objects.filter(pk=old['id']).update(cancelled_at=timezone.now() - timedelta(days=100))
        recent = self.opened()
        recent_photo = self.upload(recent['id'], 'front')
        self.post(f'assessments/{recent["id"]}/cancel/', {'reason': 'Error'}, expect=200)
        live = self.opened()
        live_photo = self.upload(live['id'], 'front')
        keys = {p['id']: TradeInAssessmentPhoto.objects.get(pk=p['id']).storage_key
                for p in (old_photo, recent_photo, live_photo)}
        out = io.StringIO()
        call_command('purge_trade_in_photos', '--days', '90', stdout=out)
        self.assertIn('1', out.getvalue())
        self.assertTrue(evidence_storage.get_storage().exists(keys[old_photo['id']]))       # dry run
        call_command('purge_trade_in_photos', '--days', '90', '--apply', stdout=io.StringIO())
        storage = evidence_storage.get_storage()
        self.assertFalse(storage.exists(keys[old_photo['id']]))
        self.assertTrue(storage.exists(keys[recent_photo['id']]))
        self.assertTrue(storage.exists(keys[live_photo['id']]))
        purged = TradeInAssessmentPhoto.objects.get(pk=old_photo['id'])
        self.assertIsNotNone(purged.purged_at)
        call_command('purge_trade_in_photos', '--days', '90', '--apply', stdout=io.StringIO())   # idempotent


class FailedDeleteIsRetriedTest(PhotoBase):
    """#511 review (IMPORTANT): `purged_at` says the object LEFT the storage. A delete that failed is not recorded as
    done, and the next purge retries it."""

    def broken_storage(self):
        broken = mock.Mock()
        broken.delete.side_effect = OSError('storage down')
        return mock.patch.object(evidence_storage, 'get_storage', return_value=broken)

    def remove(self, assessment_id, photo_id):
        res = self.api(self.valuer).delete(f'{URL}assessments/{assessment_id}/photos/{photo_id}/',
                                           {'reason': 'Foto movida'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_removal_whose_delete_fails_stays_unpurged_until_the_next_purge(self):
        created = self.opened()
        photo = self.upload(created['id'], 'front')
        key = TradeInAssessmentPhoto.objects.get(pk=photo['id']).storage_key
        with self.broken_storage(), self.captureOnCommitCallbacks(execute=True):
            self.remove(created['id'], photo['id'])
        row = TradeInAssessmentPhoto.objects.get(pk=photo['id'])
        self.assertIsNotNone(row.deleted_at)
        self.assertIsNone(row.purged_at)
        self.assertTrue(evidence_storage.get_storage().exists(key))
        call_command('purge_trade_in_photos', '--days', '90', '--apply', stdout=io.StringIO())
        self.assertIsNotNone(TradeInAssessmentPhoto.objects.get(pk=photo['id']).purged_at)
        self.assertFalse(evidence_storage.get_storage().exists(key))

    def test_a_removal_records_the_purge_only_once_the_object_is_gone(self):
        created = self.opened()
        photo = self.upload(created['id'], 'front')
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.remove(created['id'], photo['id'])
        self.assertIsNone(TradeInAssessmentPhoto.objects.get(pk=photo['id']).purged_at)   # not before the commit
        for callback in callbacks:
            callback()
        self.assertIsNotNone(TradeInAssessmentPhoto.objects.get(pk=photo['id']).purged_at)

    def test_a_purge_whose_delete_fails_is_retried_on_the_next_run(self):
        old = self.opened()
        photo = self.upload(old['id'], 'front')
        self.post(f'assessments/{old["id"]}/cancel/', {'reason': 'El cliente se fue'}, expect=200)
        TradeInAssessment.objects.filter(pk=old['id']).update(cancelled_at=timezone.now() - timedelta(days=100))
        key = TradeInAssessmentPhoto.objects.get(pk=photo['id']).storage_key
        out = io.StringIO()
        with self.broken_storage():
            call_command('purge_trade_in_photos', '--days', '90', '--apply', stdout=out)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0', out.getvalue())
        self.assertIsNone(TradeInAssessmentPhoto.objects.get(pk=photo['id']).purged_at)
        self.assertFalse(AdminAuditLog.objects.filter(action='trade_in_photo_purged').exists())
        call_command('purge_trade_in_photos', '--days', '90', '--apply', stdout=io.StringIO())
        self.assertIsNotNone(TradeInAssessmentPhoto.objects.get(pk=photo['id']).purged_at)
        self.assertFalse(evidence_storage.get_storage().exists(key))
        self.assertEqual(AdminAuditLog.objects.filter(action='trade_in_photo_purged').count(), 1)


class NothingMovesTest(PhotoBase):
    def test_no_order_stock_or_unit(self):
        counts = (Order.objects.count(), StockMovement.objects.count(), StockUnit.objects.count())
        created = self.opened()
        self.full_set(created['id'])
        self.assertEqual(counts, (Order.objects.count(), StockMovement.objects.count(), StockUnit.objects.count()))
