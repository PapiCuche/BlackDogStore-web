import { type Browser, type BrowserContext } from "@playwright/test";
import { RUN, TAG, apiBase, shell } from "./inventory-first-support";

/**
 * SUNAT C3b · D3 — apoyo de `fiscal-env.spec.ts`: el ambiente de SUNAT (BETA / PRODUCCIÓN) que se confirmó es el
 * único en que sale un comprobante, en la caja, en la conversión de cotizaciones y en «Emitir» de un pedido pagado.
 *
 * NUNCA SE LLAMA A SUNAT. Ningún paso de la especificación envía un comprobante («Enviar a SUNAT» no se pulsa): la
 * caja y «Preparar» numeran y firman en local. Además, el servidor de la pasada corre con un proxy inexistente
 * (`HTTPS_PROXY=http://127.0.0.1:9`, ver `.github/workflows/e2e-fiscal-env.yml`), así que cualquier salida a SUNAT
 * fallaría en el acto, y la especificación comprueba al final que no hay NINGÚN intento de envío.
 *
 * TODO ES SINTÉTICO Y PROPIO DE LA CORRIDA: dos empresas nuevas con RUC inventados (once dígitos, nunca el de una
 * empresa real), sus usuarios, un artículo con stock, series BETA y de producción de A (filas separadas), series BETA de
 * B, tres cotizaciones aprobadas y dos pedidos web ya pagados de A. Las cotizaciones pasan por los servicios de la
 * aplicación. El certificado nace de una CA de prueba creada en el momento (`store.fiscal.testing.ca_issued_pem`);
 * las claves son inventadas.
 *
 * LA CONSOLA SUNAT ES DE LA INSTALACIÓN. La siembra la deja activa en BETA por los servicios de la consola (borrador,
 * prueba, activación con su texto de confirmación). El cambio de ambiente que la prueba provoca a mitad de una venta
 * (`ambiente()`) escribe el campo `environment` de la fila activa: es lo que deja confirmado un MASTER al cambiar el
 * modo, sin repetir su preflight. Por eso sólo corre sobre una base local desechable (guarda de `shell()`), y
 * `limpiarFiscal()` deja la consola en BETA y apagada.
 */

export const PASSWORD = "Qae-Fiscal-2026!";
const prefix = `qafe_${RUN.toLowerCase()}`;
export const USERS = {
  cashier: `${prefix}_caja`,   // empresa A: caja, comprobantes, cotizaciones y pedidos
  other: `${prefix}_otra`,     // empresa B: lo mismo, en su empresa
} as const;
export type Who = keyof typeof USERS;

export const SLUG_A = `qafe-a-${RUN.toLowerCase()}`;
export const SLUG_B = `qafe-b-${RUN.toLowerCase()}`;
export const COMPANY_A = `Fiscal A ${TAG}`;
export const COMPANY_B = `Fiscal B ${TAG}`;
/**
 * RUC inventados: «20» + nueve dígitos del reloj. El de A es el de la consola: si la base ya tiene una consola de una
 * corrida anterior de esta prueba, A REUTILIZA su RUC, porque con comprobantes de producción emitidos el RUC de la
 * consola ya no se cambia (`activation_guard`), y las empresas A anteriores se desactivan antes (un RUC, un emisor).
 * La siembra devuelve el RUC que usó.
 */
const digits = String(Date.now()).slice(-9);
const FRESH_RUC_A = `20${digits}`;
export const PRODUCT = `Cable fiscal ${TAG}`;
export const PRICE = "59.00";
export const STOCK = 50;

export type FiscalSeed = {
  rucA: string;
  rucB: string;
  a: {
    company: number; branch: number; product: number; quotes: { id: number; label: string }[]; order: number;
    /** A second paid web order, for «Emitir» without an environment (owner decisions 2026-11-30). */
    order2: number;
  };
  b: { company: number; branch: number; product: number; order: number };
};

