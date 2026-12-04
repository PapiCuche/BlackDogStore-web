/**
 * @jest-environment node
 */
import { modelGroupJsonLd } from '@/app/lib/structured-data';
import type { CatalogModel } from '@/app/lib/catalog-models';

import { modelFixture, reply } from './support/device-commerce-fixtures';

/**
 * COVER-LICENCE-GATE — the server sends a model's cover only once it is a verified upload of the shop (`image_url`
 * '' otherwise) and flags a demo one (`image_is_demo`). What the page builds from it:
 *
 *  · OpenGraph: the cover when there is one and it is not a demo; otherwise the shop's own logo (the root layout's
 *    default), never a product photo of somebody else; nothing when the shop has no logo either;
 *  · JSON-LD `ProductGroup.image`: the cover, never a demo resource.
 */

const requestMemos: Map<string, unknown>[] = [];
jest.mock('react', () => {
  const actual = jest.requireActual('react');
  return {
    ...actual,
    cache: <A extends unknown[], R>(fn: (...args: A) => R) => {
      const memo = new Map<string, R>();
      requestMemos.push(memo as Map<string, unknown>);
      return (...args: A) => {
        const key = JSON.stringify(args);
        if (!memo.has(key)) memo.set(key, fn(...args));
        return memo.get(key) as R;
      };
    },
  };
});

jest.mock('next/headers', () => ({
  headers: async () => ({ get: (name: string) => ({ host: 'tienda.example', 'x-forwarded-proto': 'https' } as Record<string, string>)[name.toLowerCase()] ?? null }),
}));

const COVER = `/api/storefront/images/${'d'.repeat(32)}`;
const LOGO = `/api/storefront/images/${'e'.repeat(32)}`;

let cover = { image_url: COVER } as { image_url: string; image_is_demo?: boolean };
let logo = LOGO;

const fetchMock = jest.fn();
beforeEach(() => {
  for (const memo of requestMemos) memo.clear();
  cover = { image_url: COVER };
  logo = LOGO;
  fetchMock.mockReset();
  fetchMock.mockImplementation(async (url: string) => {
    if (String(url).includes('/catalog/models/')) return reply({ ...modelFixture(), slug: 'equipo-x', ...cover });
    if (String(url).includes('/storefront/config/')) return reply({ branding: { logo_url: logo }, page: { storefront_design: 'v4' } });
    return reply({}, 404);
  });
  global.fetch = fetchMock as unknown as typeof fetch;
});

async function ogImages(searchParams: Record<string, string> = {}) {
  const { generateMetadata } = await import('@/app/modelo/[slug]/page');
  const meta = await generateMetadata({ params: Promise.resolve({ slug: 'equipo-x' }), searchParams: Promise.resolve(searchParams) });
  return ((meta.openGraph?.images ?? []) as { url: string }[]).map((image) => String(image.url));
}

describe('vista previa al compartir: sólo una portada verificada; si no, el logo de la tienda', () => {
  it('con portada verificada, la portada (absoluta, como en la V4)', async () => {
    expect(await ogImages()).toEqual([`https://tienda.example${COVER}`]);
  });

  it('sin portada que la tienda pueda mostrar, el logo de la tienda', async () => {
    cover = { image_url: '' };
    expect(await ogImages()).toEqual([`https://tienda.example${LOGO}`]);
  });

  it('una portada demostrativa no se anuncia como el producto: el logo', async () => {
    cover = { image_url: COVER, image_is_demo: true };
    expect(await ogImages()).toEqual([`https://tienda.example${LOGO}`]);
  });

  it('sin portada ni logo, ninguna imagen', async () => {
    cover = { image_url: '' };
    logo = '';
    expect(await ogImages()).toEqual([]);
  });
});

describe('la ficha V4 (review of #489): la misma regla que la V3', () => {
  async function v4Images() {
    const { generateMetadata } = await import('@/app/v4/modelo/[slug]/page');
    const meta = await generateMetadata({ params: Promise.resolve({ slug: 'equipo-x' }) });
    return ((meta.openGraph?.images ?? []) as { url: string }[]).map((image) => String(image.url));
  }

  it('con portada verificada, la portada (absoluta)', async () => {
    expect(await v4Images()).toEqual([`https://tienda.example${COVER}`]);
  });

  it('una portada demostrativa o ninguna: el logo de la tienda', async () => {
    cover = { image_url: COVER, image_is_demo: true };
    expect(await v4Images()).toEqual([`https://tienda.example${LOGO}`]);
    for (const memo of requestMemos) memo.clear();
    cover = { image_url: '' };
    expect(await v4Images()).toEqual([`https://tienda.example${LOGO}`]);
  });

  it('sin portada ni logo, ninguna imagen', async () => {
    cover = { image_url: '' };
    logo = '';
    expect(await v4Images()).toEqual([]);
  });

  it('con ?variante=, la foto de esa variante, como en la V3', async () => {
    const VARIANT = `/api/storefront/images/${'a'.repeat(32)}`;
    const model = { ...modelFixture(), slug: 'equipo-x', image_url: COVER };
    model.variants = model.variants.map((variant) => (variant.product_id === 43
      ? { ...variant, gallery: [{ url: VARIANT, alt_text: '', is_primary: true, width: 1, height: 1 }] }
      : variant)) as typeof model.variants;
    fetchMock.mockImplementation(async (url: string) => {
      if (String(url).includes('/catalog/models/')) return reply(model);
      if (String(url).includes('/storefront/config/')) return reply({ branding: { logo_url: logo }, page: { storefront_design: 'v4' } });
      return reply({}, 404);
    });
    const { generateMetadata } = await import('@/app/v4/modelo/[slug]/page');
    const meta = await generateMetadata({
      params: Promise.resolve({ slug: 'equipo-x' }), searchParams: Promise.resolve({ variante: 'equipo-x-43' }),
    } as never);
    expect(((meta.openGraph?.images ?? []) as { url: string }[]).map((image) => String(image.url)))
      .toEqual([`https://tienda.example${VARIANT}`]);
  });
});

describe('JSON-LD ProductGroup.image', () => {
  const group = (extra: Partial<CatalogModel>) =>
    modelGroupJsonLd({ ...(modelFixture() as unknown as CatalogModel), ...extra }, 'https://tienda.example', '');

  it('lleva la portada verificada', () => {
    expect(group({ image_url: COVER })?.image).toEqual([`https://tienda.example${COVER}`]);
  });

  it('nunca un recurso demostrativo ni una portada que el servidor no mandó', () => {
    expect(group({ image_url: COVER, image_is_demo: true })?.image).toBeUndefined();
    expect(group({ image_url: '' })?.image).toBeUndefined();
  });
});
