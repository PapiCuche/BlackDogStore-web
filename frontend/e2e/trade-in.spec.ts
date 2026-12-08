import { test, expect, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { apiBase, call } from "./inventory-first-support";
import {
  BASE_URL, BRAND, COMPANY_A, COMPANY_B, CUSTOMER_LAST, IMEIS, INTERNAL, MODEL, PRINTER, SOURCE,
  estadoCotizacion, evaluacionDe, expectNoPageOverflow, limpiarParteDePago, login, pageOf, sembrarParteDePago,
  type TradeInSeed, type Who,
} from "./trade-in-support";

/**
 * TRADE-IN VALUATION PRO · fase 8 — la parte de pago de punta a punta (docs/adr-trade-in-valuation.md §8, §9, §11 fila
 * 8), SIN MOCKS: navegador real, Next real y Django real sobre una base local desechable (guarda de `shell()`). Datos
 * sintéticos de la corrida (`trade-in-support.ts`): dos empresas nuevas, IMEI inventados con Luhn válido.
 *
 *   E2E_BACKEND_DIR=<backend> E2E_DB_OK=<ruta de la base> E2E_BASE_URL=http://localhost:3002 \
 *     E2E_API_BASE=http://127.0.0.1:8100/api npx playwright test e2e/trade-in.spec.ts
 *
 * Escenarios (seriales; cinco personas, cada una entra una sola vez: el límite de inicios de sesión es 5/min, así
 * que una segunda pasada dentro del mismo minuto espera 62 s antes de entrar):
 *   A  valorizar → cotizar → aprobar → emitir → imprimir: la evaluación guiada en sus cinco pasos; la cotización que
 *      requiere aprobación no la aprueba quien la valorizó aunque tenga el permiso (`own_change`), la aprueba OTRA
 *      persona; emitir fija la vigencia y abre el enlace público; imprimir dos
 *      veces son dos trabajos, la misma clave de idempotencia es uno solo, y el PDF de la revisión sale idéntico
 *      byte a byte; la página pública (y su respuesta de la API) dice el estado y la vigencia SIN importes, equipo
 *      ni identificador; un token alterado en medio o al final es «no disponible»; revisar deja la revisión 1 «Reemplazada» también en su página pública.
 *   B  NO APTO PARA RECEPCIÓN: un bloqueo marcado termina el flujo en seguridad, sin importes ni pasos siguientes, con las
 *      respuestas cerradas; el servidor tampoco calcula ni cotiza; cerrar la comprobación anula la evaluación.
 *   C  VENCIDA derivada: una cotización emitida pasada su vigencia (el cron no corrió) se lista como vencida, no
 *      ofrece registrar la respuesta del cliente, el servidor la rechaza y su página pública dice «Vencida».
 *   D  capacidades: quien sólo ve no tiene acciones (sólo reimprimir, que el servidor acepta) y el servidor le
 *      responde 403 en lo demás; quien no tiene
 *      ninguna capacidad de parte de pago no abre las pantallas y la API le responde 403.
 *   E  aislamiento: la cotización de otra empresa no existe para A (404 en detalle, PDF e impresión, también con
 *      `?company=`), ni la de A para B; su página pública dice el nombre de SU empresa, nunca el de A.
 *   F  320 px: la evaluación guiada en sus cinco pasos (hasta emitir una cotización APTO CON DESCUENTOS que no pide
 *      aprobación), la lista, el detalle y la página pública, sin desborde de la página.
 *   G  fase 6: tarifario, reglas y configuración abren para quien tiene `tariff.view` con los datos sembrados; quien
 *      no la tiene no entra.
 */

/** What the server says for a missing capability and for anything that does not exist for you (§4, AGENTS.md §3). */
const DENIED = "No tienes permisos para esta operación.";
const NOT_FOUND = "No encontrado.";

const sessions = new Map<Who, BrowserContext>();
const pageErrors: string[] = [];
let seed: TradeInSeed;
/** La cotización del escenario A, que reutilizan los demás. */
let happy: { id: number; number: string; path: string; validUntil: string };

async function as(browser: Browser, who: Who): Promise<Page> {
  let context = sessions.get(who);
  if (!context) {
    context = await login(browser, who);
    sessions.set(who, context);
  }
  return pageOf(context, pageErrors, who);
}

function api(who: Who) {
  const context = sessions.get(who);
  if (!context) throw new Error(`${who} no inició sesión`);
  return context.request;
}

const STEP_LABELS = ["Equipo", "Configuración", "Estado exterior", "Pantalla y batería", "Pruebas funcionales",
  "Seguridad y procedencia", "Accesorios", "Fotografías", "Valorización", "Confirmación"];
const stepSection = (page: Page) => page.getByRole("region", { name: new RegExp(`^(${STEP_LABELS.join("|")})$`) });

/** Through the stepper (leaving a step saves its answers), and wait for the step's title. */
async function goStep(page: Page, label: string) {
  await page.getByRole("navigation", { name: "Pasos de la evaluación" }).getByRole("button", { name: new RegExp(`${label}$`) }).click();
  await expect(page.getByRole("heading", { name: label, level: 2 })).toBeVisible({ timeout: 30_000 });
}

/** The checklist answers, each in the step of its group's kind; then «Valorización» calculates them. */
async function answerAndCalculate(page: Page, screenOutcome: string, battery: string) {
  await goStep(page, "Estado exterior");
  await page.getByRole("radiogroup", { name: "Pantalla" }).getByText(screenOutcome).click();
  await goStep(page, "Pantalla y batería");
  await page.getByLabel("Salud de batería (%)").fill(battery);
  await goStep(page, "Valorización");
  await page.getByRole("button", { name: "Guardar y calcular" }).click();
  await expect(page.getByRole("region", { name: "Deducciones aplicadas" })).toBeVisible({ timeout: 30_000 });
}

async function openWizard(page: Page) {
  await page.goto("/admin/trade-in/assessments/new", { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "Evaluar un equipo" })).toBeVisible({ timeout: 90_000 });
  await expect(page.getByRole("button", { name: "Registrar el equipo y continuar" })).toBeVisible({ timeout: 30_000 });
}

