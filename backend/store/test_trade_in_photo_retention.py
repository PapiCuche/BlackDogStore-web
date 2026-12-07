"""
TRADE-IN PHOTO RETENTION (docs/politica-conservacion-fotos-parte-de-pago.md) — the owner's retention policy for the
private condition photos of a trade-in assessment.

What these tests hold:
  * a cancelled assessment that never had an approval keeps its photos 90 days after it was cancelled, then they may be
    purged; the command refuses a shorter term and accepts a longer one (a legal or contractual term prevails);
  * an assessment that was ever approved — itself, or through any of its quotes (approval fields, or a status that only
    exists after an approval) — is never purged, whatever happened afterwards;
  * an EVIDENCE HOLD (a device received, a case in dispute) keeps every photo of its assessment, the withdrawn ones
    whose delete failed included; releasing it makes them eligible again. A platform MASTER sets and releases it with
    an audited command, dry run by default;
  * one purge at a time: a second concurrent run does nothing and exits with its own code (75);
  * the rest is as before: dry run by default, rows and hashes stay, one audit per photo, idempotent.
"""
import io
import json
from datetime import timedelta
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.utils import timezone

from store import evidence_storage
from store import test_trade_in_photos as photo_tests
from store import trade_in_photos as photos
from store import trade_in_quote as quotes
from store.models import AdminAuditLog, TradeInAssessment, TradeInAssessmentPhoto, TradeInQuote

URL = photo_tests.URL
NEEDS_APPROVAL = {'pantalla': 'not_working', 'bateria': '90'}


