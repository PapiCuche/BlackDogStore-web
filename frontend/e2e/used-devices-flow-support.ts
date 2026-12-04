import { expect, type APIRequestContext, type Browser, type BrowserContext, type Page } from "@playwright/test";
import { RUN, TAG, apiBase, shell } from "./inventory-first-support";

/**
 * USED-DEVICES-FLOW — apoyo de `used-devices-flow.spec.ts` (docs/auditoria-seminuevos-2026-12.md).
 *
 * Todo es SINTÉTICO y propio de la corrida, como en `trade-in-support.ts`:
 *
 *   · la TIENDA (empresa A) es la que sirve el catálogo público: su slug es el de `DEFAULT_STOREFRONT_COMPANY_SLUG`
 *     del backend (`E2E_USED_SHOP_SLUG`, por omisión `usedfl-tienda`). Se crea si falta y se reutiliza entre corridas:
 *     el modelo, la variante, los equipos y los usuarios llevan la marca de la corrida (`TAG`);
 *   · la empresa B es nueva en cada corrida, con su usuario: la ajena;
 *   · las FOTOS se generan al correr (Pillow, en el mismo `manage.py shell`): colores lisos con un rótulo, una con
 *     EXIF de GPS, cámara y número de serie de la cámara, un políglota (JPEG + HTML detrás). Ninguna es una foto real;
 *   · los IMEI son de prueba (prefijo «00», Luhn válido): nunca los de un equipo comercial.
 *
 * El backend se toca con `manage.py shell` bajo la guarda de `inventory-first-guard.ts` (sólo una base local,
 * DEBUG y desechable). Los equipos de los casos negativos se preparan con los SERVICIOS de la aplicación
 * (`receive_units`, `unit_media.add_photo`, `attest`, `set_inspection`), nunca escribiendo columnas a mano.
 */

export const PASSWORD = "Qae-Seminuevo-2026!";
const prefix = `usedfl_${RUN.toLowerCase()}`;
export const USERS = {
  jefe: `${prefix}_jefe`,       // inventario + inspección + productos: el recorrido completo en el teléfono
  bodega: `${prefix}_bod`,      // sólo `inventory.adjust`: sube fotos, no fija precio, no confirma, no publica
  lector: `${prefix}_lee`,      // sólo ver inventario: no sube nada
  ajeno: `${prefix}_otr`,       // la empresa B, con todos los permisos en SU empresa
} as const;
export type Who = keyof typeof USERS;

export const SHOP_SLUG = process.env.E2E_USED_SHOP_SLUG ?? "usedfl-tienda";
export const SLUG_B = `usedfl-b-${RUN.toLowerCase()}`;
export const MODEL = `Teléfono Seminuevo ${TAG}`;
export const DESKTOP = { width: 1280, height: 800 };
export const PHONE = { width: 390, height: 844 };
export const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3002";

/** Un IMEI de PRUEBA: prefijo «00» (reservado a equipos de prueba), dígitos de la corrida y control Luhn. */
export function testImei(seed: number): string {
  const body = `002${String(Date.now()).slice(-7)}${String(seed).padStart(4, "0")}`;
  let total = 0;
  for (let index = 0; index < body.length; index += 1) {
    let digit = Number(body[body.length - 1 - index]);
    if (index % 2 === 0) { digit *= 2; if (digit > 9) digit -= 9; }
    total += digit;
  }
  return body + String((10 - (total % 10)) % 10);
}

export type Unit = { id: number; imei: string; serial: string };
export type UsedSeed = {
  shop: { company: number; branch: number; model: number; slug: string; product: number };
  b: { company: number; unit: number };
  units: { noPhoto: Unit; noPrice: Unit; noInspection: Unit; files: Unit; walk: Unit };
  attestedPhoto: string;
};

