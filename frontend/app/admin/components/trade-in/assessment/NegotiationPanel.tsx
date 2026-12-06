"use client";

/**
 * TRADE-IN V2 · E1 — the negotiation, as the server froze it: what the customer asks, the calculated value, the
 * tariff's maximum for this configuration and the final offer. The asking price is INTERNAL (only whoever values sees
 * it; never printed) and never raises anything: the maximum still caps the final offer. Nothing is computed here.
 */
import { useId, useState } from "react";
import { errorMessage, formatMoney } from "../../../lib/trade-in-api";
import { updateAssessment, type Assessment, type Negotiation } from "../../../lib/trade-in-assessment-api";
import { internalButtonClass } from "../../internal-ui";
import { fieldClass, labelClass } from "../trade-in-ui";
import { Fact } from "./assessment-ui";

export function NegotiationFacts({ negotiation, currency = "PEN" }: { negotiation: Negotiation; currency?: string }) {
  const money = (value: string | null | undefined) => formatMoney(value ?? null, currency);
  return (
    <dl className="grid gap-3 sm:grid-cols-4" aria-label="Negociación">
      <Fact term="Pide el cliente">{money(negotiation.customer_asking)}</Fact>
      <Fact term="Valor calculado">{money(negotiation.computed)}</Fact>
      <Fact term="Máximo autorizado">{money(negotiation.maximum)}</Fact>
      <Fact term="Oferta final">{money(negotiation.offered)}</Fact>
    </dl>
  );
}

export function NegotiationPanel({ assessment, onAssessment }: {
  assessment: Assessment;
  onAssessment: (assessment: Assessment) => void;
}) {
  const id = useId();
  const [asking, setAsking] = useState(assessment.customer_asking_price ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!assessment.negotiation && assessment.customer_asking_price === undefined) return null;
  const currency = assessment.calculation?.tariff?.currency ?? "PEN";
  const negotiation: Negotiation = assessment.negotiation ?? {
    customer_asking: assessment.customer_asking_price ?? null, computed: null, maximum: null, offered: null };

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onAssessment(await updateAssessment(assessment.id, { customer_asking_price: asking.trim() }));
    } catch (err) {
      setError(errorMessage(err, "No se pudo guardar lo que pide el cliente."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby={`${id}-title`} className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <h3 id={`${id}-title`} className="text-xs font-semibold uppercase tracking-widest text-muted">Negociación (interna)</h3>
      <NegotiationFacts negotiation={negotiation} currency={currency} />
      {assessment.actions.edit ? (
        <form onSubmit={save} noValidate className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="min-w-0 flex-1">
            <label htmlFor={`${id}-asking`} className={labelClass}>Lo que pide el cliente</label>
            <input id={`${id}-asking`} inputMode="decimal" value={asking} onChange={(e) => setAsking(e.target.value)}
              aria-describedby={`${id}-hint`} className={fieldClass} />
          </div>
          <button type="submit" disabled={busy} className={internalButtonClass}>Guardar lo que pide</button>
        </form>
      ) : null}
      <p id={`${id}-hint`} className="text-[11px] text-muted">
        Sólo para la tienda: no se imprime. Nunca sube el máximo autorizado; cambiarlo vuelve a pedir el cálculo.
      </p>
      {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
    </section>
  );
}
