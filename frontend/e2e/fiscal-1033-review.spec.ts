import { test, expect, type Browser, type BrowserContext } from "@playwright/test";
import { RUN, apiBase, call, shell } from "./inventory-first-support";

/**
 * SUNAT 1033 — la revisión administrativa en navegador real (Chromium y WebKit), Next real y Django real sobre una
 * base local desechable (docs/adr-fiscal-1033-review.md). SIN SUNAT: nada se envía ni se consulta.
 *
 *   E2E_BACKEND_DIR=<backend> E2E_BASE_URL=http://localhost:3002 E2E_API_BASE=http://127.0.0.1:8100/api \
 *     npx playwright test e2e/fiscal-1033-review.spec.ts
 *
 * La siembra es sintética y propia de la corrida: una empresa con RUC inventado, un pedido web pagado con su factura
 * F001 de BETA en «envío con resultado incierto» y un intento que SUNAT contestó 1033. Se crea por la base (no se
 * firma ni se envía nada), un MASTER y una persona con `sales.fiscal.view`.
 *
 *   1  El MASTER registra la revisión: «Guardar» espera el identificador exacto; queda el historial; el comprobante
 *      no cambia (estado, número, intentos) y la evidencia guarda su SHA-256.
 *   2  Quien sólo ve comprobantes recibe el RESUMEN (P3): sin contador, sin notas, sin evidencias; no puede registrar
 *      (403) ni descargar (403).
 */

const PASSWORD = "Qae-1033-2026!";
const prefix = `qa1033_${RUN.toLowerCase()}`;
const MASTER = `${prefix}_master`;
const VIEWER = `${prefix}_ver`;
const PDF = Buffer.from("%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");

type Seed = { company: number; order: number; document: number; identifier: string };
let seed: Seed;
const sessions: BrowserContext[] = [];

function sembrar(): Seed {
  return shell<Seed>(`
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from store.company_provisioning import provision_company_access_defaults
from store.models import (
    Company, CompanyRole, FiscalDocument, FiscalSeries, FiscalSubmissionAttempt, Membership,
    MembershipRoleAssignment, Order, OrderItem, Product,
)
User = get_user_model()
ruc = '20' + str(int(timezone.now().timestamp() * 1000))[-9:]
with transaction.atomic():
    company = Company.objects.create(name='Fiscal 1033 ' + data['run'], slug=data['slug'], tax_id=ruc,
                                     legal_name='FISCAL 1033 ' + data['run'] + ' SAC')
    provision_company_access_defaults(company)
    company.refresh_from_db()
    branch = company.default_inventory_branch
    User.objects.create_superuser(data['master'], '', data['password'])
    viewer = User.objects.create_user(username=data['viewer'], password=data['password'])
    role = CompanyRole.objects.create(company=company, name='Ver ' + data['viewer'], slug='ver-' + data['slug'],
                                      capabilities=['company.view', 'sales.orders.view', 'sales.fiscal.view'])
    membership = Membership.objects.create(user=viewer, company=company, role='sales', is_active=True,
                                           branch_access_mode=Membership.ACCESS_MODE_ALL)
    MembershipRoleAssignment.objects.create(membership=membership, role=role, is_active=True)
    product = Product.objects.create(company=company, name='Articulo 1033 ' + data['run'],
                                     slug='articulo-1033-' + data['slug'], price=Decimal('118.00'), inventory=0)
    series = FiscalSeries.objects.create(company=company, document_type='01', series='F001', environment='beta')
    order = Order.objects.create(
        company=company, customer_name='CLIENTE PRUEBA SAC', document_type=Order.DocumentType.RUC,
        document_number='20000000001', receipt_type=Order.ReceiptType.FACTURA, total=Decimal('118.00'),
        discount_amount=Decimal('0.00'), subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'),
        tax_amount=Decimal('18.00'), tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN',
        status=Order.Status.PAID, paid=True, paid_at=timezone.now(), fulfillment_branch=branch)
    OrderItem.objects.create(order=order, product=product, quantity=1, price=Decimal('118.00'))
    document = FiscalDocument.objects.create(
        order=order, company=company, series_ref=series, document_type='01', series='F001', number=1,
        issued_at=timezone.now(), environment='beta', issuer_tax_id=ruc, issuer_legal_name=company.legal_name,
        customer_doc_type='6', customer_doc_number='20000000001', customer_legal_name='CLIENTE PRUEBA SAC',
        taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'), total=Decimal('118.00'),
        tax_rate=Decimal('0.18'), status='submission_unknown')
    FiscalSeries.objects.filter(pk=series.pk).update(next_number=2)
    FiscalSubmissionAttempt.objects.create(
        document=document, attempt_number=1, environment='beta', started_at=timezone.now(),
        finished_at=timezone.now(), result='unknown_response', response_code='1033',
        safe_message='El comprobante fue registrado previamente con otros datos')
out({'company': company.pk, 'order': order.pk, 'document': document.pk, 'identifier': document.document_id})
`, { run: RUN, slug: `qa1033-${RUN.toLowerCase()}`, master: MASTER, viewer: VIEWER, password: PASSWORD });
}

