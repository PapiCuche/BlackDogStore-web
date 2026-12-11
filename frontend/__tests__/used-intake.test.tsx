/**
 * USED-INTAKE-01 — cada seminuevo entra como ÉL MISMO, con lo que se vio de él, parte por parte.
 *
 * «iPhone 15 Pro 256 GB, 3 unidades» no significa que los tres compartan IMEI, estado o batería: cada equipo de la
 * línea empieza «Por inspeccionar» y nada de lo leído en uno se copia a otro. Las partes usan las palabras de la
 * evaluación de parte de pago. Nada de esto bloquea la recepción ni publica. IMEIs ficticios.
 */
import React, { useState } from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { ReceivingLinesEditor } from '@/app/admin/components/ReceivingLinesEditor';
import { UnitListingDialog } from '@/app/admin/components/UsedUnitsPanel';
import { fetchWithAuth } from '@/app/lib/auth';
import type { StockUnit } from '@/app/lib/stock-units';
import { serverProblems } from '@/app/admin/components/ReceivingWizard';
import { UnitInspectionSection } from '@/app/admin/components/UnitInspectionFields';
import {
  blankUnit, buildReceiptBody, newLine, validateLines, type DraftLine, type DraftUnit, type ReceiptPreview,
  type ReceiptProduct,
} from '@/app/admin/lib/inventory-receipts';
import { applyToAllUnits } from '@/app/admin/lib/receive-bulk';
import { commitRows, type StagedRow } from '@/app/admin/lib/receive-list';
import { OUTCOME_LABELS } from '@/app/admin/lib/trade-in-api';
import {
  CHECK_OPTIONS, inspectionSummary, partsToInspect, REPAIR_OPTIONS, TO_INSPECT,
} from '@/app/admin/lib/used-inspection';

import { reply } from './support/device-commerce-fixtures';

jest.mock('next/navigation', () => ({ usePathname: () => '/admin/inventory/receive', useRouter: () => ({ push: jest.fn() }) }));
jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/app/lib/admin', () => ({ ...jest.requireActual('@/app/lib/admin'), fetchAdminProducts: jest.fn() }));

const USED: ReceiptProduct = { id: 5, name: 'iPhone 15 Pro 256 GB Seminuevo', is_serialized: true, requires_imei: true, condition_line: 'used' };
const NEW: ReceiptProduct = { id: 6, name: 'iPhone 15 Pro 256 GB', is_serialized: true, requires_imei: true, condition_line: 'new' };
const origin = { branch: 1, supplier: null, document_ref: '', notes: '' } as never;
const IMEIS = ['356789012345672', '490154203237518', '352099001761481'];

const device = (n: number, extra: Partial<DraftUnit> = {}, condition = 'used'): DraftUnit =>
  ({ ...blankUnit(condition), serial_number: `FAKE00000${n}`, imei: IMEIS[n], ...extra });

function lineOf(product: ReceiptProduct, units: DraftUnit[]): DraftLine {
  return { ...newLine(product), units };
}

const sentUnits = (line: DraftLine, opts: { costs: boolean; prices?: boolean }) =>
  (buildReceiptBody(origin, [line], opts).body.lines[0] as { units: Record<string, unknown>[] }).units;

describe('el vocabulario', () => {
  it('las partes hablan con las palabras de la evaluación de parte de pago', () => {
    expect(CHECK_OPTIONS.map((o) => o.value)).toEqual(['works', 'detail', 'not_working', 'replaced', 'not_verified', 'not_applicable']);
    for (const option of CHECK_OPTIONS) expect(option.label).toBe(OUTCOME_LABELS[option.value]);
    expect(REPAIR_OPTIONS.map((o) => o.value)).toEqual(['none', 'repaired', 'not_verified']);
  });

  it('lo no leído queda «Por inspeccionar» y el resumen dice sólo lo leído', () => {
    expect(partsToInspect({})).toEqual(['Pantalla', 'Face ID / Touch ID', 'Cámaras', 'Reparaciones', 'Estado funcional']);
    const reading = { screen_state: 'works', cameras_state: 'detail', repairs: 'repaired', functional_state: 'full' };
    expect(partsToInspect(reading)).toEqual(['Face ID / Touch ID']);
    expect(inspectionSummary(reading)).toBe('Pantalla: Funciona · Cámaras: Con detalle · Reparaciones: Con reparaciones · Sin fallas declaradas');
    // Un código desconocido no cuenta como leído.
    expect(partsToInspect({ screen_state: 'rota' })).toContain('Pantalla');
  });
});

