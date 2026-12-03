/**
 * C3b, review 2 of #476 — the till's answer to a 409 about the SUNAT environment, rendered: the reason in words,
 * the options relabelled at once, the fresh options only for the same company, and the explicit confirmation of a
 * real emission naming document, series, issuer and RUC.
 */
import { useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { environmentRefusalText, freshReceiptOptions, relabelledOptions } from '@/app/admin/lib/pos-environment';
import {
  PosReceiptSelector, RealEmissionConfirm, needsRealEmissionConfirmation, type ReceiptOption,
} from '@/app/admin/sales/pos/PosReceiptSelector';

const BETA: ReceiptOption[] = [
  { value: 'sales_note', label: 'Nota de venta interna', branches: [4], enabled: true },
  { value: 'boleta', label: 'Boleta electrónica · BETA', branches: [4], enabled: true, environment: 'beta' },
];
const PRODUCTION: ReceiptOption[] = [
  BETA[0],
  { value: 'boleta', label: 'Boleta electrónica', branches: [4], enabled: true, environment: 'production',
    issuer: { legal_name: 'EMPRESA PRUEBA SAC', tax_id: '20100066603' }, series: { '4': 'B001' } },
];

/** The till's receipt step and its refusal branch, as the page wires them. */
function Till({ load }: { load: (company: number | null) => Promise<{ receipt_options: ReceiptOption[] }> }) {
  const [options, setOptions] = useState(BETA);
  const [value, setValue] = useState('boleta');
  const [confirmed, setConfirmed] = useState(false);
  const [feedback, setFeedback] = useState('');
  const chosen = options.find((o) => o.value === value) ?? null;
  function refused(code: string, environment: string) {
    setOptions((current) => relabelledOptions(current, environment));
    setConfirmed(false);
    setFeedback(environmentRefusalText(code, environment));
    void freshReceiptOptions(3, load, () => 3).then((fresh) => {
      if (fresh !== null) { setOptions(fresh); setConfirmed(false); }
    });
  }
  return (
    <div>
      <PosReceiptSelector options={options} branch={4} value={value} onChange={setValue} />
      {needsRealEmissionConfirmation(chosen) && chosen ? (
        <RealEmissionConfirm option={chosen} branch={4} checked={confirmed} onChange={setConfirmed} />
      ) : null}
      <button type="button" onClick={() => refused('environment_changed', 'production')}>409</button>
      <p role="status">{feedback}</p>
    </div>
  );
}

it('a 409 to PRODUCCIÓN: says why, relabels at once, then shows the fresh options and asks for the confirmation', async () => {
  const load = jest.fn(async () => ({ receipt_options: PRODUCTION }));
  render(<Till load={load} />);
  expect(screen.queryByRole('checkbox', { name: /Confirmo la emisión REAL/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '409' }));
  expect(screen.getByRole('status')).toHaveTextContent('El ambiente de SUNAT cambió y no se cobró nada');
  expect(screen.getByRole('status')).toHaveTextContent('Comprobante electrónico · SUNAT');
  expect(screen.getByRole('option', { name: 'Boleta electrónica' })).toBeInTheDocument();
  const confirm = await screen.findByRole('checkbox', {
    name: /boleta electrónica, serie B001, a nombre de EMPRESA PRUEBA SAC, RUC 20100066603/ });
  expect(confirm).not.toBeChecked();
  expect(load).toHaveBeenCalledWith(3);
});

it('a fresh read for another company, or a failed one, changes nothing', async () => {
  const load = jest.fn(async () => ({ receipt_options: PRODUCTION }));
  await expect(freshReceiptOptions(3, load, () => 5)).resolves.toBeNull();
  const failing = jest.fn(async () => { throw new Error('red'); });
  await expect(freshReceiptOptions(3, failing, () => 3)).resolves.toBeNull();
  await waitFor(() => expect(load).toHaveBeenCalledTimes(1));
});

it('each code has its own words', () => {
  expect(environmentRefusalText('environment_missing', 'beta')).toContain('No se indicó el ambiente de SUNAT');
  expect(environmentRefusalText('production_confirmation_required', 'production')).toContain('sería REAL ante SUNAT');
  expect(environmentRefusalText('environment_changed', 'beta')).toContain('Comprobante electrónico · BETA');
});
