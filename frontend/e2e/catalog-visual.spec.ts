import { test, expect, type APIRequestContext, type Page } from "@playwright/test";
import { apiBase } from "./inventory-first-support";
import { expectNoPageOverflow } from "./trade-in-support";
import {
  BASE_URL, COLOURS, EMPTY_MODEL_NAME, MODEL_NAME, STORE_SLUG, api, apiLogin, finishRoute, limpiarCatalogoVisual, png,
  publicId, sembrarCatalogoVisual, storedFiles, testPicture, type CatvisSeed, type Who,
} from "./catalog-visual-support";

/**
 * CATALOG-VISUAL · fotos por acabado de equipos NUEVOS, de punta a punta, SIN MOCKS: navegador real (Chromium y
 * WebKit), Next real y Django real sobre una base local desechable. Datos y fotos sintéticos (`catalog-visual-support`).
 * Auditoría: docs/auditoria-catalogo-visual-2026-12.md.
 *
 *   DEFAULT_STOREFRONT_COMPANY_SLUG=catvis-tienda-a en el backend, y
 *   E2E_BACKEND_DIR=<backend> E2E_BASE_URL=http://localhost:<puerto> E2E_API_BASE=http://127.0.0.1:<puerto>/api \
 *     npx playwright test e2e/catalog-visual.spec.ts [--browser=webkit]
 *
 *   A  API: subir sin permiso (anónimo 401/403, sólo ver 403, otra empresa 404, color de otra empresa 404) y archivos
 *      maliciosos (texto con nombre .png, SVG con script, HTML con tipo PNG, PNG cortado, GIF, más de 8 MB) se
 *      rechazan sin dejar archivo; un políglota PNG+HTML se acepta sólo como píxeles recodificados, sin el HTML.
 *   B  Aislamiento: la empresa B tiene un modelo con el MISMO slug y su propia foto de «Negro»; la ficha pública de A
 *      (API y página) nunca la muestra, y lo no verificado no sale.
 *   C  Escritorio: Negro → Plata → Azul, cada uno sólo con sus fotos (ningún fotograma con la de otro color, observado
 *      con un MutationObserver), miniaturas, precio, disponibilidad y `?variante=`; la capacidad conserva el color; SIM
 *      y región se conservan cuando hay variante compatible; «Imagen pendiente» sin foto y con foto sin licencia
 *      verificada; variante agotada; recargar con `?variante=` restaura la elección.
 *   D  Móvil (390 px, táctil): sin desborde, chips de 44 px, foto sin deformar, deslizar cambia de foto, teclado y
 *      nombres accesibles; sólo se piden grandes las fotos del acabado elegido.
 *   E  Modelo sin stock: «Agotado», nada que comprar, «Imagen pendiente».
 */

type FinishImage = { id: number; url: string; public: boolean; is_primary: boolean };
type PublicModel = {
  variants: { slug: string; gallery: { url: string }[]; image_pending: boolean }[];
  finish_images: Record<string, ({ url: string } & Record<string, unknown>)[]>;
};

let seed: CatvisSeed;
const sessions: Partial<Record<Who, APIRequestContext>> = {};
/** Public ids of the run's pictures by key: negro1, negro2, plata1, plata2, azul1, verde1, negroB. */
const ids: Record<string, string> = {};

const ERR = (reply: { status: number; body: unknown }) => `${reply.status} ${JSON.stringify(reply.body).slice(0, 300)}`;

async function upload(who: Who, model: number, colour: number, picture: Buffer, extra: Record<string, string>) {
  const reply = await api<FinishImage>(sessions[who]!, "POST", finishRoute(model), { multipart: {
    file: png("prueba.png", picture), color_option_id: String(colour), ...extra,
  } });
  expect(reply.status, ERR(reply)).toBe(201);
  return reply.body;
}

