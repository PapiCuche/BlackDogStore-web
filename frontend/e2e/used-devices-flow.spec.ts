import { expect, test, type BrowserContext } from "@playwright/test";
import { usedEntry } from "./used-units-support";
import {
  BASE_URL, MODEL, PHONE, api, bytes, expectNoPageOverflow, generarImagenes, limpiarSeminuevos, login, pageOf, publicId,
  recordUploads, sembrarSeminuevos, sentUploads, served, upload, type Pictures, type UsedSeed,
} from "./used-devices-flow-support";

/**
 * USED-DEVICES-FLOW — un seminuevo, de la recepción a la tienda, en Chromium y WebKit
 * (docs/auditoria-seminuevos-2026-12.md §6).
 *
 *   1. El SERVIDOR no publica un seminuevo sin foto confirmada, sin precio o sin inspección aprobada (409 con el
 *      motivo), y la tienda no lo ofrece.
 *   2. Archivos inválidos o maliciosos se rechazan (SVG con script, tipo equivocado, demasiado grande); un políglota
 *      se vuelve a codificar sin su carga; el EXIF (GPS, cámara) no llega al archivo servido.
 *   3. Permisos y empresas: quien sólo ve no sube; quien sólo ajusta inventario no fija precio, no confirma ni publica;
 *      la empresa B no ve, no sube ni cambia las fotos de un equipo de A (404).
 *   4. El recorrido del personal EN EL TELÉFONO (390 px, táctil): evaluar, tomar fotos con la cámara y varias a la vez,
 *      quitar la equivocada, reemplazar, registrar el defecto, reordenar, fijar el precio, aprobar, confirmar las
 *      fotos y publicar; y el cliente ve SÓLO las fotos confirmadas de ese equipo, nunca su IMEI ni su serie.
 *
 * Requiere el backend con `DEFAULT_STOREFRONT_COMPANY_SLUG` = `E2E_USED_SHOP_SLUG` (por omisión `usedfl-tienda`): la
 * tienda pública es la empresa A.
 */

// A first sign-in may wait out the 5/min limit once (62 s): every test has room for it.
test.describe.configure({ mode: "serial", timeout: 180_000 });

let seed: UsedSeed;
let pictures: Pictures;
const sessions: Partial<Record<string, BrowserContext>> = {};

test.beforeAll(() => {
  seed = sembrarSeminuevos();
  pictures = generarImagenes();
});

test.afterAll(async () => {
  for (const context of Object.values(sessions)) await context?.close();
  limpiarSeminuevos();
});

async function as(browser: Parameters<typeof login>[0], who: Parameters<typeof login>[1], viewport?: Parameters<typeof login>[2]) {
  const key = `${who}-${viewport?.width ?? "desk"}`;
  sessions[key] ??= await login(browser, who, viewport);
  return sessions[key]!;
}

const jpeg = (name: string, b64: string) => ({ name, mimeType: "image/jpeg", buffer: bytes(b64) });
const UNITS = "/admin/inventory/units";

type Photo = { id: number; url: string; view: string; public: boolean; attested: boolean; is_primary: boolean };
type UnitBody = { photos: Photo[]; web: { offered: boolean; reasons: string[] }; published_online: boolean };
type PublicModel = { used_units: { id: string; photos: { url: string }[]; imei_hint: string }[] };

test("1 · el servidor no publica sin foto confirmada, sin precio o sin inspección, y la tienda no lo ofrece", async ({ browser }) => {
  const jefe = await as(browser, "jefe");
  for (const [unit, reasons] of [
    [seed.units.noPhoto, ["no_photo"]],
    [seed.units.noPrice, ["no_price"]],
    [seed.units.noInspection, ["not_inspected"]],
  ] as const) {
    const res = await api<{ code: string; reasons: string[] }>(jefe, "POST", `${UNITS}/${unit.id}/publication/`, { published: true });
    expect([res.status, res.body.code, res.body.reasons], `publicar ${unit.serial}`).toEqual([409, "not_ready", reasons]);
  }
  const shop = await api<PublicModel>(jefe, "GET", `/catalog/models/${seed.shop.slug}/`);
  expect(shop.status).toBe(200);
  expect(shop.body.used_units).toEqual([]);

  // The screen says the same: the publish button is not offered while something is missing.
  const page = await pageOf(jefe, [], "jefe");
  await page.goto("/admin/inventory/used", { waitUntil: "domcontentloaded" });
  await usedEntry(page, seed.units.noPhoto.serial).getByRole("button", { name: `Editar ${seed.units.noPhoto.serial}` }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByTestId("publication-blockers")).toContainText("al menos una foto real del equipo");
  await expect(dialog.getByRole("button", { name: "Publicar este equipo" })).toHaveCount(0);
  await page.close();
});

