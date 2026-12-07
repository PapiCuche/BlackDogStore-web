"""
OPS-STATUS: what needs a person, in one read-only pass.

    python manage.py ops_status

One line per thing looked at: `OK`, `NOTA` (worth knowing, an ordinary day) or
`ATENCIÓN`. Exit status 1 only when a line says ATENCIÓN: a scheduler can run it
and send those.

It reads counts. It writes nothing, and no line carries a customer, a phone, an
order number or a token: its output goes to a log and to whoever is on call.

What it cannot see — whether the containers are up, whether the site answers,
whether last night's backup exists — is `deploy/healthcheck.sh`, which runs on
the host and calls this.
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.models import CharField, Exists, F, OuterRef, Q, Subquery
from django.db.models.functions import Cast, Coalesce
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from store.integrations import health as integration_health
from store.integrations import payments as payment_adapters
from store.integrations.providers.payments import attempts_of_another_origin
from store.integrations import registry
from store.models import (
    Company, ConversionDelivery, FinanceReminderPolicy, NotificationDelivery, Obligation, Order, OrderRiskAssessment,
    PaymentTransaction, RecurringObligationRule, SalesChannel,
)

#: How far back a failure is still news.
RECENT = timedelta(hours=24)
#: A buyer finishes a card form in minutes. A payment still waiting after this
#: long is one whose notification may never have arrived.
PAYMENT_WAIT = timedelta(minutes=45)
#: The sender runs every minute. A message due this long ago means it does not.
WHATSAPP_WAIT = timedelta(minutes=15)
#: This many final failures with not one message delivered is not one customer's
#: number: it is the token, the sender or the templates.
SYSTEMIC_FAILURES = 3
#: FIN-REMIND-01. `run_finance_schedule` runs every 15 minutes; a company with payments to watch whose pass is older
#: than this means the cron line is missing or broken.
FINANCE_PASS_WAIT = timedelta(hours=1)
#: The conversion sender runs every five minutes; the longest wait between two
#: attempts is scheduled, and is not this.
CONVERSION_WAIT = timedelta(minutes=30)
#: FISCAL-MAIL-COPY. `send_fiscal_copies` runs every five minutes once its crontab line is installed (requires GO);
#: an automatic copy pending or failed for longer than this means it does not run, or the mail server refuses.
FISCAL_COPY_WAIT = timedelta(minutes=30)
#: FISCAL-SUMMARY-AUTO. The Resumen Diario runs at 23:30 Lima once its crontab line is installed (requires GO): a
#: production boleta issued just after one run is informed by the next, so more than a day and an hour without an
#: accepted summary means the run did not happen, or SUNAT did not accept it.
DAILY_SUMMARY_WAIT = timedelta(hours=25)
#: OPS-SUMMARY-REJECT. A production summary at SUNAT (SUBMITTED, with its ticket) is asked about right after it is
#: sent (`--poll 6 --interval 10`: about a minute) and then only by the next 23:30 pass, which polls every SUBMITTED
#: summary first. Nothing else polls on a timer. So the same day and an hour as above: past it, at least one nightly
#: poll should have found the verdict, and it did not (still 98, a fault, or the pass did not run).
SUMMARY_TICKET_WAIT = DAILY_SUMMARY_WAIT


def _provider_label(provider_id: str) -> str:
    provider = registry.get(provider_id)
    return provider.label if provider is not None else provider_id


def pending_migrations() -> list:
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [f'{migration.app_label}.{migration.name}' for migration, _backwards in plan]


def _plural(count: int, one: str, many: str) -> str:
    return f'{count} {one if count == 1 else many}'


class Command(BaseCommand):
    help = ('Lo que necesita atención: migraciones, pagos, avisos de WhatsApp, conversiones, revisión de pedidos '
            'e integraciones. Sólo lee.')

    def handle(self, *args, **options):
        now = timezone.now()
        problems = 0

        def report(area: str, findings: list, all_right: str, notes=()):
            nonlocal problems
            for note in notes:
                self.stdout.write(f'NOTA  {area}: {note}')
            if not findings:
                if not notes:
                    self.stdout.write(f'OK    {area}: {all_right}')
                return
            problems += len(findings)
            for finding in findings:
                self.stdout.write(f'ATENCIÓN {area}: {finding}')

        unapplied = pending_migrations()
        report('migraciones', [
            f'{len(unapplied)} sin aplicar ({", ".join(unapplied[:3])}{"…" if len(unapplied) > 3 else ""}). '
            'Aplícalas con `migrate` antes de seguir.'
        ] if unapplied else [], 'todas aplicadas')

        payments = []
        tampered = PaymentTransaction.objects.filter(
            status=PaymentTransaction.Status.INTEGRITY_FAILED, created_at__gte=now - RECENT,
        ).count()
        if tampered:
            payments.append(
                f'{_plural(tampered, "notificación", "notificaciones")} de pago no '
                f'{"coincidía" if tampered == 1 else "coincidían"} con lo que la tienda abrió, en las últimas 24 h. '
                'Revisa el registro de auditoría.'
            )
        # Money the gateway took for an order that was already paid: somebody
        # has to give it back. And an answer of the gateway nobody could decide
        # (two debits, a refund, a partial amount): money may be involved.
        duplicates = PaymentTransaction.objects.filter(
            status=PaymentTransaction.Status.DUPLICATE, confirmed_at__gte=now - RECENT,
        ).count()
        if duplicates:
            payments.append(
                f'{_plural(duplicates, "cobro duplicado", "cobros duplicados")} en las últimas 24 h: la pasarela '
                'cobró otra vez un pedido que ya estaba pagado. Devuélvelo desde el panel de la pasarela; el '
                'registro de auditoría dice cuál (`payment_duplicate`).'
            )
        waiting_recent = PaymentTransaction.objects.filter(
            status=PaymentTransaction.Status.PENDING, created_at__gte=now - RECENT)
        undecided = waiting_recent.filter(failure_reason__startswith='undecided: ').count()
        if undecided:
            payments.append(
                f'{_plural(undecided, "pago", "pagos")} con una respuesta de la pasarela que no se pudo decidir '
                '(dos cobros, un reembolso o un importe parcial bajo la misma referencia), en las últimas 24 h. '
                'Revísalo en el panel de la pasarela; el registro de auditoría dice cuál (`payment_undecided`).'
            )
        unreadable = waiting_recent.filter(failure_reason__startswith='unreadable: ').count()
        if unreadable:
            payments.append(
                f'{_plural(unreadable, "pago", "pagos")} con una respuesta de la pasarela que no se pudo leer '
                '(habla de otra tienda o de otra referencia, o no tiene la forma esperada), en las últimas 24 h. '
                'Revísalo en el panel de la pasarela; el registro de auditoría dice cuál (`payment_undecided`).'
            )
        # Opened with another shop or in the other environment, and still open:
        # what charges now is never asked about them. Somebody has to look.
        foreign = attempts_of_another_origin(now - RECENT).count()
        if foreign:
            payments.append(
                f'{_plural(foreign, "pago abierto", "pagos abiertos")} con otra tienda o en otro entorno que los '
                'de la pasarela que cobra ahora, en las últimas 24 h: no se consultan. Revísalos en el panel de '
                'la pasarela con la que se abrieron (la auditoría los lista en `payments_interrupted`).'
            )
        # A payment still waiting is NOT an alarm. Every checkout opens one, and a
        # buyer who closes the card form leaves it waiting for ever; from here
        # that cannot be told apart from a notification that never arrived. It
        # is said, for the day a customer claims to have paid, with what asks
        # the gateway (PAY-RECONCILE; only «Mi Cuenta Web» can be asked).
        payment_notes = []
        waiting = PaymentTransaction.objects.filter(
            status=PaymentTransaction.Status.PENDING,
            created_at__lt=now - PAYMENT_WAIT, created_at__gte=now - RECENT,
        ).count()
        if waiting:
            payment_notes.append(
                f'{_plural(waiting, "pago", "pagos")} sin respuesta de la pasarela en las últimas 24 h. '
                'Lo habitual es un comprador que no terminó; si alguien dice que pagó, con «Mi Cuenta Web» '
                'pregúntaselo a la pasarela (`python manage.py reconcile_payments --reference <referencia>`) y, con el otro '
                'producto, compruébalo en su panel.'
            )
        if getattr(settings, 'PAYMENTS_PUBLIC_TEST', False) and not settings.DEBUG:
            # The switch for installations where a simulated gateway is the
            # point, left on where nobody is developing: anybody pays with the
            # public test cards and the order is «paid».
            payments.append(
                'los pagos de TEST están abiertos a cualquier comprador (PAYMENTS_PUBLIC_TEST está encendido en '
                'este servidor): con claves de TEST, cualquiera paga con tarjetas de prueba y el pedido queda '
                'pagado. En una tienda publicada tiene que estar apagado: quítalo de las variables del servidor.'
            )
        if payment_adapters.paused():
            payment_notes.append(
                'los pagos nuevos están en pausa: la tienda no abre ninguno hasta que un MASTER los reanude en '
                'Configuración › Integraciones. Los ya abiertos se siguen confirmando.'
            )
        report('pagos', payments, 'sin notificaciones rechazadas ni pagos esperando', payment_notes)

        whatsapp, whatsapp_notes = [], []
        deliveries = NotificationDelivery.objects.filter(channel=NotificationDelivery.Channel.WHATSAPP)
        recent = deliveries.filter(created_at__gte=now - RECENT)
        failed = recent.filter(
            status=NotificationDelivery.Status.FAILED, next_attempt_at__isnull=True,
        ).count()
        got_through = recent.filter(status__in=NotificationDelivery.DONE_STATUSES).count()
        if failed >= SYSTEMIC_FAILURES and got_through == 0:
            # Not one customer's number: nothing is getting through.
            whatsapp.append(
                f'{_plural(failed, "mensaje", "mensajes")} sin entregar en las últimas 24 h y ninguno '
                'entregado. Revisa el token, el número y las plantillas en Administración › Mensajería.'
            )
        elif failed:
            whatsapp_notes.append(
                f'{_plural(failed, "mensaje", "mensajes")} no se pudo entregar en las últimas 24 h '
                'y no se reintentará solo. El motivo está en cada orden.'
            )
        # A message nobody has tried to send has no next attempt scheduled: the
        # sender finds it by its age. One that failed and can be retried has one.
        overdue = deliveries.filter(
            Q(status=NotificationDelivery.Status.PENDING, created_at__lt=now - WHATSAPP_WAIT)
            | Q(status=NotificationDelivery.Status.FAILED, next_attempt_at__lt=now - WHATSAPP_WAIT)
        ).count()
        if overdue:
            whatsapp.append(
                f'{_plural(overdue, "mensaje", "mensajes")} sin enviar desde hace más de '
                f'{int(WHATSAPP_WAIT.total_seconds() // 60)} minutos. '
                '¿Se está ejecutando `send_pending_notifications` cada minuto?'
            )
        report('WhatsApp', whatsapp, 'sin mensajes fallidos ni atrasados', whatsapp_notes)

        # FIN-REMIND-01. Only companies that have something to remind of: a fixed payment or an open payable.
        finance = []
        stale = failing = 0
        for company in Company.objects.filter(is_active=True):
            has_work = (RecurringObligationRule.objects.filter(company=company, ended_at__isnull=True).exists()
                        or Obligation.objects.filter(company=company, direction='payable',
                                                     lifecycle=Obligation.LIFECYCLE_OPEN).exists())
            if not has_work:
                continue
            policy = FinanceReminderPolicy.objects.filter(company=company).first()
            if policy is not None and not policy.enabled:
                continue
            if policy is None and company.created_at > now - FINANCE_PASS_WAIT:
                continue                       # a company created a moment ago has not had its first pass yet
            if policy is None or policy.last_run_at is None or policy.last_run_at < now - FINANCE_PASS_WAIT:
                stale += 1
            elif policy.last_error:
                failing += 1
        if stale:
            finance.append(
                f'{_plural(stale, "empresa", "empresas")} con pagos por vigilar sin pasada de recordatorios en la '
                'última hora. ¿Se está ejecutando `run_finance_schedule` cada 15 minutos (deploy/crontab.example)?'
            )
        if failing:
            finance.append(
                f'{_plural(failing, "empresa", "empresas")} con avisos de pagos que fallaron en su última pasada. '
                'El detalle está en el registro del servidor (backups/run_finance_schedule.log).'
            )
        report('finanzas', finance, 'recordatorios de pagos al día')

        # ANALYTICS-MARKETING. The purchase conversions the server sends to Google,
        # Meta and TikTok. The kind of failure and the provider, never an order.
        conversions, conversion_notes = [], []
        sales = ConversionDelivery.objects.filter(created_at__gte=now - RECENT)
        refused = sales.filter(status=ConversionDelivery.Status.FAILED)
        if refused.exists():
            count = refused.count()
            if count >= SYSTEMIC_FAILURES and not sales.filter(status=ConversionDelivery.Status.SENT).exists():
                conversions.append(
                    f'{count} conversiones de compra sin enviar en las últimas 24 h y ninguna enviada. '
                    'Revisa los tokens en Configuración › Integraciones › Analítica y marketing.')
            else:
                kinds = sorted({f'{_provider_label(row["provider"])}: {row["failure_kind"] or "error"}'
                                for row in refused.values('provider', 'failure_kind')})
                conversion_notes.append(
                    f'{_plural(count, "conversión de compra no se pudo enviar", "conversiones de compra no se pudieron enviar")} '
                    f'en las últimas 24 h ({", ".join(kinds)}). La venta no se ve afectada.')
        waiting = ConversionDelivery.objects.filter(
            Q(status=ConversionDelivery.Status.PENDING, next_attempt_at__isnull=True, created_at__lt=now - CONVERSION_WAIT)
            | Q(status=ConversionDelivery.Status.PENDING, next_attempt_at__lt=now - CONVERSION_WAIT)
        ).count()
        if waiting:
            conversions.append(
                f'{_plural(waiting, "conversión de compra", "conversiones de compra")} sin enviar desde hace más de '
                f'{int(CONVERSION_WAIT.total_seconds() // 60)} minutos. '
                '¿Se está ejecutando `send_pending_conversions`?')
        report('conversiones', conversions, 'sin conversiones fallidas ni atrasadas', conversion_notes)

        # CLIENT-SEC-01. The review of orders is advice, so neither line is ever
        # an alarm: how many paid orders wait for somebody and since when, and
        # whether online orders are being made without an assessment — which is
        # what an assessor that fails in silence looks like from here.
        review_notes = []
        pending = OrderRiskAssessment.objects.filter(
            review_status=OrderRiskAssessment.ReviewStatus.PENDING, order__status=Order.Status.PAID,
        )
        waiting = pending.count()
        if waiting:
            oldest = pending.order_by('order__paid_at').values_list('order__paid_at', flat=True).first()
            hours = int((now - oldest).total_seconds() // 3600) if oldest else 0
            review_notes.append(
                f'{_plural(waiting, "pedido pagado espera", "pedidos pagados esperan")} revisión; el más antiguo, '
                f'desde hace {f"{hours} h" if hours else "menos de 1 h"}. Se deciden en Pedidos › Por revisar.'
            )
        # «Made by the checkout»: it is the checkout that assesses, and it
        # always leaves the browser's cart or the app's idempotency key on the
        # order. An order written any other way was never going to be assessed.
        # And made AFTER the assessor existed: on the day this is deployed every
        # earlier order has no assessment, and none of them was ever missing one.
        # No assessment at all means there is nothing yet to compare against.
        first_assessment = (
            OrderRiskAssessment.objects.order_by('created_at').values_list('created_at', flat=True).first()
        )
        unassessed = 0 if first_assessment is None else Order.objects.filter(
            ~Q(cart_session_key='') | Q(idempotency_key__isnull=False),
            sales_channel=SalesChannel.ONLINE, created_at__gte=max(now - RECENT, first_assessment),
            risk_assessment__isnull=True,
        ).count()
        if unassessed:
            review_notes.append(
                f'{_plural(unassessed, "pedido en línea de las últimas 24 h no tiene", "pedidos en línea de las últimas 24 h no tienen")} '
                'evaluación. La venta no se ve afectada; si se repite, busca «order risk assessment failed» en el registro.'
            )
        report('revisión de pedidos', [], 'sin pedidos por revisar ni pedidos en línea sin evaluar', review_notes)

        # DC3. A PAID order whose on-order line is «por confirmar» (the offer
        # expired or ran out before the payment) or «no se pudo abastecer» has
        # money in and no goods coming: somebody has to confirm with the
        # supplier or refund. Counts, never a customer.
        from store.models import OrderItem

        supply = []
        for state, words in ((OrderItem.SUPPLY_TO_CONFIRM, 'con abastecimiento por confirmar'),
                             (OrderItem.SUPPLY_FAILED, 'que no se pudieron abastecer (cancelar o reembolsar)')):
            count = Order.objects.filter(
                status=Order.Status.PAID, items__supply_origin=OrderItem.SUPPLY_SUPPLIER,
                items__supply_status=state,
            ).distinct().count()
            if count:
                supply.append(f'{_plural(count, "pedido pagado", "pedidos pagados")} {words}. '
                              'Se ven en Pedidos › Abastecimiento.')
        # SUPPLIER-DEVICE-FLOW-02: a line still waiting for its supplier whose
        # promised day (payment + lead time) already passed. Platform-wide
        # count; each company sees its own in the dashboard's «Alertas operativas».
        from store import supply_alerts

        _due, overdue = supply_alerts.promises(Order.objects.all(), timezone.localdate())
        if overdue:
            supply.append(f'{_plural(len(overdue), "pedido pagado", "pedidos pagados")} con la fecha prometida '
                          'vencida y el proveedor aún sin entregar. Se ven en el panel › Alertas operativas.')
        report('abastecimiento', supply, 'sin pedidos bajo pedido esperando a una persona')

        # DEVICE-COMMERCE-01 (integration review of PR #123, P2-1). A web hold
        # past its clock that a payment keeps (`payment_keeps_hold`): inside the
        # reconciliation window the gateway's answer settles it — said, not an
        # alarm. Past it only an answer nobody could settle keeps it, and it
        # stays reserved until a person releases it: whatever its age. Counts.
        from store import unit_hold_services as unit_holds
        from store.models import StockUnit

        overdue_holds = StockUnit.objects.filter(
            status=StockUnit.Status.RESERVED, hold_until__lt=now,
            hold_order__status=Order.Status.PENDING_PAYMENT, hold_order__paid=False,
        ).exclude(hold_key='')
        kept = [unit for unit in overdue_holds if unit_holds.payment_keeps_hold(unit, now)]
        window = unit_holds.payment_horizon()
        past_window = sum(1 for unit in kept if unit.hold_until < now - window)
        window_hours = int(window.total_seconds() // 3600)
        holds_findings, holds_notes = [], []
        if past_window:
            holds_findings.append(
                f'{_plural(len(kept), "equipo apartado en la web sigue reservado", "equipos apartados en la web siguen reservados")} '
                f'por un pago que la pasarela aún podría confirmar; {past_window} desde hace más de {window_hours} h, '
                'con una respuesta que nadie pudo decidir. Revisa el pago en el panel de la pasarela y, si no se '
                'cobró, libera el equipo desde Inventario › Equipos (el registro de auditoría dice cuál: '
                '`payment_undecided`).'
            )
        elif kept:
            holds_notes.append(
                f'{_plural(len(kept), "equipo apartado en la web sigue reservado", "equipos apartados en la web siguen reservados")} '
                f'por un pago que la pasarela aún podría confirmar; la conciliación lo decide en menos de {window_hours} h.'
            )
        report('apartados web', holds_findings, 'ningún equipo retenido por un pago sin decidir', holds_notes)

        # FISCAL-MAIL-COPY. Automatic copies of settled electronic documents still waiting, or failed in the
        # last 24 h, for more than 30 minutes. Counts only: never an address, never a document.
        from store.models import FiscalDocumentMailDelivery

        late_copies = FiscalDocumentMailDelivery.objects.filter(
            kind=FiscalDocumentMailDelivery.Kind.COPY, created_at__lt=now - FISCAL_COPY_WAIT,
        ).filter(
            Q(status=FiscalDocumentMailDelivery.Status.PENDING)
            | Q(status=FiscalDocumentMailDelivery.Status.FAILED, created_at__gte=now - RECENT)
        ).count()
        report('copias fiscales', [
            f'{_plural(late_copies, "copia", "copias")} de comprobantes electrónicos pendiente(s) o fallida(s) desde '
            'hace más de 30 minutos. ¿Corre `send_fiscal_copies` (su línea del crontab requiere GO)? ¿Acepta el '
            'servidor de correo? Revísalas en Configuración › Copias fiscales por correo.'
        ] if late_copies else [], 'sin copias atrasadas')

        summary_findings, summary_notes = self._daily_summary(now)
        report('resumen diario', summary_findings, 'boletas informadas a tiempo', summary_notes)

        # What a master configured in Configuración › Integraciones, and the two
        # integrations a shop cannot work without. Labels and states, never values.
        findings, summary = integration_health.report()
        report('integraciones', findings, summary, [summary] if findings else [])

        if problems:
            raise SystemExit(1)

    @staticmethod
    def _daily_summary(now) -> tuple[list, list]:
        """
        FISCAL-SUMMARY-AUTO. Production boletas only reach SUNAT inside a Resumen Diario. Counts only: never a
        document, a customer, a ticket or SUNAT's message. Beta summaries are never news here.
        """
        from store.fiscal_preflight import RECEIPT_DEADLINE_DAYS, SUMMARY_REACHED_SUNAT
        from store.fiscal_summary_services import CONDITION_VOID as VOID_CONDITION, STALE_SUBMISSION_MINUTES
        from store.models import (
            AdminAuditLog, FiscalAnnulmentEvent, FiscalAnnulmentRequest, FiscalAnnulmentStatus, FiscalDailySummary,
            FiscalDailySummaryDocument, FiscalDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalEnvironment,
            FiscalSummaryStatus,
        )

        production = FiscalEnvironment.PRODUCTION
        receipts = FiscalDocument.objects.filter(environment=production, document_type=FiscalDocumentType.RECEIPT)
        accepted = FiscalDailySummaryDocument.objects.filter(superseded=False, summary__status__in=(
            FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION)).values('document_id')
        reached = FiscalDailySummaryDocument.objects.filter(
            superseded=False, summary__status__in=SUMMARY_REACHED_SUNAT).values('document_id')
        findings, notes = [], []
        late = receipts.filter(
            status__in=(FiscalDocumentStatus.GENERATED, FiscalDocumentStatus.SIGNED),
            issued_at__lt=now - DAILY_SUMMARY_WAIT,
        ).exclude(pk__in=accepted).count()
        if late:
            findings.append(
                f'{_plural(late, "boleta", "boletas")} de producción con más de un día sin un resumen diario '
                'aceptado. ¿Corre `fiscal_daily_summary_auto` (su línea del crontab requiere GO)? Plan: '
                '`fiscal_daily_summary --company <slug> --date <fecha>` (docs/runbook-resumen-diario.md).')
        overdue = receipts.filter(
            status__in=(FiscalDocumentStatus.PENDING, FiscalDocumentStatus.GENERATED, FiscalDocumentStatus.SIGNED),
            issued_at__date__lt=timezone.localdate(now) - timedelta(days=RECEIPT_DEADLINE_DAYS),
        ).exclude(pk__in=reached).count()
        if overdue:
            findings.append(
                f'{_plural(overdue, "boleta", "boletas")} de producción fuera de plazo ({RECEIPT_DEADLINE_DAYS} días) '
                'sin informar a SUNAT. La pasada programada no las envía: decidir con el contador.')
        uncertain = FiscalDailySummary.objects.filter(environment=production).filter(
            Q(status=FiscalSummaryStatus.SUBMISSION_UNKNOWN)
            | Q(status__in=(FiscalSummaryStatus.SIGNED, FiscalSummaryStatus.SUBMISSION_ERROR), ticket='',
                submitting_since__lt=now - timedelta(minutes=STALE_SUBMISSION_MINUTES))
        ).count()
        if uncertain:
            findings.append(
                f'{_plural(uncertain, "resumen diario", "resúmenes diarios")} de producción con envío incierto o '
                'interrumpido: conciliar antes, no se reenvía a ciegas (docs/runbook-resumen-diario.md §6).')
        # OPS-SUMMARY-REJECT. Read from the database, not from the last run's exit code: it holds even if
        # `fiscal_daily_summary_auto` never ran. A rejection marks EVERY line of its summary `superseded`
        # (`_apply_summary_cdr`), freeing its comprobantes for a new summary. A comprobante it was informing (condition
        # 1/2: a boleta, or a boleta's note) is settled only by a live line informing it in an ACCEPTED summary: until
        # then SUNAT does not know it, and that needs a person.
        informing = ('1', '2')  # Catálogo N.º 19: adicionar / modificar (the model's own constraint)
        accepted = (FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION)
        settled = FiscalDailySummaryDocument.objects.filter(
            document_id=OuterRef('document_id'), superseded=False, summary__environment=production,
            summary__status__in=accepted)
        rejected_lines = FiscalDailySummaryDocument.objects.filter(
            summary__environment=production, summary__status=FiscalSummaryStatus.REJECTED)
        unsettled = rejected_lines.filter(condition_code__in=informing).exclude(
            Exists(settled.filter(condition_code__in=informing)))
        rejected = unsettled.values('summary_id').distinct().count()
        if rejected:
            documents = unsettled.values('document_id').distinct().count()
            findings.append(
                f'{_plural(rejected, "resumen diario", "resúmenes diarios")} de producción '
                f'{"rechazado" if rejected == 1 else "rechazados"} por SUNAT con '
                f'{_plural(documents, "comprobante", "comprobantes")} aún sin un resumen aceptado. No se reenvía a '
                'ciegas: leer el código de rechazo, corregir la causa con el contador y, con GO, '
                f'{"informarlo" if documents == 1 else "informarlos"} en un resumen nuevo '
                '(docs/runbook-resumen-diario.md §7, «Fecha con un resumen rechazado»).')
        # A rejected BAJA (condition 3) is another matter: the boleta stays informed and valid at SUNAT (ADR
        # anulaciones §6.4), `--apply` never sends a baja, and the annulment flow may rightly settle it with a credit
        # note instead. So it is said, not an alarm, and only until an accepted baja or a newer annulment request for
        # that boleta exists: what is decided next lives in «Facturación › Anulaciones y ajustes SUNAT».
        owner = FiscalAnnulmentRequest.objects.filter(summary_line=OuterRef(OuterRef('pk'))).values('pk')[:1]
        newer_request = FiscalAnnulmentRequest.objects.filter(
            document_id=OuterRef('document_id'), pk__gt=Subquery(owner))
        bajas = rejected_lines.filter(condition_code=VOID_CONDITION).exclude(
            Exists(settled.filter(condition_code=VOID_CONDITION))).exclude(Exists(newer_request))
        bajas = bajas.values('document_id').distinct().count()
        if bajas:
            notes.append(
                f'{_plural(bajas, "baja de boleta", "bajas de boleta")} por resumen diario '
                f'{"rechazada" if bajas == 1 else "rechazadas"} por SUNAT, sin otra baja aceptada ni una solicitud '
                f'nueva: {"la boleta sigue informada y válida" if bajas == 1 else "las boletas siguen informadas y válidas"}. '
                'Decidir en Facturación › Anulaciones y ajustes SUNAT (docs/adr-fiscal-anulaciones-ajustes.md §6.4); '
                'no se reenvía a ciegas.')
        # Waiting at SUNAT past a nightly poll. The clock starts when it was SENT, never later: the FIRST
        # `fiscal_summary_submitted` audit that recorded the ticket (panel, manual and scheduled sends write it; a
        # later echo of a summary that already had one does not restart it), else, for a baja sent by the annulment
        # flow (which writes no such audit), the first time its request went to «pendiente de respuesta», else the
        # summary's creation.
        sent_audit = AdminAuditLog.objects.filter(
            action='fiscal_summary_submitted', target_type='fiscal_daily_summary',
            target_id=Cast(OuterRef('pk'), CharField()), metadata__status=FiscalSummaryStatus.SUBMITTED.value,
        ).order_by('created_at').values('created_at')[:1]
        sent_baja = FiscalAnnulmentEvent.objects.filter(
            request__summary_line__summary_id=OuterRef('pk'), to_status=FiscalAnnulmentStatus.AWAITING_RESPONSE,
        ).order_by('created_at').values('created_at')[:1]
        stuck = FiscalDailySummary.objects.filter(
            environment=production, status=FiscalSummaryStatus.SUBMITTED,
        ).exclude(ticket='').annotate(
            sent_at=Coalesce(Subquery(sent_audit), Subquery(sent_baja), F('created_at')),
        ).filter(sent_at__lt=now - SUMMARY_TICKET_WAIT).count()
        if stuck:
            findings.append(
                f'{_plural(stuck, "resumen diario", "resúmenes diarios")} de producción '
                f'{"enviado" if stuck == 1 else "enviados"} a SUNAT (con ticket) '
                f'{"sigue" if stuck == 1 else "siguen"} sin veredicto después de '
                f'{int(SUMMARY_TICKET_WAIT.total_seconds() // 3600)} horas. ¿Corre `fiscal_daily_summary_auto` (su '
                f'línea del crontab requiere GO)? {"Consultarlo" if stuck == 1 else "Consultarlos"} con '
                '`fiscal_daily_summary --company <slug> --status <id> --actor <usuario>`; no se reenvía: ya tiene '
                'ticket (docs/runbook-resumen-diario.md §4 y §6).')
        return findings, notes
