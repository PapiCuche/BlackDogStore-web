"""
G6 — copy the INSTALLATION's SUNAT credentials into a company's own DRAFT, by hand
(docs/adr-g6-fiscal-credentials-per-company.md §7).

    python manage.py fiscal_credentials_from_installation --company <slug>
    python manage.py fiscal_credentials_from_installation --company <slug> --apply --confirm "MIGRAR <RUC>"

THE DEFAULT WRITES NOTHING. Without `--apply` it only says, yes or no, what it would do:
where the installation's credentials come from, their environment, whether this company is
the one active company with their RUC, whether it already has an active version or a draft,
and how long the certificate has left.

WITH `--apply` it creates a DRAFT, never an active version: the owner checks and activates it
in Configuración › Credenciales SUNAT, and issuing only reads it once the operator turns on
`FISCAL_COMPANY_CREDENTIALS_ENABLED`. The console and the `FISCAL_*` variables are not
touched, so going back is turning the switch off (or revoking the version).

It refuses for any company that is not the owner of the installation's RUC: those
credentials are not theirs to copy. It never prints a RUC, a SOL user, a password or a
certificate. It writes to production only under the owner's GO for this exact operation,
under `prod_lock.sh`, after a verified backup.
"""
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from store import fiscal_config, fiscal_credentials
from store.fiscal.certificate import CertificateError, inspect_pkcs12
from store.models import AdminAuditLog, Company, FiscalCredential


def _yes(value) -> str:
    return 'sí' if value else 'no'


class Command(BaseCommand):
    help = 'Copia las credenciales SUNAT de la instalación a un BORRADOR de la empresa dueña de su RUC (ensayo por defecto).'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Slug de la empresa.')
        parser.add_argument('--apply', action='store_true', help='Crear el borrador. Sin esto, sólo se ensaya.')
        parser.add_argument('--confirm', default='', help='«MIGRAR <RUC de la empresa>», obligatorio con --apply.')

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
        origin, environment, public, secrets = source
        owner = fiscal_config.owns_installation_credentials(company)
        active = fiscal_credentials.active_for(company, environment)
        draft = FiscalCredential.objects.filter(company=company, environment=environment, status='draft').exists()
        write(f'origen: {origin}')
        write(f'ambiente: {environment}')
        write(f'la empresa es la única activa con el RUC de esas credenciales: {_yes(owner)}')
        write(f'la empresa ya tiene una versión activa en ese ambiente: {_yes(active is not None)}')
        write(f'la empresa ya tiene un borrador en ese ambiente: {_yes(draft)}')
        try:
            meta = inspect_pkcs12(fiscal_credentials._certificate_bytes(secrets),
                                  fiscal_credentials._certificate_password(secrets))
            write(f'certificado: {meta.validity()}, vence el {timezone.localtime(meta.not_after):%d/%m/%Y}')
        except CertificateError as exc:
            write(f'certificado: no se abre ({exc})')

        if not owner:
            raise CommandError('Esta empresa no es la dueña del RUC de las credenciales de la instalación: no se copian.')
        if draft:
            raise CommandError('La empresa ya tiene un borrador en ese ambiente: descártalo antes en el panel.')
        if not options['apply']:
            write(f'Para aplicarlo: --apply --confirm "{fiscal_credentials.import_word(company)}" '
                  '(con el GO del propietario para esta operación).')
            return
        if options['confirm'].strip() != fiscal_credentials.import_word(company):
            raise CommandError('Confirmación incorrecta: escribe exactamente «MIGRAR <RUC de la empresa>».')
        try:
            created = fiscal_credentials.save_draft(
                company, environment, actor=None, sol_user=public['sol_user'],
                secrets={name: value for name, value in secrets.items() if value}, version=None)
        except fiscal_credentials.CredentialError as exc:
            raise CommandError('No se pudo crear el borrador: ' + '; '.join(
                f'{name}: {message}' for name, message in sorted(exc.errors.items()))) from None
        except fiscal_credentials.Conflict as exc:
            raise CommandError(str(exc)) from None
        AdminAuditLog.log(actor=None, action='fiscal_credential_imported', target_type='fiscal_credential',
                          target_id=created.pk, company=company,
                          metadata={'environment': environment, 'version': created.version, 'origin': origin})
        write(f'Borrador creado: versión {created.version} ({environment}). Compruébalo y actívalo en '
              'Configuración › Credenciales SUNAT.')
