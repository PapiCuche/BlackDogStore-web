"use client";

/**
 * TRADE-IN V2 · PR C — the live value of the device while it is inspected (docs/adr-trade-in-v2-cotizador.md §6).
 *
 * Exactly what the server's preview said (`POST assessments/<id>/preview/`): nothing is computed here. «Provisional»
 * while a question, the customer or a saved answer is missing. The full breakdown travels with the value: the base,
 * each deduction with its amount and its share of the base, what is not counted twice, the group caps, the rounding
 * and the tariff and rule versions. NO APTO PARA RECEPCIÓN shows each cause and what can be done about it, and never
 * an amount: a block is not a discount and has no value, not even zero.
 */
import { formatMoney } from "../../../lib/trade-in-api";
import { percentText, summaryOf, versionsText } from "../../../lib/trade-in-assessment-flow";
import type { AssessmentPreview, Question } from "../../../lib/trade-in-assessment-api";
import { Badge } from "../trade-in-ui";
import { EligibilityBadge } from "./assessment-ui";

export function ImpactPanel({ preview, busy, error, questions = [] }: {
  preview: AssessmentPreview | null;
  busy: boolean;
  error: string | null;
  /** To name each line by its question; without them the server's codes are shown. */
  questions?: Question[];
}) {
  return (
    <aside aria-label="Valor del equipo" aria-busy={busy ? "true" : undefined}
      className="space-y-3 rounded-xl border border-bd-border bg-surface p-4">
      <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">Valor del equipo</p>
      {error ? <p role="status" className="text-xs text-danger">{error}</p> : null}
      {!preview ? <p className="text-sm text-muted">{busy ? "Calculando…" : "Responde para ver el valor."}</p> : (
        <ImpactBody preview={preview} questions={questions} />
      )}
    </aside>
  );
}

function ImpactBody({ preview, questions }: { preview: AssessmentPreview; questions: Question[] }) {
  const currency = preview.calculation?.tariff?.currency ?? "PEN";
  const versions = versionsText(preview.calculation);
  if (preview.eligibility === "not_eligible") {
    return (
      <div className="space-y-2" data-testid="impact-not-eligible">
        <Badge tone="danger">NO APTO PARA RECEPCIÓN</Badge>
        <p className="text-sm text-foreground">Sin valor: un bloqueo no se compensa con un precio menor.</p>
        {preview.blocking.length ? (
          <ul className="space-y-1 text-sm text-foreground" aria-label="Motivos">
            {preview.blocking.map((reason) => (
              <li key={`${reason.source}-${reason.code}`}>
                <span className="font-semibold">{reason.label}</span>
                {reason.action ? <span className="block text-xs text-muted">{reason.action}</span> : null}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    );
  }
  const totals = preview.calculation?.totals;
  const summary = preview.calculation ? summaryOf(preview.calculation, questions) : null;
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
        <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-2 gap-y-1 text-xs" aria-label="Desglose">
          <dt className="text-muted">Valor base</dt><dd className="text-right font-mono">{formatMoney(totals.base, currency)}</dd>
          {(summary?.applied ?? []).map((line) => (
            <div key={line.factor} className="contents">
              <dt className="min-w-0 break-words">{`${line.label}: ${line.outcome}`}</dt>
              <dd className="text-right font-mono">{`− ${formatMoney(line.amount, currency)}${percentText(line.percent)}${line.cap ? " · tope" : ""}`}</dd>
            </div>
          ))}
          {(summary?.suppressed ?? []).map((line) => (
            <div key={`s-${line.factor}`} className="contents text-muted">
              <dt className="min-w-0 break-words">{`${line.label} (no se cuenta dos veces)`}</dt>
              <dd className="text-right font-mono line-through">{formatMoney(line.amount, currency)}</dd>
            </div>
          ))}
          {(summary?.caps ?? []).map((cap) => (
            <div key={`c-${cap.group}`} className="contents text-muted">
              <dt className="min-w-0 break-words">{`Tope de «${cap.group}»`}</dt>
              <dd className="text-right font-mono">{`${formatMoney(cap.counted, currency)} de ${formatMoney(cap.sum, currency)}`}</dd>
            </div>
          ))}
          <dt className="text-muted">Descuentos</dt><dd className="text-right font-mono">{`− ${formatMoney(totals.deductions, currency)}`}</dd>
          <dt className="text-muted">Valor calculado</dt><dd className="text-right font-mono">{formatMoney(totals.computed_value, currency)}</dd>
          {totals.rounding_step ? (
            <>
              <dt className="text-muted">{`Redondeo (múltiplo de ${formatMoney(totals.rounding_step, currency)})`}</dt>
              <dd className="text-right font-mono">{formatMoney(totals.offered_default ?? null, currency)}</dd>
            </>
          ) : null}
        </dl>
      ) : null}
      {versions ? <p className="text-[11px] text-muted">{versions}</p> : null}
      {preview.unanswered.length ? (
        <p className="text-xs text-muted">{`Faltan ${preview.unanswered.length} ${preview.unanswered.length === 1 ? "pregunta" : "preguntas"} por responder.`}</p>
      ) : null}
      {preview.customer_missing ? <p className="text-xs text-muted">Falta identificar al cliente.</p> : null}
      {preview.photos_missing?.length ? (
        <p className="text-xs text-muted">{`Faltan ${preview.photos_missing.length} ${preview.photos_missing.length === 1 ? "foto" : "fotos"} del estado del equipo.`}</p>
      ) : null}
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
