import { test, expect, type Browser, type BrowserContext, type Page, type Response } from "@playwright/test";
import { call } from "./inventory-first-support";
import { expectNoPageOverflow, pageOf } from "./trade-in-support";
import {
  COMPANY_A, COMPANY_B, SECRETS, SOL_USER, VIEWPORTS, limpiar, login, sembrar, versiones,
  type FiscalSeed, type Who,
} from "./fiscal-credentials-support";

/**
 * G6-1 — Configuración › Credenciales SUNAT de punta a punta (docs/adr-g6-fiscal-credentials-per-company.md), SIN
 * MOCKS: navegador real, Next real y Django real sobre una base local desechable. Datos SINTÉTICOS de la corrida
 * (`fiscal-credentials-support.ts`): RUC inventados, Clave SOL inventada y un certificado de prueba generado en la
 * siembra. No se llama a SUNAT («Comprobar» es local y «Probar conexión» está deshabilitado).
 *
 *   E2E_BACKEND_DIR=<backend> E2E_BASE_URL=http://localhost:3002 E2E_API_BASE=http://127.0.0.1:8100/api \
 *     npx playwright test e2e/fiscal-credentials.spec.ts [--browser=webkit]
 *
 * El backend necesita `APP_CONFIG_ENCRYPTION_KEY` (una clave Fernet desechable de la corrida).
 *
 * Escenarios (seriales; tres personas, cada una entra una vez y cambia de ancho en la misma sesión):
 *   A  1280 px · la responsable fiscal designada: borrador → comprobar → activar (BETA) → rotar (versión 2, la 1 queda
 *      «Reemplazada» y sin secretos en la base) → nunca ve ni recibe un secreto; PRODUCCIÓN no le ofrece activar
 *      ni revocar (sólo el MASTER, P2).
 *   B  390 px · la misma: un borrador nuevo, comprobarlo y descartarlo, sin desborde horizontal.
 *   C  320 px · la misma: el panel con su historial, sin desborde; revocar BETA borra los secretos.
 *   D  la lectora: ve el estado, no tiene formulario y el servidor le niega escribir (403); 390 y 320 sin desborde.
 *   E  aislamiento: la responsable de otra empresa ve SU empresa y el servidor le niega la de A (403).
 */

const URL_PANEL = "/admin/settings/fiscal-credentials";
const sessions = new Map<Who, BrowserContext>();
const pageErrors: string[] = [];
/** Cada respuesta de la API de credenciales que vio el navegador, para buscar secretos en ella. */
const apiBodies: string[] = [];
let seed: FiscalSeed;

async function as(browser: Browser, who: Who): Promise<Page> {
  let context = sessions.get(who);
  if (!context) {
    context = await login(browser, who);
    sessions.set(who, context);
  }
  const page = await pageOf(context, pageErrors, who);
  page.on("response", (res: Response) => {
    if (res.url().includes("/admin/fiscal-credentials/")) {
      res.text().then((text) => apiBodies.push(text)).catch(() => undefined);
    }
  });
  return page;
}

function api(who: Who) {
  const context = sessions.get(who);
  if (!context) throw new Error(`${who} no inició sesión`);
  return context.request;
}

const card = (page: Page, env: "BETA" | "PRODUCCIÓN") => page.getByRole("region", { name: `Credenciales ${env}` });

async function openPanel(page: Page, company: string) {
  await page.goto(URL_PANEL, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "Credenciales SUNAT" })).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(`Empresa: ${company}`)).toBeVisible({ timeout: 30_000 });
}

/** Lo que pinta la página y lo que guarda su almacenamiento: ningún secreto, en ningún ancho. */
async function expectNoSecretRendered(page: Page, where: string) {
  const html = await page.content();
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
  for (const value of [...Object.values(SECRETS), seed.p12.slice(40, 80)]) {
    expect(html.includes(value), `secreto pintado en ${where}`).toBe(false);
    expect(stored.includes(value), `secreto guardado en el navegador en ${where}`).toBe(false);
  }
  // Los campos de clave siguen vacíos después de cada acción: lo escrito se envía y se olvida.
  for (const input of await page.locator('input[type="password"]').all()) {
    expect(await input.inputValue()).toBe("");
  }
}

