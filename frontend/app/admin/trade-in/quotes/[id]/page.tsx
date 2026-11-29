"use client";

/**
 * Parte de pago · Detalle de una cotización de recepción — TRADE-IN VALUATION PRO, fase 7
 * (docs/adr-trade-in-valuation.md §8 punto 5, §9). Una revisión exacta; revisar lleva a la nueva.
 * Abre con `sales.tradein.view`, como `GET quotes/<id>/`.
 */
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { AccessGuard } from "../../../components/AccessGuard";
import { AdminShell } from "../../../components/AdminShell";
import { PageHeader } from "../../../components/internal-ui";
import { TradeInQuoteDetail } from "../../../components/trade-in/quotes/TradeInQuoteDetail";
import { fetchTradeInQuote, type Quote } from "../../../lib/trade-in-assessment-api";

function QuoteScreen() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const quoteId = Number.parseInt(id, 10);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchTradeInQuote(quoteId)
      .then((q) => { if (!cancelled) { setError(null); setQuote(q); } })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "No se pudo cargar la cotización.");
      });
    return () => { cancelled = true; };
  }, [quoteId]);

  if (error) return <p role="alert" className="rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">{error}</p>;
  if (!quote || quote.id !== quoteId) return <p className="text-sm text-muted">Cargando…</p>;
  return (
    <div className="space-y-6">
      <PageHeader eyebrow="Parte de pago · Cotización de recepción" title={quote.number} />
      <TradeInQuoteDetail quote={quote} onChange={(next) => {
        setQuote(next);
        // A revision is a new row: its own address, so a reload or a shared link opens the same revision.
        if (next.id !== quoteId) router.push(`/admin/trade-in/quotes/${next.id}`);
      }} />
    </div>
  );
}

export default function TradeInQuoteDetailPage() {
  return (
    <AccessGuard capability="sales.tradein.view" legacyRoles={[]}>
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-4">
            <Link href="/admin/trade-in/quotes" className="text-sm text-muted underline-offset-2 hover:underline">← Cotizaciones de recepción</Link>
            <QuoteScreen />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
