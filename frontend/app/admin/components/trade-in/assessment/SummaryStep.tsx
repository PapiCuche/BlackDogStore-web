"use client";

/**
 * Paso 4 · Resumen del cálculo (docs/adr-trade-in-valuation.md §6, §8 punto 4.4).
 *
 * Lo que el servidor congeló: valor base, deducciones aplicadas y las que no se cuentan dos veces (y por qué), topes
 * de grupo, valor calculado, ajuste manual con motivo (hacia arriba pide aprobación y nunca pasa del máximo del
 * tarifario) y la elegibilidad con su explicación. Si es parte de pago: el precio del equipo que compra y la
 * diferencia, que NO es un descuento. NO APTO PARA RECEPCIÓN no muestra importes.
 */
import { useEffect, useState } from "react";
import { formatMoney } from "../../../lib/trade-in-api";
import {
  differenceText,
  eligibilityExplanation,
  explainError,
  percentText,
  summaryOf,
  versionsText,
  type Explained,
  type StepId,
} from "../../../lib/trade-in-assessment-flow";
import { calculateAssessment, fetchQuestions, type Assessment, type Question } from "../../../lib/trade-in-assessment-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { fieldClass, labelClass } from "../trade-in-ui";
import { EligibilityBadge, ExplainedNotice, Fact } from "./assessment-ui";

