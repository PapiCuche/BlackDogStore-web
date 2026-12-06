import { render, screen } from '@testing-library/react';

/**
 * FISCAL-ANNUL-01 · PR-3 — la puerta de «Anulaciones y ajustes SUNAT»: se abre con `sales.fiscal.view`, sin puente
 * legacy, y sólo `sales.fiscal.annul` habilita pedir una anulación.
 */

const guardProps: Record<string, unknown>[] = [];
let granted: string[] = [];
jest.mock('@/app/admin/components/AccessGuard', () => ({
  AccessGuard: (props: { children: (access: unknown) => React.ReactNode } & Record<string, unknown>) => {
    guardProps.push(props);
    return props.children({ user: { username: 'ana' }, can: (capability: string) => granted.includes(capability) });
  },
}));
jest.mock('@/app/admin/components/AdminShell', () => ({
  AdminShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
const screenProps: Record<string, unknown>[] = [];
jest.mock('@/app/admin/components/fiscal-annulments/AnnulmentsScreen', () => ({
  AnnulmentsScreen: (props: Record<string, unknown>) => { screenProps.push(props); return <p>pantalla</p>; },
}));

/* eslint-disable-next-line @typescript-eslint/no-require-imports */
const Page = require('@/app/admin/sales/fiscal-adjustments/page').default;

beforeEach(() => { guardProps.length = 0; screenProps.length = 0; });

it('se abre con sales.fiscal.view y sin roles antiguos', () => {
  granted = ['sales.fiscal.view'];
  render(<Page />);
  expect(guardProps[0].capability).toBe('sales.fiscal.view');
  expect(guardProps[0].legacyRoles).toEqual([]);
  expect(screen.getByRole('heading', { name: 'Anulaciones y ajustes SUNAT' })).toBeInTheDocument();
  expect(screenProps.at(-1)).toEqual({ canAnnul: false });
});

it('sales.fiscal.annul habilita pedir', () => {
  granted = ['sales.fiscal.view', 'sales.fiscal.annul'];
  render(<Page />);
  expect(screenProps.at(-1)).toEqual({ canAnnul: true });
});
