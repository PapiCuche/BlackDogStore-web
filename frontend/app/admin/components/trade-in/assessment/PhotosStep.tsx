"use client";

/**
 * TRADE-IN V2 · paso 8 · Fotografías (docs/adr-trade-in-v2-cotizador.md §3.4, §6; slice F).
 *
 * The shots the server asks for (front, back, edges, screen on, and damage evidence when an answer reports damage),
 * each taken with the phone's camera (`capture="environment"`) or chosen from a file. The phone reduces the photo
 * before sending it (`prepareTradeInPhoto`); the server decodes it, strips every metadata (no EXIF, no GPS) and keeps
 * it PRIVATELY: the thumbnails are served by this API to staff who may read the assessment, never publicly.
 *
 * The identification shot (the IMEI screen) is listed and locked: no photo that may show an identifier is kept until
 * the owner decides D6. A shot is withdrawn with a reason (its hash stays: what was valued). Nothing is computed here.
 */
import { useCallback, useEffect, useId, useState } from "react";
import {
  fetchAssessment,
  fetchAssessmentPhotos,
  removeAssessmentPhoto,
  uploadAssessmentPhoto,
  type Assessment,
  type AssessmentPhoto,
  type AssessmentPhotos,
  type PhotoView,
} from "../../../lib/trade-in-assessment-api";
import { prepareTradeInPhoto } from "../../../lib/trade-in-photo-prepare";
import { errorMessage } from "../../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { Badge, DecisionForm } from "../trade-in-ui";

export const SHOT_LABELS: Record<PhotoView, string> = {
  front: "Frente",
  back: "Posterior",
  edges: "Bordes",
  screen_on: "Pantalla encendida",
  damage: "Evidencia de daño",
  identity: "Identificación (IMEI)",
};

const ACCEPT = "image/jpeg,image/png,image/webp,image/heic,image/heif";