export function CalculationSummary({ assessment, questions, blockerLabels }: {
  assessment: Pick<Assessment, "eligibility" | "eligibility_label" | "calculation" | "computed_value" | "offered_value"
    | "adjustment_reason" | "purpose" | "target_price" | "difference"> & Partial<Pick<Assessment, "blocking">>;
  questions: Question[];
  blockerLabels?: Record<string, string>;
}) {
  const calculation = assessment.calculation;
  if (!calculation) return null;
  const currency = calculation.tariff?.currency ?? "PEN";
  const money = (value: string | null | undefined) => formatMoney(value ?? null, currency);
  const notEligible = assessment.eligibility === "not_eligible";
  const summary = summaryOf(calculation, questions);
  const provisional = assessment.eligibility === "pending_verification";
  return (
    <div className="space-y-5">
      <div className="space-y-2">
        <EligibilityBadge eligibility={assessment.eligibility} label={assessment.eligibility_label} />
        <p className="text-sm text-foreground">{eligibilityExplanation(assessment, blockerLabels)}</p>
        {notEligible && assessment.blocking?.length ? (
          <ul aria-label="Qué se puede hacer" className="space-y-1 text-sm text-foreground">
            {assessment.blocking.map((reason) => (
              <li key={`${reason.source}-${reason.code}`}><span className="font-semibold">{reason.label}</span>{reason.action ? ` — ${reason.action}` : ""}</li>
            ))}
          </ul>
        ) : null}
        {versionsText(calculation) ? <p className="text-xs text-muted">{`Calculado con ${versionsText(calculation)}.`}</p> : null}
      </div>
      {notEligible ? null : (
        <>
          <dl className="grid gap-4 sm:grid-cols-3">
            <Fact term="Valor base de recepción">{money(calculation.totals.base)}</Fact>
            <Fact term="Deducciones">{money(calculation.totals.deductions)}</Fact>
            <Fact term={provisional ? "Valor calculado (provisional)" : "Valor calculado"}>{money(assessment.computed_value)}</Fact>
          </dl>
          <section aria-label="Deducciones aplicadas" className="space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-widest text-muted">Deducciones aplicadas</h3>
            {summary.applied.length ? (
              <ul className="divide-y divide-bd-border rounded-lg border border-bd-border">
                {summary.applied.map((line) => (
                  <li key={line.factor} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
                    <span>{`${line.label}: ${line.outcome}`}{line.group ? <span className="text-xs text-muted">{` · ${line.group}`}</span> : null}</span>
                    <span className="font-mono">{`− ${money(line.amount)}${percentText(line.percent)}${line.cap ? ` · tope de la regla` : ""}`}</span>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted">Ninguna.</p>}
          </section>
          {summary.suppressed.length ? (
            <section aria-label="No se cuentan" className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-widest text-muted">No se cuentan</h3>
              <ul className="divide-y divide-bd-border rounded-lg border border-bd-border">
                {summary.suppressed.map((line) => (
                  <li key={line.factor} className="space-y-0.5 px-3 py-2 text-sm">
                    <p className="flex flex-wrap justify-between gap-2"><span>{`${line.label}: ${line.outcome}`}</span>
                      <span className="font-mono text-muted line-through">{`${money(line.amount)}${percentText(line.percent)}`}</span></p>
                    <p className="text-xs text-muted">{line.reason}</p>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          {summary.caps.length ? (
            <ul className="space-y-1 text-sm" aria-label="Topes de grupo">
              {summary.caps.map((cap) => (
                <li key={cap.group}>{`Tope del grupo «${cap.group}»: cuenta ${money(cap.counted)} de ${money(cap.sum)}.`}</li>
              ))}
            </ul>
          ) : null}
          {summary.statusRules.length ? (
            <ul className="space-y-1 text-sm" aria-label="Reglas de estado">
              {summary.statusRules.map((rule, at) => (
                <li key={`${rule.label}-${at}`}>{`${rule.effect}: «${rule.label}»${rule.outcome ? ` (${rule.outcome})` : ""}.`}</li>
              ))}
            </ul>
          ) : null}
          <dl className="grid gap-4 sm:grid-cols-3">
            <Fact term="Valor ofrecido">{money(assessment.offered_value)}</Fact>
            {calculation.totals.rounding_step ? (
              <Fact term="Redondeo de la empresa">{`Hacia abajo, múltiplo de ${money(calculation.totals.rounding_step)}`}</Fact>
            ) : null}
            <Fact term="Máximo autorizado del tarifario">{money(calculation.totals.maximum)}</Fact>
            {assessment.adjustment_reason ? <Fact term="Motivo del ajuste">{assessment.adjustment_reason}</Fact> : null}
          </dl>
          {assessment.purpose === "trade_towards" ? (
            <div className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
              <dl className="grid gap-4 sm:grid-cols-2">
                <Fact term="Precio del equipo que compra (hoy, en caja)">
                  {assessment.target_price === null ? "Lo ve sólo quien elabora cotizaciones de venta." : money(assessment.target_price)}
                </Fact>
                <Fact term="Diferencia">
                  {differenceText(assessment.target_price, assessment.difference, assessment.offered_value, currency) || "—"}
                </Fact>
              </dl>
              <p className="text-xs text-muted">
                Es informativa: no es un descuento, no cambia el IGV y no crea crédito ni saldo.
              </p>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

export function SummaryStep({ assessment, blockerLabels, onCalculated, onContinue, onGoTo }: {
  assessment: Assessment;
  blockerLabels: Record<string, string>;
  onCalculated: (assessment: Assessment) => void;
  onContinue: () => void;
  onGoTo: (step: StepId) => void;
}) {
  const [questions, setQuestions] = useState<Question[]>([]);
  const [offered, setOffered] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [explained, setExplained] = useState<Explained | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchQuestions(assessment.id).then((data) => { if (!cancelled) setQuestions(data.results); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [assessment.id]);

  async function adjust(event: React.FormEvent) {
    event.preventDefault();
    setExplained(null);
    if (offered.trim() && !reason.trim()) {
      setExplained({ code: "reason_required", message: "Indica por qué se ajusta el valor calculado." });
      return;
    }
    setBusy(true);
    try {
      onCalculated(await calculateAssessment(assessment.id, { offered_value: offered, adjustment_reason: reason }));
      setOffered("");
      setReason("");
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(false);
    }
  }

  const canAdjust = assessment.actions.calculate && assessment.eligibility !== "not_eligible";
  return (
    <div className="space-y-6">
      <CalculationSummary assessment={assessment} questions={questions} blockerLabels={blockerLabels} />
      {canAdjust ? (
        <form onSubmit={adjust} className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
          <p className="text-sm font-semibold text-foreground">Ajuste manual del valor ofrecido</p>
          <p className="text-xs text-muted">
            Hacia abajo, con motivo. Hacia arriba, con motivo y sólo hasta el máximo autorizado: entonces la valorización requiere aprobación de otra persona.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="tradein-offered" className={labelClass}>Valor ofrecido</label>
              <input id="tradein-offered" type="number" inputMode="decimal" min={0} step="0.01" value={offered}
                onChange={(event) => setOffered(event.target.value)} className={fieldClass} />
            </div>
            <div>
              <label htmlFor="tradein-reason" className={labelClass}>Motivo del ajuste</label>
              <input id="tradein-reason" value={reason} onChange={(event) => setReason(event.target.value)} maxLength={300} className={fieldClass} />
            </div>
          </div>
          <button type="submit" disabled={busy} className={internalButtonClass}>
            {offered.trim() ? "Recalcular con el ajuste" : "Recalcular sin ajuste"}
          </button>
        </form>
      ) : null}
      <ExplainedNotice explained={explained} onGoTo={onGoTo} />
      {assessment.eligibility !== "not_eligible" ? (
        <button type="button" className={internalPrimaryButtonClass} onClick={onContinue}>Continuar a la revisión</button>
      ) : null}
    </div>
  );
}
