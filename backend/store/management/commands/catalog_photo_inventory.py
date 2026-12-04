"""
CATALOG-VISUAL — the photo inventory of one company's device catalogue (`store.catalog_photo_inventory`).

    python manage.py catalog_photo_inventory --company <slug> [--json]

READ-ONLY: it writes nothing and audits nothing. On PostgreSQL, outside a transaction, it runs inside a READ ONLY
transaction, so even a mistake in it could not write. It prints no secret and no personal data: names of models and
options, counts, statuses and the HOST of an external cover — never a person, a licence or attribution text, a source
address or a picture's address.
"""
import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from store.catalog_photo_inventory import inventory
from store.models import Company

_STATUS = {
    'ok': 'con foto visible en la tienda',
    'demo_only': 'sólo recursos demostrativos en la tienda',
    'pending_verification': 'con foto(s) sin verificar: la tienda muestra «Imagen pendiente»',
    'missing': 'sin foto: la tienda muestra «Imagen pendiente»',
}


def _yes(value) -> str:
    return 'sí' if value else 'no'


class Command(BaseCommand):
    help = 'Inventario de sólo lectura de las fotos por acabado del catálogo de equipos de una empresa.'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Slug de la empresa.')
        parser.add_argument('--json', action='store_true', help='Salida JSON en lugar de texto.')

    def handle(self, *args, **options):
        outermost = not connection.in_atomic_block
        with transaction.atomic():
            if outermost and connection.vendor == 'postgresql':
                # Defence in depth: the database itself refuses any write for the rest of this transaction.
                with connection.cursor() as cursor:
                    cursor.execute('SET TRANSACTION READ ONLY')
            report = self._read(options['company'])
        if options['json']:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=1))
            return
        self._text(report)

    def _read(self, slug):
        company = Company.objects.filter(slug=slug).first()
        if company is None:
            raise CommandError(f'No existe la empresa «{slug}».')
        return inventory(company)

    def _text(self, report):
        s = report['summary']
        self.stdout.write(
            f'{report["company"]}: {s["models"]} modelo(s), {s["published_models"]} publicado(s); {s["finishes"]} '
            f'acabado(s), {s["finishes_with_public_photo"]} con foto visible, {s["finishes_missing_public_photo"]} '
            f'sin foto visible; {s["photos"]} foto(s), {s["photos_unverified"]} sin verificar; '
            f'{s["covers_external"]} portada(s) en un sitio externo. Sólo lectura.')
        for model in report['models']:
            v = model['variants']
            cover = model['cover']
            where = {'none': 'sin portada', 'managed': 'portada subida desde el panel',
                     'external': f'portada externa ({cover["host"]})', 'other': 'portada con otra dirección'}[cover['kind']]
            self.stdout.write(
                f'\n{model["name"]} ({model["slug"]}) · publicado {_yes(model["published"])} · '
                f'catálogo de referencia {_yes(model["from_reference"])} · {where}')
            self.stdout.write(
                f'  capacidades: {", ".join(model["capacities"]) or "—"} · colores: {", ".join(model["colours"]) or "—"}'
                f' · SIM: {", ".join(model["sims"]) or "—"} · regiones: {", ".join(model["regions"]) or "—"}')
            self.stdout.write(
                f'  variantes: {v["total"]} ({v["new"]} nuevas, {v["used"]} seminuevas, {v["published"]} publicadas, '
                f'{v["with_stock"]} con stock)')
            for row in model['finishes']:
                sources = ', '.join(f'{kind} {count}' for kind, count in row['by_source'].items() if count)
                self.stdout.write(
                    f'  · {row["colour"]}: {row["photos"]} foto(s), {row["public_photos"]} visible(s), '
                    f'{row["unverified"]} sin verificar{f" [{sources}]" if sources else ""} — {_STATUS[row["status"]]}')
