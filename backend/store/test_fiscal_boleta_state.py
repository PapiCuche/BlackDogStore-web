"""
FISCAL-BOLETA-STATE — the panel says whether a boleta already reached SUNAT through its Resumen Diario.

A boleta stays `signed` for ever (ADR-26): SUNAT learns of it through the daily summary that carries it, sent every
night at 23:30 Lima by `fiscal_daily_summary_auto`. The panel showed «Firmado» and the owner read «pendiente». The
document payload now carries the linked summary and one sentence that never promises what that scheduled run will
not do (past the 7-day deadline, a date held by a rejected summary, BETA...).

Pinned here: the payload for no summary, accepted, submitted, rejected, past the deadline, BETA, a blocked date, an
unsigned boleta, a boleta's note, and a factura (unchanged). Reading it writes nothing and never talks to SUNAT.
"""
from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest import mock

from django.utils import timezone

import store.test_fiscal_daily_summary_command as manual
from store.models import (
    FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument, FiscalDocumentStatus, FiscalDocumentType,
    FiscalEnvironment, FiscalSeries, FiscalSummaryStatus, Order,
)

PROD = FiscalEnvironment.PRODUCTION


class _State(manual._Base):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self._rc = 0

    def ago(self, days):
        return self.today - timedelta(days=days)

    def at(self, hour, minute=0):
        return timezone.make_aware(datetime.combine(self.today, time(hour, minute)))

    def summary(self, documents, status, *, superseded=False, condition='1', day=None, **fields):
        self._rc += 1
        day = day or timezone.localdate(documents[0].issued_at)
        summary = FiscalDailySummary.objects.create(
            company=self.company, identifier=f'RC-{self.today:%Y%m%d}-{self._rc}', correlativo=self._rc,
            reference_date=day, issue_date=self.today, environment=documents[0].environment, status=status,
            **fields)
        for line, document in enumerate(documents, start=1):
            FiscalDailySummaryDocument.objects.create(
                summary=summary, document=document, line_id=line, condition_code=condition, superseded=superseded)
        return summary

    def payload(self, document, *, now=None):
        from store.fiscal_views import document_payload

        with mock.patch('store.fiscal_boleta_state._lima_now', return_value=now or self.at(12)):
            return document_payload(FiscalDocument.objects.get(pk=document.pk))


