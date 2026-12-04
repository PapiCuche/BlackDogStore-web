import type { Browser, BrowserContext } from "@playwright/test";
import { RUN, apiBase, shell } from "./inventory-first-support";

/**
 * G6-1 — apoyo de `fiscal-credentials.spec.ts` (docs/adr-g6-fiscal-credentials-per-company.md).
 *
 * TODO ES SINTÉTICO y propio de la corrida:
 * - dos empresas nuevas (A, la de la prueba; B, la ajena) con un RUC inventado por corrida (prefijo 20 y nueve dígitos
 *   de la corrida: `check_ruc` no exige dígito verificador). Ningún RUC real.
 * - tres personas: la responsable fiscal designada de A (`view` + `manage`, concedidas por la siembra como lo haría el
 *   MASTER), una lectora de A (`view`) y la responsable de B.
 * - un certificado de PRUEBA generado aquí mismo (autofirmado, con el RUC de A en el sujeto, 1 año) y empaquetado en
 *   un PKCS#12 con una contraseña inventada. Nunca un certificado ni una Clave SOL reales: BETA no los necesita y
 *   esta prueba no llama a SUNAT (el panel sólo comprueba en local).
 *
 * El backend se toca con `manage.py shell` bajo la guarda de `inventory-first-support` (sólo una base local y
 * desechable). Las credenciales pasan por la PANTALLA; la siembra sólo crea empresas, usuarios y roles.
 *
 * LO QUE PERSISTE: las dos empresas y las versiones de credenciales (su historial no se borra). `limpiar()` revoca lo
 * activo (destruye sus secretos), descarta borradores y desactiva usuarios y empresas.
 */

export const PASSWORD = "Qae-Fiscal-2026!";
const prefix = `qafc_${RUN.toLowerCase()}`;
export const USERS = {
  officer: `${prefix}_ofi`,
  reader: `${prefix}_lee`,
  outsider: `${prefix}_otr`,
} as const;
export type Who = keyof typeof USERS;

const digits = (seed: number) => String(Date.now() + seed).slice(-9);
export const RUC_A = `20${digits(0)}`;
export const RUC_B = `20${digits(7)}`;
export const SLUG_A = `qafc-a-${RUN.toLowerCase()}`;
export const SLUG_B = `qafc-b-${RUN.toLowerCase()}`;
export const COMPANY_A = `Fiscal A ${RUN}`;
export const COMPANY_B = `Fiscal B ${RUN}`;

/** Valores SINTÉTICOS que nunca deben volver del servidor ni pintarse en la pantalla. */
export const SECRETS = {
  sol: `ClaveSolPrueba${RUN}`,
  solRotated: `ClaveSolRotada${RUN}`,
  solMobile: `ClaveSolMovil${RUN}`,
  p12Password: `ClaveP12Prueba${RUN}`,
};
export const SOL_USER = "USUARIOPRUEBA";

export type FiscalSeed = { a: number; b: number; p12: string };