class RetentionBase(photo_tests.PhotoBase):
    def setUp(self):
        super().setUp()
        self.master = get_user_model().objects.create_superuser('tir_master', None, 'Pass123!')

    # -- building blocks ------------------------------------------------------------------------------------------

    def key(self, photo_id):
        return TradeInAssessmentPhoto.objects.get(pk=photo_id).storage_key

    def stored(self, photo_id) -> bool:
        return evidence_storage.get_storage().exists(self.key(photo_id))

    def purged(self, photo_id) -> bool:
        return TradeInAssessmentPhoto.objects.get(pk=photo_id).purged_at is not None

    def backdate(self, assessment_id, days):
        TradeInAssessment.objects.filter(pk=assessment_id).update(cancelled_at=timezone.now() - timedelta(days=days))

    def cancelled_with_photo(self, days):
        """A draft with one photo, cancelled `days` ago: never approved."""
        created = self.opened()
        photo = self.upload(created['id'], 'front')
        self.post(f'assessments/{created["id"]}/cancel/', {'reason': 'El cliente se fue'}, expect=200)
        self.backdate(created['id'], days)
        return created['id'], photo['id']

    def calculated_with_photo(self, answers=None):
        created = self.answered(answers)
        photo = self.upload(created['id'], 'front')
        self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        return TradeInAssessment.objects.get(pk=created['id']), photo['id']

    def purge(self, *args):
        out = io.StringIO()
        call_command('purge_trade_in_photos', *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def hold(self, assessment_id, reason='Reclamo del cliente por la pantalla', kind='dispute'):
        return photos.hold_evidence(actor=self.master, assessment=TradeInAssessment.objects.get(pk=assessment_id),
                                    kind=kind,
                                    reason=reason)

    def release(self, assessment_id, reason='Reclamo cerrado'):
        return photos.release_evidence(actor=self.master,
                                       assessment=TradeInAssessment.objects.get(pk=assessment_id), reason=reason)

    def broken_storage(self):
        broken = mock.Mock()
        broken.delete.side_effect = OSError('storage down')
        return mock.patch.object(evidence_storage, 'get_storage', return_value=broken)

    def withdrawn_left_behind(self):
        """A photo withdrawn from a draft whose delete failed: its object is still there, unpurged."""
        created = self.opened()
        photo = self.upload(created['id'], 'front')
        with self.broken_storage(), self.captureOnCommitCallbacks(execute=True):
            res = self.api(self.valuer).delete(f'{URL}assessments/{created["id"]}/photos/{photo["id"]}/',
                                               {'reason': 'Foto movida'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(self.purged(photo['id']))
        self.assertTrue(self.stored(photo['id']))
        return created['id'], photo['id']


class RetentionTermTest(RetentionBase):
    def test_89_days_after_the_cancellation_it_stays_91_days_it_goes(self):
        _young, kept = self.cancelled_with_photo(89)
        _old, gone = self.cancelled_with_photo(91)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge())                          # default: 90 days, dry run
        self.assertTrue(self.stored(gone))
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--apply'))
        self.assertTrue(self.stored(kept))
        self.assertFalse(self.purged(kept))
        self.assertFalse(self.stored(gone))
        row = TradeInAssessmentPhoto.objects.get(pk=gone)
        self.assertIsNotNone(row.purged_at)
        self.assertRegex(row.sha256, r'^[0-9a-f]{64}$')                                  # the row and hash stay
        self.assertEqual(AdminAuditLog.objects.filter(action='trade_in_photo_purged').count(), 1)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--apply'))                 # idempotent

    def test_a_term_below_90_days_is_refused(self):
        _assessment, photo = self.cancelled_with_photo(91)
        for days in ('30', '89', '0', '-5'):
            with self.subTest(days=days), self.assertRaises(CommandError) as caught:
                self.purge('--days', days, '--apply')
            self.assertIn('90', str(caught.exception))
        self.assertTrue(self.stored(photo))
        with self.assertRaises(ValueError):
            photos.purge(days=30, apply=True)
        self.assertTrue(self.stored(photo))

    def test_a_longer_legal_or_contractual_term_prevails(self):
        _a, kept = self.cancelled_with_photo(100)
        _b, gone = self.cancelled_with_photo(400)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--days', '365', '--apply'))
        self.assertTrue(self.stored(kept))
        self.assertFalse(self.stored(gone))

    def test_the_help_says_the_minimum_and_that_a_longer_term_prevails(self):
        from store.management.commands.purge_trade_in_photos import Command

        parser = Command().create_parser('manage.py', 'purge_trade_in_photos')
        days = next(action for action in parser._actions if '--days' in action.option_strings)
        self.assertEqual(days.default, 90)
        self.assertIn('90', days.help)
        self.assertIn('legal', days.help)


class ApprovedIsNeverPurgedTest(RetentionBase):
    def test_an_approved_assessment_then_cancelled_is_never_purged(self):
        assessment, photo = self.calculated_with_photo(NEEDS_APPROVAL)
        self.post(f'assessments/{assessment.pk}/approve/', {}, user=self.approver, expect=200)
        self.post(f'assessments/{assessment.pk}/cancel/', {'reason': 'El cliente desistió'}, expect=200)
        self.backdate(assessment.pk, 3650)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--apply'))
        self.assertTrue(self.stored(photo))
        self.assertFalse(self.purged(photo))

    def test_a_quote_approved_then_cancelled_is_never_purged(self):
        assessment, photo = self.calculated_with_photo(NEEDS_APPROVAL)
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        self.assertEqual(quote.status, TradeInQuote.STATUS_PENDING_APPROVAL)
        quote = quotes.approve(actor=self.approver, company=self.company, quote=quote)
        quotes.cancel(actor=self.valuer, company=self.company, quote=quote, reason='El cliente no volvió')
        self.assertEqual(TradeInAssessment.objects.get(pk=assessment.pk).status, 'cancelled')
        self.backdate(assessment.pk, 3650)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--apply'))
        self.assertTrue(self.stored(photo))

    def test_a_quote_approved_without_needing_it_then_cancelled_is_never_purged(self):
        """`not_needed`: approved at birth, with no approver and no instant — still an approved offer."""
        assessment, photo = self.calculated_with_photo()
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        self.assertEqual((quote.status, quote.approval_kind, quote.approved_at), ('approved', 'not_needed', None))
        quotes.cancel(actor=self.valuer, company=self.company, quote=quote, reason='El cliente no volvió')
        self.backdate(assessment.pk, 3650)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--apply'))
        self.assertTrue(self.stored(photo))

    def test_a_quote_pending_then_rejected_and_never_approved_is_purged_after_90_days(self):
        assessment, photo = self.calculated_with_photo(NEEDS_APPROVAL)
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        rejected = quotes.reject(actor=self.approver, company=self.company, quote=quote, note='Muy alto')
        revision = quotes.revise(actor=self.valuer, company=self.company, quote=rejected, data={})
        self.assertEqual(revision.status, TradeInQuote.STATUS_PENDING_APPROVAL)
        quotes.cancel(actor=self.valuer, company=self.company, quote=revision, reason='El cliente no volvió')
        self.assertEqual(sorted(TradeInQuote.objects.filter(assessment=assessment).values_list('status', flat=True)),
                         ['cancelled', 'superseded'])
        self.backdate(assessment.pk, 89)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--apply'))
        self.assertTrue(self.stored(photo))
        self.backdate(assessment.pk, 91)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--apply'))
        self.assertFalse(self.stored(photo))
        self.assertTrue(self.purged(photo))

    def test_every_trace_of_an_approval_on_a_quote_excludes_it(self):
        """Conservative: any approval field, or a status that only exists after an approval, is enough on its own."""
        assessment, photo = self.calculated_with_photo(NEEDS_APPROVAL)
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        quotes.cancel(actor=self.valuer, company=self.company, quote=quote, reason='El cliente no volvió')
        self.backdate(assessment.pk, 400)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge())                          # never approved: due
        now = timezone.now()
        # An issued status needs its instants (database check); they say nothing about an approval on their own.
        TradeInQuote.objects.filter(pk=quote.pk).update(issued_at=now, valid_until=now + timedelta(hours=1))
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge())
        traces = [{'approved_at': now}, {'approved_by': self.approver}, {'approval_kind': 'approver'},
                  *({'status': status} for status in ('approved', 'issued', 'accepted', 'declined', 'expired'))]
        for trace in traces:
            with self.subTest(trace=trace):
                TradeInQuote.objects.filter(pk=quote.pk).update(**trace)
                self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge())
                TradeInQuote.objects.filter(pk=quote.pk).update(status='cancelled', approved_at=None,
                                                                approved_by=None, approval_kind='')
        for trace in ({'approved_at': now}, {'approved_by': self.approver}, {'approval_kind': 'self'}):
            with self.subTest(assessment_trace=trace):
                TradeInAssessment.objects.filter(pk=assessment.pk).update(**trace)
                self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge())
                TradeInAssessment.objects.filter(pk=assessment.pk).update(approved_at=None, approved_by=None,
                                                                          approval_kind='')
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--apply'))
        self.assertFalse(self.stored(photo))


