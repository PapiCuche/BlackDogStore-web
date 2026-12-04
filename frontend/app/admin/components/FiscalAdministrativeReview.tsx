"use client";

/**
 * SUNAT 1033 — la revisión administrativa de un comprobante (docs/adr-fiscal-1033-review.md).
 *
 * SUNAT respondió 1033: tiene ESTE número registrado con OTROS datos. El
 * comprobante sigue sin veredicto, no se reenvía y la venta sigue bloqueada.
 * Aquí sólo se deja constancia de que el MASTER lo revisó con el contador: qué
 * se vio en el portal de SUNAT, qué se concluyó y con qué evidencia.
 *
 * NO ES UN VEREDICTO FISCAL. No acepta ni rechaza, no cambia el estado, no
 * reenvía y no libera el número. Sólo se añade: corregir es registrar otra
 * revisión que nombra a la anterior.
 *
 * EL SERVIDOR MANDA: `can_record` y `can_download_evidence` llegan de la API, que
 * vuelve a comprobar que quien llama es el MASTER.
 */

import { useEffect, useId, useState } from "react";
import {
  AdministrativeReviewRefused,
  downloadReviewEvidence,
  fetchAdministrativeReviews,
  recordAdministrativeReview,
  type AdministrativeReviewList,
  type AdministrativeReviewOutcome,
} from "../../lib/fiscal-review";

type Props = {
  document: { id: number; identifier: string; registered_with_other_data?: boolean };
};

const FIELD = "w-full rounded-lg border border-bd-border bg-surface px-3 py-2 text-sm text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-foreground";
const LABEL = "mb-1 block text-xs font-semibold text-foreground";

const EMPTY = {
  outcome: "" as AdministrativeReviewOutcome | "",
  accountant_name: "",
  accountant_registration: "",
  portal_result: "",
  notes: "",
  corrects: "",
  confirm: "",
};

function when(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("es-PE", { dateStyle: "short", timeStyle: "short" });
}