test("2 · archivos inválidos o maliciosos se rechazan; el políglota pierde su carga y el EXIF no llega", async ({ browser }) => {
  const jefe = await as(browser, "jefe");
  const unit = seed.units.files.id;
  const refused = [
    { name: "script.svg", mimeType: "image/svg+xml", buffer: Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>') },
    { name: "equipo.png", mimeType: "image/png", buffer: Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>') },
    { name: "foto.jpg", mimeType: "image/jpeg", buffer: Buffer.from("esto no es una foto") },
    { name: "grande.jpg", mimeType: "image/jpeg", buffer: Buffer.concat([bytes(pictures.photos[0]), Buffer.alloc(8 * 1024 * 1024 + 16)]) },
  ];
  for (const file of refused) {
    const res = await upload<{ field?: string; detail?: string }>(jefe, unit, file, { view: "front" });
    expect([res.status, res.body.field], `${file.name}: ${res.body.detail}`).toEqual([400, "file"]);
  }

  const poly = await upload<UnitBody>(jefe, unit, jpeg("equipo.jpg", pictures.polyglot), { view: "back" });
  expect(poly.status).toBe(200);
  const polyFile = await served(jefe, poly.body.photos[0].url);
  expect([polyFile.status, polyFile.type, polyFile.nosniff]).toEqual([200, "image/jpeg", "nosniff"]);
  expect(polyFile.body.includes("<script")).toBe(false);

  const gps = await upload<UnitBody>(jefe, unit, jpeg("IMG_0001.jpg", pictures.gps), { view: "front" });
  expect(gps.status).toBe(200);
  const gpsFile = await served(jefe, gps.body.photos[1].url);
  expect(gpsFile.status).toBe(200);
  for (const marker of ["Exif", "GPS", "SERIE-CAMARA-QA", "CamaraFabricanteQA"]) {
    expect(gpsFile.body.includes(marker), `«${marker}» en el archivo servido`).toBe(false);
  }
  expect(gps.body.photos[1].url).not.toContain("IMG_0001");
  expect(gps.body.photos.map((photo) => photo.public)).toEqual([false, false]);

  // The texts the buyer reads never carry the full IMEI.
  const leak = await upload<{ code: string }>(jefe, unit, jpeg("a.jpg", pictures.photos[0]), {
    view: "front", alt_text: `IMEI ${seed.units.files.imei}` });
  expect([leak.status, leak.body.code]).toEqual([400, "private_identifier"]);
  const notes = await api<{ code: string }>(jefe, "PATCH", `${UNITS}/${unit}/`, { public_notes: `Serie ${seed.units.files.serial}` });
  expect([notes.status, notes.body.code]).toEqual([400, "private_identifier"]);
});

test("3 · permisos y aislamiento entre empresas", async ({ browser }) => {
  const unit = seed.units.files.id;
  const lector = await as(browser, "lector");
  const read = await api(lector, "GET", `${UNITS}/?search=${encodeURIComponent(seed.units.files.serial)}`);
  expect(read.status, "el lector sí entra (su sesión y su CSRF funcionan)").toBe(200);
  expect((await upload(lector, unit, jpeg("a.jpg", pictures.photos[0]))).status).toBe(403);

  const bodega = await as(browser, "bodega");
  const added = await upload<UnitBody>(bodega, unit, jpeg("a.jpg", pictures.photos[0]), { view: "left" });
  expect(added.status, "quien ajusta inventario sube").toBe(200);
  const mine = added.body.photos[added.body.photos.length - 1];
  for (const [method, path, body] of [
    ["POST", `${UNITS}/${unit}/photos/${mine.id}/attestation/`, { attested: true }],
    ["POST", `${UNITS}/${unit}/inspection/`, { decision: "approved" }],
    ["POST", `${UNITS}/${unit}/publication/`, { published: true }],
    ["PATCH", `${UNITS}/${unit}/`, { sale_price: "999.00" }],
  ] as const) {
    expect((await api(bodega, method, path, body)).status, `${method} ${path}`).toBe(403);
  }

  const ajeno = await as(browser, "ajeno");
  const foreign = [
    () => api(ajeno, "GET", `${UNITS}/${unit}/move-variant/`),
    () => upload(ajeno, unit, jpeg("b.jpg", pictures.photos[1])),
    () => upload(ajeno, unit, jpeg("b.jpg", pictures.photos[1]), { replace: String(mine.id) }),
    () => api(ajeno, "PATCH", `${UNITS}/${unit}/photos/${mine.id}/`, { view: "back" }),
    () => api(ajeno, "DELETE", `${UNITS}/${unit}/photos/${mine.id}/`),
    () => api(ajeno, "POST", `${UNITS}/${unit}/photos/order/`, { order: [mine.id] }),
    () => api(ajeno, "POST", `${UNITS}/${unit}/photos/${mine.id}/attestation/`, { attested: true }),
    () => api(ajeno, "POST", `${UNITS}/${unit}/publication/`, { published: true }),
  ];
  for (const attempt of foreign) expect((await attempt()).status).toBe(404);
  const list = await api(ajeno, "GET", `${UNITS}/?page_size=100`);
  expect(JSON.stringify(list.body)).not.toContain(seed.units.files.imei);
  // And A's photo is still A's, as it was.
  const jefe = await as(browser, "jefe");
  const after = await api<{ results: { id: number; photos: Photo[] }[] }>(jefe, "GET", `${UNITS}/?search=${encodeURIComponent(seed.units.files.serial)}`);
  const still = after.body.results.find((row) => row.id === unit)?.photos.find((photo) => photo.id === mine.id);
  expect([still?.view, still?.attested]).toEqual(["left", false]);
});

test("4 · el recorrido en el teléfono: evaluar, fotografiar, corregir, precio, inspección, publicar; el cliente ve sólo sus fotos", async ({ browser }) => {
  test.setTimeout(300_000);
  const errors: string[] = [];
  const walk = seed.units.walk;
  const jefe = await as(browser, "jefe", PHONE);
  const page = await pageOf(jefe, errors, "jefe");
  await recordUploads(page);
  await page.goto("/admin/inventory/used", { waitUntil: "domcontentloaded" });
  await expect(usedEntry(page, walk.serial)).toBeVisible({ timeout: 60_000 });
  await expectNoPageOverflow(page, "Seminuevos, 390 px");
  await usedEntry(page, walk.serial).getByRole("button", { name: `Editar ${walk.serial}` }).click();
  const dialog = page.getByRole("dialog", { name: new RegExp(MODEL) });
  await expect(dialog).toBeVisible();

  // Technical evaluation.
  await dialog.getByLabel("Batería (%)").fill("88");
  await dialog.getByLabel("Estado estético").selectOption({ index: 1 });
  await dialog.getByLabel("Estado funcional").selectOption("with_faults");
  await dialog.getByLabel("Defectos (los lee el comprador)").fill("Rayón leve en el marco izquierdo");
  await dialog.getByRole("textbox", { name: "Accesorios incluidos", exact: true }).fill("Caja y cable");

  // Photos from the phone: the guide prepares the shot, the camera input takes it.
  const manager = dialog.getByRole("region", { name: /Fotos reales del equipo/ });
  const camera = manager.getByLabel("Tomar foto");
  await expect(camera).toHaveAttribute("capture", "environment");
  await manager.getByTestId("unit-photo-checklist").locator("summary").click();
  await manager.getByRole("button", { name: "Preparar: Frente con la pantalla encendida" }).click();
  await expect(manager.getByLabel("Qué muestra")).toHaveValue("main");
  await camera.setInputFiles(jpeg("camara.jpg", pictures.photos[0]));
  await manager.getByRole("button", { name: "Subir foto", exact: true }).click();
  await expect(manager.getByRole("status")).toContainText("Foto subida");

  // Several at once (the second one is a photo of ANOTHER device, by mistake), and a large one the phone shrinks.
  await manager.getByLabel("Qué muestra").selectOption("back");
  await manager.getByLabel("Texto alternativo").fill("");
  await manager.getByLabel("Nueva foto").setInputFiles([
    jpeg("reverso.jpg", pictures.photos[1]), jpeg("otro.jpg", pictures.wrong), jpeg("grande.jpg", pictures.large)]);
  // Review N5: what LEAVES the phone for the 3200 × 2400 photo is already at most 2400 px. Read from the very Blob the
  // page hands to the upload request (`recordUploads`): the browsers do not expose a multipart file body to the test.
  await manager.getByRole("button", { name: "Subir 3 fotos" }).click();
  await expect(manager.getByRole("status")).toContainText("Se subieron 3 de 3 fotos");
  await expect(manager.getByTestId("unit-photo")).toHaveCount(4);
  await expect.poll(async () => (await sentUploads(page)).filter((sent) => sent.width !== undefined).length).toBe(4);
  const sent = await sentUploads(page);
  const large = sent.find((upload) => upload.name.startsWith("grande"));
  expect(large, `subidas vistas: ${JSON.stringify(sent)}`).toBeTruthy();
  expect([large!.type, Math.max(large!.width!, large!.height!)]).toEqual(["image/jpeg", 2400]);
  expect(large!.width! / large!.height!).toBeCloseTo(3200 / 2400, 2);
  expect(sent.filter((upload) => upload.name.startsWith("reverso")).map((upload) => upload.width)).toEqual([1200]);

  // The wrong photo (the 3rd) is identified and deleted; the 4th becomes the cameras shot by its side and text.
  await manager.getByRole("button", { name: "Eliminar foto 3 (Posterior)" }).click();
  await expect(manager.getByTestId("unit-photo")).toHaveCount(3);
  // The back photo is replaced with a better one: same place, confirmation cleared.
  await manager.getByTestId(/unit-photo-replace-/).nth(1).setInputFiles(jpeg("reverso2.jpg", pictures.photos[3]));
  await expect(manager.getByRole("status")).toContainText("Foto reemplazada");
  await manager.getByRole("button", { name: "Cambiar el lado de la foto 3 (Posterior)" }).click();
  await manager.getByTestId("unit-photo-side-editor").getByLabel("Lado que muestra").selectOption("other");
  await manager.getByTestId("unit-photo-side-editor").getByRole("button", { name: "Guardar lado" }).click();
  await expect(manager.getByRole("status")).toContainText("Lado corregido");

  // The defect, with what it shows.
  await manager.getByRole("button", { name: "Preparar: Cada defecto visible, de cerca" }).click();
  await manager.getByLabel("Qué defecto muestra (lo lee el comprador)").fill("Rayón leve en el marco izquierdo");
  await camera.setInputFiles(jpeg("defecto.jpg", pictures.photos[2]));
  await manager.getByRole("button", { name: "Subir foto", exact: true }).click();
  await expect(manager.getByTestId("unit-photo")).toHaveCount(4);
  // Reorder: the defect goes up to second place, with the keyboard buttons.
  await manager.getByRole("button", { name: "Subir foto 4 (Defecto: Rayón leve en el marco izquierdo)" }).click();
  await expect(manager.getByRole("status")).toContainText("Orden guardado");
  await manager.getByRole("button", { name: "Subir foto 3 (Defecto: Rayón leve en el marco izquierdo)" }).click();
  await expect(manager.getByTestId("unit-photo").nth(1)).toContainText("Defecto: Rayón leve en el marco izquierdo");

  // Price (with its confirmation) and the evaluation are saved together.
  await dialog.getByLabel("Precio de venta (S/)").fill("1899");
  await dialog.getByRole("button", { name: "Guardar" }).click();
  await dialog.getByRole("button", { name: "Sí, guardar este precio" }).click();
  await expect(page.getByText("Equipo guardado.")).toBeVisible();
  await usedEntry(page, walk.serial).getByRole("button", { name: `Editar ${walk.serial}` }).click();
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId("publication-blockers")).toContainText("la inspección aprobada");

  // Inspection approved; the photos confirmed one by one — all but the side shot, which stays private.
  await dialog.getByRole("button", { name: "Aprobar inspección" }).click();
  await expect(dialog.getByTestId("unit-inspection")).toContainText(/aprobada/i);
  await expect(manager.getByTestId("unit-photo-privacy")).toContainText("no muestre el IMEI");
  const confirm = (position: number) => manager.getByRole("checkbox", { name: new RegExp(`^Confirmo que la foto ${position} `) });
  for (const position of [1, 2, 3]) {
    await confirm(position).click();   // controlled: it ticks when the server answers
    await expect(confirm(position)).toBeChecked();
  }
  await dialog.getByRole("button", { name: "Publicar este equipo" }).click();
  await expect(dialog.getByText("Equipo publicado en la tienda en línea.")).toBeVisible();
  await expectNoPageOverflow(page, "ficha del seminuevo, 390 px");

  // Accessibility basics of the ficha: every button and input of the photo manager has a name.
  const unnamed = await manager.evaluate((root) => [...root.querySelectorAll("button, input:not([hidden]), select")]
    .filter((el) => !(el as HTMLElement).hidden && el.getAttribute("aria-hidden") !== "true")
    .filter((el) => {
      const label = el.getAttribute("aria-label") || (el as HTMLInputElement).labels?.[0]?.textContent || el.textContent;
      return !String(label ?? "").trim();
    }).map((el) => el.outerHTML.slice(0, 80)));
  expect(unnamed).toEqual([]);

  // What the server now says: only the three confirmed photos are public.
  const state = await api<{ results: { id: number; photos: Photo[]; web: { offered: boolean } }[] }>(
    jefe, "GET", `${UNITS}/?search=${encodeURIComponent(walk.serial)}`);
  const row = state.body.results.find((item) => item.id === walk.id)!;
  expect(row.web.offered).toBe(true);
  const confirmed = row.photos.filter((photo) => photo.public).map((photo) => photo.url);
  const hidden = row.photos.filter((photo) => !photo.public).map((photo) => photo.url);
  expect([confirmed.length, hidden.length]).toEqual([3, 1]);

  // The customer, on a phone, anonymous: only THIS device's confirmed photos, never its IMEI or serial.
  const customer = await browser.newContext({ viewport: PHONE, isMobile: true, hasTouch: true, baseURL: BASE_URL });
  try {
    const shopPage = await pageOf(customer, errors, "cliente");
    const model = await customer.request.get(`/api/catalog/models/${seed.shop.slug}/`);
    const body = (await model.json()) as PublicModel;
    expect(body.used_units.map((unit) => unit.photos.map((photo) => photo.url))).toEqual([confirmed]);
    const text = JSON.stringify(body);
    for (const secret of [walk.imei, walk.serial, ...hidden.map(publicId), seed.attestedPhoto]) expect(text).not.toContain(secret);
    await shopPage.goto(`/modelo/${seed.shop.slug}?line=used`, { waitUntil: "domcontentloaded" });
    const gallery = shopPage.locator("[data-testid=\"v4-gallery\"]:visible");
    await expect(gallery).toBeVisible({ timeout: 60_000 });
    await expect(gallery.getByRole("button", { name: /^Ver imagen \d de 3/ })).toHaveCount(3);
    const html = await shopPage.content();
    for (const id of confirmed.map(publicId)) expect(html).toContain(id);
    for (const secret of [walk.imei, walk.serial, ...hidden.map(publicId)]) expect(html).not.toContain(secret);
    await expect(shopPage.getByText(`IMEI termina en ${walk.imei.slice(-4)}`).first()).toBeVisible();
    const missingAlt = await shopPage.evaluate(() => [...document.querySelectorAll("img")].filter((img) => !img.hasAttribute("alt")).length);
    expect(missingAlt).toBe(0);
    await expectNoPageOverflow(shopPage, "página del modelo, 390 px");
  } finally {
    await customer.close();
  }
  expect(errors).toEqual([]);
});
