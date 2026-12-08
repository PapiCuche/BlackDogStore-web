"use client";

/**
 * INV-OPS-01 — «Recibir mercadería»: cuatro pasos, de la caja a las etiquetas.
 *
 *   1 Procedencia · 2 Artículos · 3 Revisar y confirmar · 4 Terminado
 *
 * Una persona nueva debe poder recibir un equipo o unos accesorios sin conocer
 * la estructura del sistema: aquí se busca el artículo (se reutiliza si ya
 * existe), se anotan los equipos o la cantidad, se REVISA lo que va a pasar y
 * recién entonces se confirma. El servidor decide todo (permisos, duplicados,
 * etiquetas); esta pantalla sólo le pregunta antes (`preview`) y le hace caso.
 *
 * Todo lo escrito vive en memoria de esta página. Nada —serie, IMEI, costo—
 * se guarda en el navegador. La sucursal recordada es la de `last-branch.ts`.
 * INV-DRAFT-01: para que una recarga no lo pierda, se guarda solo en el
 * SERVIDOR (borrador de esa persona en esa empresa, 24 h desde el último
 * cambio) y al volver se OFRECE recuperarlo; nunca se aplica sin preguntar.
 *
 * Confirmar es idempotente: una `Idempotency-Key` por INTENTO. Si la respuesta
 * se pierde, el reintento manda la MISMA clave y el servidor no repite nada;
 * la clave sólo cambia si cambia el contenido o tras un éxito.
 */

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { fetchAdminProductDetail } from "@/app/lib/admin";
import { isEnded } from "@/app/lib/session-state";

import { fetchSuppliers, type SupplierRow } from "../lib/internal-api";
import {
  buildReceiptBody, confirmReceipt, deleteReceiptDraft, DOCUMENT_REF_MAX, draftAge, draftPayload, DRAFT_SAVE_DELAY_MS, ENTRY_KINDS,
  entryKindLabel, fetchReceiptDraft, lineReceiveText, receiptTotalsText,
  fingerprint, hasProblems, isUsedLine, limitProblem, locksTracking, newLine, newReceiptKey, NOTES_MAX, previewReceipt, ReceiptApiError, saveReceiptDraft,
  stashDraft, takeStashedDraft, UNIT_CONDITIONS, unitsInUse, validateLines,
  type DraftLine, type DraftSaveOutcome, type DraftUnit, type DraftScope, type LineProblems, type ReceiptOrigin, type ReceiptPreview, type ReceiptResult,
  type SavedDraft, type UnitProblems,
} from "../lib/inventory-receipts";
import { preferredBranch, rememberBranch } from "../lib/last-branch";
import { useCosmeticGrades } from "../lib/use-cosmetic-grades";
import type { CosmeticGradeRow } from "../lib/internal-api";
import { nextRowId, type StagedRow, emptyPaste, seenFrom, unanalysedText, type PasteState } from "../lib/receive-list";
import { kardexPreview, soles } from "../lib/receive-review";
import { inspectionSummary, partsToInspect, TO_INSPECT } from "../lib/used-inspection";
import { readingOf } from "./UnitInspectionFields";
import { ErrorBox, Spinner } from "./InventoryUi";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "./internal-ui";
import { extractLabelBatch, NextStepBar } from "./NextStepBar";
import { ReceivingLeaveDialog, useReceivingNavigation } from "./useReceivingNavigation";
import { ReceivingCommercial } from "./ReceivingCommercial";
import { ReceivingFollowUp } from "./ReceivingFollowUp";
import { ReceivingLinesEditor, toReceiptProduct } from "./ReceivingLinesEditor";
import { ReceivingListStage } from "./ReceivingListStage";
import { isReviewShortcut } from "../lib/receive-bulk";
import { PasteTextsContext } from "./ReceivingUnitsBulk";
import { toPickerProduct } from "./ProductPicker";

export type ReceivingAccess = {
  /** `costs.view`: costs are neither asked nor sent without it. */
  costs: boolean;
  /** `products.manage`: only they are offered «crear artículo». */
  manageProducts: boolean;
  /** `products.view`: the supplier list and the publication centre. */
  viewProducts: boolean;
  /** `inventory.labels.print`: the links to the labels screen. */
  labels: boolean;
  /** `inventory.view` (INV-RECEIVE-FLOW-04): the links to stock, counts and used devices, which ask for it. */
  viewInventory?: boolean;
};

const STEPS = [
  { id: 1, label: "Procedencia" },
  { id: 2, label: "Artículos" },
  { id: 3, label: "Revisar y confirmar" },
  { id: 4, label: "Terminado" },
] as const;

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

const tail = (value: string) => (value.trim() ? `••••${value.trim().slice(-4)}` : "—");

/** The devices of one line as the review shows them: identifiers masked, costs only for who may see them. */
function ReviewUnits({ line, costs, prices, grades }: { line: DraftLine; costs: boolean; prices: boolean; grades: CosmeticGradeRow[] }) {
  const units = unitsInUse(line);
  if (units.length === 0) return null;
  return (
    <details className="mt-2 text-xs">
      <summary className="min-h-11 cursor-pointer py-2 text-muted">{units.length === 1 ? "Ver el equipo" : `Ver los ${units.length} equipos`}</summary>
      <ul className="space-y-1" aria-label={`Equipos de ${line.product.name}`}>
        {units.map((u, i) => {
          const grade = grades.find((g) => String(g.id) === u.grade)?.label;
          const condition = UNIT_CONDITIONS.find((c) => c.value === u.condition)?.label ?? u.condition;
          return (
            <li key={u.key} className="break-words">
              {`Equipo ${i + 1}${u.serial_number.trim() ? ` · serie ${tail(u.serial_number)}` : ""} · IMEI ${tail(u.imei)}${u.imei2.trim() ? ` · IMEI 2 ${tail(u.imei2)}` : ""} · ${condition}`}
              {u.condition !== "new" && u.battery.trim() ? ` · batería ${u.battery.trim().replace(/%$/, "")}%` : ""}
              {u.condition !== "new" && grade ? ` · ${grade}` : ""}
              {costs && u.cost.trim() ? ` · costo ${u.cost.trim()}` : ""}
              {/* INV-COM-01A: a used device with no price is received and waits; it is not offered online meanwhile. */}
              {isUsedLine(line.product) ? (prices && u.price.trim() ? ` · precio S/ ${u.price.trim()}` : " · sin precio propio (pendiente): no se vende en caja ni en línea hasta configurarlo") : ""}
              {/* USED-INTAKE-01: what was read of THIS device, and what is still «por inspeccionar» (never a block). */}
              {isUsedLine(line.product) ? <InspectionReview unit={u} /> : null}
            </li>
          );
        })}
      </ul>
    </details>
  );
}

/** USED-INTAKE-01 · one device's reading in the review: what was seen and what is still to inspect. */
function InspectionReview({ unit }: { unit: DraftUnit }) {
  const reading = readingOf(unit);
  const seen = inspectionSummary(reading);
  const pending = partsToInspect(reading);
  return (
    <>
      {seen ? <span className="block text-foreground">{seen}</span> : null}
      {pending.length ? <span className="block text-warning">{`${TO_INSPECT}: ${pending.join(", ")}`}</span> : null}
    </>
  );
}

