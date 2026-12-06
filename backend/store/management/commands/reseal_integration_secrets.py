"""
After changing the root key of the secret store.

    1. put the new key in APP_CONFIG_ENCRYPTION_KEY
    2. put the old one in APP_CONFIG_ENCRYPTION_KEYS_PREVIOUS
    3. restart, then:  python manage.py reseal_integration_secrets
    4. remove the old key from the environment and restart again

Opens every stored credential with whichever key opens it and seals it again
with the current one — the console's and, since G6, each company's own SUNAT
credentials (`FiscalCredential`), and the sealed recipients of the fiscal copies by e-mail
(`FiscalDocumentMailDelivery`). Prints counts. Never prints a credential or an address.
"""
from django.core.management.base import BaseCommand, CommandError

from store import fiscal_credentials, fiscal_mail_copy
from store.integrations import secret_store, service


class Command(BaseCommand):
    help = 'Vuelve a cifrar las credenciales de las integraciones con la clave raíz actual.'

    def handle(self, *args, **options):
        try:
            count = service.reseal_all()
            fiscal = fiscal_credentials.reseal_all()
            copies = fiscal_mail_copy.reseal_all()
        except secret_store.SecretStoreError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(f'Credenciales vueltas a cifrar: {count} integración(es).')
        self.stdout.write(f'Credenciales vueltas a cifrar: credenciales SUNAT por empresa: {fiscal}.')
        self.stdout.write(f'Destinatarios vueltos a cifrar: copias fiscales por correo: {copies}.')