async function verify(who: Who, model: number, image: number) {
  const reply = await api<FinishImage>(sessions[who]!, "PATCH", `${finishRoute(model)}${image}/`, { json: { license_verified: true } });
  expect(reply.status, ERR(reply)).toBe(200);
  expect(reply.body.public).toBe(true);
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser }) => {
  test.setTimeout(240_000);
  seed = sembrarCatalogoVisual();
  sessions.manager = await apiLogin(browser, "manager");
  sessions.viewer = await apiLogin(browser, "viewer");
  sessions.outsider = await apiLogin(browser, "outsider");
  const m = seed.model.id;
  const own = { source_kind: "own_photo" };
  const supplier = { source_kind: "supplier_authorized", license: "Autorización de prueba E2E (sintética)" };
  const stock = { source_kind: "licensed_stock", license: "Licencia de prueba E2E (sintética)" };
  const pics: [string, number, Buffer, Record<string, string>, boolean][] = [
    ["negro1", seed.colour.negro, testPicture(COLOURS.negro, 1), { ...own, view: "main" }, true],
    ["negro2", seed.colour.negro, testPicture(COLOURS.negro, 2), { ...own, view: "back" }, true],
    ["plata1", seed.colour.plata, testPicture(COLOURS.plata, 1), { ...supplier, view: "main" }, true],
    ["plata2", seed.colour.plata, testPicture(COLOURS.plata, 2), { ...supplier, view: "back" }, true],
    ["azul1", seed.colour.azul, testPicture(COLOURS.azul, 1), { ...stock, view: "main" }, true],
    // Verde: uploaded, licence NOT verified — never on the shop (owner, 2026-11-23).
    ["verde1", seed.colour.verde, testPicture(COLOURS.verde, 1), own, false],
  ];
  for (const [key, colour, picture, extra, verified] of pics) {
    const image = await upload("manager", m, colour, picture, { alt_text: "", ...extra });
    ids[key] = publicId(image.url);
    if (verified) await verify("manager", m, image.id);
  }
  // Company B: the same model slug, its own Negro picture, verified — it must never reach A's page.
  const foreign = await upload("outsider", seed.b.model, seed.b.negro, testPicture(COLOURS.negroB, 3), own);
  ids.negroB = publicId(foreign.url);
  await verify("outsider", seed.b.model, foreign.id);
});

test.afterAll(async () => {
  for (const session of Object.values(sessions)) await session?.dispose();
  if (seed) limpiarCatalogoVisual([seed.model.id, seed.empty.id]);
});

// ── A: permissions and hostile files ──────────────────────────────────────────────────────────────────────────────

