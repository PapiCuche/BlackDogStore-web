"use client";

/**
 * FISCAL-ANNUL-01 · PR-3 — la marca de estado de una solicitud de anulación o ajuste.
 *
 * Es el estado de la SOLICITUD, no el del comprobante. «Dado de baja» o «Anulado» sólo aparecen cuando SUNAT
 * aceptó el documento enlazado (`annulmentStatusLabel`).
 */
import {
  STATUS_TONE,
  annulmentStatusLabel,
  type AnnulmentRequest,
  type StatusTone,
} from "../../../lib/fiscal-annulments";

const TONE_CLASS: Record<StatusTone, string> = {
  neutral: "border-bd-border text-foreground/85",
  progress: "border-info-border bg-info-surface text-foreground",
  success: "border-success-border bg-success-surface text-foreground",
  warning: "border-warning-border bg-warning-surface text-foreground",
  danger: "border-danger-border bg-danger-surface text-danger",
  muted: "border-bd-border text-muted",
};

export function AnnulmentStatusBadge({
  request,
}: {
  request: Pick<AnnulmentRequest, "status" | "mechanism" | "is_annulled">;
}) {
  const tone = STATUS_TONE[request.status] ?? "neutral";
  return (
    <span
      data-status={request.status}
      className={`inline-flex max-w-full items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold leading-snug ${TONE_CLASS[tone]}`}
    >
      {annulmentStatusLabel(request)}
    </span>
  );
}
