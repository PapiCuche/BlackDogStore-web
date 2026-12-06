"use client";

/**
 * TRADE-IN V2 · PR C — paso 9 · Valorización (docs/adr-trade-in-v2-cotizador.md §4, §6).
 *
 * While the assessment is a draft: what is still open (each question with the step that asks it) and «Guardar y
 * calcular», which saves the answers and asks the server to calculate and FREEZE the valuation. Once calculated: the
 * frozen summary (base, deductions applied and not counted twice, offered value, manual adjustment with its reason).
 * Every amount is the server's.
 */
import { STEPS, stepOfQuestion, type Explained, type StepId } from "../../../lib/trade-in-assessment-flow";
import type { Assessment, Question } from "../../../lib/trade-in-assessment-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { ExplainedNotice } from "./assessment-ui";
import { NegotiationPanel } from "./NegotiationPanel";
import { SummaryStep } from "./SummaryStep";

const FROZEN = new Set(["calculated", "approved", "quoted"]);

export function ValuationStep({ assessment, questions, answers, dirty, busy, explained, blockerLabels, onCalculate,
  onCalculated, onContinue, onGoTo }: {
  assessment: Assessment;
  questions: Question[];
  answers: Record<string, string>;
  /** Answers changed here and not saved yet. */
  dirty: boolean;
  busy: boolean;
  explained: Explained | null;
  blockerLabels: Record<string, string>;
  onCalculate: () => void;
  onCalculated: (assessment: Assessment) => void;
  onContinue: () => void;
  onGoTo: (step: StepId) => void;
}) {
  if (FROZEN.has(assessment.status) && !dirty) {
    return (
      <div className="space-y-5">
        <NegotiationPanel key={`${assessment.id}-${assessment.customer_asking_price ?? ""}`} assessment={assessment} onAssessment={onCalculated} />
        <SummaryStep assessment={assessment} blockerLabels={blockerLabels} onCalculated={onCalculated}
          onContinue={onContinue} onGoTo={onGoTo} />
      </div>
    );
  }
  const open = questions.filter((question) => (answers[question.code] ?? "").trim() === "");
  const editable = assessment.actions.calculate;
  return (
    <div className="space-y-4">
      <NegotiationPanel key={`${assessment.id}-${assessment.customer_asking_price ?? ""}`} assessment={assessment} onAssessment={onCalculated} />
      {open.length ? (
        <div className="space-y-2">
          <p className="text-sm text-foreground">{`Faltan ${open.length} de ${questions.length} preguntas por responder.`}</p>
          <ul className="space-y-1 text-sm">
            {open.map((question) => {
              const step = stepOfQuestion(question);
              return (
                <li key={question.code} className="flex flex-wrap items-center gap-2">
                  <span>{question.label}</span>
                  <button type="button" className={internalButtonClass} onClick={() => onGoTo(step)}>
                    {`Ir a «${STEPS.find((s) => s.id === step)?.label ?? ""}»`}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : (
        <p className="text-sm text-foreground">Todas las preguntas tienen respuesta.</p>
      )}
      <ExplainedNotice explained={explained} onGoTo={onGoTo} />
      {editable ? (
        <button type="button" className={internalPrimaryButtonClass} disabled={busy || open.length > 0} onClick={onCalculate}>
          Guardar y calcular
        </button>
      ) : <p className="text-sm text-muted">Esta evaluación ya no se modifica.</p>}
    </div>
  );
}
