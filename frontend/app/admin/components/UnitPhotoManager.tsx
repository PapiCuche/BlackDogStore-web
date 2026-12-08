"use client";

/**
 * UNIT-PHOTO-02 — the real photos of ONE used device, in «Seminuevos».
 *
 * The owner's rule: a photo of a used device is a photo of THAT device — main, front, back, sides and every visible
 * defect — never a generic picture. So each photo says which side it shows (a defect says what it shows), one is the
 * primary (the one a card, a cart and an order line show first), and none reaches the shop until somebody with
 * `inventory.units.inspect` ticks «Confirmo que esta foto es de este equipo exacto». A replaced file is not the one
 * somebody confirmed: it has to be confirmed again.
 *
 * Two authorities the server checks again on every change: `inventory.adjust` uploads, orders, replaces, chooses the
 * primary and deletes (`canEdit`); `inventory.units.inspect` confirms (`canAttest`). Every change answers with the
 * whole device, so this list is always the server's.
 *
 * Reordering works with the keyboard («Subir» / «Bajar») and by dragging on a pointer device. Background removal is
 * not here: the owner approves a tool first.
 *
 * USED-DEVICES-FLOW — on a phone: «Tomar foto» opens the camera (`capture`), «Nueva foto» takes several at once; a large
 * camera photo is shrunk on the phone to the size the shop keeps (`prepareUnitPhoto`) before it is sent. A photo whose
 * side was chosen wrong is corrected in place («Cambiar lado»). «Fotos recomendadas» is a guide, never a gate: it
 * prepares the side and the text of each recommended shot and marks the ones already taken.
 */

import { useId, useRef, useState, type ChangeEvent } from "react";

import {
  UNIT_PHOTO_VIEW_TEXT, attestUnitPhoto, deleteUnitPhoto, reorderUnitPhotos, replaceUnitPhoto, updateUnitPhoto,
  uploadUnitPhoto, type StockUnit, type UnitPhoto, type UnitPhotoView,
} from "@/app/lib/stock-units";
import { prepareUnitPhoto } from "@/app/lib/unit-photo-prepare";
import { internalButtonClass, internalInputClass } from "./internal-ui";

const ACCEPT = "image/png,image/jpeg,image/webp,image/heic,image/heif";
const SMALL = "rounded-md border px-2 py-1 text-xs font-semibold disabled:opacity-40";

const message = (error: unknown, fallback: string) => (error instanceof Error ? error.message : fallback);

/**
 * USED-DEVICES-FLOW — the recommended shots of a used device, in the order the buyer reads them. A guide only: none is
 * required by the server (it asks for one confirmed photo). `alt` is the text the shot is uploaded with; the shots of
 * the side «Otra» are recognised by it.
 */
export type RecommendedShot = { key: string; label: string; view: UnitPhotoView; alt: string; hint?: string };
export const RECOMMENDED_UNIT_PHOTOS: RecommendedShot[] = [
  { key: "screen-on", label: "Frente con la pantalla encendida", view: "main", alt: "Frente con la pantalla encendida",
    hint: "Una pantalla neutra (inicio o fondo), nunca «Información» ni nada con el IMEI o datos de una persona." },
  { key: "screen-off", label: "Frente con la pantalla apagada", view: "front", alt: "Frente con la pantalla apagada",
    hint: "Con luz de lado: deja ver rayones y marcas." },
  { key: "back", label: "Reverso", view: "back", alt: "Reverso" },
  { key: "left", label: "Lateral izquierdo", view: "left", alt: "Lateral izquierdo" },
  { key: "right", label: "Lateral derecho", view: "right", alt: "Lateral derecho" },
  { key: "top", label: "Borde superior", view: "top", alt: "Borde superior" },
  { key: "bottom", label: "Borde inferior (puerto de carga)", view: "bottom", alt: "Borde inferior" },
  { key: "cameras", label: "Cámaras traseras, de cerca", view: "other", alt: "Cámaras traseras de cerca" },
  { key: "defects", label: "Cada defecto visible, de cerca", view: "defect", alt: "",
    hint: "Una foto por defecto, diciendo qué muestra. Si no tiene defectos, omítela." },
  { key: "accessories", label: "Accesorios incluidos", view: "other", alt: "Accesorios incluidos",
    hint: "Tapa la etiqueta de la caja: lleva el IMEI y la serie." },
];

const folded = (text: string | undefined) => (text ?? "").trim().toLocaleLowerCase("es");