describe('lo que viaja al servidor', () => {
  it('un seminuevo manda SU lectura; lo vacío no viaja', () => {
    const line = lineOf(USED, [device(0, {
      screenState: 'works', biometricsState: 'not_working', camerasState: 'detail', repairs: 'repaired',
      repairsDetail: ' Batería cambiada ', functionalState: 'with_faults', defects: 'Face ID no responde',
      accessories: 'Caja', warranty: '90',
    })]);
    expect(sentUnits(line, { costs: false, prices: true })[0]).toMatchObject({
      screen_state: 'works', biometrics_state: 'not_working', cameras_state: 'detail', repairs: 'repaired',
      repairs_detail: 'Batería cambiada', functional_state: 'with_faults', defects: 'Face ID no responde',
      accessories: 'Caja', warranty_days: 90,
    });
    const [blank] = sentUnits(lineOf(USED, [device(1)]), { costs: false, prices: true });
    for (const key of ['screen_state', 'biometrics_state', 'cameras_state', 'repairs', 'repairs_detail', 'functional_state', 'defects', 'accessories', 'warranty_days']) {
      expect(blank).not.toHaveProperty(key);
    }
  });

  it('la garantía sólo la manda quien fija precios', () => {
    const line = lineOf(USED, [device(0, { warranty: '30', screenState: 'works' })]);
    const [unit] = sentUnits(line, { costs: false, prices: false });
    expect(unit).not.toHaveProperty('warranty_days');
    expect(unit).toHaveProperty('screen_state', 'works');
  });

  it('un equipo nuevo nunca manda la lectura de un seminuevo', () => {
    const [unit] = sentUnits(lineOf(NEW, [device(0, { screenState: 'works', accessories: 'Caja', warranty: '30' }, 'new')]), { costs: false, prices: true });
    expect(unit).not.toHaveProperty('screen_state');
    expect(unit).not.toHaveProperty('accessories');
    expect(unit).not.toHaveProperty('warranty_days');
  });

  it('valida lo evidente: con fallas pide defectos, la garantía en días y los largos', () => {
    const line = lineOf(USED, [
      device(0, { functionalState: 'with_faults' }),
      device(1, { warranty: '5000', repairsDetail: 'x'.repeat(301) }),
      device(2, { screenState: '' }),
    ]);
    const problems = validateLines([line], { costs: false, prices: true })[line.key].units;
    expect(problems[line.units[0].key].defects).toMatch(/con fallas/);
    expect(problems[line.units[1].key].warranty).toMatch(/días/);
    expect(problems[line.units[1].key].repairsDetail).toMatch(/300/);
    // Una parte sin leer nunca es un problema.
    expect(problems[line.units[2].key]).toBeUndefined();
  });

  it('el servidor que señala una parte la pone en el campo de ese equipo', () => {
    const preview = {
      lines: [{ index: 0, status: 'error', errors: [], duplicates: [], unit_issues: [{ unit: 1, field: 'screen_state', kind: 'error', message: 'no se indica' }] }],
    } as unknown as ReceiptPreview;
    const out = serverProblems(preview, ['L1'], [['u0', 'u1']], (_i, m) => m);
    expect(out.L1.units.u1).toEqual({ screenState: 'no se indica' });
  });
});

