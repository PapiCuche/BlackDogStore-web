"""
Trade-in photo retention (docs/politica-conservacion-fotos-parte-de-pago.md) — set or release the EVIDENCE HOLD of a
trade-in assessment from the server: while held, no photo of it is ever purged or withdrawn (a device received, a
dispute, a legal or contractual obligation, an administrative hold). The panel's «Retención de evidencia» screen does
the same; this command is for the operator.

    python manage.py hold_trade_in_evidence --assessment <id> --actor <user id> --kind <kind> --reason "<why>" [--apply]
    python manage.py hold_trade_in_evidence --assessment <id> --actor <user id> --release --reason "<why>" [--apply]

Dry run by default: it says what it would do. With `--apply` it writes the hold (or its release) and the audit, with
the assessment's company. The actor must be an active user holding `sales.tradein.evidence_hold` in that company (an
explicit grant; the platform master resolves it). The reason never carries an identifier, an e-mail or a phone.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from store import trade_in_photos
from store.models import TradeInAssessment


class Command(BaseCommand):
    help = ('Retiene (o con --release libera) la evidencia de una evaluación de parte de pago: mientras está retenida, '
            'la purga no toca sus fotos. Simulación por omisión; --apply para escribir. Sólo con el permiso «Retener '
            'evidencia de parte de pago» (el MASTER lo tiene).')

    def add_arguments(self, parser):
        parser.add_argument('--assessment', type=int, required=True, help='Id de la evaluación.')
        parser.add_argument('--actor', required=True, help='Id del usuario que firma (con el permiso, o el MASTER).')
        parser.add_argument('--kind', choices=sorted(trade_in_photos.EVIDENCE_KINDS),
                            help='Por qué se retiene (obligatorio al retener).')
        parser.add_argument('--reason', required=True,
                            help='Motivo (hasta 300 caracteres, sin IMEI, serie, correos ni teléfonos).')
        parser.add_argument('--release', action='store_true', help='Libera la retención en vez de ponerla.')
        parser.add_argument('--apply', action='store_true', help='Escribe (sin esto, sólo simula).')

    def handle(self, *args, assessment, actor, kind, reason, release, apply, **options):
        found = TradeInAssessment.objects.select_related('company').filter(pk=assessment).first()
        if found is None:
            raise CommandError(f'No existe la evaluación {assessment}. No se hizo nada.')
        user = None
        if str(actor).strip().isdigit():
            user = get_user_model().objects.filter(pk=int(str(actor).strip())).first()
        if user is None:
            raise CommandError('--actor debe ser el id de un usuario activo con el permiso, o del MASTER.')
        try:
            trade_in_photos.check_hold(actor=user, assessment=found, reason=reason, kind=kind, release=release)
            if not apply:
                what = 'liberar' if release else 'retener'
                self.stdout.write(f'TRADE_IN_EVIDENCE_HOLD simulación: {what} la evidencia de {found.label} '
                                  f'({found.company.slug}, {found.get_status_display()}). --apply para escribir.')
                return
            if release:
                done = trade_in_photos.release_evidence(actor=user, assessment=found, reason=reason)
            else:
                done = trade_in_photos.hold_evidence(actor=user, assessment=found, kind=kind, reason=reason)
        except trade_in_photos.EvidenceHoldError as exc:
            raise CommandError(f'{exc} No se hizo nada.') from None
        verb = 'liberada' if release else 'retenida'
        self.stdout.write(f'TRADE_IN_EVIDENCE_HOLD {done.label} ({done.company.slug}): evidencia {verb}.')
