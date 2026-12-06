"use client";

/**
 * FISCAL-ANNUL-01 · PR-3 — «Facturación › Anulaciones y ajustes SUNAT» (docs/adr-fiscal-anulaciones-ajustes.md §9.1).
 *
 * La lista de solicitudes, filtrada y buscada EN EL SERVIDOR (estado, mecanismo, fechas, y serie-número, cliente o
 * pedido), con su estado y, si se detuvo, el código de intervención. El detalle se abre aquí mismo y tiene su
 * dirección (`?id=`), que es a la que enlaza el pedido.
 *
 * «Solicitar anulación o ajuste» sólo con `sales.fiscal.annul`; quien sólo tiene `sales.fiscal.view` consulta.
 */
import { useCallback, useEffect, useId, useState } from "react";
import { formatAdminDate } from "../../../lib/admin";
import {
  ANNULMENT_STATUSES,
  INTERVENTION_LABELS,
  MECHANISM_LABELS,
  STATUS_FILTER_LABELS,
  annulmentHref,
  fetchAnnulment,
  fetchAnnulments,
  type AnnulmentFilters,
  type AnnulmentRequest,
} from "../../../lib/fiscal-annulments";
import { useLocationSearch } from "../../lib/use-location-search";
import { FilterBar, TableShell, internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../internal-ui";
import { AnnulmentDetail } from "./AnnulmentDetail";
import { AnnulmentRequestDialog } from "./AnnulmentRequestDialog";
import { AnnulmentStatusBadge } from "./AnnulmentStatusBadge";

const PATH = "/admin/sales/fiscal-adjustments";

export function AnnulmentsScreen({ canAnnul }: { canAnnul: boolean }) {
  const searchId = useId();
  const [filters, setFilters] = useState<AnnulmentFilters>({});
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<AnnulmentRequest[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<AnnulmentRequest | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [search] = useLocationSearch(PATH);

  // The load lives INSIDE the effect, with a cancel flag: an answer for older filters never paints over newer ones,
  // and nothing is painted after the screen is gone. «Cargando» is set by whoever changes the filters.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const found = await fetchAnnulments(filters);
        if (!cancelled) { setRows(found.results); setError(null); }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "No se pudieron cargar las solicitudes.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [filters]);

  const openDetail = useCallback(async (id: number) => {
    setDetailError(null);
    setNotice(null);
    try {
      setDetail(await fetchAnnulment(id));
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : "No se pudo cargar la solicitud.");
    }
  }, []);

  // The order page links here with `?id=`: that request opens on arrival.
  useEffect(() => {
    const wanted = Number(new URLSearchParams(search).get("id"));
    if (!Number.isInteger(wanted) || wanted <= 0) return;
    let cancelled = false;
    void (async () => {
      try {
        const found = await fetchAnnulment(wanted);
        if (!cancelled) setDetail(found);
      } catch (err) {
        if (!cancelled) setDetailError(err instanceof Error ? err.message : "No se pudo cargar la solicitud.");
      }
    })();
    return () => { cancelled = true; };
  }, [search]);

  function show(id: number) {
    void openDetail(id);
    try { window.history.replaceState(window.history.state, "", annulmentHref(id)); } catch { /* sin historial */ }
  }

  function close() {
    setDetail(null);
    setNotice(null);
    try { window.history.replaceState(window.history.state, "", PATH); } catch { /* sin historial */ }
  }

  function replace(updated: AnnulmentRequest) {
    setRows((current) => current && (current.some((row) => row.id === updated.id)
      ? current.map((row) => (row.id === updated.id ? updated : row))
      : [updated, ...current]));
    setDetail(updated);
  }

  function refine(change: Partial<AnnulmentFilters>) {
    setLoading(true);
    setFilters((current) => ({ ...current, ...change }));
  }

  return (
    <div className="space-y-6">
      {canAnnul ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="max-w-2xl text-sm text-muted">
            Un comprobante emitido nunca se borra: se anula o se ajusta ante SUNAT con el mecanismo que corresponde,
            que el sistema decide y muestra antes de confirmar.
          </p>
          <button type="button" onClick={() => setAsking(true)} className={internalPrimaryButtonClass}>
            Solicitar anulación o ajuste
          </button>
        </div>
      ) : null}

      <FilterBar>
        <form
          role="search"
          onSubmit={(event) => { event.preventDefault(); refine({ q: query.trim() }); }}
          className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-end"
        >
          <label htmlFor={searchId} className="block flex-1 text-xs font-semibold text-muted">
            Buscar (serie-número, cliente o n.º de pedido)
            <input id={searchId} type="search" value={query} onChange={(event) => setQuery(event.target.value)}
              placeholder="F001-60" className={`${internalInputClass} mt-1`} />
          </label>
          <button type="submit" className={internalButtonClass}>Buscar</button>
        </form>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="block text-xs font-semibold text-muted">
            Estado
            <select value={filters.status ?? ""} onChange={(event) => refine({ status: event.target.value })}
              className={`${internalInputClass} mt-1`}>
              <option value="">Todos</option>
              {ANNULMENT_STATUSES.map((status) => (
                <option key={status} value={status}>{STATUS_FILTER_LABELS[status]}</option>
              ))}
            </select>
          </label>
          <label className="block text-xs font-semibold text-muted">
            Mecanismo
            <select value={filters.mechanism ?? ""} onChange={(event) => refine({ mechanism: event.target.value })}
              className={`${internalInputClass} mt-1`}>
              <option value="">Todos</option>
              {(Object.keys(MECHANISM_LABELS) as (keyof typeof MECHANISM_LABELS)[]).map((mechanism) => (
                <option key={mechanism} value={mechanism}>{MECHANISM_LABELS[mechanism]}</option>
              ))}
            </select>
          </label>
          <label className="block text-xs font-semibold text-muted">
            Desde
            <input type="date" value={filters.date_from ?? ""} onChange={(event) => refine({ date_from: event.target.value })}
              className={`${internalInputClass} mt-1`} />
          </label>
          <label className="block text-xs font-semibold text-muted">
            Hasta
            <input type="date" value={filters.date_to ?? ""} onChange={(event) => refine({ date_to: event.target.value })}
              className={`${internalInputClass} mt-1`} />
          </label>
        </div>
      </FilterBar>

      {notice ? (
        <div role="status" className="rounded-xl border border-warning-border bg-warning-surface px-5 py-4 text-sm text-foreground">
          {notice}
        </div>
      ) : null}
      {detailError ? <p role="alert" className="text-sm text-danger">{detailError}</p> : null}
      {detail ? (
        <AnnulmentDetail key={detail.id} request={detail} canAnnul={canAnnul} onChanged={replace} onClose={close} />
      ) : null}

      {error ? (
        <div role="alert" className="rounded-xl border border-danger-border bg-danger-surface px-5 py-4 text-sm text-danger">
          {error}
        </div>
      ) : null}

      {loading && !rows ? (
        <div className="rounded-xl border border-bd-border bg-surface px-5 py-10 text-center text-sm text-muted">
          Cargando solicitudes…
        </div>
      ) : null}

      {rows ? (
        <TableShell>
          {/* The table scrolls inside its shell; the page never does. */}
          <div className="overflow-x-auto">
            <table className="w-full min-w-[860px] text-left text-sm">
              <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
                <tr>
                  <th className="px-4 py-3 font-semibold">Comprobante</th>
                  <th className="px-4 py-3 font-semibold">Cliente</th>
                  <th className="px-4 py-3 text-right font-semibold">Total</th>
                  <th className="px-4 py-3 font-semibold">Mecanismo</th>
                  <th className="px-4 py-3 font-semibold">Estado</th>
                  <th className="px-4 py-3 font-semibold">Solicitada</th>
                  <th className="px-4 py-3 font-semibold"><span className="sr-only">Acciones</span></th>
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-muted">No hay solicitudes con estos filtros.</td>
                  </tr>
                ) : rows.map((row) => (
                  <tr key={row.id} data-testid={`annulment-row-${row.id}`} className="border-b border-bd-border align-top last:border-0">
                    <td className="px-4 py-3">
                      <span className="font-mono text-foreground">{row.identifier}</span>
                      {row.environment !== "production" ? (
                        <span className="ml-2 rounded-full border border-bd-border px-1.5 py-0.5 text-[10px] font-semibold text-muted">PRUEBA</span>
                      ) : null}
                    </td>
                    <td className="max-w-[14rem] px-4 py-3 text-foreground/85">
                      <span className="line-clamp-2 break-words">{row.document?.customer_legal_name || "—"}</span>
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums text-foreground">
                      {row.document ? `${row.document.currency} ${row.document.total}` : "—"}
                    </td>
                    <td className="px-4 py-3 text-foreground/85">{row.mechanism_label || MECHANISM_LABELS[row.mechanism]}</td>
                    <td className="px-4 py-3">
                      <div className="flex flex-col items-start gap-1">
                        <AnnulmentStatusBadge request={row} />
                        {row.intervention_code ? (
                          <code title={INTERVENTION_LABELS[row.intervention_code] ?? undefined}
                            className="rounded border border-warning-border bg-warning-surface px-1.5 py-0.5 font-mono text-[11px] text-foreground">
                            {row.intervention_code}
                          </code>
                        ) : null}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-foreground/85">
                      {row.created_at ? formatAdminDate(row.created_at) : "—"}
                      {row.requested_by ? <span className="block text-xs text-muted">{row.requested_by}</span> : null}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button type="button" onClick={() => show(row.id)} className={internalButtonClass}
                        aria-label={`Ver la solicitud de ${row.identifier}`}>
                        Ver
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </TableShell>
      ) : null}

      {asking ? (
        <AnnulmentRequestDialog
          onClose={() => setAsking(false)}
          onCreated={(created) => {
            setAsking(false);
            replace(created);
            setNotice(created.detail ?? null);
            try { window.history.replaceState(window.history.state, "", annulmentHref(created.id)); } catch { /* sin historial */ }
          }}
        />
      ) : null}
    </div>
  );
}