test("A · subir sin permiso y archivos maliciosos se rechazan sin dejar archivo", async ({ playwright }) => {
  const m = seed.model.id;
  const before = storedFiles([seed.company]);
  const good = () => png("buena.png", testPicture(COLOURS.negro, 3));
  const fields = { color_option_id: String(seed.colour.dorado), source_kind: "own_photo" };

  const anonymous = await playwright.request.newContext();
  const anon = await api(null, "POST", finishRoute(m), { multipart: { file: good(), ...fields } }, anonymous);
  expect([401, 403], ERR(anon)).toContain(anon.status);
  await anonymous.dispose();

  expect((await api(sessions.viewer!, "GET", finishRoute(m))).status).toBe(200);
  const viewer = await api(sessions.viewer!, "POST", finishRoute(m), { multipart: { file: good(), ...fields } });
  expect(viewer.status, ERR(viewer)).toBe(403);

  // Another company's person: A's model does not exist for them, to read or to write.
  expect((await api(sessions.outsider!, "GET", finishRoute(m))).status).toBe(404);
  const outsider = await api(sessions.outsider!, "POST", finishRoute(m), { multipart: { file: good(), ...fields } });
  expect(outsider.status, ERR(outsider)).toBe(404);
  // …nor B's for A, and a colour of B is «not found» on A's model.
  expect((await api(sessions.manager!, "GET", finishRoute(seed.b.model))).status).toBe(404);
  const foreignColour = await api(sessions.manager!, "POST", finishRoute(m), {
    multipart: { file: good(), ...fields, color_option_id: String(seed.b.dorado) } });
  expect(foreignColour.status, ERR(foreignColour)).toBe(404);

  const pngHeader = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const hostile: [string, { name: string; mimeType: string; buffer: Buffer }, number][] = [
    ["texto con nombre y tipo de PNG", { name: "foto.png", mimeType: "image/png", buffer: Buffer.from("esto no es una imagen") }, 400],
    ["SVG con script", { name: "dibujo.svg", mimeType: "image/svg+xml",
      buffer: Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>') }, 400],
    ["SVG con script disfrazado de PNG", { name: "dibujo.png", mimeType: "image/png",
      buffer: Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>') }, 400],
    ["HTML con tipo PNG", { name: "pagina.png", mimeType: "image/png", buffer: Buffer.from("<html><script>alert(1)</script></html>") }, 400],
    ["cabecera PNG y luego HTML", { name: "cortada.png", mimeType: "image/png",
      buffer: Buffer.concat([pngHeader, Buffer.from("<html><script>alert(1)</script></html>")]) }, 400],
    ["GIF", { name: "punto.gif", mimeType: "image/gif",
      buffer: Buffer.from("R0lGODlhAQABAIAAAP///wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw==", "base64") }, 400],
    ["más de 8 MB", { name: "enorme.png", mimeType: "image/png",
      buffer: Buffer.concat([testPicture(COLOURS.negro, 1), Buffer.alloc(8 * 1024 * 1024 + 1)]) }, 413],
  ];
  for (const [what, file, expected] of hostile) {
    const reply = await api(sessions.manager!, "POST", finishRoute(m), { multipart: { file, ...fields } });
    expect(reply.status, `${what}: ${ERR(reply)}`).toBe(expected);
  }
  expect(storedFiles([seed.company]), "un rechazo no deja archivos").toEqual(before);

  // A polyglot (a real PNG with an HTML page after its end) is accepted ONLY as re-encoded pixels: the HTML is gone.
  const payload = "<html><script>alert('catvis')</script></html>";
  const polyglot = await api<FinishImage>(sessions.manager!, "POST", finishRoute(m), { multipart: {
    file: png("poliglota.png", Buffer.concat([testPicture(COLOURS.negro, 3), Buffer.from(payload)])), ...fields } });
  expect(polyglot.status, ERR(polyglot)).toBe(201);
  expect(polyglot.body.public, "sin verificar no está en la tienda").toBe(false);
  const served = await sessions.manager!.get(`${new URL(apiBase()).origin}${polyglot.body.url}`);
  expect(served.status()).toBe(200);
  expect(served.headers()["content-type"]).toBe("image/png");
  expect(served.headers()["x-content-type-options"]).toBe("nosniff");
  const bytes = await served.body();
  expect(bytes.subarray(0, 8).equals(pngHeader)).toBe(true);
  expect(bytes.includes(Buffer.from("<script"))).toBe(false);
  const removed = await api(sessions.manager!, "DELETE", `${finishRoute(m)}${polyglot.body.id}/`);
  expect(removed.status, ERR(removed)).toBe(204);
  expect(storedFiles([seed.company])).toEqual(before);
});

// ── B: isolation on the public contract ──────────────────────────────────────────────────────────────────────────

test("B · la ficha pública de A sólo trae fotos verificadas de A, nunca las de B ni su procedencia", async ({ request }) => {
  expect(seed.b.slug, "mismo slug en las dos empresas").toBe(seed.model.slug);
  const res = await request.get(`${apiBase()}/catalog/models/${seed.model.slug}/`);
  expect(res.status(), `¿el backend usa DEFAULT_STOREFRONT_COMPANY_SLUG=${STORE_SLUG}?`).toBe(200);
  const text = await res.text();
  const model = JSON.parse(text) as PublicModel;
  for (const key of ["negro1", "negro2", "plata1", "plata2", "azul1"]) expect(text, key).toContain(ids[key]);
  expect(text, "foto de la otra empresa").not.toContain(ids.negroB);
  expect(text, "foto sin licencia verificada").not.toContain(ids.verde1);
  expect(Object.keys(model.finish_images).sort()).toEqual(
    [seed.colour.negro, seed.colour.plata, seed.colour.azul].map(String).sort());
  for (const images of Object.values(model.finish_images)) {
    for (const image of images) {
      expect(Object.keys(image).sort()).toEqual(["alt_text", "height", "is_demo", "is_primary", "url", "view", "width"]);
    }
  }
  const pending = Object.fromEntries(model.variants.map((variant) => [variant.slug, variant.image_pending]));
  expect(pending[seed.v.d128.slug]).toBe(true);
  expect(pending[seed.v.v128.slug]).toBe(true);
  expect(pending[seed.v.n128.slug]).toBe(false);
  // B's own slug on A's shop is A's model; B's catalogue is not reachable from here at all.
  const foreignRead = await request.get(`${apiBase()}/catalog/models/${seed.model.slug}-no-existe/`);
  expect(foreignRead.status()).toBe(404);
});

// ── Page helpers ──────────────────────────────────────────────────────────────────────────────────────────────────

const gallery = (page: Page) => page.getByTestId("v4-gallery");
const radio = (page: Page, group: string, name: string) =>
  page.getByRole("radiogroup", { name: new RegExp(`^${group}`) }).getByRole("radio", { name: new RegExp(`^${name}(,|$)`) });

/** The run's picture keys whose ids are in the gallery now (stage and thumbnails). */
async function galleryKeys(page: Page): Promise<string[]> {
  const sources = await gallery(page).locator("img").evaluateAll((images) =>
    images.map((img) => decodeURIComponent(`${img.getAttribute("src") ?? ""} ${img.getAttribute("srcset") ?? ""}`)));
  return Object.entries(ids).filter(([, value]) => sources.some((source) => source.includes(value))).map(([key]) => key).sort();
}

/**
 * Records, at every change of the configurator (a chip's `aria-checked`, a picture added, removed or re-sourced), the
 * colour the colour chips say is chosen AND the pictures the gallery holds at that instant. A test can then say that no
 * frame ever showed a picture of another colour than the chosen one (D-C-1).
 */
async function watchGallery(page: Page, colourGroup: string) {
  await page.evaluate((groupName) => {
    const root = document.querySelector('[data-design="v4"]')!;
    const w = window as unknown as { __catvis: { colour: string; sources: string }[]; __catvisMark: number };
    w.__catvis = [];
    w.__catvisMark = 0;
    const scan = () => {
      const group = [...root.querySelectorAll('[role="radiogroup"]')].find((element) =>
        (document.getElementById(element.getAttribute("aria-labelledby") ?? "")?.textContent ?? "").startsWith(groupName));
      const colour = group?.querySelector('[role="radio"][aria-checked="true"]')?.textContent?.trim() ?? "";
      const sources = [...(root.querySelector('[data-testid="v4-gallery"]')?.querySelectorAll("img") ?? [])]
        .map((img) => decodeURIComponent(`${img.getAttribute("src") ?? ""} ${img.getAttribute("srcset") ?? ""}`)).join(" ");
      w.__catvis.push({ colour, sources });
    };
    new MutationObserver(scan).observe(root, {
      subtree: true, childList: true, attributes: true, attributeFilter: ["src", "srcset", "aria-checked"],
    });
    scan();
  }, colourGroup);
}

/** Starts a new window of observation (what is recorded from now on). */
async function mark(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __catvis: unknown[]; __catvisMark: number };
    w.__catvisMark = w.__catvis.length;
  });
}

/** The run's picture keys of each colour: what a frame with that colour chosen may show. */
const OWN: Record<string, string[]> = {
  Negro: ["negro1", "negro2"], Plata: ["plata1", "plata2"], Azul: ["azul1"], Dorado: [], Verde: [],
};

/** Every frame since the mark: its chosen colour and the run's pictures on screen; and the pictures seen while `colour` was chosen. */
async function framesSinceMark(page: Page, colour: string) {
  const frames = await page.evaluate(() => {
    const w = window as unknown as { __catvis: { colour: string; sources: string }[]; __catvisMark: number };
    return w.__catvis.slice(w.__catvisMark);
  });
  const keyed = frames.map((frame) => ({
    colour: frame.colour,
    keys: Object.entries(ids).filter(([, value]) => frame.sources.includes(value)).map(([key]) => key),
  }));
  const wrong = keyed.filter((frame) => frame.keys.some((key) => !(OWN[frame.colour] ?? []).includes(key)));
  const seen = [...new Set(keyed.filter((frame) => frame.colour === colour).flatMap((frame) => frame.keys))].sort();
  return { wrong, seen };
}

/** A WebKit page error that is only Next cancelling a link prefetch (see its use). */
const CANCELLED_PREFETCH = /\?_rsc=[\w-]+ due to access control checks\.$/;

/**
 * The stage has settled: one picture, loaded (`data-ready`), the cross-fade over — or no picture at all. Waiting for this
 * replaces fixed pauses: after it nothing more is drawn for the current choice.
 */
async function settled(page: Page, pictures: 0 | 1) {
  const layers = page.getByTestId("v4-stage").locator("[data-layer]");
  await expect(layers).toHaveCount(pictures, { timeout: 15_000 });
  if (pictures) await expect(layers.first()).toHaveAttribute("data-ready", "true");
}

const variantParam = (page: Page) => new URL(page.url()).searchParams.get("variante");

async function openModel(page: Page, variant?: string) {
  const query = variant ? `?variante=${encodeURIComponent(variant)}` : "";
  // «load», not «networkidle»: what the tests wait for is said by each of them (a heading, a settled stage).
  const res = await page.goto(`/modelo/${seed.model.slug}${query}`, { waitUntil: "load" });
  expect(res?.status()).toBe(200);
  await expect(page.getByRole("heading", { level: 1, name: MODEL_NAME })).toBeVisible();
  // While the streamed page is swapped in, its photo stage can briefly exist twice: wait for the one page.
  await expect(page.getByTestId("v4-stage")).toHaveCount(1);
  const reject = page.getByRole("button", { name: /Rechazar/ });
  if (await reject.count()) await reject.first().click();
}

async function expectChoice(page: Page, variant: { slug: string; name: string; price: string }, available = true) {
  await expect.poll(() => variantParam(page)).toBe(variant.slug);
  const summary = page.getByTestId("v4-summary");
  await expect(summary).toContainText(variant.name);
  await expect(page.getByTestId("v4-price")).toHaveText(`S/ ${variant.price}`);
  await expect(summary).toContainText(available ? "En stock" : "Agotado");
}

// ── C: desktop ──────────────────────────────────────────────────────────────────────────────────────────────────

test("C · escritorio: Negro → Plata → Azul con sus fotos, capacidad, SIM y región, pendientes y agotado", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  const errors: string[] = [];
  page.on("pageerror", (error) => {
    // WebKit, with the production build, reports every RSC prefetch of a Next link that a navigation cancels as a page
    // error («… ?_rsc=… due to access control checks.»). It is Next's router leaving a page, not this one; Chromium never
    // does it. Only THAT exact message, and only in WebKit, is left out (as in `trade-in-support.ts`).
    if (browser.browserType().name() === "webkit" && CANCELLED_PREFETCH.test(error.message)) return;
    errors.push(error.message);
  });
  await openModel(page, seed.v.n128.slug);
  const { colour, capacity, sim, region } = seed.names;

  // Negro: its two pictures, the main one first, the thumbnails say which one is shown.
  await expect(radio(page, colour, "Negro")).toHaveAttribute("aria-checked", "true");
  await expectChoice(page, seed.v.n128);
  await expect.poll(() => galleryKeys(page)).toEqual(["negro1", "negro2"]);
  const thumbs = gallery(page).getByRole("group", { name: "Elegir foto" }).getByRole("button");
  await expect(thumbs).toHaveCount(2);
  await expect(thumbs.first()).toHaveAttribute("aria-pressed", "true");
  await expect(thumbs.first()).toHaveAccessibleName("Ver imagen 1 de 2");
  const stageImage = page.getByTestId("v4-stage").getByRole("img").last();
  await expect(stageImage).toHaveAttribute("alt", new RegExp(`${MODEL_NAME}.*Negro`));
  await thumbs.nth(1).click();
  await expect(thumbs.nth(1)).toHaveAttribute("aria-pressed", "true");
  await expect.poll(async () => (await page.getByTestId("v4-stage").locator("img").last().getAttribute("src")) ?? "")
    .toContain(ids.negro2);

  await watchGallery(page, colour);
  // Negro → Plata: immediately the Plata variant, only Plata's pictures, never a frame with Negro's.
  await mark(page);
  await radio(page, colour, "Plata").click();
  await expect(radio(page, colour, "Plata")).toHaveAttribute("aria-checked", "true");
  await expect(page.getByRole("radiogroup", { name: new RegExp(`^${colour}`) })).toHaveAccessibleName(new RegExp(`${colour} Plata`));
  await expectChoice(page, seed.v.p128);
  await expect.poll(() => galleryKeys(page)).toEqual(["plata1", "plata2"]);
  await expect(thumbs.first(), "un color nuevo abre en su foto principal").toHaveAttribute("aria-pressed", "true");
  await settled(page, 1);
  expect(await framesSinceMark(page, "Plata")).toEqual({ wrong: [], seen: ["plata1", "plata2"] });

  // Plata → Azul: one picture, no thumbnail strip.
  await mark(page);
  await radio(page, colour, "Azul").click();
  await expectChoice(page, seed.v.a128);
  await expect.poll(() => galleryKeys(page)).toEqual(["azul1"]);
  await expect(gallery(page).getByRole("group", { name: "Elegir foto" })).toHaveCount(0);
  await settled(page, 1);
  expect(await framesSinceMark(page, "Azul")).toEqual({ wrong: [], seen: ["azul1"] });

  // Capacity changes, the colour stays (and so do its pictures).
  await radio(page, capacity, "256 GB").click();
  await expect(radio(page, colour, "Azul")).toHaveAttribute("aria-checked", "true");
  await expectChoice(page, seed.v.a256);
  await expect.poll(() => galleryKeys(page)).toEqual(["azul1"]);
  // A sold-out combination is chosen and said: price, «Agotado», nothing to buy.
  await radio(page, colour, "Negro").click();
  await expectChoice(page, seed.v.n256, false);
  await expect(page.getByTestId("v4-summary").getByRole("button", { name: "Agotado" })).toBeDisabled();
  await expect.poll(() => galleryKeys(page)).toEqual(["negro1", "negro2"]);

  // SIM and region: kept when the new colour has them, moved (and said) when it does not.
  await radio(page, capacity, "128 GB").click();
  await radio(page, sim, "Chip y eSIM").click();
  await expectChoice(page, seed.v.n128chip);
  await expect(radio(page, region, "EE. UU.")).toHaveAttribute("aria-checked", "true");
  await radio(page, colour, "Plata").click();
  await expectChoice(page, seed.v.p128chip);
  await expect(radio(page, sim, "Chip y eSIM")).toHaveAttribute("aria-checked", "true");
  await expect(radio(page, region, "EE. UU.")).toHaveAttribute("aria-checked", "true");
  await radio(page, colour, "Azul").click();
  await expectChoice(page, seed.v.a128);
  await expect(page.getByTestId("v4-choice-adjusted")).toContainText(/no está disponible en Azul/);

  // No authorised picture: «Imagen pendiente», never another colour's photo (none uploaded / licence not verified).
  for (const [name, variant] of [["Dorado", seed.v.d128], ["Verde", seed.v.v128]] as const) {
    await mark(page);
    await radio(page, colour, name).click();
    await expectChoice(page, variant);
    await expect(page.getByRole("img", { name: /^Imagen pendiente/ })).toBeVisible();
    await expect(page.getByTestId("v4-stage").locator("img")).toHaveCount(0);
    await settled(page, 0);
    expect(await framesSinceMark(page, name), `${name}: ninguna foto`).toEqual({ wrong: [], seen: [] });
  }

  // The address restores the choice in the first HTML.
  await openModel(page, seed.v.p256.slug);
  await expect(radio(page, colour, "Plata")).toHaveAttribute("aria-checked", "true");
  await expect(radio(page, capacity, "256 GB")).toHaveAttribute("aria-checked", "true");
  await expect.poll(() => galleryKeys(page)).toEqual(["plata1", "plata2"]);
  expect(await page.content(), "la foto de otra empresa nunca llega al HTML").not.toContain(ids.negroB);
  expect(errors).toEqual([]);
  await context.close();
});