describe('nada se copia de un equipo a otro', () => {
  it('cada equipo nuevo de una línea empieza por inspeccionar', () => {
    const fresh = blankUnit('used');
    expect([fresh.screenState, fresh.biometricsState, fresh.camerasState, fresh.repairs, fresh.repairsDetail, fresh.functionalState, fresh.defects, fresh.accessories, fresh.warranty])
      .toEqual(['', '', '', '', '', '', '', '', '']);
  });

  it('«Aplicar a todos» no toca la lectura de ningún equipo', () => {
    const units = [device(0, { screenState: 'works' }), device(1)];
    const { units: next } = applyToAllUnits(units, { cost: '10.00', battery: '90' }, { costs: true, prices: true, used: true, grades: false }, { overwrite: true });
    expect(next.map((u) => u.screenState)).toEqual(['works', '']);
  });

  it('«3 unidades» de una lista pegada son tres equipos sin lectura', () => {
    const row = (id: number, imei: string): StagedRow => ({
      id, kind: 'device', line: 'used', model: 'iPhone 15 Pro', capacityGb: 256, colour: 'negro', ramGb: null, sim: '', region: '',
      serial: '', imei, imei2: '', condition: 'used', battery: '', grade: '', notes: '', cost: '', price: '', publicNotes: '',
      quantity: '', source: '', hints: [], product: USED,
    } as StagedRow);
    const { lines } = commitRows([row(1, IMEIS[0]), row(2, IMEIS[1]), row(3, IMEIS[2])], [], { costs: false });
    expect(lines[0].units).toHaveLength(3);
    for (const unit of lines[0].units) expect(partsToInspect({ screen_state: unit.screenState, repairs: unit.repairs })).toContain('Pantalla');
  });

  it('en pantalla: elegir la pantalla de un equipo no cambia la del otro', async () => {
    let latest: DraftLine[] = [];
    function Harness() {
      const [lines, setLines] = useState([lineOf(USED, [device(0), device(1)])]);
      return (
        <ReceivingLinesEditor
          lines={lines} onLines={(next) => { latest = next; setLines(next); }} canCosts={false} canManageProducts
          problems={null} focus={null} onCreateArticle={() => {}} grades={[]}
        />
      );
    }
    const u = userEvent.setup();
    await act(async () => { render(<Harness />); });
    const sections = screen.getAllByText(/Inspección del equipo/).map((el) => el.closest('details') as HTMLElement);
    expect(sections).toHaveLength(2);
    expect(sections[0]).toHaveTextContent('5 por inspeccionar');
    await u.click(sections[0].querySelector('summary') as HTMLElement);
    const screenGroup = within(sections[0]).getByRole('group', { name: 'Pantalla' });
    await u.click(within(screenGroup).getByLabelText('No funciona'));
    expect(latest[0].units.map((x) => x.screenState)).toEqual(['not_working', '']);
    expect(sections[0]).toHaveTextContent('4 por inspeccionar');
    expect(sections[1]).toHaveTextContent('5 por inspeccionar');
  });
});

