"""
MEDIA-OPT-01 · C+D (docs/adr-media-retention.md §4) — the commercial photos of a used device whose sale concluded.

What is fixed here: the calendar-month term; compaction only after a concluded sale; removal only after the term,
with the warranty over; the primary photo kept as a 480 px thumbnail; a «Defecto» photo, a hold, an open service
order, an open return, a refund, a shared file, an unknown or running warranty each keep the photo and say why; a
legal term prevails; a simulation writes nothing; a pass is idempotent, one at a time, and an error on one photo
does not stop it; a hold placed during the pass wins; another company is never touched.
"""
import atexit
import io
import random
import shutil
import tempfile
from datetime import date, timedelta
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from store import evidence_storage, storefront_media
from store import used_photo_retention as retention
from store.models import (
    AdminAuditLog, CompanySettings, Device, MediaRetentionEvent, MediaRetentionRun, Order, OrderReturn,
    OrderUnit, RepairOrder, StockUnit, StorefrontImage, TradeInAssessmentPhoto, UnitEvidenceHold, UnitPhoto,
)
from store.test_device_commerce import SaleShop, _client
from store.tests import _p2d_member

_ROOT = tempfile.mkdtemp(prefix='used-photo-retention-')
# Only the process that created it removes it, at exit (see test_parallel_tempdir_guard).
atexit.register(shutil.rmtree, _ROOT, True)