/** Paso 1: el equipo por la búsqueda del tarifario, su IMEI y el propósito «sólo valorización». */
async function identify(page: Page, imeiValue: string) {
  await page.getByLabel("Buscar en el tarifario").fill(MODEL.slice(0, 12));
  await page.getByRole("radio", { name: new RegExp(`${BRAND}`) }).check();
  await expect(page.getByRole("status")).toContainText(`Elegido: ${BRAND}`);
  const field = page.getByLabel("IMEI 1 *");
  await field.fill(imeiValue);
  await field.blur();
  // Outside the field only the last four are shown, as the server masks it.
  await expect(field).toHaveValue(new RegExp(`${imeiValue.slice(-4)}$`));
  await expect(field).not.toHaveValue(imeiValue);
  await page.getByRole("button", { name: "Registrar el equipo y continuar" }).click();
  await expect(page.getByRole("heading", { name: "Configuración", level: 2 })).toBeVisible({ timeout: 30_000 });
}

/** Paso 2: cada bloqueo «Sin problema», uno por uno, hasta que no quede ninguno sin responder. */
async function clearBlockers(page: Page) {
  const walker = page.getByRole("region", { name: "Bloqueos de seguridad" });
  const all = walker.locator("details");
  const pending = all.getByRole("button").filter({ hasText: "Sin responder" });
  for (let guard = 0; guard < 20; guard++) {
    if (!(await all.evaluate((el) => (el as HTMLDetailsElement).open))) await all.locator("summary").click();
    // Count only an OPEN list: a closed <details> hides its buttons from getByRole, and that 0 would read as «all
    // answered» and skip every blocker in silence (the check then stays PENDIENTE DE VERIFICACIÓN).
    await expect(all).toHaveJSProperty("open", true);
    const before = await pending.count();
    if (before === 0) {
      // Done only when every blocker reads «Sin problema»: a renamed badge must fail here, not later at «APTO».
      const rows = all.getByRole("listitem");
      await expect(rows).not.toHaveCount(0);
      await expect(rows.filter({ hasNotText: "Sin problema" })).toHaveCount(0);
      return;
    }
    await pending.first().click();
    const answers = walker.getByRole("group", { name: /^Respuesta: / });
    await answers.getByRole("button", { name: "Sin problema" }).click();
    // The server saved it: one fewer unanswered (a refused save leaves the count, and the wait fails loudly).
    await expect(pending).toHaveCount(before - 1, { timeout: 15_000 });
  }
  throw new Error("los bloqueos no terminaron de responderse");
}

/**
 * Paso 2: el cliente (la política lo exige por omisión), cada bloqueo y la verificación asistida del IMEI en la fuente
 * de la empresa. `onForm` mira la pantalla con el formulario de verificación abierto (el más ancho del paso).
 */
