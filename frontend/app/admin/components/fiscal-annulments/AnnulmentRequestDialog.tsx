"use client";

/**
 * FISCAL-ANNUL-01 · PR-3 — «Solicitar anulación o ajuste» (docs/adr-fiscal-anulaciones-ajustes.md §9.2).
 *
 * Nunca «Eliminar»: un comprobante emitido no se borra. Pasos:
 *   1. el comprobante (fijado desde el pedido, o buscado por el número de pedido desde la lista);
 *   2. qué pasó (anular, RUC errado, devolución total) y un motivo obligatorio;
 *   3. la vista previa: el mecanismo que decidió EL SERVIDOR y por qué, lo que se emitirá, las consecuencias
 *      comerciales (que no se ejecutan) y lo que nunca pasa. Un bloqueo muestra su motivo y no se confirma;
 *   3b. si el servidor dice que la baja procedería con la declaración «no entregado» (`void_if_attested`), se
 *      ofrece como paso APARTE y auditado (`NotGrantedAttestation`); después se pide de nuevo la vista previa;
 *   4. se escribe el número del comprobante para habilitar el botón, que dice el verbo exacto;
 *   5. se crea con una clave de idempotencia generada aquí y REUTILIZADA en cada reintento de la misma solicitud
 *      (mismo comprobante y misma intención): un doble clic o una respuesta perdida no crean dos.
 *
 * Aquí no se decide nada fiscal: ni el mecanismo, ni el plazo, ni el motivo del Catálogo 09.
 *
 * Foco como en los demás diálogos del panel: entra en el primer campo, el Tab no sale y Esc cierra.
 */
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { fetchFiscalDocument } from "../../../lib/fiscal";
import {
  ANNULMENT_INTENTS,
  AnnulmentConflictError,
  DecisionChangedError,
  MECHANISM_LABELS,
  REASON_MAX,
  REASON_MIN,
  annulmentHref,
  createAnnulment,
  newRequestKey,
  normaliseReason,
  previewAnnulment,
  type AnnulmentIntent,
  type AnnulmentPreview,
  type AnnulmentRequest,
} from "../../../lib/fiscal-annulments";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../internal-ui";
import { ATTESTATION_LABEL, NotGrantedAttestation } from "./NotGrantedAttestation";

export type AnnulmentTarget = {
  id: number;
  identifier: string;
  customer_legal_name?: string;
  currency?: string;
  total?: string;
  status_label?: string;
  environment_label?: string;
};

const EMIT_LABEL: Record<string, string> = {
  ra: "Emitir comunicación de baja",
  rc_void: "Emitir baja por resumen diario",
  credit_note: "Emitir nota de crédito",
};

/** PR-6: a boleta's credit note. The verb names it: it is not the factura's note. */
const BOLETA_NOTE_EMIT = "Emitir nota de crédito de boleta";

const labelClass = "text-[11px] font-semibold uppercase tracking-widest text-muted";

