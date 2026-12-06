"use client";

/**
 * TRADE-IN VALUATION PRO · fase 7 — piezas comunes de la evaluación guiada y de las cotizaciones de recepción: el
 * campo de IMEI o serie que se enmascara al salir, el aviso de error con su salida y las insignias de estado. Sin
 * textos de ninguna empresa.
 */
import { useId, useState } from "react";
import { cleanImei, cleanSerial, maskIdentifier } from "../../../lib/trade-in-identifiers";
import { ELIGIBILITY_TONE, QUOTE_STATUS_TONE, STEPS, resolveStep, type Explained, type StepId } from "../../../lib/trade-in-assessment-flow";
import type { Eligibility, QuoteStatus } from "../../../lib/trade-in-assessment-api";
import { internalButtonClass } from "../../internal-ui";
import { Badge, fieldClass, labelClass } from "../trade-in-ui";

/**
 * An IMEI or a serial, by scanner or keyboard. While focused it shows what is typed; outside the field only the last
 * four (`•••• 1234`), as the server masks it. A scanner's Enter leaves the field (and validates it) instead of
 * sending the form.
 */
export function IdentifierField({
  id, label, kind, value, onChange, problem, required = false, hint,
}: {
  id: string;
  label: string;
  kind: "imei" | "serial";
  value: string;
  onChange: (value: string) => void;
  problem: string;
  required?: boolean;
  hint?: string;
}) {
  const [focused, setFocused] = useState(false);
  const [touched, setTouched] = useState(false);
  const shown = focused || !value ? value : maskIdentifier(value);
  const showProblem = touched && !focused && problem;
  const describedBy = [hint ? `${id}-hint` : "", showProblem ? `${id}-problem` : ""].filter(Boolean).join(" ");
  return (
    <div>
      <label htmlFor={id} className={labelClass}>{label}{required ? " *" : ""}</label>
      <input
        id={id}
        value={shown}
        onChange={(event) => onChange(kind === "imei" ? cleanImei(event.target.value) : cleanSerial(event.target.value))}
        onFocus={() => setFocused(true)}
        onBlur={() => { setFocused(false); setTouched(true); }}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            event.currentTarget.blur();
          }
        }}
        inputMode={kind === "imei" ? "numeric" : "text"}
        autoComplete="off"
        autoCapitalize={kind === "serial" ? "characters" : "off"}
        spellCheck={false}
        aria-required={required ? "true" : undefined}
        aria-invalid={showProblem ? "true" : undefined}
        aria-describedby={describedBy || undefined}
        className={`${fieldClass} font-mono`}
      />
      {hint ? <p id={`${id}-hint`} className="mt-1 text-xs text-muted">{hint}</p> : null}
      {showProblem ? <p id={`${id}-problem`} role="alert" className="mt-1 text-xs text-danger">{problem}</p> : null}
    </div>
  );
}

/** The server's refusal, what to do about it and, in the guided flow, a way to the step that fixes it. */
export function ExplainedNotice({ explained, onGoTo }: { explained: Explained | null; onGoTo?: (step: StepId) => void }) {
  if (!explained) return null;
  const step = explained.step ? STEPS.find((s) => s.id === resolveStep(explained.step as StepId)) : null;
  return (
    <div role="alert" className="space-y-2 rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">
      <p>{explained.message}</p>
      {explained.hint ? <p className="text-foreground">{explained.hint}</p> : null}
      {step && onGoTo ? (
        <button type="button" className={internalButtonClass} onClick={() => onGoTo(step.id)}>
          Ir a «{step.label}»
        </button>
      ) : null}
    </div>
  );
}

export function EligibilityBadge({ eligibility, label }: { eligibility: Eligibility | ""; label: string }) {
  if (!eligibility) return null;
  return <Badge tone={ELIGIBILITY_TONE[eligibility] ?? "neutral"}>{label}</Badge>;
}

export function QuoteStatusBadge({ status, label }: { status: QuoteStatus; label: string }) {
  return <Badge tone={QUOTE_STATUS_TONE[status] ?? "neutral"}>{label}</Badge>;
}

/** A labelled value in a definition list, money or text. */
export function Fact({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-semibold text-muted">{term}</dt>
      <dd className="mt-0.5 break-words text-sm text-foreground">{children}</dd>
    </div>
  );
}

export function useFieldId(prefix: string): (name: string) => string {
  const base = useId();
  return (name: string) => `${prefix}-${base}-${name}`;
}
