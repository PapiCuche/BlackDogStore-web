"use client";

/**
 * USED-INTAKE-01 — la inspección de UN equipo seminuevo, parte por parte, en la recepción y en su ficha.
 *
 * Fichas grandes (44 px) que se tocan con el pulgar: una por resultado, con las palabras de la evaluación de parte de
 * pago, y siempre «Por inspeccionar» primero, que es lo que queda si nadie miró esa parte. Nada de esto bloquea la
 * recepción ni publica: el equipo entra pendiente de inspección y sin publicar, como siempre.
 *
 * Cada equipo tiene la suya: estas fichas reciben UN equipo y no saben de los demás de la línea.
 */

import { useId, useState } from "react";

import type { DraftUnit, InspectionKey, UnitProblems } from "../lib/inventory-receipts";
import {
  ACCESSORIES_MAX, CHECK_OPTIONS, DEFECTS_MAX, FUNCTIONAL_OPTIONS, INSPECTION_PARTS, REPAIR_OPTIONS, REPAIRS_DETAIL_MAX,
  TO_INSPECT, partsToInspect, type Choice,
} from "../lib/used-inspection";
import { internalInputClass } from "./internal-ui";

/** A closed choice as a row of large chips (radio buttons): «Por inspeccionar» first, the empty value. */
export function InspectionChips({
  label, value, options, onChange, name, disabled = false, error,
}: {
  label: string;
  value: string;
  options: Choice<string>[];
  onChange: (value: string) => void;
  /** Unique per device and field: two devices never share a group. */
  name: string;
  disabled?: boolean;
  error?: string | null;
}) {
  const all: Choice<string>[] = [{ value: "", label: TO_INSPECT }, ...options];
  return (
    <fieldset className="min-w-0" disabled={disabled}>
      <legend className="text-xs font-semibold text-foreground">{label}</legend>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        {all.map((option) => {
          const checked = value === option.value;
          return (
            <label
              key={option.value || "__to_inspect"}
              className={`inline-flex min-h-11 cursor-pointer items-center rounded-full border px-3 text-xs font-medium transition-colors focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 ${
                checked
                  ? option.value ? "border-foreground bg-foreground text-background" : "border-warning-border bg-warning-surface text-foreground"
                  : "border-bd-border text-muted hover:border-foreground"
              }`}
            >
              <input
                type="radio" className="sr-only" name={name} value={option.value} checked={checked}
                onChange={() => onChange(option.value)}
              />
              {option.label}
            </label>
          );
        })}
      </div>
      {error ? <p role="alert" className="mt-1 text-xs text-danger">{error}</p> : null}
    </fieldset>
  );
}

function TextField({
  label, value, onChange, error, maxLength, inputMode, placeholder, help,
}: {
  label: string; value: string; onChange: (value: string) => void; error?: string | null; maxLength?: number;
  inputMode?: "numeric" | "text"; placeholder?: string; help?: string;
}) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="block text-xs font-semibold text-foreground">{label}</label>
      <input
        id={id} value={value} onChange={(e) => onChange(e.target.value)} maxLength={maxLength} inputMode={inputMode}
        placeholder={placeholder} autoComplete="off" aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : help ? `${id}-help` : undefined}
        className={`mt-1.5 min-h-11 ${internalInputClass} ${error ? "border-danger" : ""}`}
      />
      {error ? <p id={`${id}-error`} role="alert" className="mt-1 text-xs text-danger">{error}</p>
        : help ? <p id={`${id}-help`} className="mt-1 text-xs text-muted">{help}</p> : null}
    </div>
  );
}

/** The section's fields, in the order they are drawn, with the words its summary uses to name a problem. */
const SECTION_FIELDS: [keyof UnitProblems, string][] = [
  ["functionalState", "Estado funcional"], ["screenState", "Pantalla"], ["biometricsState", "Face ID / Touch ID"],
  ["camerasState", "Cámaras"], ["repairs", "Reparaciones"], ["repairsDetail", "Detalle de reparaciones"],
  ["defects", "Defectos"], ["accessories", "Accesorios"], ["warranty", "Garantía"],
];

/** The device's reading, by the server's names, for `partsToInspect`. */
export const readingOf = (unit: Pick<DraftUnit, InspectionKey>) => ({
  functional_state: unit.functionalState, screen_state: unit.screenState, biometrics_state: unit.biometricsState,
  cameras_state: unit.camerasState, repairs: unit.repairs, repairs_detail: unit.repairsDetail,
});

/**
 * The per-device section of a used row in «Recibir mercadería»: functional state, the parts, repairs, defects,
 * accessories and — for who may set prices — the device's own warranty. Folded by default with what is still «por
 * inspeccionar»; opened when one of its fields has a problem.
 */
