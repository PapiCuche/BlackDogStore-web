"""
MEDIA-OPT-01 · C+D (docs/adr-media-retention.md §4) — the commercial photos of used devices whose sale concluded:
compact them after the sale and remove them once the company's term passed (the primary one stays as a history
thumbnail). Simulation by default: it says what it would do and why each other photo is kept. `--apply` does it.
One pass at a time: a second one exits with code 75 and does nothing. Idempotent; meant for a nightly cron, whose
line needs its own GO in production.
"""
import json

from django.core.management.base import BaseCommand, CommandError

from store import used_photo_retention as retention
from store.models import Company

RC_BUSY = 75


class Command(BaseCommand):
    help = ('Compacta y, cumplido el plazo de la empresa, elimina las fotos comerciales de seminuevos vendidos '
            '(simulación por omisión; --apply para hacerlo). Nunca toca fotos de defecto, retenidas, con garantía '
            'vigente o compartidas. Una sola pasada a la vez: otra en curso sale con código 75.')

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Hacerlo de verdad (sin esto, sólo cuenta).')
        parser.add_argument('--company', help='Sólo la empresa con este slug.')

    def handle(self, *args, apply, company, **options):
        target = None
        if company:
            target = Company.objects.filter(slug=company).first()
            if target is None:
                raise CommandError(f'No existe la empresa «{company}».')
        try:
            result = retention.run(apply=apply, company=target)
        except retention.RetentionBusy as exc:
            raise CommandError(f'USED_PHOTO_RETENTION {exc}', returncode=RC_BUSY) from None
        mode = 'aplicado' if apply else 'simulación (--apply para hacerlo)'
        self.stdout.write(f'USED_PHOTO_RETENTION {mode}')
        for company_id, row in sorted(result['summary'].items()):
            reasons = ', '.join(f'{retention.REASONS.get(key, key)}: {n}' for key, n in sorted(row['reasons'].items()))
            self.stdout.write(f'  empresa {company_id}: compactar={row["compact"]} miniatura={row["thumbnail"]} '
                              f'eliminar={row["purge"]} conservar={row["keep"]}' + (f' ({reasons})' if reasons else ''))
        if apply:
            self.stdout.write(f'USED_PHOTO_RETENTION_DONE {json.dumps(result["done"], sort_keys=True)} '
                              f'errors={result["errors"]} run={result["run_id"]}')