/** Las dos empresas, la variante seminueva publicada de la tienda y los equipos de cada caso. */
export function sembrarSeminuevos(): UsedSeed {
  const imeis = Array.from({ length: 6 }, (_, index) => testImei(7100 + index));
  return shell<UsedSeed>(`
import io
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from PIL import Image, ImageDraw
from store import device_catalog, unit_media
from store import stock_unit_services as units
from store import used_unit_services as used
from store.company_provisioning import provision_company_access_defaults
from store.models import (
    Company, CompanyRole, Membership, MembershipRoleAssignment, Product, VariantAttribute, VariantOption,
)
User = get_user_model()
tag, users, password = data['tag'], data['users'], data['password']
ALL = ['company.view', 'inventory.view', 'inventory.adjust', 'inventory.units.inspect', 'products.view',
       'products.manage']

def company_of(slug, name):
    company = Company.objects.filter(slug=slug).first()
    if company is None:
        company = Company.objects.create(name=name, slug=slug)
    if not company.is_active or company.name != name:
        company.is_active, company.name = True, name
        company.save(update_fields=['is_active', 'name'])
    provision_company_access_defaults(company)
    device_catalog.seed_cosmetic_grades(company)
    company.refresh_from_db()
    return company

def make_user(company, username, caps):
    user = User.objects.create_user(username=username, password=password)
    role = CompanyRole.objects.create(company=company, name='Rol ' + username,
                                      slug=('rol-' + username).replace('_', '-'), capabilities=sorted(set(caps)))
    membership = Membership.objects.create(user=user, company=company, role='sales', is_active=True,
                                           branch_access_mode=Membership.ACCESS_MODE_ALL)
    MembershipRoleAssignment.objects.create(membership=membership, role=role, is_active=True)
    return user

def option(company, attribute, label, **extra):
    return VariantOption.objects.filter(company=company, attribute=attribute, label__iexact=label).first() \\
        or device_catalog.create_option(company=company, attribute_id=attribute.pk, label=label, **extra)

def used_variant(company, model_name, slug):
    capacity = VariantAttribute.objects.filter(company=company, name__iexact='Capacidad').first() \\
        or device_catalog.create_attribute(company=company, name='Capacidad')
    colour = VariantAttribute.objects.filter(company=company, kind='color').first() \\
        or device_catalog.create_attribute(company=company, name='Color', kind='color')
    gb = option(company, capacity, '128 GB')
    blue = option(company, colour, 'Azul', swatch_hex='#1d4ed8')
    model = device_catalog.create_model(company=company, name=model_name, is_published_online=True)
    product = Product.objects.create(
        company=company, name=model_name + ' 128 GB Azul seminuevo', slug=slug, price=Decimal('1.00'), inventory=0,
        is_active=True, is_serialized=True, requires_imei=True, is_published_online=True)
    device_catalog.set_variant(product, model_id=model.pk, condition_line='used', option_ids=[gb.pk, blue.pk])
    return model, Product.objects.get(pk=product.pk)

def picture(label, colour, size=(900, 675)):
    image = Image.new('RGB', size, colour)
    ImageDraw.Draw(image).text((40, 40), label, fill=(255, 255, 255))
    out = io.BytesIO()
    image.save(out, format='JPEG', quality=85)
    return SimpleUploadedFile('foto.jpg', out.getvalue(), content_type='image/jpeg')

with transaction.atomic():
    # A short name: the storefront header draws a shop without a logo by its name, and a long one overflows a
    # phone's width there (finding of docs/auditoria-seminuevos-2026-12.md §5, outside this spec's screens).
    shop = company_of(data['shop_slug'], 'Tienda QA')
    b = company_of(data['slug_b'], 'Empresa ajena ' + tag)
    jefe = make_user(shop, users['jefe'], ALL)
    make_user(shop, users['bodega'], ['company.view', 'inventory.view', 'inventory.adjust'])
    make_user(shop, users['lector'], ['company.view', 'inventory.view'])
    ajeno = make_user(b, users['ajeno'], ALL)
    model, product = used_variant(shop, data['model'], ('seminuevo-' + tag).lower())
    _model_b, product_b = used_variant(b, data['model'] + ' B', ('seminuevo-b-' + tag).lower())
    imeis = iter(data['imeis'])

    def receive(company, product, actor, n):
        value = next(imeis)
        serial = 'QA' + tag.upper()[-6:] + str(n)
        [unit] = units.receive_units(branch=company.default_inventory_branch, product=product, actor=actor,
                                     reason='Compra de prueba', units=[{'serial_number': serial, 'imei': value}])
        return unit

    def photo(unit, actor, label, attest):
        added = unit_media.add_photo(unit=unit, actor=actor, uploaded=picture(label, (30, 90, 160)), view='front')
        if attest:
            unit_media.attest(unit=unit, photo_id=added.pk, attested=True, actor=actor)
        return added

    no_photo = receive(shop, product, jefe, 1)
    units.update_unit(no_photo, sale_price='1500.00')
    used.set_inspection(no_photo, decision='approved', actor=jefe)

    no_price = receive(shop, product, jefe, 2)
    used.set_inspection(no_price, decision='approved', actor=jefe)
    attested = photo(no_price, jefe, 'Sin precio', True)

    no_inspection = receive(shop, product, jefe, 3)
    units.update_unit(no_inspection, sale_price='1500.00')
    photo(no_inspection, jefe, 'Sin inspeccion', True)

    files = receive(shop, product, jefe, 4)
    walk = receive(shop, product, jefe, 5)
    unit_b = receive(b, product_b, ajeno, 6)

def row(unit):
    return {'id': unit.pk, 'imei': unit.imei, 'serial': unit.serial_number}

out({
    'shop': {'company': shop.pk, 'branch': shop.default_inventory_branch.pk, 'model': model.pk, 'slug': model.slug,
             'product': product.pk},
    'b': {'company': b.pk, 'unit': unit_b.pk},
    'units': {'noPhoto': row(no_photo), 'noPrice': row(no_price), 'noInspection': row(no_inspection),
              'files': row(files), 'walk': row(walk)},
    'attestedPhoto': attested.image_url,
})
`, { users: USERS, password: PASSWORD, shop_slug: SHOP_SLUG, slug_b: SLUG_B, model: MODEL, imeis });
}

