import type { Page } from "@playwright/test";
import { cancelledApiFetchUrl, isCancelledWebKitFetch, watchPageErrors } from "@/e2e/webkit-cancelled-fetch";

/**
 * STAB-DOCS-R23: el filtro de los `fetch` que una navegación cancela y WebKit informa como error de la página. Sólo
 * esas formas exactas se dejan fuera; cualquier otro error de la pantalla sigue haciendo fallar el E2E.
 */
const BASE = "http://localhost:3002";
const API = "http://localhost:3002/api/admin/trade-in/rules/versions/3/";
// Tal como lo entrega Playwright en WebKit (CI 2026-12-06/07): partido por el «:» del esquema.
const RECORDED = { name: "Fetch API cannot load http", message: "/localhost:3002/api/admin/trade-in/rules/versions/3/ due to access control checks." };
const FULL = { name: "", message: `Fetch API cannot load ${API} due to access control checks.` };

describe("fetch cancelado por una navegación en WebKit", () => {
  it("reconoce la forma grabada en CI y el texto entero", () => {
    expect(cancelledApiFetchUrl(RECORDED, BASE)).toBe(API);
    expect(cancelledApiFetchUrl(FULL, BASE)).toBe(API);
  });

  it("no reconoce otro origen, otra ruta ni otro mensaje", () => {
    const other = { name: "Fetch API cannot load http", message: "/evil.example/api/x/ due to access control checks." };
    expect(cancelledApiFetchUrl(other, BASE)).toBeNull();
    expect(cancelledApiFetchUrl({ ...RECORDED, message: "/localhost:3003/api/x/ due to access control checks." }, BASE)).toBeNull();
    expect(cancelledApiFetchUrl({ ...RECORDED, message: "/localhost:3002/admin/x due to access control checks." }, BASE)).toBeNull();
    expect(cancelledApiFetchUrl({ ...RECORDED, message: "/localhost:3002/api/x/ failed." }, BASE)).toBeNull();
    expect(cancelledApiFetchUrl({ name: "TypeError", message: "Load failed" }, BASE)).toBeNull();
    expect(cancelledApiFetchUrl({ name: "TypeError", message: "x is undefined /localhost:3002/api/x/ due to access control checks." }, BASE)).toBeNull();
  });

  it("sólo en WebKit, y sólo para un GET que la página pidió", () => {
    const gets = new Set([API]);
    expect(isCancelledWebKitFetch("webkit", RECORDED, BASE, gets)).toBe(true);
    expect(isCancelledWebKitFetch("chromium", RECORDED, BASE, gets)).toBe(false);
    expect(isCancelledWebKitFetch("webkit", RECORDED, BASE, new Set())).toBe(false);
    const prefetch = { name: "Fetch API cannot load http", message: "/localhost:3002/admin/trade-in?_rsc=abc12 due to access control checks." };
    expect(isCancelledWebKitFetch("webkit", prefetch, BASE, new Set())).toBe(true);
    expect(isCancelledWebKitFetch("chromium", prefetch, BASE, new Set())).toBe(false);
  });

  it("watchPageErrors deja fuera el GET cancelado y conserva los errores reales", () => {
    const handlers: Record<string, (arg: unknown) => void> = {};
    let browserName = "webkit";
    const page = {
      on: (event: string, handler: (arg: unknown) => void) => { handlers[event] = handler; },
      context: () => ({ browser: () => ({ browserType: () => ({ name: () => browserName }) }) }),
    } as unknown as Page;
    const errors: string[] = [];
    watchPageErrors(page, errors, "approver", BASE);

    handlers.pageerror(RECORDED); // la página no lo pidió con GET: se anota
    handlers.request({ method: () => "POST", url: () => API });
    handlers.pageerror(RECORDED); // un POST no basta
    handlers.request({ method: () => "GET", url: () => API });
    handlers.pageerror(RECORDED); // ahora sí: GET del mismo origen cancelado
    handlers.pageerror({ name: "TypeError", message: "undefined is not an object" });
    browserName = "chromium";
    handlers.pageerror(RECORDED);

    expect(errors).toEqual([
      `approver: ${RECORDED.message}`,
      `approver: ${RECORDED.message}`,
      "approver: undefined is not an object",
      `approver: ${RECORDED.message}`,
    ]);
  });
});
