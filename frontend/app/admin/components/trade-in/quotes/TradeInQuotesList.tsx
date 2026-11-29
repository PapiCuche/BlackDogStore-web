"use client";

/**
 * TRADE-IN VALUATION PRO · fase 7 — la lista de cotizaciones de recepción (docs/adr-trade-in-valuation.md §8 punto 5).
 *
 * Por estado, como lo lee el servidor: «Vencida» es derivada (una emitida pasada su instante es vencida aunque el
 * cron aún no la estampe). La tabla ancha se desplaza en su propio contenedor, nunca la página. Sin importes internos ni identificadores
 * completos: el IMEI o la serie llegan enmascarados.
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { formatMoney } from "../../../lib/trade-in-api";
import { QUOTE_FILTERS, fetchTradeInQuotes, type QuoteRow } from "../../../lib/trade-in-assessment-api";
import { fieldClass, labelClass } from "../trade-in-ui";
import { QuoteStatusBadge } from "../assessment/assessment-ui";

export function TradeInQuotesList({ canValue }: { canValue: boolean }) {
  const [status, setStatus] = useState("current");
  const [rows, setRows] = useState<QuoteRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchTradeInQuotes(status)
      .then((data) => { if (!cancelled) { setRows(data.results); setError(null); } })
      .catch((err: unknown) => { if (!cancelled) setError(err instanceof Error ? err.message : "No se pudieron cargar."); });
    return () => { cancelled = true; };
  }, [status]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="w-full sm:w-72">
          <label htmlFor="tradein-quote-status" className={labelClass}>Estado</label>
          <select id="tradein-quote-status" value={status} onChange={(event) => { setRows(null); setStatus(event.target.value); }}
            className={fieldClass}>
            {QUOTE_FILTERS.map((filter) => <option key={filter.value} value={filter.value}>{filter.label}</option>)}
          </select>
        </div>
        {canValue ? (
          <Link href="/admin/trade-in/assessments/new"
            className="inline-flex min-h-11 items-center rounded-full bg-foreground px-5 text-sm font-semibold text-background transition hover:bg-foreground/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
            Evaluar un equipo
          </Link>
        ) : null}
      </div>
      {error ? <p role="alert" className="rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">{error}</p> : null}
      {rows === null && !error ? <p className="text-sm text-muted">Cargando…</p> : null}
      {rows && rows.length === 0 ? <p className="text-sm text-muted">No hay cotizaciones de recepción con ese estado.</p> : null}
      {rows && rows.length ? (
        <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
          <table className="w-full min-w-[640px] text-left text-sm">
            <caption className="sr-only">Cotizaciones de recepción</caption>
            <thead className="text-xs uppercase tracking-wide text-muted">
              <tr>
                <th scope="col" className="px-4 py-3">Número</th>
                <th scope="col" className="px-4 py-3">Estado</th>
                <th scope="col" className="px-4 py-3">Equipo</th>
                <th scope="col" className="px-4 py-3 text-right">Valor ofrecido</th>
                <th scope="col" className="px-4 py-3">Válida hasta</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-bd-border">
              {rows.map((row) => (
                <tr key={row.id}>
                  <td className="px-4 py-3 font-semibold">
                    <Link href={`/admin/trade-in/quotes/${row.id}`} className="underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
                      {row.number}
                    </Link>
                  </td>
                  <td className="px-4 py-3"><QuoteStatusBadge status={row.status} label={row.status_label} /></td>
                  <td className="px-4 py-3">
                    <span className="block">{row.device}</span>
                    <span className="font-mono text-xs text-muted">{row.imei || row.serial}</span>
                  </td>
                  <td className="px-4 py-3 text-right font-mono">{formatMoney(row.offered_value, row.currency)}</td>
                  <td className="px-4 py-3">{row.valid_until_display || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