def photo_bytes(size=(2400, 1800), seed=3):
    """A photo-like JPEG (noise): compaction really shrinks it."""
    rng = random.Random(seed)
    small = Image.frombytes('RGB', (size[0] // 8, size[1] // 8),
                            bytes(rng.randrange(256) for _ in range(size[0] // 8 * size[1] // 8 * 3)))
    out = io.BytesIO()
    small.resize(size, Image.BILINEAR).save(out, 'JPEG', quality=95)
    return out.getvalue()


class AddMonthsTest(TestCase):
    def test_calendar_months_not_days(self):
        self.assertEqual(retention.add_months(date(2026, 8, 31), 6), date(2027, 2, 28))
        self.assertEqual(retention.add_months(date(2027, 8, 31), 6), date(2028, 2, 29))
        self.assertEqual(retention.add_months(date(2026, 1, 15), 6), date(2026, 7, 15))
        self.assertEqual(retention.add_months(date(2026, 12, 7), 6), date(2027, 6, 7))


@override_settings(EVIDENCE_STORAGE_BACKEND='filesystem', EVIDENCE_STORAGE_ROOT=_ROOT,
                   ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class RetentionBase(SaleShop, TestCase):
    def setUp(self):
        super().setUp()
        self.unit = self.sell(self.used_a)
        UnitPhoto.objects.filter(unit=self.unit).delete()      # ready_used's placeholder has no pixels
        self.primary = self.photo(self.unit, view='front', is_primary=True)
        self.back = self.photo(self.unit, view='back', sort_order=1)
        self.defect = self.photo(self.unit, view='defect', sort_order=2, defect_note='Rayón en la esquina')
        self.handover = timezone.now() - timedelta(days=200)
        OrderUnit.objects.filter(unit=self.unit).update(left_at=self.handover)
        self.set_policy(compact=True, months=6, warranty=90)

    def sell(self, unit):
        self.assertEqual(self.add_to_cart(unit).status_code, 200)
        order = self.checkout()
        self.pay(order)
        unit.refresh_from_db()
        self.assertEqual(unit.status, 'sold')
        self.order = order
        return unit

    def add_to_cart(self, unit, session='carrito-a'):
        return _client(host=self.host).post('/api/cart/add/', {'session_key': session, 'product': unit.product_id,
                                                               'unit': str(unit.public_id)}, format='json')

    def photo(self, unit, *, view, sort_order=0, is_primary=False, defect_note='', raw=None):
        now = timezone.now()
        stored = storefront_media.store(
            company=unit.company, actor=None, raw=raw or photo_bytes(seed=sort_order + unit.pk), audit=False,
            provenance={'source_kind': StorefrontImage.SOURCE_OWN_PHOTO, 'license_verified_by': self.staff,
                        'license_verified_at': now})
        return UnitPhoto.objects.create(
            company=unit.company, unit=unit, image_url=stored.url, width=stored.width, height=stored.height,
            view=view, defect_note=defect_note, sort_order=sort_order, is_primary=is_primary,
            attested_by=self.staff, attested_at=now)

    def set_policy(self, *, compact=False, months=None, legal=None, warranty=None):
        CompanySettings.objects.filter(company=self.company).update(
            used_photo_compact_after_sale=compact, used_photo_retention_months=months,
            used_photo_legal_retention_months=legal, used_warranty_days=warranty)

    def stored(self, photo):
        photo.refresh_from_db()
        return StorefrontImage.objects.get(public_id=storefront_media.managed_public_id(photo.image_url))

    def exists(self, key):
        try:
            with evidence_storage.open_stream(key):
                return True
        except evidence_storage.EvidenceStorageError:
            return False

    def decisions(self, **kwargs):
        return {d.photo_id: d for d in retention.plan(company=self.company, **kwargs)}

    def apply(self, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return retention.run(apply=True, company=self.company, **kwargs)


class SimulationTest(RetentionBase):
    def test_a_simulation_writes_nothing(self):
        before = (list(UnitPhoto.objects.values_list('pk', 'image_url', 'retention_stage')),
                  StorefrontImage.objects.count(), AdminAuditLog.objects.count())
        result = retention.run(apply=False, company=self.company)
        self.assertEqual(result['summary'][str(self.company.pk)]['purge'], 1)
        self.assertEqual(before, (list(UnitPhoto.objects.values_list('pk', 'image_url', 'retention_stage')),
                                  StorefrontImage.objects.count(), AdminAuditLog.objects.count()))
        self.assertFalse(MediaRetentionRun.objects.exists())

    def test_the_command_simulates_by_default_and_names_the_reasons(self):
        out = io.StringIO()
        call_command('retain_used_unit_photos', '--company', self.company.slug, stdout=out)
        self.assertIn('simulación', out.getvalue())
        self.assertIn('prueba del estado vendido', out.getvalue())
        self.assertFalse(MediaRetentionRun.objects.exists())


class CompactionTest(RetentionBase):
    def setUp(self):
        super().setUp()
        self.handover = timezone.now() - timedelta(days=10)
        OrderUnit.objects.filter(unit=self.unit).update(left_at=self.handover)

    def test_after_the_sale_each_commercial_photo_is_compacted(self):
        old = self.stored(self.back)
        result = self.apply()
        self.assertEqual(result['done'], {'compact': 2})
        new = self.stored(self.back)
        self.assertNotEqual(new.public_id, old.public_id)
        self.assertLessEqual(max(new.width, new.height), retention.COMPACT_EDGE)
        self.assertLess(new.byte_size, old.byte_size)
        self.back.refresh_from_db()
        self.assertEqual((self.back.retention_stage, self.back.original_byte_size), ('compact', old.byte_size))
        self.assertFalse(StorefrontImage.objects.filter(pk=old.pk).exists())
        self.assertFalse(self.exists(old.storage_key), 'the original file stayed in the storage')
        # Still the shop's own verified photo, still attested: an order line keeps showing it.
        self.assertEqual(new.source_kind, StorefrontImage.SOURCE_OWN_PHOTO)
        self.assertIsNotNone(new.license_verified_at)
        self.assertIsNotNone(self.back.attested_at)
        event = MediaRetentionEvent.objects.get(photo_id=self.back.pk)
        self.assertEqual((event.action, event.company_id, event.bytes_before, event.bytes_after),
                         ('compacted', self.company.pk, old.byte_size, new.byte_size))
        self.assertEqual(event.sold_at, self.handover)

    def test_the_defect_photo_is_never_compacted(self):
        before = self.stored(self.defect).public_id
        self.apply()
        self.assertEqual(self.stored(self.defect).public_id, before)
        self.assertIn('evidence_defect', self.decisions()[self.defect.pk].reasons)

    def test_without_the_company_choice_nothing_is_compacted(self):
        self.set_policy(compact=False, months=6, warranty=90)
        self.assertEqual(self.apply()['done'], {})
        self.assertIn('compact_off', self.decisions()[self.back.pk].reasons)

    def test_a_second_pass_does_nothing_more(self):
        self.apply()
        self.assertEqual(self.apply()['done'], {})


class PlanCostTest(RetentionBase):
    def test_the_simulation_checks_each_device_once_not_each_photo(self):
        # Review of #530: the storage panel runs the simulation on every read; the device-level checks (its sale,
        # holds, service orders) must not be repeated for each of its photos.
        with mock.patch.object(retention, '_sale', wraps=retention._sale) as sale, \
                mock.patch.object(retention, '_open_service', wraps=retention._open_service) as service, \
                mock.patch.object(retention, 'held', wraps=retention.held) as hold:
            decided = retention.plan(company=self.company)
        units = {d.unit_id for d in decided}
        self.assertGreater(len(decided), len(units))
        self.assertEqual((sale.call_count, service.call_count, hold.call_count), (len(units),) * 3)

    def test_with_the_policy_off_the_shared_file_search_never_runs(self):
        # Audit of R23 (P2): `reference_count` searches every image field of every company with LIKE. The storage
        # panel runs the simulation on each read, and with the policy off (as created) nothing can change a file,
        # so the search must not run at all.
        self.set_policy(compact=False, months=None, warranty=90)
        with mock.patch.object(storefront_media, 'reference_count', side_effect=AssertionError('searched')):
            decided = self.decisions()
        self.assertTrue(all(d.action == 'keep' for d in decided.values()))
        self.assertIn('compact_off', decided[self.back.pk].reasons)

    def test_the_shared_file_search_runs_only_for_a_photo_the_policy_would_change(self):
        with mock.patch.object(storefront_media, 'reference_count', return_value=1) as count:
            decided = self.decisions()
        acting = [d for d in decided.values() if d.action != 'keep']
        self.assertTrue(acting)
        self.assertEqual(count.call_count, len(acting))

    def test_the_cache_never_leaks_one_photo_s_reasons_into_another(self):
        decided = self.decisions()
        self.assertEqual(decided[self.defect.pk].reasons, ['evidence_defect'])
        self.assertNotIn('evidence_defect', decided[self.back.pk].reasons)


class BlockedTest(RetentionBase):
    """Each failed check keeps every photo of the device and says why."""

    def assert_kept(self, reason):
        decision = self.decisions()[self.back.pk]
        self.assertEqual(decision.action, 'keep')
        self.assertIn(reason, decision.reasons)
        before = self.stored(self.back).public_id
        self.apply()
        self.assertEqual(self.stored(self.back).public_id, before)

    def test_not_handed_over(self):
        OrderUnit.objects.filter(unit=self.unit).update(left_at=None)
        self.assert_kept('not_delivered')

    def test_a_refunded_sale(self):
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.REFUNDED)
        self.assert_kept('sale_reversed')

    def test_an_open_return(self):
        OrderReturn.objects.create(company=self.company, order=self.order, status=OrderReturn.STATUS_REQUESTED,
                                   reason='Pantalla', requested_by=self.staff)
        self.assert_kept('open_return')

    def test_an_active_hold(self):
        UnitEvidenceHold.objects.create(company=self.company, unit=self.unit, kind='legal', reason='Carta notarial')
        self.assert_kept('hold')

    def test_an_open_service_order_on_the_same_device(self):
        from store.tests import _p4_customer

        customer = _p4_customer(self.company)
        device = Device.objects.create(company=self.company, customer=customer, imei=self.unit.imei,
                                       brand='Marca', model='Teléfono X')
        RepairOrder.objects.create(company=self.company, branch=self.branch, customer=customer, device=device,
                                   number='OS-1', sequence_value=1, reported_issue='No carga')
        self.assert_kept('open_service')

    def test_a_shared_file(self):
        other = UnitPhoto.objects.create(company=self.company, unit=self.used_b, image_url=self.back.image_url,
                                         view='front')
        self.assertTrue(other.pk)
        self.assert_kept('shared_file')

    def test_a_shared_file_the_policy_keeps_anyway_says_the_policy_s_reason(self):
        # Audit of R23 (P2): the shared-file search is asked only when the policy would act.
        UnitPhoto.objects.create(company=self.company, unit=self.used_b, image_url=self.back.image_url, view='front')
        self.set_policy(compact=False, months=None, warranty=90)
        decided = self.decisions()[self.back.pk]
        self.assertEqual(decided.action, 'keep')
        self.assertIn('compact_off', decided.reasons)
        self.assertNotIn('shared_file', decided.reasons)

    def test_an_earlier_sale_never_stands_for_the_current_one(self):
        # Review of #529: a device returned after its handover keeps that OrderUnit row (by design) and its old order
        # stays paid. Sold again, it is `sold` with the NEW order and no handover row yet: the old sale must not count.
        first = self.order
        res = _client(host=self.host).post('/api/cart/add/', {'session_key': 'carrito-b', 'product': self.new128.pk},
                                           format='json')
        self.assertEqual(res.status_code, 200, res.content)
        second = self.checkout(session='carrito-b')
        StockUnit.objects.filter(pk=self.unit.pk).update(order=second)
        self.assertEqual(OrderUnit.objects.get(unit=self.unit).order_id, first.pk)
        self.assert_kept('not_delivered')

    def test_a_sold_device_without_its_order_is_kept(self):
        StockUnit.objects.filter(pk=self.unit.pk).update(order=None)
        self.assert_kept('not_delivered')

    def test_a_device_that_went_back_on_the_shelf(self):
        StockUnit.objects.filter(pk=self.unit.pk).update(status='available')
        self.assertEqual(retention.plan(company=self.company), [])


class RemovalTest(RetentionBase):
    def test_after_the_term_the_commercial_photos_go_and_the_primary_stays_as_a_thumbnail(self):
        back = self.stored(self.back)
        result = self.apply()
        self.assertEqual(result['done'], {'purge': 1, 'thumbnail': 1})
        self.assertFalse(UnitPhoto.objects.filter(pk=self.back.pk).exists())
        self.assertFalse(StorefrontImage.objects.filter(pk=back.pk).exists())
        self.assertFalse(self.exists(back.storage_key))
        thumb = self.stored(self.primary)
        self.assertLessEqual(max(thumb.width, thumb.height), retention.THUMBNAIL_EDGE)
        self.assertEqual(self.primary.retention_stage, 'thumbnail')
        # The «Defecto» photo, evidence of the state sold, is untouched.
        self.assertTrue(UnitPhoto.objects.filter(pk=self.defect.pk, retention_stage='original').exists())
        purged = MediaRetentionEvent.objects.get(photo_id=self.back.pk)
        self.assertEqual((purged.action, purged.bytes_before, purged.bytes_after), ('purged', back.byte_size, 0))
        self.assertEqual(purged.eligible_on, retention.add_months(
            timezone.localtime(self.handover, retention.policy_for(self.company.pk).tz).date(), 6))

    def test_the_term_is_calendar_months_from_the_handover(self):
        handover = timezone.now() - timedelta(days=150)          # less than 6 months
        OrderUnit.objects.filter(unit=self.unit).update(left_at=handover)
        decision = self.decisions()[self.back.pk]
        self.assertIn('term_pending', decision.reasons)
        later = self.decisions(now=timezone.now() + timedelta(days=40))[self.back.pk]
        self.assertEqual(later.action, 'purge')

    def test_a_longer_legal_term_prevails(self):
        self.set_policy(compact=True, months=6, legal=12, warranty=90)
        self.assertIn('term_pending', self.decisions()[self.back.pk].reasons)

    def test_a_warranty_without_a_term_keeps_the_photos(self):
        self.set_policy(compact=True, months=6, warranty=None)
        self.assertIn('warranty_unknown', self.decisions()[self.back.pk].reasons)

    def test_a_running_warranty_keeps_the_photos(self):
        StockUnit.objects.filter(pk=self.unit.pk).update(warranty_days=365)
        self.assertIn('warranty_active', self.decisions()[self.back.pk].reasons)

    def test_without_a_term_nothing_is_removed(self):
        self.set_policy(compact=False, months=None, warranty=90)
        self.assertEqual(self.apply()['done'], {})
        self.assertTrue(UnitPhoto.objects.filter(pk=self.back.pk).exists())

    def test_a_second_pass_does_nothing_more(self):
        self.apply()
        self.assertEqual(self.apply()['done'], {})

    def test_trade_in_photos_are_never_part_of_it(self):
        with mock.patch.object(TradeInAssessmentPhoto.objects, 'filter') as touched:
            self.apply()
        touched.assert_not_called()


class RobustnessTest(RetentionBase):
    def test_an_error_on_one_photo_is_recorded_and_the_pass_goes_on(self):
        real = retention._reencode

        def flaky(photo, stored, **kwargs):
            if photo.pk == self.primary.pk:
                raise OSError('disco')
            return real(photo, stored, **kwargs)

        with mock.patch.object(retention, '_reencode', side_effect=flaky):
            result = self.apply()
        self.assertEqual((result['done'], result['errors']), ({'purge': 1}, 1))
        self.assertTrue(MediaRetentionEvent.objects.filter(photo_id=self.primary.pk, action='error').exists())
        self.primary.refresh_from_db()
        self.assertEqual(self.primary.retention_stage, 'original')
        # The next pass retries it.
        self.assertEqual(self.apply()['done'], {'thumbnail': 1})

    def test_a_failure_after_the_copy_leaves_no_file_behind(self):
        # Review of #529: the compact copy is written before its transaction commits; a later failure removes it.
        OrderUnit.objects.filter(unit=self.unit).update(left_at=timezone.now() - timedelta(days=10))
        keys_before = set(StorefrontImage.objects.values_list('storage_key', flat=True))
        written = []
        real_store = storefront_media.store

        def spy(**kwargs):
            image = real_store(**kwargs)
            written.append(image.storage_key)
            return image

        with mock.patch.object(storefront_media, 'store', side_effect=spy), \
                mock.patch.object(retention, '_event', side_effect=RuntimeError('registro')):
            result = self.apply()
        self.assertEqual(result['errors'], 2)
        self.assertTrue(written)
        for key in written:
            self.assertFalse(self.exists(key), 'an orphan copy stayed in the storage')
        self.assertEqual(set(StorefrontImage.objects.values_list('storage_key', flat=True)), keys_before)
        self.assertEqual(UnitPhoto.objects.filter(unit=self.unit, retention_stage='original').count(), 3)

    def test_a_replaced_file_starts_the_policy_over(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from store import unit_media

        photo = UnitPhoto.objects.filter(unit=self.used_b).first()
        UnitPhoto.objects.filter(pk=photo.pk).update(retention_stage='compact', original_byte_size=999)
        unit_media.replace_photo(unit=self.used_b, photo_id=photo.pk, actor=self.staff,
                                 uploaded=SimpleUploadedFile('nueva.jpg', photo_bytes((800, 600)), 'image/jpeg'))
        photo.refresh_from_db()
        self.assertEqual((photo.retention_stage, photo.original_byte_size), ('original', None))

    def test_a_hold_placed_during_the_pass_wins(self):
        decided = retention.plan(company=self.company)

        def late_plan(**kwargs):
            UnitEvidenceHold.objects.create(company=self.company, unit=self.unit, kind='dispute', reason='Reclamo')
            return decided

        with mock.patch.object(retention, 'plan', side_effect=late_plan):
            result = self.apply()
        self.assertEqual(result['done'], {})
        self.assertTrue(UnitPhoto.objects.filter(pk=self.back.pk).exists())

    def test_another_company_is_never_touched(self):
        other = MediaRetentionRun.objects.count()
        retention.run(apply=False, company=None)
        result = self.apply()
        self.assertEqual(set(result['summary']), {str(self.company.pk)})
        self.assertEqual(MediaRetentionRun.objects.count(), other + 1)

    def test_one_pass_at_a_time(self):
        if connection.vendor != 'postgresql':
            self.skipTest('the lock is PostgreSQL’s')
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_lock(%s, %s)', [retention.LOCK_CLASS, retention.LOCK_KEY])
        try:
            # Another session holds it: a second connection cannot take it.
            from django.db import connections
            other = connections.create_connection('default')
            try:
                with mock.patch.object(retention, 'connection', other):
                    with self.assertRaises(retention.RetentionBusy):
                        retention.run(apply=True, company=self.company)
                    with self.assertRaises(CommandError) as caught:
                        call_command('retain_used_unit_photos', '--apply')
                    self.assertEqual(caught.exception.returncode, 75)
            finally:
                other.close()
        finally:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s, %s)', [retention.LOCK_CLASS, retention.LOCK_KEY])
        self.assertTrue(UnitPhoto.objects.filter(pk=self.back.pk).exists())


class HoldServiceTest(RetentionBase):
    def setUp(self):
        super().setUp()
        self.keeper, _ = _p2d_member(self.company, 'uph_keeper', ['inventory.view', 'inventory.units.evidence_hold'])

    def test_hold_and_release_need_the_capability_a_reason_and_are_audited(self):
        with self.assertRaises(retention.UnitHoldError) as caught:
            retention.hold(actor=self.staff, unit=self.unit, kind='legal', reason='x')
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(retention.UnitHoldError):
            retention.hold(actor=self.keeper, unit=self.unit, kind='legal', reason='  ')
        row = retention.hold(actor=self.keeper, unit=self.unit, kind='legal', reason='Oficio fiscal')
        with self.assertRaises(retention.UnitHoldError) as twice:
            retention.hold(actor=self.keeper, unit=self.unit, kind='dispute', reason='Otra')
        self.assertEqual(twice.exception.status, 409)
        self.assertTrue(AdminAuditLog.objects.filter(action='unit_evidence_hold_set', company=self.company).exists())
        retention.release(actor=self.keeper, unit=self.unit, reason='Archivado')
        row.refresh_from_db()
        self.assertIsNotNone(row.released_at)
        with self.assertRaises(ValueError):
            row.delete()

    def test_the_holder_of_another_company_cannot_hold_this_device(self):
        from store.tests import _p3_company

        other = _p3_company('uph-otra', 'Otra')
        stranger, _ = _p2d_member(other, 'uph_stranger', ['inventory.view', 'inventory.units.evidence_hold'])
        with self.assertRaises(retention.UnitHoldError) as caught:
            retention.hold(actor=stranger, unit=self.unit, kind='legal', reason='Ajeno')
        self.assertEqual(caught.exception.status, 403)

    def test_no_preset_holds_the_capability(self):
        from store.capabilities import DEFAULT_ADMIN_CAPABILITY_CODES, EXPLICIT_GRANT_CODES

        self.assertIn('inventory.units.evidence_hold', EXPLICIT_GRANT_CODES)
        self.assertNotIn('inventory.units.evidence_hold', DEFAULT_ADMIN_CAPABILITY_CODES)


class ConsecutiveSalesAndRacesTest(RetentionBase):
    """Owner's checklist for #529: resale, returns, devices without an order, and a pass racing a sale or a return."""

    def resell(self, *, paid=True, left_at=None):
        """The device back from its first buyer and sold again on a second order (handed over at `left_at`)."""
        res = _client(host=self.host).post('/api/cart/add/', {'session_key': 'carrito-b', 'product': self.new128.pk},
                                           format='json')
        self.assertEqual(res.status_code, 200, res.content)
        second = self.checkout(session='carrito-b')
        if paid:
            Order.objects.filter(pk=second.pk).update(status=Order.Status.PAID)
        StockUnit.objects.filter(pk=self.unit.pk).update(order=second, status='sold')
        if left_at is not None:
            OrderUnit.objects.create(company=self.company, order=second, product_id=self.unit.product_id,
                                     unit=self.unit, left_at=left_at)
        return second

    def test_a_received_return_also_blocks(self):
        OrderReturn.objects.create(company=self.company, order=self.order, status=OrderReturn.STATUS_RECEIVED,
                                   reason='Pantalla', requested_by=self.staff, received_at=timezone.now(),
                                   receiving_branch=self.branch)
        decision = self.decisions()[self.back.pk]
        self.assertEqual(decision.action, 'keep')
        self.assertIn('open_return', decision.reasons)

    def test_a_resale_still_open_keeps_every_photo(self):
        self.resell(paid=False)
        before = {p.pk: self.stored(p).public_id for p in (self.primary, self.back)}
        self.assertEqual(self.apply()['done'], {})
        for photo in (self.primary, self.back):
            self.assertEqual(self.stored(photo).public_id, before[photo.pk])
            self.assertEqual(photo.retention_stage, 'original')

    def test_a_resale_handed_over_counts_from_the_new_handover(self):
        recent = timezone.now() - timedelta(days=10)
        self.resell(left_at=recent)
        decision = self.decisions()[self.back.pk]
        self.assertEqual(decision.sold_at, recent)
        # Six months from the SECOND handover are not up: the photo is only compacted, never purged.
        self.assertNotEqual(decision.action, 'purge')
        self.apply()
        self.assertTrue(UnitPhoto.objects.filter(pk=self.back.pk).exists())

    def test_a_return_opened_during_the_pass_wins(self):
        decided = retention.plan(company=self.company)
        self.assertTrue(any(d.action == 'purge' for d in decided))

        def late_plan(**kwargs):
            OrderReturn.objects.create(company=self.company, order=self.order, status=OrderReturn.STATUS_REQUESTED,
                                       reason='Reclamo', requested_by=self.staff)
            return decided

        with mock.patch.object(retention, 'plan', side_effect=late_plan):
            result = self.apply()
        self.assertEqual(result['done'], {})
        self.assertTrue(UnitPhoto.objects.filter(pk=self.back.pk, retention_stage='original').exists())

    def test_a_resale_during_the_pass_wins(self):
        decided = retention.plan(company=self.company)

        def late_plan(**kwargs):
            self.resell(paid=False)
            return decided

        with mock.patch.object(retention, 'plan', side_effect=late_plan):
            result = self.apply()
        self.assertEqual(result['done'], {})
        self.assertTrue(UnitPhoto.objects.filter(pk=self.back.pk, retention_stage='original').exists())

    def test_compaction_only_also_rechecks_a_late_return(self):
        self.set_policy(compact=True, months=None, warranty=90)
        decided = retention.plan(company=self.company)
        self.assertTrue(any(d.action == 'compact' for d in decided))

        def late_plan(**kwargs):
            OrderReturn.objects.create(company=self.company, order=self.order, status=OrderReturn.STATUS_REQUESTED,
                                       reason='Reclamo', requested_by=self.staff)
            return decided

        with mock.patch.object(retention, 'plan', side_effect=late_plan):
            result = self.apply()
        self.assertEqual(result['done'], {})
        self.assertTrue(UnitPhoto.objects.filter(pk=self.back.pk, retention_stage='original').exists())