describe('la sección de un equipo', () => {
  it('fichas grandes, «Por inspeccionar» primero, y la garantía sólo con autoridad de precios', async () => {
    const onChange = jest.fn();
    const unit = device(0, { repairs: 'repaired' });
    const { rerender } = render(<UnitInspectionSection unit={unit} index={1} problems={{}} canPrice={false} onChange={onChange} />);
    await userEvent.setup().click(screen.getByText(/Inspección del equipo 1/));
    const group = screen.getByRole('group', { name: 'Cámaras' });
    const chips = within(group).getAllByRole('radio');
    expect(chips.map((c) => c.closest('label')?.textContent)).toEqual([TO_INSPECT, ...CHECK_OPTIONS.map((o) => o.label)]);
    for (const chip of chips) expect(chip.closest('label')?.className).toMatch(/min-h-11/);
    expect(screen.queryByLabelText(/Garantía propia/)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Detalle de reparaciones/)).toBeInTheDocument();
    await userEvent.setup().click(within(group).getByLabelText('Reemplazado'));
    expect(onChange).toHaveBeenCalledWith({ camerasState: 'replaced' });
    rerender(<UnitInspectionSection unit={unit} index={1} problems={{ defects: 'Completa «Defectos».' }} canPrice onChange={onChange} />);
    expect(screen.getByLabelText(/Garantía propia/)).toBeInTheDocument();
    expect(screen.getByText('Completa «Defectos».').closest('details')).toHaveAttribute('open');
  });

  it('cerrada no dibuja sus fichas (200 equipos no son 5000 controles); se dibujan al abrirla', async () => {
    const unit = device(0);
    render(<UnitInspectionSection unit={unit} index={1} problems={{}} canPrice={false} onChange={jest.fn()} />);
    const section = screen.getByTestId(`inspection-${unit.key}`);
    expect(section).not.toHaveAttribute('open');
    expect(section.querySelectorAll('input, textarea')).toHaveLength(0);
    expect(section).toHaveTextContent('5 por inspeccionar');
    await userEvent.setup().click(section.querySelector('summary') as HTMLElement);
    expect(within(section).getByRole('group', { name: 'Pantalla' })).toBeInTheDocument();
  });

  it('fixing the problem never folds the section under the cursor', () => {
    const unit = device(0, { functionalState: 'with_faults' });
    const props = { unit, index: 1, canPrice: false, onChange: jest.fn() };
    const { rerender, getByTestId } = render(<UnitInspectionSection {...props} problems={{}} />);
    const section = getByTestId(`inspection-${unit.key}`);
    expect(section).not.toHaveAttribute('open');
    rerender(<UnitInspectionSection {...props} problems={{ defects: 'Completa «Defectos».' }} />);
    expect(section).toHaveAttribute('open');
    rerender(<UnitInspectionSection {...props} problems={{}} />);
    expect(section).toHaveAttribute('open');
  });

  it('cerrada con un error, el resumen lo dice', () => {
    const unit = device(0);
    const props = { unit, index: 1, canPrice: false, onChange: jest.fn() };
    render(<UnitInspectionSection {...props} problems={{ camerasState: 'Elige el estado de las cámaras.' }} />);
    const section = screen.getByTestId(`inspection-${unit.key}`);
    fireEvent.click(section.querySelector('summary') as HTMLElement);
    expect(section).not.toHaveAttribute('open');
    expect(section.querySelector('summary')).toHaveTextContent('Revisar: Cámaras');
  });

  it('un error nuevo reabre la sección que la persona cerró', async () => {
    const unit = device(0);
    const props = { unit, index: 1, canPrice: false, onChange: jest.fn() };
    const { rerender } = render(<UnitInspectionSection {...props} problems={{ defects: 'Completa «Defectos».' }} />);
    const section = screen.getByTestId(`inspection-${unit.key}`);
    expect(section).toHaveAttribute('open');
    // The browser fires «toggle» after the click: let it reach the component, as it does before the next answer.
    await act(async () => { fireEvent.click(section.querySelector('summary') as HTMLElement); await new Promise((r) => setTimeout(r, 0)); });
    expect(section).not.toHaveAttribute('open');
    rerender(<UnitInspectionSection {...props} problems={{ defects: 'Completa «Defectos».', camerasState: 'Elige el estado de las cámaras.' }} />);
    expect(section).toHaveAttribute('open');
    expect(screen.getByText('Elige el estado de las cámaras.')).toBeInTheDocument();
  });

  it('cerrada, sólo un campo con problema que antes no lo tenía la reabre (no un mensaje renumerado ni uno menos)', async () => {
    const unit = device(0);
    const props = { unit, index: 1, canPrice: false, onChange: jest.fn() };
    const both = { defects: 'Equipo 3: completa «Defectos».', accessories: 'Equipo 3: demasiado largo.' };
    const { rerender } = render(<UnitInspectionSection {...props} problems={both} />);
    const section = screen.getByTestId(`inspection-${unit.key}`);
    await act(async () => { fireEvent.click(section.querySelector('summary') as HTMLElement); await new Promise((r) => setTimeout(r, 0)); });
    expect(section).not.toHaveAttribute('open');
    rerender(<UnitInspectionSection {...props} problems={{ defects: 'Equipo 4: completa «Defectos».', accessories: 'Equipo 4: demasiado largo.' }} />);
    expect(section).not.toHaveAttribute('open');
    rerender(<UnitInspectionSection {...props} problems={{ defects: 'Equipo 4: completa «Defectos».' }} />);
    expect(section).not.toHaveAttribute('open');
  });

  it('un error de detalle de reparaciones muestra su campo aunque no diga «Con reparaciones»', () => {
    const unit = device(0);
    render(<UnitInspectionSection unit={unit} index={1} canPrice={false} onChange={jest.fn()}
      problems={{ repairsDetail: 'El detalle es demasiado largo.' }} />);
    expect(screen.getByLabelText(/Detalle de reparaciones/)).toBeInTheDocument();
    expect(screen.getByText('El detalle es demasiado largo.')).toBeInTheDocument();
  });

  it('un artículo nuevo no muestra la inspección por partes', async () => {
    function Harness() {
      const [lines, setLines] = useState([lineOf(NEW, [device(0, {}, 'new')])]);
      return (
        <ReceivingLinesEditor
          lines={lines} onLines={setLines} canCosts={false} canManageProducts problems={null} focus={null}
          onCreateArticle={() => {}} grades={[]}
        />
      );
    }
    await act(async () => { render(<Harness />); });
    expect(screen.queryByText(/Inspección del equipo/)).not.toBeInTheDocument();
  });
});

