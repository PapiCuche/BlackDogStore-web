"""
FISCAL-ANNUL-01 · PR-1 — the guards of the existing void and credit-note services
(docs/adr-fiscal-anulaciones-ajustes.md §2.2, H1 · H2 · H4).

H1  A Comunicación de Baja (RA) is allowed only while BOTH seven-day windows hold:
    the issue date in Lima + 7 (SUNAT's validator, error 2957, counts from the issue
    date) and the date the accepted CDR was received + 7 (RS 097-2012 art. 14.1.b,
    text of RS 114-2019). The stricter one applies, and the refusal names it.
H2  The credit-note service only emits a FULL reversal, so it only accepts the
    Catálogo 09 reasons that mean one: 01, 02 and 06. Any other reason is refused
    before a correlative is reserved.
H4  At most one live full credit note per original. A second request with another
    key is refused under the original's row lock; the same key stays idempotent.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.db import connection, connections
from django.test import TransactionTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from store.fiscal_services import FiscalError, submit_fiscal_document
from store.models import (
    FiscalDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalSeries, FiscalVoidCommunication,
    FiscalVoidCommunicationDocument, FiscalVoidStatus,
)
from store.tests import Fiscal5aNoteBase, _accepted, _FakeProvider, _p2d_member

LIMA = ZoneInfo('America/Lima')
UTC = ZoneInfo('UTC')

#: Late evening in Lima is already the next day in UTC: a deadline computed on the
#: UTC date would be one day too generous.
ISSUE_DAY = date(2026, 12, 1)
LATE_EVENING_LIMA = datetime(2026, 12, 1, 23, 30, tzinfo=LIMA)


class _VoidScenario(Fiscal5aNoteBase):
    def _actor(self):
        if not hasattr(self, '_attestor'):
            self._attestor, _ = _p2d_member(self.company, 'annul_attestor', ['company.view'])
        return self._attestor

    def _attested(self, document, *, issued_at, cdr_accepted_at):
        from store.fiscal_void_services import attest_not_granted
        FiscalDocument.objects.filter(pk=document.pk).update(issued_at=issued_at, cdr_accepted_at=cdr_accepted_at)
        document.refresh_from_db()
        attest_not_granted(document, actor=self._actor(), reason='NUNCA SE ENTREGÓ AL ADQUIRENTE')
        document.refresh_from_db()
        return document

    def _invoice(self, *, issued_at, cdr_accepted_at):
        return self._attested(self._accepted_invoice(), issued_at=issued_at, cdr_accepted_at=cdr_accepted_at)


class VoidDeadlineTwoClocksTest(_VoidScenario):
    """H1: issue date + 7 (Lima) AND CDR + 7, whichever ends first."""

    def check(self, document, today):
        from store.fiscal_void_services import check_void_eligible
        check_void_eligible(document, today=today)

    def refused(self, document, today):
        with self.assertRaises(FiscalError) as ctx:
            self.check(document, today)
        return str(ctx.exception)

    def test_issue_clock_day_7_is_allowed_and_day_8_refused_in_lima(self):
        # Issued 23:30 in Lima (04:30 UTC of the NEXT day), CDR the same minute.
        doc = self._invoice(issued_at=LATE_EVENING_LIMA, cdr_accepted_at=LATE_EVENING_LIMA)
        self.check(doc, ISSUE_DAY + timedelta(days=7))
        message = self.refused(doc, ISSUE_DAY + timedelta(days=8))
        self.assertIn('2026-12-08', message)
        self.assertIn('emisión', message)

    def test_a_late_cdr_does_not_extend_the_issue_window(self):
        # Sent (or reconciled) three days after issuing: the CDR window would run to the
        # 11th, but SUNAT counts from the issue date (2957) and refuses on the 9th.
        doc = self._invoice(issued_at=LATE_EVENING_LIMA,
                            cdr_accepted_at=datetime(2026, 12, 4, 10, 0, tzinfo=LIMA))
        self.check(doc, ISSUE_DAY + timedelta(days=7))
        message = self.refused(doc, ISSUE_DAY + timedelta(days=8))
        self.assertIn('2026-12-08', message)
        self.assertIn('emisión', message)

    def test_cdr_clock_day_7_is_allowed_and_day_8_refused(self):
        # The CDR window binds when it ends first (a CDR dated before the issue).
        cdr_day = date(2026, 11, 29)
        doc = self._invoice(issued_at=LATE_EVENING_LIMA,
                            cdr_accepted_at=datetime(2026, 11, 29, 23, 30, tzinfo=LIMA))
        self.check(doc, cdr_day + timedelta(days=7))
        message = self.refused(doc, cdr_day + timedelta(days=8))
        self.assertIn('2026-12-06', message)
        self.assertIn('CDR', message)

    def test_the_deadline_is_the_stricter_of_the_two(self):
        from store.fiscal_void_services import void_deadline
        doc = self._invoice(issued_at=LATE_EVENING_LIMA,
                            cdr_accepted_at=datetime(2026, 12, 4, 10, 0, tzinfo=LIMA))
        self.assertEqual(void_deadline(doc), date(2026, 12, 8))
        FiscalDocument.objects.filter(pk=doc.pk).update(
            cdr_accepted_at=datetime(2026, 11, 29, 9, 0, tzinfo=UTC))   # 04:00 Lima, the 29th
        doc.refresh_from_db()
        self.assertEqual(void_deadline(doc), date(2026, 12, 6))

    def test_without_a_cdr_date_the_deadline_is_still_not_provable(self):
        from store.fiscal_void_services import void_deadline
        doc = self._invoice(issued_at=LATE_EVENING_LIMA, cdr_accepted_at=None)
        self.assertIsNone(void_deadline(doc))
        self.assertIn('REVISIÓN', self.refused(doc, ISSUE_DAY).upper())

    def test_the_send_gate_uses_the_same_deadline(self):
        from store.fiscal_void_services import create_void_communication, void_send_blocked_reason
        doc = self._invoice(issued_at=LATE_EVENING_LIMA,
                            cdr_accepted_at=datetime(2026, 12, 4, 10, 0, tzinfo=LIMA))
        # Created and signed inside the window (the gate is re-read on sending).
        FiscalDocument.objects.filter(pk=doc.pk).update(
            issued_at=datetime.now(tz=LIMA), cdr_accepted_at=datetime.now(tz=LIMA))
        doc.refresh_from_db()
        void = create_void_communication(self.company, targets=[(doc, 'NO OTORGADA')], request_key='rk')
        FiscalDocument.objects.filter(pk=doc.pk).update(
            issued_at=LATE_EVENING_LIMA, cdr_accepted_at=datetime(2026, 12, 4, 10, 0, tzinfo=LIMA))
        self.assertIsNone(void_send_blocked_reason(void, today=ISSUE_DAY + timedelta(days=7)))
        reason = void_send_blocked_reason(void, today=ISSUE_DAY + timedelta(days=8))
        self.assertIsNotNone(reason, 'una baja vencida por la fecha de emisión no debe transmitirse')
        self.assertIn('2026-12-08', reason)
        self.assertIn('emisión', reason)

    def test_a_credit_note_voided_by_ra_follows_both_clocks(self):
        from store.fiscal_note_services import create_fiscal_note, sign_fiscal_note
        original = self._accepted_invoice()
        note, _ = create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                                     reason_description='ANULACION DE LA OPERACION', request_key='nc')
        note = sign_fiscal_note(note, key_pem=self._key, cert_pem=self._cert)
        note = submit_fiscal_document(note, _FakeProvider(_accepted()))
        self.assertTrue(note.is_accepted)
        note = self._attested(note, issued_at=LATE_EVENING_LIMA,
                              cdr_accepted_at=datetime(2026, 12, 4, 10, 0, tzinfo=LIMA))
        self.check(note, ISSUE_DAY + timedelta(days=7))
        message = self.refused(note, ISSUE_DAY + timedelta(days=8))
        self.assertIn('2026-12-08', message)
        self.assertIn(note.document_id, message)


class CreditNoteReasonTest(Fiscal5aNoteBase):
    """H2: only the full-reversal reasons 01, 02 and 06, refused before any number."""

    REFUSED = ('03', '04', '05', '07', '08', '09', '10', '11', '12', '13')

    def create(self, original, reason, key):
        from store.fiscal_note_services import create_fiscal_note
        return create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code=reason,
                                  reason_description='MOTIVO DE PRUEBA', request_key=key)

    def test_every_other_reason_is_refused_and_consumes_no_number(self):
        original = self._accepted_invoice()
        for reason in self.REFUSED:
            with self.subTest(reason=reason):
                with self.assertRaises(FiscalError) as ctx:
                    self.create(original, reason, f'k{reason}')
                message = str(ctx.exception)
                self.assertIn(reason, message)
                self.assertIn('01, 02 y 06', message)
                self.series_nc.refresh_from_db()
                self.assertEqual(self.series_nc.next_number, 1, f'el motivo {reason} gastó un número')
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).exists())

    def test_reason_13_names_the_cash_sale(self):
        original = self._accepted_invoice()
        with self.assertRaises(FiscalError) as ctx:
            self.create(original, '13', 'k13')
        self.assertIn('contado', str(ctx.exception))

    def test_the_full_reversal_reasons_are_accepted(self):
        for reason in ('01', '02', '06'):
            with self.subTest(reason=reason):
                note, created = self.create(self._accepted_invoice(), reason, f'ok{reason}')
                self.assertTrue(created)
                self.assertEqual(note.note_reason_code, reason)

    def test_an_old_row_with_another_reason_is_not_signed(self):
        # Defence in depth: a GENERATED note created before this guard is never signed.
        from store.fiscal_note_services import sign_fiscal_note
        note, _ = self.create(self._accepted_invoice(), '01', 'old')
        FiscalDocument.objects.filter(pk=note.pk).update(note_reason_code='03')
        note.refresh_from_db()
        with self.assertRaises(FiscalError):
            sign_fiscal_note(note, key_pem=self._key, cert_pem=self._cert)
        note.refresh_from_db()
        self.assertEqual(note.status, FiscalDocumentStatus.GENERATED)

    def test_the_debit_note_catalogue_is_unchanged(self):
        from store.fiscal_note_services import create_fiscal_note
        note, created = create_fiscal_note(
            self._accepted_invoice(), note_type=FiscalDocumentType.DEBIT_NOTE, reason_code='02',
            reason_description='AUMENTO EN EL VALOR', request_key='nd',
            taxable_amount=Decimal('50.00'), tax_amount=Decimal('9.00'))
        self.assertTrue(created)


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class CreditNoteReasonApiTest(Fiscal5aNoteBase):
    def post(self, original, body, path='credit-notes'):
        if not hasattr(self, '_emisor'):
            self._emisor, _ = _p2d_member(self.company, 'annul_emisor',
                                          ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue'])
        client = APIClient()
        client.force_authenticate(user=self._emisor)
        with override_settings(FISCAL_CERT_PEM=self._cert.decode(), FISCAL_KEY_PEM=self._key.decode()):
            return client.post(f'/api/admin/fiscal-documents/{original.pk}/{path}/', body, format='json')

    def stuck_note(self, original, key='lost-uuid'):
        """A credit note left GENERATED: the number was spent and signing crashed."""
        from store.fiscal_note_services import create_fiscal_note
        note, _ = create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                                     reason_description='ANULACION', request_key=key)
        self.assertEqual(note.status, FiscalDocumentStatus.GENERATED)
        return note

    def test_the_note_payload_carries_its_key_and_reason(self):
        res = self.post(self._accepted_invoice(),
                        {'reason_code': '06', 'reason_description': 'DEVOLUCION', 'request_key': 'mi-clave'})
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data['request_key'], 'mi-clave')
        self.assertEqual(res.data['note_reason_code'], '06')

    def test_a_lost_key_is_answered_409_with_the_key_and_resuming_signs_it(self):
        original = self._accepted_invoice()
        stuck = self.stuck_note(original)
        res = self.post(original, {'reason_code': '01', 'reason_description': 'ANULACION',
                                   'request_key': 'new-uuid'})
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(res.data['code'], 'credit_note_pending_signature')
        self.assertEqual(res.data['note']['id'], stuck.pk)
        self.assertEqual(res.data['note']['identifier'], stuck.document_id)
        self.assertEqual(res.data['note']['request_key'], 'lost-uuid')
        self.assertEqual(res.data['note']['note_reason_code'], '01')
        self.assertIn(f'Hay una nota de crédito generada sin firmar ({stuck.document_id})', res.data['detail'])
        self.assertIn('Reintenta con su misma clave para firmarla', res.data['detail'])
        stuck.refresh_from_db()
        self.assertEqual(stuck.status, FiscalDocumentStatus.GENERATED, 'no se firma en una petición con otra clave')
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 2)

        again = self.post(original, {'reason_code': res.data['note']['note_reason_code'],
                                     'reason_description': 'ANULACION',
                                     'request_key': res.data['note']['request_key']})
        self.assertEqual(again.status_code, status.HTTP_200_OK)
        self.assertEqual(again.data['id'], stuck.pk)
        self.assertEqual(again.data['status'], FiscalDocumentStatus.SIGNED)
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 2)

    def test_a_signed_live_note_keeps_the_refusal_and_names_it(self):
        original = self._accepted_invoice()
        first = self.post(original, {'reason_code': '01', 'reason_description': 'ANULACION', 'request_key': 'a'})
        self.assertEqual(first.data['status'], FiscalDocumentStatus.SIGNED)
        res = self.post(original, {'reason_code': '01', 'reason_description': 'ANULACION', 'request_key': 'b'})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(res.data['code'], 'credit_note_exists')
        self.assertEqual(res.data['note']['id'], first.data['id'])
        self.assertEqual(res.data['note']['identifier'], first.data['identifier'])

    def test_the_void_refusal_names_the_pending_note(self):
        from store.fiscal_void_services import attest_not_granted
        original = self._accepted_invoice()
        actor, _ = _p2d_member(self.company, 'annul_attestor_api', ['company.view'])
        attest_not_granted(original, actor=actor, reason='NUNCA SE ENTREGÓ AL ADQUIRENTE')
        stuck = self.stuck_note(original)
        res = self.post(original, {'reason': 'NO OTORGADA', 'request_key': 'ra-1'}, path='void')
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(res.data['code'], 'credit_note_pending_signature')
        self.assertEqual(res.data['note']['request_key'], 'lost-uuid')
        self.assertIn(f'Hay una nota de crédito generada sin firmar ({stuck.document_id})', res.data['detail'])
        self.assertFalse(FiscalVoidCommunication.objects.exists())

    def test_the_endpoint_refuses_a_partial_reason_with_400_and_no_number(self):
        original = self._accepted_invoice()
        res = self.post(original, {'reason_code': '13', 'reason_description': 'CUOTAS', 'request_key': 'a'})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('01, 02 y 06', res.data['detail'])
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 1)

    def test_the_endpoint_refuses_a_second_full_credit_note(self):
        original = self._accepted_invoice()
        first = self.post(original, {'reason_code': '01', 'reason_description': 'ANULACION', 'request_key': 'a'})
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        second = self.post(original, {'reason_code': '06', 'reason_description': 'DEVOLUCION', 'request_key': 'b'})
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(first.data['identifier'], second.data['detail'])
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 2)

    def test_a_credit_note_without_a_key_is_refused_with_400_and_no_number(self):
        original = self._accepted_invoice()
        res = self.post(original, {'reason_code': '01', 'reason_description': 'ANULACION'})
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('request_key', res.data['detail'])
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 1)

    def test_replaying_the_key_signs_a_generated_note(self):
        # A note left GENERATED (signing failed after the number) is resumed by its key.
        from store.fiscal_note_services import create_fiscal_note
        original = self._accepted_invoice()
        note, _ = create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                                     reason_description='ANULACION', request_key='resume')
        self.assertEqual(note.status, FiscalDocumentStatus.GENERATED)
        res = self.post(original, {'reason_code': '01', 'reason_description': 'ANULACION', 'request_key': 'resume'})
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['id'], note.pk)
        self.assertEqual(res.data['status'], FiscalDocumentStatus.SIGNED)
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 2)

    def test_the_same_key_for_another_request_answers_409(self):
        original = self._accepted_invoice()
        first = self.post(original, {'reason_code': '01', 'reason_description': 'ANULACION', 'request_key': 'k'})
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        res = self.post(original, {'reason_code': '06', 'reason_description': 'DEVOLUCION', 'request_key': 'k'})
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertIn('k', res.data['detail'])
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 2)


class OneLiveFullCreditNoteTest(Fiscal5aNoteBase):
    """H4: one live full credit note per original."""

    def create(self, original, key, *, reason='01'):
        from store.fiscal_note_services import create_fiscal_note
        return create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code=reason,
                                  reason_description='ANULACION DE LA OPERACION', request_key=key)

    def assert_second_refused(self, original, first):
        with self.assertRaises(FiscalError) as ctx:
            self.create(original, 'second', reason='06')
        self.assertIn(first.document_id, str(ctx.exception))
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 2, 'la segunda nota gastó un número')

    def test_a_second_key_is_refused_in_every_live_state(self):
        for state in (FiscalDocumentStatus.GENERATED, FiscalDocumentStatus.SIGNED,
                      FiscalDocumentStatus.SUBMITTED, FiscalDocumentStatus.SUBMISSION_ERROR,
                      FiscalDocumentStatus.SUBMISSION_UNKNOWN, FiscalDocumentStatus.ACCEPTED,
                      FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION):
            with self.subTest(state=state):
                FiscalSeries.objects.filter(pk=self.series_nc.pk).update(next_number=1)
                FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).delete()
                original = self._accepted_invoice()
                first, _ = self.create(original, 'first')
                FiscalDocument.objects.filter(pk=first.pk).update(status=state)
                self.assert_second_refused(original, first)

    def test_the_same_key_stays_idempotent(self):
        original = self._accepted_invoice()
        first, created = self.create(original, 'same')
        again, created_again = self.create(original, 'same')
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, again.pk)

    def test_a_rejected_note_frees_the_original(self):
        original = self._accepted_invoice()
        first, _ = self.create(original, 'first')
        FiscalDocument.objects.filter(pk=first.pk).update(status=FiscalDocumentStatus.REJECTED)
        second, created = self.create(original, 'second')
        self.assertTrue(created)
        self.assertNotEqual(first.pk, second.pk)

    def _void_including(self, note, void_status):
        void = FiscalVoidCommunication.objects.create(
            company=self.company, environment=note.environment, identifier='RA-20261201-1', correlativo=1,
            reference_date=ISSUE_DAY, issue_date=ISSUE_DAY, status=void_status)
        FiscalVoidCommunicationDocument.objects.create(
            void_communication=void, document=note, line_id=1, void_reason='NO OTORGADA')
        return void

    def test_a_note_voided_by_an_accepted_ra_frees_the_original(self):
        original = self._accepted_invoice()
        first, _ = self.create(original, 'first')
        FiscalDocument.objects.filter(pk=first.pk).update(status=FiscalDocumentStatus.ACCEPTED)
        self._void_including(first, FiscalVoidStatus.ACCEPTED)
        second, created = self.create(original, 'second')
        self.assertTrue(created)

    def test_a_note_in_a_void_still_in_flight_still_counts(self):
        original = self._accepted_invoice()
        first, _ = self.create(original, 'first')
        FiscalDocument.objects.filter(pk=first.pk).update(status=FiscalDocumentStatus.ACCEPTED)
        self._void_including(first, FiscalVoidStatus.SUBMITTED)
        self.assert_second_refused(original, first)

    def test_a_debit_note_neither_blocks_nor_is_blocked(self):
        from store.fiscal_note_services import create_fiscal_note
        original = self._accepted_invoice()
        create_fiscal_note(original, note_type=FiscalDocumentType.DEBIT_NOTE, reason_code='02',
                           reason_description='AUMENTO', request_key='nd1',
                           taxable_amount=Decimal('10.00'), tax_amount=Decimal('1.80'))
        note, created = self.create(original, 'nc')
        self.assertTrue(created)
        _nd, created = create_fiscal_note(original, note_type=FiscalDocumentType.DEBIT_NOTE, reason_code='02',
                                          reason_description='AUMENTO', request_key='nd2',
                                          taxable_amount=Decimal('10.00'), tax_amount=Decimal('1.80'))
        self.assertTrue(created)


class ConcurrentFullCreditNoteTest(TransactionTestCase):
    """H4 under concurrency: two different keys at once give ONE note and ONE number."""

    setUp = Fiscal5aNoteBase.setUp
    _paid_invoice_order = Fiscal5aNoteBase._paid_invoice_order
    _accepted_invoice = Fiscal5aNoteBase._accepted_invoice

    def test_two_concurrent_keys_produce_one_note(self):
        import threading

        if connection.vendor == 'sqlite':
            self.skipTest('Row locks are what this is about: PostgreSQL only.')
        from store.fiscal_note_services import create_fiscal_note

        cache.clear()
        original = self._accepted_invoice()
        barrier = threading.Barrier(2)
        created, refused, other = [], [], []

        def worker(key):
            try:
                barrier.wait()
                note, was_created = create_fiscal_note(
                    FiscalDocument.objects.get(pk=original.pk), note_type=FiscalDocumentType.CREDIT_NOTE,
                    reason_code='01', reason_description='ANULACION', request_key=key)
                created.append((note.pk, was_created))
            except FiscalError as exc:
                refused.append(exc)
            except Exception as exc:  # noqa: BLE001 — surfaced by the assertion below
                other.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=(key,)) for key in ('a', 'b')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive(), 'un hilo no terminó')

        self.assertEqual(other, [])
        self.assertEqual(len(created), 1, created)
        self.assertEqual(len(refused), 1, refused)
        self.assertEqual(FiscalDocument.objects.filter(
            original_document=original, document_type=FiscalDocumentType.CREDIT_NOTE).count(), 1)
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 2, 'sólo se reservó un número')


class CreditNoteRequestKeyTest(Fiscal5aNoteBase):
    """Review of #502, finding 1: a credit note needs a key, and a dead GENERATED row never blocks."""

    def create(self, original, key, *, reason='01'):
        from store.fiscal_note_services import create_fiscal_note
        return create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code=reason,
                                  reason_description='ANULACION DE LA OPERACION', request_key=key)

    def test_the_service_refuses_a_credit_note_without_a_key(self):
        original = self._accepted_invoice()
        with self.assertRaises(FiscalError) as ctx:
            self.create(original, '')
        self.assertIn('request_key', str(ctx.exception))
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 1)

    def test_a_debit_note_still_works_without_a_key(self):
        from store.fiscal_note_services import create_fiscal_note
        _nd, created = create_fiscal_note(self._accepted_invoice(), note_type=FiscalDocumentType.DEBIT_NOTE,
                                          reason_code='02', reason_description='AUMENTO',
                                          taxable_amount=Decimal('10.00'), tax_amount=Decimal('1.80'))
        self.assertTrue(created)

    def test_a_legacy_generated_note_with_another_reason_does_not_block(self):
        original = self._accepted_invoice()
        old, _ = self.create(original, 'old')
        FiscalDocument.objects.filter(pk=old.pk).update(note_reason_code='03')
        new, created = self.create(original, 'new')
        self.assertTrue(created)
        self.assertNotEqual(new.pk, old.pk)

    def test_a_signed_legacy_note_with_another_reason_still_blocks(self):
        original = self._accepted_invoice()
        old, _ = self.create(original, 'old')
        FiscalDocument.objects.filter(pk=old.pk).update(
            note_reason_code='03', status=FiscalDocumentStatus.SIGNED)
        with self.assertRaises(FiscalError):
            self.create(original, 'new')

    def _keyless(self, note, *, minutes):
        from django.utils import timezone
        FiscalDocument.objects.filter(pk=note.pk).update(
            note_request_key='', created_at=timezone.now() - timedelta(minutes=minutes))

    def test_a_keyless_generated_note_older_than_30_minutes_does_not_block(self):
        original = self._accepted_invoice()
        old, _ = self.create(original, 'old')
        self._keyless(old, minutes=31)
        _new, created = self.create(original, 'new')
        self.assertTrue(created)

    def test_a_keyless_generated_note_younger_than_30_minutes_still_blocks(self):
        original = self._accepted_invoice()
        old, _ = self.create(original, 'old')
        self._keyless(old, minutes=5)
        with self.assertRaises(FiscalError):
            self.create(original, 'new')

    def test_a_dead_generated_note_is_not_signed_once_another_note_lives(self):
        from store.fiscal_note_services import sign_fiscal_note
        original = self._accepted_invoice()
        old, _ = self.create(original, 'old')
        self._keyless(old, minutes=31)
        self.create(original, 'new')
        old.refresh_from_db()
        with self.assertRaises(FiscalError):
            sign_fiscal_note(old, key_pem=self._key, cert_pem=self._cert)


