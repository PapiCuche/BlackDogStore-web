import zlib from "node:zlib";
import type { APIRequestContext, Browser } from "@playwright/test";
import { RUN, TAG, apiBase, shell } from "./inventory-first-support";

/**
 * CATALOG-VISUAL · apoyo de `catalog-visual.spec.ts` (docs/auditoria-catalogo-visual-2026-12.md).
 *
 * TODO ES SINTÉTICO Y PROPIO DE LA CORRIDA. Corre igual sobre una base recién migrada (lo que hace el CI) que sobre una
 * base local desechable: `shell()` se niega a tocar algo que no sea DEBUG, local y con un nombre desechable.
 *
 *  · La empresa A es la de la tienda pública del servidor de la prueba: su slug es `E2E_CATVIS_STORE_SLUG`
 *    (por omisión `catvis-tienda-a`) y el backend arranca con `DEFAULT_STOREFRONT_COMPANY_SLUG` igual a él. Se crea si
 *    falta y se reutiliza en la siguiente corrida (sus modelos llevan la marca de la corrida).
 *  · La empresa B es nueva en cada corrida y tiene un modelo con EL MISMO NOMBRE Y SLUG que el de A, con su propia foto
 *    de «Negro» verificada: si algo mezclara empresas, la foto de B aparecería en la ficha de A.
 *  · Las fotos son DIBUJOS generados aquí (`testPicture`): un teléfono esquemático del color del acabado sobre fondo
 *    transparente, rayado en diagonal y con la palabra «PRUEBA» y un número. Nadie podría tomarlos por una foto real y
 *    ningún binario se versiona. Nunca se descarga una imagen de un fabricante ni de internet.
 *  · Los IMEI son de PRUEBA (prefijo «00», reservado por la GSMA) con dígito de control Luhn.
 *
 * LO QUE PERSISTE: la empresa A con sus atributos y opciones (se reutilizan), y los modelos de cada corrida
 * (despublicados por `limpiar()`). La empresa B y los usuarios de la corrida quedan desactivados.
 */

export const PASSWORD = "Catvis-Prueba-2026!";
export const STORE_SLUG = (process.env.E2E_CATVIS_STORE_SLUG ?? "catvis-tienda-a").toLowerCase();
const prefix = `catvis_${RUN.toLowerCase()}`;
export const SLUG_B = `catvis-b-${RUN.toLowerCase()}`;
export const USERS = {
  manager: `${prefix}_adm`,    // products.view + products.manage en A
  viewer: `${prefix}_ver`,     // sólo products.view en A
  outsider: `${prefix}_otr`,   // products.view + products.manage en B
} as const;
export type Who = keyof typeof USERS;

export const MODEL_NAME = `Equipo Visual ${TAG}`;
export const EMPTY_MODEL_NAME = `Equipo Agotado ${TAG}`;

// ── Synthetic pictures ──────────────────────────────────────────────────────────────────────────────────────────

const GLYPHS: Record<string, string[]> = {
  P: ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
  R: ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
  U: ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
  E: ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
  B: ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
  A: ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
  "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
  "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
  "3": ["01110", "10001", "00001", "00110", "00001", "10001", "01110"],
};

function chunk(type: string, data: Buffer): Buffer {
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(zlib.crc32(body));
  return Buffer.concat([length, body, crc]);
}

/** An RGBA PNG from a pixel function. */
export function pngOf(width: number, height: number, pixel: (x: number, y: number) => [number, number, number, number]): Buffer {
  const rows: Buffer[] = [];
  for (let y = 0; y < height; y++) {
    const row = Buffer.alloc(1 + width * 4);
    for (let x = 0; x < width; x++) row.set(pixel(x, y), 1 + x * 4);
    rows.push(row);
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 6, 0, 0, 0], 8);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header), chunk("IDAT", zlib.deflateSync(Buffer.concat(rows))), chunk("IEND", Buffer.alloc(0)),
  ]);
}

/**
 * A TEST picture, obviously not a photograph: a schematic phone (rounded rectangle) in the finish's colour, hatched
 * diagonally, on a transparent background, with «PRUEBA» and `number` written in a light band. Portrait 480×600, so
 * a test can check the page keeps its aspect ratio.
 */