describe('la ficha del equipo', () => {
  const UNIT = {
    id: 7, product_id: 52, product_name: 'Equipo X seminuevo', branch_id: 1, branch_name: 'Central',
    serial_number: 'SER123', imei: '356789012345678', imei2: null, condition: 'used', condition_label: 'Usado',
    status: 'available', status_label: 'Disponible', received_at: '2026-10-01T10:00:00Z', sold_at: null, order_id: null,
    sale_price: null, photos: [], inspection_status: 'pending', warranty_days: null, functional_state: 'full', defects: '',
    accessories: '', screen_state: 'works', biometrics_state: '', cameras_state: '', repairs: '', repairs_detail: '',
  } as unknown as StockUnit;

  it('muestra lo leído, dice lo que falta y sólo manda lo que cambió', async () => {
    const send = fetchWithAuth as jest.Mock;
    const writes: unknown[] = [];
    send.mockReset();
    send.mockImplementation(async (_input: unknown, init: RequestInit = {}) => {
      // UNIT-HOLD-01: the ficha also READS the device's photo hold; only writes are recorded.
      if ((init.method ?? 'GET').toUpperCase() === 'GET') return reply({ can_manage: false, active: null, results: [], kinds: [] });
      const body = JSON.parse(String(init.body ?? '{}'));
      writes.push(body);
      return reply({ ...UNIT, ...body });
    });
    render(
      <UnitListingDialog unit={UNIT} grades={[]} canEdit canManagePrice={false} canSeeCost={false} onClose={() => {}} onSaved={() => {}} />,
    );
    const dialog = screen.getByRole('dialog');
    const pantalla = within(dialog).getByRole('group', { name: 'Pantalla' });
    expect(within(pantalla).getByLabelText('Funciona')).toBeChecked();
    expect(dialog).toHaveTextContent(`${TO_INSPECT}: Face ID / Touch ID, Cámaras, Reparaciones`);
    fireEvent.click(within(within(dialog).getByRole('group', { name: 'Reparaciones' })).getByLabelText('Con reparaciones'));
    fireEvent.change(within(dialog).getByLabelText(/Detalle de reparaciones/), { target: { value: 'Pantalla cambiada' } });
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Guardar' })); });
    expect(writes).toEqual([{ repairs: 'repaired', repairs_detail: 'Pantalla cambiada' }]);
  });
});
