"use client";

/**
 * TRADE-IN VALUATION PRO · fase 7 — el detalle de una revisión de la cotización de recepción
 * (docs/adr-trade-in-valuation.md §5.3, §8 punto 5, §9).
 *
 * Lo que dice esta revisión EXACTA (su instantánea: nada se recalcula al leerla), sus revisiones hermanas, el enlace
 * público de una revisión emitida (el mismo que imprime su QR: sólo estado y vigencia, nunca el valor) y sus
 * acciones. Los estimados internos llegan sólo a quien el servidor se los manda.
 */
import Link from "next/link";
import { useEffect, useState } from "react";
import { formatMoney } from "../../../lib/trade-in-api";
import { differenceText } from "../../../lib/trade-in-assessment-flow";
import { QUOTE_STATUS_LABELS, fetchQuestions, type Question, type Quote } from "../../../lib/trade-in-assessment-api";
import { internalButtonClass } from "../../internal-ui";
import { EligibilityBadge, Fact, QuoteStatusBadge } from "../assessment/assessment-ui";
import { NegotiationFacts } from "../assessment/NegotiationPanel";
import { CalculationSummary } from "../assessment/SummaryStep";
import { QuoteActions } from "./QuoteActions";

const APPROVAL_TEXT: Record<string, string> = {
  approver: "Aprobada por otra persona",
  self: "Aprobación propia, con motivo",
  assessment: "Aprobada en la evaluación",
  not_needed: "No necesitaba aprobación",
};

