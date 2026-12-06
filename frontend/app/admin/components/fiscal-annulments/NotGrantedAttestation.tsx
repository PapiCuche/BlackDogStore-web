"use client";

/**
 * FISCAL-ANNUL-01 · PR-3 — «Declarar que el comprobante NO fue entregado al cliente».
 *
 * Es un paso APARTE, nunca una casilla escondida en la confirmación: una comunicación de baja sólo procede sobre un
 * comprobante que no se otorgó, y la ausencia de registros no lo prueba. Lo declara una persona, con un motivo, y
 * queda auditado. Llama al endpoint de siempre (`not-granted/`), que la niega si existe cualquier evidencia de
 * entrega, envío o acceso del cliente: esa negativa se muestra tal cual.
 */
import { useId, useState } from "react";
import {
  ATTESTATION_REASON_MAX,
  REASON_MIN,
  attestNotGranted,
  normaliseReason,
  type NotGrantedResult,
} from "../../../lib/fiscal-annulments";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../internal-ui";

export const ATTESTATION_LABEL = "Declarar que el comprobante NO fue entregado al cliente";

export function NotGrantedAttestation({
  document,
  onAttested,
  onCancel,
}: {
  document: { id: number; identifier: string };
  onAttested: (result: NotGrantedResult) => void;
  onCancel: () => void;
}) {
  const reasonId = useId();
  const checkId = useId();
  const [reason, setReason] = useState("");
  const [sworn, setSworn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const clean = normaliseReason(reason);
  const ready = sworn && clean.length >= REASON_MIN;

  async function submit() {
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    try {
      onAttested(await attestNotGranted(document.id, clean));
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo registrar la declaración.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label={ATTESTATION_LABEL} className="mt-4 space-y-3 rounded-lg border border-warning-border bg-warning-surface px-4 py-3">
      <h3 className="text-sm font-bold text-foreground">{ATTESTATION_LABEL}</h3>
      <ul className="list-disc space-y-1 pl-5 text-sm text-foreground/85">
        <li>Es una declaración tuya: queda auditada con tu usuario, la fecha y el motivo.</li>
        <li>
          La declaración no oculta ninguna evidencia de entrega: si el sistema tiene registrada una entrega, un envío o un acceso del
          cliente, la declaración se rechaza.
        </li>
        <li>Si el cliente recibió el comprobante (impreso, PDF o correo), no lo declares: corresponde una nota de crédito.</li>
      </ul>
      <div>
        <label htmlFor={reasonId} className="block text-sm font-semibold text-foreground">
          Motivo de la declaración
        </label>
        <textarea id={reasonId} value={reason} onChange={(event) => setReason(event.target.value)}
          maxLength={ATTESTATION_REASON_MAX} rows={2} disabled={busy} className={`${internalInputClass} mt-1`} />
      </div>
      <label htmlFor={checkId} className="flex items-start gap-2 text-sm font-medium text-foreground">
        <input id={checkId} type="checkbox" className="mt-1" checked={sworn} disabled={busy}
          onChange={(event) => setSworn(event.target.checked)} />
        <span>
          Declaro que {document.identifier} no fue entregado ni puesto a disposición del cliente.
        </span>
      </label>
      {error ? (
        <div role="alert" className="rounded-lg border border-danger-border bg-danger-surface px-3 py-2 text-sm text-danger">
          <p className="font-semibold">No se registró la declaración</p>
          <p className="mt-0.5">{error}</p>
        </div>
      ) : null}
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <button type="button" onClick={onCancel} disabled={busy} className={internalButtonClass}>Cancelar</button>
        <button type="button" onClick={() => void submit()} disabled={!ready || busy} className={internalPrimaryButtonClass}>
          {busy ? "Registrando…" : "Declarar no entregado"}
        </button>
      </div>
    </section>
  );
}