class NoteIdempotencyConflictTest(Fiscal5aNoteBase):
    """Review of #502, finding 2: a key answers only for the SAME request."""

    def credit(self, original, key, reason='01'):
        from store.fiscal_note_services import create_fiscal_note
        return create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code=reason,
                                  reason_description='ANULACION', request_key=key)

    def debit(self, original, key, amount='10.00', reason='02'):
        from store.fiscal_note_services import create_fiscal_note
        taxable = Decimal(amount)
        return create_fiscal_note(original, note_type=FiscalDocumentType.DEBIT_NOTE, reason_code=reason,
                                  reason_description='AUMENTO', request_key=key,
                                  taxable_amount=taxable, tax_amount=(taxable * Decimal('0.18')).quantize(
                                      Decimal('0.01')))

    def assert_conflict(self, call):
        from store.fiscal_note_services import FiscalNoteConflict
        before = (FiscalSeries.objects.get(pk=self.series_nc.pk).next_number,
                  FiscalSeries.objects.get(pk=self.series_nd.pk).next_number)
        with self.assertRaises(FiscalNoteConflict):
            call()
        after = (FiscalSeries.objects.get(pk=self.series_nc.pk).next_number,
                 FiscalSeries.objects.get(pk=self.series_nd.pk).next_number)
        self.assertEqual(before, after, 'un conflicto no gasta números')

    def test_the_same_key_with_another_reason_conflicts(self):
        original = self._accepted_invoice()
        self.credit(original, 'k', '01')
        self.assert_conflict(lambda: self.credit(original, 'k', '06'))

    def test_the_same_key_with_another_debit_amount_conflicts(self):
        original = self._accepted_invoice()
        self.debit(original, 'k', '10.00')
        self.assert_conflict(lambda: self.debit(original, 'k', '20.00'))

    def test_the_same_key_with_another_debit_reason_conflicts(self):
        original = self._accepted_invoice()
        self.debit(original, 'k', reason='02')
        self.assert_conflict(lambda: self.debit(original, 'k', reason='01'))

    def test_a_debit_key_sent_for_a_credit_note_conflicts(self):
        original = self._accepted_invoice()
        self.debit(original, 'k')
        self.assert_conflict(lambda: self.credit(original, 'k'))

    def test_a_credit_key_sent_for_a_debit_note_conflicts(self):
        original = self._accepted_invoice()
        self.credit(original, 'k')
        self.assert_conflict(lambda: self.debit(original, 'k'))

    def test_the_same_request_is_still_idempotent(self):
        original = self._accepted_invoice()
        first, _ = self.debit(original, 'k', '10.00')
        again, created = self.debit(original, 'k', '10.00')
        self.assertFalse(created)
        self.assertEqual(first.pk, again.pk)


