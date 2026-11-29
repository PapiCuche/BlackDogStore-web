"use client";

/**
 * Paso 3 · Checklist técnico (docs/adr-trade-in-valuation.md §5.2, §6.4, §8 punto 4.3).
 *
 * Las preguntas activas de las reglas en vigor que aplican a este equipo, agrupadas como las agrupó la empresa. Una
 * prueba tiene seis resultados (cerrados); un porcentaje va de 0 a 100; una opción sale de la lista de la empresa.
 * Todas se responden: una sin responder no es «sin deducción» y el servidor no calcula. Al guardar se calcula.
 * Sin fotos todavía: el servidor aún no las recibe en esta fase (las de identificadores esperan D6).
 */
import { useEffect, useId, useState } from "react";
import { OUTCOME_LABELS } from "../../../lib/trade-in-api";
import { explainError, groupQuestions, missingAnswers, type Explained, type StepId } from "../../../lib/trade-in-assessment-flow";
import {
  calculateAssessment,
  fetchQuestions,
  saveAnswers,
  type Assessment,
  type Question,
} from "../../../lib/trade-in-assessment-api";
import { internalPrimaryButtonClass } from "../../internal-ui";
import { fieldClass, labelClass } from "../trade-in-ui";
import { ExplainedNotice } from "./assessment-ui";

const CHECK_OUTCOMES = ["works", "detail", "not_working", "replaced", "not_verified", "not_applicable"];

function QuestionField({ question, value, onChange, disabled, missing }: {
  question: Question;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  missing: boolean;
}) {
  const id = useId();
  const options: { value: string; label: string }[] =
    question.input === "check" ? CHECK_OUTCOMES.map((outcome) => ({ value: outcome, label: OUTCOME_LABELS[outcome] }))
      : question.input === "boolean" ? [{ value: "true", label: "Sí" }, { value: "false", label: "No" }]
        : question.input === "choice" ? question.options.map((option) => ({ value: option, label: option }))
          : [];
  const missingText = missing ? <p id={`${id}-missing`} className="mt-1 text-xs text-danger">Sin responder.</p> : null;
  if (question.input === "percent") {
    return (
      <div>
        <label htmlFor={`${id}-percent`} className={labelClass}>{question.label} (%)</label>
        <input id={`${id}-percent`} type="number" inputMode="decimal" min={0} max={100} step="0.01" value={value}
          onChange={(event) => onChange(event.target.value)} disabled={disabled}
          aria-invalid={missing ? "true" : undefined} aria-describedby={missing ? `${id}-missing` : undefined}
          className={fieldClass} />
        {missingText}
      </div>
    );
  }
  return (
    <div>
      <p id={`${id}-label`} className="text-sm font-semibold text-foreground">{question.label}</p>
      <div role="radiogroup" aria-labelledby={`${id}-label`} aria-invalid={missing ? "true" : undefined}
        aria-describedby={missing ? `${id}-missing` : undefined} className="mt-2 flex flex-wrap gap-2">
        {options.map((option) => (
          <label key={option.value}
            className={`inline-flex min-h-11 cursor-pointer items-center rounded-lg border px-3 py-2 text-sm has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-foreground/30 has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-50 ${
              value === option.value ? "border-foreground bg-foreground/[0.06] font-semibold" : "border-bd-border bg-surface"}`}>
            <input type="radio" className="sr-only" name={`${id}-answer`} value={option.value} checked={value === option.value}
              disabled={disabled} onChange={() => onChange(option.value)} />
            {option.label}
          </label>
        ))}
      </div>
      {missingText}
    </div>
  );
}

export function ChecklistStep({ assessment, onAssessment, onCalculated, onGoTo }: {
  assessment: Assessment;
  onAssessment: (assessment: Assessment) => void;
  onCalculated: (assessment: Assessment) => void;
  onGoTo: (step: StepId) => void;
}) {
  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>(assessment.answers ?? {});
  const [explained, setExplained] = useState<Explained | null>(null);
  const [showMissing, setShowMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const editable = assessment.actions.edit;

  useEffect(() => {
    let cancelled = false;
    fetchQuestions(assessment.id)
      .then((data) => { if (!cancelled) setQuestions(data.results); })
      .catch((err: unknown) => { if (!cancelled) setExplained(explainError(err)); });
    return () => { cancelled = true; };
  }, [assessment.id]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!questions) return;
    const missing = missingAnswers(questions, answers);
    setShowMissing(true);
    if (missing.length) {
      setExplained({ code: "unanswered", message: `Faltan ${missing.length} de ${questions.length} preguntas por responder.`,
        hint: "Una pregunta sin responder no es «sin deducción»: respóndelas todas para calcular." });
      return;
    }
    setBusy(true);
    setExplained(null);
    try {
      // Rules that ask nothing of this device: there is nothing to save (the server refuses an empty set).
      if (questions.length) {
        const wanted = Object.fromEntries(questions.map((q) => [q.code, answers[q.code].trim()]));
        onAssessment(await saveAnswers(assessment.id, wanted));
      }
      onCalculated(await calculateAssessment(assessment.id));
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(false);
    }
  }

  if (!questions) {
    return explained ? <ExplainedNotice explained={explained} onGoTo={onGoTo} /> : <p className="text-sm text-muted">Cargando preguntas…</p>;
  }
  const missing = new Set(showMissing ? missingAnswers(questions, answers).map((q) => q.code) : []);
  return (
    <form onSubmit={submit} noValidate className="space-y-6">
      {questions.length === 0 ? <p className="text-sm text-muted">Las reglas en vigor no hacen preguntas para este equipo.</p> : null}
      {groupQuestions(questions).map((group) => (
        <section key={group.group} aria-label={group.group} className="space-y-4 rounded-lg border border-bd-border bg-background p-4">
          <h3 className="text-xs font-semibold uppercase tracking-widest text-muted">{group.group}</h3>
          {group.questions.map((question) => (
            <div key={question.code} className="space-y-1">
              <QuestionField question={question} value={answers[question.code] ?? ""} disabled={!editable}
                missing={missing.has(question.code)}
                onChange={(value) => setAnswers((current) => ({ ...current, [question.code]: value }))} />
              {question.requires_photo ? (
                <p className="text-xs text-muted">La empresa pide una foto de estado: por ahora no se sube desde aquí.</p>
              ) : null}
            </div>
          ))}
        </section>
      ))}
      <ExplainedNotice explained={explained} onGoTo={onGoTo} />
      {editable ? (
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Guardar y calcular</button>
      ) : <p className="text-sm text-muted">Esta evaluación ya no se modifica.</p>}
    </form>
  );
}