/** Empresas, personas y el certificado de prueba (base64 del PKCS#12, sólo en memoria de la prueba). */
export function sembrar(): FiscalSeed {
  return shell<FiscalSeed>(`
import base64
import datetime as dt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from django.db import transaction
from store.company_provisioning import provision_company_access_defaults
from store.models import Company, CompanyRole, Membership, MembershipRoleAssignment
User = get_user_model()
VIEW, MANAGE = 'sales.fiscal.credentials.view', 'sales.fiscal.credentials.manage'

def make_company(slug, name, ruc):
    company = Company.objects.create(name=name, slug=slug, tax_id=ruc, legal_name=name.upper() + ' SAC')
    provision_company_access_defaults(company)
    company.refresh_from_db()
    return company

def make_user(company, username, caps):
    user = User.objects.create_user(username=username, password=data['password'])
    role = CompanyRole.objects.create(company=company, name='Rol ' + username, slug=('rol-' + username).replace('_', '-'),
                                      capabilities=sorted(set(caps)))
    membership = Membership.objects.create(user=user, company=company, role='customer', is_active=True,
                                           branch_access_mode=Membership.ACCESS_MODE_ALL)
    MembershipRoleAssignment.objects.create(membership=membership, role=role, is_active=True)

def test_p12(ruc, password):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, 'PE'),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'ENTORNO DE PRUEBAS E2E'),
                      x509.NameAttribute(NameOID.COMMON_NAME, ruc)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=365)).sign(key, hashes.SHA256()))
    blob = pkcs12.serialize_key_and_certificates(b'e2e', key, cert, None,
                                                 serialization.BestAvailableEncryption(password.encode()))
    return base64.b64encode(blob).decode()

with transaction.atomic():
    a = make_company(data['slug_a'], data['company_a'], data['ruc_a'])
    b = make_company(data['slug_b'], data['company_b'], data['ruc_b'])
    make_user(a, data['users']['officer'], ['company.view', VIEW, MANAGE])
    make_user(a, data['users']['reader'], ['company.view', VIEW])
    make_user(b, data['users']['outsider'], ['company.view', VIEW, MANAGE])
out({'a': a.pk, 'b': b.pk, 'p12': test_p12(data['ruc_a'], data['p12_password'])})
`, {
    users: USERS, password: PASSWORD, slug_a: SLUG_A, slug_b: SLUG_B, company_a: COMPANY_A, company_b: COMPANY_B,
    ruc_a: RUC_A, ruc_b: RUC_B, p12_password: SECRETS.p12Password,
  });
}

/** Lo que guardó la base para la empresa A (sólo lectura): estado de cada versión y si conserva secretos. */
export function versiones(): { environment: string; version: number; status: string; sealed: boolean }[] {
  return shell(`
from store.models import FiscalCredential
out([{'environment': r.environment, 'version': r.version, 'status': r.status, 'sealed': bool(r.sealed_secrets)}
     for r in FiscalCredential.objects.filter(company__slug=data['slug_a']).order_by('environment', 'version')])
`, { slug_a: SLUG_A });
}

/** Revoca lo activo y descarta borradores de las dos empresas; desactiva usuarios y empresas. */
export function limpiar(): { revoked: number; discarded: number; users: number; companies: number } {
  return shell(`
from django.contrib.auth import get_user_model
from store import fiscal_credentials
from store.models import Company, FiscalCredential
companies = Company.objects.filter(slug__in=[data['slug_a'], data['slug_b']])
revoked = discarded = 0
for row in FiscalCredential.objects.filter(company__in=companies, status__in=['active', 'draft']).select_related('company'):
    if row.status == 'active':
        fiscal_credentials.revoke(row.company, row.environment, actor=None, credential_id=row.pk, version=row.row_version, confirm='REVOCAR',
                                  platform_admin=True)
        revoked += 1
    else:
        fiscal_credentials.discard_draft(row.company, row.environment, actor=None, version=row.row_version,
                                         platform_admin=True)
        discarded += 1
out({'revoked': revoked, 'discarded': discarded,
     'users': get_user_model().objects.filter(username__startswith=data['prefix']).update(is_active=False),
     'companies': companies.update(is_active=False)})
`, { prefix, slug_a: SLUG_A, slug_b: SLUG_B });
}

export const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3002";
export const VIEWPORTS = {
  desktop: { width: 1280, height: 800 },
  mobile: { width: 390, height: 844 },
  narrow: { width: 320, height: 640 },
} as const;

/** Entra por la API (5/min por dirección: una segunda pasada en el mismo minuto espera 62 s una vez). */
export async function login(browser: Browser, who: Who): Promise<BrowserContext> {
  for (let attempt = 0; ; attempt++) {
    const context = await browser.newContext({ viewport: VIEWPORTS.desktop, baseURL: BASE_URL });
    const res = await context.request.post(`${apiBase()}/auth/login/`, { data: { username: USERS[who], password: PASSWORD } });
    if (res.status() === 200) {
      await context.request.get(`${apiBase()}/auth/csrf/`);
      return context;
    }
    await context.close();
    if (res.status() !== 429 || attempt >= 2) throw new Error(`no pude iniciar sesión como ${who}: ${res.status()}`);
    await new Promise((resolve) => setTimeout(resolve, 62_000));
  }
}
