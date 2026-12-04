import { test, expect, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { call } from "./inventory-first-support";
import {
  COMPANY_A, PRICE, PRODUCT, ambiente, estadoFiscal, limpiarFiscal, login, recordar, sembrarFiscal,
  type FiscalSeed, type FiscalState, type Who,
} from "./fiscal-env-support";

/**
 * SUNAT C3b · D3 — el ambiente de SUNAT confirmado es el único en que sale un comprobante, en navegador real
 * (Chromium y WebKit), Next real y Django real sobre una base local desechable. SIN SUNAT: nada se envía (ver
 * `fiscal-env-support.ts`), y al final se comprueba que no hay ningún intento de envío.
 *
 *   E2E_BACKEND_DIR=<backend> E2E_BASE_URL=http://localhost:3002 E2E_API_BASE=http://127.0.0.1:8100/api \
 *     npx playwright test e2e/fiscal-env.spec.ts
 *
 * El servidor necesita FISCAL_PRODUCTION_ENABLED=1, FISCAL_CONSULT_ENABLED=1 y APP_CONFIG_ENCRYPTION_KEY (la misma que
 * la siembra), como `.github/workflows/e2e-fiscal-env.yml`.
 *
 * Escenarios (seriales; dos personas, cada una entra una vez):
 *   1  Caja: BETA→PRODUCCIÓN entre la confirmación y el cobro → 409 entendible, nada escrito (venta, número, stock);
 *      la pantalla muestra el ambiente nuevo y el segundo cobro sale en PRODUCCIÓN. Repetir la petición con la misma
 *      clave (ya en BETA) devuelve la MISMA venta y el mismo comprobante. Luego PRODUCCIÓN→BETA, igual.
 *   2  Conversión de cotizaciones, en los dos sentidos: 409, la cotización sigue aprobada, y el segundo intento
 *      convierte en el ambiente mostrado.
 *   3  «Emitir» sobre un pedido web ya pagado: empresa, RUC, ambiente, tipo y serie a la vista; en PRODUCCIÓN la
 *      emisión real se confirma; un cambio en cualquier sentido es 409 y el pedido pagado queda intacto; reintentar
 *      devuelve el mismo comprobante.
 *   4  Otra empresa: no ve ni emite lo de A, y la consola de A no le da documento, número ni ambiente.
 *   5  Decisiones del propietario (2026-11-30): sin ambiente no se emite, en BETA ni en PRODUCCIÓN (caja, conversión
 *      y «Emitir»); en PRODUCCIÓN la emisión real se confirma; la nota de venta interna no lo necesita; tras la
 *      negativa, la misma clave con el ambiente vende UNA vez y reintentar devuelve lo mismo.
 *   6  Correlativos: sin duplicados, contiguos por serie y ambiente; ningún intento de envío a SUNAT.
 *
 * En PRODUCCIÓN la caja y «Convertir en venta» piden marcar «Confirmo la emisión REAL ante SUNAT…» (C3b, 2026-11-30).
 */

const sessions = new Map<Who, BrowserContext>();
let seed: FiscalSeed;

async function as(browser: Browser, who: Who): Promise<Page> {
  let context = sessions.get(who);
  if (!context) {
    context = await login(browser, who);
    sessions.set(who, context);
  }
  return context.newPage();
}

function api(who: Who) {
  const context = sessions.get(who);
  if (!context) throw new Error(`${who} no inició sesión`);
  return context.request;
}

/** Una línea del artículo de la corrida, boleta, efectivo y condiciones: todo listo para «Cobrar». */
async function basket(page: Page, receiptLabel: string) {
  await page.goto(`/admin/sales/pos`, { waitUntil: "domcontentloaded" });
  const search = page.getByPlaceholder(/por nombre o c/i).first();
  await expect(search, "el punto de venta no cargó").toBeVisible({ timeout: 90_000 });
  await search.fill(PRODUCT.slice(0, 18));
  const result = page.locator("button:not([disabled])").filter({ hasText: PRODUCT }).filter({ hasText: /disp\./ }).first();
  await expect(result).toBeVisible({ timeout: 30_000 });
  await result.click();
  await expect(page.getByRole("button", { name: `Quitar ${PRODUCT}`, exact: true })).toBeVisible();
  const select = page.getByLabel("Tipo de comprobante");
  await select.selectOption("boleta");
  await expect(select.locator("option:checked")).toHaveText(receiptLabel);
  await page.getByLabel(/Efectivo recibido/).fill("100");
  await page.getByRole("checkbox", { name: /Confirmo que informé al cliente/ }).check();
}

const charge = (page: Page) => page.getByRole("button", { name: /^cobrar$/i }).click();
/** C3b (2026-11-30): the explicit confirmation of a REAL emission, shown only when the receipt would be real. */
const realEmission = (scope: Page | ReturnType<Page["getByRole"]>) =>
  scope.getByRole("checkbox", { name: /Confirmo la emisión REAL ante SUNAT/ });

function expectNothingNew(before: FiscalState, after: FiscalState) {
  expect(after.orders, "una negativa no deja venta").toBe(before.orders);
  expect(after.documents, "una negativa no deja comprobante").toEqual(before.documents);
  expect(after.numbers, "una negativa no gasta correlativo").toEqual(before.numbers);
  expect(after.stock, "una negativa no mueve stock").toBe(before.stock);
}

test.describe("SUNAT C3b · el ambiente confirmado", () => {
  test.describe.configure({ mode: "serial" });
  test.setTimeout(240_000);

  test.beforeAll(() => {
    seed = sembrarFiscal();
    recordar(seed);
    expect(ambiente("beta")).toBe("beta");
  });

  test.afterAll(async () => {
    for (const context of sessions.values()) await context.close();
    limpiarFiscal();
  });

  test("1 · caja: BETA→PRODUCCIÓN y PRODUCCIÓN→BETA entre la confirmación y el cobro", async ({ browser }) => {
    const page = await as(browser, "cashier");

    // BETA → PRODUCCIÓN.
    await basket(page, "Boleta electrónica · BETA");
    const before = estadoFiscal();
    expect(ambiente("production")).toBe("production");
    await charge(page);
    const warning = page.getByText(/El ambiente de SUNAT cambió y no se cobró nada/);
    await expect(warning).toBeVisible({ timeout: 30_000 });
    await expect(warning).toContainText("Comprobante electrónico · SUNAT");
    expectNothingNew(before, estadoFiscal());
    // The option on screen now says what the next click does: no «BETA».
    await expect(page.getByLabel("Tipo de comprobante").locator("option:checked")).toHaveText("Boleta electrónica");
    // It would be REAL now: «Cobrar» waits for the explicit confirmation, which names the issuer.
    await expect(realEmission(page)).toBeVisible();
    await expect(page.getByTestId("real-emission-confirm")).toContainText(seed.rucA);
    await expect(page.getByTestId("real-emission-confirm")).toContainText("serie B001");
    await expect(page.getByRole("button", { name: /^cobrar$/i })).toBeDisabled();
    await realEmission(page).check();

    const sent = page.waitForRequest((r) => r.method() === "POST" && /\/admin\/pos\/sales\//.test(r.url()));
    await charge(page);
    await expect(page.getByText(/Venta registrada/i)).toBeVisible({ timeout: 40_000 });
    await expect(page.getByText(/Comprobante electrónico: B001-1 · PRODUCCIÓN/), "el ambiente de ESTE comprobante").toBeVisible();
    const body = (await sent).postDataJSON();
    expect(body).toMatchObject({ expected_environment: "production", confirm_real_emission: true });
    let state = estadoFiscal();
    expect(state.orders).toBe(before.orders + 1);
    expect(state.documents.map((d) => [d.series, d.number, d.environment])).toEqual([["B001", 1, "production"]]);
    expect(state.numbers["A:B001:beta"], "BETA no gastó nada").toBe(1);
    expect(state.stock).toBe(before.stock - 1);

    // A retry of that exact request (the answer was lost), now with the console back in BETA: the same sale, the
    // same receipt, nothing new.
    expect(ambiente("beta")).toBe("beta");
    const retry = await call<{ order_id: number }>(api("cashier"), "POST", `/admin/pos/sales/?company=${seed.a.company}`, body);
    expect(retry.status).toBe(200);
    expect(retry.body.order_id).toBe(state.documents[0].order);
    expect(estadoFiscal().documents).toEqual(state.documents);

    // PRODUCCIÓN → BETA.
    expect(ambiente("production")).toBe("production");
    await basket(page, "Boleta electrónica");
    await realEmission(page).check();
    const before2 = estadoFiscal();
    expect(ambiente("beta")).toBe("beta");
    await charge(page);
    const back = page.getByText(/El ambiente de SUNAT cambió y no se cobró nada/);
    await expect(back).toBeVisible({ timeout: 30_000 });
    await expect(back).toContainText("Comprobante electrónico · BETA");
    expectNothingNew(before2, estadoFiscal());
    await expect(page.getByLabel("Tipo de comprobante").locator("option:checked")).toHaveText("Boleta electrónica · BETA");
    await expect(realEmission(page), "BETA no pide confirmar una emisión real").toHaveCount(0);
    await charge(page);
    await expect(page.getByText(/Venta registrada/i)).toBeVisible({ timeout: 40_000 });
    await expect(page.getByText(/Comprobante electrónico: B001-\d+ · BETA/)).toBeVisible();
    state = estadoFiscal();
    expect(state.documents.map((d) => [d.series, d.number, d.environment])).toEqual([
      ["B001", 1, "production"], ["B001", 1, "beta"]]);
    expect(state.refusals, "cada negativa queda en la bitácora de A").toBeGreaterThanOrEqual(2);
    await page.close();
  });

  test("2 · conversión de cotizaciones en los dos sentidos", async ({ browser }) => {
    const page = await as(browser, "cashier");
    const scenarios = [
      { quote: seed.a.quotes[0], start: "beta" as const, switchTo: "production" as const,
        shown: "Comprobante electrónico · BETA", now: "Comprobante electrónico · SUNAT" },
      { quote: seed.a.quotes[1], start: "production" as const, switchTo: "beta" as const,
        shown: "Comprobante electrónico · SUNAT", now: "Comprobante electrónico · BETA" },
    ];
    for (const s of scenarios) {
      expect(ambiente(s.start)).toBe(s.start);
      await page.goto(`/admin/sales/quotes/${s.quote.id}`, { waitUntil: "domcontentloaded" });
      await page.getByRole("button", { name: "Convertir en venta" }).click({ timeout: 90_000 });
      const dialog = page.getByRole("dialog");
      await dialog.getByLabel("Documento de la venta").selectOption("boleta");
      await expect(dialog.getByText(s.shown, { exact: true })).toBeVisible();
      const received = dialog.getByLabel("Efectivo recibido");
      if (await received.count()) await received.fill("100");
      await dialog.getByRole("checkbox", { name: /Informé al cliente/ }).check();
      if (s.start === "production") await realEmission(dialog).check();
      const before = estadoFiscal();
      expect(ambiente(s.switchTo)).toBe(s.switchTo);
      await dialog.getByRole("button", { name: new RegExp(`Cobrar S/ ${PRICE}`) }).click();
      const alert = dialog.getByRole("alert").filter({ hasText: /El ambiente de SUNAT cambió y no se cobró nada/ });
      await expect(alert).toBeVisible({ timeout: 30_000 });
      await expect(alert).toContainText(s.now);
      expectNothingNew(before, estadoFiscal());
      expect(estadoFiscal().quotes[String(s.quote.id)], "la cotización no se tocó").toBe("approved");
      await expect(dialog.getByText(s.now, { exact: true })).toBeVisible();
      if (s.switchTo === "production") {
        // Real now: confirmed expressly before the next click.
        await expect(dialog.getByRole("button", { name: new RegExp(`Cobrar S/ ${PRICE}`) })).toBeDisabled();
        await realEmission(dialog).check();
      } else {
        await expect(realEmission(dialog)).toHaveCount(0);
      }

      const sent = page.waitForRequest((r) => r.method() === "POST" && /\/convert\/?$/.test(new URL(r.url()).pathname));
      await dialog.getByRole("button", { name: new RegExp(`Cobrar S/ ${PRICE}`) }).click();
      await expect(dialog).toBeHidden({ timeout: 40_000 });
      const after = estadoFiscal();
      expect(after.quotes[String(s.quote.id)]).toBe("converted");
      expect(after.documents.at(-1)?.environment).toBe(s.switchTo);

      // The same conversion again with the same key (a lost answer), whatever the console says now: the same sale.
      const request = await sent;
      expect(ambiente(s.start)).toBe(s.start);
      const retry = await call<{ sale: { order_id: number } }>(api("cashier"), "POST",
        `/admin/sales/quotes/${s.quote.id}/convert/`, request.postDataJSON(),
        { "Idempotency-Key": (await request.allHeaders())["idempotency-key"] });
      expect(retry.status).toBe(200);
      expect(retry.body.sale.order_id).toBe(after.documents.at(-1)?.order);
      expect(estadoFiscal().documents).toEqual(after.documents);
    }
    await page.close();
  });

  test("3 · «Emitir» sobre un pedido ya pagado: se muestra, se confirma y un cambio no emite", async ({ browser }) => {
    const page = await as(browser, "cashier");
    const panel = page.getByTestId("fiscal-issue-context");
    const prepare = page.getByRole("button", { name: "Preparar factura" });
    const order = () => estadoFiscal().order;
    const intact = { status: "paid", paid: true, total: "118.00", items: 1, documents: 0 };

    // Shown in PRODUCCIÓN, confirmed, and the console goes back to BETA before the click.
    expect(ambiente("production")).toBe("production");
    await page.goto(`/admin/orders/${seed.a.order}`, { waitUntil: "domcontentloaded" });
    await expect(panel).toBeVisible({ timeout: 90_000 });
    await expect(panel).toContainText(`${COMPANY_A.toUpperCase()} SAC`);    // the legal name, the issuer
    await expect(panel).toContainText(COMPANY_A);
    await expect(panel).toContainText(seed.rucA);
    await expect(panel).toContainText("PRODUCCIÓN");
    await expect(panel).toContainText("Factura electrónica · serie F001");
    await expect(panel).toContainText("REAL ante SUNAT");
    await expect(prepare).toBeDisabled();
    await panel.getByRole("checkbox", { name: /Confirmo la emisión REAL ante SUNAT/ }).check();
    await expect(prepare).toBeEnabled();
    const numbers = estadoFiscal().numbers;
    const refusals = estadoFiscal().refusals;
    expect(ambiente("beta")).toBe("beta");
    await prepare.click();
    await expect(page.getByText(/El ambiente de SUNAT cambió y no se emitió nada: ahora es BETA/)).toBeVisible({ timeout: 30_000 });
    await expect(panel).toContainText("sin validez tributaria");
    expect(order(), "el pedido pagado queda como estaba").toEqual(intact);
    expect(estadoFiscal().numbers).toEqual(numbers);

    // Shown in BETA, and the console goes to PRODUCCIÓN before the click.
    expect(ambiente("production")).toBe("production");
    await prepare.click();
    await expect(page.getByText(/El ambiente de SUNAT cambió y no se emitió nada: ahora es PRODUCCIÓN/)).toBeVisible({ timeout: 30_000 });
    await expect(panel).toContainText("PRODUCCIÓN");
    await expect(prepare, "la emisión real se vuelve a confirmar").toBeDisabled();
    expect(order()).toEqual(intact);
    expect(estadoFiscal().numbers).toEqual(numbers);
    expect(estadoFiscal().refusals, "las dos negativas quedan en la bitácora de A").toBe(refusals + 2);

    // Confirmed in the environment shown: one real document.
    await panel.getByRole("checkbox", { name: /Confirmo la emisión REAL ante SUNAT/ }).check();
    await prepare.click();
    await expect(page.getByText("F001-1", { exact: true })).toBeVisible({ timeout: 40_000 });
    const state = estadoFiscal();
    expect(state.order).toEqual({ ...intact, documents: 1 });
    const issued = state.documents.filter((d) => d.order === seed.a.order);
    expect(issued.map((d) => [d.series, d.number, d.environment])).toEqual([["F001", 1, "production"]]);

    // A retry (or «Firmar» again) answers the same document.
    const again = await call<{ id: number; identifier: string }>(api("cashier"), "POST",
      `/admin/orders/${seed.a.order}/fiscal-document/`, {});
    expect(again.status).toBe(200);
    expect(again.body.identifier).toBe("F001-1");
    expect(estadoFiscal().documents.filter((d) => d.order === seed.a.order)).toHaveLength(1);
    await page.close();
  });

  test("4 · otra empresa: no ve ni emite lo de A, y la consola de A no le da nada", async ({ browser }) => {
    const page = await as(browser, "other");
    const before = estadoFiscal();
    // A's order and its context do not exist for B.
    for (const path of [`/admin/orders/${seed.a.order}/fiscal-document/context/`, `/admin/orders/${seed.a.order}/fiscal-document/`]) {
      expect((await call(api("other"), "GET", path)).status).toBe(404);
    }
    expect((await call(api("other"), "POST", `/admin/orders/${seed.a.order}/fiscal-document/`,
      { expected_environment: "production", confirm_real_emission: true })).status).toBe(404);

    // B's own paid order: the screen says why it cannot issue, and offers nothing (one Clave SOL, of A: G6).
    await page.goto(`/admin/orders/${seed.b.order}`, { waitUntil: "domcontentloaded" });
    const panel = page.getByTestId("fiscal-issue-context");
    await expect(panel).toBeVisible({ timeout: 90_000 });
    await expect(page.getByRole("button", { name: "Preparar factura" })).toBeDisabled();
    await expect(panel).not.toContainText(seed.rucA);
    await expect(panel).toContainText(seed.rucB);
    await expect(panel.locator("li").first()).toBeVisible();
    // Nor through the API, whatever A's console operates and whatever B says it saw; no sale is left behind.
    for (const mode of ["beta", "production"] as const) {
      expect(ambiente(mode)).toBe(mode);
      const context = await call<{ can_issue: boolean }>(api("other"), "GET", `/admin/orders/${seed.b.order}/fiscal-document/context/`);
      expect(context.status).toBe(200);
      expect(context.body.can_issue, `B no emite con la consola de A en ${mode}`).toBe(false);
      for (const expected of ["beta", "production"]) {
        const sale = await call(api("other"), "POST", `/admin/pos/sales/?company=${seed.b.company}`, {
          branch: seed.b.branch, items: [{ product: seed.b.product, quantity: 1 }], payment_method: "cash",
          amount_received: "100.00", idempotency_key: `qafe-b-${mode}-${expected}-${Date.now()}`, terms_confirmed: true,
          receipt_type: "boleta", expected_environment: expected,
        });
        expect(sale.status, JSON.stringify(sale.body)).toBe(400);
      }
    }
    const after = estadoFiscal();
    expect(after.otherOrders).toBe(0);
    expect(after.orderB).toEqual({ status: "paid", paid: true, documents: 0 });
    expect(after.documents).toEqual(before.documents);
    expect(after.numbers).toEqual(before.numbers);
    await page.close();
  });

  test("5 · sin ambiente no se emite (BETA ni PRODUCCIÓN), la nota interna sigue y recuperar no duplica", async ({ browser }) => {
    await (await as(browser, "cashier")).close();
    const sale = (key: string, extra: Record<string, unknown>) => call<{ code?: string; environment?: string; order_id?: number }>(
      api("cashier"), "POST", `/admin/pos/sales/?company=${seed.a.company}`, {
        branch: seed.a.branch, items: [{ product: seed.a.product, quantity: 1 }], payment_method: "cash",
        amount_received: "100.00", idempotency_key: key, terms_confirmed: true, ...extra,
      });
    for (const mode of ["beta", "production"] as const) {
      expect(ambiente(mode)).toBe(mode);
      const before = estadoFiscal();
      const key = `qafe-sin-${mode}-${Date.now()}`;
      // A request that does not say the environment (an old tab, the mobile POS): refused, in BETA too.
      const missing = await sale(key, { receipt_type: "boleta" });
      expect(missing.status, JSON.stringify(missing.body)).toBe(409);
      expect(missing.body).toMatchObject({ code: "environment_missing", environment: mode });
      const again = await sale(key, { receipt_type: "boleta" });
      expect(again.status).toBe(409);
      expect(again.body, "la misma negativa, idéntica").toEqual(missing.body);
      if (mode === "production") {
        const unconfirmed = await sale(key, { receipt_type: "boleta", expected_environment: mode });
        expect(unconfirmed.status).toBe(409);
        expect(unconfirmed.body).toMatchObject({ code: "production_confirmation_required", environment: mode });
      }
      expectNothingNew(before, estadoFiscal());

      // The internal note needs no environment (nor a confirmation): it is not a CPE.
      const note = await sale(`qafe-nota-${mode}-${Date.now()}`, { receipt_type: "sales_note" });
      expect(note.status, JSON.stringify(note.body)).toBe(201);

      // Recovery: the SAME key, now saying the environment (and confirming in production), sells once.
      const body = { receipt_type: "boleta", expected_environment: mode, ...(mode === "production" ? { confirm_real_emission: true } : {}) };
      const sold = await sale(key, body);
      expect(sold.status, JSON.stringify(sold.body)).toBe(201);
      const retry = await sale(key, body);
      expect(retry.status).toBe(200);
      expect(retry.body.order_id).toBe(sold.body.order_id);
      const after = estadoFiscal();
      expect(after.orders, "la nota y una sola venta").toBe(before.orders + 2);
      const issued = after.documents.filter((d) => d.order === sold.body.order_id);
      expect(issued.map((d) => d.environment)).toEqual([mode]);
      expect(after.documents.length).toBe(before.documents.length + 1);
    }

    // Converting a quote without the environment: refused in BETA, the quote stays approved; then once.
    expect(ambiente("beta")).toBe("beta");
    const quote = seed.a.quotes[2];
    const convert = (extra: Record<string, unknown>) => call<{ code?: string; sale?: { order_id: number } }>(
      api("cashier"), "POST", `/admin/sales/quotes/${quote.id}/convert/`, {
        payment_method: "cash", amount_received: "100.00", terms_confirmed: true, receipt_type: "boleta", ...extra,
      }, { "Idempotency-Key": `qafe-cot-${quote.id}-sin` });
    const before = estadoFiscal();
    const refused = await convert({});
    expect(refused.status, JSON.stringify(refused.body)).toBe(409);
    expect(refused.body.code).toBe("environment_missing");
    expectNothingNew(before, estadoFiscal());
    expect(estadoFiscal().quotes[String(quote.id)]).toBe("approved");
    const converted = await convert({ expected_environment: "beta" });
    expect(converted.status, JSON.stringify(converted.body)).toBe(201);
    const reconverted = await convert({ expected_environment: "beta" });
    expect(reconverted.status).toBe(200);
    expect(reconverted.body.sale?.order_id).toBe(converted.body.sale?.order_id);
    expect(estadoFiscal().documents.filter((d) => d.order === converted.body.sale?.order_id)).toHaveLength(1);

    // «Emitir» on a paid order without the environment: refused in BETA, the paid sale stays; then once.
    const issue = (body: Record<string, unknown>) => call<{ code?: string; id?: number; identifier?: string }>(
      api("cashier"), "POST", `/admin/orders/${seed.a.order2}/fiscal-document/`, body);
    const noEnvironment = await issue({});
    expect(noEnvironment.status, JSON.stringify(noEnvironment.body)).toBe(409);
    expect(noEnvironment.body.code).toBe("environment_missing");
    expect(estadoFiscal().documents.filter((d) => d.order === seed.a.order2)).toHaveLength(0);
    const issued = await issue({ expected_environment: "beta" });
    expect(issued.status, JSON.stringify(issued.body)).toBe(201);
    const reissued = await issue({ expected_environment: "beta" });
    expect(reissued.status).toBe(200);
    expect(reissued.body.id).toBe(issued.body.id);
    expect(estadoFiscal().documents.filter((d) => d.order === seed.a.order2)).toHaveLength(1);
  });

  test("6 · correlativos sin duplicados y ningún envío a SUNAT", () => {
    const state = estadoFiscal();
    const keys = state.documents.map((d) => `${d.environment}:${d.series}-${d.number}`);
    expect(new Set(keys).size, `duplicados en ${keys.join(", ")}`).toBe(keys.length);
    for (const [key, next] of Object.entries(state.numbers)) {
      const [company, series, environment] = key.split(":");
      const used = state.documents.filter((d) => d.series === series && d.environment === environment
        && company === "A").map((d) => d.number).sort((x, y) => x - y);
      if (company === "A") expect(used, `${key} contiguo desde 1`).toEqual(Array.from({ length: next - 1 }, (_, i) => i + 1));
      else expect(next, "B no gastó ningún número").toBe(1);
    }
    expect(state.attempts, "ningún intento de envío a SUNAT").toBe(0);
  });
});
