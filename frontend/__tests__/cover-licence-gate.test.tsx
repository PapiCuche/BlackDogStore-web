import { render, screen, within } from '@testing-library/react';

import { CatalogModelEditor } from '@/app/admin/components/CatalogModelEditor';
import { CatalogModels } from '@/app/components/CatalogModels';
import { StorefrontProvider } from '@/app/components/StorefrontProvider';
import { ModelConfiguratorV4 } from '@/app/components/v4/ModelConfiguratorV4';
import { fetchWithAuth } from '@/app/lib/auth';
import { NEUTRAL_CONFIG } from '@/app/lib/storefront';

import { modelFixture, reply } from './support/device-commerce-fixtures';

/**
 * COVER-LICENCE-GATE — what the shop and the panel draw once the server gates the cover:
 *
 *  · a catalogue card shows the cover the server sent; a demo one says «Imagen referencial»; none, the placeholder;
 *  · the page of a model without a line to show labels a demo cover too;
 *  · the panel keeps the saved cover and says when the shop does not show it, and how to fix it.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
const send = fetchWithAuth as jest.MockedFunction<typeof fetchWithAuth>;

const COVER = `/api/storefront/images/${'d'.repeat(32)}`;
const card = (slug: string, extra: Record<string, unknown>) => ({
  slug, name: `Modelo ${slug}`, image_url: '', category: null, from_price: '1.00', has_new: true, has_used: false,
  sold_out: false, ...extra,
});

describe('tarjetas del catálogo', () => {
  beforeEach(() => {
    global.fetch = jest.fn(async () => reply({
      lines: { new: { label: 'Nuevos', count: 3 }, used: { label: 'Seminuevos', count: 0 } },
      results: [
        card('propia', { image_url: COVER }),
        card('demo', { image_url: `/api/storefront/images/${'f'.repeat(32)}`, image_is_demo: true }),
        card('sin-portada', {}),
      ],
    })) as unknown as typeof fetch;
  });

  it('una portada demostrativa se rotula; ninguna, el marcador; nunca otra imagen', async () => {
    render(<CatalogModels category="" line="" onLineChange={() => {}} />);
    const item = async (slug: string) => (await screen.findByRole('link', { name: new RegExp(`Modelo ${slug}`) }));
    expect(within(await item('propia')).getByRole('img')).toBeInTheDocument();
    expect(within(await item('propia')).queryByText('Imagen referencial')).toBeNull();
    expect(within(await item('demo')).getByText('Imagen referencial')).toBeInTheDocument();
    expect(within(await item('sin-portada')).queryByRole('img')).toBeNull();
  });
});

describe('ficha de un modelo sin línea que mostrar', () => {
  it('una portada demostrativa dice «Imagen referencial»', async () => {
    const model = {
      ...modelFixture(), slug: 'equipo-x', image_url: COVER, image_is_demo: true, variants: [], used_units: [],
      lines: { new: { label: 'Nuevos', count: 0 }, used: { label: 'Seminuevos', count: 0 } },
    };
    global.fetch = jest.fn(async () => reply(model)) as unknown as typeof fetch;
    render(<StorefrontProvider config={NEUTRAL_CONFIG}><ModelConfiguratorV4 slug="equipo-x" /></StorefrontProvider>);
    const gallery = await screen.findByTestId('v4-gallery');
    expect(within(gallery).getByText('Imagen referencial')).toBeInTheDocument();
  });
});

describe('panel: la portada guardada y si la tienda la muestra', () => {
  const MODEL = {
    id: 5, name: 'Modelo P', slug: 'modelo-p', category_id: null, category_name: null, image_url: 'https://cdn.example.invalid/p.png',
    description: '', is_published_online: true, sort_order: 0, variant_count: 0, used_unit_count: 0, variants: [],
    cover_public: false,
  };

  function serve(model: Record<string, unknown>) {
    send.mockReset();
    send.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/admin/catalog/models/5/')) return reply(model);
      if (url.includes('/admin/catalog/attributes/')) return reply([]);
      if (url.includes('/admin/catalog/settings/')) return reply({ new_line_label: '', used_line_label: '' });
      if (url.includes('/admin/catalog/grades/')) return reply([]);
      if (url.includes('/admin/categories/')) return reply([]);
      return reply({}, 404);
    });
  }

  it('una portada que la tienda no muestra se conserva y se dice cómo arreglarlo', async () => {
    serve(MODEL);
    render(<CatalogModelEditor modelId={5} canManage companyId={null} />);
    const note = await screen.findByTestId('cover-not-public');
    expect(note).toHaveTextContent('No visible en la tienda');
    expect(note).toHaveTextContent('Usar como portada del modelo');
  });

  it('una portada visible no lleva aviso', async () => {
    serve({ ...MODEL, image_url: COVER, cover_public: true });
    render(<CatalogModelEditor modelId={5} canManage companyId={null} />);
    await screen.findByRole('heading', { name: /Modelo P/ });
    expect(screen.queryByTestId('cover-not-public')).toBeNull();
  });
});