export type Pictures = { photos: string[]; wrong: string; gps: string; polyglot: string; large: string };

/**
 * Las imágenes de la corrida, generadas ahora (base64): cuatro fotos lisas con su rótulo, una «equivocada» (de otro
 * equipo), una con EXIF de GPS + cámara + serie de la cámara, un políglota JPEG+HTML y una de 3200×2400 px (la que el
 * teléfono reduce antes de enviar).
 */
export function generarImagenes(): Pictures {
  return shell<Pictures>(`
import base64, io
from PIL import Image, ImageDraw

def jpeg(label, colour, size=(1200, 900), exif=None):
    image = Image.new('RGB', size, colour)
    ImageDraw.Draw(image).text((40, 40), label, fill=(255, 255, 255))
    out = io.BytesIO()
    image.save(out, format='JPEG', quality=85, **({'exif': exif} if exif is not None else {}))
    return out.getvalue()

def b64(raw):
    return base64.b64encode(raw).decode()

exif = Image.Exif()
exif[0x010F] = 'CamaraFabricanteQA'
exif[0x0110] = 'CamaraModeloQA'
exif[0xA431] = 'SERIE-CAMARA-QA-123'
exif[0x8825] = {1: 'S', 2: (12.0, 3.0, 0.0), 3: 'W', 4: (77.0, 2.0, 0.0)}
out({
    'photos': [b64(jpeg(label, colour)) for label, colour in (
        ('Frente encendido', (20, 110, 60)), ('Reverso', (120, 40, 40)), ('Defecto marco', (150, 110, 20)),
        ('Reverso nuevo', (90, 30, 120)))],
    'wrong': b64(jpeg('OTRO EQUIPO', (10, 10, 10))),
    'gps': b64(jpeg('Con GPS', (60, 60, 160), exif=exif)),
    'polyglot': b64(jpeg('Poliglota', (70, 140, 140)) + b'<html><script>alert(document.cookie)</script></html>'),
    'large': b64(jpeg('Grande', (200, 200, 200), size=(3200, 2400))),
})
`);
}

export const bytes = (b64: string) => Buffer.from(b64, "base64");

/** Usuarios y empresa B de la corrida, desactivados; la tienda queda (sirve el catálogo de la siguiente corrida). */
export function limpiarSeminuevos(): { users: number; companies: number; models: number } {
  return shell(`
from django.contrib.auth import get_user_model
from store.models import Company, ProductModel
out({'users': get_user_model().objects.filter(username__startswith=data['prefix']).update(is_active=False),
     'models': ProductModel.objects.filter(company__slug=data['shop_slug'], name__contains=data['tag']).update(
         is_published_online=False),
     'companies': Company.objects.filter(slug=data['slug_b']).update(is_active=False)})
`, { prefix, shop_slug: SHOP_SLUG, slug_b: SLUG_B });
}

// ── Sesiones y llamadas ─────────────────────────────────────────────────────────────────────────────────────────