export function sembrarFiscal(): FiscalSeed {
  return shell<FiscalSeed>(`
import base64
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography import x509
from store import inventory_services, sales_quote_services as quotes
from store.company_provisioning import provision_company_access_defaults
from store.fiscal.testing import ca_issued_pem
from store.integrations import registry, service
from store.models import (
    Company, CompanyRole, FiscalSeries, IntegrationConfig, Membership, MembershipRoleAssignment, Order, OrderItem,
    Product,
)
User = get_user_model()
password = data['password']
CAPS = ['company.view', 'sales.pos.use', 'sales.fiscal.view', 'sales.fiscal.issue', 'sales.notes.manage',
        'sales.orders.view', 'sales.quotes.view', 'sales.quotes.manage', 'sales.quotes.approve']

def make_company(slug, name, ruc):
    company = Company.objects.create(name=name, slug=slug, tax_id=ruc, legal_name=name.upper() + ' SAC')
    provision_company_access_defaults(company)
    company.refresh_from_db()
    return company

def make_user(company, username, caps):
    user = User.objects.create_user(username=username, password=password)
    role = CompanyRole.objects.create(company=company, name='Rol ' + username, slug=('rol-' + username).replace('_', '-'),
                                      capabilities=sorted(set(caps)))
    membership = Membership.objects.create(user=user, company=company, role='sales', is_active=True,
                                           branch_access_mode=Membership.ACCESS_MODE_ALL)
    MembershipRoleAssignment.objects.create(membership=membership, role=role, is_active=True)
    return user

def product_with_stock(company, branch, name):
    product = Product.objects.create(company=company, name=name, slug=name.lower().replace(' ', '-') + '-' + company.slug,
                                     price=Decimal(data['price']), inventory=0)
    row = inventory_services.get_or_create_branch_stock(branch, product)
    type(row).objects.filter(pk=row.pk).update(quantity=data['stock'])
    Product.objects.filter(pk=product.pk).update(inventory=data['stock'])
    return product

def series(company, environment):
    for kind, name in (('01', 'F001'), ('03', 'B001')):
        FiscalSeries.objects.create(company=company, document_type=kind, series=name, environment=environment)

def paid_web_order(company, branch, product):
    """A web checkout order, already paid, that asks for a factura and has none yet."""
    order = Order.objects.create(
        company=company, customer_name='CLIENTE PRUEBA SAC', document_type=Order.DocumentType.RUC,
        document_number='20000000001', receipt_type=Order.ReceiptType.FACTURA, total=Decimal('118.00'),
        discount_amount=Decimal('0.00'), subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'),
        tax_amount=Decimal('18.00'), tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN',
        status=Order.Status.PAID, paid=True, paid_at=timezone.now(), fulfillment_branch=branch)
    OrderItem.objects.create(order=order, product=product, quantity=1, price=Decimal('118.00'))
    return order

def p12(ruc):
    key_pem, cert_pem = ca_issued_pem(ruc)
    key = serialization.load_pem_private_key(key_pem, password=None)
    cert = x509.load_pem_x509_certificate(cert_pem)
    raw = pkcs12.serialize_key_and_certificates(b'cdt', key, cert, None,
                                                serialization.BestAvailableEncryption(data['p12'].encode()))
    return base64.b64encode(raw).decode()

active = IntegrationConfig.objects.filter(provider='sunat', company__isnull=True, slot='active').first()
ruc_a = data['ruc_a']
if active is not None:
    ruc_a = str(active.public.get('ruc') or '').strip() or ruc_a
    owners = Company.objects.filter(tax_id=ruc_a, is_active=True)
    if owners.exclude(slug__startswith='qafe-').exists():
        raise SystemExit('fiscal-env: la consola SUNAT de esta base es de una empresa que no es de esta prueba; '
                         'no se sustituye.')
    owners.update(is_active=False)            # earlier runs of this spec: one RUC, one issuer
ruc_b = '20' + str((int(ruc_a[2:]) + 1) % 1000000000).zfill(9)

with transaction.atomic():
    a = make_company(data['slug_a'], data['company_a'], ruc_a)
    b = make_company(data['slug_b'], data['company_b'], ruc_b)
    cashier = make_user(a, data['users']['cashier'], CAPS)
    make_user(b, data['users']['other'], CAPS)
    boss = make_user(a, data['prefix'] + '_jefe', CAPS + ['sales.discounts.apply'])
    branch_a, branch_b = a.default_inventory_branch, b.default_inventory_branch
    product_a = product_with_stock(a, branch_a, data['product'])
    product_b = product_with_stock(b, branch_b, data['product'] + ' B')
    series(a, 'beta')
    series(a, 'production')
    series(b, 'beta')
    made = []
    for _ in range(3):
        quote = quotes.create_quote(actor=cashier, company=a, data={
            'branch': branch_a.pk, 'items': [{'product': product_a.pk, 'quantity': 1}],
            'customer_name': 'Cliente Prueba', 'conditions': 'Pago al contado.'})
        quote = quotes.approve_quote(actor=boss, company=a, quote=quote)
        made.append({'id': quote.pk, 'label': quote.label})
    order_a = paid_web_order(a, branch_a, product_a)
    order_a2 = paid_web_order(a, branch_a, product_a)
    order_b = paid_web_order(b, branch_b, product_b)

# The installation's SUNAT console, ACTIVE in BETA, through the console's own services. A previous run may have left
# it in PRODUCCIÓN (its afterAll did not run): the switch back is what the spec's own switches write, so that the
# console's guard («no se vuelve a BETA con comprobantes de producción») is not what greets the next run.
if active is not None and active.public.get('environment') != 'beta':
    active.public = {**active.public, 'environment': 'beta'}
    active.save(update_fields=['public'])
master = User.objects.create_superuser(data['prefix'] + '_master', '', password)
provider = registry.get('sunat')
current = service.row('sunat', None, 'draft')
service.save_draft(provider, None, actor=master, version=current.version if current else None,
                   public={'environment': 'beta', 'ruc': ruc_a, 'sol_user': 'MODDATOS'},
                   secrets={'sol_password': data['sol'], 'certificate_p12': p12(ruc_a),
                            'certificate_password': data['p12']})
outcome = service.test(provider, None, actor=master)
if outcome.get('status') != 'ok':
    raise SystemExit('fiscal-env: la prueba de la consola no pasó: ' + str(outcome.get('status')))
draft = service.row('sunat', None, 'draft')
word = service.describe(provider)['draft']['activation_confirmation']['word']
service.activate(provider, None, actor=master, version=draft.version, payload={'confirm': word})

out({'rucA': ruc_a, 'rucB': ruc_b, 'a': {'company': a.pk, 'branch': branch_a.pk, 'product': product_a.pk, 'quotes': made, 'order': order_a.pk, 'order2': order_a2.pk},
     'b': {'company': b.pk, 'branch': branch_b.pk, 'product': product_b.pk, 'order': order_b.pk}})
`, {
    users: USERS, password: PASSWORD, prefix, slug_a: SLUG_A, slug_b: SLUG_B, company_a: COMPANY_A,
    company_b: COMPANY_B, ruc_a: FRESH_RUC_A, product: PRODUCT, price: PRICE, stock: STOCK,
    sol: `sol-${RUN}-NoEsReal`, p12: `p12-${RUN}-NoEsReal`,
  });
}

