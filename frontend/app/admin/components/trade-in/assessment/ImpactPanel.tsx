"use client";

/**
 * TRADE-IN V2 · PR C — the live value of the device while it is inspected (docs/adr-trade-in-v2-cotizador.md §6).
 *
 * Exactly what the server's preview said (`POST assessments/<id>/preview/`): nothing is computed here. «Provisional»
 * while a question, the customer or a saved answer is missing. NO APTA shows WHY (the server's reasons) and never an
 * amount: a block is not a discount and has no value, not even zero.
 */
import { formatMoney } from "../../../lib/trade-in-api";
import type { AssessmentPreview } from "../../../lib/trade-in-assessment-api";
import { Badge } from "../trade-in-ui";
import { EligibilityBadge } from "./assessment-ui";

export function ImpactPanel({ preview, busy, error }: {
  preview: AssessmentPreview | null;
  busy: boolean;
  error: string | null;
}) {
  return (
    <aside aria-label="Valor del equipo" aria-busy={busy ? "true" : undefined}
      className="space-y-3 rounded-xl border border-bd-border bg-surface p-4">
      <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">Valor del equipo</p>
      {error ? <p role="status" className="text-xs text-danger">{error}</p> : null}
      {!preview ? <p className="text-sm text-muted">{busy ? "Calculando…" : "Responde para ver el valor."}</p> : (
        <ImpactBody preview={preview} />
      )}
    </aside>
  );
}

function ImpactBody({ preview }: { preview: AssessmentPreview }) {
  const currency = preview.calculation?.tariff?.currency ?? "PEN";
  if (preview.eligibility === "not_eligible") {
    return (
      <div className="space-y-2" data-testid="impact-not-eligible">
        <Badge tone="danger">NO APTA</Badge>
        <p className="text-sm text-foreground">Sin valor: un bloqueo no se compensa con un precio menor.</p>
        {preview.blocking.length ? (
          <ul className="list-disc space-y-0.5 pl-5 text-sm text-foreground" aria-label="Motivos">
            {preview.blocking.map((reason) => <li key={`${reason.source}-${reason.code}`}>{reason.label}</li>)}
          </ul>
        ) : null}
      </div>
    );
  }
  const totals = preview.calculation?.totals;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <EligibilityBadge eligibility={preview.eligibility} label={preview.eligibility_label} />
        {preview.provisional ? <Badge tone="warning">Provisional</Badge> : null}
        {preview.unsaved_changes ? <Badge tone="muted">Sin guardar</Badge> : null}
      </div>
      <p className="font-mono text-2xl font-semibold text-foreground" data-testid="impact-value">
        {formatMoney(preview.offered_value ?? preview.computed_value, currency)}
      </p>
      {totals ? (
        <dl className="grid grid-cols-2 gap-2 text-xs">
          <dt className="text-muted">Valor base</dt><dd className="text-right font-mono">{formatMoney(totals.base, currency)}</dd>
          <dt className="text-muted">Descuentos</dt><dd className="text-right font-mono">{`− ${formatMoney(totals.deductions, currency)}`}</dd>
        </dl>
      ) : null}
      {preview.unanswered.length ? (
        <p className="text-xs text-muted">{`Faltan ${preview.unanswered.length} ${preview.unanswered.length === 1 ? "pregunta" : "preguntas"} por responder.`}</p>
      ) : null}
      {preview.customer_missing ? <p className="text-xs text-muted">Falta identificar al cliente.</p> : null}
      {preview.pending.length ? (
        <div className="space-y-1">
          <p className="text-xs font-semibold text-warning">Pendiente de verificar</p>
          <ul className="list-disc space-y-0.5 pl-5 text-xs text-foreground">
            {preview.pending.map((reason) => <li key={`${reason.source}-${reason.code}`}>{reason.label}</li>)}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