export function AnnulmentRequestDialog({
  document: fixed,
  onClose,
  onCreated,
}: {
  /** Fijado desde el pedido. Sin él, se busca por el número de pedido. */
  document?: AnnulmentTarget | null;
  onClose: () => void;
  onCreated: (request: AnnulmentRequest) => void;
}) {
  const titleId = useId();
  const orderId = useId();
  const reasonId = useId();
  const confirmId = useId();
  const panel = useRef<HTMLDivElement>(null);

  const [target, setTarget] = useState<AnnulmentTarget | null>(fixed ?? null);
  const [orderNumber, setOrderNumber] = useState("");
  const [intent, setIntent] = useState<AnnulmentIntent | "">("");
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<AnnulmentPreview | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState<"find" | "preview" | "create" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [existingId, setExistingId] = useState<number | null>(null);
  // The «no otorgado» attestation: a separate step, offered only when the server says the void would then apply.
  const [attesting, setAttesting] = useState(false);
  const [attestedNotice, setAttestedNotice] = useState<string | null>(null);
  // One key per (document, intent, reason): kept across retries of that request, renewed when any of them changes,
  // so a reason corrected after a lost answer is a new request, not the old one returned (review of #512).
  const key = useRef<{ document: number; intent: string; reason: string; value: string } | null>(null);
  // The server's decision changed between the preview and the confirmation: said plainly, confirmed again.
  const [changedNotice, setChangedNotice] = useState<string | null>(null);

  const cleanReason = normaliseReason(reason);
  const mayPreview = Boolean(target && intent && cleanReason.length >= REASON_MIN && cleanReason.length <= REASON_MAX);
  const confirmable = Boolean(!attesting && preview && preview.mechanism !== "blocked" && EMIT_LABEL[preview.mechanism]);
  const typedMatches = Boolean(preview && typed.trim().toUpperCase() === preview.confirm_with.toUpperCase());

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    panel.current?.querySelector<HTMLElement>("input, textarea")?.focus();
    return () => { if (previous?.isConnected) previous.focus(); };
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (!busy) onClose();
        return;
      }
      if (event.key !== "Tab" || !panel.current) return;
      const stops = [...panel.current.querySelectorAll<HTMLElement>(
        'input:not([disabled]):not([tabindex="-1"]), textarea:not([disabled]), button:not([disabled]), a[href]',
      )];
      if (stops.length === 0) return;
      const at = stops.indexOf(document.activeElement as HTMLElement);
      const next = event.shiftKey ? (at <= 0 ? stops.length - 1 : at - 1) : (at + 1) % stops.length;
      event.preventDefault();
      stops[next].focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  function fail(err: unknown, fallback: string) {
    setError(err instanceof Error ? err.message : fallback);
    setExistingId(err instanceof AnnulmentConflictError ? err.existingId : null);
  }

  async function find(event: React.FormEvent) {
    event.preventDefault();
    const id = Number(orderNumber.trim().replace(/^#/, ""));
    if (!Number.isInteger(id) || id <= 0 || busy) return;
    setBusy("find");
    setError(null);
    try {
      const found = await fetchFiscalDocument(id);
      if (!found) {
        setError(`El pedido #${id} no tiene comprobante electrónico.`);
      } else {
        setTarget({
          id: found.id, identifier: found.identifier, customer_legal_name: found.customer_legal_name,
          currency: found.currency, total: found.total, status_label: found.status_label,
          environment_label: found.environment_label,
        });
      }
    } catch (err) {
      fail(err, "No se pudo consultar el comprobante.");
    } finally {
      setBusy(null);
    }
  }

  async function askPreview() {
    if (!target || !intent || !mayPreview || busy) return;
    setBusy("preview");
    setError(null);
    setExistingId(null);
    // Nothing stays confirmable while the server is asked again: a failed preview leaves no button behind.
    setPreview(null);
    setTyped("");
    setChangedNotice(null);
    try {
      setPreview(await previewAnnulment(target.id, intent));
    } catch (err) {
      fail(err, "No se pudo consultar qué se haría.");
    } finally {
      setBusy(null);
    }
  }

  async function confirm() {
    if (!target || !intent || !preview || !confirmable || !typedMatches || busy) return;
    if (!key.current || key.current.document !== target.id || key.current.intent !== intent
        || key.current.reason !== cleanReason) {
      key.current = { document: target.id, intent, reason: cleanReason, value: newRequestKey() };
    }
    setBusy("create");
    setError(null);
    setExistingId(null);
    try {
      const created = await createAnnulment({
        document_id: target.id, intent, reason: cleanReason, request_key: key.current.value, confirm: typed.trim(),
        expected: { mechanism: preview.mechanism, rule: preview.rule, matrix_version: preview.matrix_version },
      });
      onCreated(created);
    } catch (err) {
      if (err instanceof DecisionChangedError) {
        // Nothing was created. The fresh decision replaces the one confirmed, and it must be confirmed anew.
        setTyped("");
        setPreview(err.preview);
        setChangedNotice(err.message);
        setAttestedNotice(null);
      } else {
        fail(err, "No se pudo registrar la solicitud.");
      }
    } finally {
      setBusy(null);
    }
  }

  const title = target ? `Solicitar anulación o ajuste · ${target.identifier}` : "Solicitar anulación o ajuste";

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 p-0 sm:items-center sm:p-4">
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="max-h-[92vh] w-full max-w-xl overflow-y-auto rounded-t-2xl border border-bd-border bg-surface p-4 shadow-xl sm:rounded-xl sm:p-6"
      >
        <h2 id={titleId} className="break-words text-lg font-bold text-foreground">{title}</h2>
        <p className="mt-1 text-sm text-muted">
          Un comprobante emitido nunca se borra. El sistema decide cómo se anula o se ajusta ante SUNAT y te lo
          muestra antes de confirmar.
        </p>

        {/* 1 · El comprobante */}
        {!target ? (
          <form onSubmit={(event) => void find(event)} className="mt-4">
            <label htmlFor={orderId} className="block text-sm font-semibold text-foreground">Número de pedido</label>
            <div className="mt-1 flex flex-col gap-2 sm:flex-row">
              <input
                id={orderId}
                inputMode="numeric"
                value={orderNumber}
                onChange={(event) => setOrderNumber(event.target.value)}
                placeholder="Por ejemplo, 1024"
                className={internalInputClass}
              />
              <button type="submit" disabled={busy !== null || !orderNumber.trim()} className={internalButtonClass}>
                {busy === "find" ? "Buscando…" : "Buscar comprobante"}
              </button>
            </div>
            <p className="mt-1 text-xs text-muted">Se usa el comprobante electrónico de ese pedido.</p>
          </form>
        ) : !fixed ? (
          <dl className="mt-4 grid gap-x-6 gap-y-2 rounded-lg border border-bd-border bg-surface-2 px-4 py-3 sm:grid-cols-2">
            <div>
              <dt className={labelClass}>Comprobante</dt>
              <dd className="mt-0.5 font-mono text-sm text-foreground">{target.identifier}</dd>
            </div>
            <div>
              <dt className={labelClass}>Cliente</dt>
              <dd className="mt-0.5 break-words text-sm text-foreground">{target.customer_legal_name || "—"}</dd>
            </div>
            <div>
              <dt className={labelClass}>Total</dt>
              <dd className="mt-0.5 text-sm tabular-nums text-foreground">
                {target.total ? `${target.currency ?? ""} ${target.total}` : "—"}
              </dd>
            </div>
            <div>
              <dt className={labelClass}>Estado</dt>
              <dd className="mt-0.5 text-sm text-foreground">
                {target.status_label || "—"}
                {target.environment_label ? <span className="text-muted"> · {target.environment_label}</span> : null}
              </dd>
            </div>
          </dl>
        ) : null}

        {/* 2 · Qué pasó, y el motivo */}
        {target && !preview ? (
          <div className="mt-4 space-y-4">
            <fieldset disabled={busy !== null}>
              <legend className="text-sm font-semibold text-foreground">¿Qué pasó?</legend>
              <div className="mt-2 space-y-2">
                {ANNULMENT_INTENTS.map((option) => (
                  <label
                    key={option.value}
                    className="flex cursor-pointer items-start gap-3 rounded-lg border border-bd-border px-3 py-2.5 text-sm has-[:checked]:border-foreground/40 has-[:checked]:bg-foreground/[0.03]"
                  >
                    <input
                      type="radio"
                      name={`${reasonId}-intent`}
                      value={option.value}
                      checked={intent === option.value}
                      onChange={() => setIntent(option.value)}
                      className="mt-1"
                    />
                    <span>
                      <span className="block font-semibold text-foreground">{option.label}</span>
                      <span className="block text-xs text-muted">{option.hint}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            <div>
              <label htmlFor={reasonId} className="block text-sm font-semibold text-foreground">Motivo</label>
              <textarea
                id={reasonId}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                maxLength={REASON_MAX}
                rows={2}
                required
                disabled={busy !== null}
                aria-describedby={`${reasonId}-hint`}
                className={`${internalInputClass} mt-1`}
              />
              <p id={`${reasonId}-hint`} className="mt-1 text-xs text-muted">
                Obligatorio, de {REASON_MIN} a {REASON_MAX} caracteres. Va en el documento que se envíe a SUNAT y queda
                registrado con tu usuario.
              </p>
            </div>
          </div>
        ) : null}

        {/* 3 · Lo que decidió el servidor */}
        {changedNotice && preview ? (
          <p role="status" className="mt-4 rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-sm font-semibold text-foreground">
            {changedNotice}
          </p>
        ) : null}
        {attestedNotice && preview ? (
          <p role="status" className="mt-4 rounded-lg border border-bd-border bg-surface-2 px-3 py-2 text-sm text-foreground">
            {attestedNotice}
          </p>
        ) : null}
        {preview ? <PreviewSection preview={preview} intentLabel={labelOf(intent)} reason={cleanReason} /> : null}

        {/* 3b · Sólo si el servidor dice que la baja procedería con la declaración «no entregado» */}
        {preview?.void_if_attested && target && !attesting ? (
          <div className="mt-4 rounded-lg border border-bd-border px-4 py-3">
            <p className="text-sm text-foreground/85">
              Si el comprobante NO fue entregado al cliente, procedería la comunicación de baja en lugar de la nota de
              crédito. Para eso, alguien debe declararlo antes, en un paso aparte y auditado.
            </p>
            {preview.can_attest ? (
              <button type="button" onClick={() => { setAttesting(true); setError(null); }} disabled={busy !== null}
                className={`${internalButtonClass} mt-2`}>
                {ATTESTATION_LABEL}
              </button>
            ) : (
              <p className="mt-2 text-xs text-muted">
                En este ambiente no tienes el permiso para declararlo: pídelo a quien emite o anula comprobantes.
              </p>
            )}
          </div>
        ) : null}
        {attesting && target ? (
          <NotGrantedAttestation
            document={target}
            onCancel={() => setAttesting(false)}
            onAttested={() => {
              setAttesting(false);
              setAttestedNotice("Declaración registrada: el comprobante consta como no entregado. El sistema volvió a decidir.");
              void askPreview();
            }}
          />
        ) : null}

        {/* 4 · Confirmación escrita */}
        {preview && confirmable ? (
          <div className="mt-4">
            <label htmlFor={confirmId} className="block text-sm font-semibold text-foreground">
              Escriba el número del comprobante ({preview.confirm_with}) para confirmar
            </label>
            <input
              id={confirmId}
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
              autoComplete="off"
              spellCheck={false}
              disabled={busy !== null}
              className={`${internalInputClass} mt-1 font-mono`}
            />
          </div>
        ) : null}

        {error ? (
          <div role="alert" className="mt-4 rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">
            <p>{error}</p>
            {existingId ? (
              <Link href={annulmentHref(existingId)} className="mt-1 inline-block font-semibold underline underline-offset-2">
                Ver la solicitud abierta
              </Link>
            ) : null}
          </div>
        ) : null}

        <div className="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:flex-wrap sm:justify-end">
          {preview ? (
            <button type="button" onClick={() => {
              setPreview(null); setTyped(""); setError(null); setAttesting(false); setAttestedNotice(null);
              setChangedNotice(null);
            }}
              disabled={busy !== null}
              className={internalButtonClass}>
              Volver
            </button>
          ) : (
            <button type="button" onClick={onClose} disabled={busy !== null} className={internalButtonClass}>
              Cancelar
            </button>
          )}
          {target && !preview ? (
            <button type="button" onClick={() => void askPreview()} disabled={!mayPreview || busy !== null}
              className={internalPrimaryButtonClass}>
              {busy === "preview" ? "Consultando…" : "Ver qué se hará"}
            </button>
          ) : null}
          {preview && confirmable ? (
            <button type="button" onClick={() => void confirm()} disabled={!typedMatches || busy !== null}
              className={internalPrimaryButtonClass}>
              {busy === "create" ? "Registrando…" : preview.via_summary ? BOLETA_NOTE_EMIT : EMIT_LABEL[preview.mechanism]}
            </button>
          ) : null}
          {preview && !confirmable && !attesting ? (
            <button type="button" onClick={onClose} className={internalButtonClass}>Cerrar</button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function labelOf(intent: string): string {
  return ANNULMENT_INTENTS.find((option) => option.value === intent)?.label ?? intent;
}

function PreviewSection({ preview, intentLabel, reason }: {
  preview: AnnulmentPreview;
  intentLabel: string;
  reason: string;
}) {
  const production = preview.environment === "production";
  const blocked = preview.mechanism === "blocked";
  return (
    <section aria-label="Lo que decidió el servidor" className="mt-4 space-y-4">
      <p
        className={`rounded-lg border px-3 py-2 text-xs font-bold uppercase tracking-wider ${production
          ? "border-warning-border bg-warning-surface text-foreground" : "border-bd-border bg-surface-2 text-muted"}`}
      >
        {production ? "PRODUCCIÓN — tiene efecto tributario" : "PRUEBA (BETA) — sin efecto tributario"}
      </p>

      <div className={`rounded-lg border px-4 py-3 ${blocked ? "border-danger-border bg-danger-surface" : "border-bd-border"}`}>
        <p className={labelClass}>Mecanismo</p>
        <p className={`mt-0.5 text-base font-bold ${blocked ? "text-danger" : "text-foreground"}`}>
          {preview.mechanism_label || (MECHANISM_LABELS[preview.mechanism] ?? preview.mechanism)}
        </p>
        {preview.detail ? <p className="mt-1 text-sm text-foreground/85">{preview.detail}</p> : null}
        {!blocked && preview.via_summary ? (
          <p className="mt-1 text-sm text-foreground/85">
            Se informa a SUNAT en el resumen diario de boletas; no se envía sola. Queda anulada cuando SUNAT acepte
            ese resumen.
          </p>
        ) : null}
        <p className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
          <span>Regla {preview.rule}</span>
          {blocked && preview.blocker_code ? (
            <span>Código <code className="font-mono text-foreground">{preview.blocker_code}</code></span>
          ) : null}
          {preview.note_reason_code ? <span>Motivo SUNAT (Catálogo 09) {preview.note_reason_code}</span> : null}
          {(preview.mechanism === "ra" || preview.mechanism === "rc_void") && preview.void_deadline ? (
            <span>Plazo de la baja: hasta el {preview.void_deadline}</span>
          ) : null}
        </p>
      </div>

      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
        <div>
          <dt className={labelClass}>Qué pasó</dt>
          <dd className="mt-0.5 text-foreground">{intentLabel}</dd>
        </div>
        <div>
          <dt className={labelClass}>Motivo</dt>
          <dd className="mt-0.5 break-words text-foreground">{reason}</dd>
        </div>
        {!blocked && preview.emits ? (
          <div className="sm:col-span-2">
            <dt className={labelClass}>Se emitirá</dt>
            <dd className="mt-0.5 text-foreground">{preview.emits}</dd>
          </div>
        ) : null}
      </dl>

      {!blocked ? (
        <>
          {preview.consequences.length ? (
            <div>
              <p className="text-sm font-semibold text-foreground">Lo que queda aparte (cada uno en su pantalla)</p>
              <ul className="mt-1 space-y-1.5 text-sm">
                {preview.consequences.map((item) => (
                  <li key={item.code} className="rounded-lg border border-bd-border px-3 py-2">
                    <strong className="block font-semibold text-foreground">{item.label}</strong>
                    <span className="block text-xs text-muted">{item.detail}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {preview.never.length ? (
            <div>
              <p className="text-sm font-semibold text-foreground">Lo que esta solicitud nunca hace</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm text-muted">
                {preview.never.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
          ) : null}
          {preview.email_copy ? <p className="text-xs text-muted">{preview.email_copy}</p> : null}
        </>
      ) : (
        <p className="text-sm text-muted">
          No se envía nada a SUNAT y no se gasta ningún número. Resuelva lo indicado y vuelva a solicitarlo.
        </p>
      )}
    </section>
  );
}
