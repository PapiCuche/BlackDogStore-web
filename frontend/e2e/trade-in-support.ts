import { expect, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { RUN, TAG, apiBase, shell } from "./inventory-first-support";

/**
 * TRADE-IN VALUATION PRO · fase 8 — apoyo de `trade-in.spec.ts` (docs/adr-trade-in-valuation.md §11 fila 8).
 *
 * Todo es SINTÉTICO y propio de la corrida: dos empresas nuevas (A, la de la prueba; B, la ajena), sus usuarios con
 * capacidades explícitas, una impresora de tickets, un tarifario, reglas y una fuente de verificación. Nada sale de la
 * tienda piloto ni de la base de desarrollo: la especificación corre igual sobre una base recién migrada (es lo que
 * hace el CI) que sobre la copia de desarrollo de AGENTS.md §6. Los IMEI son inventados, con el prefijo «00» que la
 * GSMA reserva a equipos de prueba y dígito de control Luhn válido (`testImei()`); el cliente es un nombre inventado,
 * sin documento ni contacto.
 *
 * El backend se toca con `manage.py shell` (la guarda de `inventory-first-support`: sólo una base local desechable).
 * Las empresas, usuarios, roles, la impresora y el cliente se crean con el ORM, como en las demás siembras; TODO lo de
 * parte de pago (tarifario, reglas, fuente, comprobación, evaluación y cotización) pasa por los servicios de la
 * aplicación, nunca escribiendo esas filas a mano: la cotización vencida se emite con un instante pasado
 * (`issue(now=…)`), exactamente como si el reloj hubiera corrido; el cron no pasa.
 *
 * LO QUE PERSISTE: las dos empresas y sus filas de parte de pago (una cotización, su evaluación y su papel no se
 * borran: los protege la base). `limpiar()` desactiva los usuarios, las dos empresas y las entradas del tarifario; una
 * empresa desactivada deja de tener página pública (404) y nadie entra con esos usuarios.
 */

export const PASSWORD = "Qae-Parte-2026!";
const prefix = `qati_${RUN.toLowerCase()}`;
export const USERS = {
  valuer: `${prefix}_val`,     // ver + valorizar + aprobar (sin approve_own) + buscar clientes
  approver: `${prefix}_apr`,   // ver + aprobar + ver tarifario (estimados internos)
  reader: `${prefix}_lee`,     // sólo ver
  nobody: `${prefix}_sin`,     // ninguna capacidad de parte de pago
  other: `${prefix}_otr`,      // la empresa B: ver + valorizar + aprobar
} as const;
export type Who = keyof typeof USERS;

export const SLUG_A = `qati-a-${RUN.toLowerCase()}`;
export const SLUG_B = `qati-b-${RUN.toLowerCase()}`;
export const COMPANY_A = `Parte de pago A ${TAG}`;
export const COMPANY_B = `Parte de pago B ${TAG}`;
/** El equipo del tarifario: una marca inventada con la marca de la corrida (nunca un fabricante real). */
export const BRAND = `Marca${TAG}`;
export const MODEL = "Modelo Prueba 12";
export const CAPACITY = "128 GB";
export const PRINTER = `Ticketera ${TAG}`;
export const CUSTOMER_LAST = `Prueba${TAG}`;
export const SOURCE = `Fuente oficial ${TAG}`;
export const BASE = "1000.00";
export const MAXIMUM = "1200.00";
/** Estimados internos: nunca en papel, página pública ni para quien no tiene `tariff.view`. */
export const INTERNAL = { refurbishment: "111.11", resale: "1777.77", margin: "222.22" };

/**
 * Un IMEI de PRUEBA: el prefijo «00» (organismo de asignación reservado por la GSMA a equipos de prueba), 11 dígitos
 * propios de la corrida y el dígito de control Luhn: un número de prueba, no el de un equipo comercial.
 */
export function testImei(seed: number): string {
  const body = `001${String(Date.now()).slice(-7)}${String(seed).padStart(4, "0")}`;
  let total = 0;
  for (let index = 0; index < body.length; index += 1) {
    let digit = Number(body[body.length - 1 - index]);
    if (index % 2 === 0) { digit *= 2; if (digit > 9) digit -= 9; }
    total += digit;
  }
  return body + String((10 - (total % 10)) % 10);
}

/** IMEI de prueba de la corrida: uno por equipo que se registra en pantalla. */
export const IMEIS = {
  happy: testImei(8101),
  blocked: testImei(8102),
  mobile: testImei(8103),
};

export type TradeInSeed = {
  a: { company: number; branch: number; branchName: string; entry: number };
  b: { company: number; quote: number; number: string; path: string };
  expired: { quote: number; number: string; path: string; validUntil: string };
};

/**
 * Las dos empresas y lo que la prueba necesita de cada una. La empresa A tiene además una cotización ya emitida hace
 * 100 horas (con la vigencia por omisión de 96 h, venció hace 4 h y el cron no la estampó: VENCIDA derivada); la B, una
 * cotización emitida y vigente, para pedirla desde A.
 */
export function sembrarParteDePago(): TradeInSeed {
  return shell<TradeInSeed>(`
from datetime import timedelta
from urllib.parse import urlparse
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from store import trade_in_assessment as assessments
from store import trade_in_eligibility as eligibility
from store import trade_in_quote as quotes
from store import trade_in_quote_public as public
from store import trade_in_rules as rules
from store import trade_in_tariff as tariff
from store.company_provisioning import provision_company_access_defaults
from store.models import (
    Company, CompanyRole, Customer, Membership, MembershipRoleAssignment, Printer,
)
User = get_user_model()
VIEW, VALUE, APPROVE = 'sales.tradein.view', 'sales.tradein.value', 'sales.tradein.approve'
T_ALL = ['sales.tradein.tariff.view', 'sales.tradein.tariff.manage', 'sales.tradein.tariff.approve']
tag, users, password = data['tag'], data['users'], data['password']

def make_company(slug, name):
    company = Company.objects.create(name=name, slug=slug)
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

def world(company, *, valuer):
    """Tariff, rules, a verification source, a ticket printer and a customer: everything through the services."""
    branch = company.default_inventory_branch
    manager = make_user(company, data['prefix'] + '_tar_' + str(company.pk), ['company.view', *T_ALL])
    boss = make_user(company, data['prefix'] + '_jef_' + str(company.pk), ['company.view', *T_ALL])
    entry, version = tariff.create_entry(actor=manager, company=company, data={
        'brand': data['brand'], 'model_name': data['model'], 'capacity': data['capacity'],
        'base_reception_value': data['base'], 'max_reception_value': data['maximum'],
        'refurbishment_cost': data['internal']['refurbishment'], 'resale_value': data['internal']['resale'],
        'target_margin': data['internal']['margin']})
    tariff.approve_version(actor=boss, company=company, version=version)
    cosmetic = rules.create_group(actor=manager, company=company, data={'kind': 'cosmetic', 'name': 'Estética'})
    battery = rules.create_group(actor=manager, company=company, data={'kind': 'battery', 'name': 'Batería'})
    screen = rules.create_factor(actor=manager, company=company, data={
        'group': cosmetic.pk, 'label': 'Pantalla', 'code': 'pantalla', 'input': 'check', 'component': 'pantalla'})
    health = rules.create_factor(actor=manager, company=company, data={
        'group': battery.pk, 'label': 'Salud de batería', 'code': 'bateria', 'input': 'percent'})
    draft = rules.create_draft(actor=manager, company=company, data={'empty': True})
    rules.add_rule(actor=manager, company=company, version=draft, data={
        'factor': screen.pk, 'when_outcome': 'detail', 'effect': 'percent', 'percent': '10'})
    rules.add_rule(actor=manager, company=company, version=draft, data={
        'factor': screen.pk, 'when_outcome': 'not_working', 'effect': 'requires_approval'})
    rules.add_rule(actor=manager, company=company, version=draft, data={
        'factor': health.pk, 'when_percent_lt': '80', 'effect': 'fixed', 'amount': '50.00'})
    rules.propose(actor=manager, company=company, version=draft, data={})
    rules.approve(actor=boss, company=company, version=draft)
    source = eligibility.save_source(actor=manager, company=company, data={
        'name': data['source'], 'url': 'https://consulta.example.org', 'identifier': 'imei'})
    Printer.objects.create(company=company, branch=branch, name=data['printer'], connection='local_queue',
                           role='ticket', is_active=True, auto_print=True)
    customer = Customer.objects.create(company=company, first_name='Cliente', last_name=data['customer_last'])
    return branch, entry, source, customer

def issued_quote(company, branch, valuer, entry, source, customer, imei_value, *, issued_at=None):
    """A clean device valued with no deductions (APTO), quoted and issued: the services, step by step."""
    check = eligibility.create_check(actor=valuer, company=company, data={'branch': branch.pk, 'imei': imei_value})
    for code in eligibility.due_blockers(check):
        if code not in eligibility.COMPUTED:
            eligibility.answer_blocker(actor=valuer, company=company, check=check,
                                       data={'code': code, 'answer': 'clear'})
    eligibility.record_identity(actor=valuer, company=company, check=check,
                                data={'slot': 'imei', 'result': 'no_report', 'source': source.pk})
    assessment = assessments.create_assessment(actor=valuer, company=company, data={
        'device_check': check.pk, 'tariff_entry': entry.pk, 'customer': customer.pk})
    assessments.set_answers(actor=valuer, company=company, assessment=assessment,
                            data={'answers': {'pantalla': 'works', 'bateria': '95'}})
    assessment = assessments.calculate(actor=valuer, company=company, assessment=assessment)
    quote = quotes.generate(actor=valuer, company=company, assessment=assessment)
    return quotes.issue(actor=valuer, company=company, quote=quote, now=issued_at)

with transaction.atomic():
    a = make_company(data['slug_a'], data['company_a'])
    b = make_company(data['slug_b'], data['company_b'])
    # The valuer also holds 'approve' (not 'approve_own'): what stops them approving their own quote is the four-eyes
    # rule ('own_change'), not a missing capability.
    valuer = make_user(a, users['valuer'], ['company.view', VIEW, VALUE, APPROVE, 'service.customers.view'])
    make_user(a, users['approver'], ['company.view', VIEW, APPROVE, 'sales.tradein.tariff.view'])
    make_user(a, users['reader'], ['company.view', VIEW])
    make_user(a, users['nobody'], ['company.view', 'sales.quotes.view'])
    outsider = make_user(b, users['other'], ['company.view', VIEW, VALUE, APPROVE])
    branch_a, entry_a, source_a, customer_a = world(a, valuer=valuer)
    branch_b, entry_b, source_b, customer_b = world(b, valuer=outsider)
    expired = issued_quote(a, branch_a, valuer, entry_a, source_a, customer_a, data['imei_expired'],
                           issued_at=timezone.now() - timedelta(hours=100))
    foreign = issued_quote(b, branch_b, outsider, entry_b, source_b, customer_b, data['imei_foreign'])

out({
    'a': {'company': a.pk, 'branch': branch_a.pk, 'branchName': branch_a.name, 'entry': entry_a.pk},
    'b': {'company': b.pk, 'quote': foreign.pk, 'number': foreign.label, 'path': urlparse(public.url_for(foreign)).path},
    'expired': {'quote': expired.pk, 'number': expired.label, 'path': urlparse(public.url_for(expired)).path,
                'validUntil': quotes.display_valid_until(a, expired)},
})
`, {
    users: USERS, password: PASSWORD, prefix, slug_a: SLUG_A, slug_b: SLUG_B, company_a: COMPANY_A, company_b: COMPANY_B,
    brand: BRAND, model: MODEL, capacity: CAPACITY, base: BASE, maximum: MAXIMUM, internal: INTERNAL, printer: PRINTER,
    customer_last: CUSTOMER_LAST, source: SOURCE, imei_expired: testImei(8104), imei_foreign: testImei(8105),
  });
}

/** Lo que dejó escrito una cotización de la empresa A: sus trabajos de impresión y su estado guardado (sólo lectura). */
export function estadoCotizacion(quote: number): { jobs: number; keys: number; stored: string } {
  return shell(`
from store.models import PrintJob, TradeInQuote
q = TradeInQuote.objects.get(pk=data['quote'], company__slug=data['slug_a'])
jobs = PrintJob.objects.filter(trade_in_quote=q)
out({'jobs': jobs.count(), 'keys': jobs.values('idempotency_key').distinct().count(), 'stored': q.status})
`, { quote, slug_a: SLUG_A });
}

/** La evaluación y la comprobación del equipo registrado con `last4` en la empresa A (sólo lectura). */
export function evaluacionDe(last4: string): { assessment: number; status: string; computed: string | null; offered: string | null; check: string; quotes: number } {
  return shell(`
from store.models import TradeInAssessment
row = (TradeInAssessment.objects.filter(company__slug=data['slug_a'], device_check__imei_last4=data['last4'])
       .select_related('device_check').order_by('-pk').first())
out({'assessment': row.pk, 'status': row.status, 'computed': row.computed_value, 'offered': row.offered_value,
     'check': row.device_check.status, 'quotes': row.quotes.count()})
`, { last4, slug_a: SLUG_A });
}

/** Usuarios, empresas y tarifario de la corrida, desactivados (ver «LO QUE PERSISTE»). */
export function limpiarParteDePago(): { users: number; companies: number; entries: number } {
  return shell(`
from django.contrib.auth import get_user_model
from store.models import Company, TradeInTariffEntry
companies = Company.objects.filter(slug__in=[data['slug_a'], data['slug_b']])
out({'users': get_user_model().objects.filter(username__startswith=data['prefix']).update(is_active=False),
     'entries': TradeInTariffEntry.objects.filter(company__in=companies).update(is_active=False),
     'companies': companies.update(is_active=False)})
`, { prefix, slug_a: SLUG_A, slug_b: SLUG_B });
}

// ── Sesiones ───────────────────────────────────────────────────────────────────────────────────────────────────

export const DESKTOP = { width: 1280, height: 800 };
export const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3002";

/**
 * Entra por la API (la misma ruta que la pantalla) y devuelve un contexto con la sesión y su CSRF. El límite de
 * inicios de sesión es 5/min por dirección y la especificación usa justo cinco personas, una vez cada una: una
 * segunda pasada dentro del mismo minuto (otro navegador, `--repeat-each`) toca el límite y espera 62 s.
 */
export async function login(browser: Browser, who: Who, viewport = DESKTOP): Promise<BrowserContext> {
  for (let attempt = 0; ; attempt++) {
    const context = await browser.newContext({ viewport, baseURL: BASE_URL });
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

/**
 * WebKit, con el build de producción, informa como error de la página cada precarga RSC de un enlace de Next
 * (`…?_rsc=…`) que una navegación cancela («… due to access control checks.»). Es del enrutador de Next al salir de
 * una página, no de estas pantallas, y Chromium no lo hace: sólo ESE mensaje exacto se deja fuera.
 */
const CANCELLED_PREFETCH = /\?_rsc=[\w-]+ due to access control checks\.$/;

/** Una página nueva que deja constancia de cualquier error de JavaScript de la pantalla. */
export async function pageOf(context: BrowserContext, errors: string[], who: string): Promise<Page> {
  const page = await context.newPage();
  page.on("pageerror", (error) => {
    if (!CANCELLED_PREFETCH.test(error.message)) errors.push(`${who}: ${error.message}`);
  });
  return page;
}

/** Sin desborde horizontal de la página (AGENTS.md §7): lo ancho se desplaza en su propio contenedor. */
export async function expectNoPageOverflow(page: Page, where: string) {
  const { over, culprits } = await page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    const found: string[] = [];
    document.querySelectorAll("body *").forEach((el) => {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 1 || rect.right <= width + 1 || found.length >= 6) return;
      // Inside a container that scrolls on its own (the stepper, a wide table) it is not the page overflowing.
      let parent = el.parentElement;
      while (parent && parent !== document.body) {
        const style = getComputedStyle(parent);
        if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) return;
        parent = parent.parentElement;
      }
      if (el.closest(".sr-only")) return;
      found.push(`${el.tagName.toLowerCase()}.${String(el.className).slice(0, 60)} → ${Math.round(rect.right)}`);
    });
    return { over: document.documentElement.scrollWidth - document.documentElement.clientWidth, culprits: found };
  });
  expect(over, `desborde horizontal en ${where}: ${culprits.join(" | ")}`).toBeLessThanOrEqual(1);
  expect(culprits, `elementos fuera del ancho en ${where}`).toEqual([]);
}
