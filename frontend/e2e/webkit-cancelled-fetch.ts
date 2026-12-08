import type { Page } from "@playwright/test";

/**
 * STAB-DOCS-R23 · los errores de página de WebKit que NO son de la pantalla.
 *
 * WebKit, con el build de producción, informa como error de la página («pageerror») cada `fetch` que una navegación
 * cancela, con el texto «Fetch API cannot load <url> due to access control checks.». Chromium no lo hace. Ocurre al
 * salir de una pantalla mientras aún pedía algo: no es un error de JavaScript de la aplicación. Dos formas conocidas:
 *
 *  1. La precarga RSC de un enlace de Next (`…?_rsc=…`), que ya se filtraba en cada especificación.
 *  2. Un GET de la propia pantalla al API del MISMO origen (`http://localhost:3002/api/…`), cancelado por `goto`.
 *     Visto en CI: `trade-in.spec.ts` G, «approver: /localhost:3002/api/admin/trade-in/rules/versions/3/ due to access
 *     control checks.» (2026-12-06 y 2026-12-07, en PR ajenos).
 *
 * LA FORMA EXACTA QUE LLEGA. Playwright separa el texto de WebKit en nombre y mensaje por el PRIMER «:» y descarta el
 * carácter siguiente (suele ser un espacio). En «Fetch API cannot load http://…» ese «:» es el del esquema, así que
 * llega `name = "Fetch API cannot load http"` y `message = "/localhost:3002/api/… due to access control checks."`. Se
 * acepta también el texto entero, por si un día Playwright deja de partirlo.
 *
 * QUÉ SIGUE FALLANDO (a propósito): cualquier otro mensaje; el mismo texto en Chromium o Firefox; una URL de otro
 * origen (eso sí sería un CORS real); una ruta del mismo origen fuera de `/api/`; y una URL del API que esa página no
 * pidió con GET (se anotan sus peticiones al empezar, antes de que la navegación pueda cancelarlas). Un error de
 * control de acceso sobre el mismo origen no puede ser CORS: la única causa es la cancelación.
 *
 * Es puro salvo `watchPageErrors`, que sólo usa `page.on`, para que `__tests__/webkit-cancelled-fetch.test.ts` lo
 * pruebe con una página inventada.
 */

/** La precarga RSC de Next cancelada (forma 1). */
export const CANCELLED_PREFETCH = /\?_rsc=[\w-]+ due to access control checks\.$/;

const SUFFIX = " due to access control checks.";
const SPLIT_NAME = "Fetch API cannot load http";
const FULL_PREFIX = "Fetch API cannot load ";

/**
 * La URL absoluta del GET al API del mismo origen que WebKit dice no poder cargar (forma 2), o `null` si el error no
 * tiene EXACTAMENTE esa forma.
 */
export function cancelledApiFetchUrl(error: { name?: string; message: string }, baseUrl: string): string | null {
  const base = new URL(baseUrl);
  if (base.protocol !== "http:") return null; // la forma partida sólo se conoce para http://
  let url: string;
  if (error.name === SPLIT_NAME && error.message.startsWith("/") && error.message.endsWith(SUFFIX)) {
    url = `http:/${error.message.slice(0, -SUFFIX.length)}`;
  } else if (error.message.startsWith(FULL_PREFIX) && error.message.endsWith(SUFFIX)) {
    url = error.message.slice(FULL_PREFIX.length, -SUFFIX.length);
  } else {
    return null;
  }
  if (/\s/.test(url)) return null;
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  if (parsed.origin !== base.origin || !parsed.pathname.startsWith("/api/")) return null;
  return parsed.href;
}

/** ¿Es este error de página uno de los dos ruidos de WebKit descritos arriba? `gets`: lo que la página pidió con GET. */
export function isCancelledWebKitFetch(
  browserName: string | undefined,
  error: { name?: string; message: string },
  baseUrl: string,
  gets: ReadonlySet<string>,
): boolean {
  if (browserName !== "webkit") return false;
  if (CANCELLED_PREFETCH.test(error.message)) return true;
  const url = cancelledApiFetchUrl(error, baseUrl);
  return url !== null && gets.has(url);
}

/** Deja constancia en `errors` de cualquier error de JavaScript de `page`, salvo esos ruidos de WebKit. */
export function watchPageErrors(page: Page, errors: string[], who: string, baseUrl: string): void {
  const gets = new Set<string>();
  page.on("request", (request) => {
    if (request.method() === "GET") gets.add(request.url());
  });
  page.on("pageerror", (error) => {
    const browserName = page.context().browser()?.browserType().name();
    if (!isCancelledWebKitFetch(browserName, error, baseUrl, gets)) errors.push(`${who}: ${error.message}`);
  });
}