function size(bytes: number): string {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function FiscalAdministrativeReview({ document }: Props) {
  const applies = Boolean(document.registered_with_other_data);
  const [listing, setListing] = useState<AdministrativeReviewList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<string | null>(null);
  const id = useId();
  const formId = `${id}-form`;

  useEffect(() => {
    if (!applies) return;
    let cancelled = false;
    void (async () => {
      try {
        const found = await fetchAdministrativeReviews(document.id);
        if (cancelled) return;
        if (typeof found?.summary?.text !== "string"
          || (found.reviews !== undefined && !Array.isArray(found.reviews))) {
          throw new Error("No se pudo leer la revisión administrativa.");
        }
        setListing(found);
        setLoadError(null);
      } catch (err) {
        if (!cancelled) setLoadError(err instanceof Error ? err.message : "No se pudo consultar la revisión administrativa.");
      }
    })();
    return () => { cancelled = true; };
  }, [applies, document.id, tick]);

  if (!applies) return null;

  const confirmed = form.confirm.trim() === document.identifier;
  const update = (name: keyof typeof EMPTY) => (event: { target: { value: string } }) =>
    setForm((current) => ({ ...current, [name]: event.target.value }));

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (busy || !confirmed) return;
    setBusy(true);
    setError(null);
    setFieldErrors({});
    setSaved(null);
    try {
      const review = await recordAdministrativeReview(document.id, {
        confirm: form.confirm.trim(),
        outcome: form.outcome,
        accountant_name: form.accountant_name,
        accountant_registration: form.accountant_registration,
        portal_result: form.portal_result,
        notes: form.notes,
        corrects: form.corrects ? Number(form.corrects) : null,
        evidence: files,
      });
      setSaved(`Revisión ${review.sequence} registrada. El comprobante sigue igual: sin veredicto y sin reenvío.`);
      setForm(EMPTY);
      setFiles([]);
      setOpen(false);
      setTick((value) => value + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo registrar la revisión administrativa.");
      if (err instanceof AdministrativeReviewRefused) setFieldErrors(err.errors);
    } finally {
      setBusy(false);
    }
  }

  async function download(evidenceId: number) {
    setError(null);
    try {
      await downloadReviewEvidence(document.id, evidenceId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo descargar la evidencia.");
    }
  }

  const fieldError = (name: string) => fieldErrors[name]
    ? <p id={`${id}-${name}-error`} className="mt-1 text-xs text-danger">{fieldErrors[name]}</p> : null;
  const described = (name: string) => (fieldErrors[name] ? `${id}-${name}-error` : undefined);

  return (
    <section aria-labelledby={`${id}-title`} className="mb-4 rounded-lg border border-bd-border bg-surface-2 px-4 py-3"
      data-testid="fiscal-administrative-review">
      <h3 id={`${id}-title`} className="text-sm font-semibold text-foreground">Revisión administrativa (1033)</h3>
      <p className="mt-1 text-xs leading-relaxed text-muted">
        {listing?.notice
          ?? "La revisión administrativa no es una aceptación ni un rechazo ante SUNAT. No cambia el estado del comprobante, no lo reenvía y no libera su número."}
      </p>

      {loadError ? <p className="mt-2 text-sm text-danger">{loadError}</p> : null}
      {saved ? <p role="status" className="mt-2 text-sm text-foreground">{saved}</p> : null}
      {error && !open ? <p role="alert" className="mt-2 text-sm text-danger">{error}</p> : null}

      {/* P3: whoever is not the MASTER receives only the summary; the server never sends them the history. */}
      {listing && !listing.reviews ? (
        <p className="mt-2 text-sm font-medium text-foreground" data-testid="fiscal-review-summary">{listing.summary.text}</p>
      ) : null}

      {listing?.reviews?.length ? (
        <ol className="mt-3 space-y-3">
          {listing.reviews.map((review) => (
            <li key={review.id} className="rounded-lg border border-bd-border bg-surface px-3 py-2">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <span className="text-xs font-semibold uppercase tracking-widest text-muted">Revisión {review.sequence}</span>
                <span className="text-xs text-muted">{when(review.created_at)} · {review.reviewed_by}</span>
              </div>
              <p className="mt-1 text-sm font-medium text-foreground">{review.outcome_label}</p>
              {review.corrects_sequence ? (
                <p className="text-xs text-muted">Corrige la revisión {review.corrects_sequence}.</p>
              ) : null}
              <dl className="mt-2 grid gap-y-1 text-sm">
                <div>
                  <dt className="inline text-xs font-semibold text-muted">Contador: </dt>
                  <dd className="inline break-words text-foreground/85">
                    {review.accountant_name}{review.accountant_registration ? ` · ${review.accountant_registration}` : ""}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold text-muted">Verificado en el portal de SUNAT</dt>
                  <dd className="whitespace-pre-line break-words text-foreground/85">{review.portal_result}</dd>
                </div>
                {review.notes ? (
                  <div>
                    <dt className="text-xs font-semibold text-muted">Notas</dt>
                    <dd className="whitespace-pre-line break-words text-foreground/85">{review.notes}</dd>
                  </div>
                ) : null}
                <div>
                  <dt className="inline text-xs font-semibold text-muted">Estado del comprobante al revisar: </dt>
                  <dd className="inline text-foreground/85">{review.document_status_label}</dd>
                </div>
              </dl>
              {review.evidence.length ? (
                <div className="mt-2 flex flex-wrap gap-2">
                  {review.evidence.map((item, index) => listing.can_download_evidence ? (
                    <button key={item.id} type="button" onClick={() => void download(item.id)}
                      className="rounded-lg border border-bd-border px-3 py-1 text-xs text-foreground transition hover:bg-surface-2">
                      Descargar evidencia {index + 1} ({item.mime_type === "application/pdf" ? "PDF" : "imagen"}, {size(item.byte_size)})
                    </button>
                  ) : (
                    <span key={item.id} className="text-xs text-muted">
                      Evidencia {index + 1} ({item.mime_type === "application/pdf" ? "PDF" : "imagen"}, {size(item.byte_size)})
                    </span>
                  ))}
                </div>
              ) : null}
            </li>
          ))}
        </ol>
      ) : listing?.reviews ? (
        <p className="mt-2 text-sm text-muted">Todavía no hay revisiones administrativas de este comprobante.</p>
      ) : null}

      {listing?.can_record && !open ? (
        <button type="button" aria-expanded={false} aria-controls={formId} onClick={() => { setOpen(true); setSaved(null); }}
          className="mt-3 rounded-lg border border-bd-border px-4 py-2 text-sm font-semibold text-foreground transition hover:bg-surface">
          Registrar revisión administrativa (1033)
        </button>
      ) : null}

      {listing?.can_record && open ? (
        <form id={formId} onSubmit={(event) => void submit(event)} className="mt-3 space-y-3" noValidate>
          <p className="text-xs leading-relaxed text-foreground">
            Sólo deja constancia de lo que el contador verificó. El comprobante no se acepta, no se rechaza, no se
            reenvía y su número no queda libre.
          </p>
          <fieldset aria-describedby={described("outcome")}>
            <legend className={LABEL}>Resultado de la verificación</legend>
            <div className="space-y-1">
              {(listing.outcomes ?? []).map((option) => (
                <label key={option.value} className="flex items-start gap-2 text-sm text-foreground">
                  <input type="radio" name={`${id}-outcome`} value={option.value} className="mt-1"
                    checked={form.outcome === option.value} onChange={update("outcome")} />
                  <span>{option.label}</span>
                </label>
              ))}
            </div>
            {fieldError("outcome")}
          </fieldset>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor={`${id}-accountant`} className={LABEL}>Contador (nombre)</label>
              <input id={`${id}-accountant`} className={FIELD} maxLength={150} value={form.accountant_name}
                onChange={update("accountant_name")} aria-describedby={described("accountant_name")} />
              {fieldError("accountant_name")}
            </div>
            <div>
              <label htmlFor={`${id}-registration`} className={LABEL}>Matrícula o registro (opcional)</label>
              <input id={`${id}-registration`} className={FIELD} maxLength={60} value={form.accountant_registration}
                onChange={update("accountant_registration")} aria-describedby={described("accountant_registration")} />
              {fieldError("accountant_registration")}
            </div>
          </div>
          <div>
            <label htmlFor={`${id}-portal`} className={LABEL}>
              Qué se verificó en el portal de SUNAT (consulta de validez)
            </label>
            <textarea id={`${id}-portal`} className={FIELD} rows={3} maxLength={2000} value={form.portal_result}
              onChange={update("portal_result")} aria-describedby={described("portal_result")} />
            {fieldError("portal_result")}
          </div>
          <div>
            <label htmlFor={`${id}-notes`} className={LABEL}>Notas (opcional)</label>
            <textarea id={`${id}-notes`} className={FIELD} rows={2} maxLength={2000} value={form.notes}
              onChange={update("notes")} aria-describedby={described("notes")} />
            {fieldError("notes")}
          </div>
          {listing.reviews?.length ? (
            <div>
              <label htmlFor={`${id}-corrects`} className={LABEL}>Corrige a</label>
              <select id={`${id}-corrects`} className={FIELD} value={form.corrects} onChange={update("corrects")}
                aria-describedby={described("corrects")}>
                <option value="">Ninguna (revisión nueva)</option>
                {listing.reviews.map((review) => (
                  <option key={review.id} value={String(review.id)}>Revisión {review.sequence} · {review.outcome_label}</option>
                ))}
              </select>
              {fieldError("corrects")}
            </div>
          ) : null}
          <div>
            <label htmlFor={`${id}-evidence`} className={LABEL}>Evidencias (opcional: hasta 3 PDF o imágenes de 5 MB)</label>
            <input id={`${id}-evidence`} type="file" multiple accept="application/pdf,image/png,image/jpeg,image/webp"
              className="block w-full text-sm text-foreground" aria-describedby={described("evidence")}
              onChange={(event) => setFiles(Array.from(event.target.files ?? []))} />
            {fieldError("evidence")}
          </div>
          <div>
            <label htmlFor={`${id}-confirm`} className={LABEL}>
              Escribe {document.identifier} para confirmar
            </label>
            <input id={`${id}-confirm`} className={`${FIELD} font-mono`} autoComplete="off" value={form.confirm}
              onChange={update("confirm")} aria-describedby={described("confirm")} />
            {fieldError("confirm")}
          </div>
          {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
          <div className="flex flex-wrap gap-2">
            <button type="submit" disabled={!confirmed || busy}
              className="rounded-lg bg-foreground px-4 py-2 text-sm font-semibold text-background transition hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-40">
              {busy ? "Guardando…" : "Guardar revisión administrativa"}
            </button>
            <button type="button" disabled={busy}
              onClick={() => { setOpen(false); setError(null); setFieldErrors({}); }}
              className="rounded-lg border border-bd-border px-4 py-2 text-sm text-foreground transition hover:bg-surface disabled:opacity-40">
              Cancelar
            </button>
          </div>
        </form>
      ) : null}
    </section>
  );
}