class EvidenceHoldTest(RetentionBase):
    def test_a_held_cancelled_assessment_is_never_purged_until_released(self):
        assessment_id, photo = self.cancelled_with_photo(400)
        self.hold(assessment_id)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--apply'))
        self.assertTrue(self.stored(photo))
        self.release(assessment_id)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--apply'))
        self.assertFalse(self.stored(photo))

    def test_a_held_withdrawn_photo_whose_delete_failed_is_not_retried_until_released(self):
        assessment_id, photo = self.withdrawn_left_behind()
        self.hold(assessment_id)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 0 ', self.purge('--apply'))
        self.assertTrue(self.stored(photo))
        self.assertFalse(self.purged(photo))
        self.release(assessment_id)
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', self.purge('--apply'))
        self.assertTrue(self.purged(photo))

    def test_the_hold_is_written_on_any_status_and_nothing_else_moves(self):
        assessment, _photo = self.calculated_with_photo()
        quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        held = self.hold(assessment.pk)                                                  # a quoted assessment
        self.assertEqual((held.evidence_hold, held.evidence_hold_by_id), (True, self.master.pk))
        self.assertIsNotNone(held.evidence_hold_at)
        held.cancel_reason = 'cambiado'
        with self.assertRaises(ValidationError):                                         # still frozen
            held.save(update_fields=['cancel_reason', 'evidence_hold_reason'])
        released = self.release(assessment.pk)
        # The last hold stays readable (who, when, why) next to its release; the flag is what the purge reads.
        self.assertEqual((released.evidence_hold, released.evidence_hold_reason, released.evidence_hold_by_id),
                         (False, 'Reclamo del cliente por la pantalla', self.master.pk))
        self.assertEqual((released.evidence_hold_release_reason, released.evidence_hold_released_by_id),
                         ('Reclamo cerrado', self.master.pk))
        self.assertIsNotNone(released.evidence_hold_released_at)
        again = self.hold(assessment.pk, reason='Segundo reclamo')
        self.assertEqual((again.evidence_hold, again.evidence_hold_reason, again.evidence_hold_release_reason,
                          again.evidence_hold_released_by_id, again.evidence_hold_released_at),
                         (True, 'Segundo reclamo', '', None, None))
        self.assertEqual(TradeInAssessment.objects.get(pk=assessment.pk).status, 'quoted')
        cancelled_id, _ = self.cancelled_with_photo(1)
        self.assertTrue(self.hold(cancelled_id).evidence_hold)                          # a cancelled one

    def test_a_photo_of_a_held_assessment_cannot_be_withdrawn(self):
        created = self.opened()
        photo = self.upload(created['id'], 'front')
        self.hold(created['id'])
        url = f'{URL}assessments/{created["id"]}/photos/{photo["id"]}/'
        with self.captureOnCommitCallbacks(execute=True):
            res = self.api(self.valuer).delete(url, {'reason': 'Foto movida'}, format='json')
        self.assertEqual((res.status_code, res.json()['code']), (409, 'evidence_held'), res.content)
        self.assertIn('retenida', res.json()['detail'])
        row = TradeInAssessmentPhoto.objects.get(pk=photo['id'])
        self.assertEqual((row.deleted_at, row.purged_at), (None, None))
        self.assertTrue(self.stored(photo['id']))
        self.release(created['id'])
        with self.captureOnCommitCallbacks(execute=True):
            res = self.api(self.valuer).delete(url, {'reason': 'Foto movida'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(self.purged(photo['id']))

    def test_a_reason_may_carry_a_date_or_a_label(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        self.assertTrue(self.hold(assessment_id, reason='Reclamo del 2026-12-07 sobre EVA-000123').evidence_hold)

    def test_who_may_hold_and_what_a_reason_is(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        assessment = TradeInAssessment.objects.get(pk=assessment_id)
        for actor in (self.boss, self.admin, None):
            with self.subTest(actor=getattr(actor, 'username', None)), self.assertRaises(photos.EvidenceHoldError):
                photos.hold_evidence(actor=actor, assessment=assessment, kind='dispute', reason='Reclamo')
        for kind in ('', 'otra', None):
            with self.subTest(kind=kind), self.assertRaises(photos.EvidenceHoldError):
                self.hold(assessment_id, kind=kind)
        for reason in ('', '   ', 'x' * 301, 'IMEI 356938035643809', 'Escribir a persona@ejemplo.invalid',
                       'Llamar al 999 888 777', 'Llamar al +51 999-888-777', 'Tel. 987654321'):
            with self.subTest(reason=reason[:20]), self.assertRaises(photos.EvidenceHoldError):
                self.hold(assessment_id, reason=reason)
        with self.assertRaises(photos.EvidenceHoldError):
            self.release(assessment_id)                                                  # nothing to release
        self.hold(assessment_id)
        with self.assertRaises(photos.EvidenceHoldError):
            self.hold(assessment_id, reason='Otro reclamo')                              # already held
        with self.assertRaises(photos.EvidenceHoldError):
            self.release(assessment_id, reason='')
        self.assertFalse(AdminAuditLog.objects.filter(action='trade_in_evidence_hold_released').exists())
        self.assertEqual(AdminAuditLog.objects.filter(action='trade_in_evidence_hold_set').count(), 1)


class EvidenceHoldCommandTest(RetentionBase):
    def command(self, *args):
        out = io.StringIO()
        call_command('hold_trade_in_evidence', *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def test_dry_run_by_default_then_applied_and_audited_with_its_company(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        common = ('--assessment', str(assessment_id), '--actor', str(self.master.pk))
        with self.assertRaises(CommandError):                                            # a hold says its kind
            self.command(*common, '--reason', 'Reclamo del cliente por la pantalla', '--apply')
        common_hold = (*common, '--kind', 'dispute')
        out = self.command(*common_hold, '--reason', 'Reclamo del cliente por la pantalla')
        self.assertIn('simulación', out)
        self.assertFalse(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold)
        self.assertFalse(AdminAuditLog.objects.filter(action__startswith='trade_in_evidence_hold').exists())
        self.command(*common_hold, '--reason', 'Reclamo del cliente por la pantalla', '--apply')
        held = TradeInAssessment.objects.get(pk=assessment_id)
        self.assertEqual((held.evidence_hold, held.evidence_hold_kind, held.evidence_hold_reason),
                         (True, 'dispute', 'Reclamo del cliente por la pantalla'))
        row = AdminAuditLog.objects.get(action='trade_in_evidence_hold_set')
        self.assertEqual((row.company_id, row.target_type, row.target_id, row.actor_id),
                         (self.company.pk, 'trade_in_assessment', str(assessment_id), self.master.pk))
        self.assertTrue(row.metadata['has_reason'])
        self.assertNotIn('Reclamo', json.dumps(row.metadata))                           # the text lives on the row
        self.command(*common, '--release', '--reason', 'Reclamo cerrado', '--apply')
        self.assertFalse(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold)
        row = AdminAuditLog.objects.get(action='trade_in_evidence_hold_released')
        self.assertEqual((row.company_id, row.metadata['has_reason']), (self.company.pk, True))
        self.assertNotIn('Reclamo', json.dumps(row.metadata))
        self.assertEqual(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold_release_reason,
                         'Reclamo cerrado')

    def test_it_refuses_an_assessment_that_does_not_exist(self):
        with self.assertRaises(CommandError) as caught:
            self.command('--assessment', '999999', '--actor', str(self.master.pk), '--kind', 'dispute',
                         '--reason', 'Reclamo', '--apply')
        self.assertIn('999999', str(caught.exception))
        self.assertFalse(AdminAuditLog.objects.filter(action__startswith='trade_in_evidence_hold').exists())

    def test_only_an_active_holder_of_the_capability_or_the_master(self):
        from store import finance_test_support as fx

        assessment_id, _photo = self.cancelled_with_photo(400)
        inactive = get_user_model().objects.create_superuser('tir_master_off', None, 'Pass123!', is_active=False)
        foreign = fx.member(self.other, 'tir_guarda_otro', ['sales.tradein.evidence_hold'])
        for actor in (str(self.boss.pk), str(inactive.pk), str(foreign.pk), '999999', 'tir_master'):
            with self.subTest(actor=actor), self.assertRaises(CommandError):
                self.command('--assessment', str(assessment_id), '--actor', actor, '--kind', 'dispute',
                             '--reason', 'Reclamo', '--apply')
        self.assertFalse(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold)
        keeper = fx.member(self.company, 'tir_guarda', ['sales.tradein.evidence_hold'])
        self.command('--assessment', str(assessment_id), '--actor', str(keeper.pk), '--kind', 'legal',
                     '--reason', 'Plazo contractual', '--apply')
        self.assertEqual(TradeInAssessment.objects.get(pk=assessment_id).evidence_hold_by_id, keeper.pk)

    def test_a_refused_hold_is_a_command_error(self):
        assessment_id, _photo = self.cancelled_with_photo(400)
        with self.assertRaises(CommandError):
            self.command('--assessment', str(assessment_id), '--actor', str(self.master.pk), '--release',
                         '--reason', 'Nada que soltar', '--apply')


class ChangedDuringTheRunTest(RetentionBase):
    """Each photo is checked again, under its assessment's row lock, right before its object goes: what changed since
    the run listed its candidates (a hold, an approval) wins."""

    def run_changing_the_second(self, change, second=None):
        _first_assessment, first = self.cancelled_with_photo(400)
        second_assessment, second = second or self.cancelled_with_photo(400)
        self.assertLess(first, second)                                                   # the run goes by photo id
        real = photos.storage.delete_quietly
        calls = []

        def delete_then_change(key):
            calls.append(key)
            if len(calls) == 1:
                change(second_assessment)
            return real(key)

        with mock.patch.object(photos.storage, 'delete_quietly', side_effect=delete_then_change):
            out = self.purge('--apply')
        self.assertIn('TRADE_IN_PHOTOS_PURGE 1 ', out)
        self.assertEqual(calls, [self.key(first)])
        self.assertFalse(self.stored(first))
        self.assertTrue(self.stored(second))
        self.assertFalse(self.purged(second))
        self.assertEqual(AdminAuditLog.objects.filter(action='trade_in_photo_purged').count(), 1)

    def test_a_hold_set_during_the_run_keeps_the_next_photo(self):
        self.run_changing_the_second(lambda assessment_id: TradeInAssessment.objects.filter(pk=assessment_id).update(
            evidence_hold=True, evidence_hold_kind='dispute', evidence_hold_reason='Reclamo',
            evidence_hold_at=timezone.now()))

    def test_a_quote_approval_landing_during_the_run_keeps_the_next_photo(self):
        first = self.cancelled_with_photo(400)
        assessment, photo = self.calculated_with_photo(NEEDS_APPROVAL)
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        quotes.cancel(actor=self.valuer, company=self.company, quote=quote, reason='El cliente no volvió')
        self.backdate(assessment.pk, 400)
        # The first candidate is made before the second so the run reaches it first.
        self.cancelled_with_photo = lambda days: first
        self.run_changing_the_second(
            lambda assessment_id: TradeInQuote.objects.filter(assessment_id=assessment_id).update(
                approved_at=timezone.now(), approved_by=self.approver, approval_kind='approver'),
            second=(assessment.pk, photo))


@skipUnless(connection.vendor == 'postgresql', 'The purge lock is a PostgreSQL advisory lock.')
class OnePurgeAtATimeTest(RetentionBase):
    def hold_the_lock(self):
        other = connections.create_connection('default')
        self.addCleanup(other.close)
        with other.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [photos.PURGE_LOCK_CLASS, photos.PURGE_LOCK_KEY])
            self.assertTrue(cursor.fetchone()[0])
        return other

    def lock_is_free(self) -> bool:
        other = connections.create_connection('default')
        try:
            with other.cursor() as cursor:
                cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [photos.PURGE_LOCK_CLASS, photos.PURGE_LOCK_KEY])
                free = cursor.fetchone()[0]
                if free:
                    cursor.execute('SELECT pg_advisory_unlock(%s, %s)',
                                   [photos.PURGE_LOCK_CLASS, photos.PURGE_LOCK_KEY])
            return free
        finally:
            other.close()

    def test_a_second_run_is_busy_does_nothing_and_exits_75(self):
        _assessment, photo = self.cancelled_with_photo(400)
        self.hold_the_lock()
        for args in (('--apply',), ()):
            with self.subTest(args=args), self.assertRaises(CommandError) as caught:
                self.purge(*args)
            self.assertEqual(caught.exception.returncode, 75)
            self.assertIn('ocupado', str(caught.exception))
        self.assertTrue(self.stored(photo))
        self.assertFalse(AdminAuditLog.objects.filter(action='trade_in_photo_purged').exists())
        with self.assertRaises(photos.PurgeBusy):
            photos.purge(days=90, apply=True)

    def test_the_lock_is_released_after_a_run_and_after_a_failure(self):
        self.cancelled_with_photo(400)
        self.purge('--apply')
        self.assertTrue(self.lock_is_free())
        self.cancelled_with_photo(400)
        with mock.patch.object(photos.storage, 'delete_quietly', side_effect=RuntimeError('boom')), \
                self.assertRaises(RuntimeError):
            self.purge('--apply')
        self.assertTrue(self.lock_is_free())
