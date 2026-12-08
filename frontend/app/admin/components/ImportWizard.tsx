"use client";

/**
 * The parts both import wizards share — Commercial Phase C1.4.
 *
 * WHY A PREVIEW TABLE IS THE WHOLE PRODUCT
 * ----------------------------------------
 * Uploading a spreadsheet is easy. The hard part, and the reason this screen
 * exists at all, is that a person has to be able to look at six hundred rows
 * and tell whether the machine understood them — BEFORE anything is written.
 * A stock import in particular cannot be undone: it becomes Kardex movements,
 * and the Kardex is an append-only record of physical fact.
 *
 * So errors sort to the top, every row says what will happen to it in one word,
 * and the apply button is disabled while a single row is in error.
 */

import { useState } from "react";
import type { ImageRules, ImportJob, ImportRow, InspectedSheet } from "../lib/internal-api";
import { importErrorReportUrl } from "../lib/internal-api";
import { ImageDropzone } from "./ImageDropzone";

export const STEP_LABELS_PRODUCTS = [
  "Archivo", "Hoja", "Columnas e imágenes", "Previsualización", "Confirmación", "Resultado",
];
export const STEP_LABELS_STOCK = [
  "Archivo", "Almacenes", "Modo", "Previsualización", "Confirmación", "Resultado",
];

export function Stepper({ labels, current }: { labels: string[]; current: number }) {
  return (
    <ol className="mb-6 flex flex-wrap gap-2 text-[11px] font-semibold uppercase tracking-widest">
      {labels.map((label, index) => {
        const state =
          index === current ? "actual" : index < current ? "hecho" : "pendiente";
        return (
          <li
            key={label}
            aria-current={state === "actual" ? "step" : undefined}
            className={
              "rounded-full px-3 py-1.5 " +
              (state === "actual"
                ? "bg-foreground/15 text-foreground"
                : state === "hecho"
                  ? "bg-success-surface text-success"
                  : "bg-foreground/[0.03] text-muted/70")
            }
          >
            {index + 1}. {label}
          </li>
        );
      })}
    </ol>
  );
}

const ACTION_STYLE: Record<string, string> = {
  create: "bg-success-surface text-success",
  update: "bg-info-surface text-info",
  no_change: "bg-foreground/[0.04] text-muted",
  skip: "bg-warning-surface text-warning",
  error: "bg-danger-surface text-danger",
};

const ACTION_LABEL: Record<string, string> = {
  create: "Crear",
  update: "Actualizar",
  no_change: "Sin cambios",
  skip: "Omitir",
  error: "Error",
};

function ActionTag({ action }: { action: string }) {
  return (
    <span
      className={
        "inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider " +
        (ACTION_STYLE[action] ?? "bg-foreground/[0.04] text-muted")
      }
    >
      {ACTION_LABEL[action] ?? action}
    </span>
  );
}

export function CountsBar({ job }: { job: ImportJob }) {
  const items: [string, number, string][] = [
    ["Total", job.counts.total, "text-foreground"],
    ["Crear", job.counts.create, "text-success"],
    ["Actualizar", job.counts.update, "text-info"],
    ["Sin cambios", job.counts.no_change, "text-muted"],
    ["Omitir", job.counts.skip, "text-warning"],
    ["Errores", job.counts.error, "text-danger"],
  ];
  return (
    <div className="mb-4 grid grid-cols-3 gap-2 sm:grid-cols-6">
      {items.map(([label, value, tone]) => (
        <div
          key={label}
          className="rounded-xl border border-bd-border bg-surface px-3 py-2"
        >
          <div className="text-[10px] uppercase tracking-widest text-muted">
            {label}
          </div>
          <div className={"text-lg font-semibold tabular-nums " + tone}>{value}</div>
        </div>
      ))}
    </div>
  );
}

