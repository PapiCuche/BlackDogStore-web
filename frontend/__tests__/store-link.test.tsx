import { render, screen } from '@testing-library/react';

import { StoreLink } from '@/app/components/StoreLink';

/**
 * SEC-INFRA-01 · un destino que escribió la tienda sólo es «del sitio» si de
 * verdad lo es.
 *
 * El navegador lee `/\host` como `//host` (y quita tabuladores y saltos de
 * línea de una URL), así que `/\evil.example` empieza por «/» y lleva a otro
 * sitio. Esa clase de destino no se trata como navegación interna: se abre
 * aparte y sin contar de dónde viene la visita, como cualquier enlace externo.
 */

jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className} data-internal="true">{children}</a>
  ),
}));

function link(href: string) {
  render(<StoreLink href={href}>Ir</StoreLink>);
  return screen.getByRole('link', { name: 'Ir' });
}

describe('StoreLink', () => {
  it('una ruta del sitio es navegación interna', () => {
    const a = link('/product/iphone-18');
    expect(a).toHaveAttribute('data-internal', 'true');
    expect(a).not.toHaveAttribute('target');
  });

  it.each(['//evil.example', '/\\evil.example', '/\\/evil.example', '/\t/evil.example', '/\n/evil.example'])(
    '%j no es del sitio: se abre aparte y sin referer',
    (href) => {
      const a = link(href);
      expect(a).not.toHaveAttribute('data-internal');
      expect(a).toHaveAttribute('target', '_blank');
      expect(a).toHaveAttribute('rel', 'noopener noreferrer');
    },
  );

  it('una URL http(s) se abre aparte', () => {
    const a = link('https://wa.me/51999888777');
    expect(a).not.toHaveAttribute('data-internal');
    expect(a).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('tel: y mailto: no abren otra pestaña', () => {
    for (const href of ['tel:+51999888777', 'mailto:hola@example.com']) {
      const { unmount } = render(<StoreLink href={href}>{href}</StoreLink>);
      const a = screen.getByRole('link', { name: href });
      expect(a).not.toHaveAttribute('data-internal');
      expect(a).not.toHaveAttribute('target');
      unmount();
    }
  });
});
