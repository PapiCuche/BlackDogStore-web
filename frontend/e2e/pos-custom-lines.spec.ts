import path from "node:path";
import { test, expect, type Page } from "@playwright/test";
import { shell } from "./inventory-first-support";

/**
 * POS-CUSTOM-01 — venta personalizada en caja, en navegador real y SIN MOCKS DEL BACKEND.
 *
 * Quien tiene `sales.pos.custom_lines` agrega en la misma venta un producto del catálogo, un producto físico
 * escrito a mano y un servicio; el total lo calcula el servidor; se cobra con boleta (BETA: se numera, no se
 * firma ni se envía) y la pantalla final avisa que la entrega del producto escrito queda pendiente. El pedido
 * guarda las líneas con su descripción, su unidad y sin salida de stock propia.
 *
 * Necesita un backend local con la base sembrada (`seed_demo_users --fiscal-beta`), el permiso concedido a
 * `E2E_CUSTOM_USER` (por defecto `dev_sales`) y un producto `E2E_CUSTOM_CATALOG` con stock en la sucursal.
 * Con `E2E_SCREENSHOTS=<carpeta>` deja capturas a 1280 y 390 px (fuera del repositorio).
 */

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:3002";
const API = process.env.E2E_API_BASE ?? "http://127.0.0.1:8100/api";
const USER = process.env.E2E_CUSTOM_USER ?? "dev_sales";
const PASSWORD = process.env.E2E_CUSTOM_PASSWORD ?? "Demo123!";
const CATALOG = process.env.E2E_CUSTOM_CATALOG ?? "Cable USB-C 1 m";
const SHOTS = process.env.E2E_SCREENSHOTS ?? "";
const RUN = Date.now().toString(36);
const GOOD = `Adaptador importado ${RUN}`;
const SERVICE = `Configuración y migración de datos ${RUN}`;

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: true });
}

async function login(page: Page) {
  const host = new URL(BASE).hostname;
  const api = API.replace("127.0.0.1", host);
  const res = await page.context().request.post(`${api}/auth/login/`, { data: { username: USER, password: PASSWORD } });
  expect(res.status(), "inicio de sesión").toBe(200);
  await page.context().request.get(`${api}/auth/csrf/`);
}

async function openTill(page: Page) {
  await page.goto("/admin/sales/pos", { waitUntil: "networkidle" });
  await expect(page.getByLabel("Escanear código"), "el punto de venta no cargó").toBeVisible({ timeout: 30_000 });
}

async function addCustom(page: Page, { kind, description, quantity, price }: {
  kind: "good" | "service"; description: string; quantity: string; price: string;
}) {
  // POS-QUICK-ITEM-01: «Accesorio» por defecto; «Servicio» para un servicio.
  await page.getByRole("button", { name: /agregar artículo rápido/i }).first().click();
  const form = page.getByRole("form", { name: "Artículo rápido" });
  if (kind === "service") await form.getByLabel("Servicio").check();
  await form.getByLabel(/^Descripción/).fill(description);
  await form.getByLabel("Cantidad").fill(quantity);
  await form.getByLabel("Precio unitario con IGV").fill(price);
  return form;
}

