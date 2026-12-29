"use client";

/**
 * El comprobante electrónico de una venta. NO es la nota de venta interna.
 *
 * Son dos documentos distintos y por eso son dos bloques distintos. La nota
 * interna lleva impreso que no vale ante SUNAT; este panel consulta boletas y
 * facturas del circuito BETA y conserva el estado real de cada documento.
 *
 * EL BACKEND MANDA
 * ----------------
 * Los botones se muestran según `can_submit`, `can_retry`, `can_reconcile` y `can_download_pdf`,
 * que vienen en la respuesta. Eso es cortesía, no seguridad: cada acción vuelve
 * a comprobarse en el servidor, y ocultar un botón nunca impidió que alguien
 * llame a la ruta.
 *
 * ANTES DE PREPARAR SE MUESTRA QUÉ SE EMITIRÍA (SUNAT C3b · D1). Empresa y RUC,
 * ambiente (BETA o PRODUCCIÓN), tipo, serie y si se puede emitir ahora. En BETA
 * se dice que no tiene validez tributaria; en PRODUCCIÓN la emisión real se
 * confirma expresamente. Se manda el ambiente mostrado y el servidor lo vuelve a
 * comprobar: si cambió, no emite nada (409) y aquí se vuelve a mostrar.
 *
 * NO SE DICE «ACEPTADA» SIN CONSTANCIA. El estado que se pinta es el que manda
 * el backend, que sólo lo marca aceptado cuando hay CDR persistida.
 */

import Link from "next/link";
import { useEffect, useId, useState } from "react";
import {
  downloadFiscalArtifact,
  fetchFiscalDocument,
  fetchFiscalIssueContext,
  FiscalIssueRefused,
  issueFiscalDocument,
  reconcileFiscalDocument,
  submitFiscalDocument,
  type FiscalDocument,
  type FiscalIssueContext,
} from "../../lib/fiscal";
import { annulmentHref, type AnnulmentRequest } from "../../lib/fiscal-annulments";
import { FiscalAdministrativeReview } from "./FiscalAdministrativeReview";
import { AnnulmentRequestDialog } from "./fiscal-annulments/AnnulmentRequestDialog";

type Props = {
  orderId: number;
  /** Sólo se emite comprobante de una venta pagada. */
  isPaid: boolean;
  /** Tipos fiscales soportados: `factura` y `boleta`. */
  receiptType: string;
  canIssue?: boolean;
  /**
   * FISCAL-ANNUL-01 · PR-3: `sales.fiscal.annul`. Ofrece «Solicitar anulación o ajuste» sobre el comprobante de
   * esta venta; el mecanismo lo decide el servidor en la vista previa.
   */
  canAnnul?: boolean;
};

/** Colores por estado. Un rechazo tiene que verse como un rechazo. */
const TONE: Record<string, string> = {
  accepted: "text-success",
  accepted_observed: "text-warning",
  rejected: "text-danger",
  submission_error: "text-warning",
  submission_unknown: "text-warning",
};

/** FISCAL-BOLETA-STATE: el tono de la frase «dónde está la boleta ante SUNAT». */
const SUNAT_TONE: Record<string, string> = {
  ok: "border-success-border bg-success-surface text-success",
  info: "border-info-border bg-info-surface text-info",
  warn: "border-warning-border bg-warning-surface text-warning",
};

/**
 * Lo que contestó una consulta que NO cambió el estado. Un veredicto (aceptado,
 * rechazado) ya se ve en el estado; esto cubre el resto, sin códigos internos.
 */
const RECONCILE_NOTICE: Record<string, string> = {
  not_available:
    "SUNAT todavía no entrega la constancia de este comprobante. No se reenvía: vuelva a consultar más tarde.",
  transport_error:
    "No hubo respuesta de SUNAT al consultar. No se reenvía: vuelva a consultar más tarde.",
  unknown_response:
    "SUNAT respondió algo que no se pudo interpretar. No se reenvía: vuelva a consultar más tarde.",
  auth_failed:
    "SUNAT rechazó el usuario o la Clave SOL. No se envió nada: corrija las credenciales en Configuración › Credenciales SUNAT y vuelva a consultar.",
  cdr_unreadable:
    "La constancia que entregó SUNAT no se pudo leer. No se reenvía: vuelva a consultar más tarde.",
  cdr_mismatch:
    "La constancia que entregó SUNAT no corresponde a este comprobante. No se aplicó; vuelva a consultar más tarde.",
  cdr_inconclusive:
    "La constancia que entregó SUNAT no cierra el envío. No se reenvía: vuelva a consultar más tarde.",
  content_unverified:
    "SUNAT tiene este número registrado con otros datos y su constancia no prueba que corresponda a este comprobante. No se aplicó nada: revíselo con el contador.",
  reconciliation_conflict:
    "SUNAT informa un resultado distinto del ya registrado. No se cambió nada: revíselo con el contador.",
};