type State = { status: string; number: number; next: number; attempts: number; reviews: number;
  evidence: { id: number; size: number; sha_ok: boolean }[] };

function estado(): State {
  return shell<State>(`
import hashlib
from store import evidence_storage
from store.models import FiscalAdministrativeReviewEvidence, FiscalDocument, FiscalSeries
document = FiscalDocument.objects.get(pk=data['document'])
rows = FiscalAdministrativeReviewEvidence.objects.filter(review__document=document)
def ok(row):
    with evidence_storage.open_stream(row.storage_key) as stream:
        return hashlib.sha256(stream.read()).hexdigest() == row.sha256
out({'status': document.status, 'number': document.number,
     'next': FiscalSeries.objects.get(pk=document.series_ref_id).next_number,
     'attempts': document.attempts.count(), 'reviews': document.administrative_reviews.count(),
     'evidence': [{'id': row.pk, 'size': row.byte_size, 'sha_ok': ok(row)} for row in rows]})
`, { document: seed.document });
}

function limpiar() {
  shell(`
from django.contrib.auth import get_user_model
from store.models import Company
get_user_model().objects.filter(username__startswith=data['prefix']).update(is_active=False)
Company.objects.filter(slug=data['slug']).update(is_active=False)
out(True)
`, { prefix, slug: `qa1033-${RUN.toLowerCase()}` });
}

/**
 * Entra por la API. El límite de inicio de sesión es 5/min por dirección y en CI este trabajo inicia antes otras
 * sesiones (fiscal-env, en dos navegadores): ante un 429 se espera a que pase el minuto, como `fiscal-env-support`.
 * No se toca el límite.
 */