function ShotCard({ view, photos, required, editable, busy, onFile, onRemove }: {
  view: PhotoView;
  photos: AssessmentPhoto[];
  required: boolean;
  editable: boolean;
  busy: boolean;
  onFile: (view: PhotoView, file: File) => void;
  onRemove: (photo: AssessmentPhoto, reason: string) => Promise<void>;
}) {
  const id = useId();
  const [removing, setRemoving] = useState<number | null>(null);
  const taken = photos.length > 0;
  const pick = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) onFile(view, file);
  };
  return (
    <li className="space-y-3 rounded-lg border border-bd-border bg-background p-3" aria-labelledby={`${id}-title`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p id={`${id}-title`} className="text-sm font-semibold text-foreground">{SHOT_LABELS[view]}</p>
        {taken ? <Badge tone="success">Tomada</Badge> : required ? <Badge tone="warning">Falta</Badge> : <Badge tone="muted">Opcional</Badge>}
      </div>
      {photos.length ? (
        <ul className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {photos.map((photo) => (
            <li key={photo.id} className="space-y-1">
              {/* Served by this API to staff only (session cookie), never a public address. */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={photo.url} alt={`${SHOT_LABELS[view]} del equipo`} loading="lazy"
                className="aspect-square w-full rounded-md border border-bd-border object-cover" />
              {editable ? (
                removing === photo.id ? (
                  <DecisionForm confirmLabel="Retirar la foto" noteLabel="Motivo (sin identificadores)" required danger
                    onSubmit={async (reason) => { await onRemove(photo, reason); setRemoving(null); }}
                    onCancel={() => setRemoving(null)} />
                ) : (
                  <button type="button" className={internalButtonClass} disabled={busy} onClick={() => setRemoving(photo.id)}>
                    Retirar<span className="sr-only">{` la foto ${SHOT_LABELS[view]}`}</span>
                  </button>
                )
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {editable ? (
        <div className="flex flex-wrap gap-2">
          <label className={`${internalButtonClass} cursor-pointer has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-40`}>
            <input type="file" accept={ACCEPT} capture="environment" className="sr-only" disabled={busy}
              aria-label={`Tomar foto: ${SHOT_LABELS[view]}`} onChange={pick} />
            Tomar foto
          </label>
          <label className={`${internalButtonClass} cursor-pointer has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-40`}>
            <input type="file" accept={ACCEPT} className="sr-only" disabled={busy}
              aria-label={`Subir archivo: ${SHOT_LABELS[view]}`} onChange={pick} />
            Subir archivo
          </label>
        </div>
      ) : null}
    </li>
  );
}

export function PhotosStep({ assessment, onAssessment, onContinue }: {
  assessment: Assessment;
  onAssessment?: (assessment: Assessment) => void;
  onContinue: () => void;
}) {
  const [data, setData] = useState<AssessmentPhotos | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const assessmentId = assessment.id;
  const editable = assessment.actions.edit;

  const load = useCallback(async () => {
    try {
      setData(await fetchAssessmentPhotos(assessmentId));
    } catch (err) {
      setError(errorMessage(err, "No se pudieron cargar las fotos."));
    }
  }, [assessmentId]);

  useEffect(() => {
    let cancelled = false;
    fetchAssessmentPhotos(assessmentId)
      .then((next) => { if (!cancelled) setData(next); })
      .catch((err: unknown) => { if (!cancelled) setError(errorMessage(err, "No se pudieron cargar las fotos.")); });
    return () => { cancelled = true; };
  }, [assessmentId]);

  /** A photo changes what the calculation freezes: the assessment is read again (it may be back to draft). */
  const refresh = useCallback(async () => {
    await load();
    if (onAssessment) onAssessment(await fetchAssessment(assessmentId));
  }, [assessmentId, load, onAssessment]);

  async function upload(view: PhotoView, file: File) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const prepared = await prepareTradeInPhoto(file);
      await uploadAssessmentPhoto(assessmentId, prepared, view);
      setNotice(`Foto guardada: ${SHOT_LABELS[view]}.`);
      await refresh();
    } catch (err) {
      setError(errorMessage(err, "No se pudo subir la foto."));
    } finally {
      setBusy(false);
    }
  }

  async function remove(photo: AssessmentPhoto, reason: string) {
    setBusy(true);
    setError(null);
    try {
      await removeAssessmentPhoto(assessmentId, photo.id, reason);
      setNotice("Foto retirada.");
      await refresh();
    } catch (err) {
      setError(errorMessage(err, "No se pudo retirar la foto."));
    } finally {
      setBusy(false);
    }
  }

  const required = data?.required.required ?? [];
  const missing = data?.required.missing ?? [];
  const shots: PhotoView[] = ["front", "back", "edges", "screen_on", "damage"];
  const shown = shots.filter((view) => view !== "damage" || required.includes("damage")
    || (data?.results ?? []).some((photo) => photo.view === "damage"));
  return (
    <div className="space-y-4">
      <p className="text-sm text-foreground">
        {missing.length ? `Faltan ${missing.length} ${missing.length === 1 ? "foto" : "fotos"}: ${missing.map((v) => SHOT_LABELS[v]).join(", ")}.`
          : data ? "Están todas las fotos que se piden." : "Cargando fotos…"}
      </p>
      <p className="text-xs text-muted">
        Las fotos son privadas: sólo las ve el personal que puede ver esta evaluación. Se guardan sin datos de ubicación
        ni de la cámara. Que no se vea el IMEI, la serie ni datos de una persona.
      </p>
      <ul className="grid gap-3 md:grid-cols-2">
        {shown.map((view) => (
          <ShotCard key={view} view={view} required={required.includes(view)} editable={editable} busy={busy}
            photos={(data?.results ?? []).filter((photo) => photo.view === view)}
            onFile={(shot, file) => void upload(shot, file)} onRemove={remove} />
        ))}
        <li className="space-y-1 rounded-lg border border-dashed border-bd-border p-3" data-identity-shot>
          <p className="text-sm font-semibold text-foreground">{SHOT_LABELS.identity}</p>
          <p className="text-xs text-muted">Bloqueada: una foto que muestre el IMEI no se guarda hasta que la empresa decida cómo conservarla.</p>
          <button type="button" className={internalButtonClass} disabled>Tomar foto</button>
        </li>
      </ul>
      {notice ? <p role="status" className="text-sm text-success">{notice}</p> : null}
      {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
      <button type="button" className={internalPrimaryButtonClass} disabled={busy} onClick={onContinue}>Continuar</button>
    </div>
  );
}
