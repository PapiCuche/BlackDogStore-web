import { act, fireEvent, render, screen } from '@testing-library/react';
import { StorageView, formatBytes } from '@/app/admin/components/StorageView';
import { UsedPhotoCompactSettings } from '@/app/admin/components/UsedPhotoCompactSettings';
import type { StorageReport } from '@/app/admin/lib/internal-api';
import { fetchWithAuth } from '@/app/lib/auth';

/**
 * MEDIA-OPT-01 · E — Administración › Almacenamiento (read-only) and the «compact sold used-device photos» switch.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

const REPORT: StorageReport = {
  storage: {
    commercial: { count: 16, bytes: 13 * 1024 * 1024 },
    evidence: { service: { count: 2, bytes: 1024 * 1024 }, trade_in: { count: 1, bytes: 512 * 1024 } },
  },
  optimised: { photos: 3, bytes_saved: 2 * 1024 * 1024 },
  policy: { compact_after_sale: true, retention_months: 6, legal_retention_months: null, used_warranty_days: null },
  simulation: {
    compact: 2, thumbnail: 1, purge: 0, kept: 4,
    kept_by_reason: [{ code: 'warranty_unknown', label: 'la garantía no tiene plazo definido', count: 3 },
      { code: 'evidence_defect', label: 'es una foto de defecto: prueba del estado vendido', count: 1 }],
  },
  last_run: { started_at: '2026-12-08T07:15:00Z', finished_at: '2026-12-08T07:15:04Z', done: { compacted: 2 },
    errors: 1, bytes_freed: 1536 * 1024 },
  recent_errors: [{ at: '2026-12-08T07:15:03Z', photo_id: 41, detail: 'OSError' }],
};

describe('Almacenamiento', () => {
  it('formats sizes for people', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2 KB');
    expect(formatBytes(13 * 1024 * 1024)).toBe('13.0 MB');
  });

  it('shows space, saving, the simulation with its reasons and the last run with its errors', () => {
    render(<StorageView report={REPORT} />);
    expect(screen.getByText('13.0 MB')).toBeInTheDocument();
    expect(screen.getByText('1.5 MB')).toBeInTheDocument();
    expect(screen.getByText('2.0 MB')).toBeInTheDocument();
    expect(screen.getByText(/6 meses desde la entrega/)).toBeInTheDocument();
    expect(screen.getByText(/sin plazo definido \(bloquea la eliminación\)/)).toBeInTheDocument();
    expect(screen.getByRole('table', { name: /se conservan, por motivo/i })).toHaveTextContent(
      'la garantía no tiene plazo definido3');
    expect(screen.getByText(/2 compactadas; 1.5 MB liberados; 1 con error/)).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Errores recientes' })).toHaveTextContent('foto 41: OSError');
  });

  it('says when nothing ran yet and when there is no term', () => {
    render(<StorageView report={{ ...REPORT, last_run: null, recent_errors: [],
      policy: { ...REPORT.policy, retention_months: null } }} />);
    expect(screen.getByText('Todavía no se ha ejecutado.')).toBeInTheDocument();
    expect(screen.getByText(/sin plazo: no se elimina nada/)).toBeInTheDocument();
  });
});

describe('Fotos de seminuevos vendidos', () => {
  it('saves only its own field', async () => {
    const onSaved = jest.fn();
    jest.mocked(fetchWithAuth).mockResolvedValue({
      ok: true, status: 200,
      json: async () => ({ settings: { used_photo_compact_after_sale: true } }),
    } as Response);
    render(<UsedPhotoCompactSettings companyId={7} compact={false} canEdit onSaved={onSaved} />);
    fireEvent.click(screen.getByLabelText('Compactar las fotos de seminuevos vendidos'));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar fotos de seminuevos' })); });
    const [, init] = jest.mocked(fetchWithAuth).mock.calls[0];
    expect(JSON.parse(String(init?.body))).toEqual({ used_photo_compact_after_sale: true });
    expect(onSaved).toHaveBeenCalled();
  });

  it('without permission it is read-only', () => {
    render(<UsedPhotoCompactSettings companyId={7} compact canEdit={false} onSaved={jest.fn()} />);
    expect(screen.getByLabelText('Compactar las fotos de seminuevos vendidos')).toBeDisabled();
    expect(screen.queryByRole('button')).toBeNull();
  });
});