class BoletaWithoutSummaryTest(_State):
    def test_signed_today_says_it_goes_in_tonights_summary(self):
        boleta = self.boleta(day=self.today, environment=PROD)
        payload = self.payload(boleta)

        self.assertIsNone(payload['daily_summary'])
        self.assertEqual(payload['sunat_state'], 'pending_summary')
        self.assertEqual(payload['sunat_state_tone'], 'info')
        self.assertEqual(payload['sunat_state_label'],
                         'Firmada. Se informa a SUNAT en el Resumen Diario automático de esta noche (23:30).')
        # The document's own status is untouched: nothing is written by reading.
        self.assertEqual(payload['status'], 'signed')
        self.assertEqual(payload['status_label'], 'Firmado')
        self.assertFalse(payload['can_submit'])
        self.assertFalse(FiscalDailySummary.objects.exists())
        boleta.refresh_from_db()
        self.assertEqual(boleta.status, FiscalDocumentStatus.SIGNED)

    def test_after_the_run_it_says_tomorrow(self):
        boleta = self.boleta(day=self.today, environment=PROD)
        payload = self.payload(boleta, now=self.at(23, 45))
        self.assertEqual(payload['sunat_state_label'],
                         'Firmada. Se informa a SUNAT en el Resumen Diario automático de mañana (23:30).')

    def test_the_last_day_of_the_deadline_is_still_tonight(self):
        boleta = self.boleta(day=self.ago(7), environment=PROD)
        self.assertEqual(self.payload(boleta)['sunat_state'], 'pending_summary')

    def test_past_the_deadline_it_needs_attention_and_promises_nothing(self):
        late = self.boleta(day=self.ago(8), environment=PROD)
        payload = self.payload(late)
        self.assertEqual(payload['sunat_state'], 'summary_overdue')
        self.assertEqual(payload['sunat_state_tone'], 'warn')
        self.assertIn('plazo de 7 días', payload['sunat_state_label'])
        self.assertIn('necesita revisión', payload['sunat_state_label'])
        self.assertNotIn('esta noche', payload['sunat_state_label'])

    def test_the_last_day_after_the_run_is_already_past_the_deadline(self):
        boleta = self.boleta(day=self.ago(7), environment=PROD)
        self.assertEqual(self.payload(boleta, now=self.at(23, 40))['sunat_state'], 'summary_overdue')

    def test_beta_is_not_promised_to_the_scheduled_run(self):
        boleta = self.boleta(day=self.today, environment=FiscalEnvironment.BETA)
        payload = self.payload(boleta)
        self.assertEqual(payload['sunat_state'], 'pending_summary_beta')
        self.assertEqual(payload['sunat_state_tone'], 'info')
        self.assertIn('BETA', payload['sunat_state_label'])
        self.assertNotIn('esta noche', payload['sunat_state_label'])

    def test_a_date_held_by_a_rejected_summary_needs_review(self):
        rejected = self.boleta(day=self.ago(1), environment=PROD)
        self.summary([rejected], FiscalSummaryStatus.REJECTED, superseded=True)
        fresh = self.boleta(day=self.ago(1), environment=PROD)
        payload = self.payload(fresh)
        self.assertEqual(payload['sunat_state'], 'summary_date_blocked')
        self.assertEqual(payload['sunat_state_tone'], 'warn')
        self.assertIn('necesita revisión', payload['sunat_state_label'])

    def test_a_date_held_by_an_uncertain_summary_needs_review(self):
        uncertain = self.boleta(day=self.ago(1), environment=PROD)
        self.summary([uncertain], FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        fresh = self.boleta(day=self.ago(1), environment=PROD)
        self.assertEqual(self.payload(fresh)['sunat_state'], 'summary_date_blocked')


class BoletaInASummaryTest(_State):
    def test_accepted_summary_says_informed(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        summary = self.summary([boleta], FiscalSummaryStatus.ACCEPTED)
        payload = self.payload(boleta)

        self.assertEqual(payload['daily_summary'], {
            'identifier': summary.identifier, 'status': 'accepted', 'status_label': 'Aceptado por SUNAT',
            'reference_date': self.ago(1).isoformat(),
        })
        self.assertEqual(payload['sunat_state'], 'reported_by_summary')
        self.assertEqual(payload['sunat_state_tone'], 'ok')
        self.assertEqual(payload['sunat_state_label'], f'Informada a SUNAT (resumen {summary.identifier} aceptado)')
        # By design the boleta itself stays signed: the summary's CDR is what informs it.
        self.assertEqual(payload['status'], 'signed')

    def test_accepted_with_observations(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        summary = self.summary([boleta], FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION)
        payload = self.payload(boleta)
        self.assertEqual(payload['sunat_state_tone'], 'ok')
        self.assertEqual(payload['sunat_state_label'],
                         f'Informada a SUNAT (resumen {summary.identifier} aceptado con observaciones)')

    def test_submitted_summary_is_waiting(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        summary = self.summary([boleta], FiscalSummaryStatus.SUBMITTED, ticket='T-1')
        payload = self.payload(boleta)
        self.assertEqual(payload['daily_summary']['status'], 'submitted')
        self.assertEqual(payload['sunat_state'], 'summary_sent')
        self.assertEqual(payload['sunat_state_tone'], 'info')
        self.assertEqual(payload['sunat_state_label'],
                         f'En resumen {summary.identifier} enviado, esperando respuesta de SUNAT')

    def test_rejected_summary_needs_review(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        summary = self.summary([boleta], FiscalSummaryStatus.REJECTED, superseded=True)
        payload = self.payload(boleta)
        self.assertEqual(payload['daily_summary']['identifier'], summary.identifier)
        self.assertEqual(payload['daily_summary']['status'], 'rejected')
        self.assertEqual(payload['sunat_state'], 'pending_summary_after_rejection')
        self.assertEqual(payload['sunat_state_tone'], 'warn')
        self.assertEqual(payload['sunat_state_label'],
                         f'Resumen {summary.identifier} rechazado — necesita revisión')

    def test_the_latest_summary_wins_after_a_rejection(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        self.summary([boleta], FiscalSummaryStatus.REJECTED, superseded=True)
        second = self.summary([boleta], FiscalSummaryStatus.ACCEPTED)
        payload = self.payload(boleta)
        self.assertEqual(payload['daily_summary']['identifier'], second.identifier)
        self.assertEqual(payload['sunat_state'], 'reported_by_summary')

    def test_uncertain_summary_needs_review(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        self.summary([boleta], FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        payload = self.payload(boleta)
        self.assertEqual(payload['sunat_state'], 'summary_uncertain')
        self.assertEqual(payload['sunat_state_tone'], 'warn')
        self.assertIn('no se reenvía', payload['sunat_state_label'])

    def test_signed_summary_not_yet_sent_goes_tonight(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        summary = self.summary([boleta], FiscalSummaryStatus.SIGNED)
        payload = self.payload(boleta)
        self.assertEqual(payload['sunat_state'], 'in_summary_not_sent')
        self.assertEqual(payload['sunat_state_tone'], 'info')
        self.assertEqual(payload['sunat_state_label'],
                         f'En resumen {summary.identifier}, todavía sin enviar: se envía en el proceso automático '
                         f'de esta noche (23:30).')

    def test_an_interrupted_send_is_uncertain(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        self.summary([boleta], FiscalSummaryStatus.SIGNED, submitting_since=timezone.now() - timedelta(hours=3))
        payload = self.payload(boleta)
        self.assertEqual(payload['sunat_state'], 'summary_uncertain')
        self.assertEqual(payload['sunat_state_tone'], 'warn')


class UnsignedBoletaTest(_State):
    def test_a_paid_sale_is_signed_by_the_scheduled_run(self):
        boleta = self.boleta(day=self.today, environment=PROD, status=FiscalDocumentStatus.GENERATED)
        payload = self.payload(boleta)
        self.assertEqual(payload['sunat_state'], 'generated_unsigned')
        self.assertEqual(payload['sunat_state_tone'], 'info')
        self.assertIn('la firma', payload['sunat_state_label'])
        self.assertIn('esta noche (23:30)', payload['sunat_state_label'])

    def test_a_cancelled_sale_is_not(self):
        boleta = self.boleta(day=self.today, environment=PROD, status=FiscalDocumentStatus.GENERATED)
        Order.objects.filter(pk=boleta.order_id).update(status=Order.Status.CANCELLED)
        payload = self.payload(boleta)
        self.assertEqual(payload['sunat_state'], 'generated_unsigned')
        self.assertEqual(payload['sunat_state_tone'], 'warn')
        self.assertIn('necesita revisión', payload['sunat_state_label'])


class BoletaNoteTest(_State):
    def note(self, original):
        series = FiscalSeries.objects.create(
            company=self.company, document_type=FiscalDocumentType.CREDIT_NOTE, series='BC01')
        return FiscalDocument.objects.create(
            order=original.order, company=self.company, series_ref=series,
            document_type=FiscalDocumentType.CREDIT_NOTE, series='BC01', number=1, issued_at=timezone.now(),
            environment=original.environment, issuer_tax_id=manual.RUC, issuer_legal_name='EMPRESA FDS SAC',
            customer_doc_type='1', customer_doc_number=manual.CUSTOMER_DNI, customer_legal_name='CLIENTE',
            currency='PEN', taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'), total=Decimal('118.00'),
            tax_rate=Decimal('0.18'), status=FiscalDocumentStatus.SIGNED, signed_xml='<CreditNote/>',
            original_document=original, note_reason_code='01', note_reason_description='Anulación')

    def test_a_note_waits_for_its_boleta(self):
        boleta = self.boleta(day=self.today, environment=PROD)
        payload = self.payload(self.note(boleta))
        self.assertEqual(payload['sunat_state'], 'pending_original')
        self.assertEqual(payload['sunat_state_tone'], 'info')
        self.assertIn('su boleta', payload['sunat_state_label'])

    def test_a_note_of_an_informed_boleta_goes_tonight(self):
        boleta = self.boleta(day=self.ago(1), environment=PROD)
        self.summary([boleta], FiscalSummaryStatus.ACCEPTED)
        payload = self.payload(self.note(boleta))
        self.assertEqual(payload['sunat_state'], 'pending_summary')
        self.assertIn('esta noche (23:30)', payload['sunat_state_label'])


class FacturaUnaffectedTest(_State):
    def test_a_factura_carries_no_summary_state(self):
        series = FiscalSeries.objects.create(
            company=self.company, document_type=FiscalDocumentType.INVOICE, series='F001')
        order = Order.objects.create(
            company=self.company, customer_name='CLIENTE SAC', document_type='', document_number='',
            receipt_type=Order.ReceiptType.FACTURA, total=Decimal('118.00'), discount_amount=Decimal('0.00'),
            subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'),
            tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN', status=Order.Status.PAID,
            paid=True, paid_at=timezone.now(), fulfillment_branch=self.company.default_inventory_branch)
        factura = FiscalDocument.objects.create(
            order=order, company=self.company, series_ref=series,
            document_type=FiscalDocumentType.INVOICE, series='F001', number=1, issued_at=timezone.now(),
            environment=PROD, issuer_tax_id=manual.RUC, issuer_legal_name='EMPRESA FDS SAC',
            customer_doc_type='6', customer_doc_number='20100066603', customer_legal_name='CLIENTE SAC',
            currency='PEN', taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'), total=Decimal('118.00'),
            tax_rate=Decimal('0.18'), status=FiscalDocumentStatus.SIGNED, signed_xml='<Invoice/>')
        payload = self.payload(factura)
        self.assertIsNone(payload['daily_summary'])
        self.assertIsNone(payload['sunat_state'])
        self.assertIsNone(payload['sunat_state_label'])
        self.assertIsNone(payload['sunat_state_tone'])
        self.assertTrue(payload['can_submit'])  # sent on its own, as before
        self.assertEqual(payload['status_label'], 'Firmado')


class ApiCarriesTheStateTest(_State):
    def test_the_order_endpoint_returns_it(self):
        from rest_framework.test import APIClient

        boleta = self.boleta(day=self.ago(1), environment=PROD)
        summary = self.summary([boleta], FiscalSummaryStatus.ACCEPTED)
        client = APIClient()
        client.force_authenticate(user=self.viewer)
        response = client.get(f'/api/admin/orders/{boleta.order_id}/fiscal-document/')
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        self.assertEqual(response.data['daily_summary']['identifier'], summary.identifier)
        self.assertEqual(response.data['sunat_state'], 'reported_by_summary')