async function login(browser: Browser, username: string): Promise<BrowserContext> {
  let context: BrowserContext;
  for (let attempt = 0; ; attempt++) {
    context = await browser.newContext({ viewport: { width: 1280, height: 900 },
      baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3002" });
    const res = await context.request.post(`${apiBase()}/auth/login/`, { data: { username, password: PASSWORD } });
    if (res.status() === 200) break;
    await context.close();
    expect(res.status() === 429 && attempt < 2, `inicio de sesión de ${username}: ${res.status()}`).toBe(true);
    await new Promise((resolve) => setTimeout(resolve, 62_000));
  }
  await context.request.get(`${apiBase()}/auth/csrf/`);
  // The MASTER belongs to no company: the panel's selector is what names it (`withSelectedCompany`).
  await context.addInitScript((company) => {
    try { window.localStorage.setItem("internal-selected-company", String(company)); } catch { /* sin almacenamiento */ }
  }, seed.company);
  sessions.push(context);
  return context;
}

test.describe("SUNAT 1033 · revisión administrativa", () => {
  test.describe.configure({ mode: "serial" });
  test.setTimeout(180_000);

  test.beforeAll(() => { seed = sembrar(); });
  test.afterAll(async () => {
    for (const context of sessions) await context.close();
    limpiar();
  });

  test("1 · el MASTER registra la revisión; el comprobante no cambia", async ({ browser }) => {
    const before = estado();
    expect(before).toMatchObject({ status: "submission_unknown", attempts: 1, reviews: 0 });
    const context = await login(browser, MASTER);
    const page = await context.newPage();
    await page.goto(`/admin/orders/${seed.order}`, { waitUntil: "domcontentloaded" });

    const panel = page.getByTestId("fiscal-administrative-review");
    await expect(panel, "el panel de la revisión no apareció").toBeVisible({ timeout: 90_000 });
    await expect(panel).toContainText("no es una aceptación ni un rechazo ante SUNAT");
    await panel.getByRole("button", { name: "Registrar revisión administrativa (1033)" }).click();
    await panel.getByLabel("SUNAT tiene otro comprobante con este número").check();
    await panel.getByLabel("Contador (nombre)").fill("CPC Prueba 1033");
    await panel.getByLabel(/Qué se verificó en el portal de SUNAT/).fill("Consulta de validez: otro importe.");
    await panel.getByLabel(/Evidencias/).setInputFiles({ name: "consulta.pdf", mimeType: "application/pdf", buffer: PDF });

    const save = panel.getByRole("button", { name: "Guardar revisión administrativa" });
    const confirm = panel.getByLabel(new RegExp(`Escribe ${seed.identifier} para confirmar`));
    await confirm.fill(seed.identifier.toLowerCase());
    await expect(save).toBeDisabled();
    await confirm.fill(seed.identifier);
    await expect(save).toBeEnabled();
    await save.click();

    await expect(panel.getByText("Revisión 1", { exact: true })).toBeVisible({ timeout: 30_000 });
    await expect(panel).toContainText("CPC Prueba 1033");
    await expect(panel.getByRole("button", { name: /Descargar evidencia 1/ })).toBeVisible();
    // Still uncertain: no send, no retry.
    await expect(page.getByRole("button", { name: "Enviar a SUNAT" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Reintentar el mismo comprobante" })).toHaveCount(0);

    const after = estado();
    expect(after.status, "la revisión no cambia el estado").toBe("submission_unknown");
    expect(after.number).toBe(before.number);
    expect(after.next, "no libera ni gasta correlativo").toBe(before.next);
    expect(after.attempts, "no hay envío").toBe(1);
    expect(after.reviews).toBe(1);
    expect(after.evidence.map(({ size, sha_ok }) => ({ size, sha_ok }))).toEqual([{ size: PDF.length, sha_ok: true }]);
  });

  test("2 · quien sólo ve comprobantes recibe el resumen, sin datos del contador", async ({ browser }) => {
    const context = await login(browser, VIEWER);
    const page = await context.newPage();
    await page.goto(`/admin/orders/${seed.order}`, { waitUntil: "domcontentloaded" });

    const summary = page.getByTestId("fiscal-review-summary");
    await expect(summary, "el resumen no apareció").toBeVisible({ timeout: 90_000 });
    await expect(summary).toContainText("1033 — revisión administrativa registrada el");
    await expect(summary).toContainText("SUNAT tiene otro comprobante con este número");
    const panel = page.getByTestId("fiscal-administrative-review");
    await expect(panel).not.toContainText("CPC Prueba 1033");
    await expect(panel).not.toContainText("otro importe");
    await expect(panel.getByRole("button", { name: "Registrar revisión administrativa (1033)" })).toHaveCount(0);
    await expect(panel.getByRole("button", { name: /Descargar evidencia/ })).toHaveCount(0);

    // The server, not the screen: no history in the payload, no recording, no download.
    const listing = await call<Record<string, unknown>>(context.request, "GET",
      `/admin/fiscal-documents/${seed.document}/administrative-reviews/`);
    expect(listing.status).toBe(200);
    expect(Object.keys(listing.body).sort()).toEqual(
      ["applies", "can_download_evidence", "can_record", "identifier", "notice", "summary"]);
    expect(JSON.stringify(listing.body)).not.toContain("CPC Prueba 1033");
    const recorded = await call(context.request, "POST",
      `/admin/fiscal-documents/${seed.document}/administrative-reviews/`,
      { confirm: seed.identifier, outcome: "inconclusive", accountant_name: "x", portal_result: "y" });
    expect(recorded.status).toBe(403);
    // The REAL evidence of scenario 1: refused because of who asks, not because it does not exist.
    const [evidence] = estado().evidence;
    expect(evidence, "el escenario 1 dejó una evidencia").toBeTruthy();
    const download = await call(context.request, "GET",
      `/admin/fiscal-documents/${seed.document}/administrative-reviews/evidence/${evidence.id}/`);
    expect(download.status).toBe(403);
    expect(estado().reviews).toBe(1);
  });
});