async function fillDraft(page: Page, { solUser, sol, withCertificate }: { solUser?: string; sol: string; withCertificate: boolean }) {
  const beta = card(page, "BETA");
  if (solUser) await beta.getByLabel("Usuario SOL (BETA)").fill(solUser);
  await beta.getByLabel("Clave SOL (BETA)").fill(sol);
  if (withCertificate) {
    await beta.getByLabel("Certificado .p12 (BETA)").setInputFiles({
      name: "certificado-de-prueba.p12", mimeType: "application/x-pkcs12", buffer: Buffer.from(seed.p12, "base64"),
    });
    await beta.getByLabel("Contraseña del certificado (BETA)").fill(SECRETS.p12Password);
  }
  await beta.getByRole("button", { name: "Guardar borrador" }).click();
  await expect(beta.getByRole("status")).toContainText("Borrador guardado", { timeout: 30_000 });
}

async function verifyDraft(page: Page) {
  const beta = card(page, "BETA");
  await beta.getByRole("button", { name: "Comprobar (sin conectar con SUNAT)" }).click();
  await expect(beta.getByRole("status")).toContainText("Comprobación local: no se llamó a SUNAT", { timeout: 30_000 });
}

/** El panel pide el texto con `window.prompt`: se responde con el que el servidor exige. */
async function confirmWith(page: Page, word: string, action: () => Promise<void>) {
  page.once("dialog", (dialog) => void dialog.accept(word));
  await action();
}

// A second engine's pass within the minute of the first one's sign-ins waits out the 5/min limit once (62 s).
test.describe.configure({ mode: "serial", timeout: 180_000 });

test.beforeAll(() => {
  seed = sembrar();
});

test.afterAll(async () => {
  for (const context of sessions.values()) await context.close();
  limpiar();
});

test.afterEach(() => {
  expect(pageErrors, "errores de JavaScript en la pantalla").toEqual([]);
});

test("A · 1280 px: la responsable fiscal prepara, comprueba, activa y rota BETA sin ver ningún secreto", async ({ browser }) => {
  const page = await as(browser, "officer");
  await page.setViewportSize(VIEWPORTS.desktop);
  await openPanel(page, COMPANY_A);
  const beta = card(page, "BETA");
  await expect(beta.getByText("Sin credenciales activas")).toBeVisible();
  await expect(page.getByRole("button", { name: "Probar conexión con SUNAT" }).first()).toBeDisabled();

  await fillDraft(page, { solUser: SOL_USER, sol: SECRETS.sol, withCertificate: true });
  await expectNoSecretRendered(page, "borrador guardado");
  await expect(beta.getByText(/^US•+$/).first()).toBeVisible();
  await verifyDraft(page);
  await confirmWith(page, "ACTIVAR", () => beta.getByRole("button", { name: "Activar BETA" }).click());
  await expect(beta.getByRole("status")).toContainText("Credenciales activadas", { timeout: 30_000 });
  await expect(beta.getByText("Activa · versión 1")).toBeVisible();

  // Rotar sólo la Clave SOL: el borrador nuevo hereda el certificado.
  await fillDraft(page, { sol: SECRETS.solRotated, withCertificate: false });
  await verifyDraft(page);
  await confirmWith(page, "ACTIVAR", () => beta.getByRole("button", { name: "Activar BETA" }).click());
  await expect(beta.getByText("Activa · versión 2")).toBeVisible({ timeout: 30_000 });
  await expect(beta.getByText(/Versión 1 · Reemplazada/)).toBeVisible();
  expect(versiones().filter((row) => row.environment === "beta")).toEqual([
    { environment: "beta", version: 1, status: "retired", sealed: false },
    { environment: "beta", version: 2, status: "active", sealed: true },
  ]);

  // PRODUCCIÓN: el aviso, y ni activar ni revocar para quien no es el MASTER (P2).
  const production = card(page, "PRODUCCIÓN");
  await expect(production.getByRole("note")).toContainText("sólo del administrador de la plataforma");
  await expect(production.getByRole("button", { name: /Activar PRODUCCIÓN|Revocar PRODUCCIÓN|Descartar borrador/ }))
    .toHaveCount(0);

  await expectNoSecretRendered(page, "tras rotar");
  await expectNoPageOverflow(page, "panel a 1280 px");
});

