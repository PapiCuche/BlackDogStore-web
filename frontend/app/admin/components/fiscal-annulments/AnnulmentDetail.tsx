"use client";

/**
 * FISCAL-ANNUL-01 · PR-3 — el detalle de una solicitud (docs/adr-fiscal-anulaciones-ajustes.md §9.3).
 *
 * El comprobante original tal como está (cliente, importe, fecha, estado ante SUNAT), la decisión congelada y sus
 * datos, el documento enlazado (la comunicación de baja o la nota de crédito) con su estado, las descargas por los
 * endpoints fiscales de siempre, y el historial de eventos.
 *
 * «Consultar en SUNAT» y «Retirar solicitud» aparecen sólo si el servidor dice que los aceptaría (`actions`) Y la
 * persona tiene `sales.fiscal.annul`. Es cortesía: cada endpoint vuelve a comprobarlo.
 */
import Link from "next/link";
import { useId, useState } from "react";
import { formatAdminDate } from "../../../lib/admin";
import { downloadFiscalArtifact } from "../../../lib/fiscal";
import {
  INTERVENTION_LABELS,
  MECHANISM_LABELS,
  REASON_MAX,
  REASON_MIN,
  annulmentArtifactStatusLabel,
  annulmentStatusLabel,
  checkAnnulment,
  normaliseReason,
  withdrawAnnulment,
  type AnnulmentArtifact,
  type AnnulmentRequest,
} from "../../../lib/fiscal-annulments";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../internal-ui";
import { AnnulmentStatusBadge } from "./AnnulmentStatusBadge";
import { ATTESTATION_LABEL, NotGrantedAttestation } from "./NotGrantedAttestation";

/** El nombre del documento enlazado. La baja de boleta viaja en un Resumen Diario (RC), condición 3. */
const ARTIFACT_HEADINGS: Record<AnnulmentArtifact["type"], string> = {
  ra: "Comunicación de baja",
  rc_void: "Resumen diario (baja)",
  credit_note: "Nota de crédito",
};

const labelClass = "text-[11px] font-semibold uppercase tracking-widest text-muted";
const fileButtonClass =
  "rounded-lg border border-bd-border px-3 py-1.5 text-xs font-semibold text-muted transition hover:bg-surface-2 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40";