export function testPicture(rgb: [number, number, number], number: 1 | 2 | 3): Buffer {
  const width = 480;
  const height = 600;
  const text = `PRUEBA${number}`;
  const scale = 5;
  const glyphW = 5 * scale;
  const gap = 4;
  const textW = text.length * glyphW + (text.length - 1) * gap;
  const textX = Math.round((width - textW) / 2);
  const textY = 250;
  const ink = (x: number, y: number) => {
    if (y < textY || y >= textY + 7 * scale || x < textX || x >= textX + textW) return false;
    const cell = x - textX;
    const index = Math.floor(cell / (glyphW + gap));
    const within = cell - index * (glyphW + gap);
    if (within >= glyphW) return false;
    const glyph = GLYPHS[text[index]];
    return glyph[Math.floor((y - textY) / scale)][Math.floor(within / scale)] === "1";
  };
  return pngOf(width, height, (x, y) => {
    const left = 90; const right = 390; const top = 30; const bottom = 570; const radius = 40;
    if (x < left || x >= right || y < top || y >= bottom) return [0, 0, 0, 0];
    const cx = x < left + radius ? left + radius : x >= right - radius ? right - radius - 1 : x;
    const cy = y < top + radius ? top + radius : y >= bottom - radius ? bottom - radius - 1 : y;
    if (Math.hypot(x - cx, y - cy) > radius) return [0, 0, 0, 0];
    if (y >= textY - 12 && y < textY + 7 * scale + 12) return ink(x, y) ? [20, 20, 20, 255] : [250, 250, 250, 255];
    const hatch = (x + y) % 24 < 3;
    return hatch ? [rgb[0] * 0.75, rgb[1] * 0.75, rgb[2] * 0.75, 255].map(Math.round) as [number, number, number, number]
      : [...rgb, 255];
  });
}

export const COLOURS: Record<string, [number, number, number]> = {
  negro: [40, 40, 44], plata: [214, 216, 220], azul: [70, 110, 170], verde: [90, 140, 100], negroB: [200, 30, 30],
};

// ── The shop of the run ─────────────────────────────────────────────────────────────────────────────────────────

export type Variant = { id: number; slug: string; name: string; price: string };
export type CatvisSeed = {
  company: number;
  model: { id: number; slug: string };
  empty: { id: number; slug: string; variant: Variant };
  /** Option ids of the colours, capacities, SIMs and regions of A. */
  colour: { negro: number; plata: number; azul: number; dorado: number; verde: number };
  names: { capacity: string; colour: string; sim: string; region: string };
  v: Record<"n128" | "p128" | "a128" | "n256" | "p256" | "a256" | "n128chip" | "p128chip" | "d128" | "v128", Variant>;
  b: { company: number; model: number; slug: string; negro: number; dorado: number };
};

/** 14 digits of the run + Luhn: «00» is the GSMA's test allocation, never a commercial device. */
export function testImei(seed: number): string {
  const body = `004${String(Date.now()).slice(-7)}${String(seed).padStart(4, "0")}`;
  let total = 0;
  for (let index = 0; index < body.length; index += 1) {
    let digit = Number(body[body.length - 1 - index]);
    if (index % 2 === 0) { digit *= 2; if (digit > 9) digit -= 9; }
    total += digit;
  }
  return body + String((10 - (total % 10)) % 10);
}