async function secure(page: Page, onForm?: () => Promise<void>) {
  await goStep(page, "Seguridad y procedencia");
  await page.getByLabel("Buscar cliente").fill(CUSTOMER_LAST);
  await page.getByRole("button", { name: `Cliente ${CUSTOMER_LAST}` }).click();
  // Wait for the SAVED customer, not for its name: the search result just clicked already reads «Cliente …». When the
  // save lands, the search gives way to «Quitar» and everything below moves up; a click in flight then misses.
  const customer = page.getByRole("region", { name: /^Cliente\b/ });
  // 15 s like the other server saves of this step (each blocker, the identity record).
  await expect(customer.getByRole("button", { name: "Quitar" })).toBeVisible({ timeout: 15_000 });
  await expect(customer).toContainText(`Cliente ${CUSTOMER_LAST}`);
  await clearBlockers(page);
  const identity = page.getByRole("region", { name: "Verificación de identidad" });
  await identity.getByRole("button", { name: "Registrar verificación" }).click();
  await identity.getByLabel("Fuente oficial consultada").selectOption({ label: SOURCE });
  await expect(identity.getByRole("link", { name: `Abrir ${SOURCE} en una pestaña nueva` })).toHaveAttribute("rel", /noopener/);
  if (onForm) await onForm();
  await identity.getByLabel("Resultado *").selectOption("no_report");
  await identity.getByRole("button", { name: "Registrar" }).click();
  await expect(identity.getByText("Sin reporte")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("Seguridad del equipo:").locator("..")).toContainText("APTO");
  await page.getByRole("button", { name: "Continuar", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Accesorios", level: 2 })).toBeVisible();
}

/**
 * Paso 4 → 5. The summary shows first and fetches the checklist's questions after: until they arrive its lines read the
 * raw codes («bateria: 75»), and when they do the lines are renamed and the page moves, so a click on «Continuar» in
 * flight misses. `line` is a deduction as the questions name it: once it reads so, the layout is final.
 */
async function toReview(page: Page, line: string) {
  await expect(page.getByRole("region", { name: "Deducciones aplicadas" })).toContainText(line);
  await page.getByRole("button", { name: "Continuar a la revisión" }).click();
  await expect(page.getByRole("heading", { name: "Confirmación", level: 2 })).toBeVisible();
}

test.describe("parte de pago de punta a punta", () => {
  test.describe.configure({ mode: "serial" });
  test.setTimeout(300_000);

  test.beforeAll(() => { seed = sembrarParteDePago(); });

  test.afterAll(async () => {
    for (const context of sessions.values()) await context.close();
    const cleaned = limpiarParteDePago();
    expect(cleaned.companies).toBe(2);
  });

  test.afterEach(async () => {
    // One live page per person at most: an admin page left open keeps polling and could report late errors.
    for (const context of sessions.values()) for (const open of context.pages()) await open.close();
    expect(pageErrors, "errores de JavaScript en las pantallas").toEqual([]);
  });

  test("A · valorizar, cotizar, aprobar, emitir, imprimir y la página pública sin importes", async ({ browser }) => {
    const page = await as(browser, "valuer");
    await openWizard(page);
    await identify(page, IMEIS.happy);

    await secure(page);

    // Estado exterior y Pantalla y batería: la pantalla no funciona (requiere aprobación) y la batería al 75 % (−S/ 50).
    await answerAndCalculate(page, "No funciona", "75");

    // Valorización: base, deducción, valor calculado y la elegibilidad con su explicación.
    await expect(page.getByRole("heading", { name: "Valorización", level: 2 })).toBeVisible({ timeout: 30_000 });
    const summary = stepSection(page);
    await expect(summary.getByText("REQUIERE APROBACIÓN").first()).toBeVisible();
    await expect(summary.getByText("S/ 1000.00").first()).toBeVisible();
    await expect(summary.getByRole("region", { name: "Deducciones aplicadas" })).toContainText("− S/ 50.00");
    await expect(summary.getByText("S/ 950.00").first()).toBeVisible();
    await toReview(page, "Salud de batería");

    // Confirmación: generar es solicitar la aprobación. Quien valorizó TIENE `sales.tradein.approve` (no
    // `approve_own`): lo que le impide aprobar su propia valorización es la regla de los cuatro ojos.
    await expect(page.getByRole("heading", { name: "Confirmación", level: 2 })).toBeVisible();
    await expect(page.getByRole("button", { name: "Aprobar la valorización" })).toHaveCount(0);
    await page.getByRole("button", { name: "Solicitar aprobación (generar la cotización)" }).click();
    const quoteBox = page.getByRole("region", { name: /^Cotización CRE-/ });
    await expect(quoteBox).toContainText("Pendiente de aprobación", { timeout: 30_000 });
    await expect(quoteBox.getByRole("button", { name: "Aprobar", exact: true })).toHaveCount(0);
    await expect(quoteBox.getByRole("button", { name: "Emitir cotización" })).toHaveCount(0);
    const href = await quoteBox.getByRole("link", { name: "Ver el detalle de la cotización" }).getAttribute("href");
    const id = Number(href?.split("/").pop());
    expect(id).toBeGreaterThan(0);
    const number = ((await quoteBox.getByRole("heading").textContent()) ?? "").replace("Cotización ", "").replace(/Pendiente.*$/, "").trim();
    expect(number).toMatch(/^CRE-\d{6}$/);
    const own = await call<{ code?: string }>(api("valuer"), "POST", `/admin/trade-in/quotes/${id}/approve/`, { note: "Apruebo lo mío" });
    expect([own.status, own.body.code]).toEqual([403, "own_change"]);
    expect(estadoCotizacion(id).stored).toBe("pending_approval");
    // The valuer does not read the internal estimates (no `tariff.view`).
    await page.goto(`/admin/trade-in/quotes/${id}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: number })).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText("Reacondicionamiento (interno)")).toHaveCount(0);

    // Otra persona con `sales.tradein.approve` la aprueba desde el detalle; ve los estimados internos (`tariff.view`).
    const approver = await as(browser, "approver");
    await approver.goto(`/admin/trade-in/quotes/${id}`, { waitUntil: "domcontentloaded" });
    await expect(approver.getByRole("heading", { name: number })).toBeVisible({ timeout: 60_000 });
    await expect(approver.getByLabel("Estimados internos")).toContainText(`S/ ${INTERNAL.refurbishment}`);
    await expect(approver.getByRole("button", { name: "Emitir cotización" })).toHaveCount(0);
    await approver.getByRole("button", { name: "Aprobar", exact: true }).click();
    await approver.locator("form").getByRole("button", { name: "Aprobar", exact: true }).click();
    await expect(approver.getByText("Aprobada", { exact: true }).first()).toBeVisible({ timeout: 30_000 });
    await expect(approver.getByText("Aprobada por otra persona")).toBeVisible();

    // Quien valoriza la emite: vigencia exacta y el enlace público de ESTA revisión.
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.getByRole("button", { name: "Emitir cotización" }).click();
    await expect(page.getByText("Emitida", { exact: true }).first()).toBeVisible({ timeout: 30_000 });
    const validity = (await page.getByText(/^Válida hasta el \d{2}\/\d{2}\/\d{4} \d{2}:\d{2}$/).first().textContent()) ?? "";
    expect(validity).not.toBe("");
    const publicUrl = await page.getByText("Enlace público de esta revisión").locator("..").getByRole("link").getAttribute("href");
    const path = new URL(publicUrl ?? "").pathname;
    expect(path).toMatch(/^\/cotizacion-equipo\/[^/]+$/);
    happy = { id, number, path, validUntil: validity.replace("Válida hasta el ", "") };

    // Imprimir y reimprimir: cada pulsación es un trabajo (una clave nueva cada vez).
    expect(estadoCotizacion(id).jobs).toBe(0);
    await page.getByRole("button", { name: "Imprimir ticket" }).click();
    await expect(page.getByText(`Ticket enviado a ${PRINTER}.`)).toBeVisible({ timeout: 30_000 });
    // TRADE-IN-TICKET-01: that ticket is still queued (no agent here), so a second one is confirmed first.
    await page.getByRole("button", { name: "Imprimir ticket" }).click();
    await page.getByRole("button", { name: "Imprimir otro" }).click();
    await expect(page.getByText(`Ticket enviado a ${PRINTER}.`)).toBeVisible({ timeout: 30_000 });
    await expect.poll(() => estadoCotizacion(id).jobs, { timeout: 15_000 }).toBe(2);
    // The same Idempotency-Key twice (a double click, a retried request) is ONE job.
    const key = `e2e-${Date.now()}`;
    const first = await call<{ id: number }>(api("valuer"), "POST", `/admin/trade-in/quotes/${id}/print/`, {}, { "Idempotency-Key": key });
    const again = await call<{ id: number }>(api("valuer"), "POST", `/admin/trade-in/quotes/${id}/print/`, {}, { "Idempotency-Key": key });
    expect([first.status, again.status]).toEqual([201, 200]);
    expect(again.body.id).toBe(first.body.id);
    expect(estadoCotizacion(id)).toMatchObject({ jobs: 3, keys: 3 });

    // The paper of the revision: the button downloads it, and a reprint is the same bytes (it never recalculates).
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Descargar PDF A4" }).click();
    expect((await download).suggestedFilename()).toMatch(/\.pdf$/);
    for (const format of ["a4", "ticket80"]) {
      const one = await api("valuer").get(`${apiBase()}/admin/trade-in/quotes/${id}/pdf/?format=${format}`);
      const two = await api("valuer").get(`${apiBase()}/admin/trade-in/quotes/${id}/pdf/?format=${format}`);
      expect(one.status()).toBe(200);
      const [a, b] = [await one.body(), await two.body()];
      expect(a.subarray(0, 4).toString()).toBe("%PDF");
      expect(Buffer.compare(a, b), `${format}: la reimpresión cambió`).toBe(0);
    }

    // La página pública (lo que abre el QR), sin sesión: empresa, número, estado y vigencia. Nada más.
    // Each visit is a fresh page, as a QR scan is.
    const anonymous = await browser.newContext({ baseURL: BASE_URL });
    let visitor = await pageOf(anonymous, pageErrors, "visitante");
    const scan = async (target: string) => {
      await visitor.close();
      visitor = await pageOf(anonymous, pageErrors, "visitante");
      await visitor.goto(target, { waitUntil: "domcontentloaded" });
    };
    await visitor.goto(path, { waitUntil: "domcontentloaded" });
    await expect(visitor.getByRole("heading", { name: number })).toBeVisible({ timeout: 60_000 });
    await expect(visitor.getByText("Vigente", { exact: true })).toBeVisible();
    await expect(visitor.getByText(COMPANY_A)).toBeVisible();
    await expect(visitor.locator("time")).toHaveText(happy.validUntil);
    const text = (await visitor.locator("main").innerText()).toLowerCase();
    for (const secret of ["s/", "950", "1000", "1200", INTERNAL.resale, IMEIS.happy.slice(-4), MODEL.toLowerCase(), BRAND.toLowerCase(), CUSTOMER_LAST.toLowerCase()]) {
      expect(text, `la página pública muestra «${secret}»`).not.toContain(secret.toLowerCase());
    }
    await expect(visitor.locator('meta[name="robots"]')).toHaveAttribute("content", /noindex/);
    // What the page is SENT, not only what it draws: exactly the closed list, no amount hiding in the payload.
    const token = path.split("/").pop() ?? "";
    const status = await anonymous.request.get(`${apiBase()}/trade-in/status/${token}/`);
    expect(status.status()).toBe(200);
    const payload = await status.json();
    expect(Object.keys(payload).sort()).toEqual(["company", "quote"]);
    expect(Object.keys(payload.company)).toEqual(["name"]);
    expect(Object.keys(payload.quote).sort()).toEqual(["number", "status", "status_label", "valid_until", "valid_until_display"]);
    expect(payload.quote.status).toBe("valid");
    // A token altered by one character opens nothing, with the one message: in the middle (the revision's uid, so
    // the signature no longer matches) and at the end.
    const swap = (at: number) => token.slice(0, at) + (token[at] === "A" ? "B" : "A") + token.slice(at + 1);
    for (const altered of [swap(10), swap(token.length - 1)]) {
      await scan(`/cotizacion-equipo/${altered}`);
      await expect(visitor.getByRole("heading", { name: "Esta cotización no está disponible" })).toBeVisible({ timeout: 60_000 });
      expect((await anonymous.request.get(`${apiBase()}/trade-in/status/${altered}/`)).status()).toBe(404);
    }

    // Revisar: la revisión 2 nace en borrador con su propia dirección; la 1 queda «Reemplazada», también en su QR.
    await page.getByRole("button", { name: "Revisar" }).click();
    await page.locator("form").getByRole("button", { name: "Crear la revisión" }).click();
    await page.waitForURL((url) => url.pathname.startsWith("/admin/trade-in/quotes/") && !url.pathname.endsWith(`/${id}`), { timeout: 30_000 });
    await expect(page.getByRole("heading", { name: `${number}-R2` })).toBeVisible({ timeout: 60_000 });
    await scan(path);
    await expect(visitor.getByText("Reemplazada", { exact: true })).toBeVisible({ timeout: 60_000 });
    expect(estadoCotizacion(id).stored).toBe("superseded");
    await anonymous.close();
  });

  test("B · NO APTO PARA RECEPCIÓN: un bloqueo termina el flujo sin importes ni pasos siguientes", async ({ browser }) => {
    const page = await as(browser, "valuer");
    await openWizard(page);
    await identify(page, IMEIS.blocked);
    await goStep(page, "Seguridad y procedencia");
    const walker = page.getByRole("region", { name: "Bloqueos de seguridad" });
    await walker.getByRole("group", { name: /^Respuesta: / }).getByRole("button", { name: "Bloqueado" }).click();

    const panel = page.getByRole("alert").filter({ hasText: "NO APTO PARA RECEPCIÓN" });
    await expect(panel).toBeVisible({ timeout: 15_000 });
    await expect(panel).toContainText("Bloqueado por:");
    const section = stepSection(page);
    // Read-only: no answer buttons, no checklist, no customer, no amounts anywhere in the step.
    await expect(walker.getByRole("group", { name: /^Respuesta: / })).toHaveCount(0);
    await expect(walker.getByText("Con un bloqueo marcado no se cambian respuestas")).toBeVisible();
    await expect(page.getByRole("button", { name: "Continuar", exact: true })).toHaveCount(0);
    await expect(page.getByRole("region", { name: "Verificación de identidad" })).toHaveCount(0);
    expect(await section.innerText()).not.toMatch(/S\/\s?\d/);
    const stepper = page.getByRole("navigation", { name: "Pasos de la evaluación" });
    for (const name of ["Estado exterior", "Valorización", "Confirmación"]) {
      await expect(stepper.getByRole("button", { name: new RegExp(name) })).toBeDisabled();
    }

    // The server agrees: nothing is calculated or quoted, whatever the screen offers. A blocked device never shows
    // the customer picker, so the calculation is refused before any value (no customer); the quote, because nothing
    // was calculated.
    const found = evaluacionDe(IMEIS.blocked.slice(-4));
    expect(found).toMatchObject({ status: "draft", computed: null, offered: null, quotes: 0 });
    const calc = await call<{ code?: string }>(api("valuer"), "POST", `/admin/trade-in/assessments/${found.assessment}/calculate/`, {});
    expect([calc.status, calc.body.code], JSON.stringify(calc.body)).toEqual([400, "customer_required"]);
    const quote = await call<{ code?: string }>(api("valuer"), "POST", "/admin/trade-in/quotes/", { assessment: found.assessment });
    expect([quote.status, quote.body.code], JSON.stringify(quote.body)).toEqual([409, "not_calculated"]);
    expect(evaluacionDe(IMEIS.blocked.slice(-4))).toMatchObject({ computed: null, offered: null, quotes: 0 });

    // Closing the check takes its assessment with it.
    await panel.getByRole("button", { name: "Cerrar la comprobación" }).click();
    await panel.getByLabel("Motivo del cierre (sin identificadores)").fill("El cliente no sigue");
    await panel.locator("form").getByRole("button", { name: "Cerrar la comprobación" }).click();
    await expect(page.getByText("La comprobación está cerrada y su evaluación, anulada.")).toBeVisible({ timeout: 15_000 });
    expect(evaluacionDe(IMEIS.blocked.slice(-4))).toMatchObject({ status: "cancelled", check: "closed", quotes: 0 });
  });

  test("C · VENCIDA derivada antes del cron: lista, detalle, servidor y página pública", async ({ browser }) => {
    const page = await as(browser, "valuer");
    await page.goto("/admin/trade-in/quotes", { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: "Cotizaciones de recepción" })).toBeVisible({ timeout: 60_000 });
    const table = page.getByRole("table", { name: "Cotizaciones de recepción" });
    await page.getByLabel("Estado").selectOption("expired");
    const row = table.getByRole("row").filter({ hasText: seed.expired.number });
    await expect(row).toContainText("Vencida", { timeout: 30_000 });
    await expect(row).toContainText(seed.expired.validUntil);
    await page.getByLabel("Estado").selectOption("issued");
    await expect(page.getByText("No hay cotizaciones de recepción con ese estado.").or(table)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole("link", { name: seed.expired.number, exact: true })).toHaveCount(0);

    await page.goto(`/admin/trade-in/quotes/${seed.expired.quote}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: seed.expired.number })).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText("Vencida", { exact: true }).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "El cliente acepta" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Revisar" })).toBeVisible();
    // The stored status is still «issued» (the cron did not run): the server derives the expiry and refuses.
    expect(estadoCotizacion(seed.expired.quote).stored).toBe("issued");
    const accept = await call<{ code?: string }>(api("valuer"), "POST", `/admin/trade-in/quotes/${seed.expired.quote}/accept/`, {});
    expect(accept.status).toBe(409);
    expect(accept.body.code).toBe("expired");

    const anonymous = await browser.newContext({ baseURL: BASE_URL });
    const visitor = await pageOf(anonymous, pageErrors, "visitante");
    await visitor.goto(seed.expired.path, { waitUntil: "domcontentloaded" });
    await expect(visitor.getByText("Vencida", { exact: true })).toBeVisible({ timeout: 60_000 });
    await expect(visitor.getByText("Esta cotización venció.", { exact: false })).toBeVisible();
    await anonymous.close();
  });

  test("D · sin la capacidad no hay acciones y el servidor responde 403", async ({ browser }) => {
    const reader = await as(browser, "reader");
    await reader.goto("/admin/trade-in/assessments/new", { waitUntil: "domcontentloaded" });
    await expect(reader.getByText("Para evaluar equipos usados necesitas el permiso «Comprobar y valorizar equipos usados».")).toBeVisible({ timeout: 60_000 });
    await expect(reader.getByRole("button", { name: "Registrar el equipo y continuar" })).toHaveCount(0);

    await reader.goto("/admin/trade-in/quotes", { waitUntil: "domcontentloaded" });
    await expect(reader.getByRole("heading", { name: "Cotizaciones de recepción" })).toBeVisible({ timeout: 60_000 });
    await expect(reader.getByRole("link", { name: "Evaluar un equipo" })).toHaveCount(0);

    await reader.goto(`/admin/trade-in/quotes/${seed.expired.quote}`, { waitUntil: "domcontentloaded" });
    await expect(reader.getByRole("heading", { name: seed.expired.number })).toBeVisible({ timeout: 60_000 });
    for (const name of ["Aprobar", "No aprobar", "Emitir cotización", "El cliente acepta", "El cliente no acepta", "Revisar", "Anular"]) {
      await expect(reader.getByRole("button", { name, exact: true }), `«${name}» para quien sólo ve`).toHaveCount(0);
    }
    // Reprinting the exact revision is a `view` right (§4): the button, and the server accepts it. That also proves
    // the reader's session and CSRF work, so the 403s below are the capability, not a broken request.
    await expect(reader.getByRole("button", { name: "Imprimir ticket" })).toBeVisible();
    await expect(reader.getByText("Reacondicionamiento (interno)")).toHaveCount(0);
    const reprint = await call(api("reader"), "POST", `/admin/trade-in/quotes/${seed.expired.quote}/print/`, {}, { "Idempotency-Key": `e2e-r-${Date.now()}` });
    expect(reprint.status, JSON.stringify(reprint.body)).toBe(201);
    for (const [path, body] of [
      [`/admin/trade-in/quotes/${seed.expired.quote}/revise/`, {}],
      [`/admin/trade-in/quotes/${happy.id}/accept/`, {}],
      ["/admin/trade-in/assessments/", { device_check: 1, tariff_entry: seed.a.entry }],
    ] as const) {
      const res = await call<{ detail?: string }>(api("reader"), "POST", path, body);
      expect([res.status, res.body.detail], `POST ${path}`).toEqual([403, DENIED]);
    }
    expect(estadoCotizacion(seed.expired.quote).stored).toBe("issued");

    const nobody = await as(browser, "nobody");
    await nobody.goto("/admin/trade-in/quotes", { waitUntil: "domcontentloaded" });
    await expect(nobody.getByText("Para ver las cotizaciones de recepción necesitas el permiso «Ver comprobaciones de parte de pago».")).toBeVisible({ timeout: 60_000 });
    await nobody.goto(`/admin/trade-in/quotes/${seed.expired.quote}`, { waitUntil: "domcontentloaded" });
    await expect(nobody.getByText("Tu cuenta no tiene permiso para esta sección en esta empresa.")).toBeVisible({ timeout: 60_000 });
    await expect(nobody.getByRole("heading", { name: seed.expired.number })).toHaveCount(0);
    for (const path of ["/admin/trade-in/quotes/", `/admin/trade-in/quotes/${seed.expired.quote}/`, "/admin/trade-in/assessments/context/"]) {
      const res = await call<{ detail?: string }>(api("nobody"), "GET", path);
      expect([res.status, res.body.detail], `GET ${path}`).toEqual([403, DENIED]);
    }
  });

  test("E · aislamiento entre empresas: la cotización y el enlace ajenos no existen", async ({ browser }) => {
    const page = await as(browser, "valuer");
    await page.goto(`/admin/trade-in/quotes/${seed.b.quote}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("alert").filter({ hasText: NOT_FOUND })).toHaveText(NOT_FOUND, { timeout: 60_000 });
    await expect(page.getByRole("heading", { name: seed.b.number, exact: true })).toHaveCount(0);
    await expect(page.getByText("Enlace público de esta revisión")).toHaveCount(0);
    const asA = api("valuer");
    for (const path of [
      `/admin/trade-in/quotes/${seed.b.quote}/`,
      `/admin/trade-in/quotes/${seed.b.quote}/?company=${seed.b.company}`,
      `/admin/trade-in/quotes/${seed.b.quote}/pdf/?format=a4`,
      `/admin/trade-in/assessments/context/?company=${seed.b.company}`,
    ]) {
      const res = await call<{ detail?: string }>(asA, "GET", path);
      expect([res.status, res.body.detail], `GET ${path}`).toEqual([404, NOT_FOUND]);
    }
    const print = await call<{ detail?: string }>(asA, "POST", `/admin/trade-in/quotes/${seed.b.quote}/print/`, {}, { "Idempotency-Key": `e2e-x-${Date.now()}` });
    expect([print.status, print.body.detail]).toEqual([404, NOT_FOUND]);
    const list = await call<{ results: { id: number }[] }>(asA, "GET", "/admin/trade-in/quotes/?status=all");
    expect(list.status).toBe(200);
    expect(list.body.results.map((row) => row.id)).not.toContain(seed.b.quote);

    // And the other way round: company B's staff do not reach A's quote.
    await as(browser, "other");
    for (const path of [`/admin/trade-in/quotes/${happy.id}/`, `/admin/trade-in/quotes/${seed.expired.quote}/?company=${seed.a.company}`]) {
      const res = await call<{ detail?: string }>(api("other"), "GET", path);
      expect([res.status, res.body.detail], `GET ${path} desde B`).toEqual([404, NOT_FOUND]);
    }

    // B's public page names B, never A: the token carries its own company and nothing of A's.
    const anonymous = await browser.newContext({ baseURL: BASE_URL });
    const visitor = await pageOf(anonymous, pageErrors, "visitante");
    await visitor.goto(seed.b.path, { waitUntil: "domcontentloaded" });
    await expect(visitor.getByRole("heading", { name: seed.b.number })).toBeVisible({ timeout: 60_000 });
    await expect(visitor.getByText(COMPANY_B)).toBeVisible();
    await expect(visitor.getByText(COMPANY_A)).toHaveCount(0);
    await anonymous.close();
  });

  test("F · 320 px: la evaluación guiada, la lista y la página pública sin desborde", async ({ browser }) => {
    const context = sessions.get("valuer");
    if (!context) throw new Error("valuer no inició sesión");
    const page = await pageOf(context, pageErrors, "valuer-320");
    await page.setViewportSize({ width: 320, height: 640 });
    await openWizard(page);
    await expectNoPageOverflow(page, "evaluación · identificación");
    await identify(page, IMEIS.mobile);
    await expectNoPageOverflow(page, "evaluación · configuración");
    await secure(page, () => expectNoPageOverflow(page, "evaluación · registrar verificación"));
    await expectNoPageOverflow(page, "evaluación · accesorios");
    // A detail on the screen (−10 %) and a healthy battery: APTO CON DESCUENTOS, no approval needed.
    await answerAndCalculate(page, "Con detalle", "92");
    await expectNoPageOverflow(page, "evaluación · valor en vivo");
    await expect(page.getByRole("heading", { name: "Valorización", level: 2 })).toBeVisible({ timeout: 30_000 });
    await expect(stepSection(page).getByText("APTO CON DESCUENTOS").first()).toBeVisible();
    await expect(stepSection(page).getByText("S/ 900.00").first()).toBeVisible();
    // The summary as it finally reads (its lines named by the questions), not the first paint, is what must fit.
    await expect(page.getByRole("region", { name: "Deducciones aplicadas" })).toContainText("Pantalla: Con detalle");
    await expectNoPageOverflow(page, "evaluación · resumen");
    await toReview(page, "Pantalla: Con detalle");
    await expectNoPageOverflow(page, "evaluación · revisión");
    await page.getByRole("button", { name: "Generar la cotización" }).click();
    const quoteBox = page.getByRole("region", { name: /^Cotización CRE-/ });
    await expect(quoteBox).toContainText("Aprobada", { timeout: 30_000 });
    // The quote shows first and the assessment is read again after it: wait for that re-read before clicking.
    await expect(stepSection(page)).toContainText("· Cotizada");
    await quoteBox.getByRole("button", { name: "Emitir cotización" }).click();
    await expect(quoteBox).toContainText("Emitida", { timeout: 30_000 });
    await expect(quoteBox.getByRole("button", { name: "Imprimir ticket" })).toBeVisible();
    await expectNoPageOverflow(page, "evaluación · cotización emitida");

    await page.goto("/admin/trade-in/quotes", { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("table", { name: "Cotizaciones de recepción" })).toBeVisible({ timeout: 60_000 });
    await expectNoPageOverflow(page, "lista de cotizaciones");
    await page.goto(`/admin/trade-in/quotes/${seed.expired.quote}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: seed.expired.number })).toBeVisible({ timeout: 60_000 });
    await expectNoPageOverflow(page, "detalle de la cotización");

    const anonymous = await browser.newContext({ baseURL: BASE_URL, viewport: { width: 320, height: 640 } });
    const visitor = await pageOf(anonymous, pageErrors, "visitante-320");
    await visitor.goto(seed.expired.path, { waitUntil: "domcontentloaded" });
    await expect(visitor.getByText("Vencida", { exact: true })).toBeVisible({ timeout: 60_000 });
    await expectNoPageOverflow(visitor, "página pública");
    await anonymous.close();
  });

  test("G · fase 6: tarifario, reglas y configuración se abren con su capacidad", async ({ browser }) => {
    const approver = await as(browser, "approver");
    await approver.goto("/admin/trade-in/tariff", { waitUntil: "domcontentloaded" });
    const entry = approver.getByRole("table", { name: "Tarifario de parte de pago" }).getByRole("row").filter({ hasText: BRAND });
    await expect(entry).toContainText(`${MODEL} 128 GB`, { timeout: 60_000 });
    await expect(entry).toContainText("S/ 1000.00");
    await expect(entry).toContainText("En vigor");
    await approver.goto("/admin/trade-in/rules", { waitUntil: "domcontentloaded" });
    await expect(approver.getByText("Salud de batería").first()).toBeVisible({ timeout: 60_000 });
    await approver.goto("/admin/trade-in/settings", { waitUntil: "domcontentloaded" });
    await expect(approver.getByText(SOURCE).first()).toBeVisible({ timeout: 60_000 });

    const valuer = await as(browser, "valuer");
    await valuer.goto("/admin/trade-in/tariff", { waitUntil: "domcontentloaded" });
    await expect(valuer.getByText("Tu cuenta no tiene permiso para esta sección en esta empresa.").or(valuer.getByText(/necesitas el permiso/))).toBeVisible({ timeout: 60_000 });
    await expect(valuer.getByText(BRAND)).toHaveCount(0);
  });
});