/**
 * Lo que deja confirmado un MASTER al cambiar el modo de la consola: sólo el ambiente de la fila activa. Devuelve el
 * ambiente que el servidor resuelve ahora para la empresa A (o el motivo por el que no puede).
 */
export function ambiente(environment: "beta" | "production"): string {
  return shell<string>(`
from store import fiscal_config
from store.models import Company, IntegrationConfig
row = IntegrationConfig.objects.get(provider='sunat', company__isnull=True, slot='active')
row.public = {**row.public, 'environment': data['environment']}
row.save(update_fields=['public'])
try:
    out(fiscal_config.resolve_environment(Company.objects.get(slug=data['slug_a'])))
except fiscal_config.FiscalConfigError as exc:
    out('error: ' + str(exc))
`, { environment, slug_a: SLUG_A });
}

export type FiscalState = {
  orders: number;
  documents: { series: string; number: number; environment: string; order: number }[];
  numbers: Record<string, number>;
  stock: number;
  quotes: Record<string, string>;
  order: { status: string; paid: boolean; total: string; items: number; documents: number };
  orderB: { status: string; paid: boolean; documents: number };
  refusals: number;
  refusalsB: number;
  attempts: number;
  otherOrders: number;
};

/** Sólo lectura: lo que hay escrito de la corrida. */
export function estadoFiscal(): FiscalState {
  return shell<FiscalState>(`
from store.models import (
    AdminAuditLog, BranchStock, FiscalDocument, FiscalSeries, FiscalSubmissionAttempt, Order, SalesChannel, SalesQuote,
)
from store.models import Company
a, b = Company.objects.get(slug=data['slug_a']), Company.objects.get(slug=data['slug_b'])
order = Order.objects.get(pk=data['order'], company=a)
order_b = Order.objects.get(pk=data['order_b'], company=b)
docs = FiscalDocument.objects.filter(company__in=[a, b]).order_by('pk')
out({
    'orders': Order.objects.filter(company=a, sales_channel=SalesChannel.POS).count(),
    'otherOrders': Order.objects.filter(company=b, sales_channel=SalesChannel.POS).count(),
    'documents': [{'series': d.series, 'number': d.number, 'environment': d.environment, 'order': d.order_id}
                  for d in docs],
    'numbers': {f'{s.company.slug == data["slug_a"] and "A" or "B"}:{s.series}:{s.environment}': s.next_number
                for s in FiscalSeries.objects.filter(company__in=[a, b]).select_related('company')},
    'stock': BranchStock.objects.get(branch=a.default_inventory_branch, product_id=data['product']).quantity,
    'quotes': {str(q.pk): q.status for q in SalesQuote.objects.filter(company=a)},
    'order': {'status': order.status, 'paid': order.paid, 'total': str(order.total), 'items': order.items.count(),
              'documents': docs.filter(order=order).count()},
    'orderB': {'status': order_b.status, 'paid': order_b.paid, 'documents': docs.filter(order=order_b).count()},
    'refusals': AdminAuditLog.objects.filter(company=a, action='fiscal_issue_refused').count(),
    'refusalsB': AdminAuditLog.objects.filter(company=b, action='fiscal_issue_refused').count(),
    'attempts': FiscalSubmissionAttempt.objects.filter(document__company__in=[a, b]).count(),
})
`, { slug_a: SLUG_A, slug_b: SLUG_B, order: 0, ...lastSeed() });
}