export function AnnulmentDetail({
  request,
  canAnnul,
  onChanged,
  onClose,
}: {
  request: AnnulmentRequest;
  /** `sales.fiscal.annul`. */
  canAnnul: boolean;
  onChanged: (request: AnnulmentRequest) => void;
  onClose: () => void;
}) {
  const withdrawId = useId();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [withdrawing, setWithdrawing] = useState(false);
  const [withdrawReason, setWithdrawReason] = useState("");
  const [attesting, setAttesting] = useState(false);
  const [attested, setAttested] = useState(false);
  const original = request.document;
  const artifact = request.artifact;
  const cleanWithdraw = normaliseReason(withdrawReason);
  const mayCheck = canAnnul && request.actions?.can_check;
  const mayWithdraw = canAnnul && request.actions?.can_withdraw;
  // Stopped because the «no otorgado» attestation is missing: whoever `not-granted/` would accept (`can_attest`) can
  // declare it here (separate, audited step). The request stays stopped — its decision is frozen — so a NEW request
  // decides again.
  const mayAttest = Boolean(request.actions?.can_attest) && !attested && request.status === "requiere_intervencion"
    && request.intervention_code === "attestation_missing";

  async function act(label: string, action: () => Promise<AnnulmentRequest>) {
    if (busy) return;
    setBusy(label);
    setError(null);
    try {
      const next = await action();
      setWithdrawing(false);
      setWithdrawReason("");
      onChanged(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo completar la acción.");
    } finally {
      setBusy(null);
    }
  }

  async function download(documentId: number, kind: "xml" | "cdr", label: string) {
    if (busy) return;
    setBusy(label);
    setError(null);
    try {
      await downloadFiscalArtifact(documentId, kind);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo descargar el archivo.");
    } finally {
      setBusy(null);
    }
  }

  const stopDetail = request.blocker_detail;

  return (
    <section
      aria-label={`Solicitud ${request.identifier}`}
      className="space-y-5 rounded-xl border border-bd-border bg-surface p-4 sm:p-6"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h2 className="font-mono text-base font-semibold text-foreground">{request.identifier}</h2>
          <div className="flex flex-wrap items-center gap-2">
            <AnnulmentStatusBadge request={request} />
            {request.environment !== "production" ? (
              <span className="rounded-full border border-bd-border px-2 py-0.5 text-[11px] font-semibold text-muted">PRUEBA</span>
            ) : null}
          </div>
        </div>
        <button type="button" onClick={onClose} className={internalButtonClass}>Cerrar</button>
      </div>

      {/* El comprobante original */}
      <div>
        <h3 className="text-sm font-semibold text-foreground">Comprobante original</h3>
        <dl className="mt-2 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <dt className={labelClass}>Documento</dt>
            <dd className="mt-0.5 text-foreground">
              <span className="font-mono">{original.identifier}</span>
              {original.document_type_label ? <span className="text-muted"> · {original.document_type_label}</span> : null}
            </dd>
          </div>
          <div>
            <dt className={labelClass}>Cliente</dt>
            <dd className="mt-0.5 break-words text-foreground">{original.customer_legal_name || "—"}</dd>
          </div>
          <div>
            <dt className={labelClass}>Total</dt>
            <dd className="mt-0.5 tabular-nums text-foreground">{original.currency} {original.total}</dd>
          </div>
          <div>
            <dt className={labelClass}>Emitido</dt>
            <dd className="mt-0.5 text-foreground">{original.issued_at ? formatAdminDate(original.issued_at) : "—"}</dd>
          </div>
          <div>
            <dt className={labelClass}>Estado ante SUNAT</dt>
            <dd className="mt-0.5 text-foreground">{original.sunat_state?.label ?? "—"}</dd>
          </div>
          <div>
            <dt className={labelClass}>Pedido</dt>
            <dd className="mt-0.5">
              {original.order_id ? (
                <Link href={`/admin/orders/${original.order_id}`} className="text-foreground underline-offset-2 hover:underline">
                  #{original.order_id}
                </Link>
              ) : "—"}
            </dd>
          </div>
        </dl>
        <div className="mt-2 flex flex-wrap gap-2">
          {original.has_xml ? (
            <button type="button" aria-label={`XML de ${original.identifier}`} disabled={busy !== null}
              onClick={() => void download(original.id, "xml", "xml-original")} className={fileButtonClass}>
              XML
            </button>
          ) : null}
          {original.has_cdr ? (
            <button type="button" aria-label={`CDR de ${original.identifier}`} disabled={busy !== null}
              onClick={() => void download(original.id, "cdr", "cdr-original")} className={fileButtonClass}>
              CDR
            </button>
          ) : null}
        </div>
      </div>

      {/* La decisión */}
      <div>
        <h3 className="text-sm font-semibold text-foreground">Decisión</h3>
        <dl className="mt-2 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
          <div>
            <dt className={labelClass}>Qué pasó</dt>
            <dd className="mt-0.5 text-foreground">{request.intent_label || request.intent}</dd>
          </div>
          <div>
            <dt className={labelClass}>Motivo</dt>
            <dd className="mt-0.5 break-words text-foreground">{request.reason}</dd>
          </div>
          <div>
            <dt className={labelClass}>Mecanismo</dt>
            <dd className="mt-0.5 text-foreground">
              {request.mechanism_label || MECHANISM_LABELS[request.mechanism]}
              <span className="text-muted"> · regla {request.rule}</span>
              {request.note_reason_code ? <span className="text-muted"> · motivo {request.note_reason_code}</span> : null}
            </dd>
          </div>
          <div>
            <dt className={labelClass}>Solicitada</dt>
            <dd className="mt-0.5 text-foreground">
              {request.requested_by || "—"}
              {request.created_at ? <span className="text-muted"> · {formatAdminDate(request.created_at)}</span> : null}
            </dd>
          </div>
        </dl>
        {request.blocker_code || request.intervention_code || stopDetail ? (
          <div className="mt-3 rounded-lg border border-warning-border bg-warning-surface px-4 py-3 text-sm text-foreground">
            {request.blocker_code ? (
              <p className="text-xs">Bloqueo <code className="font-mono font-semibold">{request.blocker_code}</code></p>
            ) : null}
            {request.intervention_code ? (
              <p className="text-xs">
                Intervención <code className="font-mono font-semibold">{request.intervention_code}</code>
                {INTERVENTION_LABELS[request.intervention_code] ? ` · ${INTERVENTION_LABELS[request.intervention_code]}` : ""}
              </p>
            ) : null}
            {stopDetail ? <p className="mt-1">{stopDetail}</p> : null}
          </div>
        ) : null}
        {request.sunat_code || request.sunat_message ? (
          <p className="mt-3 break-words text-sm text-foreground/85">
            <span className={labelClass}>Respuesta de SUNAT</span>{" "}
            {request.sunat_code ? `${request.sunat_code} · ` : ""}{request.sunat_message}
          </p>
        ) : null}
      </div>

      {/* El documento enlazado */}
      {artifact ? (
        <div>
          <h3 className="text-sm font-semibold text-foreground">
            {ARTIFACT_HEADINGS[artifact.type]}
          </h3>
          <dl className="mt-2 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
            <div>
              <dt className={labelClass}>Número</dt>
              <dd className="mt-0.5 font-mono text-foreground">{artifact.identifier}</dd>
            </div>
            <div>
              <dt className={labelClass}>Estado del documento</dt>
              <dd className="mt-0.5 text-foreground">{annulmentArtifactStatusLabel(artifact)}</dd>
            </div>
            {artifact.type !== "credit_note" && artifact.ticket ? (
              <div>
                <dt className={labelClass}>Ticket</dt>
                <dd className="mt-0.5 break-all font-mono text-foreground">{artifact.ticket}</dd>
              </div>
            ) : null}
            {artifact.type === "credit_note" && artifact.summary !== undefined ? (
              <div className="sm:col-span-2">
                <dt className={labelClass}>Resumen diario</dt>
                <dd className="mt-0.5 text-foreground">
                  {artifact.summary ? (
                    <>
                      <span className="font-mono">{artifact.summary.identifier}</span>
                      {" · "}
                      {annulmentArtifactStatusLabel({ type: "rc_void", status: artifact.summary.status,
                        status_label: artifact.summary.status_label })}
                      {artifact.summary.ticket ? (
                        <span className="break-all font-mono text-muted"> · ticket {artifact.summary.ticket}</span>
                      ) : null}
                    </>
                  ) : (
                    "Espera el resumen diario: la pasada programada la informa a SUNAT."
                  )}
                </dd>
              </div>
            ) : null}
          </dl>
          {artifact.type === "credit_note" ? (
            <div className="mt-2 flex flex-wrap gap-2">
              {artifact.has_xml ? (
                <button type="button" aria-label={`XML de ${artifact.identifier}`} disabled={busy !== null}
                  onClick={() => void download(artifact.id, "xml", "xml-note")} className={fileButtonClass}>
                  XML
                </button>
              ) : null}
              {artifact.has_cdr ? (
                <button type="button" aria-label={`CDR de ${artifact.identifier}`} disabled={busy !== null}
                  onClick={() => void download(artifact.id, "cdr", "cdr-note")} className={fileButtonClass}>
                  CDR
                </button>
              ) : null}
            </div>
          ) : (
            <p className="mt-2 text-xs text-muted">
              El XML y la constancia de la comunicación de baja todavía no se descargan desde esta pantalla.
            </p>
          )}
        </div>
      ) : null}

      {request.status === "aceptada" && original.order_id ? (
        <div className="rounded-lg border border-bd-border bg-surface-2 px-4 py-3 text-sm text-foreground/85">
          SUNAT aceptó, y eso es todo lo que se hizo: no se devolvió dinero, no se movió stock y el pedido no cambió.
          Si corresponde, la cancelación, la devolución o el reembolso se registran en el{" "}
          <Link href={`/admin/orders/${original.order_id}`} className="font-semibold underline underline-offset-2">
            pedido #{original.order_id}
          </Link>.
        </div>
      ) : null}

      <p className="text-xs text-muted">
        Cuando SUNAT acepta, la copia sale sola al correo de copias fiscales de la empresa (si la empresa lo
        configuró). Esa copia interna no es una entrega al cliente.
      </p>

      {/* Historial */}
      <div>
        <h3 className="text-sm font-semibold text-foreground">Historial</h3>
        <ol aria-label="Historial" className="mt-2 space-y-2 border-l border-bd-border pl-4">
          {request.events.map((event) => (
            <li key={event.sequence} className="text-sm">
              <p className="text-foreground">
                {annulmentStatusLabel({
                  status: event.to as AnnulmentRequest["status"],
                  mechanism: request.mechanism,
                  is_annulled: event.to === "aceptada" && request.is_annulled,
                })}
              </p>
              <p className="text-xs text-muted">
                {event.at ? formatAdminDate(event.at) : ""}{event.by ? ` · ${event.by}` : ""}
                {eventNote(event.detail) ? ` · ${eventNote(event.detail)}` : ""}
              </p>
            </li>
          ))}
        </ol>
      </div>

      {mayAttest && !attesting ? (
        <button type="button" onClick={() => setAttesting(true)} className={internalButtonClass}>
          {ATTESTATION_LABEL}
        </button>
      ) : null}
      {mayAttest && attesting ? (
        <NotGrantedAttestation
          document={original}
          onCancel={() => setAttesting(false)}
          onAttested={() => { setAttesting(false); setAttested(true); }}
        />
      ) : null}
      {attested ? (
        <p role="status" className="rounded-lg border border-bd-border bg-surface-2 px-4 py-3 text-sm text-foreground">
          Declaración registrada: el comprobante consta como no entregado. Esta solicitud sigue detenida con su decisión.
          Solicite de nuevo la anulación: el sistema volverá a decidir.
        </p>
      ) : null}

      {error ? (
        <div role="alert" className="rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">
          {error}
        </div>
      ) : null}

      {mayCheck || mayWithdraw ? (
        <div className="space-y-3 border-t border-bd-border pt-4">
          <div className="flex flex-wrap gap-2">
            {mayCheck ? (
              <button type="button" onClick={() => void act("check", () => checkAnnulment(request.id))}
                disabled={busy !== null} className={internalPrimaryButtonClass}>
                {busy === "check" ? "Consultando…" : "Consultar en SUNAT"}
              </button>
            ) : null}
            {mayWithdraw && !withdrawing ? (
              <button type="button" onClick={() => setWithdrawing(true)} disabled={busy !== null}
                className={internalButtonClass}>
                Retirar solicitud
              </button>
            ) : null}
          </div>
          {mayCheck ? (
            <p className="text-xs text-muted">
              Retoma el paso pendiente (firmar o enviar el mismo documento) o pregunta a SUNAT. Nunca reenvía a ciegas.
            </p>
          ) : null}
          {mayWithdraw && withdrawing ? (
            <div className="rounded-lg border border-bd-border px-4 py-3">
              <label htmlFor={withdrawId} className="block text-sm font-semibold text-foreground">Motivo del retiro</label>
              <textarea id={withdrawId} value={withdrawReason} onChange={(event) => setWithdrawReason(event.target.value)}
                maxLength={REASON_MAX} rows={2} disabled={busy !== null} className={`${internalInputClass} mt-1`} />
              <p className="mt-1 text-xs text-muted">
                Sólo se retira lo que no llegó a SUNAT. Si ya se numeró una baja o una nota, ese número queda gastado.
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button type="button" onClick={() => { setWithdrawing(false); setWithdrawReason(""); }}
                  disabled={busy !== null} className={internalButtonClass}>
                  Cancelar
                </button>
                <button type="button"
                  onClick={() => void act("withdraw", () => withdrawAnnulment(request.id, cleanWithdraw))}
                  disabled={busy !== null || cleanWithdraw.length < REASON_MIN}
                  className={internalPrimaryButtonClass}>
                  {busy === "withdraw" ? "Retirando…" : "Confirmar retiro"}
                </button>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

/** Lo que vale la pena leer de un evento: el código que lo detuvo, el de SUNAT, o el motivo de un retiro. */
function eventNote(detail: Record<string, unknown> | null | undefined): string {
  if (!detail) return "";
  const parts: string[] = [];
  if (typeof detail.code === "string" && detail.code) parts.push(detail.code);
  if (typeof detail.blocker === "string" && detail.blocker) parts.push(detail.blocker);
  if (typeof detail.sunat_code === "string" && detail.sunat_code) parts.push(`SUNAT ${detail.sunat_code}`);
  if (typeof detail.reason === "string" && detail.reason) parts.push(detail.reason);
  return parts.join(" · ");
}