/** Entra por la API y devuelve un contexto con su sesión (5 inicios por minuto: espera una vez si toca el límite). */
export async function login(browser: Browser, who: Who, viewport = DESKTOP): Promise<BrowserContext> {
  for (let attempt = 0; ; attempt++) {
    const phone = viewport.width < 768;
    const context = await browser.newContext({ viewport, baseURL: BASE_URL, ...(phone ? { isMobile: true, hasTouch: true } : {}) });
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

async function writeHeaders(api: APIRequestContext): Promise<Record<string, string>> {
  const csrf = (await api.storageState()).cookies.find((cookie) => cookie.name === "csrftoken")?.value;
  return { ...(csrf ? { "X-CSRFToken": csrf } : {}), Origin: new URL(BASE_URL).origin };
}

export type Reply<T = Record<string, unknown>> = { status: number; body: T };

async function parsed<T>(res: { status: () => number; text: () => Promise<string> }): Promise<Reply<T>> {
  const text = await res.text();
  let body: unknown = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  return { status: res.status(), body: body as T };
}

/** Una llamada JSON con la sesión del contexto y su CSRF. */
export async function api<T = Record<string, unknown>>(
  context: BrowserContext, method: "GET" | "POST" | "PATCH" | "DELETE", path: string, body?: unknown,
): Promise<Reply<T>> {
  const headers = method === "GET" ? {} : await writeHeaders(context.request);
  return parsed<T>(await context.request.fetch(`${apiBase()}${path}`, {
    method, headers, ...(body === undefined ? {} : { data: body }),
  }));
}

/** Sube un archivo a las fotos de un equipo (multipart), con los campos que se pidan. */
export async function upload<T = Record<string, unknown>>(
  context: BrowserContext, unitId: number, file: { name: string; mimeType: string; buffer: Buffer },
  fields: Record<string, string> = {},
): Promise<Reply<T>> {
  return parsed<T>(await context.request.fetch(`${apiBase()}/admin/inventory/units/${unitId}/photos/`, {
    method: "POST", headers: await writeHeaders(context.request), multipart: { file, ...fields },
  }));
}

/** Los bytes que la tienda sirve de una foto (su dirección pública, a través del proxy de Next). */
export async function served(context: BrowserContext, url: string): Promise<{ status: number; type: string; nosniff: string; body: Buffer }> {
  const res = await context.request.get(new URL(url.endsWith("/") ? url : `${url}/`, BASE_URL).toString());
  return { status: res.status(), type: res.headers()["content-type"] ?? "", nosniff: res.headers()["x-content-type-options"] ?? "", body: await res.body() };
}

const CANCELLED_PREFETCH = /\?_rsc=[\w-]+ due to access control checks\.$/;

/** Una página que deja constancia de cualquier error de JavaScript (salvo la precarga cancelada de WebKit). */
export async function pageOf(context: BrowserContext, errors: string[], who: string): Promise<Page> {
  const page = await context.newPage();
  page.on("pageerror", (error) => {
    if (!CANCELLED_PREFETCH.test(error.message)) errors.push(`${who}: ${error.message}`);
  });
  return page;
}

/** Sin desborde horizontal de la página (AGENTS.md §7); si lo hay, dice qué elementos salen del ancho. */
export async function expectNoPageOverflow(page: Page, where: string) {
  const { over, culprits } = await page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    const found: string[] = [];
    document.querySelectorAll("body *").forEach((el) => {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 1 || rect.right <= width + 1 || found.length >= 8) return;
      let parent = el.parentElement;
      while (parent && parent !== document.body) {
        if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(parent).overflowX)) return;
        parent = parent.parentElement;
      }
      if (el.closest(".sr-only")) return;
      found.push(`${el.tagName.toLowerCase()}.${String(el.className).slice(0, 70)} «${(el.textContent ?? "").trim().slice(0, 40)}» → ${Math.round(rect.right)}`);
    });
    return { over: document.documentElement.scrollWidth - document.documentElement.clientWidth, culprits: found };
  });
  expect(over, `desborde horizontal en ${where}: ${culprits.join(" | ")}`).toBeLessThanOrEqual(1);
}

/** El identificador público de un archivo de la tienda (los 32 caracteres finales de su dirección). */
export const publicId = (url: string) => url.replace(/\/$/, "").slice(-32);

export type SentUpload = { name: string; type: string; size: number; width?: number; height?: number };

/**
 * Records every file the page appends as `file` to a FormData — exactly what the upload request carries — with its
 * decoded width and height. Installed before the page loads.
 */
export async function recordUploads(page: Page) {
  await page.addInitScript(() => {
    const seen: SentUploadInPage[] = [];
    type SentUploadInPage = { name: string; type: string; size: number; width?: number; height?: number };
    (window as unknown as { __unitUploads: SentUploadInPage[] }).__unitUploads = seen;
    const append = FormData.prototype.append;
    FormData.prototype.append = function (this: FormData, ...args: unknown[]) {
      const [name, value] = args;
      if (name === "file" && value instanceof Blob) {
        const entry: SentUploadInPage = { name: (value as File).name ?? "", type: value.type, size: value.size };
        seen.push(entry);
        createImageBitmap(value).then((bitmap) => {
          entry.width = bitmap.width;
          entry.height = bitmap.height;
          bitmap.close();
        }, () => { entry.width = -1; entry.height = -1; });
      }
      return (append as (...rest: unknown[]) => void).apply(this, args);
    } as typeof FormData.prototype.append;
  });
}

export async function sentUploads(page: Page): Promise<SentUpload[]> {
  return page.evaluate(() => [...((window as unknown as { __unitUploads?: SentUpload[] }).__unitUploads ?? [])]
    .map((entry) => ({ ...entry })));
}
