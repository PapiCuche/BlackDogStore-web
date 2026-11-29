"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — los importes y la vigencia de una versión del tarifario (§3.1). Los importes se
 * mandan como texto, tal como se escriben: el servidor los lee como Decimal y responde con el campo que no acepta.
 */
import { useId } from "react";
import type { TariffTerms } from "../../lib/trade-in-api";
import { fieldClass, labelClass } from "./trade-in-ui";

export function emptyTerms(): TariffTerms {
  return {
    base_reception_value: "", max_reception_value: "", refurbishment_cost: "", resale_value: "", target_margin: "",
    valid_from: "", valid_until: "", reason: "",
  };
}

const MONEY: { key: keyof TariffTerms; label: string; hint?: string; required?: boolean }[] = [
  { key: "base_reception_value", label: "Valor base de recepción", hint: "Lo que se paga por el equipo en buen estado, antes de las reglas.", required: true },
  { key: "max_reception_value", label: "Valor máximo autorizado", hint: "Tope de cualquier ajuste manual hacia arriba.", required: true },
  { key: "refurbishment_cost", label: "Costo de reacondicionamiento", hint: "Interno." },
  { key: "resale_value", label: "Valor estimado de reventa", hint: "Interno." },
  { key: "target_margin", label: "Margen comercial", hint: "Interno." },
];

export function TariffTermsFields({
  terms,
  onChange,
  invalidField,
  today,
}: {
  terms: TariffTerms;
  onChange: (terms: TariffTerms) => void;
  invalidField: string;
  today?: string;
}) {
  const id = useId();
  const set = (key: keyof TariffTerms) => (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    onChange({ ...terms, [key]: event.target.value });
  const invalid = (key: string) => (invalidField === key ? "true" : undefined);

  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {MONEY.map(({ key, label, hint, required }) => (
        <div key={key}>
          <label htmlFor={`${id}-${key}`} className={labelClass}>{label}</label>
          <input
            id={`${id}-${key}`}
            inputMode="decimal"
            value={terms[key]}
            onChange={set(key)}
            aria-required={required ? "true" : undefined}
            aria-invalid={invalid(key)}
            aria-describedby={hint ? `${id}-${key}-hint` : undefined}
            className={fieldClass}
          />
          {hint ? <p id={`${id}-${key}-hint`} className="mt-1 text-[11px] text-muted">{hint}</p> : null}
        </div>
      ))}
      <div>
        <label htmlFor={`${id}-from`} className={labelClass}>Vigente desde</label>
        <input id={`${id}-from`} type="date" value={terms.valid_from} onChange={set("valid_from")} min={today}
          aria-invalid={invalid("valid_from")} aria-describedby={`${id}-from-hint`} className={fieldClass} />
        <p id={`${id}-from-hint`} className="mt-1 text-[11px] text-muted">Vacío: desde hoy. Nunca antes de hoy.</p>
      </div>
      <div>
        <label htmlFor={`${id}-until`} className={labelClass}>Vigente hasta</label>
        <input id={`${id}-until`} type="date" value={terms.valid_until} onChange={set("valid_until")}
          aria-invalid={invalid("valid_until")} aria-describedby={`${id}-until-hint`} className={fieldClass} />
        <p id={`${id}-until-hint`} className="mt-1 text-[11px] text-muted">Vacío: sin fecha de fin.</p>
      </div>
      <div className="sm:col-span-2">
        <label htmlFor={`${id}-reason`} className={labelClass}>Motivo del cambio</label>
        <textarea id={`${id}-reason`} value={terms.reason} onChange={set("reason")} rows={2} maxLength={300}
          aria-invalid={invalid("reason")} className={fieldClass} />
      </div>
    </div>
  );
}
