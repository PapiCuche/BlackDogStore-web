"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — piezas comunes de las pantallas de parte de pago: insignias, avisos y el
 * formulario de decisión con nota o motivo. Sin textos de ninguna empresa: los datos llegan del servidor.
 */
import { useId, useState } from "react";
import { errorField, errorMessage } from "../../lib/trade-in-api";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../internal-ui";

export type BadgeTone = "neutral" | "info" | "success" | "warning" | "danger" | "muted";

const TONE: Record<BadgeTone, string> = {
  neutral: "border-bd-border text-foreground/80",
  info: "border-info-border bg-info-surface text-info",
  success: "border-success-border bg-success-surface text-success",
  warning: "border-warning-border bg-warning-surface text-foreground",
  danger: "border-danger-border bg-danger-surface text-danger",
  muted: "border-bd-border text-muted",
};

export function Badge({ tone = "neutral", children }: { tone?: BadgeTone; children: React.ReactNode }) {
  return (
    <span className={`inline-flex items-center whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-semibold ${TONE[tone]}`}>
      {children}
    </span>
  );
}

const STATUS_TONE: Record<string, BadgeTone> = {
  draft: "neutral",
  pending: "warning",
  approved: "success",
  rejected: "danger",
  withdrawn: "muted",
};

export function VersionStatusBadge({ status, label }: { status: string; label: string }) {
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{label}</Badge>;
}

export function ErrorNotice({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p role="alert" className="rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">
      {message}
    </p>
  );
}

export function SuccessNotice({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p role="status" className="rounded-lg border border-success-border bg-success-surface px-4 py-3 text-sm text-foreground">
      {message}
    </p>
  );
}

export const labelClass = "block text-xs font-semibold text-muted";
export const fieldClass = `${internalInputClass} mt-1`;

/**
 * A note or a reason and its confirm button. Required: refused here before asking the server, which still decides
 * (a self-approval without a reason comes back as `reason_required` and is shown on the same field).
 *
 * TRADE-IN-TICKET-01, optional: `choice`, a list to pick from before the note (the channel of the customer's answer);
 * `choice.required` refuses here without a pick. `onSubmit` receives the pick second ('' when none).
 */
export type DecisionChoice = {
  label: string;
  placeholder: string;
  options: { value: string; label: string }[];
  required?: boolean;
  requiredMessage?: string;
};

export function DecisionForm({
  confirmLabel,
  noteLabel,
  required = false,
  requiredMessage = "Indica el motivo.",
  danger = false,
  choice,
  onSubmit,
  onCancel,
}: {
  confirmLabel: string;
  noteLabel: string;
  required?: boolean;
  requiredMessage?: string;
  danger?: boolean;
  choice?: DecisionChoice;
  onSubmit: (note: string, picked: string) => Promise<void>;
  onCancel: () => void;
}) {
  const id = useId();
  const [note, setNote] = useState("");
  const [picked, setPicked] = useState("");
  const [choiceInvalid, setChoiceInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [invalid, setInvalid] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const text = note.trim();
    if (choice?.required && !picked) {
      setError(choice.requiredMessage ?? "Elige una opción.");
      setChoiceInvalid(true);
      return;
    }
    setChoiceInvalid(false);
    if (required && !text) {
      setError(requiredMessage);
      setInvalid(true);
      return;
    }
    setBusy(true);
    setError(null);
    setInvalid(false);
    try {
      await onSubmit(text, picked);
    } catch (err) {
      setError(errorMessage(err, "No se pudo completar la acción."));
      const field = errorField(err);
      setInvalid(field === "note" || field === "reason");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      {choice ? (
        <div>
          <label htmlFor={`${id}-choice`} className={labelClass}>{choice.label}</label>
          <select
            id={`${id}-choice`}
            value={picked}
            onChange={(event) => { setPicked(event.target.value); setChoiceInvalid(false); }}
            aria-invalid={choiceInvalid ? "true" : undefined}
            aria-describedby={error && choiceInvalid ? `${id}-error` : undefined}
            className={fieldClass}
          >
            <option value="">{choice.placeholder}</option>
            {choice.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </div>
      ) : null}
      <label htmlFor={`${id}-note`} className={labelClass}>{noteLabel}</label>
      <textarea
        id={`${id}-note`}
        value={note}
        onChange={(event) => setNote(event.target.value)}
        maxLength={300}
        rows={2}
        aria-invalid={invalid ? "true" : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        className={fieldClass}
      />
      {error ? <p id={`${id}-error`} role="alert" className="text-sm text-danger">{error}</p> : null}
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy}
          className={danger ? `${internalButtonClass} border-danger-border text-danger` : internalPrimaryButtonClass}>
          {confirmLabel}
        </button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}