function Progress({ step }: { step: number }) {
  return (
    <nav aria-label="Pasos de la recepción">
      <ol className="grid grid-cols-4 gap-1.5 sm:gap-3">
        {STEPS.map((s) => {
          const state = s.id === step ? "current" : s.id < step ? "done" : "todo";
          return (
            <li
              key={s.id}
              aria-current={state === "current" ? "step" : undefined}
              className={`min-w-0 rounded-lg border px-2 py-2 text-center text-[11px] leading-tight sm:text-xs ${
                state === "current" ? "border-foreground bg-foreground text-background font-bold"
                : state === "done" ? "border-success-border text-success font-semibold"
                : "border-bd-border text-muted"
              }`}
            >
              <span className="block text-[10px] uppercase tracking-widest opacity-70">Paso {s.id}</span>
              <span className="block break-words">{s.label}</span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

const SERVER_FIELDS: Record<string, keyof UnitProblems> = {
  serial_number: "serial_number", imei: "imei", imei2: "imei2", cost: "cost", sale_price: "price", public_notes: "publicNotes",
  // USED-INTAKE-01 — the device's own reading.
  functional_state: "functionalState", defects: "defects", accessories: "accessories", warranty_days: "warranty",
  screen_state: "screenState", biometrics_state: "biometricsState", cameras_state: "camerasState", repairs: "repairs",
  repairs_detail: "repairsDetail",
};

/**
 * What the server found, put next to the exact device row (`unit_issues`) or, for
 * the rest of a line's errors, on the line itself.
 */
export function serverProblems(
  data: ReceiptPreview, lineKeys: string[], unitKeys: string[][], show: (index: number, message: string) => string,
): Record<string, LineProblems> {
  const out: Record<string, LineProblems> = {};
  for (const l of data.lines) {
    const key = lineKeys[l.index];
    if (!key || (l.status !== "error" && l.duplicates.length === 0)) continue;
    const entry: LineProblems = { units: {} };
    const pinned = new Set<string>();
    for (const issue of l.unit_issues ?? []) {
      const unitKey = unitKeys[l.index]?.[issue.unit];
      if (!unitKey) continue;
      pinned.add(issue.message);
      // The server's field names, put on the field of the screen that holds them (INV-COM-01B: price and buyer notes).
      const field: keyof UnitProblems = SERVER_FIELDS[issue.field] ?? "row";
      const current: UnitProblems = entry.units[unitKey] ?? {};
      const text = show(l.index, issue.message);
      entry.units[unitKey] = { ...current, [field]: current[field] ? `${current[field]} ${text}` : text };
    }
    const rest = [...l.errors, ...l.duplicates].filter((m) => !pinned.has(m)).map((m) => show(l.index, m));
    if (rest.length) entry.line = rest.join(" ");
    out[key] = entry;
  }
  return out;
}

/** INV-TEXT-REVIEW-01 · the server's codes for a device that is a return (or a write-off), not a reception. */
const RETURN_CODES = new Set(["unit_sold", "unit_written_off"]);
/** Only a link into the orders of this panel is followed: anything else the server might send is not a link. */
const returnLink = (url: string | undefined): string | null => (url && /^\/admin\/orders(?:\/\d+)?$/.test(url) ? url : null);

/**
 * INV-TEXT-REVIEW-01 · «Se registrarán N unidades en M movimientos de entrada»: what the Kardex will show after
 * «Confirmar recepción», read from the lines on screen. Nothing is written by it; the confirmation stays one atomic step.
 */
function KardexPreview({ lines, branch, costs }: { lines: DraftLine[]; branch: string; costs: boolean }) {
  const k = kardexPreview(lines, { costs });
  if (k.movements === 0) return null;
  return (
    <section aria-label="Vista previa del Kardex" className="space-y-2 rounded-xl border border-bd-border bg-surface p-4 text-sm">
      <h3 className="text-sm font-semibold text-foreground">Lo que quedará en el Kardex</h3>
      <p className="text-foreground">
        {`Se registrarán ${plural(k.units, "unidad", "unidades")} en ${plural(k.movements, "movimiento de entrada", "movimientos de entrada")} (uno por artículo) en ${branch}.`}
      </p>
      <ul className="list-disc space-y-1 pl-5 text-xs text-foreground" aria-label="Entradas por artículo">
        {k.lines.map((l, i) => (
          <li key={`${l.productId}-${i}`} className="break-words">
            {`${l.name}: ${plural(l.units, l.kind === "units" ? "equipo" : "unidad", l.kind === "units" ? "equipos" : "unidades")}`}
            {costs ? (l.cost !== null ? ` · costo ${soles(l.cost)}` : " · sin costo") : ""}
            {costs && l.cost !== null && l.uncosted ? ` (${plural(l.uncosted, "sin costo", "sin costo")})` : ""}
          </li>
        ))}
      </ul>
      {costs ? (
        <p className="text-xs text-foreground">
          <strong>{k.totalCost !== null ? `Costo total: ${soles(k.totalCost)}` : "Costo total: sin costos indicados"}</strong>
          {k.totalCost !== null && k.uncosted ? ` · ${plural(k.uncosted, "unidad entra", "unidades entran")} sin costo` : ""}
        </p>
      ) : null}
      <p className="text-xs text-muted">Nada se registra hasta que confirmes, y se registra todo junto o nada.</p>
    </section>
  );
}

/** The kind of a duplicate, told from the server's own wording; neutral when it cannot be told. */
function duplicateGroups(duplicates: string[]): { title: string; items: string[] }[] {
  const repeated = duplicates.filter((d) => /repetid[oa]/i.test(d));
  const registered = duplicates.filter((d) => !/repetid[oa]/i.test(d) && /ya est[aá] registrad/i.test(d));
  const other = duplicates.filter((d) => !repeated.includes(d) && !registered.includes(d));
  const groups = [
    { title: "Repetidos en esta recepción:", items: repeated },
    { title: "Ya registrados en el sistema:", items: registered },
    { title: repeated.length + registered.length > 0 ? "Otros duplicados:" : "Duplicados:", items: other },
  ];
  return groups.filter((g) => g.items.length > 0);
}

const mergeProblems = (
  a: Record<string, LineProblems> | null, b: Record<string, LineProblems>,
): Record<string, LineProblems> => {
  const out: Record<string, LineProblems> = { ...(a ?? {}) };
  for (const [key, extra] of Object.entries(b)) {
    const base = out[key];
    out[key] = base ? { ...base, line: base.line ?? extra.line, units: { ...extra.units, ...base.units } } : extra;
  }
  return out;
};

const DRAFT_TEXT: Record<DraftSaveOutcome, string> = {
  saved: "Borrador guardado: si se recarga la página, podrás recuperarlo.",
  failed: "No se pudo guardar el borrador. Lo escrito sigue en esta página: no la recargues.",
  too_large: "Esta recepción es demasiado grande para guardarse como borrador: no recargues la página.",
  conflict: "Hay un borrador más reciente guardado: no se guardó lo de esta página.",
};

function draftSummary(draft: SavedDraft): string {
  const devices = draft.lines.reduce((n, l) => n + unitsInUse(l).length, 0);
  const parts = [plural(draft.lines.length, "artículo", "artículos")];
  if (devices > 0) parts.push(plural(devices, "equipo", "equipos"));
  if (draft.staged.length > 0) parts.push(plural(draft.staged.length, "fila de lista pegada", "filas de lista pegada"));
  return `Contiene ${parts.join(", ")}.`;
}

/** The expiry the server applied, in whole hours (it is adjustable there). */
function draftHours(draft: SavedDraft): number | null {
  const span = Date.parse(draft.expiresAt) - Date.parse(draft.updatedAt);
  return Number.isFinite(span) && span > 0 ? Math.round(span / 3_600_000) : null;
}

type PreviewState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error"; message: string; line: number | null }
  | { status: "ready"; data: ReceiptPreview; print: string };

/** The most supplier pages read (25 each): past it the list says it is partial. */
const SUPPLIER_PAGES = 40;

export function ReceivingWizard({
  access, scope, branches, defaultBranch = null, initialProductId = null,
}: {
  access: ReceivingAccess;
  /** Who is typing, and for which company: the draft kept in memory belongs to that pair only. */
  scope: DraftScope;
  /** Branches this person reaches (the server re-checks the one sent). */
  branches: { id: number; name: string }[];
  defaultBranch?: number | null;
  /** `?product=<id>`: a product already chosen (e.g. coming back from «crear artículo»). */
  initialProductId?: number | null;
}) {
  // Coming back from «crear artículo»: the draft kept in memory is given back ONCE, here.
  const [held] = useState(() => takeStashedDraft(scope));
  const [step, setStep] = useState<1 | 2 | 3 | 4>(() => (initialProductId !== null || (held?.lines.length ?? 0) > 0 || (held?.staged.length ?? 0) > 0 ? 2 : 1));
  const [origin, setOrigin] = useState<ReceiptOrigin>(() => {
    const only = branches.length === 1 ? branches[0].id : null;
    const fallback = preferredBranch(branches, only ?? defaultBranch);
    if (!held) return { branch: fallback, supplier: null, document_ref: "", notes: "" };
    const kept = held.origin.branch !== null && branches.some((b) => b.id === held.origin.branch);
    return { ...held.origin, branch: kept ? held.origin.branch : fallback };
  });
  const [lines, setLines] = useState<DraftLine[]>(() => held?.lines ?? []);
  // INV-INTAKE-BULK-01 review M1: «Pegar varios» text per line, not yet added. Memory of this page only (never in the
  // draft): it survives a closed panel and a step back, and «Siguiente» stops while some waits.
  const [pasteTexts, setPasteTexts] = useState<Record<string, string>>({});
  const pasteContext = useMemo(() => ({
    texts: pasteTexts,
    setText: (lineKey: string, text: string) => setPasteTexts((current) => ({ ...current, [lineKey]: text })),
  }), [pasteTexts]);
  // INV-RECEIVE-UX-02: the pasted list still to resolve. Memory of this page only, like the lines.
  const [staged, setStaged] = useState<StagedRow[]>(() => (held?.staged as StagedRow[] | undefined) ?? []);
  const [stagedNote, setStagedNote] = useState("");
  // INV-TEXT-03: the pasted text, kept here (memory of this page only) so a step back or a tab switch keeps it.
  // Coming back from «crear artículo», what was already analysed is rebuilt from the rows that came back.
  // INV-RECEIVE-FLOW-04: a list handed over from «Carga masiva» arrives as text to analyse, never as rows.
  const [paste, setPaste] = useState<PasteState>(() => ({
    ...emptyPaste(), seen: seenFrom((held?.staged as StagedRow[] | undefined) ?? []),
    ...(held?.pasted ? { raw: held.pasted.text, handed: { line: held.pasted.line } } : {}),
  }));
  // Rows of the list set aside for another reception: kept in memory, they do not hold this one back.
  const [parked, setParked] = useState<number[]>([]);
  // Row numbers are never reused while this wizard lives: an old «en espera» mark can meet no new row.
  const rowIds = useRef(1);
  // What the restored draft could not keep, said once and visibly.
  const [notices, setNotices] = useState<string[]>(() => {
    if (!held) return [];
    if (held.pasted) {
      return [access.manageProducts
        ? "Trajimos tu lista pegada en «Carga masiva». Elige la sucursal que recibe y sigue: en «Artículos» se analiza sola y escribes el precio de cada seminuevo."
        : "Trajimos tu lista pegada en «Carga masiva». Elige la sucursal que recibe y sigue: en «Artículos» se analiza sola. Los seminuevos entran pendientes de precio."];
    }
    const out = ["Recuperamos tu lista de la recepción."];
    if (held.origin.branch !== null && !branches.some((b) => b.id === held.origin.branch)) {
      out.push("La sucursal de tu lista ya no está disponible: elige otra en el primer paso.");
    }
    return out;
  });
  const [ambiguous, setAmbiguous] = useState(false);
  const supplierNow = useRef(held?.origin.supplier ?? null);
  const [suppliers, setSuppliers] = useState<SupplierRow[] | null>(null);
  const [supplierNote, setSupplierNote] = useState("");
  const [problems, setProblems] = useState<Record<string, LineProblems> | null>(null);
  const [focus, setFocus] = useState<{ lineKey: string; token: number; unitKey?: string } | null>(null);
  const [rawPreview, setPreview] = useState<PreviewState>({ status: "idle" });
  const [acceptedFor, setAcceptedFor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [result, setResult] = useState<ReceiptResult | null>(null);
  const [linkNote, setLinkNote] = useState("");
  const [limitNote, setLimitNote] = useState("");
  const [failureLine, setFailureLine] = useState<number | null>(null);
  // INV-DRAFT-01 · the draft on the server. `offer` is one found on arrival, waiting for the person to choose;
  // until the question is settled (`draftReady`) nothing is saved, so what is typed meanwhile cannot overwrite it.
  const [offer, setOffer] = useState<SavedDraft | null>(null);
  // Coming back from «crear artículo» with the question already settled, the lines in memory are the newest (the
  // server holds what the wizard that left saved): nothing to ask. With the question still open, it is asked again.
  const [draftReady, setDraftReady] = useState(() => Boolean(held?.draft?.settled));
  const [draftState, setDraftState] = useState<DraftSaveOutcome | null>(null);
  // Review of #303: «failed» — the server could not say whether a draft is kept (nothing is saved until it can);
  // `conflict` — a save was refused because the draft there is not the version this page saw (nothing more is saved
  // until the person reloads it or discards it).
  const [draftCheck, setDraftCheck] = useState<"idle" | "checking" | "failed">(() => (draftReady ? "idle" : "checking"));
  const [conflict, setConflict] = useState(false);
  /**
   * The version of the server draft this page last saw (its `updated_at`), named on every save so a draft changed
   * elsewhere, confirmed or discarded is never overwritten nor brought back. null: there is none; undefined: not
   * known (nothing is sent).
   */
  const draftVersion = useRef<string | null | undefined>(undefined);
  // One save at a time: each waits for the one before (`saveChain`); only the newest waiting change is kept
  // (`nextSave`), and one step per era takes it (`saveStep`). Coming back from «crear artículo», the chain starts
  // where the wizard that left ended, and the version is the one it ended with (set on arrival, below).
  const saveChain = useRef<Promise<unknown>>(Promise.resolve());
  const nextSave = useRef<(() => Promise<void>) | null>(null);
  const saveStep = useRef(-1);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Set once the reception is registered: no save leaves after it (until «Registrar otra recepción»). */
  const autosaveOff = useRef(false);
  const alive = useRef(true);
  /** Bumped when the draft is dropped: the answer of a save sent before says nothing about the screen after. */
  const draftEra = useRef(0);

  const attempt = useRef<{ key: string; print: string } | null>(null);
  const inFlight = useRef(false);
  const previewTicket = useRef(0);
  const lineKeys = useRef<string[]>([]);
  const unitKeys = useRef<string[][]>([]);
  const started = useRef(false);
  const tokens = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const moveFocus = useRef(true);
  const firstStep = useRef(true);
  const nextToken = () => ++tokens.current;

  useEffect(() => { supplierNow.current = origin.supplier; }, [origin.supplier]);

  // `?product=`: the product the person came back with (or followed a link to).
  useEffect(() => {
    if (initialProductId === null || started.current) return;
    started.current = true;
    void fetchAdminProductDetail(initialProductId).then(
      (loaded) => {
        const product = toReceiptProduct(toPickerProduct(loaded));
        setLines((current) => {
          const known = current.find((l) => l.product.id === product.id);
          if (known) { setFocus({ lineKey: known.key, token: nextToken() }); return current; }
          const line = newLine(product);
          setFocus({ lineKey: line.key, token: nextToken() });
          return [...current, line];
        });
      },
      (err) => setLinkNote(err instanceof Error && err.message ? err.message : "No se pudo cargar el artículo del enlace."),
    );
  }, [initialProductId]);

  // Supplier list: optional help, never a reason to stop.
  useEffect(() => {
    if (!access.viewProducts) return;
    let cancelled = false;
    void (async () => {
      try {
        const all: SupplierRow[] = [];
        let total = 0;
        for (let page = 1; page <= SUPPLIER_PAGES; page += 1) {
          const answer = await fetchSuppliers({ active: "true", page });
          if (cancelled) return;
          all.push(...answer.results);
          total = answer.count;
          if (answer.results.length === 0 || all.length >= total) break;
        }
        const complete = all.length >= total;
        setSuppliers(all);
        if (!complete) {
          setSupplierNote(`Se muestran los primeros ${all.length} de ${total} proveedores. Si no ves el tuyo, recibe sin proveedor y anota su nombre en las observaciones.`);
        } else {
          // A supplier carried over from a restored draft that this company no longer lists: out, visibly.
          const wanted = supplierNow.current;
          if (wanted !== null && !all.some((s) => s.id === wanted)) {
            setOrigin((current) => (current.supplier === wanted ? { ...current, supplier: null } : current));
            setNotices((n) => [...n, "El proveedor de tu lista ya no está disponible: elige otro o sigue sin proveedor."]);
          }
        }
      } catch {
        if (!cancelled) setSupplierNote("No se pudo cargar la lista de proveedores. Puedes seguir sin elegir uno.");
      }
    })();
    return () => { cancelled = true; };
  }, [access.viewProducts]);

  /**
   * Ask the server whether a draft is kept. «none» → saving starts; a draft with content → OFFERED, never applied
   * silently; a failure → nothing is saved and the person can retry (it is not «no draft»).
   */
  function checkDraft(afterConflict = false) {
    setDraftCheck("checking");
    readDraft(afterConflict);
  }

  function readDraft(afterConflict: boolean) {
    void fetchReceiptDraft().then((read) => {
      if (!alive.current) return;
      if (read.status === "failed") { setDraftCheck("failed"); return; }
      setDraftCheck("idle");
      setConflict(false);
      if (read.status === "found") {
        draftVersion.current = read.draft.updatedAt || undefined;
        if (read.draft.lines.length > 0 || read.draft.staged.length > 0) {
          setDraftReady(false);
          setOffer(read.draft);
          return;
        }
      } else {
        draftVersion.current = null;
        if (afterConflict) setNotices((n) => ["Ya no hay un borrador guardado (se confirmó o se descartó): lo que ves aquí se vuelve a guardar.", ...n]);
      }
      setDraftReady(true);
    });
  }

  // INV-DRAFT-01 · on arrival, a draft left on the server is OFFERED, never applied silently.
  useEffect(() => {
    alive.current = true;
    const handed = held?.draft;
    if (handed?.settled) {
      saveChain.current = handed.idle.catch(() => undefined).then(() => { draftVersion.current = handed.version(); });
    }
    if (!draftReady) readDraft(false);
    return () => { alive.current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on arrival
  }, []);

  /** Queue a save: it starts when the one in flight ends; a newer one waiting replaces it. */
  function scheduleSave(job: () => Promise<void>) {
    nextSave.current = job;
    if (saveStep.current === draftEra.current) return; // a step of this era will take it
    const era = draftEra.current;
    saveStep.current = era;
    saveChain.current = saveChain.current.catch(() => undefined).then(() => {
      if (era !== draftEra.current) return; // dropped meanwhile: the newer era has its own step
      saveStep.current = -1;
      const run = nextSave.current;
      nextSave.current = null;
      return run ? run() : undefined;
    });
  }

  // INV-DRAFT-01 · autosave, DRAFT_SAVE_DELAY_MS after the last change, while there is something to keep. Not after
  // the reception is registered, not in a version conflict, and not once the session ended.
  useEffect(() => {
    if (!draftReady || conflict || step === 4 || autosaveOff.current || isEnded()) return;
    const keep = lines.length > 0 || staged.length > 0;
    if (!keep && draftVersion.current === null) return;
    const payload = keep ? draftPayload(origin, lines, staged, { costs: access.costs }) : null;
    const branch = origin.branch;
    const timer = setTimeout(() => {
      saveTimer.current = null;
      if (isEnded() || autosaveOff.current) return;
      const era = draftEra.current;
      scheduleSave(async () => {
        if (era !== draftEra.current || autosaveOff.current || isEnded()) return;
        const base = draftVersion.current;
        if (base === undefined) return; // the version is not known: nothing is sent
        if (!payload) {
          // Everything was taken out: a stale draft is not offered next time.
          if (base === null) return;
          setDraftState(null);
          if (await deleteReceiptDraft()) draftVersion.current = null;
          return;
        }
        const saved = await saveReceiptDraft(branch, payload, base);
        if (era !== draftEra.current) return;
        if (saved.outcome === "conflict") {
          setConflict(true);
          setDraftState(null);
          return;
        }
        if (saved.outcome === "saved") draftVersion.current = saved.version ?? undefined;
        setDraftState(saved.outcome === "saved" && saved.version === null ? "failed" : saved.outcome);
      });
    }, DRAFT_SAVE_DELAY_MS);
    saveTimer.current = timer;
    return () => { clearTimeout(timer); saveTimer.current = null; };
  }, [draftReady, conflict, step, origin, lines, staged, access.costs]);

  /** Forget the server draft: after a reception, «Registrar otra recepción», «Descartar» or a conflict discarded. */
  function dropServerDraft() {
    draftEra.current += 1;
    nextSave.current = null;
    const era = draftEra.current;
    draftVersion.current = undefined; // until the deletion answers
    setDraftState(null);
    saveChain.current = saveChain.current.catch(() => undefined).then(async () => {
      await deleteReceiptDraft();
      // Gone or not, the next save names «none»: if it is still there, the server says so (409), never overwrites.
      if (era === draftEra.current) draftVersion.current = null;
    });
  }

  /** «Ver el borrador guardado»: read it again and offer it (or say it is gone). */
  function reviewSavedDraft() {
    draftEra.current += 1;
    nextSave.current = null;
    setDraftState(null);
    checkDraft(true);
  }

  /** «Descartar el guardado y seguir»: delete what the server keeps and save this page from scratch. */
  function discardSavedAndContinue() {
    dropServerDraft();
    setConflict(false);
  }

  function recoverDraft() {
    if (!offer) return;
    const found = offer;
    setOffer(null);
    setDraftReady(true);
    const reachable = found.branch !== null && branches.some((b) => b.id === found.branch);
    const branch = reachable ? found.branch : origin.branch;
    const supplier = found.origin.supplier !== null && suppliers && !supplierNote && !suppliers.some((s) => s.id === found.origin.supplier)
      ? null : found.origin.supplier;
    setOrigin({ ...found.origin, branch, supplier });
    // Anything added meanwhile (a product followed from a link) stays after the recovered lines.
    setLines((current) => [...found.lines, ...current.filter((l) => !found.lines.some((r) => r.product.id === l.product.id))]);
    if (staged.length === 0 && found.staged.length > 0) {
      const rows = found.staged as StagedRow[];
      setStaged(rows);
      setPaste((current) => ({ ...current, seen: seenFrom(rows) }));
    }
    const said = [`Recuperamos el borrador guardado ${draftAge(found.updatedAt)}.`];
    if (found.origin.branch !== null && !reachable) said.push("La sucursal del borrador ya no está disponible: elige otra en el primer paso.");
    setNotices((n) => [...said, ...n]);
    if (step === 1 && branch !== null) goTo(2);
  }

  function discardDraft() {
    setOffer(null);
    setDraftReady(true);
    dropServerDraft();
  }

  // Browser navigation: one history entry per step, and a question before leaving with something to lose.
  const usedOnScreen = staged.some((r) => r.condition !== "new") || lines.some((l) => l.units.some((u) => u.condition !== "new"));
  const grades = useCosmeticGrades(access.viewProducts && step === 2 && usedOnScreen, scope.company);
  const nav = useReceivingNavigation({
    step,
    onStep: (next) => { moveFocus.current = true; setStep(next); window.scrollTo?.({ top: 0 }); },
    guard: step < 4 && (lines.length > 0 || staged.length > 0 || unanalysedText(paste) || busy || ambiguous),
    strong: step < 4 && (busy || ambiguous),
    finished: step === 4,
  });

  const built = useMemo(
    () => (origin.branch === null ? null : buildReceiptBody(origin, lines, { costs: access.costs, prices: access.manageProducts })),
    [origin, lines, access.costs, access.manageProducts],
  );
  const print = built ? fingerprint(built.body) : "";

  // Anything typed after the review makes the review (and the tick) stale.
  const preview: PreviewState = rawPreview.status === "ready" && rawPreview.print !== print ? { status: "idle" } : rawPreview;
  const accepted = acceptedFor === print;

  const runPreview = useCallback(async () => {
    if (!built) return;
    const ticket = ++previewTicket.current;
    setPreview({ status: "loading" });
    setAcceptedFor(null);
    setFailure(null);
    lineKeys.current = built.lineKeys;
    unitKeys.current = built.unitKeys;
    try {
      const data = await previewReceipt(built.body);
      if (ticket === previewTicket.current) setPreview({ status: "ready", data, print: fingerprint(built.body) });
    } catch (err) {
      if (ticket === previewTicket.current) {
        setPreview({
          status: "error", message: err instanceof Error ? err.message : "No se pudo revisar la recepción.",
          line: err instanceof ReceiptApiError ? err.line : null,
        });
      }
    }
  }, [built]);

  // Each step change puts the cursor on that step's heading (a screen reader announces it), unless the
  // caller is about to focus something more specific («Corregir» lands on the exact field).
  useEffect(() => {
    if (firstStep.current) { firstStep.current = false; return; }
    if (moveFocus.current) heading.current?.focus();
    moveFocus.current = true;
  }, [step]);

  function goTo(next: 1 | 2 | 3 | 4, focusHeading = true, mode: "auto" | "replace" | "push" | "none" = "auto") {
    moveFocus.current = focusHeading;
    if (mode === "none") { /* the history was already put right by the caller */ }
    else if (mode === "replace") nav.replaceStep(next);
    else if (mode === "push" || next > step) nav.pushStep(next);
    else if (next < step) nav.popStep();
    setStep(next);
    if (typeof window !== "undefined") window.scrollTo?.({ top: 0 });
  }

  function next() {
    if (step === 1) {
      if (origin.branch === null) return;
      goTo(2);
    } else if (step === 2) {
      // A pasted message nobody analysed is not lost by moving on: it is said first.
      if (unanalysedText(paste)) {
        setStagedNote("Hay texto pegado sin analizar en «Pegar una lista»: pulsa «Analizar» o vacía el cuadro antes de seguir.");
        return;
      }
      const unpasted = lines.filter((l) => pasteTexts[l.key]?.trim());
      if (unpasted.length > 0) {
        setStagedNote(`Hay series o IMEI sin agregar en «Pegar varios» de ${unpasted.map((l) => `«${l.product.name}»`).join(", ")}: pulsa «Revisar lo pegado» y «Agregar», o vacía el cuadro antes de seguir.`);
        return;
      }
      const unsettled = staged.filter((r) => !parked.includes(r.id));
      if (unsettled.length > 0) {
        // Nothing enters half-way: the rest of the list is resolved, added, discarded or set aside first.
        setStagedNote(`Quedan ${plural(unsettled.length, "fila", "filas")} de la lista sin agregar. Usa «Siguiente error», agrégalas a la recepción, descártalas o déjalas para otra recepción.`);
        return;
      }
      setStagedNote("");
      if (lines.length === 0) { setProblems({}); return; }
      const tooMany = limitProblem(lines);
      if (tooMany) { setLimitNote(tooMany); return; }
      setLimitNote("");
      const found = validateLines(lines, { costs: access.costs, prices: access.manageProducts });
      setProblems(found);
      if (hasProblems(found)) {
        const firstKey = lines.find((l) => found[l.key])?.key;
        if (firstKey) setFocus({ lineKey: firstKey, token: nextToken() });
        return;
      }
      goTo(3);
      void runPreview();
    }
  }

  function fix(index: number) {
    if (ambiguous) return; // an unanswered confirmation: nothing is edited until it is settled
    const key = lineKeys.current[index];
    goTo(2, !lineKeys.current[index]);
    if (!key) return;
    // The first device the server pointed at, so the cursor lands on the exact row.
    const first = preview.status === "ready" ? preview.data.lines.find((l) => l.index === index)?.unit_issues?.[0] : undefined;
    setFocus({ lineKey: key, token: nextToken(), unitKey: first ? unitKeys.current[index]?.[first.unit] : undefined });
  }

  async function confirm() {
    if (inFlight.current || !built || preview.status !== "ready") return;
    const now = fingerprint(built.body);
    if (preview.print !== now) return;
    // ONE key per attempt: reused on retry, replaced only when the content changed.
    if (!attempt.current || attempt.current.print !== now) {
      const key = newReceiptKey();
      if (!key) {
        setFailure("Este navegador no puede generar la clave de seguridad de la recepción. Abre la página en una conexión segura (https) o usa otro navegador.");
        return;
      }
      attempt.current = { key, print: now };
    }
    inFlight.current = true;
    setBusy(true);
    setFailure(null);
    setFailureLine(null);
    try {
      const done = await confirmReceipt(built.body, attempt.current.key);
      attempt.current = null; // a success spends the key
      setAmbiguous(false);
      // The server deleted the draft with the reception: no save leaves after it (a change waiting for its timer
      // included), and the deletion covers a save that was still on its way (the server refuses it anyway: its
      // version is gone).
      autosaveOff.current = true;
      if (saveTimer.current) { clearTimeout(saveTimer.current); saveTimer.current = null; }
      dropServerDraft();
      rememberBranch(origin.branch);
      setResult(done);
      // The text did its job: it is not kept after the reception (what it produced already left the list).
      // What was analysed is rebuilt from the rows still waiting (set aside for another reception), nothing else.
      setPaste({ ...emptyPaste(), seen: seenFrom(staged.filter((r) => parked.includes(r.id))) });
      goTo(4, true, "replace");
    } catch (err) {
      const api = err instanceof ReceiptApiError ? err : null;
      if (api?.preview) {
        // The server refused the whole reception and wrote nothing: show its review.
        // A refusal of the whole reception on a retry proves nothing was saved under this key (the server
        // looks the key up first), so it is safe to correct and confirm again.
        setAmbiguous(false);
        setPreview({ status: "ready", data: api.preview, print: now });
        setFailure("No se registró nada: hay artículos con problemas. Corrígelos y vuelve a confirmar.");
      } else if (api?.code === "idempotency_conflict") {
        // The same key met different content: this attempt is over, the next one gets a new key.
        attempt.current = null;
        setAmbiguous(false);
        setFailure("Esta recepción cambió respecto al intento anterior y no se registró. Revisa los datos y pulsa «Confirmar» otra vez.");
      } else if (api?.code === "busy") {
        // Another reception holds the same shelf or devices: nothing was saved, the key and the content stay.
        setFailure("Otra recepción está en curso; vuelve a intentarlo en unos segundos.");
      } else if (api?.ambiguous) {
        // No answer: it may be saved. The key and the content are frozen until it is settled.
        setAmbiguous(true);
        setFailure(null);
      } else {
        setFailure(err instanceof Error ? err.message : "No se pudo registrar la recepción.");
        setFailureLine(api?.line ?? null);
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  function another() {
    // Branch and supplier stay; what belongs to THIS delivery is emptied.
    setLines([]);
    setPasteTexts({});
    setStagedNote("");
    // What waited for another reception is this reception's list now.
    setParked([]);
    setOrigin((current) => ({ ...current, document_ref: "", notes: "" }));
    setPreview({ status: "idle" });
    setProblems(null);
    setResult(null);
    setFailure(null);
    setAmbiguous(false);
    setNotices([]);
    attempt.current = null;
    autosaveOff.current = false;
    dropServerDraft();
    // The history goes back to the start of this flow and steps forward from there.
    nav.restart();
    goTo(2, true, "none");
  }

  /** «Revisé el historial y no se registró nada»: the person's word that the attempt did not happen. */
  function discardAttempt() {
    attempt.current = null;
    setAmbiguous(false);
    setFailure(null);
  }

  /** The server counts the devices SENT («Equipo 2»); the screen numbers every row. Say the screen's number. */
  const show = (index: number, message: string): string => {
    const lineKey = built?.lineKeys[index];
    const line = lines.find((l) => l.key === lineKey);
    return message.replace(/\bEquipo (\d+)\b/g, (whole, n) => {
      const unitKey = built?.unitKeys[index]?.[Number(n) - 1];
      const at = line && unitKey ? line.units.findIndex((u) => u.key === unitKey) : -1;
      return at >= 0 ? `Equipo ${at + 1}` : whole;
    });
  };

  const fromServer = rawPreview.status === "ready" && rawPreview.print === print && built
    ? serverProblems(rawPreview.data, built.lineKeys, built.unitKeys, show) : {};
  const shownProblems = mergeProblems(problems, fromServer);
  const canContinueFromOrigin = origin.branch !== null;

  const previewErrors = preview.status === "ready" ? preview.data.lines.some((l) => l.status === "error") : true;
  const badLines = preview.status === "ready"
    ? preview.data.lines.filter((l) => l.status === "error" || l.duplicates.length > 0).length : 0;
  const canConfirm = preview.status === "ready" && preview.data.ok && !previewErrors && accepted && !busy;

  return (
    <div className="space-y-6">
      <Progress step={step} />
      <p className="sr-only" aria-live="polite">{`Paso ${step} de 4: ${STEPS[step - 1].label}`}</p>

      {linkNote ? <ErrorBox message={linkNote} /> : null}
      {step < 4 && notices.length > 0 ? (
        <div className="space-y-1">
          {notices.map((n) => <p key={n} role="status" className="rounded-lg border border-bd-border bg-surface px-3 py-2 text-xs text-foreground">{n}</p>)}
        </div>
      ) : null}
      {step < 4 && offer ? (
        <section aria-label="Borrador guardado" className="space-y-3 rounded-xl border border-bd-border bg-surface p-4 text-sm text-foreground">
          <p className="font-semibold">Tienes una recepción sin terminar guardada {draftAge(offer.updatedAt)}.</p>
          <p className="text-muted">
            {draftSummary(offer)} Se guarda en el servidor, sólo para ti en esta empresa, y se borra sola
            {draftHours(offer) ? ` si pasan ${draftHours(offer)} h sin cambios` : ""}. Mientras no elijas, lo que escribas aquí no se guarda como borrador.
          </p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={`${internalPrimaryButtonClass} min-h-11`} onClick={recoverDraft}>
              {`Recuperar el borrador guardado (${draftAge(offer.updatedAt)})`}
            </button>
            <button type="button" className={`${internalButtonClass} min-h-11`} onClick={discardDraft}>Descartar</button>
          </div>
        </section>
      ) : null}
      {step < 4 && conflict ? (
        <section aria-label="Borrador en conflicto" className="space-y-3 rounded-xl border border-warning bg-surface p-4 text-sm text-foreground">
          <p role="alert" className="font-semibold">
            Hay un borrador más reciente guardado (u otra pestaña lo cambió, o ya se confirmó). Recárgalo o descártalo para seguir guardando.
          </p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={`${internalPrimaryButtonClass} min-h-11`} onClick={reviewSavedDraft} disabled={draftCheck === "checking"}>
              Ver el borrador guardado
            </button>
            <button type="button" className={`${internalButtonClass} min-h-11`} onClick={discardSavedAndContinue}>
              Descartar el guardado y seguir
            </button>
          </div>
        </section>
      ) : null}
      {step < 4 && draftCheck === "failed" ? (
        <section aria-label="Borrador sin comprobar" className="space-y-3 rounded-xl border border-warning bg-surface p-4 text-sm text-foreground">
          <p role="alert" className="font-semibold">No se pudo comprobar si hay un borrador guardado</p>
          <p className="text-muted">Mientras tanto, lo que escribas aquí no se guarda como borrador: no recargues la página.</p>
          <button type="button" className={`${internalButtonClass} min-h-11`} onClick={() => checkDraft(conflict)}>Reintentar</button>
        </section>
      ) : null}
      {nav.prompt ? <ReceivingLeaveDialog prompt={nav.prompt} onStay={nav.stay} onLeave={nav.leave} /> : null}

      {step === 1 ? (
        <section aria-labelledby="step-origin" className="space-y-5 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
          <div>
            <h2 id="step-origin" ref={heading} tabIndex={-1} className="text-base font-semibold text-foreground outline-none">¿De dónde viene y adónde llega?</h2>
            <p className="mt-1 text-sm text-muted">
              Elige la sucursal que recibe la mercadería. El proveedor y el documento son opcionales, pero ayudan a
              encontrar esta compra después.
            </p>
          </div>
          <fieldset>
            {/* INV-OPENING-01 — what this entry IS in the Kardex. */}
            <legend className="block text-xs font-semibold text-foreground">Tipo de ingreso</legend>
            <div className="mt-1.5 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {/* The help sits OUTSIDE the <label> and is linked by aria-describedby, so the radio's name stays short. */}
              {ENTRY_KINDS.map((kind) => (
                <div key={kind.value} className="rounded-lg border border-bd-border p-3 text-sm">
                  <label className="flex min-h-11 items-start gap-2">
                    <input
                      type="radio" name="receive-entry-kind" value={kind.value} className="mt-1"
                      checked={(origin.entry_kind ?? "purchase") === kind.value}
                      onChange={() => setOrigin({ ...origin, entry_kind: kind.value })}
                      aria-describedby={`receive-entry-${kind.value}-help`}
                    />
                    <span className="font-semibold text-foreground">{kind.label}</span>
                  </label>
                  <p id={`receive-entry-${kind.value}-help`} className="ml-6 text-xs text-muted">{kind.help}</p>
                </div>
              ))}
            </div>
          </fieldset>
          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <label htmlFor="receive-branch" className="block text-xs font-semibold text-foreground">Sucursal que recibe *</label>
              <select
                id="receive-branch" value={origin.branch ?? ""}
                onChange={(e) => setOrigin({ ...origin, branch: e.target.value ? Number(e.target.value) : null })}
                className={`mt-1.5 min-h-11 ${internalInputClass}`}
              >
                <option value="">Elige una sucursal</option>
                {branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
              </select>
              {branches.length === 0 ? (
                <p className="mt-1 text-xs text-warning">No tienes ninguna sucursal asignada: pide que te asignen una para poder recibir.</p>
              ) : null}
            </div>
            {access.viewProducts ? (
              <div>
                <label htmlFor="receive-supplier" className="block text-xs font-semibold text-foreground">Proveedor (opcional)</label>
                <select
                  id="receive-supplier" value={origin.supplier ?? ""}
                  onChange={(e) => setOrigin({ ...origin, supplier: e.target.value ? Number(e.target.value) : null })}
                  className={`mt-1.5 min-h-11 ${internalInputClass}`}
                >
                  <option value="">Sin proveedor</option>
                  {(suppliers ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
                {supplierNote ? <p role="status" className="mt-1 text-xs text-warning">{supplierNote}</p> : null}
              </div>
            ) : null}
            <div>
              <label htmlFor="receive-doc" className="block text-xs font-semibold text-foreground">Referencia del documento (opcional)</label>
              <input
                id="receive-doc" value={origin.document_ref} maxLength={DOCUMENT_REF_MAX} autoComplete="off"
                onChange={(e) => setOrigin({ ...origin, document_ref: e.target.value })}
                placeholder="Ej.: factura F001-234 o guía 0001-55"
                className={`mt-1.5 min-h-11 ${internalInputClass}`}
              />
              <p className="mt-1 text-xs text-muted">{origin.document_ref.length}/{DOCUMENT_REF_MAX}</p>
            </div>
            <div className="md:col-span-2">
              <label htmlFor="receive-notes" className="block text-xs font-semibold text-foreground">Observaciones (opcional)</label>
              <textarea
                id="receive-notes" value={origin.notes} maxLength={NOTES_MAX} rows={3}
                onChange={(e) => setOrigin({ ...origin, notes: e.target.value })}
                placeholder="Ej.: caja golpeada, falta un cargador…"
                className={`mt-1.5 ${internalInputClass}`}
              />
              <p className="mt-1 text-xs text-muted">{origin.notes.length}/{NOTES_MAX}</p>
            </div>
          </div>
        </section>
      ) : null}

      {step === 2 ? (
        <section
          aria-labelledby="step-items" className="space-y-4"
          // INV-INTAKE-BULK-01: Ctrl/⌘+Enter is «Siguiente: revisar» (same checks). Caught before the field's own Enter
          // (the scanner chain, the search), so it never adds a row or searches on the way.
          onKeyDownCapture={(e) => {
            if (!isReviewShortcut(e) || e.nativeEvent.isComposing) return;
            // A box with its own Ctrl/⌘+Enter («Pegar varios») keeps it: what is pasted there is never left behind.
            if (e.target instanceof Element && e.target.closest('[data-review-shortcut="off"]')) return;
            e.preventDefault();
            e.stopPropagation();
            next();
          }}
        >
          <div>
            <h2 id="step-items" ref={heading} tabIndex={-1} className="text-base font-semibold text-foreground outline-none">¿Qué llegó?</h2>
            <p className="mt-1 text-sm text-muted">
              Agrega cada artículo. Los equipos con serie se anotan uno por uno (serie e IMEI); los accesorios, por
              cantidad. Puedes mezclar varios en la misma recepción.
            </p>
            <p className="mt-1 text-xs text-muted">
              Atajo: Ctrl + Enter (⌘ + Enter en Mac) pasa a «Revisar» cuando todo está completo; si falta algo, lo marca.
            </p>
          </div>
          <PasteTextsContext.Provider value={pasteContext}>
            <ReceivingLinesEditor
              lines={lines}
              onLines={(next) => { setLines(next); if (problems) setProblems(validateLines(next, { costs: access.costs, prices: access.manageProducts })); }}
              canCosts={access.costs}
              canManageProducts={access.manageProducts}
              problems={shownProblems && hasProblems(shownProblems) ? shownProblems : null}
              focus={focus}
              onCreateArticle={() => stashDraft(origin, lines, scope, staged, {
                // Settled only when nothing is pending an answer: the wizard that comes back asks again otherwise.
                settled: draftReady && !offer && !conflict && draftCheck === "idle",
                idle: saveChain.current,
                version: () => draftVersion.current,
              })}
              grades={grades}
              listPending={staged.length}
              listFirst={Boolean(paste.handed)}
              listPanel={(
                <ReceivingListStage
                  paste={paste}
                  onPaste={(update) => { setPaste(update); setStagedNote(""); }}
                  rows={staged}
                  onRows={(update) => { setStaged(update); setStagedNote(""); }}
                  parked={parked}
                  issueRowIds={(count) => {
                    const first = nextRowId(staged, rowIds.current);
                    rowIds.current = first + count;
                    return first;
                  }}
                  onPark={(ids) => { setParked(ids); setStagedNote(""); }}
                  lines={lines}
                  onLines={(next) => { setLines(next); if (problems) setProblems(validateLines(next, { costs: access.costs, prices: access.manageProducts })); }}
                  costs={access.costs}
                  prices={access.manageProducts}
                  canCreateCatalog={access.manageProducts}
                  companyId={scope.company}
                  grades={grades}
                  toReceiptProduct={toReceiptProduct}
                />
              )}
            />
          </PasteTextsContext.Provider>
          {stagedNote ? <p role="alert" className="text-sm text-danger">{stagedNote}</p> : null}
          {draftState ? <p className={`text-xs ${draftState === "saved" ? "text-muted" : "text-warning"}`}>{DRAFT_TEXT[draftState]}</p> : null}
          {limitNote ? <p role="alert" className="text-sm text-danger">{limitNote}</p> : null}
          {problems && lines.length === 0 ? (
            <p role="alert" className="text-sm text-danger">Agrega al menos un artículo para continuar.</p>
          ) : null}
          {problems && hasProblems(problems) ? (
            <p role="alert" className="text-sm text-danger">
              Revisa los campos marcados en rojo: hay datos que faltan o están repetidos.
            </p>
          ) : null}
        </section>
      ) : null}

      {step === 3 ? (
        <section aria-labelledby="step-review" className="space-y-4">
          <div>
            <h2 id="step-review" ref={heading} tabIndex={-1} className="text-base font-semibold text-foreground outline-none">Revisa antes de registrar</h2>
            <p className="mt-1 text-sm text-muted">
              Todavía no se guardó nada. Esto es lo que pasará cuando confirmes.
            </p>
          </div>

          {staged.length > 0 ? (
            <p role="status" className="rounded-lg border border-bd-border bg-surface px-3 py-2 text-xs text-foreground">
              {`${plural(staged.length, "fila", "filas")} de la lista ${staged.length === 1 ? "queda" : "quedan"} en espera: no ${staged.length === 1 ? "entra" : "entran"} a esta recepción.`}
            </p>
          ) : null}

          {preview.status === "loading" ? <Spinner label="Revisando la recepción…" /> : null}
          {preview.status === "error" ? (
            <div className="space-y-3">
              <ErrorBox message={preview.message} />
              <div className="flex flex-wrap gap-2">
                <button type="button" className={`${internalButtonClass} min-h-11`} onClick={() => void runPreview()}>Reintentar</button>
                <button type="button" className={`${internalButtonClass} min-h-11`} onClick={() => (preview.line !== null ? fix(preview.line) : goTo(2))}>
                  {preview.line !== null ? "Ir a ese artículo" : "Volver a los artículos"}
                </button>
              </div>
            </div>
          ) : null}
          {preview.status === "idle" ? (
            <div className="space-y-3">
              <p className="text-sm text-muted">Cambiaste algo después de revisar. Vuelve a revisar para poder confirmar.</p>
              <button type="button" className={`${internalPrimaryButtonClass} min-h-11`} onClick={() => void runPreview()}>Revisar de nuevo</button>
            </div>
          ) : null}

          {preview.status === "ready" ? (
            <>
              <dl className="grid gap-3 rounded-xl border border-bd-border bg-surface p-4 text-sm sm:grid-cols-3">
                <div><dt className="text-xs text-muted">Sucursal</dt><dd className="font-semibold text-foreground">{preview.data.branch.name}</dd></div>
                <div><dt className="text-xs text-muted">Proveedor</dt><dd className="font-semibold text-foreground">{preview.data.supplier?.name ?? "Sin proveedor"}</dd></div>
                <div><dt className="text-xs text-muted">Tipo de ingreso</dt><dd className="font-semibold text-foreground">{entryKindLabel(preview.data.entry_kind ?? origin.entry_kind)}</dd></div>
                <div><dt className="text-xs text-muted">Documento</dt><dd className="break-words font-semibold text-foreground">{preview.data.document_ref || "Sin referencia"}</dd></div>
              </dl>

              {/* The server totals count only the lines that are ok: with a problem they would read «0», so they are not shown. */}
              {previewErrors || !preview.data.ok ? (
                <p className="text-sm font-semibold text-danger" role="status">
                  No se puede confirmar todavía: corrige {plural(badLines, "línea", "líneas")}.
                </p>
              ) : (
                <>
                  <p className="text-sm text-foreground" role="status">
                    {receiptTotalsText(preview.data.totals, "future")}
                  </p>
                  <KardexPreview lines={lines} branch={preview.data.branch.name} costs={access.costs} />
                </>
              )}

              <ul className="space-y-3" aria-label="Detalle por artículo">
                {preview.data.lines.map((l) => (
                  <li key={l.index} className={`rounded-xl border p-4 ${l.status === "error" || l.duplicates.length ? "border-danger" : "border-bd-border"} bg-surface`}>
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="break-words text-sm font-semibold text-foreground">{l.product.name}</p>
                        <p className="text-xs text-muted">
                          Se usa el artículo que ya existe{l.product.sku ? ` (${l.product.sku})` : ""}.{" "}
                          {l.status === "error" || l.duplicates.length > 0
                            ? "Esta línea tiene errores; corrígela para poder confirmar."
                            : <>
                              {lineReceiveText(l.kind, l.will_receive)}{" "}
                              {l.labels > 0 ? `${plural(l.labels, "etiqueta", "etiquetas")}.` : ""}
                            </>}
                        </p>
                      </div>
                      {l.status === "error" || l.duplicates.length > 0 ? (
                        <button
                          type="button" className={`${internalButtonClass} min-h-11`} aria-label={`Corregir ${l.product.name}`}
                          disabled={ambiguous} title={ambiguous ? "Disponible cuando se aclare si la recepción ya se registró." : undefined}
                          onClick={() => fix(l.index)}
                        >
                          Corregir
                        </button>
                      ) : null}
                    </div>
                    {l.errors.length ? (
                      <ul role="alert" className="mt-2 list-disc space-y-1 pl-5 text-xs text-danger">{l.errors.map((e) => <li key={e}>{show(l.index, e)}</li>)}</ul>
                    ) : null}
                    {/* INV-TEXT-REVIEW-01: a device the company sold is a return, not a reception — said apart, with its way back. */}
                    {(l.unit_issues ?? []).filter((issue) => issue.code && RETURN_CODES.has(issue.code)).map((issue) => {
                      const link = returnLink(issue.return_url);
                      return (
                        <div key={issue.message} role="alert" className="mt-2 space-y-1 rounded-lg border border-danger p-2 text-xs text-danger">
                          <p><strong className="mr-1 rounded-full border border-danger px-2 py-0.5">Conflicto</strong>{show(l.index, issue.message)}</p>
                          {link ? (
                            <a href={link} target="_blank" rel="noopener noreferrer" data-receiving-leave="ok" className="inline-flex min-h-11 items-center font-semibold underline">
                              Registrar como devolución (se abre en otra pestaña)
                            </a>
                          ) : null}
                        </div>
                      );
                    })}
                    {duplicateGroups(l.duplicates.filter((d) => !(l.unit_issues ?? []).some((issue) => issue.message === d && issue.code && RETURN_CODES.has(issue.code)))).map((group) => (
                      <div key={group.title} role="alert" className="mt-2 text-xs text-danger">
                        <p className="font-semibold">{group.title}</p>
                        <ul className="list-disc pl-5">{group.items.map((d) => <li key={d}>{show(l.index, d)}</li>)}</ul>
                      </div>
                    ))}
                    {/* INV-INTAKE-GUARD-01: by quantity, a device variant can never be counted by device again. */}
                    {l.status === "ok" && locksTracking(l) ? (
                      <p role="alert" className="mt-2 rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-xs font-semibold text-foreground">
                        Entra por cantidad y no se podrá deshacer: con stock, este artículo ya no podrá pasar a control
                        por equipo. Si cada equipo tiene serie o IMEI, vuelve a «Artículos» y recíbelo por equipo.
                      </p>
                    ) : null}
                    {l.warnings.length ? (
                      <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-warning">{l.warnings.map((w) => <li key={w}>{show(l.index, w)}</li>)}</ul>
                    ) : null}
                    {l.status === "ok" ? <ReceivingCommercial line={l} canViewProducts={access.viewProducts} /> : null}
                    {l.kind === "units" ? (() => {
                      const draft = lines.find((d) => d.key === built?.lineKeys[l.index]);
                      return draft ? <ReviewUnits line={draft} costs={access.costs} prices={access.manageProducts} grades={grades} /> : null;
                    })() : null}
                  </li>
                ))}
              </ul>

              {previewErrors || !preview.data.ok ? (
                <p role="alert" className="text-sm text-danger">
                  Hay artículos con problemas. Usa «Corregir» para arreglarlos; mientras tanto no se puede confirmar.
                </p>
              ) : (
                <label className="flex items-start gap-3 rounded-lg border border-bd-border p-3 text-sm text-foreground">
                  <input
                    type="checkbox" checked={accepted} onChange={(e) => setAcceptedFor(e.target.checked ? print : null)}
                    className="mt-0.5 h-5 w-5 accent-[var(--primary)]"
                  />
                  <span>Revisé los datos y quiero registrar esta recepción en {preview.data.branch.name}.</span>
                </label>
              )}
            </>
          ) : null}

          {ambiguous ? (
            <div role="alert" className="space-y-3 rounded-xl border border-warning-border bg-warning-surface p-4 text-sm text-foreground">
              <p className="font-semibold">Puede que la recepción ya se haya registrado.</p>
              <p className="text-muted">
                No llegó la respuesta del servidor. Reintenta con el mismo botón (no se duplicará) o revisa el
                historial de movimientos antes de cambiar nada.
              </p>
              <div className="flex flex-wrap gap-2">
                <button type="button" className={`${internalPrimaryButtonClass} min-h-11`} disabled={busy} onClick={() => void confirm()}>
                  Reintentar confirmación
                </button>
                <a
                  href="/admin/inventory/movements" target="_blank" rel="noopener noreferrer"
                  data-receiving-leave="ok" className={`${internalButtonClass} inline-flex min-h-11 items-center`}
                >
                  Revisar el historial de movimientos (se abre en otra pestaña)
                </a>
                <button type="button" className={`${internalButtonClass} min-h-11`} disabled={busy} onClick={discardAttempt}>
                  Revisé el historial y no se registró nada, quiero editar
                </button>
              </div>
            </div>
          ) : null}
          {failure ? (
            <div className="space-y-2">
              <ErrorBox message={failure} />
              {failureLine !== null ? (
                <button type="button" className={`${internalButtonClass} min-h-11`} onClick={() => fix(failureLine)}>Ir a ese artículo</button>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}

      {step === 4 && result ? (
        <ReceivingDone result={result} access={access} usedProducts={lines.filter((l) => isUsedLine(l.product)).map((l) => l.product.id)} onAnother={another} headingRef={heading} />
      ) : null}

      {step < 4 ? (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-bd-border pt-4">
          <button
            type="button" className={`${internalButtonClass} min-h-11`}
            disabled={step === 1 || busy || ambiguous}
            onClick={() => goTo((step - 1) as 1 | 2)}
          >
            Atrás
          </button>
          {step === 3 ? (
            <button
              type="button" className={`${internalPrimaryButtonClass} min-h-11`}
              disabled={!canConfirm} onClick={() => void confirm()}
            >
              {busy ? "Registrando…" : "Confirmar recepción"}
            </button>
          ) : (
            <button
              type="button" className={`${internalPrimaryButtonClass} min-h-11`}
              disabled={step === 1 ? !canContinueFromOrigin : false} onClick={next}
              aria-keyshortcuts={step === 2 ? "Control+Enter Meta+Enter" : undefined}
            >
              {step === 1 ? "Siguiente: artículos" : "Siguiente: revisar"}
            </button>
          )}
        </div>
      ) : null}
    </div>
  );
}

function ReceivingDone({ result, access, usedProducts, onAnother, headingRef }: { result: ReceiptResult; access: ReceivingAccess; usedProducts: number[]; onAnother: () => void; headingRef: React.Ref<HTMLHeadingElement> }) {
  const labelFailed = result.label_error || result.lines.some((l) => l.label_error);
  // A failed batch comes as `{ id: null, status: "error" }`: it is a warning, never «ready to print».
  const readyBatches = result.label_batches.filter((b) => b.id != null && b.status !== "error");
  const batch = extractLabelBatch({ label_batches: readyBatches });
  const first = result.lines[0];
  const usedLines = result.lines.filter((l) => l.kind === "units" && usedProducts.includes(l.product.id));
  const usedDevices = usedLines.reduce((sum, l) => sum + l.units, 0);
  const unpriced = usedLines.reduce((sum, l) => sum + (l.units_unpriced ?? 0), 0);
  const branch = typeof result.branch === "object" ? result.branch.name : "";
  const supplier = result.supplier && typeof result.supplier === "object" ? result.supplier.name : "";
  return (
    <section aria-labelledby="step-done" className="space-y-4">
      <div className="rounded-xl border border-success-border bg-success-surface/40 p-4 sm:p-6">
        <h2 id="step-done" ref={headingRef} tabIndex={-1} className="text-base font-semibold text-foreground outline-none">Recepción registrada</h2>
        <p className="mt-1 text-sm text-foreground" role="status">
          {result.replayed ? "Esta recepción ya estaba registrada: no se repitió. " : ""}
          {receiptTotalsText(result.totals, "past")}
          {branch ? ` en ${branch}` : ""}{supplier ? `, de ${supplier}` : ""}
          {result.document_ref ? ` (${result.document_ref})` : ""}.
          {result.entry_kind === "opening" ? " Quedó como inventario inicial en el Kardex." : ""}
          {result.entry_kind === "existing" ? " Quedó como ingreso de inventario existente en el Kardex (no es una compra)." : ""}
        </p>
        <ul className="mt-3 space-y-1 text-sm text-foreground" aria-label="Lo que se registró">
          {result.lines.map((l) => (
            <li key={l.index} className="break-words">
              <span className="font-semibold">{l.product.name}</span>:{" "}
              {l.kind === "units" ? plural(l.units, "equipo identificado", "equipos identificados") : plural(l.received, "unidad", "unidades")}
            </li>
          ))}
        </ul>
      </div>

      {labelFailed ? (
        <div role="alert" className="rounded-xl border border-warning-border bg-warning-surface p-4 text-sm text-foreground">
          <p className="font-semibold">El stock sí se registró, pero no se pudieron preparar las etiquetas.</p>
          <p className="mt-1 text-muted">
            No repitas la recepción: el stock ya está. Abre las etiquetas y prepáralas desde allí, o avisa a quien
            administra el sistema si el problema sigue.
          </p>
          {access.labels ? (
            <Link href="/admin/inventory/labels" className={`${internalButtonClass} mt-3 inline-flex min-h-11 items-center`}>Ir a las etiquetas</Link>
          ) : null}
        </div>
      ) : null}

      {/* INV-COM-01B: what a used device still needs before the shop can offer it. A new unit has no photos yet, and
          one without its own price is received but not offered online. */}
      {usedDevices > 0 ? (
        <div role="status" aria-label="Para completar" className="rounded-xl border border-bd-border bg-surface p-4 text-sm text-foreground">
          <p className="font-semibold">Para completar en la ficha de cada seminuevo</p>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-muted">
            {unpriced > 0 ? (
              <li>
                {plural(unpriced, "equipo está", "equipos están")} sin precio propio: no se {unpriced === 1 ? "vende" : "venden"} en caja ni se {unpriced === 1 ? "ofrece" : "ofrecen"} en línea hasta que
                {access.manageProducts
                  ? ` ${unpriced === 1 ? "lo" : "los"} fijes en su ficha.`
                  : ` alguien con permiso para gestionar productos ${unpriced === 1 ? "lo" : "los"} fije.`}
              </li>
            ) : null}
            <li>Las fotos de {usedDevices === 1 ? "este equipo" : `estos ${usedDevices} equipos`} se añaden en su ficha.</li>
          </ul>
        </div>
      ) : null}

      {/* INV-RECEIVE-PRICE-03: per line, what is still missing before the shop can offer it — read by the server now. */}
      {result.lines.some((l) => l.follow_up) ? (
        <section aria-labelledby="step-follow-up" className="space-y-3">
          <h3 id="step-follow-up" className="text-sm font-semibold text-foreground">Seguimiento por artículo</h3>
          {result.lines.map((l) => (
            <ReceivingFollowUp key={l.index} line={l} canManagePrices={access.manageProducts} canViewProducts={access.viewProducts} />
          ))}
        </section>
      ) : null}

      {!access.labels ? (
        <p role="status" className="rounded-lg border border-bd-border bg-surface px-3 py-2 text-sm text-muted">
          Tu usuario no puede imprimir etiquetas. Pide a alguien con permiso de etiquetas que las imprima.
        </p>
      ) : null}

      {first ? (
        <NextStepBar
          product={{ id: first.product.id, name: first.product.name }}
          displayName={result.lines.map((l) => l.product.name).join(" · ")}
          showLabels={access.labels}
          showPublication={access.viewProducts && result.lines.length === 1}
          labelBatch={access.labels ? batch : null}
        >
          <button type="button" className={`${internalPrimaryButtonClass} min-h-11`} onClick={onAnother}>Registrar otra recepción</button>
        </NextStepBar>
      ) : null}

      {/* INV-RECEIVE-FLOW-04: where to go next, as tasks. Nothing here publishes, prices or counts by itself. */}
      {access.viewInventory ? (
      <nav aria-label="Siguientes pasos" className="flex flex-wrap gap-2">
        {usedDevices > 0 ? (
          <Link href="/admin/inventory/used" className={`${internalButtonClass} inline-flex min-h-11 items-center`}>Ver equipos registrados</Link>
        ) : null}
        {unpriced > 0 && access.manageProducts ? (
          <Link href="/admin/inventory/used?precio=sin" className={`${internalButtonClass} inline-flex min-h-11 items-center`}>
            {unpriced === 1 ? "Completar 1 precio pendiente" : `Completar ${unpriced} precios pendientes`}
          </Link>
        ) : null}
        <Link href="/admin/inventory/stock" className={`${internalButtonClass} inline-flex min-h-11 items-center`}>Consultar stock</Link>
        <Link href="/admin/inventory/counts" className={`${internalButtonClass} inline-flex min-h-11 items-center`}>Ir a recuentos</Link>
      </nav>
      ) : null}

      <div className="flex flex-wrap gap-2">
        {batch && access.labels ? (
          <Link href={batch.href} className={`${internalPrimaryButtonClass} inline-flex min-h-11 items-center`}>Imprimir o ver etiquetas</Link>
        ) : null}
        {access.viewProducts
          ? result.lines.map((l) => (
            <Link
              key={l.index}
              href={`/admin/products/publication?search=${encodeURIComponent(l.product.name)}`}
              className={`${internalButtonClass} inline-flex min-h-11 items-center`}
              aria-label={`Completar ficha comercial de ${l.product.name}`}
            >
              Completar ficha comercial{result.lines.length > 1 ? `: ${l.product.name}` : ""}
            </Link>
          ))
          : null}
      </div>
    </section>
  );
}