class CreditNoteAgainstVoidTest(_VoidScenario):
    """Review of #502, finding 3: a live credit note and a live void exclude each other."""

    def test_a_void_is_refused_while_a_credit_note_is_in_flight(self):
        from store.fiscal_note_services import create_fiscal_note
        from store.fiscal_void_services import check_void_eligible
        doc = self._invoice(issued_at=datetime.now(tz=LIMA), cdr_accepted_at=datetime.now(tz=LIMA))
        note, _ = create_fiscal_note(doc, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                                     reason_description='ANULACION', request_key='nc')
        with self.assertRaises(FiscalError) as ctx:
            check_void_eligible(doc)
        self.assertIn(note.document_id, str(ctx.exception))


class ConcurrentCreditNoteAndVoidTest(TransactionTestCase):
    """A credit note and a void on the same invoice at once: exactly one of them is born."""

    setUp = Fiscal5aNoteBase.setUp
    _paid_invoice_order = Fiscal5aNoteBase._paid_invoice_order
    _accepted_invoice = Fiscal5aNoteBase._accepted_invoice
    _actor = _VoidScenario._actor

    def test_one_of_the_two_wins(self):
        import threading

        if connection.vendor == 'sqlite':
            self.skipTest('Row locks are what this is about: PostgreSQL only.')
        from store.fiscal_note_services import create_fiscal_note
        from store.fiscal_void_services import attest_not_granted, create_void_communication

        cache.clear()
        original = self._accepted_invoice()
        attest_not_granted(FiscalDocument.objects.get(pk=original.pk), actor=self._actor(),
                           reason='NUNCA SE ENTREGÓ AL ADQUIRENTE')
        barrier = threading.Barrier(2)
        done, refused, other = [], [], []

        def note():
            create_fiscal_note(FiscalDocument.objects.get(pk=original.pk), note_type=FiscalDocumentType.CREDIT_NOTE,
                               reason_code='01', reason_description='ANULACION', request_key='nc')

        def void():
            create_void_communication(self.company, targets=[(FiscalDocument.objects.get(pk=original.pk),
                                                              'NO OTORGADA')], request_key='ra')

        def worker(act, name):
            try:
                barrier.wait()
                act()
                done.append(name)
            except FiscalError as exc:
                refused.append((name, exc))
            except Exception as exc:  # noqa: BLE001 — surfaced by the assertion below
                other.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=(note, 'nc')),
                   threading.Thread(target=worker, args=(void, 'ra'))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive(), 'un hilo no terminó')

        self.assertEqual(other, [])
        self.assertEqual(len(done), 1, (done, refused))
        self.assertEqual(len(refused), 1, (done, refused))
        notes = FiscalDocument.objects.filter(original_document=original,
                                              document_type=FiscalDocumentType.CREDIT_NOTE).count()
        voids = FiscalVoidCommunicationDocument.objects.filter(document=original).count()
        self.assertEqual(notes + voids, 1, (notes, voids))