export function sembrarCatalogoVisual(): CatvisSeed {
  return shell<CatvisSeed>(`
from django.contrib.auth import get_user_model
from django.db import transaction
from store import device_catalog, model_palette
from store import stock_unit_services as units
from store.company_provisioning import provision_company_access_defaults
from store.models import Company, CompanyRole, Membership, MembershipRoleAssignment, Product, VariantAttribute, VariantOption
User = get_user_model()
password, users = data['password'], data['users']

def company_of(slug, name):
    company = Company.objects.filter(slug=slug).first()
    if company is None:
        company = Company.objects.create(name=name, slug=slug)
        provision_company_access_defaults(company)
        company.refresh_from_db()
    elif not company.is_active or company.name != name:
        # A short store name: the V3 header does not fit a long one at 390 px (docs/auditoria-catalogo-visual-2026-12.md).
        company.is_active, company.name = True, name
        company.save(update_fields=['is_active', 'name'])
    return company

def make_user(company, username, caps):
    user = User.objects.create_user(username=username, password=password)
    role = CompanyRole.objects.create(company=company, name='Rol ' + username, slug=('rol-' + username).replace('_', '-'),
                                      capabilities=sorted(set(caps)))
    membership = Membership.objects.create(user=user, company=company, role='sales', is_active=True,
                                           branch_access_mode=Membership.ACCESS_MODE_ALL)
    MembershipRoleAssignment.objects.create(membership=membership, role=role, is_active=True)
    return user

def catalogue(company):
    def attr(role, name, kind='text'):
        return (VariantAttribute.objects.filter(company=company, role=role).first()
                or device_catalog.create_attribute(company=company, name=name, role=role, kind=kind))
    def opt(attribute, label, swatch=''):
        return (VariantOption.objects.filter(company=company, attribute=attribute, label__iexact=label).first()
                or device_catalog.create_option(company=company, attribute_id=attribute.pk, label=label, swatch_hex=swatch))
    cap, col = attr('capacity', 'Capacidad'), attr('color', 'Color', 'color')
    sim, reg = attr('sim', 'SIM'), attr('region', 'Región')
    o = {'128': opt(cap, '128 GB'), '256': opt(cap, '256 GB'),
         'negro': opt(col, 'Negro', '#28282C'), 'plata': opt(col, 'Plata', '#D6D8DC'), 'azul': opt(col, 'Azul', '#466EAA'),
         'dorado': opt(col, 'Dorado', '#C9B27C'), 'verde': opt(col, 'Verde', '#5A8C64'),
         'esim': opt(sim, 'eSIM'), 'chip': opt(sim, 'Chip y eSIM'),
         'intl': opt(reg, 'Internacional'), 'usa': opt(reg, 'EE. UU.')}
    return (cap, col, sim, reg), o

def model_of(company, name, keys, o, actor):
    model = device_catalog.create_model(company=company, name=name, is_published_online=True,
                                        description='Modelo sintético de la prueba del catálogo visual.')
    model_palette.set_palette(model, option_ids=[o[k].pk for k in keys], actor=actor)
    return model

def variant(company, branch, model, actor, suffix, price, options, stock, seed):
    product = Product.objects.create(company=company, name=model.name + ' ' + suffix,
                                     slug=(model.slug + '-' + suffix.replace(' ', '-').replace('.', '')).lower(),
                                     price=Decimal(price), inventory=0, is_active=True, is_serialized=True,
                                     requires_imei=True, is_published_online=True)
    product = device_catalog.set_variant(product, model_id=model.pk, condition_line='new',
                                         option_ids=[x.pk for x in options])
    if stock:
        units.receive_units(branch=branch, product=product, actor=actor, reason='Prueba de navegador',
                            units=[{'imei': data['imeis'][seed]}])
    return {'id': product.pk, 'slug': product.slug, 'name': product.name, 'price': price}

with transaction.atomic():
    a = company_of(data['store_slug'], 'Catvis')
    b = company_of(data['slug_b'], 'Otra tienda visual ' + data['tag'])
    manager = make_user(a, users['manager'], ['company.view', 'products.view', 'products.manage'])
    make_user(a, users['viewer'], ['company.view', 'products.view'])
    outsider = make_user(b, users['outsider'], ['company.view', 'products.view', 'products.manage'])
    branch = a.default_inventory_branch
    names, o = catalogue(a)
    every = ['128', '256', 'negro', 'plata', 'azul', 'dorado', 'verde', 'esim', 'chip', 'intl', 'usa']
    model = model_of(a, data['model_name'], every, o, manager)
    E, I, C, U = o['esim'], o['intl'], o['chip'], o['usa']
    v = {
        'n128': variant(a, branch, model, manager, '128 GB Negro', '3000.00', [o['128'], o['negro'], E, I], True, 0),
        'p128': variant(a, branch, model, manager, '128 GB Plata', '3010.00', [o['128'], o['plata'], E, I], True, 1),
        'a128': variant(a, branch, model, manager, '128 GB Azul', '3020.00', [o['128'], o['azul'], E, I], True, 2),
        # Published and SOLD OUT: shown with its price, «Agotado», nothing to buy.
        'n256': variant(a, branch, model, manager, '256 GB Negro', '3500.00', [o['256'], o['negro'], E, I], False, 3),
        'p256': variant(a, branch, model, manager, '256 GB Plata', '3510.00', [o['256'], o['plata'], E, I], True, 4),
        'a256': variant(a, branch, model, manager, '256 GB Azul', '3520.00', [o['256'], o['azul'], E, I], True, 5),
        # Another SIM AND region: Negro and Plata exist with them, Azul does not.
        'n128chip': variant(a, branch, model, manager, '128 GB Negro Chip EE.UU.', '2900.00', [o['128'], o['negro'], C, U], True, 6),
        'p128chip': variant(a, branch, model, manager, '128 GB Plata Chip EE.UU.', '2910.00', [o['128'], o['plata'], C, U], True, 7),
        # Dorado: no picture at all. Verde: a picture whose licence nobody verified (not on the shop).
        'd128': variant(a, branch, model, manager, '128 GB Dorado', '3030.00', [o['128'], o['dorado'], E, I], True, 8),
        'v128': variant(a, branch, model, manager, '128 GB Verde', '3040.00', [o['128'], o['verde'], E, I], True, 9),
    }
    empty = model_of(a, data['empty_name'], ['128', 'negro', 'esim', 'intl'], o, manager)
    empty_variant = variant(a, branch, empty, manager, '128 GB Negro', '2500.00', [o['128'], o['negro'], E, I], False, 10)

    # Company B: the SAME model name (so the same slug), its own options, its own Negro picture (uploaded by the spec).
    names_b, ob = catalogue(b)
    model_b = model_of(b, data['model_name'], ['128', 'negro', 'dorado', 'esim', 'intl'], ob, outsider)
    variant(b, b.default_inventory_branch, model_b, outsider, '128 GB Negro', '1.00', [ob['128'], ob['negro'], ob['esim'], ob['intl']], True, 11)

cap, col, sim, reg = names
out({'company': a.pk, 'model': {'id': model.pk, 'slug': model.slug},
     'empty': {'id': empty.pk, 'slug': empty.slug, 'variant': empty_variant},
     'colour': {k: o[k].pk for k in ('negro', 'plata', 'azul', 'dorado', 'verde')},
     'names': {'capacity': cap.name, 'colour': col.name, 'sim': sim.name, 'region': reg.name},
     'v': v,
     'b': {'company': b.pk, 'model': model_b.pk, 'slug': model_b.slug, 'negro': ob['negro'].pk, 'dorado': ob['dorado'].pk}})
`, {
    password: PASSWORD, users: USERS, store_slug: STORE_SLUG, slug_b: SLUG_B, model_name: MODEL_NAME,
    empty_name: EMPTY_MODEL_NAME, imeis: Array.from({ length: 12 }, (_, n) => testImei(9100 + n)),
  });
}