export function Notices({ job }: { job: ImportJob }) {
  const reader = job.summary?.reader_notes ?? [];
  const format = job.summary?.format_notes ?? [];
  const every = job.summary?.unmapped ?? [];
  // IMPORT-SPLIT-01: una columna de stock, de serie o de IMEI en un archivo de
  // productos no es «una columna más que no se importa». Quien la trae espera
  // que entre, así que se dice a la vista y no dentro del desplegable.
  const elsewhere = every.filter((entry) => entry.important);
  const unmapped = every.filter((entry) => !entry.important);
  // INVENTORY-UNIFIED-01: cuántos productos que YA EXISTEN pasan a la web o
  // salen de ella con este archivo. Se dice aquí, antes de aplicar: un archivo
  // descargado hace días vuelve a publicar lo que se ocultó después.
  const toWeb = job.summary?.destination_changes?.to_web ?? 0;
  const toInternal = job.summary?.destination_changes?.to_internal ?? 0;
  const moving = [
    toWeb ? `${toWeb === 1 ? "1 producto pasa" : `${toWeb} productos pasan`} a publicarse en e-commerce` : "",
    toInternal ? `${toInternal === 1 ? "1 producto pasa" : `${toInternal} productos pasan`} a sólo stock interno` : "",
  ].filter(Boolean);
  // Decisión del propietario D2: una fila que pide la web para un producto que
  // no es elegible no es un error. Se carga, queda interno, y aquí se cuenta.
  const refused = job.summary?.publication_refused ?? 0;
  if (!reader.length && !format.length && !every.length && !moving.length && !refused) return null;
  // There is no "the preview was truncated" case any more, and that is the
  // point: a file over the row limit is now REFUSED outright by the backend
  // with a 400, instead of being trimmed into a job that reported no errors and
  // could be applied. A warning here would have been a cap announced after the
  // fact; the refusal happens before anything is staged.
  return (
    <div className="mb-4 space-y-2 text-xs">
      {moving.length > 0 && (
        <p
          role="status"
          aria-label="Cambios de destino"
          className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-warning"
        >
          <span className="font-semibold">Cambian de destino:</span> {moving.join(" y ")}. Todavía no se ha
          cambiado nada: revisa esas filas antes de aplicar.
        </p>
      )}
      {refused > 0 && (
        <p
          role="status"
          aria-label="Publicaciones que no se harán"
          className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-warning"
        >
          <span className="font-semibold">
            {refused === 1
              ? "1 producto no se publicará en e-commerce"
              : `${refused} productos no se publicarán en e-commerce`}
          </span>
          : {refused === 1 ? "se carga y queda" : "se cargan y quedan"} como «Solo stock interno». El motivo está en
          el aviso de cada fila.
        </p>
      )}
      {[...reader, ...format].map((note) => (
        <p
          key={note}
          className="rounded-lg border border-info-border bg-info-surface px-3 py-2 text-info"
        >
          {note}
        </p>
      ))}
      {elsewhere.length > 0 && (
        <div role="alert" className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-warning">
          <ul className="space-y-1">
            {elsewhere.map((entry, index) => (
              <li key={`${index}-${entry.column}`}>
                <span className="font-semibold">{entry.column}</span> — {entry.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      {unmapped.length > 0 && (
        <details className="rounded-lg border border-bd-border bg-surface px-3 py-2 text-muted">
          <summary className="cursor-pointer text-foreground">
            {unmapped.length} columna(s) reconocidas que NO se importan
          </summary>
          <ul className="mt-2 space-y-1">
            {unmapped.map((entry, index) => (
              <li key={`${index}-${entry.column}`}>
                <span className="text-foreground">{entry.column}</span> — {entry.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

export function PreviewTable({
  rows,
  truncated,
  columns,
}: {
  rows: ImportRow[];
  truncated?: boolean;
  columns: { key: string; label: string; get: (row: ImportRow) => string }[];
}) {
  if (!rows.length) {
    return (
      <p className="rounded-xl border border-bd-border bg-surface px-4 py-6 text-center text-sm text-muted">
        El archivo no tiene filas de datos.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
      <table className="w-full min-w-[720px] text-left text-xs">
        <thead className="bg-surface-2 text-[10px] uppercase tracking-widest text-muted">
          <tr>
            <th className="px-3 py-2">Fila</th>
            {columns.map((column) => (
              <th key={column.key} className="px-3 py-2">
                {column.label}
              </th>
            ))}
            <th className="px-3 py-2">Acción</th>
            <th className="px-3 py-2">Notas</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={`${row.sheet}-${row.row}-${row.match_key}-${row.action}`}
              className={
                "border-t border-bd-border/70 " +
                (row.action === "error" ? "bg-danger-surface" : "")
              }
            >
              <td className="px-3 py-2 tabular-nums text-muted">{row.row}</td>
              {columns.map((column) => (
                <td key={column.key} className="px-3 py-2 text-foreground">
                  {column.get(row)}
                </td>
              ))}
              <td className="px-3 py-2">
                <ActionTag action={row.action} />
              </td>
              <td className="px-3 py-2">
                {row.errors.map((message) => (
                  <p key={message} className="text-danger">
                    {message}
                  </p>
                ))}
                {row.warnings.map((message) => (
                  <p key={message} className="text-warning">
                    {message}
                  </p>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {truncated && (
        <p className="border-t border-bd-border/70 px-3 py-2 text-[11px] text-muted">
          Se muestran las primeras filas. Los errores se listan primero, así que
          si no ves ninguno arriba, no hay ninguno.
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// INV-IMPORT-UX-04 — what an import IS, in the shop's words
// ---------------------------------------------------------------------------

const n = (value: number, one: string, many: string) => `${value} ${value === 1 ? one : many}`;

export type ImportState = {
  tone: "success" | "warning" | "danger";
  /** Short: the badge. */
  label: string;
  /** What was read and what it would do (or did). */
  sentence: string;
  /** What the person does now. */
  next: string;
};

/**
 * A previewed import is NOT an applied one: nothing was created, changed or moved. A preview with errors can never
 * be applied (the whole file or nothing); an old preview is never reactivated — the corrected file is uploaded again.
 */
export function importState(job: ImportJob, where: "preview" | "history" = "preview"): ImportState {
  const { total, create, update, error } = job.counts;
  const read = `${n(total, "fila analizada", "filas analizadas")}.`;
  const stock = job.import_type === "stock";
  if (job.status === "applied") {
    const applied = (job.summary?.applied ?? {}) as Record<string, number | undefined>;
    // What the apply really did, in the words of each kind of upload (the backend writes different counts).
    const did = job.import_type === "stock"
      ? `Se generaron ${n(applied.movements ?? 0, "movimiento", "movimientos")} de stock${applied.already_matching ? `; ${applied.already_matching} ya coincidían` : ""}.`
      : job.import_type === "units"
        ? `Se registraron ${n(applied.units ?? 0, "equipo", "equipos")}.`
        : job.import_type === "product_images"
          ? `${n(applied.products ?? 0, "producto", "productos")} con imágenes; ${n(applied.images_added ?? 0, "imagen añadida", "imágenes añadidas")}${applied.images_removed ? `; ${n(applied.images_removed, "quitada", "quitadas")}` : ""}.`
          : `Se crearon ${applied.created ?? create} y se actualizaron ${applied.updated ?? update}.`;
    return {
      tone: "success", label: `Aplicada${job.applied_by ? ` · ${job.applied_by}` : ""}`, sentence: `${read} ${did}`, next: "",
    };
  }
  if (job.status === "failed") {
    return { tone: "danger", label: "Fallida · no se importó nada", sentence: read, next: "Vuelve a subir el archivo." };
  }
  const proposed = stock
    ? (update || create ? `${n(update + create, "fila cambia", "filas cambian")} el stock.` : "")
    : [
      create ? `${n(create, "propuesta", "propuestas")} para crear.` : "",
      update ? `${n(update, "propuesta", "propuestas")} para actualizar.` : "",
    ].filter(Boolean).join(" ");
  if (error > 0) {
    return {
      tone: "warning",
      label: "Vista previa con errores · no se importó nada",
      sentence: [read, proposed, `${n(error, "con error que debes revisar", "con errores que debes revisar")}.`].filter(Boolean).join(" "),
      next: `Corrige ${error === 1 ? "la fila" : `las ${error} filas`} en tu Excel y vuelve a subirlo.`,
    };
  }
  const nothing = create + update === 0;
  return {
    tone: "warning",
    label: "Vista previa · aún no se ha importado nada",
    sentence: [read, proposed || "Ninguna fila trae cambios."].filter(Boolean).join(" "),
    // An old preview is never reactivated from the history: the file is uploaded again.
    next: where === "history"
      ? "No se aplicó. Para importarla, vuelve a subir el archivo."
      : nothing ? "No hay cambios que aplicar." : "Continúa a la confirmación para aplicarla.",
  };
}

const TONE_CLASS: Record<ImportState["tone"], string> = {
  success: "bg-success-surface text-success",
  warning: "bg-warning-surface text-warning",
  danger: "bg-danger-surface text-danger",
};

const errorsLinkText = (error: number) => (error === 1 ? "Descargar el error" : `Descargar los ${error} errores`);

/**
 * INV-IMPORT-UX-04 — the state of the import on screen, above its table: what it is (never «importado» before the
 * apply), what was read, and the main action for that state.
 */
export function PreviewStatus({ job, companyId, onUploadCorrected }: {
  job: ImportJob; companyId: number | null; onUploadCorrected: () => void;
}) {
  const state = importState(job);
  const errors = job.counts.error;
  return (
    <section aria-label="Estado de la importación" className="mb-4 space-y-2 rounded-lg border border-bd-border bg-surface px-4 py-3 text-sm">
      <p>
        <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${TONE_CLASS[state.tone]}`}>{state.label}</span>
      </p>
      <p className="text-foreground">{state.sentence}</p>
      {state.next ? <p className="text-muted">{state.next}</p> : null}
      {job.status === "previewed" && errors > 0 ? (
        <div className="flex flex-wrap gap-2">
          <a className="inline-flex min-h-11 items-center rounded-lg bg-primary px-4 py-2 font-semibold text-background"
            href={importErrorReportUrl(companyId, job.id)}>
            {errorsLinkText(errors)}
          </a>
          <button type="button" onClick={onUploadCorrected}
            className="inline-flex min-h-11 items-center rounded-lg border border-bd-border px-4 py-2 font-semibold">
            Subir el archivo corregido
          </button>
        </div>
      ) : null}
    </section>
  );
}

/** IMPORT-STALE-01 — the two refusals that mean «this preview is not the shop any more». */
export type OutdatedPreview = { code: "preview_expired" | "preview_stale"; message: string };

/**
 * Any refusal that carries the server's `code` (`ImportApplyError`, `StockUnitApiError`, `WeeklyImportError`…):
 * the import screens each have their own error class, and all of them answer these two the same way.
 */
export function outdatedPreview(error: unknown): OutdatedPreview | null {
  if (!(error instanceof Error)) return null;
  const code = (error as Error & { code?: unknown }).code;
  if (code !== "preview_expired" && code !== "preview_stale") return null;
  return { code, message: error.message };
}

/**
 * IMPORT-STALE-01 — an apply refused because the preview expired or the stock/catalogue moved since. Nothing was
 * written; the only way on is to upload the file again, against the shop as it is now.
 */
export function OutdatedPreviewNotice({ outdated, onUploadAgain, subject = "El inventario" }: {
  outdated: OutdatedPreview; onUploadAgain: () => void;
  /** What moved since the preview, in the words of the screen: «El inventario», «El catálogo». */
  subject?: string;
}) {
  const title = outdated.code === "preview_expired"
    ? "La vista previa caducó · no se aplicó nada"
    : `${subject} cambió desde la vista previa · no se aplicó nada`;
  return (
    <section role="alert" className="mb-4 space-y-2 rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">
      <p className="font-semibold">{title}</p>
      <p>{outdated.message}</p>
      <button type="button" onClick={onUploadAgain}
        className="inline-flex min-h-11 items-center rounded-lg bg-primary px-4 py-2 font-semibold text-background">
        Subir el archivo otra vez
      </button>
    </section>
  );
}

function StateCell({ job }: { job: ImportJob }) {
  const state = importState(job, "history");
  return (
    <div className="max-w-[18rem]">
      <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${TONE_CLASS[state.tone]}`}>{state.label}</span>
      <p className="mt-1 text-muted">{state.sentence}</p>
      {state.next ? <p className="mt-0.5 text-foreground">{state.next}</p> : null}
    </div>
  );
}

/** Cómo se llama cada carga en el historial. */
export const IMPORT_TYPE_LABELS: Record<ImportJob["import_type"], string> = {
  products: "Productos",
  stock: "Inventario",
  units: "Equipos con serie",
  product_images: "Imágenes de productos",
};

/**
 * `companyId` (aunque sea `null`) añade la columna «Reporte», con «Descargar
 * los N errores» en la carga que los tiene.
 */
export function HistoryTable({ jobs, companyId }: { jobs: ImportJob[]; companyId?: number | null }) {
  const withReport = companyId !== undefined;
  if (!jobs.length) {
    return (
      <p className="text-sm text-muted">Todavía no se ha importado nada.</p>
    );
  }
  return (
    <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
      <table className="w-full min-w-[760px] text-left text-xs">
        <thead className="bg-surface-2 text-[10px] uppercase tracking-widest text-muted">
          <tr>
            <th className="px-3 py-2">Fecha</th>
            <th className="px-3 py-2">Tipo</th>
            <th className="px-3 py-2">Archivo</th>
            <th className="px-3 py-2">Usuario</th>
            <th className="px-3 py-2">Estado</th>
            <th className="px-3 py-2">Filas</th>
            <th className="px-3 py-2">Crear</th>
            <th className="px-3 py-2">Actualizar</th>
            <th className="px-3 py-2">Errores</th>
            <th className="px-3 py-2">Sucursales</th>
            {withReport ? <th className="px-3 py-2">Reporte</th> : null}
          </tr>
        </thead>
        <tbody>
          {jobs.map((job) => (
            <tr key={job.id} className="border-t border-bd-border/70">
              <td className="px-3 py-2 text-muted">
                {new Date(job.created_at).toLocaleString("es-PE")}
              </td>
              <td className="px-3 py-2 text-foreground">
                {IMPORT_TYPE_LABELS[job.import_type] ?? job.import_type}
              </td>
              <td className="px-3 py-2 text-muted">{job.original_filename}</td>
              <td className="px-3 py-2 text-muted">{job.created_by || "—"}</td>
              <td className="px-3 py-2">
                {/* INV-IMPORT-UX-04: what it is and what to do, never «Sólo previsualizado». No «Aplicar» here:
                    an old preview is never reactivated (the file, the catalogue or the permissions may have changed). */}
                <StateCell job={job} />
              </td>
              <td className="px-3 py-2 tabular-nums text-foreground">{job.counts.total}</td>
              <td className="px-3 py-2 tabular-nums text-success">
                {job.counts.create}
              </td>
              <td className="px-3 py-2 tabular-nums text-info">{job.counts.update}</td>
              <td className="px-3 py-2 tabular-nums text-danger">{job.counts.error}</td>
              <td className="px-3 py-2 text-muted">
                {(job.summary?.branches ?? [])
                  .map((entry) => entry.branch_name)
                  .join(", ") || "—"}
              </td>
              {withReport ? (
                <td className="px-3 py-2">
                  {job.counts.error > 0 ? (
                    <a
                      href={importErrorReportUrl(companyId ?? null, job.id)}
                      className="font-semibold text-foreground underline underline-offset-2"
                    >
                      {errorsLinkText(job.counts.error)}
                    </a>
                  ) : (
                    <span className="text-muted">—</span>
                  )}
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}


// ---------------------------------------------------------------------------
// BULK-MEDIA — las imágenes que acompañan a una carga masiva de productos
// ---------------------------------------------------------------------------

const IMPORT_IMAGE_ACCEPT = "image/png,image/jpeg,image/webp,image/heic,image/heif";
const IMAGE_NAME = /\.(png|jpe?g|webp|heic|heif)$/i;

function megabytes(bytes: number) {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/**
 * Adjuntar las imágenes de la importación: archivos sueltos, un ZIP, o ambos.
 *
 * NO SUBE NADA. Los archivos viajan con el libro al previsualizar, y es el
 * servidor quien los casa con las filas por su nombre. Aquí sólo se descarta lo
 * que por su nombre no es una imagen, para no enviar lo que se va a ignorar.
 */
/**
 * «¿Cómo preparo las imágenes?» — the question everybody has, answered before
 * anything is attached.
 *
 * The mechanism is always the same (names in the sheet, files attached after);
 * the LIMITS are the server's and are shown only when it has reported them.
 */
export function ImageHelp({ rules, defaultOpen = false }: { rules: ImageRules | null; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const separator = rules?.separator ?? "|";
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        aria-controls="import-image-help"
        onClick={() => setOpen(!open)}
        className="text-sm font-semibold text-foreground underline underline-offset-4"
      >
        ¿Cómo preparo las imágenes?
      </button>
      {open ? (
        <section
          id="import-image-help"
          aria-label="Cómo preparar las imágenes"
          className="mt-3 space-y-3 rounded-xl border border-bd-border bg-surface px-4 py-4 text-sm text-foreground"
        >
          <ol className="list-decimal space-y-1.5 pl-5">
            <li>Las imágenes <strong>no se pegan dentro de Excel</strong>.</li>
            <li>En el Excel se escriben <strong>sólo los nombres</strong> de los archivos, con su extensión.</li>
            <li>La columna «Imagen principal» lleva un nombre: la foto que verá el catálogo.</li>
            <li>La columna «Imágenes» lleva varios, <strong>separados por {separator}</strong>, en el orden en que deben verse.</li>
            <li>Después de elegir el Excel se adjuntan los archivos de imagen: sueltos, o todos dentro de un ZIP.</li>
            <li>Los nombres escritos y los de los archivos <strong>deben coincidir</strong>; no importan las mayúsculas.</li>
          </ol>
          <table className="w-full table-fixed border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-bd-border text-muted">
                <th className="w-2/5 py-1.5 pr-3 font-semibold">Imagen principal</th>
                <th className="py-1.5 font-semibold">Imágenes</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="py-1.5 pr-3 font-mono [overflow-wrap:anywhere]">iphone16-front.webp</td>
                <td className="py-1.5 font-mono [overflow-wrap:anywhere]">
                  {["iphone16-front.webp", "iphone16-back.webp", "iphone16-side.webp"].join(separator)}
                </td>
              </tr>
            </tbody>
          </table>
          <p className="text-xs text-muted">
            Con esa fila se adjuntarían tres archivos: iphone16-front.webp, iphone16-back.webp e
            iphone16-side.webp. En la plantilla, las cabeceras «Imagen principal» e «Imágenes» llevan
            una nota con estas mismas reglas.
          </p>
          {rules ? (
            <ul className="space-y-1 text-xs text-muted">
              <li>Formatos: {rules.formats.join(", ")}.</li>
              <li>Hasta {rules.max_per_product} imágenes por producto.</li>
              <li>Hasta {rules.max_file_mb} MB por imagen.</li>
              <li>En una carga, hasta {rules.max_files} archivos y {rules.max_total_mb} MB en total.</li>
            </ul>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

/**
 * The sheets of the uploaded workbook. The template's own help sheets are
 * listed — so nobody wonders where they went — and cannot be chosen: an
 * example must not become catalogue because somebody picked the wrong tab.
 */
export function SheetPicker({
  sheets, selected, onChoose,
}: {
  sheets: InspectedSheet[];
  selected: InspectedSheet | null;
  onChoose: (sheet: InspectedSheet) => void;
}) {
  return (
    <>
      {sheets.map((entry) => (
        <button
          key={entry.name}
          type="button"
          disabled={Boolean(entry.help)}
          onClick={() => onChoose(entry)}
          className={
            "w-full rounded-xl border px-4 py-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-60 " +
            (selected?.name === entry.name
              ? "border-foreground/30 bg-foreground/[0.06]"
              : "border-bd-border enabled:hover:bg-foreground/[0.03]")
          }
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-foreground">{entry.name}</span>
            {entry.detected && (
              <span className="rounded-full bg-success-surface px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-success">
                Formato reconocido
              </span>
            )}
            {entry.profile && (
              <span className="rounded-full bg-info-surface px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-info">
                Mapeo recordado
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-muted">
            {entry.help
              ? "Hoja de ayuda de la plantilla · no se importa"
              : <>{entry.detected || "Sin formato conocido"} · encabezados en la fila{" "}{entry.header_row} · {entry.headers.length} columna(s)</>}
          </p>
        </button>
      ))}
    </>
  );
}

export function ImportImagesField({
  images, zip, onChange, disabled = false, title, description,
}: {
  images: File[];
  zip: File | null;
  onChange: (images: File[], zip: File | null) => void;
  disabled?: boolean;
  /** Otra carga que adjunta imágenes (las imágenes en lote) dice aquí lo suyo. */
  title?: string;
  description?: React.ReactNode;
}) {
  const [notice, setNotice] = useState<string | null>(null);

  function addImages(files: File[]) {
    const next = [...images];
    const skipped: string[] = [];
    const replaced: string[] = [];
    for (const file of files) {
      if (!IMAGE_NAME.test(file.name)) {
        skipped.push(file.name);
        continue;
      }
      // El mismo nombre SUSTITUYE: quien corrige una imagen la vuelve a
      // adjuntar con su nombre, y tiene que viajar la nueva.
      const at = next.findIndex((entry) => entry.name.toLowerCase() === file.name.toLowerCase());
      if (at >= 0) {
        next[at] = file;
        replaced.push(file.name);
      } else {
        next.push(file);
      }
    }
    const notes = [
      replaced.length ? `Se reemplazó: ${replaced.join(", ")}.` : "",
      skipped.length ? `No son imágenes PNG, JPEG, WebP o HEIC y no se adjuntan: ${skipped.join(", ")}.` : "",
    ].filter(Boolean);
    setNotice(notes.length ? notes.join(" ") : null);
    onChange(next, zip);
  }

  const total = images.reduce((sum, file) => sum + file.size, 0) + (zip?.size ?? 0);

  return (
    <div className="space-y-3 rounded-xl border border-bd-border bg-surface px-4 py-4">
      <div>
        <p className="text-sm font-semibold text-foreground">{title ?? "Imágenes de los productos (opcional)"}</p>
        <p className="mt-1 text-xs text-muted">
          {description ?? (
            <>
              En el Excel, la columna «Imagen principal» lleva el nombre de un archivo y «Imágenes» varios
              separados por <code>|</code>. Adjunta aquí esos archivos: se casan por su nombre, sin mirar
              mayúsculas ni carpetas.
            </>
          )}
        </p>
      </div>

      <ImageDropzone
        label="Elegir imágenes"
        accept={IMPORT_IMAGE_ACCEPT}
        onFiles={addImages}
        disabled={disabled}
        hint="PNG, JPEG o WebP, hasta 8 MB cada una. También puedes arrastrarlas hasta aquí."
      />

      <label className="block text-xs text-muted">
        <span className="font-semibold text-foreground">Elegir un ZIP</span> con las imágenes, si son muchas
        <input
          type="file"
          accept=".zip,application/zip"
          disabled={disabled}
          onChange={(event) => {
            const selected = event.target.files?.[0] ?? null;
            event.target.value = "";
            if (selected) onChange(images, selected);
          }}
          className="mt-1.5 block w-full text-sm text-muted file:mr-4 file:rounded-full file:border file:border-bd-border file:bg-background file:px-4 file:py-2 file:text-sm file:font-semibold file:text-foreground"
        />
      </label>

      {notice ? <p role="status" className="text-xs text-warning">{notice}</p> : null}

      {images.length || zip ? (
        <div className="rounded-lg border border-bd-border bg-background p-3 text-xs">
          <p className="font-semibold text-foreground">
            {images.length === 1 ? "1 imagen" : `${images.length} imágenes`}
            {zip ? " y un ZIP" : ""} · {megabytes(total)}
          </p>
          <ul className="mt-2 max-h-40 space-y-1 overflow-y-auto">
            {zip ? (
              <li className="flex items-center justify-between gap-3">
                <span className="min-w-0 break-all text-foreground">{zip.name}</span>
                <button type="button" aria-label={`Quitar ${zip.name}`} disabled={disabled} onClick={() => onChange(images, null)} className="shrink-0 text-muted underline underline-offset-4 hover:text-danger">
                  Quitar
                </button>
              </li>
            ) : null}
            {images.map((file) => (
              <li key={file.name} className="flex items-center justify-between gap-3">
                <span className="min-w-0 break-all text-foreground">{file.name}</span>
                <button
                  type="button"
                  aria-label={`Quitar ${file.name}`}
                  disabled={disabled}
                  onClick={() => onChange(images.filter((entry) => entry !== file), zip)}
                  className="shrink-0 text-muted underline underline-offset-4 hover:text-danger"
                >
                  Quitar
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

/** Lo que el servidor casó entre filas e imágenes. Vacío si el archivo no habla de imágenes. */
export function MediaSummary({ job }: { job: ImportJob }) {
  const media = job.summary?.media;
  if (!media || (media.attached === 0 && media.referenced === 0 && media.ignored === 0)) return null;

  const items: [string, number, string][] = [
    ["Adjuntas", media.attached, "text-foreground"],
    ["Válidas", media.valid, "text-success"],
    ["Faltantes", media.missing, media.missing ? "text-danger" : "text-muted"],
    ["Inválidas", media.invalid, media.invalid ? "text-danger" : "text-muted"],
    ["Duplicadas", media.duplicates, "text-muted"],
    ["Sin usar", media.orphans, media.orphans ? "text-warning" : "text-muted"],
  ];
  const nothingAttached = media.attached === 0 && media.referenced > 0;

  return (
    <section aria-label="Imágenes de la importación" className="mb-4 rounded-xl border border-bd-border bg-surface px-4 py-3">
      <h3 className="text-xs font-semibold uppercase tracking-widest text-muted">Imágenes</h3>
      <div className="mt-2 grid grid-cols-3 gap-2 sm:grid-cols-6">
        {items.map(([label, value, tone]) => (
          <div key={label} className="rounded-lg border border-bd-border bg-background px-3 py-2">
            <p className="text-[10px] uppercase tracking-widest text-muted">{label}</p>
            <p className={`text-lg font-semibold tabular-nums ${tone}`}>{value}</p>
          </div>
        ))}
      </div>
      <div className="mt-2 space-y-1 text-xs text-muted">
        {nothingAttached ? (
          <p className="text-danger">
            Las filas citan {media.referenced} imagen(es) y no se adjuntó ninguna. Adjunta las imágenes en el paso
            anterior y vuelve a previsualizar.
          </p>
        ) : null}
        {media.already_present ? (
          <p>
            {media.already_present === 1
              ? "1 ya estaba en la galería de su producto y no se duplica."
              : `${media.already_present} ya estaban en la galería de su producto y no se duplican.`}
          </p>
        ) : null}
        {media.orphans ? (
          <p>
            Adjuntas que ninguna fila cita (no se guardan): {media.orphan_names.join(", ")}
            {media.orphans > media.orphan_names.length ? "…" : ""}
          </p>
        ) : null}
        {media.ignored ? (
          <p>
            Archivos que no son imágenes (se ignoran): {media.ignored_names.join(", ")}
            {media.ignored > media.ignored_names.length ? "…" : ""}
          </p>
        ) : null}
      </div>
    </section>
  );
}

/** «★ principal.png + 2»: la principal por su nombre y cuántas más lleva la fila. */
export function rowImagesLabel(row: { data: Record<string, unknown> }): string {
  const images = (row.data?.images as { name: string; primary: boolean }[] | undefined) ?? [];
  if (!images.length) return "";
  const primary = images.find((image) => image.primary);
  const first = primary ?? images[0];
  const rest = images.length - 1;
  return `${primary ? "★ " : ""}${first.name}${rest ? ` + ${rest}` : ""}`;
}

// ---------------------------------------------------------------------------
// PRODUCT-DESTINATION-01
// ---------------------------------------------------------------------------

const DESTINATION_LABELS: Record<string, string> = {
  online: "Publicar en e-commerce",
  internal: "Solo stock interno",
};

/**
 * A dónde irá el producto de una fila, con las palabras de la plantilla.
 *
 * Una celda vacía en un producto que ya existe NO decide nada: se dice «Sin
 * cambios», no un destino que el servidor no va a tocar. Una fila que no crea
 * ni actualiza no tiene destino que mostrar.
 */
export function destinationLabel(row: { action: string; data: Record<string, unknown> }): string {
  const value = String(row.data?.destination ?? "");
  if (DESTINATION_LABELS[value]) return DESTINATION_LABELS[value];
  return row.action === "update" ? "Sin cambios" : "";
}

/**
 * La categoría para las filas que no traen una. Las opciones son las
 * categorías de la empresa, tal como las devuelve el servidor: ninguna está
 * escrita aquí, y el servidor vuelve a comprobar que la elegida es suya.
 */
export function DefaultCategoryField({
  categories,
  value,
  onChange,
}: {
  /** `null`: no se pudieron leer. No es lo mismo que no tener ninguna. */
  categories: { id: number; name: string }[] | null;
  value: number | null;
  onChange: (categoryId: number | null) => void;
}) {
  if (categories === null) {
    return (
      <p className="text-muted">
        No se pudieron leer las categorías de la empresa: las filas sin categoría quedarán sin ella.
      </p>
    );
  }
  if (!categories.length) {
    return (
      <p className="text-muted">
        Tu empresa todavía no tiene categorías: las filas sin categoría quedarán sin ella.
      </p>
    );
  }
  return (
    <label className="flex flex-wrap items-center gap-2">
      <span>Categoría para las filas que no traen una</span>
      <select
        value={value === null ? "" : String(value)}
        onChange={(event) => onChange(event.target.value ? Number(event.target.value) : null)}
        className="rounded-lg border border-bd-border bg-surface px-2 py-1 text-sm text-foreground"
      >
        <option value="">Dejarlas sin categoría</option>
        {categories.map((category) => (
          <option key={category.id} value={category.id}>{category.name}</option>
        ))}
      </select>
      <span className="text-muted">— no cambia la de un producto que ya tiene una</span>
    </label>
  );
}

// ---------------------------------------------------------------------------
// LABEL-MIGRATION-01 / 02 — «base histórica»
// ---------------------------------------------------------------------------
//
// The server classifies every row and counts the job (`summary.history`,
// version 1). This screen only SHOWS it: what is a conflict, what must be
// reviewed and how many, all decided where the catalogue is.

/** `summary.history` of a historical product load. */
export type HistorySummary = {
  version: number;
  matched: number;
  new: number;
  codes_kept: number;
  codes_existing: number;
  duplicates: number;
  conflicts: number;
  ambiguous: number;
  rejected: number;
  review: number;
  without_code: number;
  classes: Record<string, number>;
  legacy_code_as_barcode: boolean;
  old_quantity_columns: string[];
};

type RowHistory = {
  flags?: string[];
  classification?: string;
  codes?: { field: string; code: string; symbology: string; status: string }[];
  legacy_code?: string;
  external_id?: string;
  old_quantities?: { column: string; value: string }[];
};

export function historyOf(job: ImportJob | null): HistorySummary | null {
  const value = (job?.summary as { history?: HistorySummary } | undefined)?.history;
  return value ?? null;
}

function rowHistory(row: { data: Record<string, unknown> }): RowHistory {
  return (row.data?.history as RowHistory | undefined) ?? {};
}

export const HISTORY_CLASS_LABELS: Record<string, string> = {
  conflict: "Conflicto",
  duplicate_code: "Código duplicado",
  ambiguous: "Ambigua",
  insufficient: "Faltan datos",
  rejected: "Rechazada",
  inactive: "Producto inactivo",
  needs_review: "A revisar",
  exact: "Coincide",
  secondary_code: "Por código secundario",
  model_new_variant: "Modelo existente, variante nueva",
  new_model: "Modelo nuevo",
  new: "Producto nuevo",
};

const SYMBOLOGY_LABELS: Record<string, string> = {
  ean13: "EAN-13",
  ean8: "EAN-8",
  upca: "UPC-A",
  internal: "interno",
  unknown: "sin simbología",
};

/** «Coincide · revisar»: the row's bucket, and whether somebody must confirm it. */
export function historyClassLabel(row: { data: Record<string, unknown> }): string {
  const history = rowHistory(row);
  const label = HISTORY_CLASS_LABELS[history.classification ?? ""] ?? "";
  return history.flags?.includes("review") && history.classification !== "needs_review"
    ? `${label} · revisar`
    : label;
}

/** Each code as the server will keep it: the text, what it is, and whether it is new. */
export function historyCodesLabel(row: { data: Record<string, unknown> }): string {
  return (rowHistory(row).codes ?? [])
    .map((entry) => `${entry.code} (${SYMBOLOGY_LABELS[entry.symbology] ?? entry.symbology}, ${
      entry.status === "existing" ? "ya estaba" : "se conserva"})`)
    .join(" · ");
}

export function historyText(row: { data: Record<string, unknown> }, key: "legacy_code" | "external_id"): string {
  return rowHistory(row)[key] ?? "";
}

/** The old quantities, REFERENCE ONLY. Blank is «not provided», never zero. */
export function historyQuantitiesLabel(row: { data: Record<string, unknown> }): string {
  return (rowHistory(row).old_quantities ?? []).map((entry) => `${entry.column}: ${entry.value}`).join(" · ");
}

export function HistorySummaryPanel({ job }: { job: ImportJob }) {
  const history = historyOf(job);
  if (!history) return null;
  const items: [string, number, string][] = [
    ["Coinciden", history.matched, "text-info"],
    ["Nuevos", history.new, "text-success"],
    ["Códigos que se conservan", history.codes_kept, "text-success"],
    ["Códigos que ya estaban", history.codes_existing, "text-muted"],
    ["Duplicados", history.duplicates, history.duplicates ? "text-danger" : "text-muted"],
    ["Conflictos", history.conflicts, history.conflicts ? "text-danger" : "text-muted"],
    ["Ambiguas", history.ambiguous, history.ambiguous ? "text-danger" : "text-muted"],
    ["Rechazadas", history.rejected, history.rejected ? "text-danger" : "text-muted"],
    ["A revisar", history.review, history.review ? "text-warning" : "text-muted"],
    ["Sin código", history.without_code, "text-muted"],
  ];
  const classes = Object.entries(history.classes ?? {}).filter(([, count]) => count > 0);
  return (
    <section aria-label="Base histórica" className="mb-4 rounded-xl border border-bd-border bg-surface px-4 py-3">
      <h3 className="text-xs font-semibold uppercase tracking-widest text-muted">Base histórica</h3>
      <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-5">
        {items.map(([label, value, tone]) => (
          <div key={label} className="rounded-lg border border-bd-border bg-background px-3 py-2">
            <p className="text-[10px] uppercase tracking-widest text-muted">{label}</p>
            <p className={`text-lg font-semibold tabular-nums ${tone}`}>{value}</p>
          </div>
        ))}
      </div>
      {classes.length > 0 && (
        <ul className="mt-2 flex flex-wrap gap-2 text-xs text-muted">
          {classes.map(([key, count]) => (
            <li key={key} className="rounded-full border border-bd-border px-2 py-0.5">
              {HISTORY_CLASS_LABELS[key] ?? key}: <span className="tabular-nums">{count}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-2 space-y-1 text-xs text-muted">
        <p>
          Los códigos se guardan como texto, tal cual. Nunca se reconstruye un código ni se reemplaza uno que ya
          existe; sólo un producto nuevo que no trae ninguno recibe uno interno al aplicar.
        </p>
        {history.without_code > 0 && (
          <p>
            {history.without_code} producto(s) nuevo(s) no traen código: al aplicar reciben uno interno de la serie
            de la empresa.
          </p>
        )}
        {history.old_quantity_columns?.length > 0 && (
          <p>
            Cantidades anteriores ({history.old_quantity_columns.join(", ")}): sólo referencia para un recuento
            posterior. No se aplican al stock; vacío significa «no informado».
          </p>
        )}
      </div>
    </section>
  );
}

/** How many rows to review, typed by whoever applies. The server checks it again. */
export function HistoryConfirmField({
  count,
  value,
  onChange,
}: {
  count: number;
  value: string;
  onChange: (next: string) => void;
}) {
  if (count <= 0) return null;
  return (
    <label className="mt-4 block rounded-xl border border-warning-border bg-warning-surface px-4 py-3 text-sm text-warning">
      Hay {count} fila(s) marcadas para revisar. Revísalas en la tabla y escribe {count} para confirmar.
      <input
        type="text"
        inputMode="numeric"
        autoComplete="off"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="mt-2 block w-32 rounded-xl border border-bd-border bg-background px-3 py-2 text-sm text-foreground"
        aria-label="Número de filas a revisar"
      />
    </label>
  );
}