// ── D: mobile ───────────────────────────────────────────────────────────────────────────────────────────────────

test("D · móvil: sin desborde, chips de 44 px, foto sin deformar, deslizar, teclado y peso de imágenes", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const page = await context.newPage();
  /** Every optimised picture asked for: its id and width. */
  const asked: { id: string; w: number }[] = [];
  /** Optimised pictures asked for and not answered yet: the test waits for 0 instead of «networkidle». */
  let inFlight = 0;
  const optimised = (url: string) => new URL(url).pathname === "/_next/image";
  page.on("request", (request) => {
    if (!optimised(request.url())) return;
    inFlight += 1;
    const url = new URL(request.url());
    asked.push({ id: publicId(url.searchParams.get("url") ?? ""), w: Number(url.searchParams.get("w")) });
  });
  page.on("requestfinished", (request) => { if (optimised(request.url())) inFlight -= 1; });
  page.on("requestfailed", (request) => { if (optimised(request.url())) inFlight -= 1; });
  await openModel(page, seed.v.n128.slug);
  await expect.poll(() => galleryKeys(page)).toEqual(["negro1", "negro2"]);
  await expectNoPageOverflow(page, "ficha a 390 px");
  const { colour } = seed.names;

  // Touch targets.
  for (const chip of await page.getByRole("radio").all()) {
    const box = await chip.boundingBox();
    if (box) expect(box.height, await chip.innerText()).toBeGreaterThanOrEqual(44);
  }
  // The photo keeps its proportions: a square box (mobile) and `object-fit: contain` on a portrait picture.
  const stage = page.getByTestId("v4-stage");
  const box = (await stage.boundingBox())!;
  expect(Math.abs(box.width - box.height)).toBeLessThanOrEqual(2);
  const fit = await stage.locator("img").last().evaluate((img: HTMLImageElement) => ({
    fit: getComputedStyle(img).objectFit, natural: img.naturalWidth / Math.max(1, img.naturalHeight),
  }));
  expect(fit.fit).toBe("contain");
  expect(fit.natural).toBeCloseTo(480 / 600, 1);

  // The stage pans vertically and lets the browser pinch-zoom; a horizontal swipe is the page's.
  const touchAction = await stage.evaluate((element) => getComputedStyle(element).touchAction);
  expect(touchAction).toContain("pan-y");
  expect(touchAction).toContain("pinch-zoom");
  // A swipe to the left shows the next picture of the same finish.
  const thumbs = gallery(page).getByRole("group", { name: "Elegir foto" }).getByRole("button");
  // Desktop WebKit has no `Touch` constructor: the events carry the same touch points as plain objects (what the
  // page reads), so both engines run the same swipe.
  const scrolled = () => page.evaluate(() => window.scrollY);
  // Put the thumbnail strip partly above the top edge first: a `scrollIntoView` would now move the page back up to
  // show it, so an unchanged scroll position means only the strip itself scrolled.
  await gallery(page).getByRole("group", { name: "Elegir foto" }).evaluate((strip) => {
    const box = strip.getBoundingClientRect();
    window.scrollTo(0, window.scrollY + box.top + box.height / 2);
  });
  await expect.poll(() => gallery(page).getByRole("group", { name: "Elegir foto" })
    .evaluate((strip) => strip.getBoundingClientRect().top < 0)).toBe(true);
  const before = await scrolled();
  await stage.evaluate((element) => {
    type Point = { identifier: number; clientX: number; clientY: number };
    const fire = (type: string, touches: Point[], changed: Point[]) => {
      const event = new Event(type, { bubbles: true, cancelable: true });
      Object.defineProperty(event, "touches", { value: touches });
      Object.defineProperty(event, "changedTouches", { value: changed });
      element.dispatchEvent(event);
    };
    fire("touchstart", [{ identifier: 1, clientX: 300, clientY: 300 }], [{ identifier: 1, clientX: 300, clientY: 300 }]);
    fire("touchend", [], [{ identifier: 1, clientX: 100, clientY: 305 }]);
  });
  await expect(thumbs.nth(1)).toHaveAttribute("aria-pressed", "true");
  // Only the thumbnail strip may scroll after a swipe: the page stays where it was (two frames later too).
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  expect(await scrolled(), "deslizar la foto no mueve la página").toBe(before);

  // Keyboard: one tab stop per group, arrows choose, the focus ring is visible.
  await radio(page, colour, "Negro").focus();
  await page.keyboard.press("ArrowRight");
  const next = radio(page, colour, "Plata");
  await expect(next).toBeFocused();
  await expect(next).toHaveAttribute("aria-checked", "true");
  const ring = await next.evaluate((element) => {
    const style = getComputedStyle(element);
    return (style.outlineStyle !== "none" && parseFloat(style.outlineWidth) >= 1) || (style.boxShadow !== "none" && style.boxShadow !== "");
  });
  expect(ring, "foco visible").toBe(true);
  await expect.poll(() => galleryKeys(page)).toEqual(["plata1", "plata2"]);
  await settled(page, 1);
  await expect.poll(() => inFlight, { message: "imágenes optimizadas aún en camino" }).toBe(0);

  // Weight: a finish not chosen is only asked for at chip size (≤ 96 px), never as a photo; B's never.
  const big = asked.filter((entry) => entry.w > 96).map((entry) => Object.entries(ids).find(([, value]) => value === entry.id)?.[0])
    .filter(Boolean);
  for (const key of big) expect(["negro1", "negro2", "plata1", "plata2"], `${key} pedida como foto`).toContain(key);
  expect(asked.some((entry) => entry.id === ids.negroB)).toBe(false);
  // Thumbnails load lazily (the stage's first picture is the one with priority).
  await expect(gallery(page).getByRole("group", { name: "Elegir foto" }).locator("img").first()).toHaveAttribute("loading", "lazy");
  await expectNoPageOverflow(page, "ficha a 390 px tras elegir");
  await context.close();
});