let seeded: FiscalSeed | null = null;
function lastSeed() {
  return seeded ? { order: seeded.a.order, order_b: seeded.b.order, product: seeded.a.product } : {};
}
export function recordar(seed: FiscalSeed) { seeded = seed; }

/** Usuarios y empresas de la corrida desactivados; la consola, en BETA y apagada. Lo fiscal no se borra (lo protege la base). */
export function limpiarFiscal(): { users: number; companies: number } {
  return shell(`
from django.contrib.auth import get_user_model
from store.models import Company, IntegrationConfig
IntegrationConfig.objects.filter(provider='sunat', company__isnull=True, slot='active').update(enabled=False)
for row in IntegrationConfig.objects.filter(provider='sunat', company__isnull=True):
    row.public = {**row.public, 'environment': 'beta'}
    row.save(update_fields=['public'])
out({'users': get_user_model().objects.filter(username__startswith=data['prefix']).update(is_active=False),
     'companies': Company.objects.filter(slug__in=[data['slug_a'], data['slug_b']]).update(is_active=False)})
`, { prefix, slug_a: SLUG_A, slug_b: SLUG_B });
}

export const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3002";
export const DESKTOP = { width: 1280, height: 800 };

/** Entra por la API (la misma ruta que la pantalla); el límite es 5/min por dirección y aquí entran dos personas. */
export async function login(browser: Browser, who: Who): Promise<BrowserContext> {
  for (let attempt = 0; ; attempt++) {
    const context = await browser.newContext({ viewport: DESKTOP, baseURL: BASE_URL });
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