export function FiscalDocumentPanel({ orderId, isPaid, receiptType, canIssue = false, canAnnul = false }: Props) {
  const [asking, setAsking] = useState(false);
  const [requested, setRequested] = useState<AnnulmentRequest | null>(null);
  const [document, setDocument] = useState<FiscalDocument | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  // D1: what «Preparar» would issue, read before it is done; and the explicit confirmation of a real emission.
  const [issueContext, setIssueContext] = useState<FiscalIssueContext | null>(null);
  const [contextError, setContextError] = useState<string | null>(null);
  const [contextTick, setContextTick] = useState(0);
  const [confirmed, setConfirmed] = useState(false);
  const confirmId = useId();
  const needsContext = canIssue && isPaid && !loading && !loadFailed && !document;

  useEffect(() => {
    if (!needsContext) return;
    let cancelled = false;
    void (async () => {
      try {
        const found = await fetchFiscalIssueContext(orderId);
        if (cancelled) return;
        if (found.document) {
          // Somebody else prepared it meanwhile: show THAT document (it keeps its environment), not a dead button.
          const existing = await fetchFiscalDocument(orderId);
          if (!cancelled && existing) { setDocument(existing); return; }
        }
        if (!cancelled) { setIssueContext(found); setContextError(null); }
      } catch (err) {
        if (!cancelled) {
          setIssueContext(null);
          setContextError(err instanceof Error ? err.message : "No se pudo consultar qué se emitiría.");
        }
      }
    })();
    return () => { cancelled = true; };
  }, [orderId, needsContext, contextTick]);

  async function prepare() {
    if (busy) return;
    if (document) {
      // Signing the document that already exists: it keeps its environment and its number.
      await run("issue", () => issueFiscalDocument(orderId));
      return;
    }
    if (!issueContext) return;
    setBusy("issue");
    setError(null);
    try {
      setDocument(await issueFiscalDocument(orderId, {
        expected_environment: issueContext.environment,
        ...(issueContext.requires_confirmation ? { confirm_real_emission: confirmed } : {}),
      }));
    } catch (err) {
      if (err instanceof FiscalIssueRefused) {
        // Nothing was issued. What the server operates now is read again and confirmed again; the stale context
        // leaves the screen at once, so a quick second click cannot send it again.
        setConfirmed(false);
        setIssueContext(null);
        setContextTick((tick) => tick + 1);
        // C3b: a document of another environment already exists — the server names it, and the context read
        // again shows THAT document instead of «Preparar».
        setError(err.document
          ? `Esta venta ya tiene el comprobante ${err.document.identifier} de ${err.document.environment === "production" ? "PRODUCCIÓN" : "BETA"}: no se emitió ni se firmó nada bajo tu confirmación.`
          : err.code === "environment_changed"
            ? `El ambiente de SUNAT cambió y no se emitió nada: ahora es ${err.environment === "production" ? "PRODUCCIÓN" : "BETA"}. Revisa los datos y vuelve a confirmar.`
            : err.message);
      } else {
        setError(err instanceof Error ? err.message : "No se pudo completar la acción.");
      }
    } finally {
      setBusy(null);
    }
  }

  const mayPrepare = document
    ? true
    : Boolean(issueContext?.can_issue && (!issueContext.requires_confirmation || confirmed));
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    // La carga vive DENTRO del efecto y con bandera de cancelación: así el
    // `setState` es inequívocamente asíncrono —la regla de React no puede
    // probarlo si se esconde tras un `useCallback`— y una respuesta que llega
    // tras desmontar el panel no intenta pintar nada.
    let cancelled = false;
    void (async () => {
      try {
        const found = await fetchFiscalDocument(orderId);
        if (!cancelled) setDocument(found);
      } catch (err) {
        // fetchFiscalDocument convierte la ausencia en null. Otros errores
        // deben mostrarse y no habilitar una emisión basada en datos incompletos.
        if (!cancelled) {
          setLoadFailed(true);
          setError(err instanceof Error ? err.message : "No se pudo consultar el comprobante.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [orderId]);

  async function run(label: string, action: () => Promise<FiscalDocument>) {
    if (busy) return;
    setBusy(label);
    setError(null);
    setNotice(null);
    try {
      const next = await action();
      setDocument(next);
      setNotice(next.reconcile_action ? RECONCILE_NOTICE[next.reconcile_action] ?? null : null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo completar la acción.");
    } finally {
      setBusy(null);
    }
  }

  async function download(kind: "pdf" | "ticket" | "xml" | "cdr") {
    if (!document || busy) return;
    setBusy(kind);
    setError(null);
    try {
      await downloadFiscalArtifact(document.id, kind);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo descargar el archivo.");
    } finally {
      setBusy(null);
    }
  }

  // La boleta se firma aquí y se informa por el Resumen Diario existente.
  if (!["factura", "boleta"].includes(receiptType)) return null;

  return (
    <section className="rounded-xl border border-bd-border bg-surface p-6">
      <h2 className="mb-1 text-sm font-semibold text-foreground">
        Comprobante electrónico
      </h2>
      <p className="mb-4 text-xs text-muted">
        {receiptType === "factura" ? "Factura" : "Boleta"} solicitada.
      </p>
      {receiptType === "boleta" ? <p className="mb-4 text-xs text-muted">
        En producción, las boletas se informan solas a SUNAT cada noche (23:30) en el Resumen Diario: no hace falta enviarlas a mano.
      </p> : null}

      {!isPaid ? (
        <p className="text-sm text-muted">
          Sólo se emite comprobante de una venta pagada. El comprobante no es
          autoridad del pago.
        </p>
      ) : loading ? (
        <div className="flex items-center gap-3 text-sm text-muted">
          <div className="h-4 w-4 animate-spin rounded-full border-2 border-bd-border border-t-transparent" />
          Cargando…
        </div>
      ) : (
        <>
          {/*
            FISCAL-BOLETA-STATE. Una boleta queda «Firmado» para siempre: lo que dice si SUNAT ya la conoce es su
            Resumen Diario. La frase viene del backend, que no promete lo que la pasada de las 23:30 no hará.
          */}
          {document?.sunat_state_label ? (
            <p data-testid="fiscal-sunat-state" data-tone={document.sunat_state_tone ?? "info"}
              className={`mb-4 rounded-lg border px-4 py-3 text-sm font-medium ${
                SUNAT_TONE[document.sunat_state_tone ?? "info"] ?? SUNAT_TONE.info}`}>
              {document.sunat_state_label}
            </p>
          ) : null}

          {document ? (
            <dl className="mb-4 grid gap-x-6 gap-y-2 sm:grid-cols-2">
              <div>
                <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                  Número
                </dt>
                <dd className="mt-0.5 font-mono text-sm text-foreground">
                  {document.identifier}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                  Estado
                </dt>
                <dd
                  className={`mt-0.5 text-sm font-medium ${
                    TONE[document.status] ?? "text-foreground/85"
                  }`}
                >
                  {document.status_label}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                  Ambiente
                </dt>
                <dd className="mt-0.5 text-sm text-foreground/85">
                  {document.environment_label}
                </dd>
              </div>
              <div>
                <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                  Total
                </dt>
                <dd className="mt-0.5 text-sm tabular-nums text-foreground/85">
                  {document.currency} {document.total}
                </dd>
              </div>
              {document.response_message ? (
                <div className="sm:col-span-2">
                  <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                    Respuesta de SUNAT
                  </dt>
                  <dd className="mt-0.5 break-words text-sm text-foreground/85">
                    {document.response_code ? `${document.response_code} · ` : ""}
                    {document.response_message}
                  </dd>
                </div>
              ) : null}
            </dl>
          ) : (
            <p className="mb-4 text-sm text-muted">
              Esta venta todavía no tiene comprobante electrónico.
            </p>
          )}

          {needsContext && issueContext ? (
            <section aria-label="Qué se emitiría" data-testid="fiscal-issue-context"
              className={`mb-4 rounded-lg border px-4 py-3 ${issueContext.environment === "production"
                ? "border-warning-border bg-warning-surface" : "border-bd-border bg-surface-2"}`}>
              <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">Emisor (razón social)</dt>
                  <dd className="mt-0.5 text-sm text-foreground">
                    {issueContext.company.legal_name}
                    {issueContext.company.name && issueContext.company.name !== issueContext.company.legal_name
                      ? <span className="block text-xs text-muted">{issueContext.company.name}</span> : null}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">RUC</dt>
                  <dd className="mt-0.5 font-mono text-sm text-foreground">{issueContext.company.tax_id || "—"}</dd>
                </div>
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">Ambiente SUNAT</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-foreground">{issueContext.environment_label || "—"}</dd>
                </div>
                <div>
                  <dt className="text-[11px] font-semibold uppercase tracking-widest text-muted">Documento</dt>
                  <dd className="mt-0.5 text-sm text-foreground">
                    {issueContext.document_label || "—"}{issueContext.series ? ` · serie ${issueContext.series}` : ""}
                  </dd>
                </div>
              </dl>
              {issueContext.environment_notice ? (
                <p className="mt-3 text-sm text-foreground">{issueContext.environment_notice}</p>
              ) : null}
              {issueContext.problems.length ? (
                <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-danger">
                  {issueContext.problems.map((problem) => <li key={problem}>{problem}</li>)}
                </ul>
              ) : (
                <p className="mt-3 text-xs text-muted">Habilitado para emitir.</p>
              )}
              {issueContext.requires_confirmation && issueContext.can_issue ? (
                <label htmlFor={confirmId} className="mt-3 flex items-start gap-2 text-sm font-medium text-foreground">
                  <input id={confirmId} type="checkbox" className="mt-1" checked={confirmed}
                    onChange={(event) => setConfirmed(event.target.checked)} />
                  <span>
                    Confirmo la emisión REAL ante SUNAT (producción) de esta {issueContext.document_label.toLowerCase() || "venta"}
                    {" "}a nombre de {issueContext.company.legal_name}, RUC {issueContext.company.tax_id}. No se puede deshacer.
                  </span>
                </label>
              ) : null}
            </section>
          ) : null}
          {needsContext && contextError ? (
            <p className="mb-4 text-sm text-danger">{contextError}</p>
          ) : null}

          {/*
            G5. UN ENVÍO INCIERTO NO SE REENVÍA. SUNAT pudo haberlo registrado: la
            única salida es consultar su constancia. No hay «confirmar que no llegó»:
            una respuesta incierta nunca se trata como un rechazo confirmado.
          */}
          {document?.submission_uncertain ? (
            <p className="mb-4 text-xs leading-relaxed text-muted">
              El último envío quedó con resultado incierto: SUNAT pudo haberlo recibido. No se reenvía;
              se consulta su constancia en SUNAT.
            </p>
          ) : null}

          {/* Con veredicto (una constancia que probó NUESTRO contenido), el aviso ya no aplica. */}
          {document?.registered_with_other_data &&
          !["accepted", "accepted_observed", "rejected"].includes(document.status) ? (
            <div className="mb-4 rounded-lg border border-danger-border bg-danger-surface px-4 py-3">
              <p className="text-sm text-danger">
                SUNAT indicó que este número ya está registrado con otros datos (código 1033). Ningún resultado
                se aplica de forma automática: revíselo con el contador antes de cualquier acción.
              </p>
            </div>
          ) : null}

          {/*
            SUNAT 1033: la revisión administrativa (sólo el MASTER registra). Es constancia,
            no veredicto: no cambia el estado, no reenvía y no libera el número. Se muestra
            también con veredicto, para que el historial no desaparezca.
          */}
          {document?.registered_with_other_data ? <FiscalAdministrativeReview document={document} /> : null}

          {notice ? (
            <div className="mb-4 rounded-lg border border-bd-border bg-surface-2 px-4 py-3">
              <p className="text-sm text-foreground/85">{notice}</p>
            </div>
          ) : null}

          {error ? (
            <div className="mb-4 rounded-lg border border-danger-border bg-danger-surface px-4 py-3">
              <p className="text-sm text-danger">{error}</p>
            </div>
          ) : null}

          <div className="flex flex-wrap gap-2">
            {canIssue && (!document || !document.has_xml) && !loadFailed ? (
              <button
                type="button"
                onClick={() => void prepare()}
                disabled={busy !== null || !mayPrepare}
                className="rounded-lg bg-foreground px-4 py-2 text-sm font-semibold text-background transition hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy === "issue" ? "Preparando…" : document ? "Firmar comprobante" : `Preparar ${receiptType}`}
              </button>
            ) : null}

            {canIssue && receiptType === "factura" && document?.can_submit && document.has_xml ? (
              <button
                type="button"
                onClick={() =>
                  void run("submit", () => submitFiscalDocument(document.id))
                }
                disabled={busy !== null}
                className="rounded-lg bg-foreground px-4 py-2 text-sm font-semibold text-background transition hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy === "submit" ? "Enviando…" : "Enviar a SUNAT"}
              </button>
            ) : null}

            {/*
              REINTENTAR, no «emitir otra vez»: es el MISMO comprobante, con su
              misma serie y su mismo correlativo. Que el botón lo diga evita que
              alguien crea que está creando uno nuevo.
            */}
            {canIssue && receiptType === "factura" && document?.can_retry ? (
              <button
                type="button"
                onClick={() =>
                  void run("retry", () => submitFiscalDocument(document.id))
                }
                disabled={busy !== null}
                className="rounded-lg bg-foreground px-4 py-2 text-sm font-semibold text-background transition hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy === "retry" ? "Reintentando…" : "Reintentar el mismo comprobante"}
              </button>
            ) : null}

            {canIssue && document?.can_reconcile ? (
              <button
                type="button"
                onClick={() =>
                  void run("reconcile", () => reconcileFiscalDocument(document.id))
                }
                disabled={busy !== null}
                className="rounded-lg bg-foreground px-4 py-2 text-sm font-semibold text-background transition hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy === "reconcile" ? "Consultando…" : "Consultar constancia en SUNAT"}
              </button>
            ) : null}

            {document?.can_download_pdf ? (
              <>
                <button
                  type="button"
                  onClick={() => void download("pdf")}
                  disabled={busy !== null}
                  className="rounded-lg border border-bd-border px-4 py-2 text-sm text-foreground transition hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {busy === "pdf" ? "Generando…" : "PDF A4"}
                </button>
                <button
                  type="button"
                  onClick={() => void download("ticket")}
                  disabled={busy !== null}
                  className="rounded-lg border border-bd-border px-4 py-2 text-sm text-foreground transition hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {busy === "ticket" ? "Generando…" : "Ticket 80 mm"}
                </button>
              </>
            ) : null}

            {document?.has_xml ? (
              <button
                type="button"
                onClick={() => void download("xml")}
                disabled={busy !== null}
                className="rounded-lg border border-bd-border px-4 py-2 text-sm text-muted transition hover:bg-surface-2 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
              >
                XML
              </button>
            ) : null}

            {document?.has_cdr ? (
              <button
                type="button"
                onClick={() => void download("cdr")}
                disabled={busy !== null}
                className="rounded-lg border border-bd-border px-4 py-2 text-sm text-muted transition hover:bg-surface-2 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
              >
                CDR
              </button>
            ) : null}

            {/*
              FISCAL-ANNUL-01 · PR-3. Nunca «Eliminar»: un comprobante emitido no se borra. El servidor decide en la
              vista previa si corresponde una baja, una nota de crédito o un bloqueo con su motivo.
            */}
            {canAnnul && document ? (
              <button
                type="button"
                onClick={() => { setRequested(null); setAsking(true); }}
                disabled={busy !== null}
                className="rounded-lg border border-bd-border px-4 py-2 text-sm font-semibold text-foreground transition hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-40"
              >
                Solicitar anulación o ajuste
              </button>
            ) : null}
          </div>

          {requested ? (
            <div role="status" className="mt-3 rounded-lg border border-bd-border bg-surface-2 px-4 py-3 text-sm text-foreground/85">
              Solicitud registrada ({requested.mechanism_label || requested.mechanism}).{" "}
              {requested.detail ? <span className="block text-foreground">{requested.detail}</span> : null}
              <Link href={annulmentHref(requested.id)} className="font-semibold text-foreground underline underline-offset-2">
                Ver la solicitud y su estado
              </Link>
            </div>
          ) : null}

          {asking && document ? (
            <AnnulmentRequestDialog
              document={{
                id: document.id, identifier: document.identifier, customer_legal_name: document.customer_legal_name,
                currency: document.currency, total: document.total, status_label: document.status_label,
                environment_label: document.environment_label,
              }}
              onClose={() => setAsking(false)}
              onCreated={(created) => { setAsking(false); setRequested(created); }}
            />
          ) : null}

          {/*
            UN RECHAZO ES TERMINAL PARA EL BOTÓN GENÉRICO. No se ofrece «emitir
            otra vez»: SUNAT considera usado el correlativo de un documento
            rechazado, y cada clic gastaría otro sin resolver la causa.
          */}
          {document?.status === "rejected" ? (
            <p className="mt-3 text-xs leading-relaxed text-muted">
              El comprobante fue rechazado. Corrija la causa antes de emitir uno
              nuevo: SUNAT considera usado este correlativo, así que volver a
              emitir gastaría otro número.
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}