/** How many `StorefrontImage` files each company has (read only): a refused upload must leave none behind. */
export function storedFiles(companies: number[]): Record<string, number> {
  return shell(`
from store.models import StorefrontImage
out({str(c): StorefrontImage.objects.filter(company_id=c).count() for c in data['companies']})
`, { companies });
}

/** The run's models unpublished, company B and the run's users deactivated (see «LO QUE PERSISTE»). */
export function limpiarCatalogoVisual(models: number[]): Record<string, number> {
  return shell(`
from django.contrib.auth import get_user_model
from store.models import Company, ProductModel
out({'users': get_user_model().objects.filter(username__startswith=data['prefix']).update(is_active=False),
     'models': ProductModel.objects.filter(pk__in=data['models']).update(is_published_online=False),
     'companies': Company.objects.filter(slug=data['slug_b']).update(is_active=False)})
`, { prefix, models, slug_b: SLUG_B });
}

// ── Sessions and API ────────────────────────────────────────────────────────────────────────────────────────────

export const BASE_URL = process.env.E2E_BASE_URL ?? "http://localhost:3002";

/** A request context signed in through the API (5/min per address: a third attempt waits out the limit). */
export async function apiLogin(browser: Browser, who: Who): Promise<APIRequestContext> {
  for (let attempt = 0; ; attempt++) {
    const context = await browser.newContext({ baseURL: BASE_URL });
    const res = await context.request.post(`${apiBase()}/auth/login/`, {
      data: { username: USERS[who], password: PASSWORD }, headers: { Origin: new URL(BASE_URL).origin },
    });
    if (res.status() === 200) {
      await context.request.get(`${apiBase()}/auth/csrf/`);
      return context.request;
    }
    await context.close();
    if (res.status() !== 429 || attempt >= 2) throw new Error(`no pude iniciar sesión como ${who}: ${res.status()}`);
    await new Promise((resolve) => setTimeout(resolve, 62_000));
  }
}

export type Reply<T = Record<string, unknown>> = { status: number; body: T; headers: Record<string, string> };
export type Part = string | { name: string; mimeType: string; buffer: Buffer };

/** One API call with the context's session; writes carry the CSRF token and the page's origin. */
export async function api<T = Record<string, unknown>>(
  context: APIRequestContext | null, method: "GET" | "POST" | "PATCH" | "DELETE", route: string,
  body: { json?: unknown; multipart?: Record<string, Part> } = {}, request?: APIRequestContext,
): Promise<Reply<T>> {
  const client = context ?? request!;
  const headers: Record<string, string> = {};
  if (method !== "GET") {
    const csrf = context ? (await context.storageState()).cookies.find((cookie) => cookie.name === "csrftoken")?.value : undefined;
    if (csrf) headers["X-CSRFToken"] = csrf;
    headers.Origin = new URL(BASE_URL).origin;
  }
  const res = await client.fetch(`${apiBase()}${route}`, {
    method, headers,
    ...(body.json !== undefined ? { data: body.json } : {}),
    ...(body.multipart ? { multipart: body.multipart } : {}),
  });
  const text = await res.text();
  let parsed: unknown = null;
  try { parsed = text ? JSON.parse(text) : null; } catch { parsed = text; }
  return { status: res.status(), body: parsed as T, headers: res.headers() };
}

export const finishRoute = (model: number) => `/admin/catalog/models/${model}/finish-images/`;
export const publicId = (address: string) => address.replace(/\/+$/, "").split("/").pop() ?? "";
export const png = (name: string, buffer: Buffer) => ({ name, mimeType: "image/png", buffer });