function PublicLink({ url }: { url: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  return (
    <div className="space-y-2 rounded-lg border border-bd-border bg-background p-4">
      <p className="text-sm font-semibold text-foreground">Enlace público de esta revisión</p>
      <p className="text-xs text-muted">Es el del QR impreso: muestra sólo el estado y la vigencia, sin importes ni datos del equipo.</p>
      <a href={url} target="_blank" rel="noopener noreferrer" className="block break-all text-sm underline underline-offset-2">{url}</a>
      <button type="button" className={internalButtonClass} onClick={() => void copy()}>{copied ? "Copiado" : "Copiar enlace"}</button>
    </div>
  );
}

export function TradeInQuoteDetail({ quote, onChange }: { quote: Quote; onChange: (quote: Quote) => void }) {
  const money = (value: string | null) => formatMoney(value, quote.currency);
  const difference = differenceText(quote.target_price, quote.difference, quote.offered_value, quote.currency);
  const [questions, setQuestions] = useState<Question[]>([]);
  useEffect(() => {
    let cancelled = false;
    // Only to NAME the breakdown's lines; without them the server's codes are shown. Never recalculates anything.
    fetchQuestions(quote.assessment).then((data) => { if (!cancelled) setQuestions(data.results); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [quote.assessment]);
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2">
        <QuoteStatusBadge status={quote.status} label={quote.status_label} />
        <EligibilityBadge eligibility={quote.eligibility} label={quote.eligibility_label} />
        {quote.revision > 1 ? <span className="text-xs text-muted">{`Revisión ${quote.revision}`}</span> : null}
      </div>

      <dl className="grid gap-4 rounded-xl border border-bd-border bg-surface p-4 sm:grid-cols-2 lg:grid-cols-3">
        <Fact term="Equipo">{quote.device}</Fact>
        <Fact term="Identificador">{quote.imei || quote.serial || "—"}</Fact>
        <Fact term="Valor ofrecido">{money(quote.offered_value)}</Fact>
        <Fact term="Valor calculado">{money(quote.computed_value)}</Fact>
        {quote.adjustment_reason ? <Fact term="Motivo del ajuste">{quote.adjustment_reason}</Fact> : null}
        <Fact term="Máximo autorizado">{money(quote.max_reception_value)}</Fact>
        <Fact term="Vigencia">{quote.valid_until_display ? `Válida hasta el ${quote.valid_until_display}` : "Se fija al emitirla"}</Fact>
        {quote.approval_kind ? <Fact term="Aprobación">{`${APPROVAL_TEXT[quote.approval_kind] ?? quote.approval_kind}${quote.approved_by ? ` · ${quote.approved_by}` : ""}`}</Fact> : null}
        {quote.issued_by ? <Fact term="Emitida por">{quote.issued_by}</Fact> : null}
        {quote.decided_by ? <Fact term="Decisión registrada por">{`${quote.decided_by}${quote.decision_note ? ` · ${quote.decision_note}` : ""}`}</Fact> : null}
        {quote.decision_channel ? <Fact term="Canal de la respuesta">{quote.decision_channel_label || quote.decision_channel}</Fact> : null}
        {quote.revision_reason ? <Fact term="Motivo de la revisión">{quote.revision_reason}</Fact> : null}
        {quote.target_price !== null ? (
          <>
            <Fact term="Precio del equipo que compra">{money(quote.target_price)}</Fact>
            <Fact term="Diferencia (no es un descuento)">{difference || "—"}</Fact>
          </>
        ) : null}
      </dl>

      {quote.negotiation ? (
        <section aria-label="Negociación de esta revisión" className="space-y-2 rounded-xl border border-bd-border bg-surface p-4">
          <h2 className="text-xs font-semibold uppercase tracking-widest text-muted">Negociación (interna, no se imprime)</h2>
          <NegotiationFacts negotiation={quote.negotiation} currency={quote.currency} />
        </section>
      ) : null}

      {quote.calculation ? (
        <section aria-label="Desglose del valor" className="space-y-2 rounded-xl border border-bd-border bg-surface p-4">
          <h2 className="text-xs font-semibold uppercase tracking-widest text-muted">Desglose del valor (esta revisión)</h2>
          <CalculationSummary questions={questions} assessment={{
            eligibility: quote.eligibility, eligibility_label: quote.eligibility_label, calculation: quote.calculation,
            computed_value: quote.computed_value, offered_value: quote.offered_value,
            adjustment_reason: quote.adjustment_reason, purpose: quote.target_price !== null ? "trade_towards" : "valuation_only",
            target_price: quote.target_price, difference: quote.difference,
          }} />
        </section>
      ) : null}

      {quote.internal ? (
        <dl className="grid gap-4 rounded-xl border border-bd-border bg-surface p-4 sm:grid-cols-3" aria-label="Estimados internos">
          <Fact term="Reacondicionamiento (interno)">{money(quote.internal.refurbishment_cost)}</Fact>
          <Fact term="Reventa (interno)">{money(quote.internal.resale_value)}</Fact>
          <Fact term="Margen buscado (interno)">{money(quote.internal.target_margin)}</Fact>
        </dl>
      ) : null}

      {quote.conditions ? (
        <section aria-label="Condiciones" className="space-y-1">
          <h2 className="text-xs font-semibold uppercase tracking-widest text-muted">Condiciones de la empresa</h2>
          <p className="whitespace-pre-line text-sm">{quote.conditions}</p>
        </section>
      ) : null}

      {quote.public_url ? <PublicLink url={quote.public_url} /> : null}

      <QuoteActions quote={quote} onChange={onChange} />

      {quote.revisions.length > 1 ? (
        <section aria-labelledby="tradein-revisions" className="space-y-2">
          <h2 id="tradein-revisions" className="text-xs font-semibold uppercase tracking-widest text-muted">Revisiones</h2>
          <ul className="space-y-1 text-sm">
            {quote.revisions.map((revision) => (
              <li key={revision.id}>
                {revision.id === quote.id ? (
                  <span aria-current="page" className="font-semibold">{`Revisión ${revision.revision} (ésta) · ${QUOTE_STATUS_LABELS[revision.status] ?? revision.status}`}</span>
                ) : (
                  <Link href={`/admin/trade-in/quotes/${revision.id}`} className="inline-flex min-h-11 items-center underline underline-offset-2">
                    {`Revisión ${revision.revision} · ${QUOTE_STATUS_LABELS[revision.status] ?? revision.status}`}
                  </Link>
                )}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