/** Whether one recommended shot is already among the device's photos (by its side; «Otra» by its text). */
export function shotTaken(shot: RecommendedShot, photos: Pick<UnitPhoto, "view" | "alt_text">[]): boolean {
  if (shot.view === "other") return photos.some((photo) => (photo.view ?? "other") === "other" && folded(photo.alt_text) === folded(shot.alt));
  return photos.some((photo) => photo.view === shot.view);
}

/** «Frontal», «Defecto: rayón en el marco»… — the server's label, else the same rule from what it sent. */
export function unitPhotoLabel(photo: Pick<UnitPhoto, "view" | "view_label" | "defect_note">): string {
  if (photo.view_label) return photo.view_label;
  const label = UNIT_PHOTO_VIEW_TEXT[photo.view ?? "other"] ?? UNIT_PHOTO_VIEW_TEXT.other;
  return photo.view === "defect" && photo.defect_note ? `${label}: ${photo.defect_note}` : label;
}

/** Moves the item at `from` to `to`, as the order the server will be told. */
export function moved<T>(items: T[], from: number, to: number): T[] {
  if (from === to || from < 0 || to < 0 || from >= items.length || to >= items.length) return items;
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

export function UnitPhotoManager({
  unitId, photos, canEdit, canAttest, onChange,
}: {
  unitId: number;
  photos: UnitPhoto[];
  /** `inventory.adjust`: upload, order, replace, primary, delete. */
  canEdit: boolean;
  /** `inventory.units.inspect`: confirm that a photo is of this device. */
  canAttest: boolean;
  /** The server's device after each change. */
  onChange: (unit: StockUnit) => void;
}) {
  const ids = useId();
  const [files, setFiles] = useState<File[]>([]);
  const [view, setView] = useState<UnitPhotoView>("front");
  const [defectNote, setDefectNote] = useState("");
  const [alt, setAlt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dragging, setDragging] = useState<number | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const cameraInput = useRef<HTMLInputElement>(null);
  const [fixing, setFixing] = useState<{ id: number; view: UnitPhotoView; note: string } | null>(null);
  const [progress, setProgress] = useState<string | null>(null);
  const replaceInputs = useRef<Record<number, HTMLInputElement | null>>({});

  const publicCount = photos.filter((photo) => photo.public !== false).length;

  async function run(action: () => Promise<StockUnit>, fallback: string, done?: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      onChange(await action());
      if (done) setNotice(done);
      return true;
    } catch (err) {
      setError(message(err, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  }

  function choose(event: ChangeEvent<HTMLInputElement>) {
    setFiles(Array.from(event.target.files ?? []));
    setError(null);
    setNotice(null);
  }

  function clearChosen() {
    setFiles([]);
    if (fileInput.current) fileInput.current.value = "";
    if (cameraInput.current) cameraInput.current.value = "";
  }

  /**
   * Each chosen file in turn, with the same side and text; one refused file does not stop the others. Afterwards only
   * the REFUSED files stay chosen (review I1): «Subir» again retries them, never re-sends one that went up.
   */
  async function upload() {
    if (files.length === 0) return;
    if (view === "defect" && !defectNote.trim()) {
      setError("Una foto de un defecto dice qué defecto muestra.");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    const refused: string[] = [];
    const failed: File[] = [];
    let sent = 0;
    for (const [index, chosen] of files.entries()) {
      if (files.length > 1) setProgress(`Subiendo ${index + 1} de ${files.length}…`);
      try {
        const ready = await prepareUnitPhoto(chosen);
        onChange(await uploadUnitPhoto(unitId, ready, { view, defectNote: defectNote.trim(), altText: alt.trim() }));
        sent += 1;
      } catch (err) {
        failed.push(chosen);
        refused.push(files.length > 1 ? `${chosen.name}: ${message(err, "No se pudo subir la foto.")}` : message(err, "No se pudo subir la foto."));
      }
    }
    setProgress(null);
    setBusy(false);
    if (sent > 0) {
      setNotice(files.length > 1
        ? `Se subieron ${sent} de ${files.length} fotos. No se muestran en la tienda hasta que se confirme que son de este equipo.`
        : "Foto subida. No se muestra en la tienda hasta que se confirme que es de este equipo.");
    }
    clearChosen();
    if (failed.length > 0) {
      setFiles(failed);
      setError(`${refused.join(" · ")}${failed.length > 1 ? " Quedan elegidas las rechazadas." : ""}`);
    } else {
      setAlt("");
      setDefectNote("");
    }
  }

  function prepare(shot: RecommendedShot) {
    setView(shot.view);
    setAlt(shot.alt);
    if (shot.view !== "defect") setDefectNote("");
    setNotice(`Preparada: ${shot.label}. Toma la foto (o elígela) y pulsa «Subir foto».`);
    setError(null);
    cameraInput.current?.click();
  }

  async function saveSide() {
    if (!fixing) return;
    if (fixing.view === "defect" && !fixing.note.trim()) {
      setError("Una foto de un defecto dice qué defecto muestra.");
      return;
    }
    const ok = await run(
      () => updateUnitPhoto(unitId, fixing.id, { view: fixing.view, defect_note: fixing.view === "defect" ? fixing.note.trim() : "" }),
      "No se pudo cambiar el lado de la foto.",
      "Lado corregido. Si estaba confirmada, hay que confirmarla de nuevo.",
    );
    if (ok) setFixing(null);
  }

  const taken = RECOMMENDED_UNIT_PHOTOS.filter((shot) => shotTaken(shot, photos)).length;

  function reorder(from: number, to: number) {
    const next = moved(photos, from, to);
    if (next === photos) return;
    void run(() => reorderUnitPhotos(unitId, next.map((photo) => photo.id)), "No se pudo cambiar el orden.",
      "Orden guardado.");
  }

  return (
    <section aria-labelledby={`${ids}-title`} className="space-y-3 rounded-lg border border-bd-border p-3 sm:p-4">
      <h3 id={`${ids}-title`} className="text-xs font-semibold uppercase tracking-widest text-muted">
        Fotos reales del equipo ({photos.length})
      </h3>
      <p className="text-xs text-muted">
        Cada foto es de ESTE equipo: principal, frente, reverso, lados y cada defecto visible. Sólo las confirmadas se
        muestran en la tienda ({publicCount} de {photos.length}).
      </p>
      {canAttest ? (
        <p data-testid="unit-photo-privacy" className="text-xs text-muted">
          Antes de confirmar, revisa que la foto no muestre el IMEI ni el número de serie (pantalla «Información»,
          bandeja SIM, etiqueta de la caja) ni datos de una persona.
        </p>
      ) : null}

      {photos.length > 0 ? (
        <ol aria-label="Fotos del equipo, en orden" className="grid gap-3 sm:grid-cols-2">
          {photos.map((photo, index) => {
            const label = unitPhotoLabel(photo);
            const name = `foto ${index + 1} (${label})`;
            const isPublic = photo.public !== false;
            return (
              <li
                key={photo.id}
                data-testid="unit-photo"
                draggable={canEdit && !busy}
                onDragStart={() => setDragging(index)}
                onDragOver={(event) => { if (dragging !== null) event.preventDefault(); }}
                onDrop={(event) => { event.preventDefault(); if (dragging !== null) reorder(dragging, index); setDragging(null); }}
                onDragEnd={() => setDragging(null)}
                className={`flex gap-3 rounded-lg border p-2 ${dragging === index ? "border-foreground/40" : "border-bd-border"}`}
              >
                {/* eslint-disable-next-line @next/next/no-img-element -- staff preview of an uploaded file */}
                <img
                  src={photo.url}
                  alt={photo.alt_text || `Foto ${index + 1}: ${label}`}
                  className="h-20 w-20 shrink-0 rounded-md border border-bd-border bg-background object-contain"
                />
                <div className="min-w-0 flex-1 space-y-1.5 text-xs">
                  <p className="break-words font-semibold text-foreground">
                    {index + 1}. {label}
                    {photo.is_primary ? (
                      <span className="ml-1.5 rounded-full border border-bd-border px-1.5 py-0.5 text-[10px] text-muted">Principal</span>
                    ) : null}
                  </p>
                  <p data-testid="unit-photo-state" className={isPublic ? "text-success" : "text-warning"}>
                    {isPublic ? "Se muestra en la tienda" : "No se muestra en la tienda: falta confirmarla"}
                  </p>
                  {canAttest ? (
                    <label className="flex items-start gap-2 text-foreground">
                      <input
                        type="checkbox"
                        checked={Boolean(photo.attested)}
                        disabled={busy}
                        onChange={(event) => void run(
                          () => attestUnitPhoto(unitId, photo.id, event.target.checked),
                          "No se pudo guardar la confirmación.",
                          event.target.checked ? "Foto confirmada como de este equipo." : "Confirmación retirada.",
                        )}
                        className="mt-0.5 h-4 w-4"
                        aria-label={`Confirmo que la ${name} es de este equipo exacto`}
                      />
                      <span>Confirmo que esta foto es de este equipo exacto</span>
                    </label>
                  ) : photo.attested ? (
                    <p className="text-muted">Confirmada{photo.attested_by ? ` por ${photo.attested_by}` : ""}.</p>
                  ) : (
                    <p className="text-muted">La confirma quien tiene el permiso «Inspeccionar seminuevos».</p>
                  )}
                  {canEdit ? (
                    <div className="flex flex-wrap gap-1.5">
                      <button type="button" disabled={busy || index === 0} onClick={() => reorder(index, index - 1)}
                        aria-label={`Subir ${name}`} className={`${SMALL} border-bd-border text-foreground`}>Subir</button>
                      <button type="button" disabled={busy || index === photos.length - 1} onClick={() => reorder(index, index + 1)}
                        aria-label={`Bajar ${name}`} className={`${SMALL} border-bd-border text-foreground`}>Bajar</button>
                      {!photo.is_primary ? (
                        <button type="button" disabled={busy}
                          onClick={() => void run(() => updateUnitPhoto(unitId, photo.id, { is_primary: true }),
                            "No se pudo elegir la foto principal.", "Foto principal elegida.")}
                          aria-label={`Hacer principal la ${name}`} className={`${SMALL} border-bd-border text-foreground`}>
                          Hacer principal
                        </button>
                      ) : null}
                      <button type="button" disabled={busy} onClick={() => replaceInputs.current[photo.id]?.click()}
                        aria-label={`Reemplazar ${name}`} className={`${SMALL} border-bd-border text-foreground`}>Reemplazar</button>
                      <button type="button" disabled={busy}
                        onClick={() => setFixing(fixing?.id === photo.id ? null
                          : { id: photo.id, view: photo.view ?? "other", note: photo.defect_note ?? "" })}
                        aria-expanded={fixing?.id === photo.id}
                        aria-label={`Cambiar el lado de la ${name}`} className={`${SMALL} border-bd-border text-foreground`}>
                        Cambiar lado
                      </button>
                      <input
                        ref={(node) => { replaceInputs.current[photo.id] = node; }}
                        type="file"
                        accept={ACCEPT}
                        hidden
                        aria-hidden="true"
                        tabIndex={-1}
                        data-testid={`unit-photo-replace-${photo.id}`}
                        onChange={(event) => {
                          const chosen = event.target.files?.[0];
                          event.target.value = "";
                          if (chosen) {
                            void run(() => replaceUnitPhoto(unitId, photo.id, chosen), "No se pudo reemplazar la foto.",
                              "Foto reemplazada: hay que confirmarla de nuevo.");
                          }
                        }}
                      />
                      <button type="button" disabled={busy}
                        onClick={() => void run(() => deleteUnitPhoto(unitId, photo.id), "No se pudo eliminar la foto.",
                          "Foto eliminada.")}
                        aria-label={`Eliminar ${name}`} className={`${SMALL} border-danger-border text-danger`}>Eliminar</button>
                    </div>
                  ) : null}
                  {canEdit && fixing?.id === photo.id ? (
                    <div className="grid gap-1.5" data-testid="unit-photo-side-editor">
                      <label className="block text-muted">
                        Lado que muestra
                        <select value={fixing.view} disabled={busy}
                          onChange={(e) => setFixing({ ...fixing, view: e.target.value as UnitPhotoView })}
                          className={`mt-1 ${internalInputClass}`}>
                          {(Object.keys(UNIT_PHOTO_VIEW_TEXT) as UnitPhotoView[]).map((value) => (
                            <option key={value} value={value}>{UNIT_PHOTO_VIEW_TEXT[value]}</option>
                          ))}
                        </select>
                      </label>
                      {fixing.view === "defect" ? (
                        <label className="block text-muted">
                          Qué defecto muestra
                          <input value={fixing.note} maxLength={160} disabled={busy}
                            onChange={(e) => setFixing({ ...fixing, note: e.target.value })}
                            className={`mt-1 ${internalInputClass}`} />
                        </label>
                      ) : null}
                      <div className="flex gap-1.5">
                        <button type="button" disabled={busy} onClick={() => void saveSide()}
                          className={`${SMALL} border-bd-border text-foreground`}>Guardar lado</button>
                        <button type="button" disabled={busy} onClick={() => setFixing(null)}
                          className={`${SMALL} border-bd-border text-muted`}>Cancelar</button>
                      </div>
                    </div>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ol>
      ) : (
        <p className="text-xs text-muted">Sin fotos de este equipo.</p>
      )}

      {canEdit ? (
        <details data-testid="unit-photo-checklist" className="rounded-lg border border-bd-border p-2 text-xs">
          <summary className="cursor-pointer font-semibold text-foreground">
            Fotos recomendadas ({taken} de {RECOMMENDED_UNIT_PHOTOS.length}) · guía opcional
          </summary>
          <p className="mt-1.5 text-muted">
            «Preparar» deja elegidos el lado y el texto de la toma y abre la cámara; después pulsa «Subir foto». Nada de esto es obligatorio. La evidencia
            de la inspección (diagnóstico, capturas de Ajustes) no va aquí: estas fotos son públicas.
          </p>
          <ol className="mt-1.5 space-y-1.5">
            {RECOMMENDED_UNIT_PHOTOS.map((shot) => {
              const done = shotTaken(shot, photos);
              return (
                <li key={shot.key} data-testid={`unit-photo-shot-${shot.key}`} className="flex items-start gap-2">
                  <span aria-hidden="true" className={done ? "text-success" : "text-muted"}>{done ? "✓" : "○"}</span>
                  <span className="min-w-0 flex-1">
                    <span className="text-foreground">{shot.label}</span>
                    <span className="sr-only">{done ? " (hecha)" : " (falta)"}</span>
                    {shot.hint ? <span className="block text-muted">{shot.hint}</span> : null}
                  </span>
                  <button type="button" disabled={busy} onClick={() => prepare(shot)}
                    aria-label={`Preparar: ${shot.label}`} className={`${SMALL} border-bd-border text-foreground`}>
                    Preparar
                  </button>
                </li>
              );
            })}
          </ol>
        </details>
      ) : null}

      {canEdit ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-xs text-muted">
            Tomar foto
            <input ref={cameraInput} type="file" accept={ACCEPT} capture="environment" disabled={busy}
              data-testid="unit-photo-camera"
              onChange={choose} className="mt-1.5 block w-full text-sm text-foreground" />
          </label>
          <label className="block text-xs text-muted">
            Nueva foto
            <input ref={fileInput} type="file" accept={ACCEPT} multiple disabled={busy}
              onChange={choose} className="mt-1.5 block w-full text-sm text-foreground" />
          </label>
          <label className="block text-xs text-muted">
            Qué muestra
            <select value={view} disabled={busy} onChange={(e) => setView(e.target.value as UnitPhotoView)}
              className={`mt-1.5 ${internalInputClass}`}>
              {(Object.keys(UNIT_PHOTO_VIEW_TEXT) as UnitPhotoView[]).map((value) => (
                <option key={value} value={value}>{UNIT_PHOTO_VIEW_TEXT[value]}</option>
              ))}
            </select>
          </label>
          {view === "defect" ? (
            <label className="block text-xs text-muted sm:col-span-2">
              Qué defecto muestra (lo lee el comprador)
              <input value={defectNote} maxLength={160} disabled={busy} onChange={(e) => setDefectNote(e.target.value)}
                className={`mt-1.5 ${internalInputClass}`} />
            </label>
          ) : null}
          <label className="block text-xs text-muted">
            Texto alternativo
            <input value={alt} maxLength={160} disabled={busy} onChange={(e) => setAlt(e.target.value)}
              className={`mt-1.5 ${internalInputClass}`} />
          </label>
          <div className="flex flex-col items-start justify-end gap-1.5">
            {files.length > 1 ? (
              <p className="text-xs text-muted">
                Las {files.length} fotos se suben con el mismo «Qué muestra»; después puedes cambiar el lado de cada una.
              </p>
            ) : null}
            <button type="button" className={internalButtonClass} disabled={busy || files.length === 0} onClick={() => void upload()}>
              {files.length > 1 ? `Subir ${files.length} fotos` : "Subir foto"}
            </button>
          </div>
        </div>
      ) : (
        <p className="text-xs text-muted">Subir, ordenar o cambiar fotos necesita el permiso de ajustar inventario.</p>
      )}

      {progress ? <p aria-live="polite" className="text-xs text-muted">{progress}</p> : null}
      {notice ? <p role="status" className="text-xs text-success">{notice}</p> : null}
      {error ? <p role="alert" className="text-xs text-danger">{error}</p> : null}
    </section>
  );
}