// ── E: a model with nothing to sell ─────────────────────────────────────────────────────────────────────────────

test("E · modelo sin stock: «Agotado», nada que comprar e «Imagen pendiente»", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  const res = await page.goto(`/modelo/${seed.empty.slug}`, { waitUntil: "load" });
  expect(res?.status()).toBe(200);
  await expect(page.getByRole("heading", { level: 1, name: EMPTY_MODEL_NAME })).toBeVisible();
  await expect(page.getByTestId("v4-stage"), "la página transmitida ya quedó una sola").toHaveCount(1);
  await expect(page.getByTestId("model-sold-out")).toHaveText("Agotado");
  await expect(page.getByTestId("v4-price")).toHaveText(`S/ ${seed.empty.variant.price}`);
  await expect(page.getByTestId("v4-summary").getByRole("button", { name: "Agotado" })).toBeDisabled();
  await expect(page.getByRole("img", { name: /^Imagen pendiente/ })).toBeVisible();
  await context.close();
});


// ── F: the model's cover follows the same licence rule (COVER-LICENCE-GATE) ─────────────────────────────────────

test("F · portada del modelo: sólo verificada en lista, tarjetas, vista previa y JSON-LD; la externa nunca", async ({ browser, request }) => {
  const EXTERNAL = "https://cdn.fabricante.invalid/portada.png";
  const setCover = async (model: number, address: string) => {
    const reply = await api<{ image_url: string; cover_public: boolean }>(sessions.manager!, "PATCH",
      `/admin/catalog/models/${model}/`, { json: { image_url: address } });
    expect(reply.status, ERR(reply)).toBe(200);
    expect(reply.body.image_url, "el panel guarda la portada tal cual").toBe(address);
    return reply.body.cover_public;
  };
  const cards = async () => {
    const res = await request.get(`${apiBase()}/catalog/models/`);
    expect(res.status()).toBe(200);
    const body = (await res.json()) as { results: { slug: string; image_url: string }[] };
    return Object.fromEntries(body.results.map((row) => [row.slug, row.image_url]));
  };
  const managed = (key: string) => `/api/storefront/images/${ids[key]}`;

  // A verified own photo as the cover of the main model; an external address on the sold-out one.
  expect(await setCover(seed.model.id, managed("negro1"))).toBe(true);
  expect(await setCover(seed.empty.id, EXTERNAL), "el panel dice que la tienda no la muestra").toBe(false);
  let list = await cards();
  expect(list[seed.model.slug]).toBe(managed("negro1"));
  expect(list[seed.empty.slug], "una dirección externa nunca se sirve").toBe("");

  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  // The shop's catalogue cards.
  await page.goto("/product", { waitUntil: "networkidle" });
  const card = (name: string) => page.getByRole("link", { name: new RegExp(name) }).first();
  await expect(card(MODEL_NAME)).toBeVisible();
  await expect.poll(async () => (await card(MODEL_NAME).locator("img").first().getAttribute("src")) ?? "").toContain(ids.negro1);
  await expect(card(EMPTY_MODEL_NAME), "la tarjeta del modelo agotado está, sólo sin portada").toBeVisible();
  await expect(card(EMPTY_MODEL_NAME).locator("img")).toHaveCount(0);
  expect(await page.content()).not.toContain("cdn.fabricante.invalid");

  // The model page: link preview and JSON-LD carry the verified cover; the sold-out one carries no external picture.
  const head = async (slug: string) => {
    await page.goto(`/modelo/${slug}`, { waitUntil: "load" });
    // The JSON-LD streams with the page: read it once its ProductGroup is there.
    await expect.poll(() => page.locator('script[type="application/ld+json"]').evaluateAll((tags) =>
      tags.filter((tag) => (tag.textContent ?? "").includes('"ProductGroup"')).length)).toBe(1);
    const og = await page.locator('meta[property="og:image"]').evaluateAll((tags) => tags.map((tag) => tag.getAttribute("content") ?? ""));
    const groups = await page.locator('script[type="application/ld+json"]').evaluateAll((tags) =>
      tags.flatMap((tag) => { const block = JSON.parse(tag.textContent ?? "null"); return Array.isArray(block) ? block : [block]; }));
    const group = groups.find((block: { "@type"?: string }) => block?.["@type"] === "ProductGroup") as { image?: string[] } | undefined;
    return { og, image: group?.image ?? [], html: await page.content() };
  };
  const main = await head(seed.model.slug);
  expect(main.og.some((url) => url.includes(ids.negro1))).toBe(true);
  expect(main.image.some((url) => url.includes(ids.negro1))).toBe(true);
  const empty = await head(seed.empty.slug);
  expect(empty.og.some((url) => url.includes("cdn.fabricante.invalid"))).toBe(false);
  expect(empty.image).toEqual([]);
  expect(empty.html).not.toContain("cdn.fabricante.invalid");

  // Verification of #489: our image path written with a domain — another one, or the shop's own — is refused with a
  // clear message (the shop would never show it); the cover stays what it was.
  for (const host of ["https://attacker.invalid", new URL(BASE_URL).origin]) {
    const refused = await api<{ field?: string; detail?: string }>(sessions.manager!, "PATCH",
      `/admin/catalog/models/${seed.empty.id}/`, { json: { image_url: `${host}${managed("negro1")}` } });
    expect(refused.status, ERR(refused)).toBe(400);
    expect(refused.body.field).toBe("image_url");
    expect(refused.body.detail).toContain("Usar como portada del modelo");
  }
  list = await cards();
  expect(list[seed.empty.slug]).toBe("");
  expect((await head(seed.empty.slug)).html).not.toContain("attacker.invalid");

  // An upload nobody verified is not served either; verifying its licence publishes it.
  expect(await setCover(seed.empty.id, managed("verde1"))).toBe(false);
  list = await cards();
  expect(list[seed.empty.slug]).toBe("");
  const verde = (await api<{ finishes: { images: { id: number; url: string }[] }[] }>(sessions.manager!, "GET", finishRoute(seed.model.id)))
    .body.finishes.flatMap((finish) => finish.images).find((image) => image.url.includes(ids.verde1))!;
  const verified = await api(sessions.manager!, "PATCH", `${finishRoute(seed.model.id)}${verde.id}/`, { json: { license_verified: true } });
  expect(verified.status, ERR(verified)).toBe(200);
  list = await cards();
  expect(list[seed.empty.slug]).toBe(managed("verde1"));
  await context.close();
});