test("B · 390 px: un borrador nuevo se comprueba y se descarta, sin desborde", async ({ browser }) => {
  const page = await as(browser, "officer");
  await page.setViewportSize(VIEWPORTS.mobile);
  await openPanel(page, COMPANY_A);
  await expectNoPageOverflow(page, "panel a 390 px");
  await fillDraft(page, { sol: SECRETS.solMobile, withCertificate: false });
  await verifyDraft(page);
  await expectNoPageOverflow(page, "borrador comprobado a 390 px");
  const beta = card(page, "BETA");
  await beta.getByRole("button", { name: "Descartar borrador" }).click();
  await expect(beta.getByRole("status")).toContainText("Borrador descartado", { timeout: 30_000 });
  await expect(beta.getByText("Activa · versión 2")).toBeVisible();
  await expectNoSecretRendered(page, "390 px");
});

test("C · 320 px: el historial cabe y revocar BETA borra los secretos", async ({ browser }) => {
  const page = await as(browser, "officer");
  await page.setViewportSize(VIEWPORTS.narrow);
  await openPanel(page, COMPANY_A);
  const beta = card(page, "BETA");
  await expect(beta.getByText(/Versión 1 · Reemplazada/)).toBeVisible();
  await expectNoPageOverflow(page, "panel a 320 px");
  await confirmWith(page, "REVOCAR", () => beta.getByRole("button", { name: "Revocar BETA" }).click());
  await expect(beta.getByRole("status")).toContainText("Credenciales revocadas", { timeout: 30_000 });
  await expect(beta.getByText("Sin credenciales activas")).toBeVisible();
  await expect(beta.getByText(/Versión 2 · Revocada/)).toBeVisible();
  expect(versiones().filter((row) => row.environment === "beta").every((row) => !row.sealed)).toBe(true);
  await expectNoPageOverflow(page, "historial a 320 px");
  await expectNoSecretRendered(page, "320 px");
});

test("D · la lectora ve el estado, no escribe; 390 y 320 px sin desborde", async ({ browser }) => {
  const page = await as(browser, "reader");
  await openPanel(page, COMPANY_A);
  await expect(page.getByRole("button", { name: "Guardar borrador" })).toHaveCount(0);
  await expect(card(page, "BETA").getByText(/Versión 2 · Revocada/)).toBeVisible();
  const refused = await call(api("reader"), "PUT", `/admin/fiscal-credentials/beta/draft/?company=${seed.a}`,
    { sol_user: "X", secrets: { sol_password: "no-NoEsReal" }, version: null });
  expect(refused.status).toBe(403);
  for (const viewport of [VIEWPORTS.mobile, VIEWPORTS.narrow]) {
    await page.setViewportSize(viewport);
    await expectNoPageOverflow(page, `lectora a ${viewport.width} px`);
  }
  await expectNoSecretRendered(page, "lectora");
});

test("E · otra empresa: ve la suya y el servidor le niega la de A", async ({ browser }) => {
  const page = await as(browser, "outsider");
  await openPanel(page, COMPANY_B);
  await expect(page.getByText(COMPANY_A)).toHaveCount(0);
  const read = await call(api("outsider"), "GET", `/admin/fiscal-credentials/?company=${seed.a}`);
  expect(read.status).toBe(403);
  const write = await call(api("outsider"), "PUT", `/admin/fiscal-credentials/beta/draft/?company=${seed.a}`,
    { sol_user: "X", secrets: {}, version: null });
  expect(write.status).toBe(403);
});

test("ninguna respuesta de la API de credenciales llevó un secreto", () => {
  expect(apiBodies.length).toBeGreaterThan(5);
  const all = apiBodies.join("\n");
  for (const value of [...Object.values(SECRETS), seed.p12.slice(40, 80)]) {
    expect(all.includes(value), "secreto en una respuesta de la API").toBe(false);
  }
});