test.describe("venta personalizada en caja", () => {
  test.describe.configure({ mode: "serial" });

  test("A · catálogo + producto escrito + servicio, con boleta y entrega pendiente", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await login(page);
    await openTill(page);

    await page.getByPlaceholder("Por nombre o código").fill(CATALOG);
    await page.getByRole("button", { name: new RegExp(CATALOG.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")) }).first().click();

    const form = await addCustom(page, { kind: "good", description: GOOD, quantity: "2", price: "35.50" });
    await expect(form.getByText("Unidad (NIU)")).toBeVisible();
    await expect(form.getByText("Gravado con IGV")).toBeVisible();
    await shot(page, "01-formulario-producto");
    await form.getByRole("button", { name: "Agregar a la venta" }).click();

    const service = await addCustom(page, { kind: "service", description: SERVICE, quantity: "1", price: "80" });
    await expect(service.getByText("Servicio (ZZ)")).toBeVisible();
    await service.getByRole("button", { name: "Agregar a la venta" }).click();

    // 49.00 + 2 × 35.50 + 80.00 = 200.00, calculado por el servidor.
    const review = page.getByRole("region", { name: "Revisar la venta" });
    await expect(review.getByText(GOOD)).toBeVisible({ timeout: 15_000 });
    await expect(review.getByText(SERVICE)).toBeVisible();
    await shot(page, "02-carrito-mixto");

    await page.getByLabel("Tipo de comprobante").selectOption("boleta");
    await page.getByRole("checkbox").first().check();
    await page.getByLabel("Efectivo recibido").fill("200");
    await expect(page.getByText(/200[.,]00/).first()).toBeVisible();
    await shot(page, "03-revision");
    await page.getByRole("button", { name: "Cobrar", exact: true }).click();

    await expect(page.getByText("Venta registrada")).toBeVisible({ timeout: 30_000 });
    await expect(page.locator("[data-custom-delivery-pending]")).toBeVisible();
    await shot(page, "04-venta-registrada");

    const order = shell<{ kinds: string[]; units: string[]; descriptions: string[]; exits: number[];
      fulfillment: string; document: string; signed: boolean; total: string }>(`
from store.models import FiscalDocument, Order, StockMovement
o = Order.objects.filter(items__description_snapshot=data['good']).distinct().get()
items = list(o.items.order_by('pk'))
d = FiscalDocument.objects.get(order=o)
out({'kinds': [i.line_kind for i in items], 'units': [i.unit_code for i in items],
     'descriptions': [i.description_snapshot for i in items],
     'exits': list(StockMovement.objects.filter(order=o).values_list('product__system_role', flat=True)),
     'fulfillment': o.fulfillment_status, 'document': f'{d.series_ref.series}-{d.number}', 'signed': bool(d.signed_xml),
     'total': str(o.total)})
`, { good: GOOD });
    expect(order.kinds).toEqual(["catalog", "custom_good", "custom_service"]);
    expect(order.units).toEqual(["", "NIU", "ZZ"]);
    expect(order.descriptions.slice(1)).toEqual([GOOD, SERVICE]);
    expect(order.exits).toEqual([""]);            // sólo la salida del producto del catálogo
    expect(order.fulfillment).toBe("pending");
    expect(order.total).toBe("200.00");
    expect(order.document).toMatch(/^B001-\d+$/);
    expect(order.signed).toBe(false);             // la caja numera; firmar es otro paso
  });

  test("B · 390 px: el formulario cabe y explica qué hacer con un equipo con IMEI", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await login(page);
    await openTill(page);
    const form = await addCustom(page, { kind: "good", description: "Funda de importación", quantity: "1", price: "1" });
    await expect(form.getByText(/IMEI o serie\? Ingrésalo primero en inventario/)).toBeVisible();
    const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(over, "desborde horizontal").toBeLessThanOrEqual(1);
    await shot(page, "05-formulario-movil");
  });

  test("C · lo buscado no está en el catálogo: un clic y se vende como artículo rápido", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await login(page);
    await openTill(page);
    const term = `Mica privacidad ${RUN}`;
    await page.getByPlaceholder("Por nombre o código").fill(term);
    const hint = page.locator("[data-quick-item-hint]");
    await expect(hint).toBeVisible({ timeout: 15_000 });
    await shot(page, "06-no-esta-en-catalogo");
    await hint.getByRole("button", { name: "+ Agregar artículo rápido" }).click();
    const form = page.getByRole("form", { name: "Artículo rápido" });
    await expect(form.getByLabel(/^Descripción/)).toHaveValue(term);
    await form.getByLabel("Precio unitario con IGV").fill("25");
    await form.getByLabel("Repuesto").check();
    await shot(page, "07-articulo-rapido-precargado");
    await form.getByRole("button", { name: "Agregar a la venta" }).click();
    await expect(page.getByRole("region", { name: "Revisar la venta" }).getByText(term)).toBeVisible({ timeout: 15_000 });
  });

  test("D · «Guardar para futuras ventas» abre Registrar artículo precargado, oculto y sin el texto en la URL", async ({ page, context }) => {
    // Needs `products.manage` on E2E_CUSTOM_USER (the local seed grants it with the custom-lines role).
    await page.setViewportSize({ width: 1280, height: 900 });
    await login(page);
    await openTill(page);
    const name = `Cargador genérico ${RUN}`;
    const form = await addCustom(page, { kind: "good", description: name, quantity: "1", price: "35.40" });
    await form.getByRole("button", { name: "Agregar a la venta" }).click();
    const [popup] = await Promise.all([
      context.waitForEvent("page"),
      page.getByRole("button", { name: "Guardar para futuras ventas" }).first().click(),
    ]);
    await popup.waitForLoadState("networkidle");
    expect(popup.url()).toContain("from=pos&prefill=");
    expect(decodeURIComponent(popup.url())).not.toContain("Cargador");
    await expect(popup.getByText("Datos del artículo")).toBeVisible({ timeout: 30_000 });
    await expect(popup.locator("#reg-name")).toHaveValue(name);
    await expect(popup.locator("#reg-price")).toHaveValue("35.40");
    await expect(popup.locator("#reg-online")).toHaveValue("no");
    await popup.close();
  });
});
