"""
G6 — copy the INSTALLATION's SUNAT credentials into a company's own DRAFT, by hand
(docs/adr-g6-fiscal-credentials-per-company.md §7).

    python manage.py fiscal_credentials_from_installation --company <slug> [--environment beta|production]
    python manage.py fiscal_credentials_from_installation --company <slug> --apply --confirm "MIGRAR <RUC>"
    python manage.py fiscal_credentials_from_installation --company <slug> --environment production \
        --apply --confirm "MIGRAR PRODUCCION <RUC>"

`--environment` chooses which of the company's environments receives the copy; without it, the one the
console is configured for (as before). The same installation credentials serve both: the owner typed them
once in Configuración › Integraciones › SUNAT and does not type them again. A PRODUCTION copy is refused
when the certificate is self-signed or does not carry the company's RUC.

THE DEFAULT WRITES NOTHING. Without `--apply` it only says, yes or no, what it would do:
where the installation's credentials come from, their environment, whether this company is
the one active company with their RUC, whether it already has an active version or a draft,
and how long the certificate has left.

WITH `--apply` it creates a DRAFT, never an active version, and checks it locally (no network): the owner checks and activates it
in Configuración › Credenciales SUNAT, and issuing only reads it once the operator turns on
`FISCAL_COMPANY_CREDENTIALS_ENABLED`. The console and the `FISCAL_*` variables are not
touched, so going back is turning the switch off (or revoking the version).

IDEMPOTENT: run again, it says the draft (or the active version) already holds exactly these credentials
and writes nothing. It never replaces a different draft or a different active version.

It refuses for any company that is not the owner of the installation's RUC: those
credentials are not theirs to copy. It never prints a RUC, a SOL user, a password or a
certificate. It writes to production only under the owner's GO for this exact operation,
under `prod_lock.sh`, after a verified backup.
"""
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from store import fiscal_config, fiscal_credentials
from store.models import Company, FiscalCredential, FiscalEnvironment


def _yes(value) -> str:
    return 'sí' if value else 'no'


class Command(BaseCommand):
    help = 'Copia las credenciales SUNAT de la instalación a un BORRADOR de la empresa dueña de su RUC (ensayo por defecto).'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Slug de la empresa.')
        parser.add_argument('--environment', choices=[value for value, _label in FiscalEnvironment.choices],
                            default=None, help='Ambiente del borrador. Por defecto, el de la consola.')
        parser.add_argument('--apply', action='store_true', help='Crear el borrador. Sin esto, sólo se ensaya.')
        parser.add_argument('--confirm', default='',
                            help='«MIGRAR <RUC>» (BETA) o «MIGRAR PRODUCCION <RUC>», obligatorio con --apply.')

    def handle(self, *args, **options):
        company = Company.objects.filter(slug=options['company']).first()
        if company is None:
            raise CommandError('No existe una empresa con ese slug.')
        try:
            source = fiscal_credentials.installation_source()
        except fiscal_config.FiscalConfigError as exc:
            raise CommandError(f'Las credenciales de la instalación no se pueden leer: {exc}') from None
        write = self.stdout.write
        write('APLICAR: se creará un BORRADOR (no se activa nada).' if options['apply']
              else 'ENSAYO: no se escribe nada.')
        if source is None:
            raise CommandError('La instalación no tiene credenciales SUNAT (ni en la consola ni en el entorno).')
        origin, source_environment, _public, _secrets = source
        environment = options['environment'] or source_environment
        review = fiscal_credentials.installation_review(company, environment)
        write(f'origen: {origin}')
        write(f'ambiente de la consola: {source_environment}')
        write(f'ambiente del borrador: {environment}')
        write(f'la empresa es la única activa con el RUC de esas credenciales: {_yes(review["owner"])}')
        write(f'la empresa ya tiene una versión activa en ese ambiente: '
              f'{_yes(fiscal_credentials.active_for(company, environment) is not None)}')
        write(f'la empresa ya tiene un borrador en ese ambiente: '
              f'{_yes(FiscalCredential.objects.filter(company=company, environment=environment, status="draft").exists())}')
        certificate = review['certificate']
        if certificate:
            until = timezone.localtime(datetime.fromisoformat(certificate['not_after']))
            write(f'certificado: {"vigente" if certificate["valid_now"] else "NO vigente"}, vence el {until:%d/%m/%Y}; '
                  f'autofirmado: {_yes(certificate["self_signed"])}; lleva el RUC de la empresa: '
                  f'{_yes(certificate["ruc_in_subject"])}')
        for problem in review['problems']:
            write(f'problema: {problem}')
        write(f'estado: {review["state"]} — {review["label"]}')

        if review['state'] == fiscal_credentials.IMPORT_NOT_OWNER:
            raise CommandError('Esta empresa no es la dueña del RUC de las credenciales de la instalación: no se copian.')
        if review['state'] in (fiscal_credentials.IMPORT_ACTIVE, fiscal_credentials.IMPORT_PREPARED):
            write('Nada que hacer: ya están copiadas.')
            return
        if review['state'] == fiscal_credentials.IMPORT_OTHER_DRAFT:
            raise CommandError('La empresa ya tiene un borrador en ese ambiente: descártalo antes en el panel.')
        if review['state'] == fiscal_credentials.IMPORT_OTHER_ACTIVE:
            raise CommandError(review['label'])
        if review['state'] != fiscal_credentials.IMPORT_PENDING:
            raise CommandError('No se pueden copiar: ' + ('; '.join(review['problems']) or review['label']))
        word = fiscal_credentials.import_word(company, environment)
        if not options['apply']:
            write(f'Para aplicarlo: --environment {environment} --apply --confirm "{word}" '
                  '(con el GO del propietario para esta operación).')
            return
        if options['confirm'].strip() != word:
            raise CommandError('Confirmación incorrecta: escribe exactamente «'
                               + ('MIGRAR PRODUCCION <RUC de la empresa>' if environment == FiscalEnvironment.PRODUCTION
                                  else 'MIGRAR <RUC de la empresa>') + '».')
        try:
            result = fiscal_credentials.import_from_installation(
                company, environment, actor=None, confirm=options['confirm'], platform_admin=True)
        except fiscal_credentials.CredentialError as exc:
            raise CommandError('No se pudo crear el borrador: ' + '; '.join(
                f'{name}: {message}' for name, message in sorted(exc.errors.items()))) from None
        except (fiscal_credentials.Conflict, fiscal_credentials.Blocked, fiscal_credentials.Forbidden) as exc:
            raise CommandError(str(exc)) from None
        if result['outcome'] != 'created':
            write('Nada que hacer: ya están copiadas.')
            return
        draft = result['review']['draft']
        verified = result['verified']
        write(f'Borrador creado: versión {draft["version"]} ({environment}). Comprobación local: '
              f'{"correcta" if verified["ok"] else "con problemas"} — {verified["message"]}')
        write('Se activa en Configuración › Integraciones › SUNAT › Credenciales, con su propio GO.')
