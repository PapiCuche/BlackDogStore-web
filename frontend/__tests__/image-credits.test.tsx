import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import { ProductGallery } from '@/app/admin/components/ProductGallery';
import { ProvenanceFields } from '@/app/admin/components/ProvenanceFields';
import { Footer } from '@/app/components/Footer';
import { ImageCreditCaption } from '@/app/components/ImageCreditCaption';
import { ImageCreditsList } from '@/app/components/ImageCreditsList';
import ProductDetail from '@/app/components/ProductDetail';
import { StorefrontProvider } from '@/app/components/StorefrontProvider';
import { ModelConfiguratorV4 } from '@/app/components/v4/ModelConfiguratorV4';
import * as admin from '@/app/lib/admin';
import { CREDIT_MISSING_NOTICE, looksLikeCcAttribution, type ImageCredit, type PublicImageCredit } from '@/app/lib/image-credits';
import { NEUTRAL_CONFIG } from '@/app/lib/storefront';

import { modelFixture, reply } from './support/device-commerce-fixtures';

/**
 * R25 · IMAGE-CREDITS-01 (D-PRC-9) — the visible credit of a CC BY / CC BY-SA picture the shop shows.
 *
 *  · the picture on show carries its credit under it: author, licence (linked) and source (linked); BY-SA adds that
 *    the adaptation is shared under the same licence. Links open apart, without passing the page along;
 *  · only addresses of the right kind become links (the server already builds them; this is a second belt);
 *  · «Créditos de imágenes» lists every credited picture, and says so when there is none;
 *  · the panel says that CC BY and CC BY-SA need the author and the source before verifying.
 */

jest.mock('@/app/lib/admin', () => ({
  ...jest.requireActual('@/app/lib/admin'),
  patchProductImage: jest.fn(),
}));
jest.mock('@/app/lib/auth', () => ({
  fetchWithAuth: jest.fn(),
  getCurrentUser: jest.fn(() => Promise.resolve(null)),
}));

const BY_SA: ImageCredit = {
  author_text: 'Autor: Ana Fotógrafa · Adaptación: fondo eliminado',
  license_name: 'CC BY-SA 4.0',
  license_url: 'https://creativecommons.org/licenses/by-sa/4.0/',
  source_url: 'https://commons.example.org/wiki/File:Azul.jpg',
  share_alike: true,
};
const BY: ImageCredit = {
  ...BY_SA, author_text: 'Autor: Luis Retratista', license_name: 'CC BY 2.0',
  license_url: 'https://creativecommons.org/licenses/by/2.0/', share_alike: false,
};
const PICTURE = `/api/storefront/images/${'c'.repeat(32)}`;

