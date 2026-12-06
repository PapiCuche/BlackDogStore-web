import { render, screen, within } from '@testing-library/react';

import { CatalogModels } from '@/app/components/CatalogModels';
import { StorefrontProvider } from '@/app/components/StorefrontProvider';
import { NEUTRAL_CONFIG } from '@/app/lib/storefront';
import type { CatalogModelCard, CatalogModelList } from '@/app/lib/catalog-models';

import { reply } from './support/device-commerce-fixtures';

/**
 * CATALOG-COVER-GAP — a catalogue card whose cover the shop may not show (COVER-LICENCE-GATE, #489) draws the same
 * «Imagen pendiente» marker as the model page, cart and checkout, never a monogram: every model of a one-brand
 * catalogue starts with the same letter, so a page of monograms reads as broken cards that all look alike.
 *
 *  · the marker fills the photo box, is decorative (the link already says the model's name) and says «Imagen
 *    pendiente» to sighted customers;
 *  · the name, the price, the line and «Agotado» stay exactly where they were;
 *  · a card with a cover the shop serves shows the photo and no marker.
 */

let pathname = '/v4';
jest.mock('next/navigation', () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));

/* eslint-disable @typescript-eslint/no-require-imports */
const { HomeV4 } = require('@/app/components/v4/HomeV4');
/* eslint-enable @typescript-eslint/no-require-imports */

const COVER = `/api/storefront/images/${'d'.repeat(32)}`;

function card(slug: string, extra: Partial<CatalogModelCard> = {}): CatalogModelCard {
  return {
    slug, name: `iPhone ${slug}`, image_url: '', category: null, from_price: '3999.00', has_new: true,
    has_used: false, sold_out: false, ...extra,
  };
}

function list(results: CatalogModelCard[]): CatalogModelList {
  return { lines: { new: { label: 'Nuevos', count: results.length }, used: { label: 'Seminuevos', count: 0 } }, results };
}

const RESULTS = [card('15', { image_url: COVER }), card('16'), card('17', { sold_out: true })];

function expectPending(link: HTMLElement) {
  const marker = within(link).getByTestId('image-pending');
  expect(marker).toHaveTextContent('Imagen pendiente');
  // Decorative: hidden from assistive technology, so the link is named by the model alone.
  expect(marker.closest('[aria-hidden="true"]')).not.toBeNull();
  expect(within(link).queryByRole('img')).toBeNull();
  // Never a monogram: no box holding only the model's first letter.
  expect(within(link).queryByText(/^I$/)).toBeNull();
}

describe('tarjetas del catálogo V3 sin portada visible', () => {
  beforeEach(() => {
    pathname = '/product';
    global.fetch = jest.fn(async () => reply(list(RESULTS))) as unknown as typeof fetch;
  });

  it('muestran «Imagen pendiente» en la caja de la foto, nunca una inicial', async () => {
    render(<CatalogModels category="" line="" onLineChange={() => {}} />);
    const link = await screen.findByRole('link', { name: /iPhone 16/ });
    expectPending(link);
    expect(link).toHaveAttribute('href', '/modelo/16');
    expect(within(link).getByText(/3[\s,.]?999/)).toBeInTheDocument();
  });

  it('una tarjeta agotada sin portada conserva su rótulo y su precio', async () => {
    render(<CatalogModels category="" line="" onLineChange={() => {}} />);
    const link = await screen.findByRole('link', { name: /iPhone 17/ });
    expectPending(link);
    expect(within(link).getByText(/Agotado/i)).toBeInTheDocument();
    expect(within(link).getByText(/3[\s,.]?999/)).toBeInTheDocument();
  });

  it('una portada servida se muestra sin marcador', async () => {
    render(<CatalogModels category="" line="" onLineChange={() => {}} />);
    const link = await screen.findByRole('link', { name: /iPhone 15/ });
    expect(within(link).getByRole('img')).toBeInTheDocument();
    expect(within(link).queryByTestId('image-pending')).toBeNull();
  });
});

describe('tarjetas de la portada V4 sin portada visible', () => {
  beforeEach(() => {
    pathname = '/v4';
  });

  it('muestran «Imagen pendiente», nunca una inicial; la portada servida, su foto', () => {
    render(<StorefrontProvider config={NEUTRAL_CONFIG}><HomeV4 models={list(RESULTS)} /></StorefrontProvider>);
    expectPending(screen.getByRole('link', { name: /iPhone 16/ }));
    expectPending(screen.getByRole('link', { name: /iPhone 17/ }));
    const withCover = screen.getByRole('link', { name: /iPhone 15/ });
    expect(withCover.querySelector('img')).not.toBeNull();
    expect(within(withCover).queryByTestId('image-pending')).toBeNull();
  });
});
