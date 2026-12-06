"use client";

/**
 * TRADE-IN V2 · PR C — one question step of the guided assessment (Estado exterior, Pantalla y batería, Pruebas
 * funcionales, Accesorios: docs/adr-trade-in-v2-cotizador.md §6).
 *
 * The questions are the company's (the rules in force), placed in this step by their group's closed KIND
 * (`stepOfQuestion`). Each test result, option or yes/no is a chip of the SAME component the till's «Vender equipo por
 * modelo» draws (`ConfiguratorStep`): one tap per frequent defect, a radio group to the keyboard and screen reader. A
 * percentage is a number. Nothing here computes a value: the wizard asks the server for the preview.
 */
import { useId } from "react";
import { ConfiguratorStep } from "../../DeviceConfigurator";
import type { ConfiguratorAttribute } from "../../../lib/device-configurator";
import { OUTCOME_LABELS } from "../../../lib/trade-in-api";
import { groupQuestions } from "../../../lib/trade-in-assessment-flow";
import type { Question } from "../../../lib/trade-in-assessment-api";
import { fieldClass, labelClass } from "../trade-in-ui";

const CHECK_OUTCOMES = ["works", "detail", "not_working", "replaced", "not_verified", "not_applicable"];

/** The answers a question accepts, as the server reads them, with their words. */
export function answerOptions(question: Question): { value: string; label: string }[] {
  if (question.input === "check") return CHECK_OUTCOMES.map((outcome) => ({ value: outcome, label: OUTCOME_LABELS[outcome] }));
  if (question.input === "boolean") return [{ value: "true", label: "Sí" }, { value: "false", label: "No" }];
  if (question.input === "choice") return question.options.map((option) => ({ value: option, label: option }));
  return [];
}

function ChipQuestion({ question, index, value, onChange, disabled }: {
  question: Question;
  index: number;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  const options = answerOptions(question);
  // The till's chips read numeric option ids: the position of each answer stands for it.
  const attribute: ConfiguratorAttribute = {
    id: index + 1, name: question.label, role: "", kind: "", varies: true,
    options: options.map((option, at) => ({ id: at + 1, label: option.label, swatch_hex: "" })),
  };
  const chosen = options.findIndex((option) => option.value === value) + 1;
  return (
    <ConfiguratorStep attribute={attribute} name={`tradein-answer-${question.code}`} disabled={disabled}
      isChecked={(id) => id === chosen} stateOf={() => ({ possible: true })}
      onToggle={(id) => onChange(options[id - 1].value)} />
  );
}

function PercentQuestion({ question, value, onChange, disabled, problem }: {
  question: Question;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  problem: string;
}) {
  const id = useId();
  // E1: a number question (battery cycles…) says its unit and its maximum; a percentage, 0 to 100.
  const number = question.input === "number";
  const unit = number ? question.unit || "" : "%";
  const max = number ? (question.number_max ? Number(question.number_max) : undefined) : 100;
  return (
    <div>
      <label htmlFor={id} className={labelClass}>{unit ? `${question.label} (${unit})` : question.label}</label>
      <input id={id} type="number" inputMode="decimal" min={0} max={max} step={number ? "1" : "0.01"} value={value} disabled={disabled}
        onChange={(event) => onChange(event.target.value)} aria-invalid={problem ? "true" : undefined}
        aria-describedby={problem ? `${id}-problem` : undefined} className={`${fieldClass} max-w-40`} />
      {problem ? <p id={`${id}-problem`} className="mt-1 text-xs text-danger">{problem}</p> : null}
    </div>
  );
}

export function QuestionStep({ questions, answers, onAnswer, editable, missing, problems }: {
  questions: Question[];
  answers: Record<string, string>;
  onAnswer: (code: string, value: string) => void;
  editable: boolean;
  /** Codes to mark «sin responder» (after a calculation was asked with them open). */
  missing: Set<string>;
  /** The server's word on an answer it refused, by question code. */
  problems: Record<string, string>;
}) {
  if (!questions.length) {
    return <p className="text-sm text-muted">La empresa no pregunta nada en este paso para este equipo.</p>;
  }
  return (
    <div className="space-y-5">
      {groupQuestions(questions).map((group) => (
        <section key={group.group} aria-label={group.group} className="space-y-4 rounded-lg border border-bd-border bg-background p-4">
          <h3 className="text-xs font-semibold uppercase tracking-widest text-muted">{group.group}</h3>
          {group.questions.map((question) => {
            const value = answers[question.code] ?? "";
            const problem = problems[question.code] ?? (missing.has(question.code) ? "Sin responder." : "");
            return (
              <div key={question.code} className="space-y-1" data-question={question.code}>
                {question.input === "percent" || question.input === "number" ? (
                  <PercentQuestion question={question} value={value} disabled={!editable} problem={problem}
                    onChange={(next) => onAnswer(question.code, next)} />
                ) : (
                  <>
                    <ChipQuestion question={question} index={questions.indexOf(question)} value={value} disabled={!editable}
                      onChange={(next) => onAnswer(question.code, next)} />
                    {problem ? <p className="text-xs text-danger">{problem}</p> : null}
                  </>
                )}
                {question.requires_photo ? (
                  <p className="text-xs text-muted">La empresa pide una foto de estado: se tomará en «Fotografías» cuando esté disponible.</p>
                ) : null}
              </div>
            );
          })}
        </section>
      ))}
    </div>
  );
}