describe('pie de foto con el crédito', () => {
  it('dice autor, licencia y fuente, con enlaces que abren aparte', () => {
    render(<ImageCreditCaption credit={BY_SA} />);
    const caption = screen.getByTestId('image-credit');
    expect(caption).toHaveTextContent('Autor: Ana Fotógrafa · Adaptación: fondo eliminado');
    const licence = within(caption).getByRole('link', { name: /CC BY-SA 4\.0/ });
    expect(licence).toHaveAttribute('href', 'https://creativecommons.org/licenses/by-sa/4.0/');
    const source = within(caption).getByRole('link', { name: /Fuente/ });
    expect(source).toHaveAttribute('href', 'https://commons.example.org/wiki/File:Azul.jpg');
    for (const link of [licence, source]) {
      expect(link).toHaveAttribute('target', '_blank');
      expect(link).toHaveAttribute('rel', 'noopener noreferrer nofollow');
      expect(link).toHaveAccessibleName(/abre en otra pestaña/);
    }
    expect(caption).toHaveTextContent('La adaptación se comparte bajo la misma licencia.');
  });

  it('CC BY no lleva el aviso de compartir igual', () => {
    render(<ImageCreditCaption credit={BY} />);
    expect(screen.getByTestId('image-credit')).not.toHaveTextContent('misma licencia');
  });

  it('una dirección que no es la esperada no se convierte en enlace', () => {
    render(<ImageCreditCaption credit={{
      ...BY, license_url: 'https://evil.example/licenses/by/2.0/', source_url: 'javascript:alert(1)',
    }} />);
    const caption = screen.getByTestId('image-credit');
    expect(within(caption).queryAllByRole('link')).toHaveLength(0);
    expect(caption).toHaveTextContent('CC BY 2.0');
  });

  it('sin fuente no hay enlace de fuente', () => {
    render(<ImageCreditCaption credit={{ ...BY, source_url: null }} />);
    expect(within(screen.getByTestId('image-credit')).getAllByRole('link')).toHaveLength(1);
  });

  it('sin crédito no dibuja nada', () => {
    const { container } = render(<ImageCreditCaption credit={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('ficha del modelo', () => {
  it('la foto mostrada lleva su crédito', async () => {
    const model = modelFixture();
    model.variants = model.variants.map((variant) => ({
      ...variant,
      gallery: [{ url: PICTURE, alt_text: '', is_primary: true, width: 800, height: 600, is_demo: false, credit: BY_SA }],
      image_pending: false,
    }));
    global.fetch = jest.fn(async () => reply(model)) as unknown as typeof fetch;
    render(<StorefrontProvider config={NEUTRAL_CONFIG}><ModelConfiguratorV4 slug="equipo-x" /></StorefrontProvider>);
    const gallery = await screen.findByTestId('v4-gallery');
    expect(within(gallery).getByTestId('image-credit')).toHaveTextContent('Ana Fotógrafa');
  });

  it('una foto sin crédito no dibuja pie de crédito', async () => {
    const model = modelFixture();
    model.variants = model.variants.map((variant) => ({
      ...variant,
      gallery: [{ url: PICTURE, alt_text: '', is_primary: true, width: 800, height: 600, is_demo: false, credit: null }],
      image_pending: false,
    }));
    global.fetch = jest.fn(async () => reply(model)) as unknown as typeof fetch;
    render(<StorefrontProvider config={NEUTRAL_CONFIG}><ModelConfiguratorV4 slug="equipo-x" /></StorefrontProvider>);
    const gallery = await screen.findByTestId('v4-gallery');
    expect(within(gallery).queryByTestId('image-credit')).toBeNull();
  });

  it('la portada de un modelo sin línea que mostrar también lo lleva', async () => {
    const model = {
      ...modelFixture(), image_url: PICTURE, image_credit: BY, variants: [], used_units: [],
      lines: { new: { label: 'Nuevos', count: 0 }, used: { label: 'Seminuevos', count: 0 } },
    };
    global.fetch = jest.fn(async () => reply(model)) as unknown as typeof fetch;
    render(<StorefrontProvider config={NEUTRAL_CONFIG}><ModelConfiguratorV4 slug="equipo-x" /></StorefrontProvider>);
    const gallery = await screen.findByTestId('v4-gallery');
    expect(within(gallery).getByTestId('image-credit')).toHaveTextContent('Luis Retratista');
  });
});

describe('ficha de producto', () => {
  it('la foto mostrada lleva su crédito', async () => {
    global.fetch = jest.fn(() => Promise.resolve(new Response('[]'))) as unknown as typeof fetch;
    await act(async () => {
      render(<ProductDetail product={{
        id: 3, slug: 'tx-128-azul', name: 'Teléfono X 128 GB Azul', price: '3100.00', inventory: 2,
        product_model: 'telefono-x', condition_line: 'new', image_url: PICTURE, image_pending: false,
        images: [{ url: PICTURE, alt_text: '', is_primary: true, width: 10, height: 10, is_demo: false, credit: BY_SA }],
      }} />);
    });
    expect(screen.getByTestId('image-credit')).toHaveTextContent('CC BY-SA 4.0');
  });
});

describe('página «Créditos de imágenes»', () => {
  const ROW: PublicImageCredit = {
    model_name: 'Teléfono X', model_slug: 'telefono-x', colour: 'Azul', url: PICTURE, credit: BY_SA,
  };

  it('sin créditos lo dice', () => {
    render(<ImageCreditsList credits={[]} />);
    expect(screen.getByText('Por ahora no hay imágenes con créditos.')).toBeInTheDocument();
  });

  it('una lectura fallida no se presenta como lista vacía', () => {
    render(<ImageCreditsList credits={null} />);
    expect(screen.queryByText('Por ahora no hay imágenes con créditos.')).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(/No se pudieron leer los créditos/);
  });

  it('nombra modelo, color, autor, licencia y fuente de cada foto', () => {
    render(<ImageCreditsList credits={[ROW, { ...ROW, colour: '', url: `${PICTURE}x`, credit: BY }]} />);
    const items = screen.getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('Teléfono X');
    expect(items[0]).toHaveTextContent('Azul');
    expect(within(items[0]).getByRole('link', { name: /Teléfono X/ })).toHaveAttribute('href', '/modelo/telefono-x');
    expect(within(items[0]).getByRole('link', { name: /CC BY-SA 4\.0/ }))
      .toHaveAttribute('rel', 'noopener noreferrer nofollow');
    expect(items[0]).toHaveTextContent('La adaptación se comparte bajo la misma licencia.');
    expect(items[1]).toHaveTextContent('Luis Retratista');
  });

  it('una variante de un modelo no publicado se nombra sin enlace a una ficha que no existe', () => {
    render(<ImageCreditsList credits={[{ ...ROW, model_name: 'Teléfono X 128 GB Azul', model_slug: null }]} />);
    const item = screen.getByRole('listitem');
    expect(item).toHaveTextContent('Teléfono X 128 GB Azul');
    expect(within(item).queryByRole('link', { name: /Teléfono X/ })).toBeNull();
  });

  it('la página lee los créditos de la tienda y los muestra', async () => {
    global.fetch = jest.fn(async () => reply({ credits: [ROW] })) as unknown as typeof fetch;
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { default: Page } = require('@/app/creditos-imagenes/page') as { default: () => Promise<React.ReactElement> };
    render(await Page());
    expect(screen.getByRole('heading', { level: 1, name: 'Créditos de imágenes' })).toBeInTheDocument();
    expect(screen.getByTestId('image-credit')).toHaveTextContent('Ana Fotógrafa');
    expect(String((global.fetch as jest.Mock).mock.calls[0][0])).toMatch(/\/storefront\/image-credits\/?$/);
  });
});

describe('panel: procedencia', () => {
  it('recuerda que CC BY y CC BY-SA necesitan autor y fuente para verificarse', () => {
    render(<ProvenanceFields value={{ source_kind: 'licensed_stock', license: 'CC BY-SA 4.0', source_url: '', attribution: '' }}
      onChange={() => {}} errors={{}} kinds={[{ value: 'licensed_stock', label: 'Banco' }]} />);
    expect(screen.getByTestId('cc-credit-hint')).toHaveTextContent(/CC BY y CC BY-SA/);
    expect(screen.getByTestId('cc-credit-hint')).toHaveTextContent(/autor/);
  });
});

describe('pie de la tienda', () => {
  it('enlaza «Créditos de imágenes»', () => {
    global.fetch = jest.fn(async () => reply([])) as unknown as typeof fetch;
    render(<StorefrontProvider config={NEUTRAL_CONFIG}><Footer /></StorefrontProvider>);
    expect(screen.getByRole('link', { name: 'Créditos de imágenes' })).toHaveAttribute('href', '/creditos-imagenes');
  });
});

describe('panel: verificar una foto CC BY sin su crédito', () => {
  const api = admin as jest.Mocked<typeof admin>;
  const SOURCE: admin.AdminImageSource = {
    kind: 'licensed_stock', kind_label: 'Banco', url: '', license: 'CC BY-SA 4.0', attribution: '', is_demo: false,
    license_verified: false, license_verified_at: null, license_verified_by: null,
  };
  const IMAGE: admin.AdminProductImage = {
    id: 1, url: PICTURE, alt_text: '', is_primary: true, sort_order: 0, width: 10, height: 10, source: SOURCE,
    requires_license: true, public: false,
  };

  it('lo avisa antes y muestra el rechazo del servidor donde se muestran los errores', async () => {
    const refusal = 'Las licencias CC BY y CC BY-SA exigen el crédito: escribe el autor en «Atribución» antes de verificarla.';
    api.patchProductImage.mockRejectedValueOnce(new Error(refusal));
    render(<ProductGallery productId={7} productName="Teléfono" onChange={jest.fn()} images={[IMAGE]} />);
    expect(screen.getByTestId('cc-credit-missing')).toHaveTextContent(CREDIT_MISSING_NOTICE);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Verificar licencia: imagen 1' })); });
    await waitFor(() => expect(screen.getByText(refusal)).toBeInTheDocument());
  });

  it('con autor y fuente no avisa', () => {
    render(<ProductGallery productId={7} productName="Teléfono" onChange={jest.fn()}
      images={[{ ...IMAGE, source: { ...SOURCE, attribution: 'Autor: X', url: 'https://example.org/f' } }]} />);
    expect(screen.queryByTestId('cc-credit-missing')).toBeNull();
  });

  it('una licencia sin atribución obligatoria no avisa', () => {
    render(<ProductGallery productId={7} productName="Teléfono" onChange={jest.fn()}
      images={[{ ...IMAGE, source: { ...SOURCE, license: 'CC0 1.0' } }]} />);
    expect(screen.queryByTestId('cc-credit-missing')).toBeNull();
  });
});

describe('panel: qué textos son CC de atribución (sólo para avisar; decide el servidor)', () => {
  it.each([
    'CC BY-SA 4.0', 'BY-SA 4.0', 'Attribution 4.0 International', 'Atribución-CompartirIgual 4.0',
    'Attribution-NonCommercial 4.0 International', 'CC BY\u2010SA 4.0', 'Creative Commons',
    // Re-review of #553: a CC BY mention next to a public-domain one still is.
    'CC BY-SA 4.0, based on a public domain work', 'Public domain / CC BY-SA 4.0', 'CC BY 4.0 (antes CC0)',
    // Delta review of #553: a bare «BY-SA x.y» anywhere.
    'Licencia BY-SA 4.0', 'Wikimedia Commons BY-SA 4.0', 'Licensed under BY-SA 4.0', 'dual: GFDL and BY-SA 3.0',
  ])('%s sí', (text) => expect(looksLikeCcAttribution(text)).toBe(true));
  it.each([
    'CC0 1.0', 'Unsplash License', 'Autorización por correo, cc gerencia', 'Autorización escrita del distribuidor',
    'Autorizado por el proveedor; reconocimiento de marca Apple 2.0', 'Licencia del proveedor (atribución: no exigida) 2.0',
    'Autorización by 2/2026', 'Distribuidor autorizado by 3 años',
  ])('%s no', (text) => expect(looksLikeCcAttribution(text)).toBe(false));

  it('una foto verificada que la tienda no muestra dice por qué', () => {
    const reason = 'Las licencias CC BY y CC BY-SA exigen el crédito: escribe el autor en «Atribución» antes de verificarla.';
    render(<ProductGallery productId={7} productName="Teléfono" onChange={jest.fn()} images={[{
      id: 1, url: PICTURE, alt_text: '', is_primary: true, sort_order: 0, width: 10, height: 10, requires_license: true,
      public: false, hidden_reason: reason,
      source: { kind: 'licensed_stock', kind_label: 'Banco', url: '', license: 'CC BY-SA 4.0', attribution: '',
        is_demo: false, license_verified: true, license_verified_at: null, license_verified_by: null },
    }]} />);
    expect(screen.getByTestId('product-image-not-public')).toHaveTextContent(`No visible en la tienda: ${reason}`);
  });
});
