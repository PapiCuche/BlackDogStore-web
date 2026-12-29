/**
 * @jest-environment node
 */

import { hasLocalMatch } from 'next/dist/shared/lib/match-local-pattern';

import nextConfig from '@/next.config';
import { canOptimise } from '@/app/components/ProductImage';

/**
 * PERF-LCP — el optimizador sólo acepta, de este sitio, las imágenes subidas
 * desde el panel.
 *
 * Sin `images.localPatterns`, Next deja optimizar CUALQUIER ruta local:
 * `/_next/image?url=/api/<lo que sea>` hacía que el servidor pidiera por dentro
 * esa ruta de la API. Ahora la lista es explícita, y todo lo que `ProductImage`
 * manda al optimizador tiene que caber en ella; en `next dev` una ruta que no
 * cabe hace LANZAR a `next/image`.
 */

const patterns = nextConfig.images?.localPatterns;
const ID = '0123456789abcdef'.repeat(2);

describe('images.localPatterns', () => {
  it('está declarado: no se deja abierta cualquier ruta local', () => {
    expect(Array.isArray(patterns)).toBe(true);
    expect(patterns!.length).toBeGreaterThan(0);
  });

  it('admite la ruta de una imagen del panel tal como la guarda el backend', () => {
    expect(hasLocalMatch(patterns, `/api/storefront/images/${ID}`)).toBe(true);
  });

  it('rechaza el resto de la API, consultas añadidas y rutas que escapan', () => {
    for (const url of [
      '/api/storefront/config',
      '/api/admin/storefront/images',
      `/api/storefront/images/${ID}?w=1`,
      `/api/storefront/images/${ID}/../../admin`,
      '/assets/branding/logo.png',
    ]) {
      expect([url, hasLocalMatch(patterns, url)]).toEqual([url, false]);
    }
  });

  it('todo lo que ProductImage manda al optimizador cabe en la lista', () => {
    expect(canOptimise(`/api/storefront/images/${ID}`)).toBe(true);
    for (const src of [
      `/api/storefront/images/${ID}`,
      `/api/storefront/images/${ID}/`,
      `/api/storefront/images/${ID}?v=2`,
      `/api/storefront/images/${ID.toUpperCase()}`,
    ]) {
      if (canOptimise(src)) expect([src, hasLocalMatch(patterns, src)]).toEqual([src, true]);
    }
  });
});

/**
 * SEC-INFRA-01 — `http://localhost` y `http://127.0.0.1` sólo fuera de un build
 * de producción. En `next dev` (la pasada E2E en :3002 con la API en
 * 127.0.0.1:8100) siguen ahí; en producción el optimizador no tiene por qué
 * pedir nada a la propia máquina por HTTP.
 */
describe('images.remotePatterns y el bucle local', () => {
  const env = process.env as Record<string, string | undefined>;
  const saved = { NODE_ENV: env.NODE_ENV, NEXT_PUBLIC_IMAGE_HOSTS: env.NEXT_PUBLIC_IMAGE_HOSTS };
  afterEach(() => {
    env.NODE_ENV = saved.NODE_ENV;
    env.NEXT_PUBLIC_IMAGE_HOSTS = saved.NEXT_PUBLIC_IMAGE_HOSTS;
  });

  function hostsFor(nodeEnv: string) {
    env.NODE_ENV = nodeEnv;
    env.NEXT_PUBLIC_IMAGE_HOSTS = 'cdn.example.com';
    let config: typeof nextConfig | undefined;
    jest.isolateModules(() => {
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      config = require('@/next.config').default;
    });
    return (config!.images?.remotePatterns ?? []).map((p) => {
      const { protocol, hostname } = p as { protocol?: string; hostname: string };
      return `${protocol}://${hostname}`;
    });
  }

  it('en producción no hay localhost ni 127.0.0.1', () => {
    const hosts = hostsFor('production');
    expect(hosts).toEqual(['https://cdn.example.com']);
  });

  it('en desarrollo siguen permitidos', () => {
    expect(hostsFor('development')).toEqual([
      'https://cdn.example.com', 'http://localhost', 'http://127.0.0.1',
    ]);
  });
});
