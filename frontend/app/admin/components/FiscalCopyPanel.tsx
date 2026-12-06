"use client";

// FISCAL-MAIL-COPY — «Copias fiscales por correo» (owner, 2026-12-05).
//
// What the internal copies of this company's settled electronic documents are doing: the address (the
// server sends it masked to whoever cannot manage the company), what went today, what waits and what
// failed, the last send, and the last failed or pending copies. «Reenviar» exists only when the server
// says `can_resend` (company.manage), asks for a confirmation, and goes to the manual endpoint of that
// document or void communication; the server checks everything again.

import { useCallback, useEffect, useState } from "react";
import {
  fetchFiscalCopies,
  resendFiscalCopy,
  type FiscalCopyOverview,
  type FiscalCopyRow,
} from "../lib/internal-api";
import { internalButtonClass } from "./internal-ui";

const STATUS_LABEL: Record<string, string> = {
  pending: "Pendiente",
  failed: "Fallida",
  sent: "Enviada",
  skipped: "Omitida",
};

function when(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString("es-PE", { dateStyle: "short", timeStyle: "short" });
}

function Count({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-lg border border-bd-border bg-background px-3 py-2">
      <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">{label}</p>
      <p className="mt-1 text-lg font-semibold text-foreground">{value}</p>
    </div>
  );
}

export function FiscalCopyPanel({ companyId }: { companyId: number | null }) {
  const [data, setData] = useState<FiscalCopyOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await fetchFiscalCopies(companyId));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo cargar el estado de las copias.");
    }
  }, [companyId]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const overview = await fetchFiscalCopies(companyId);
        if (!cancelled) {
          setData(overview);
          setError(null);
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "No se pudo cargar el estado de las copias.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [companyId]);

  async function resend(row: FiscalCopyRow) {
    if (!window.confirm(`¿Reenviar la copia de ${row.target_label} al correo de copia configurado?`)) return;
    setBusy(row.id);
    setMessage(null);
    try {
      const answer = await resendFiscalCopy(companyId, row.resend_url);
      setMessage(answer);
      await load();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "No se pudo reenviar la copia.");
    } finally {
      setBusy(null);
    }
  }

  if (error) return <p role="alert" className="text-xs text-danger">{error}</p>;
  if (!data) return <p className="text-xs text-muted">Cargando…</p>;

  return (
    <div className="space-y-4">
      <p className="text-xs leading-5 text-muted">
        Cada comprobante aceptado por SUNAT en producción (y cada boleta informada en un resumen diario aceptado, y
        cada comunicación de baja aceptada) se copia una vez a este correo. El envío es «al menos una vez»: tras un
        corte, una copia puede llegar dos veces.
      </p>
      <p className="text-sm text-foreground">
        Correo de copia:{" "}
        {data.address_configured ? (
          <span className="font-mono">{data.address}</span>
        ) : (
          <span className="text-muted">sin configurar (no se envía ninguna copia)</span>
        )}
      </p>
      <div className="grid grid-cols-1 gap-2 min-[360px]:grid-cols-3">
        <Count label="Enviadas hoy" value={data.counts.sent_today} />
        <Count label="Pendientes" value={data.counts.pending} />
        <Count label="Fallidas" value={data.counts.failed} />
      </div>
      <p className="text-xs text-muted">
        Último envío:{" "}
        {data.last_sent ? `${data.last_sent.target_label} · ${when(data.last_sent.sent_at)}` : "ninguno todavía"}
      </p>

      {data.rows.length === 0 ? (
        <p className="text-xs text-muted">No hay copias pendientes ni fallidas.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] text-left text-xs">
            <thead className="text-[11px] uppercase tracking-widest text-muted">
              <tr>
                <th className="py-1.5 pr-3 font-semibold">Documento</th>
                <th className="py-1.5 pr-3 font-semibold">Estado</th>
                <th className="py-1.5 pr-3 font-semibold">Intentos</th>
                <th className="py-1.5 pr-3 font-semibold">Motivo</th>
                <th className="py-1.5 pr-3 font-semibold">Creada</th>
                {data.can_resend ? <th className="py-1.5 font-semibold"><span className="sr-only">Acción</span></th> : null}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row) => (
                <tr key={row.id} className="border-t border-bd-border">
                  <td className="py-2 pr-3 font-mono">{row.target_label}</td>
                  <td className="py-2 pr-3">{STATUS_LABEL[row.status] ?? row.status}</td>
                  <td className="py-2 pr-3">{row.attempts}</td>
                  <td className="py-2 pr-3 text-muted">{row.last_error || "—"}</td>
                  <td className="py-2 pr-3 text-muted">{when(row.created_at)}</td>
                  {data.can_resend ? (
                    <td className="py-2">
                      <button
                        type="button"
                        className={internalButtonClass}
                        disabled={busy !== null}
                        aria-label={`Reenviar ${row.target_label}`}
                        onClick={() => void resend(row)}
                      >
                        {busy === row.id ? "Reenviando…" : "Reenviar"}
                      </button>
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {message ? <p role="status" className="text-xs text-muted">{message}</p> : null}
    </div>
  );
}