export function UnitInspectionSection({
  unit, index, problems, canPrice, onChange,
}: {
  unit: DraftUnit;
  /** 1-based, for the words («Equipo 2»). */
  index: number;
  problems: UnitProblems;
  canPrice: boolean;
  onChange: (patch: Partial<DraftUnit>) => void;
}) {
  const pending = partsToInspect(readingOf(unit));
  const wrong = SECTION_FIELDS.filter(([field]) => problems[field]);
  // Which problems, by their words: a NEW problem opens the section again even if the person had closed it.
  const problemKey = wrong.map(([field]) => `${field}:${problems[field]}`).join("|");
  const name = (field: string) => `${unit.key}-${field}`;
  // The person decides when it closes: a problem opens it, fixing the problem never folds it under their cursor.
  const [open, setOpen] = useState(problemKey !== "");
  const [seenProblems, setSeenProblems] = useState(problemKey);
  if (problemKey !== seenProblems) {
    setSeenProblems(problemKey);
    if (problemKey) setOpen(true);
  }
  // A problem whose field is not drawn (the warranty for who may not set prices) is still said, inside the section.
  const unshown = !canPrice && problems.warranty ? problems.warranty : null;
  return (
    <details
      className="rounded-lg border border-bd-border p-3 sm:col-span-2 lg:col-span-3"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
      data-testid={`inspection-${unit.key}`}
    >
      <summary className="min-h-11 cursor-pointer py-2 text-xs font-semibold text-foreground">
        Inspección del equipo {index}
        <span className="ml-2 font-normal text-muted">
          {pending.length === 0 ? "· todas las partes leídas" : `· ${pending.length} por inspeccionar`}
        </span>
        {wrong.length ? (
          <span className="ml-2 font-semibold text-danger">{`· Revisar: ${wrong.map(([, label]) => label).join(", ")}`}</span>
        ) : null}
      </summary>
      {/* Drawn only while open: a closed section is just its summary (a list of 200 devices is not 5000 controls). */}
      {open ? (<>
      <p className="mb-3 text-xs text-muted">
        Lo que se vio de ESTE equipo. Lo que no se revisó queda «Por inspeccionar» y no impide recibirlo. Nada de esto
        aprueba la inspección ni publica el equipo.
      </p>
      <div className="space-y-3">
        <InspectionChips
          label="Estado funcional" name={name("functional")} value={unit.functionalState} options={FUNCTIONAL_OPTIONS}
          onChange={(functionalState) => onChange({ functionalState })} error={problems.functionalState}
        />
        {INSPECTION_PARTS.map((part) => {
          const key = ({ screen_state: "screenState", biometrics_state: "biometricsState", cameras_state: "camerasState" } as const)[part.field];
          return (
            <InspectionChips
              key={part.field} label={part.label} name={name(part.field)} value={unit[key]} options={CHECK_OPTIONS}
              onChange={(value) => onChange({ [key]: value } as Partial<DraftUnit>)} error={problems[key]}
            />
          );
        })}
        <InspectionChips
          label="Reparaciones" name={name("repairs")} value={unit.repairs} options={REPAIR_OPTIONS}
          onChange={(repairs) => onChange({ repairs })} error={problems.repairs}
        />
        <div className="grid gap-3 sm:grid-cols-2">
          {unit.repairs === "repaired" || unit.repairsDetail || problems.repairsDetail ? (
            <TextField
              label="Detalle de reparaciones (interno)" value={unit.repairsDetail} maxLength={REPAIRS_DETAIL_MAX + 20}
              placeholder="Ej.: batería cambiada" onChange={(repairsDetail) => onChange({ repairsDetail })} error={problems.repairsDetail}
            />
          ) : null}
          <TextField
            label={unit.functionalState === "with_faults" ? "Defectos (los lee el comprador) *" : "Defectos (los lee el comprador)"}
            value={unit.defects} maxLength={DEFECTS_MAX + 20} onChange={(defects) => onChange({ defects })} error={problems.defects}
          />
          <TextField
            label="Accesorios incluidos" value={unit.accessories} maxLength={ACCESSORIES_MAX + 20} placeholder="Caja, cable…"
            onChange={(accessories) => onChange({ accessories })} error={problems.accessories}
          />
          {canPrice ? (
            <TextField
              label="Garantía propia (días)" inputMode="numeric" value={unit.warranty} placeholder="Política de la empresa"
              onChange={(warranty) => onChange({ warranty: warranty.replace(/[^\d]/g, "").slice(0, 4) })} error={problems.warranty}
              help="Vacío: la política de garantía de la empresa. 0: sin garantía."
            />
          ) : null}
        </div>
        {unshown ? <p role="alert" className="text-xs text-danger">{unshown}</p> : null}
      </div>
      </>) : null}
    </details>
  );
}
