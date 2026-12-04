"use client";

/**
 * Productos › Modelos › un modelo — DEVICE-COMMERCE-01 · DC2.
 *
 * Its own fields, and the products that are its variants. A variant is an
 * existing product placed in the model with a line (new or used) and one
 * option per attribute; the server refuses a combination that is already
 * taken or an option of another attribute, and says which field is wrong.
 *
 * A1b-2b (the model's «cockpit»): a summary on top, each variant's commercial
 * state (Borrador / Habilitada / Publicada / Oculta) and provenance, a «Por
 * revisar» filter, and «Habilitar para la venta» for a pending draft — the ONE
 * transition the server decides again under lock (`products.manage`). The
 * screen never publishes a pending draft by any other road.
 */

import Link from "next/link";

import { Fragment, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

import {
  fetchAdminCategories, fetchAdminProductDetail, fetchAdminProducts, fetchProductImages,
  type AdminCategory, type AdminProduct, type AdminProductImage,
} from "@/app/lib/admin";
import {
  CatalogApiError,
  DEFAULT_LINE_LABELS,
  enableVariantForSale,
  fetchAdminCatalogModel,
  fetchAdminCatalogModels,
  fetchCatalogAttributes,
  fetchCatalogSettings,
  fetchCatalogVocabulary,
  fetchModelPalette,
  setProductActive,
  setProductVariant,
  updateAdminCatalogModel,
  type AdminCatalogAttribute,
  type AdminCatalogModel,
  type AdminCatalogModelDetail,
  type AdminModelPalette,
  type AdminModelVariant,
  type CatalogLine,
  type CatalogVocabulary,
  type CockpitVariant,
  type PaletteVariant,
} from "../lib/internal-api";
import { readError } from "../lib/catalog-vocabulary";
import {
  COMMERCIAL_STATE_LABELS, REVIEW_LABELS, cockpitErrorMessage, commercialState, paletteAttributes, problemMessages,
  reviewReasons, type CommercialState,
} from "../lib/palette";
import { RichText } from "../../components/RichText";
import { DESCRIPTION_MAX_LENGTH } from "@/app/lib/markdown-lite";
import { DescriptionEditor } from "./DescriptionEditor";
import { FinishImagesManager } from "./FinishImagesManager";
import { TRANSPARENCY_GRID_STYLE } from "./ImageUploadField";
import { ModelAccessoriesPanel } from "./ModelAccessoriesPanel";
import { ModelCommercialOverview } from "./ModelCommercialOverview";
import { ModelOptionOrder } from "./ModelOptionOrder";
import { ArchivedBadge, ModelPalettePanel, PaletteStatusBadge } from "./ModelPalettePanel";
import { VariantLifecycleDialog, type VariantLifecycleMode } from "./VariantLifecycleDialog";
import { ModelStatusSummary } from "./ModelStatusSummary";
import { ProductGallery, type GalleryWork } from "./ProductGallery";
import { EmptyBox, ErrorBox, Panel, Spinner, TableWrap, Td, Th, formatSoles } from "./InventoryUi";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "./internal-ui";

const message = (error: unknown, fallback: string) => (error instanceof Error ? error.message : fallback);

/** The touch size of the page's own controls (44 × 44 px, also on a phone). */
const touch = "min-h-[44px]";

/** The small buttons of a variant's row, at a touch size. */
const rowButtonClass =
  "inline-flex min-h-[44px] items-center rounded-lg border border-bd-border px-3 text-xs font-semibold text-foreground transition-colors hover:border-foreground/25 disabled:cursor-not-allowed disabled:opacity-50";

/**
 * An inline row below a variant (edit, remove, enable): pinned to the visible width of the scrolling table
 * (the panel's cells carry 16 px of padding on each side, `globals.css` `.admin-workspace … td`).
 */
const pinnedRow = "sticky left-0 w-[calc(100cqw-2rem)]";

const formatDate = (iso: string) => {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString("es-PE", { day: "2-digit", month: "2-digit", year: "numeric" });
};

const STATE_TONES: Record<CommercialState, string> = {
  draft: "border-warning-border bg-warning-surface text-warning",
  enabled: "border-foreground/30 text-foreground",
  published: "border-success-border text-success",
  hidden: "border-bd-border text-muted",
};

/**
 * A1b-2b — where a variant stands commercially and where it came from. A historical row (no provenance) reads
 * «Publicada» or «Oculta», as before; only a row created from the palette says so, and when it was enabled.
 */
function CommercialCell({
  row, published, canManage, showReasons, action,
}: {
  /** The palette payload's row for this variant; absent while it loads or from an older server. */
  row: PaletteVariant | undefined;
  /** The model detail's own flag, used until the palette row arrives. */
  published: boolean;
  canManage: boolean;
  /** «Por revisar» is on: say what each row lacks (a draft always says it). */
  showReasons: boolean;
  /** «Habilitar para la venta», next to the state (first columns: in view on a phone). */
  action?: React.ReactNode;
}) {
  const state = commercialState(row ?? { draft_pending: false, sale_enabled_at: null, is_published_online: published });
  const reasons = row ? reviewReasons(row).filter((r) => r === "no_price" || r === "no_image") : [];
  return (
    <span className="flex min-w-[9rem] flex-col items-start gap-1">
      <span className={`inline-flex min-h-6 items-center rounded-full border px-2 text-[11px] font-semibold ${STATE_TONES[state]}`}>
        {COMMERCIAL_STATE_LABELS[state]}
      </span>
      {row?.draft_origin === "palette" ? <span className="text-xs text-muted">Creada desde la paleta</span> : null}
      {row?.sale_enabled_at ? <span className="text-xs text-muted">Habilitada el {formatDate(row.sale_enabled_at)}</span> : null}
      {state === "draft" ? (
        <span className="text-xs text-muted">
          {canManage ? "No se vende hasta habilitarla." : "No se vende. Sólo quien administra el catálogo puede habilitarla."}
        </span>
      ) : null}
      {row?.is_active === false ? <span className="text-xs text-warning">Inactiva: no se vende.</span> : null}
      {(showReasons || state === "draft") && reasons.length > 0 ? (
        <span className="text-xs text-warning">{reasons.map((r) => REVIEW_LABELS[r]).join(" · ")}</span>
      ) : null}
      {action}
    </span>
  );
}

/**
 * A1b-2b — «Habilitar para la venta»: says what the server checks again, offers to publish in the same step
 * (OFF by default) and lists every reason the server refuses with. One POST, however many clicks.
 */
function EnableSaleConfirm({
  id, variant, stillDraft, companyId, onEnabled, onCancel, onChanged, onBusy, blockedReason = null,
}: {
  /** Why it cannot be sent right now (a stale palette), said in the confirmation itself. */
  blockedReason?: string | null;
  id: string;
  variant: AdminModelVariant;
  /** The row is still a pending draft as far as the last read knows. */
  stillDraft: boolean;
  companyId: number | null;
  onEnabled: (answer: CockpitVariant, published: boolean) => void;
  onCancel: () => void;
  /** The server says the row moved (enabled by someone else, gone): the page says why and reads it again. */
  onChanged: (text: string) => void;
  /** Whether a POST is on its way: the page holds the other row actions still meanwhile. */
  onBusy: (busy: boolean) => void;
}) {
  const [publish, setPublish] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ text: string; problems: string[] } | null>(null);
  const sending = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const ids = useId();

  useEffect(() => { heading.current?.focus(); }, []);

  async function enable() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    onBusy(true);
    setError(null);
    try {
      const answer = await enableVariantForSale(variant.product_id, { publish }, companyId);
      onEnabled(answer, publish);
    } catch (err) {
      const refused = err instanceof CatalogApiError ? err : null;
      const text = cockpitErrorMessage(err, "No se pudo habilitar la variante.", "Esta variante ya no existe en esta empresa. La lista se volvió a cargar.");
      if (refused && (refused.status === 404 || refused.status === 409 || refused.code === "not_a_draft")) {
        // The row moved (gone, or enabled by someone else): the page says so, closes this and reads it again.
        onChanged(text);
      } else {
        setError({ text, problems: refused?.code === "not_ready" ? problemMessages(refused.problems, refused.labels) : [] });
      }
    } finally {
      sending.current = false;
      setBusy(false);
      onBusy(false);
    }
  }

  return (
    <div
      id={id}
      role="group"
      aria-label={`Habilitar ${variant.name}`}
      className="space-y-3 rounded-lg border border-bd-border bg-background p-4 text-left text-sm"
    >
      <h3 ref={heading} tabIndex={-1} className="break-words font-semibold text-foreground focus:outline-none">
        Habilitar «{variant.name}» para la venta
      </h3>
      <p id={`${ids}-que`} className="text-xs text-muted">
        Se comprueba otra vez que tenga precio de venta, categoría, imagen si la tienda la exige y que siga dentro de la
        paleta del modelo. No crea stock ni cambia el precio. Después se vende y se publica como cualquier otra variante.
      </p>
      <label className={`flex ${touch} cursor-pointer items-center gap-2 text-foreground`}>
        <input type="checkbox" className="h-4 w-4" checked={publish} onChange={(e) => setPublish(e.target.checked)} disabled={busy} />
        Publicar también en la tienda
      </label>
      <p className="-mt-2 text-xs text-muted">Si no lo marcas, queda habilitada pero oculta; la publicas cuando quieras.</p>
      {error ? (
        <div role="alert" className="rounded-lg border border-danger-border px-3 py-2 text-danger">
          <p>{error.text}</p>
          {error.problems.length > 0 ? (
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              {error.problems.map((text) => <li key={text}>{text}</li>)}
            </ul>
          ) : null}
        </div>
      ) : null}
      {blockedReason ? (
        <p id={`${ids}-bloqueo`} role="note" className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-sm text-warning">
          {blockedReason}
        </p>
      ) : null}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={`${touch} ${internalButtonClass}`} onClick={onCancel} disabled={busy}>Cancelar</button>
        <button
          type="button"
          className={`${touch} ${internalPrimaryButtonClass}`}
          onClick={() => void enable()}
          disabled={busy || !stillDraft || Boolean(blockedReason)}
          aria-describedby={blockedReason ? `${ids}-bloqueo ${ids}-que` : `${ids}-que`}
        >
          {busy ? "Habilitando…" : "Habilitar para la venta"}
        </button>
      </div>
    </div>
  );
}

type Draft = {
  name: string; slug: string; category_id: string; description: string; image_url: string;
  is_published_online: boolean; sort_order: string;
  /** PR E: `null` while the server does not send the field (an older one): then it is neither shown nor sent. */
  is_featured: boolean | null;
};

const toDraft = (model: AdminCatalogModelDetail): Draft => ({
  name: model.name,
  slug: model.slug,
  category_id: model.category_id ? String(model.category_id) : "",
  description: model.description ?? "",
  image_url: model.image_url ?? "",
  is_published_online: model.is_published_online,
  sort_order: String(model.sort_order ?? 0),
  is_featured: typeof model.is_featured === "boolean" ? model.is_featured : null,
});

/** The model's cover: a thumbnail when the address can be shown, and the address itself folded away. */
/** An address the panel may show as an image: http(s) or a path of this site, never `javascript:` or `//host`. */
const isShowable = (address: string) =>
  /^https?:\/\//i.test(address) || (address.startsWith("/") && !address.startsWith("//"));

function ModelImage({ url, name }: { url?: string | null; name: string }) {
  const [broken, setBroken] = useState(false);
  const address = (url || "").trim();
  if (!address) return <span>Sin imagen</span>;
  const showable = isShowable(address);
  return (
    <div className="flex flex-wrap items-start gap-3">
      {showable && !broken ? (
        // eslint-disable-next-line @next/next/no-img-element -- staff preview of an external or uploaded cover
        <img
          src={address}
          alt={`Imagen de ${name}`}
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setBroken(true)}
          style={TRANSPARENCY_GRID_STYLE}
          className="h-24 w-24 shrink-0 rounded-lg border border-bd-border object-contain"
        />
      ) : (
        <span className="text-xs text-muted">{broken ? "No se pudo cargar la imagen." : "La dirección no es una imagen que se pueda mostrar."}</span>
      )}
      <details className="min-w-0 flex-1 text-xs">
        <summary className="cursor-pointer text-muted hover:text-foreground">Ver la dirección de la imagen</summary>
        <p className="mt-1 break-all font-mono text-foreground">{address}</p>
        {showable ? (
          <a href={address} target="_blank" rel="noopener noreferrer" className="mt-1 inline-block text-foreground underline underline-offset-4">Abrir la imagen original</a>
        ) : null}
      </details>
    </div>
  );
}

/**
 * CATALOG-VARIANT-IMAGES: the picture a variant shows, small, on squares so a transparent PNG reads as
 * transparent; and how many it has.
 */
function VariantThumb({ variant }: { variant: AdminModelVariant }) {
  const [broken, setBroken] = useState(false);
  const address = (variant.image_url || "").trim();
  const count = variant.image_count ?? 0;
  return (
    <span className="flex min-w-0 items-center gap-2.5">
      <span
        data-transparency-grid="true"
        style={TRANSPARENCY_GRID_STYLE}
        className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-md border border-bd-border"
      >
        {address && isShowable(address) && !broken ? (
          // eslint-disable-next-line @next/next/no-img-element -- staff thumbnail of an uploaded or external image
          <img
            src={address}
            alt={`Imagen de ${variant.name}`}
            loading="lazy"
            referrerPolicy="no-referrer"
            onError={() => setBroken(true)}
            className="max-h-full max-w-full object-contain"
          />
        ) : null}
      </span>
      {/* CATALOG-ADMIN-UX-B: a variant without a picture says so as a state, not as a footnote. */}
      {count === 0 && !address ? (
        <span className="inline-flex min-h-6 items-center whitespace-nowrap rounded-full border border-warning-border bg-warning-surface px-2 text-[11px] font-semibold text-warning">
          Sin imágenes
        </span>
      ) : (
        <span className="text-xs text-muted">{count === 0 ? "Sin imágenes" : plural(count, "imagen", "imágenes")}</span>
      )}
    </span>
  );
}

function AddVariantForm({
  modelId, companyId, attributes, restricted, lineLabels, onSaved, onCancel, noPalette = false,
}: {
  modelId: number;
  companyId: number | null;
  /** A1: with a palette, only its attributes and only its options (the server refuses the rest anyway). */
  attributes: AdminCatalogAttribute[];
  restricted: boolean;
  /**
   * CATALOG-ADMIN-UX-B: the model has NO palette (known, not merely unread): any option of the company would be
   * accepted, so the person confirms explicitly that these options belong to this model before anything is sent.
   */
  noPalette?: boolean;
  lineLabels: Record<CatalogLine, string>;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<AdminProduct[]>([]);
  const [searching, setSearching] = useState(false);
  const [product, setProduct] = useState<AdminProduct | null>(null);
  const [line, setLine] = useState<CatalogLine>("new");
  const [chosen, setChosen] = useState<Record<number, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirmed, setConfirmed] = useState(false);

  async function find(event: React.FormEvent) {
    event.preventDefault();
    setSearching(true);
    setError(null);
    try {
      const page = await fetchAdminProducts({ search: search.trim(), page_size: 10, company: companyId });
      setResults(page.results);
    } catch (err) {
      setError(message(err, "No se pudieron buscar productos."));
    } finally {
      setSearching(false);
    }
  }

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!product) { setError("Elige el producto que será la variante."); return; }
    if (noPalette && !confirmed) {
      setError("Este modelo no tiene paleta: confirma que esas opciones corresponden a este modelo, o define antes su paleta.");
      return;
    }
    if (restricted && attributes.some((attribute) => !chosen[attribute.id])) {
      // The server would answer `variant_incomplete`: every attribute of the palette takes one option.
      setError("Elige una opción de cada atributo de la paleta.");
      setField("options");
      return;
    }
    setSaving(true);
    setError(null);
    setField(null);
    try {
      await setProductVariant(product.id, {
        model_id: modelId,
        condition_line: line,
        option_ids: Object.values(chosen).filter(Boolean).map(Number),
      }, companyId);
      onSaved();
    } catch (err) {
      setError(message(err, "No se pudo guardar la variante."));
      setField((err as { field?: string | null }).field ?? null);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="mb-6 space-y-4 rounded-lg border border-bd-border bg-background p-4">
      <form onSubmit={find} className="flex flex-wrap items-end gap-3" role="search" aria-label="Buscar producto">
        <label className="block min-w-48 flex-1 text-xs text-muted">
          Producto
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Nombre del producto" className={`mt-1.5 ${internalInputClass}`} />
        </label>
        <button type="submit" className={`${touch} ${internalButtonClass}`} disabled={searching}>{searching ? "Buscando…" : "Buscar"}</button>
      </form>

      {results.length > 0 ? (
        <fieldset>
          <legend className="text-xs text-muted">Resultados</legend>
          <div className="mt-2 max-h-56 space-y-1 overflow-y-auto">
            {results.map((row) => (
              <label key={row.id} className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-foreground hover:bg-foreground/[0.03]">
                <input type="radio" name="variant-product" checked={product?.id === row.id} onChange={() => setProduct(row)} />
                <span className="min-w-0 flex-1 truncate">{row.name}</span>
                <span className="text-xs text-muted">{formatSoles(row.price)}</span>
              </label>
            ))}
          </div>
        </fieldset>
      ) : null}

      <form onSubmit={save} className="grid gap-3 md:grid-cols-3" aria-label="Agregar variante">
        <p className="text-sm text-foreground md:col-span-3">
          {product ? <>Producto elegido: <strong>{product.name}</strong></> : <span className="text-muted">Busca y elige un producto.</span>}
          {field === "product" ? <span className="ml-2 text-danger">← revisa este dato</span> : null}
        </p>
        <label className="block text-xs text-muted">
          Línea
          <select value={line} onChange={(e) => setLine(e.target.value as CatalogLine)} className={`mt-1.5 ${internalInputClass}`} aria-invalid={field === "condition_line" ? true : undefined}>
            <option value="new">{lineLabels.new}</option>
            <option value="used">{lineLabels.used}</option>
          </select>
        </label>
        {restricted ? (
          <p className="text-xs text-muted md:col-span-3">
            Sólo las opciones que admite este modelo (<a href="#paleta" className="underline underline-offset-4 hover:text-foreground">Opciones de este modelo</a>).
          </p>
        ) : null}
        {noPalette ? (
          <div role="note" className="space-y-2 rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-xs text-warning md:col-span-3">
            <p>
              <strong>Este modelo no tiene paleta:</strong> aquí se ofrece cualquier opción de la empresa, también colores o
              capacidades de otros modelos. Lo más seguro es definir antes su paleta en{" "}
              <a href="#paleta" className="underline underline-offset-4">Opciones de este modelo</a>.
            </p>
            <label className={`flex ${touch} cursor-pointer items-center gap-2 text-foreground`}>
              <input type="checkbox" className="h-4 w-4" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
              Confirmo que estas opciones corresponden a este modelo
            </label>
          </div>
        ) : null}
        {attributes.map((attribute) => (
          <label key={attribute.id} className="block text-xs text-muted">
            {attribute.name}
            <select
              value={chosen[attribute.id] ?? ""}
              onChange={(e) => setChosen({ ...chosen, [attribute.id]: e.target.value })}
              aria-invalid={field === "option_ids" || field === "options" ? true : undefined}
              className={`mt-1.5 ${internalInputClass}`}
            >
              <option value="">{restricted ? "Elige…" : "No aplica"}</option>
              {[...attribute.options].sort((a, b) => a.sort_order - b.sort_order).map((option) => (
                <option key={option.id} value={option.id}>{option.label}</option>
              ))}
            </select>
          </label>
        ))}
        {error ? <p role="alert" className="text-sm text-danger md:col-span-3">{error}</p> : null}
        <div className="flex justify-end gap-2 md:col-span-3">
          <button type="button" className={`${touch} ${internalButtonClass}`} onClick={onCancel} disabled={saving}>Cancelar</button>
          <button type="submit" className={`${touch} ${internalPrimaryButtonClass}`} disabled={saving || !product || (noPalette && !confirmed)}>{saving ? "Guardando…" : "Guardar variante"}</button>
        </div>
      </form>
    </div>
  );
}

const optionKey = (chosen: Record<number, string>) =>
  Object.values(chosen).filter(Boolean).map(Number).sort((a, b) => a - b).join("-");

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/**
 * CATALOG-VARIANTS-UX — «Editar variante». The same product, never a new one:
 * its model, line and options go through the variant endpoint, its price and
 * publication through the product. Stock and cost are not edited here.
 *
 * What the variant already carries decides what may change, and the server
 * decides again on every save; the form only explains it beforehand.
 */
function EditVariantForm({
  variant, modelId, models, attributes, restricted, noAttributes, lineLabels, companyId, onSaved, onCancel, pendingDraft = false,
  paletteReady = false,
}: {
  variant: AdminModelVariant;
  /** A1b-2b: a draft created from the palette that nobody enabled yet: it is not published from here. */
  pendingDraft?: boolean;
  /** The palette (and so the commercial state) was read and its last read did not fail. */
  paletteReady?: boolean;
  modelId: number;
  models: AdminCatalogModel[];
  /** A1: with a palette, its attributes and options; an option the variant holds outside it is still listed. */
  attributes: AdminCatalogAttribute[];
  restricted: boolean;
  /** The company has no attributes yet: nothing to choose as capacity or colour. */
  noAttributes: boolean;
  lineLabels: Record<CatalogLine, string>;
  companyId: number | null;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const initialOptions = () => Object.fromEntries(
    variant.options.map((option) => [option.attribute_id, String(option.option_id)]),
  ) as Record<number, string>;
  const [targetModel, setTargetModel] = useState(String(modelId));
  const [line, setLine] = useState<CatalogLine>(variant.condition_line);
  const [chosen, setChosen] = useState<Record<number, string>>(initialOptions);
  const [price, setPrice] = useState(variant.price);
  const [published, setPublished] = useState(Boolean(variant.is_published_online));
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  // A1b-2b debt 1: whether the product is a pending draft, from the PRODUCT itself (its serializer's
  // `is_pending_draft`), not from the palette. Until it is known, publishing is not offered; hiding always is.
  const startsPublished = Boolean(variant.is_published_online);
  const [draftCheck, setDraftCheck] = useState<"checking" | "draft" | "not_draft" | "failed">(
    startsPublished ? "not_draft" : "checking",
  );
  useEffect(() => {
    if (startsPublished) return;
    let live = true;
    fetchAdminProductDetail(variant.product_id, companyId).then(
      (product) => { if (live) setDraftCheck(product?.is_pending_draft === true ? "draft" : "not_draft"); },
      () => { if (live) setDraftCheck("failed"); },
    );
    return () => { live = false; };
  }, [startsPublished, variant.product_id, companyId]);
  const isDraft = pendingDraft || draftCheck === "draft";
  // A published variant may always be hidden; one that is not may be published only once it is known not to be
  // a pending draft AND the palette (its commercial state) is read and fresh.
  const publishLocked = !startsPublished && (isDraft || draftCheck !== "not_draft" || !paletteReady);
  // Second review: when the lock engages, a tick made before it is discarded (never revived when it lifts).
  const [wasLocked, setWasLocked] = useState(publishLocked);
  if (publishLocked !== wasLocked) {
    setWasLocked(publishLocked);
    if (publishLocked) setPublished(startsPublished);
  }
  const publishNote = !publishLocked ? null
    : isDraft ? "Es un borrador: ponle precio y habilítala para la venta antes de publicarla."
      : draftCheck === "failed" ? "No se pudo comprobar si es un borrador: cierra y vuelve a abrir el formulario para publicarla."
        : !paletteReady && draftCheck === "not_draft" ? "La paleta del modelo no está al día: podrás publicarla cuando se vuelva a leer."
          : "Comprobando si es un borrador…";

  const identityRule = variant.identity_change ?? "free";
  const lineRule = variant.line_change ?? "free";
  const history = variant.history ?? { sold: 0, units: 0, reserved: 0 };
  const identityLocked = identityRule === "blocked";
  const lineLocked = lineRule === "blocked";

  const identityChanged =
    Number(targetModel) !== modelId || optionKey(chosen) !== optionKey(initialOptions());
  const lineChanged = line !== variant.condition_line;
  const variantChanged = identityChanged || lineChanged;
  const priceChanged = Number(price) !== Number(variant.price);
  // M1 (review): a tick made BEFORE the lock engaged is never sent: while locked the box is what it was.
  const effectivePublished = publishLocked ? startsPublished : published;
  const publicationChanged = effectivePublished !== Boolean(variant.is_published_online);
  // The server asks a superior's reason for ANY change of a variant with
  // history once its identity is `superior` — the line included.
  const needsReason = identityRule === "superior" && variantChanged;

  // The current model is always an option, even before the list arrives.
  const modelChoices = models.some((m) => m.id === modelId)
    ? models
    : [{ id: modelId, name: "Este modelo" } as AdminCatalogModel, ...models];

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setField(null);
    if (!variantChanged && !priceChanged && !publicationChanged) {
      setError("No hay cambios que guardar.");
      return;
    }
    if (priceChanged && (price.trim() === "" || !Number.isFinite(Number(price)) || Number(price) < 0)) {
      setError("Escribe un precio válido.");
      setField("price");
      return;
    }
    if (needsReason && reason.trim().length < 5) {
      setError("Escribe el motivo del cambio (al menos 5 caracteres): quedará en la auditoría.");
      setField("reason");
      return;
    }
    setSaving(true);
    const productFields = {
      ...(priceChanged ? { price: price.trim() } : {}),
      ...(publicationChanged ? { is_published_online: effectivePublished } : {}),
    };
    try {
      // CATALOG-EDITOR-FIX-01: ONE save, ONE writer. Price and publication travel with the variant (its
      // identity as it is when it does not change) and the server keeps all of it or nothing. The screen's
      // company goes with it: a MASTER who switched company saves in THAT company, not the browser's last.
      await setProductVariant(variant.product_id, {
        model_id: Number(targetModel),
        condition_line: line,
        option_ids: Object.values(chosen).filter(Boolean).map(Number),
        ...(needsReason ? { reason: reason.trim() } : {}),
        ...productFields,
      }, companyId);
      onSaved();
    } catch (err) {
      setError(message(err, "No se pudo guardar la variante."));
      setField((err as { field?: string | null }).field ?? null);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className="grid gap-3 rounded-lg border border-bd-border bg-background p-4 text-left md:grid-cols-3" aria-label={`Editar variante ${variant.name}`}>
      <p className="text-sm text-foreground md:col-span-3">
        Editando <strong>{variant.name}</strong>. Es el mismo producto: conserva su stock, sus equipos y su historial.
      </p>
      {noAttributes ? (
        <p className="text-xs text-muted md:col-span-3">
          La empresa todavía no tiene atributos: para elegir capacidad o color, créalos en{" "}
          <Link href="/admin/products/models#atributos" className="underline underline-offset-4 hover:text-foreground">
            Atributos y opciones
          </Link>{" "}y vuelve a esta variante.
        </p>
      ) : null}

      {identityRule === "superior" ? (
        <p role="note" className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-sm text-warning md:col-span-3">
          Ya tiene {plural(history.sold, "venta", "ventas")} y {plural(history.units, "equipo", "equipos")}: cambiar modelo u
          opciones lo hace un administrador de la empresa, con motivo.
        </p>
      ) : null}
      {identityLocked ? (
        <p role="note" className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-sm text-warning md:col-span-3">
          Hay equipos apartados o en un carrito ({history.reserved}): su modelo, sus opciones y su línea no cambian
          hasta que se liberen esas reservas. El precio y la publicación sí se pueden cambiar.
        </p>
      ) : null}

      <label className="block text-xs text-muted">
        Modelo
        <select
          value={targetModel}
          onChange={(e) => setTargetModel(e.target.value)}
          disabled={identityLocked}
          aria-invalid={field === "product_model" ? true : undefined}
          className={`mt-1.5 ${internalInputClass}`}
        >
          {modelChoices.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
        </select>
      </label>
      <label className="block text-xs text-muted">
        Línea
        <select
          value={line}
          onChange={(e) => setLine(e.target.value as CatalogLine)}
          disabled={lineLocked}
          aria-invalid={field === "condition_line" ? true : undefined}
          className={`mt-1.5 ${internalInputClass}`}
        >
          <option value="new">{lineLabels.new}</option>
          <option value="used">{lineLabels.used}</option>
        </select>
        {lineLocked && !identityLocked ? (
          <span className="mt-1 block text-xs text-muted">
            Tiene equipos propios: su línea es la de esos equipos y no cambia. Registra los equipos en la variante que corresponde.
          </span>
        ) : null}
      </label>
      {restricted && variant.palette_status && variant.palette_status !== "variante_existente" ? (
        <p role="note" className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-sm text-warning md:col-span-3">
          Esta variante está {variant.palette_status === "incompleta" ? "incompleta" : "fuera de la paleta"} del modelo. Conserva su
          historial; si la cambias, sólo se admiten las opciones de la paleta.
        </p>
      ) : null}
      {attributes.map((attribute) => (
        <label key={attribute.id} className="block text-xs text-muted">
          {attribute.name}
          <select
            value={chosen[attribute.id] ?? ""}
            onChange={(e) => setChosen({ ...chosen, [attribute.id]: e.target.value })}
            disabled={identityLocked}
            aria-invalid={field === "options" ? true : undefined}
            className={`mt-1.5 ${internalInputClass}`}
          >
            <option value="">{restricted ? "Elige…" : "No aplica"}</option>
            {[...attribute.options].sort((a, b) => a.sort_order - b.sort_order).map((option) => (
              <option key={option.id} value={option.id}>{option.label}</option>
            ))}
          </select>
        </label>
      ))}
      <label className="block text-xs text-muted">
        Precio (S/)
        <input
          type="number"
          min="0"
          step="0.01"
          inputMode="decimal"
          value={price}
          onChange={(e) => setPrice(e.target.value)}
          aria-invalid={field === "price" ? true : undefined}
          className={`mt-1.5 ${internalInputClass}`}
        />
      </label>
      <div className="self-end">
        <label className={`flex ${touch} items-center gap-2 text-sm text-foreground ${publishLocked ? "opacity-60" : ""}`}>
          <input
            type="checkbox"
            className="h-4 w-4"
            checked={effectivePublished}
            onChange={(e) => setPublished(e.target.checked)}
            disabled={publishLocked}
            aria-describedby={publishNote ? `borrador-${variant.product_id}` : undefined}
          />
          Publicado en la tienda
        </label>
        {publishNote ? (
          <span id={`borrador-${variant.product_id}`} className="block text-xs text-muted">
            {publishNote}
          </span>
        ) : null}
      </div>

      {needsReason ? (
        <label className="block text-xs text-muted md:col-span-3">
          Motivo del cambio (obligatorio)
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={2}
            maxLength={500}
            aria-required="true"
            aria-invalid={field === "reason" ? true : undefined}
            className={`mt-1.5 ${internalInputClass}`}
          />
          <span className="mt-1 block text-xs text-muted">Queda en la auditoría junto con su historial.</span>
        </label>
      ) : null}

      <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs md:col-span-3">
        <Link href={`/admin/products/${variant.product_id}`} className="text-muted underline underline-offset-4 hover:text-foreground">
          Fotos y datos del producto
        </Link>
        <Link href={`/admin/products/${variant.product_id}/stock-card`} className="text-muted underline underline-offset-4 hover:text-foreground">
          Costo y stock
        </Link>
      </p>

      {error ? <p role="alert" className="text-sm text-danger md:col-span-3">{error}</p> : null}
      <div className="flex justify-end gap-2 md:col-span-3">
        <button type="button" className={`${touch} ${internalButtonClass}`} onClick={onCancel} disabled={saving}>Cancelar</button>
        <button type="submit" className={`${touch} ${internalPrimaryButtonClass}`} disabled={saving}>{saving ? "Guardando…" : "Guardar cambios"}</button>
      </div>
    </form>
  );
}

/** A sale price as the server takes it: digits, and at most two decimals after a point or a comma. */
const PRICE_TEXT = /^\d{1,8}([.,]\d{1,2})?$/;

/**
 * The variant's identity as this page READ it: what the variant endpoint needs to save only its price or publication,
 * and (review of #411) the same values as `expected_*`, so a change somebody made meanwhile is answered 409 `stale`
 * instead of being put back silently.
 */
const sameIdentity = (variant: AdminModelVariant, modelId: number) => {
  const option_ids = variant.options.map((o) => o.option_id);
  return {
    model_id: modelId, condition_line: variant.condition_line, option_ids,
    expected_model_id: modelId, expected_condition_line: variant.condition_line, expected_option_ids: option_ids,
  };
};

/** What a row action says when the server answered that the variant changed under the page. */
const STALE_ROW = "Otra persona cambió esta variante mientras la veías. No se guardó nada: la lista se volvió a cargar.";
const isStale = (err: unknown) => err instanceof CatalogApiError && err.status === 409 && err.code === "stale";

/**
 * CATALOG-ADMIN-UX-B — the price of a variant, changed on its row. Saved through the variant endpoint
 * (`PUT /admin/products/<id>/variant/`, `products.manage`) with its model, line and options unchanged, so the
 * server applies the same rules as «Editar variante»: the identity is left alone and only the price moves.
 */
function InlinePrice({
  variant, modelId, companyId, shown, disabled, onSaved, onRefused, onStale,
}: {
  variant: AdminModelVariant;
  modelId: number;
  companyId: number | null;
  /** What the cell says while closed («Sin precio» for a draft at 0,00). */
  shown: string;
  disabled: boolean;
  onSaved: (text: string) => void;
  onRefused: (text: string) => void;
  /** The variant changed under the page (409 `stale`): the page says so and reads the model again. */
  onStale: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(variant.price);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const ids = useId();
  useEffect(() => { if (open) field.current?.focus(); }, [open]);

  function close() {
    setOpen(false);
    setError(null);
    setValue(variant.price);
    requestAnimationFrame(() => opener.current?.focus());
  }

  async function save(event: React.FormEvent) {
    event.preventDefault();
    const text = value.trim().replace(",", ".");
    if (!PRICE_TEXT.test(value.trim())) { setError("Escribe el precio con hasta dos decimales, por ejemplo 1299.90."); return; }
    setBusy(true);
    setError(null);
    try {
      await setProductVariant(variant.product_id, { ...sameIdentity(variant, modelId), price: text }, companyId);
      setOpen(false);
      onSaved(`Precio de «${variant.name}» guardado.`);
    } catch (err) {
      if (isStale(err)) { setOpen(false); onStale(); return; }
      const text = message(err, "No se pudo guardar el precio.");
      setError(text);
      onRefused(text);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <span className="inline-flex flex-col items-end gap-1">
        <span>{shown}</span>
        <button
          ref={opener}
          type="button"
          className="min-h-[44px] text-xs text-muted underline underline-offset-4 hover:text-foreground disabled:opacity-50"
          disabled={disabled}
          onClick={() => { setValue(variant.price); setOpen(true); }}
          aria-label={`Cambiar precio de ${variant.name}`}
        >
          Cambiar precio
        </button>
      </span>
    );
  }
  return (
    <form onSubmit={save} aria-label={`Precio de ${variant.name}`} className="inline-flex flex-col items-end gap-1.5"
      onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); close(); } }}>
      <label className="sr-only" htmlFor={`${ids}-precio`}>Precio de venta de {variant.name}</label>
      <input
        id={`${ids}-precio`}
        ref={field}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        inputMode="decimal"
        autoComplete="off"
        disabled={busy}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${ids}-error` : undefined}
        className={`w-28 text-right ${touch} ${internalInputClass}`}
      />
      <span className="inline-flex gap-1.5">
        <button type="button" className={`${touch} ${internalButtonClass} px-3 text-xs`} onClick={close} disabled={busy}>Cancelar</button>
        <button type="submit" className={`${touch} ${internalPrimaryButtonClass} px-3 text-xs`} disabled={busy}>{busy ? "Guardando…" : "Guardar"}</button>
      </span>
      {error ? <span id={`${ids}-error`} role="alert" className="max-w-[14rem] text-xs text-danger">{error}</span> : null}
    </form>
  );
}

/**
 * CATALOG-ADMIN-UX-B — what a variant holds, under its stock: devices, devices set aside and orders still to hand
 * over (from its history, read for every variant at once).
 */
function StockSummary({ variant }: { variant: AdminModelVariant }) {
  const history = variant.history;
  const parts = [
    history?.units ? plural(history.units, "equipo", "equipos") : "",
    history?.reserved ? plural(history.reserved, "apartado", "apartados") : "",
    history?.open_orders ? plural(history.open_orders, "pedido por entregar", "pedidos por entregar") : "",
  ].filter(Boolean);
  return (
    <span className="inline-flex flex-col items-end">
      <span>{variant.stock}</span>
      {parts.length ? <span className="text-xs text-muted">{parts.join(" · ")}</span> : null}
    </span>
  );
}

export function CatalogModelEditor({
  modelId, canManage, companyId, canSeeCosts = false, canDelete = false,
}: {
  modelId: number; canManage: boolean; companyId: number | null;
  /** PR E: `costs.view` — the «Configuración comercial» summary may then show a supplier's agreed cost. */
  canSeeCosts?: boolean;
  /** VARIANT-SAFE-01: `products.delete` — «Eliminar» is offered (the server decides again, with the history). */
  canDelete?: boolean;
}) {
  const [model, setModel] = useState<AdminCatalogModelDetail | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [categories, setCategories] = useState<AdminCategory[]>([]);
  const [attributes, setAttributes] = useState<AdminCatalogAttribute[]>([]);
  const [lineLabels, setLineLabels] = useState<Record<CatalogLine, string>>(DEFAULT_LINE_LABELS);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  // Quitar una variante con historial: lo hace un superior, con motivo.
  const [removingId, setRemovingId] = useState<number | null>(null);
  const [removeReason, setRemoveReason] = useState("");
  // VARIANT-SAFE-01: the variant whose «Archivar / Desarchivar / Eliminar» is open, and a (de)activation on its way.
  const [lifecycle, setLifecycle] = useState<{ id: number; mode: VariantLifecycleMode } | null>(null);
  const [activeBusy, setActiveBusy] = useState<number | null>(null);
  // CATALOG-ADMIN-UX-B: a publication change from a row on its way (one at a time).
  const [rowBusy, setRowBusy] = useState<number | null>(null);
  const [models, setModels] = useState<AdminCatalogModel[]>([]);
  const [attributesLoaded, setAttributesLoaded] = useState(false);
  // A1: the palette of the model as the server last answered it (null while it loads).
  const [palette, setPalette] = useState<AdminModelPalette | null>(null);
  // PR E: the «Configuración comercial» summary is read again whenever what it summarises was re-read.
  const [summaryKey, setSummaryKey] = useState(0);
  const summaryRefresh = useMemo(() => ({ model, palette, summaryKey }), [model, palette, summaryKey]);
  const [paletteError, setPaletteError] = useState<string | null>(null);
  // A1b-2b debt 2: when the palette shown was last read; a failed re-read keeps it, marked as stale.
  const [paletteReadAt, setPaletteReadAt] = useState<Date | null>(null);
  // A2: the company's supplier vocabulary, read once: the aliases each palette chip shows.
  const [vocabulary, setVocabulary] = useState<CatalogVocabulary | null>(null);
  const [vocabularyError, setVocabularyError] = useState<string | null>(null);
  // A1b-2b: «Por revisar» in the variants panel, and the draft whose «Habilitar para la venta» is open.
  const [filter, setFilter] = useState<"all" | "review">("all");
  const [enablingId, setEnablingId] = useState<number | null>(null);
  const noticeRef = useRef<HTMLParagraphElement>(null);
  // A1b-2b: an enable call on its way (row actions wait), the page-level refusal that outlived its
  // confirmation, and the openers that take the focus back.
  const [enableBusy, setEnableBusy] = useState(false);
  const [rowAlert, setRowAlert] = useState<string | null>(null);
  const rowAlertRef = useRef<HTMLParagraphElement>(null);
  const enableButtons = useRef(new Map<number, HTMLButtonElement>());
  const reviewButton = useRef<HTMLButtonElement>(null);
  const confirmId = useId();
  const focusNotice = useRef(false);
  // Each variant's row of the palette payload (provenance, transition, price, picture), by product.
  const cockpit = useMemo(
    () => new Map((palette?.variants ?? []).map((row) => [row.product_id, row] as const)),
    [palette],
  );
  const paletteRequest = useRef(0);
  // CATALOG-EDITOR-FIX-01: the model's data is shown; «Editar modelo» opens the form.
  // «?editar=modelo» (the list's «Editar modelo») opens the form. This editor mounts only in the browser,
  // once the session is known, so the address can be read here.
  const [editingModel, setEditingModel] = useState(
    () => canManage && typeof window !== "undefined"
      && new URLSearchParams(window.location.search).get("editar") === "modelo",
  );
  const [slugConfirmed, setSlugConfirmed] = useState(false);
  // CATALOG-VARIANT-IMAGES: the variant whose pictures are open, and its gallery as the server keeps it.
  const [galleryFor, setGalleryFor] = useState<number | null>(null);
  const [galleryImages, setGalleryImages] = useState<AdminProductImage[] | null>(null);
  const [galleryError, setGalleryError] = useState<string | null>(null);
  const [coverBusy, setCoverBusy] = useState(false);
  const galleryButtons = useRef(new Map<number, HTMLButtonElement>());
  const galleryHeading = useRef<HTMLHeadingElement>(null);
  // A late answer for the variant opened before must not fill the gallery of the one open now.
  const galleryRequest = useRef(0);
  // The open variant, for callbacks that arrive late; and what its gallery still holds (not yet uploaded).
  const galleryOpen = useRef<number | null>(null);
  const [galleryWork, setGalleryWork] = useState<GalleryWork>({ staged: 0, sending: false });
  const galleryLocked = galleryWork.staged > 0 || galleryWork.sending;
  const onGalleryWork = useCallback((work: GalleryWork) => {
    setGalleryWork((current) => (
      current.staged === work.staged && current.sending === work.sending ? current : work));
  }, []);

  // While «Editar modelo» is open a reload (after a variant save) keeps what is being typed.
  const editingModelRef = useRef(false);
  // Only the newest read may land: an older one, or one that a save already overtook, is dropped.
  const loadRequest = useRef(0);
  const load = useCallback(() => {
    const request = ++loadRequest.current;
    fetchAdminCatalogModel(modelId, companyId).then(
      (loaded) => {
        if (request !== loadRequest.current) return;
        setModel(loaded);
        setDraft((current) => (editingModelRef.current && current ? current : toDraft(loaded)));
        setError(null);
      },
      (err) => { if (request === loadRequest.current) setError(message(err, "No se pudo cargar el modelo.")); },
    );
  }, [modelId, companyId]);

  const loadPalette = useCallback(() => {
    const request = ++paletteRequest.current;
    // The promise settles once this read did (the panel's «Volver a leer» waits on it).
    return fetchModelPalette(modelId, companyId).then(
      (loaded) => { if (request === paletteRequest.current) { setPalette(loaded); setPaletteError(null); setPaletteReadAt(new Date()); } },
      (err) => { if (request === paletteRequest.current) setPaletteError(message(err, "No se pudo cargar la paleta del modelo.")); },
    );
  }, [modelId, companyId]);

  useEffect(() => { load(); loadPalette(); }, [load, loadPalette]);
  useEffect(() => {
    let live = true;
    fetchCatalogVocabulary(companyId).then(
      (loaded) => { if (live) { setVocabulary(loaded); setVocabularyError(null); } },
      (err) => { if (live) setVocabularyError(readError(err, "No se pudieron leer los alias de proveedores.")); },
    );
    return () => { live = false; };
  }, [companyId]);
  // The company's models, for moving a variant: only once someone edits one.
  useEffect(() => {
    if (editingId === null || models.length) return;
    fetchAdminCatalogModels(companyId).then(setModels, () => {});
  }, [editingId, models.length, companyId]);
  useEffect(() => {
    fetchAdminCategories(companyId).then(setCategories, () => {});
    fetchCatalogAttributes(companyId).then((rows) => { setAttributes(rows); setAttributesLoaded(true); }, () => {});
    fetchCatalogSettings(companyId).then(
      (s) => setLineLabels({
        new: s.new_line_label?.trim() || DEFAULT_LINE_LABELS.new,
        used: s.used_line_label?.trim() || DEFAULT_LINE_LABELS.used,
      }),
      () => {},
    );
  }, [companyId]);

  useEffect(() => { editingModelRef.current = editingModel; }, [editingModel]);
  // After «Habilitar para la venta» the result is announced and takes the focus (the confirmation is gone).
  useEffect(() => {
    if (focusNotice.current && notice) { noticeRef.current?.focus(); focusNotice.current = false; }
  }, [notice]);
  useEffect(() => { if (rowAlert) rowAlertRef.current?.focus(); }, [rowAlert]);
  const loaded = model !== null;
  // «#variantes» goes to the variants — once there is something to show.
  useEffect(() => {
    if (!loaded) return;
    const target = window.location.hash.slice(1);
    if (target) document.getElementById(target)?.scrollIntoView({ block: "start" });
  }, [loaded]);

  function closeModelForm() {
    setSlugConfirmed(false);
    setEditingModel(false);
    // Leaving the form leaves «?editar=modelo» too: a reload shows the model, not the form again.
    const url = new URL(window.location.href);
    if (url.searchParams.has("editar")) {
      url.searchParams.delete("editar");
      window.history.replaceState(window.history.state, "", url);
    }
  }

  function cancelModel() {
    if (model) setDraft(toDraft(model));
    closeModelForm();
  }

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!draft) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const saved = await updateAdminCatalogModel(modelId, {
        name: draft.name.trim(),
        slug: draft.slug.trim(),
        category_id: draft.category_id ? Number(draft.category_id) : null,
        description: draft.description,
        image_url: draft.image_url.trim(),
        is_published_online: draft.is_published_online,
        sort_order: Number(draft.sort_order) || 0,
        ...(draft.is_featured !== null ? { is_featured: draft.is_featured } : {}),
      }, companyId);
      if (saved && typeof saved === "object" && "variants" in saved) {
        loadRequest.current += 1;
        setModel(saved);
        setDraft(toDraft(saved));
      }
      else load();
      // The palette carries the model's name: «Crear variante» proposes the name the server will generate.
      loadPalette();
      closeModelForm();
      setNotice("Modelo guardado.");
    } catch (err) {
      setError(message(err, "No se pudo guardar el modelo."));
    } finally {
      setSaving(false);
    }
  }

  function openGallery(productId: number) {
    if (galleryLocked) return;
    if (galleryFor === productId) { closeGallery(); return; }
    const request = ++galleryRequest.current;
    galleryOpen.current = productId;
    setGalleryWork({ staged: 0, sending: false });
    setGalleryFor(productId);
    setGalleryImages(null);
    setGalleryError(null);
    fetchProductImages(productId, companyId).then(
      (images) => { if (request === galleryRequest.current) setGalleryImages(images); },
      (err) => { if (request === galleryRequest.current) setGalleryError(message(err, "No se pudo cargar la galería.")); },
    );
  }

  function closeGallery() {
    if (galleryLocked) return;
    const opener = galleryFor === null ? undefined : galleryButtons.current.get(galleryFor);
    galleryRequest.current += 1;
    galleryOpen.current = null;
    setGalleryFor(null);
    setGalleryImages(null);
    setGalleryError(null);
    opener?.focus();
  }

  // The panel opens below the table: its title takes the focus, so a keyboard or a reader lands on it.
  useEffect(() => {
    if (galleryFor !== null) galleryHeading.current?.focus();
  }, [galleryFor]);

  /** Only the gallery of the variant open NOW; the model is read again once a change settles (`onSettled`). */
  function galleryChanged(productId: number, images: AdminProductImage[]) {
    if (galleryOpen.current !== productId) return;
    setGalleryImages(images);
  }

  async function coverFrom(image: AdminProductImage) {
    setCoverBusy(true);
    setError(null);
    setNotice(null);
    try {
      const saved = await updateAdminCatalogModel(modelId, { image_url: image.url }, companyId);
      if (saved && typeof saved === "object" && "variants" in saved) {
        loadRequest.current += 1; // a read already on its way is older than this answer
        setModel(saved);
        setDraft((current) => (current ? { ...current, image_url: saved.image_url ?? "" } : current));
      } else load();
      setNotice("Portada del modelo actualizada.");
    } catch (err) {
      setError(message(err, "No se pudo cambiar la portada del modelo."));
    } finally {
      setCoverBusy(false);
    }
  }

  async function removeVariant(productId: number, line: CatalogLine, reason?: string) {
    setError(null);
    setNotice(null);
    try {
      await setProductVariant(productId, {
        model_id: null, condition_line: line, option_ids: [], ...(reason ? { reason } : {}),
      }, companyId);
      setNotice("El producto ya no es una variante de este modelo.");
      setRemovingId(null);
      setRemoveReason("");
      load();
      loadPalette();
    } catch (err) {
      setError(message(err, "No se pudo quitar la variante."));
    }
  }

  async function setActive(variant: AdminModelVariant, active: boolean) {
    setError(null);
    setNotice(null);
    setActiveBusy(variant.product_id);
    try {
      await setProductActive(variant.product_id, active, companyId);
      setNotice(active ? `«${variant.name}» está activa.` : `«${variant.name}» quedó inactiva: no se vende en tienda ni en caja.`);
      load();
      loadPalette();
    } catch (err) {
      setError(message(err, active ? "No se pudo activar la variante." : "No se pudo desactivar la variante."));
    } finally {
      setActiveBusy(null);
    }
  }

  /** CATALOG-ADMIN-UX-B: a row's price or publication was saved: said, and the model read again. */
  function rowSaved(text: string) {
    setError(null);
    setRowAlert(null);
    setNotice(text);
    load();
    loadPalette();
  }

  /** CATALOG-ADMIN-UX-B: publish or hide one variant from its row, under the server's publication rules. */
  async function publish(variant: AdminModelVariant, next: boolean) {
    if (rowBusy !== null) return;
    setRowBusy(variant.product_id);
    setNotice(null);
    setRowAlert(null);
    try {
      await setProductVariant(variant.product_id, { ...sameIdentity(variant, modelId), is_published_online: next }, companyId);
      rowSaved(next ? `«${variant.name}» está publicada en la tienda.` : `«${variant.name}» ya no se muestra en la tienda.`);
    } catch (err) {
      if (isStale(err)) rowStale();
      else setRowAlert(message(err, next ? "No se pudo publicar la variante." : "No se pudo ocultar la variante."));
    } finally {
      setRowBusy(null);
    }
  }

  /** Review of #411: the variant changed under the page — nothing was written; said, and read again. */
  function rowStale() {
    setNotice(null);
    setRowAlert(STALE_ROW);
    load();
    loadPalette();
  }

  function lifecycleDone(text: string) {
    setLifecycle(null);
    setError(null);
    setNotice(text);
    focusNotice.current = true;
    load();
    loadPalette();
  }

  function enabled(variant: AdminModelVariant, answer: CockpitVariant, published: boolean) {
    const name = answer?.name || variant.name;
    setEnablingId(null);
    setError(null);
    setRowAlert(null);
    setNotice(published
      ? `«${name}» quedó habilitada para la venta y publicada en la tienda.`
      : `«${name}» quedó habilitada para la venta. Todavía no está publicada en la tienda.`);
    focusNotice.current = true;
    load();
    loadPalette();
  }

  function changedUnderUs(text: string) {
    setEnablingId(null);
    setNotice(null);
    setRowAlert(text);
    load();
    loadPalette();
  }

  function cancelEnable(productId: number) {
    setEnablingId(null);
    enableButtons.current.get(productId)?.focus();
  }

  function showReview() {
    setFilter("review");
    // The keyboard follows the eye: the filter that is now on takes the focus.
    reviewButton.current?.focus();
    document.getElementById("variantes")?.scrollIntoView?.({ block: "start" });
  }

  if (!model || !draft) {
    return error ? <ErrorBox message={error} /> : <Spinner label="Cargando modelo…" />;
  }
  // A published model's address is a page people may have; changing it breaks those links.
  const slugChanged = model.is_published_online && draft.slug.trim() !== "" && draft.slug.trim() !== model.slug;
  const noAttributes = attributesLoaded && attributes.length === 0;
  // A1: with a palette, a variant picks among the palette's attributes and options only. Editing one that holds an
  // option outside today's palette still lists that option, so the form shows what the variant is.
  const restricted = Boolean(palette?.has_palette);
  // A1b-2b debt 2: a palette is shown but its last re-read failed: nothing is created or enabled on it.
  const paletteStale = palette !== null && paletteError !== null;
  const paletteReady = palette !== null && paletteError === null;
  const formAttributes = (variant?: AdminModelVariant): AdminCatalogAttribute[] => {
    if (!palette || !restricted) return attributes;
    const own = new Map((variant?.options ?? []).map((o) => [o.attribute_id, o]));
    const rows = paletteAttributes(palette).map((attribute) => {
      const held = own.get(attribute.id);
      const options = held && !attribute.options.some((o) => o.id === held.option_id)
        ? [...attribute.options, { id: held.option_id, label: held.label, swatch_hex: held.swatch_hex, sort_order: Number.MAX_SAFE_INTEGER }]
        : attribute.options;
      return { id: attribute.id, name: attribute.name, kind: attribute.kind, role: attribute.role, sort_order: attribute.sort_order, options };
    });
    for (const link of own.values()) {
      if (rows.some((r) => r.id === link.attribute_id)) continue;
      const source = attributes.find((a) => a.id === link.attribute_id);
      rows.push({
        id: link.attribute_id, name: link.attribute_name, kind: source?.kind ?? "text", role: source?.role ?? "other",
        sort_order: source?.sort_order ?? 0,
        options: [{ id: link.option_id, label: link.label, swatch_hex: link.swatch_hex, sort_order: 0 }],
      });
    }
    return rows;
  };

  // A variant's options in the palette's attribute order (capacity → colour → SIM → region → other), as the
  // configurations read; an attribute the palette payload does not list keeps its place at the end.
  const attributeRank = new Map((palette?.attributes ?? []).map((attribute, index) => [attribute.id, index] as const));
  const orderedOptions = (options: AdminModelVariant["options"]) => [...options].sort(
    (a, b) => (attributeRank.get(a.attribute_id) ?? Number.MAX_SAFE_INTEGER) - (attributeRank.get(b.attribute_id) ?? Number.MAX_SAFE_INTEGER),
  );
  // «Por revisar»: what the palette payload says each variant lacks (a row it does not know is never flagged).
  const needsLook = (variant: AdminModelVariant) => {
    const row = cockpit.get(variant.product_id);
    return row ? reviewReasons(row).length > 0 : false;
  };
  const reviewCount = model.variants.filter(needsLook).length;
  // The filter needs the A1b-2 fields: an older server (or a palette that did not load) offers no «Por revisar».
  const cockpitReady = typeof palette?.summary.pending_drafts === "number";
  const shownVariants = filter === "review" && cockpitReady ? model.variants.filter(needsLook) : model.variants;

  return (
    <div className="space-y-6">
      <p className="text-sm">
        <Link href="/admin/products/models" className="text-muted underline-offset-4 hover:text-foreground hover:underline">← Todos los modelos</Link>
      </p>
      {notice ? (
        <p ref={noticeRef} tabIndex={-1} role="status" className="rounded-lg border border-success-border px-4 py-3 text-sm text-success focus:outline-none">
          {notice}
        </p>
      ) : null}
      {error ? <ErrorBox message={error} /> : null}
      {rowAlert ? (
        <p ref={rowAlertRef} tabIndex={-1} role="alert" className="rounded-lg border border-warning-border bg-warning-surface px-4 py-3 text-sm text-warning focus:outline-none">
          {rowAlert}
        </p>
      ) : null}

      <ModelStatusSummary palette={palette} error={paletteError} onShowReview={showReview} />

      {/* CATALOG-ADMIN-UX-B: a model without a palette admits any option of the company — said first, with the way out. */}
      {palette && !paletteError && !palette.has_palette ? (
        <div role="note" aria-label="Modelo sin paleta" className="rounded-lg border border-warning-border bg-warning-surface px-4 py-3 text-sm text-warning">
          <p>
            <strong>Este modelo no tiene paleta.</strong> No dice qué capacidades, colores, SIM o regiones admite, así que
            sus variantes podrían llevar cualquier opción de la empresa (también los colores de otros modelos). Las variantes
            no se crean desde la paleta hasta definirla.
          </p>
          <a href="#paleta" className={`mt-1 inline-flex ${touch} items-center font-semibold underline underline-offset-4`}>
            Definir las opciones de este modelo
          </a>
        </div>
      ) : null}

      {/* PR E: what the shop will show and what is missing, each part linked to the section that edits it. */}
      <ModelCommercialOverview modelId={modelId} companyId={companyId} canSeeCosts={canSeeCosts} refreshKey={summaryRefresh} />

      <Panel
        id="modelo"
        title={model.name}
        description="Los datos que la tienda muestra en la página del modelo."
        action={canManage && !editingModel ? (
          <button type="button" className={`${touch} ${internalPrimaryButtonClass}`} onClick={() => setEditingModel(true)}>Editar modelo</button>
        ) : null}
      >
        {editingModel && canManage ? (
          <form onSubmit={save} className="grid gap-3 md:grid-cols-2" aria-label="Editar modelo">
            <label className="block text-xs text-muted">
              Nombre
              <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} className={`mt-1.5 ${internalInputClass}`} />
            </label>
            <label className="block text-xs text-muted">
              Dirección
              <input value={draft.slug} onChange={(e) => { setDraft({ ...draft, slug: e.target.value }); setSlugConfirmed(false); }} className={`mt-1.5 font-mono ${internalInputClass}`} />
            </label>
            {slugChanged ? (
              <div className="space-y-2 rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-sm text-warning md:col-span-2">
                <p role="note">
                  El modelo está publicado: su página actual, /modelo/{model.slug}, dejará de funcionar y los enlaces
                  que ya compartiste llevarán a una página no encontrada. La nueva será /modelo/{draft.slug.trim() || "…"}.
                </p>
                <label className="flex items-center gap-2 text-foreground">
                  <input type="checkbox" checked={slugConfirmed} onChange={(e) => setSlugConfirmed(e.target.checked)} />
                  Entiendo que la dirección anterior dejará de funcionar
                </label>
              </div>
            ) : null}
            <label className="block text-xs text-muted">
              Categoría
              <select value={draft.category_id} onChange={(e) => setDraft({ ...draft, category_id: e.target.value })} className={`mt-1.5 ${internalInputClass}`}>
                <option value="">Sin categoría</option>
                {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
            <label className="block text-xs text-muted">
              Orden
              <input type="number" value={draft.sort_order} onChange={(e) => setDraft({ ...draft, sort_order: e.target.value })} className={`mt-1.5 ${internalInputClass}`} />
            </label>
            <label className="block text-xs text-muted md:col-span-2">
              Imagen (dirección)
              <input value={draft.image_url} onChange={(e) => setDraft({ ...draft, image_url: e.target.value })} className={`mt-1.5 ${internalInputClass}`} />
            </label>
            <div className="md:col-span-2">
              <DescriptionEditor
                id="model-description"
                label="Descripción"
                value={draft.description}
                onChange={(description) => setDraft({ ...draft, description })}
                disabled={saving}
              />
            </div>
            <label className="flex items-center gap-2 text-sm text-foreground">
              <input type="checkbox" checked={draft.is_published_online} onChange={(e) => setDraft({ ...draft, is_published_online: e.target.checked })} />
              Publicado en la tienda en línea
            </label>
            {draft.is_featured !== null ? (
              <label className="flex items-center gap-2 text-sm text-foreground">
                <input type="checkbox" checked={draft.is_featured} onChange={(e) => setDraft({ ...draft, is_featured: e.target.checked })} />
                Destacado: la tienda lo muestra primero en la lista de modelos
              </label>
            ) : null}
            <div className="flex justify-end gap-2 md:col-span-2">
              <button type="button" className={`${touch} ${internalButtonClass}`} onClick={cancelModel} disabled={saving}>Cancelar</button>
              <button type="submit" className={`${touch} ${internalPrimaryButtonClass}`} disabled={saving || (slugChanged && !slugConfirmed) || draft.description.length > DESCRIPTION_MAX_LENGTH}>
                {saving ? "Guardando…" : "Guardar cambios"}
              </button>
            </div>
          </form>
        ) : (
          <dl className="grid gap-x-6 gap-y-3 text-sm md:grid-cols-2">
            <div><dt className="text-xs text-muted">Nombre</dt><dd className="text-foreground">{model.name}</dd></div>
            <div><dt className="text-xs text-muted">Dirección</dt><dd className="font-mono text-foreground">/modelo/{model.slug}</dd></div>
            <div><dt className="text-xs text-muted">Categoría</dt><dd className="text-foreground">{categories.find((c) => c.id === model.category_id)?.name ?? (model.category_id ? "—" : "Sin categoría")}</dd></div>
            <div><dt className="text-xs text-muted">Tienda</dt><dd className="text-foreground">{model.is_published_online ? "Publicado" : "Oculto"}{model.is_featured ? " · destacado" : ""} · orden {model.sort_order ?? 0}</dd></div>
            <div className="md:col-span-2">
              <dt className="text-xs text-muted">Imagen</dt>
              <dd className="text-foreground"><ModelImage url={model.image_url} name={model.name} /></dd>
              {model.image_url && model.cover_public === false ? (
                // COVER-LICENCE-GATE: kept as saved, never shown on the shop until it is a verified upload.
                <dd data-testid="cover-not-public" className="mt-2 max-w-xl text-xs leading-5 text-muted">
                  No visible en la tienda: la portada debe ser una imagen subida a la tienda con su licencia verificada.
                  Usa «Usar como portada del modelo» sobre una foto verificada de una variante.
                </dd>
              ) : null}
            </div>
            <div className="md:col-span-2">
              <dt className="text-xs text-muted">Descripción</dt>
              <dd className="mt-1">
                {model.description?.trim() ? (
                  <RichText
                    source={model.description}
                    testId="model-description-preview"
                    className="max-h-[28rem] overflow-y-auto rounded-lg border border-bd-border bg-background px-4 py-3 text-sm leading-7 text-muted"
                  />
                ) : <span className="text-foreground">Sin descripción</span>}
                {canManage ? (
                  <button type="button" className={`mt-2 ${touch} ${internalButtonClass}`} onClick={() => setEditingModel(true)}>Editar descripción</button>
                ) : null}
              </dd>
            </div>
          </dl>
        )}
      </Panel>

      {/* Keyed by model: a draft or a save conflict of one model never shows on another (#324 review). */}
      <ModelPalettePanel
        key={modelId}
        modelId={modelId}
        companyId={companyId}
        canManage={canManage}
        palette={palette}
        error={paletteError}
        onSaved={(answer) => { paletteRequest.current += 1; setPalette(answer); setPaletteError(null); setPaletteReadAt(new Date()); load(); }}
        lineLabels={lineLabels}
        modelName={model.name}
        onCreated={() => { setFilter("all"); setRowAlert(null); load(); loadPalette(); }}
        onStale={loadPalette}
        readAt={paletteReadAt}
        onRetry={loadPalette}
        vocabulary={vocabulary}
        vocabularyError={vocabularyError}
      />

      {/* PR E: this model's own order of its options on its public page. */}
      <ModelOptionOrder modelId={modelId} canManage={canManage} companyId={companyId} refreshKey={palette} />

      <Panel
        id="variantes"
        title="Variantes"
        description="Los productos que son opciones de este modelo, con su línea y sus opciones."
        action={canManage && !adding ? (
          <button type="button" className={`${touch} ${internalPrimaryButtonClass}`} onClick={() => setAdding(true)}>+ Agregar variante</button>
        ) : null}
      >
        {canManage && adding ? (
          <AddVariantForm
            modelId={modelId}
            companyId={companyId}
            attributes={formAttributes()}
            restricted={restricted}
            noPalette={palette !== null && !paletteError && !palette.has_palette}
            lineLabels={lineLabels}
            onCancel={() => setAdding(false)}
            onSaved={() => { setAdding(false); setNotice("Variante guardada."); load(); loadPalette(); }}
          />
        ) : null}
        {noAttributes ? (
          <p className="mb-4 rounded-lg border border-bd-border px-3 py-2 text-xs text-muted">
            Para que cada variante diga su capacidad o su color, crea primero los atributos y sus opciones en{" "}
            <Link href="/admin/products/models#atributos" className="text-foreground underline underline-offset-4">Atributos y opciones</Link>.
          </p>
        ) : null}
        {paletteError && model.variants.length > 0 ? (
          <p id={`${confirmId}-paleta`} role="note" className="mb-4 rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-xs text-warning">
            No se pudo leer el estado comercial de las variantes (borrador, habilitada): la paleta no se pudo leer o
            actualizar. Vuelve a leerla en «Opciones de este modelo» antes de publicarlas o habilitarlas.
          </p>
        ) : null}
        {model.variants.length > 0 && cockpitReady ? (
          <div role="group" className="mb-4 flex flex-wrap gap-2" aria-label="Filtrar variantes">
            <button
              type="button"
              aria-pressed={filter === "all"}
              disabled={enableBusy}
              onClick={() => setFilter("all")}
              className={`${rowButtonClass} ${filter === "all" ? "border-foreground/40 bg-foreground/[0.04]" : "text-muted"}`}
            >
              Todas ({model.variants.length})
            </button>
            <button
              type="button"
              ref={reviewButton}
              aria-pressed={filter === "review"}
              disabled={enableBusy}
              onClick={() => setFilter("review")}
              className={`${rowButtonClass} ${filter === "review" ? "border-foreground/40 bg-foreground/[0.04]" : "text-muted"}`}
            >
              Por revisar ({reviewCount})
            </button>
          </div>
        ) : null}
        {model.variants.length === 0 ? (
          <EmptyBox message="Este modelo todavía no tiene variantes." />
        ) : shownVariants.length === 0 ? (
          <EmptyBox message="Ninguna variante pide revisión: no hay borradores y todas tienen precio, imagen y están dentro de la paleta." />
        ) : (
          <div className="@container">
          <TableWrap>
            <thead>
              <tr className="border-b border-bd-border">
                {/* The state (and «Habilitar para la venta») right after the name: in view on a phone. */}
                <Th>Producto</Th><Th>Estado</Th><Th>Línea</Th><Th>Opciones</Th><Th right>Precio</Th><Th right>Stock</Th>
                {canManage ? <Th right>Acciones</Th> : null}
              </tr>
            </thead>
            <tbody>
              {shownVariants.map((variant) => (
                <Fragment key={variant.product_id}>
                  <tr className="border-b border-bd-border/60">
                    <Td>
                      <Link href={`/admin/products/${variant.product_id}`} className="underline-offset-4 hover:underline">{variant.name}</Link>
                      {variant.sku || variant.code ? <span className="block font-mono text-xs text-muted">{variant.sku || variant.code}</span> : null}
                      <span className="mt-1.5 block"><VariantThumb variant={variant} /></span>
                    </Td>
                    <Td>
                      {variant.archived ? (
                        <span className="mb-1 flex flex-wrap items-center gap-1.5" title={variant.archive_reason || undefined}>
                          <ArchivedBadge />
                        </span>
                      ) : variant.is_active === false ? (
                        <span className="mb-1 inline-flex min-h-6 items-center whitespace-nowrap rounded-full border border-bd-border px-2 text-[11px] font-semibold text-muted">
                          Inactiva
                        </span>
                      ) : null}
                      <CommercialCell
                        row={cockpit.get(variant.product_id)}
                        published={variant.is_published_online}
                        canManage={canManage}
                        showReasons={filter === "review"}
                        action={canManage && !variant.archived && variant.is_active !== false && cockpit.get(variant.product_id)
                          && !cockpit.get(variant.product_id)?.draft_pending ? (
                          <button
                            type="button"
                            className={`${touch} mt-1 inline-flex items-center whitespace-nowrap rounded-lg border border-bd-border px-3 text-xs font-semibold text-foreground transition-colors hover:border-foreground/25 disabled:cursor-not-allowed disabled:opacity-50`}
                            onClick={() => void publish(variant, !variant.is_published_online)}
                            disabled={enableBusy || rowBusy !== null || paletteStale}
                            aria-describedby={paletteStale ? `${confirmId}-paleta` : undefined}
                            aria-label={`${variant.is_published_online ? "Ocultar de la tienda" : "Publicar en la tienda"} ${variant.name}`}
                          >
                            {rowBusy === variant.product_id ? "Guardando…" : variant.is_published_online ? "Ocultar de la tienda" : "Publicar en la tienda"}
                          </button>
                        ) : canManage && cockpit.get(variant.product_id)?.draft_pending ? (
                          <button
                            type="button"
                            ref={(node) => {
                              if (node) enableButtons.current.set(variant.product_id, node);
                              else enableButtons.current.delete(variant.product_id);
                            }}
                            className={`${touch} mt-1 inline-flex items-center whitespace-nowrap rounded-lg bg-primary px-3 text-xs font-bold text-background transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50`}
                            onClick={() => { setRowAlert(null); setEnablingId(enablingId === variant.product_id ? null : variant.product_id); }}
                            disabled={enableBusy || paletteStale}
                            aria-describedby={paletteStale ? `${confirmId}-paleta` : undefined}
                            aria-expanded={enablingId === variant.product_id}
                            aria-controls={enablingId === variant.product_id ? confirmId : undefined}
                            aria-label={`Habilitar ${variant.name} para la venta`}
                          >
                            Habilitar para la venta
                          </button>
                        ) : null}
                      />
                    </Td>
                    <Td muted>{lineLabels[variant.condition_line] ?? variant.condition_line}</Td>
                    <Td>
                      <span className="flex flex-wrap gap-1.5">
                        {orderedOptions(variant.options).map((option) => (
                          <span key={option.option_id} className="inline-flex items-center gap-1 rounded-full border border-bd-border px-2 py-0.5 text-xs">
                            {option.swatch_hex ? (
                              <span aria-hidden="true" className="h-3 w-3 rounded-full border border-foreground/25" style={{ backgroundColor: option.swatch_hex }} />
                            ) : null}
                            <span className="text-muted">{option.attribute_name}:</span> {option.label}
                          </span>
                        ))}
                        {variant.options.length === 0 ? <span className="text-muted">—</span> : null}
                        {variant.palette_status && variant.palette_status !== "variante_existente" ? (
                          <PaletteStatusBadge status={variant.palette_status} />
                        ) : null}
                      </span>
                    </Td>
                    <Td right muted>
                      {/* A draft at 0,00 has no price yet: said in words, never as a price. */}
                      {canManage && !variant.archived ? (
                        <InlinePrice
                          key={`${variant.product_id}-${variant.price}`}
                          variant={variant}
                          modelId={modelId}
                          companyId={companyId}
                          shown={cockpit.get(variant.product_id)?.draft_pending && cockpit.get(variant.product_id)?.price_set === false
                            ? "Sin precio" : formatSoles(variant.price)}
                          disabled={enableBusy || rowBusy !== null}
                          onSaved={rowSaved}
                          onRefused={() => setNotice(null)}
                          onStale={rowStale}
                        />
                      ) : cockpit.get(variant.product_id)?.draft_pending && cockpit.get(variant.product_id)?.price_set === false
                        ? "Sin precio" : formatSoles(variant.price)}
                    </Td>
                    <Td right><StockSummary variant={variant} /></Td>
                    {canManage ? (
                      <Td right>
                        <span className="inline-flex flex-wrap justify-end gap-1.5">
                          <button
                            type="button"
                            ref={(node) => {
                              if (node) galleryButtons.current.set(variant.product_id, node);
                              else galleryButtons.current.delete(variant.product_id);
                            }}
                            className={rowButtonClass}
                            onClick={() => openGallery(variant.product_id)}
                            disabled={galleryLocked || enableBusy}
                            aria-expanded={galleryFor === variant.product_id}
                            aria-controls="imagenes-variante"
                            aria-label={`Imágenes de ${variant.name}`}
                          >
                            Imágenes
                          </button>
                          <button
                            type="button"
                            className={rowButtonClass}
                            disabled={enableBusy}
                            onClick={() => setEditingId(editingId === variant.product_id ? null : variant.product_id)}
                            aria-expanded={editingId === variant.product_id}
                            aria-label={`Editar variante ${variant.name}`}
                          >
                            Editar variante
                          </button>
                          <button
                            type="button"
                            className={rowButtonClass}
                            disabled={variant.removal === "blocked" || enableBusy}
                            title={variant.removal === "blocked"
                              ? "Tiene equipos, stock o pedidos sin entregar: sacarla cambiaría la línea de esos equipos. Edítala en su lugar."
                              : undefined}
                            onClick={() => (variant.removal === "superior"
                              ? setRemovingId(removingId === variant.product_id ? null : variant.product_id)
                              : void removeVariant(variant.product_id, variant.condition_line))}
                            aria-label={`Quitar ${variant.name} del modelo`}
                          >
                            Quitar del modelo
                          </button>
                          {/* VARIANT-SAFE-01 */}
                          {!variant.archived && typeof variant.is_active === "boolean" ? (
                            <button
                              type="button"
                              className={rowButtonClass}
                              disabled={enableBusy || activeBusy !== null}
                              onClick={() => void setActive(variant, !variant.is_active)}
                              aria-label={`${variant.is_active ? "Desactivar" : "Activar"} ${variant.name}`}
                            >
                              {variant.is_active ? "Desactivar" : "Activar"}
                            </button>
                          ) : null}
                          {typeof variant.archived === "boolean" ? (
                            <button
                              type="button"
                              className={rowButtonClass}
                              disabled={enableBusy}
                              onClick={() => {
                                const mode: VariantLifecycleMode = variant.archived ? "unarchive" : "archive";
                                setLifecycle(lifecycle?.id === variant.product_id && lifecycle.mode === mode ? null : { id: variant.product_id, mode });
                              }}
                              aria-expanded={lifecycle?.id === variant.product_id && lifecycle.mode !== "delete"}
                              aria-label={`${variant.archived ? "Desarchivar" : "Archivar"} ${variant.name}`}
                            >
                              {variant.archived ? "Desarchivar" : "Archivar"}
                            </button>
                          ) : null}
                          {canDelete && typeof variant.archived === "boolean" ? (
                            <button
                              type="button"
                              className={rowButtonClass}
                              disabled={enableBusy}
                              onClick={() => setLifecycle(lifecycle?.id === variant.product_id && lifecycle.mode === "delete"
                                ? null : { id: variant.product_id, mode: "delete" })}
                              aria-expanded={lifecycle?.id === variant.product_id && lifecycle.mode === "delete"}
                              aria-label={`Eliminar ${variant.name}`}
                            >
                              Eliminar
                            </button>
                          ) : null}
                        </span>
                      </Td>
                    ) : null}
                  </tr>
                  {canManage && removingId === variant.product_id ? (
                    <tr className="border-b border-bd-border/60">
                      <td colSpan={8} className="px-3 py-3">
                        <div data-testid={`remove-variant-${variant.product_id}`} className={`${pinnedRow} space-y-2 text-sm`}>
                          <p className="text-foreground">
                            Esta variante ya tiene ventas: sacarla del modelo lo hace un administrador de la empresa, con
                            un motivo que queda en la auditoría.
                          </p>
                          <label className="block text-xs text-muted">
                            Motivo
                            <textarea
                              value={removeReason}
                              onChange={(e) => setRemoveReason(e.target.value)}
                              rows={2}
                              className={`mt-1.5 ${internalInputClass}`}
                            />
                          </label>
                          <div className="flex gap-2">
                            <button
                              type="button"
                              className={`${touch} ${internalPrimaryButtonClass}`}
                              disabled={removeReason.trim().length < 5}
                              onClick={() => void removeVariant(variant.product_id, variant.condition_line, removeReason.trim())}
                            >
                              Quitar del modelo
                            </button>
                            <button type="button" className={`${touch} ${internalButtonClass}`} onClick={() => setRemovingId(null)}>Cancelar</button>
                          </div>
                        </div>
                      </td>
                    </tr>
                  ) : null}
                  {canManage && lifecycle?.id === variant.product_id ? (
                    <tr className="border-b border-bd-border/60">
                      <td colSpan={8} className="px-3 py-3">
                        <div className={pinnedRow}>
                          <VariantLifecycleDialog
                            key={`${variant.product_id}-${lifecycle.mode}`}
                            productId={variant.product_id}
                            name={variant.name}
                            mode={lifecycle.mode}
                            companyId={companyId}
                            onDone={lifecycleDone}
                            onCancel={() => setLifecycle(null)}
                          />
                        </div>
                      </td>
                    </tr>
                  ) : null}
                  {canManage && enablingId === variant.product_id ? (
                    <tr className="border-b border-bd-border/60">
                      <td colSpan={8} className="px-3 py-3">
                        <div className={pinnedRow}>
                          <EnableSaleConfirm
                            id={confirmId}
                            variant={variant}
                            stillDraft={Boolean(cockpit.get(variant.product_id)?.draft_pending)}
                            blockedReason={paletteStale ? "La paleta no se pudo actualizar: vuelve a leerla en «Opciones de este modelo» antes de habilitar." : null}
                            companyId={companyId}
                            onEnabled={(answer, published) => enabled(variant, answer, published)}
                            onCancel={() => cancelEnable(variant.product_id)}
                            onChanged={changedUnderUs}
                            onBusy={setEnableBusy}
                          />
                        </div>
                      </td>
                    </tr>
                  ) : null}
                  {canManage && editingId === variant.product_id ? (
                    <tr className="border-b border-bd-border/60">
                      <td colSpan={8} className="px-3 py-3">
                        <div className={pinnedRow}>
                        <EditVariantForm
                          variant={variant}
                          modelId={modelId}
                          models={models}
                          attributes={formAttributes(variant)}
                          restricted={restricted}
                          noAttributes={noAttributes}
                          lineLabels={lineLabels}
                          companyId={companyId}
                          onCancel={() => setEditingId(null)}
                          onSaved={() => { setEditingId(null); setNotice("Variante actualizada."); load(); loadPalette(); }}
                          pendingDraft={Boolean(cockpit.get(variant.product_id)?.draft_pending)}
                          paletteReady={paletteReady}
                        />
                        </div>
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              ))}
            </tbody>
          </TableWrap>
          </div>
        )}
        {canManage && galleryFor !== null ? (() => {
          const variant = model.variants.find((row) => row.product_id === galleryFor);
          if (!variant) return null;
          const title = `Imágenes de ${variant.name}`;
          return (
            <section
              id="imagenes-variante"
              aria-labelledby="imagenes-variante-titulo"
              className="mt-6 min-w-0 rounded-xl border border-bd-border bg-background p-4 sm:p-5"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h3
                    id="imagenes-variante-titulo"
                    ref={galleryHeading}
                    tabIndex={-1}
                    className="break-words text-sm font-semibold text-foreground focus:outline-none"
                  >
                    {title}
                  </h3>
                  <p className="mt-1 text-xs text-muted">
                    Sólo de esta variante: las demás conservan las suyas. La principal es la que muestra la tienda al
                    elegirla.
                  </p>
                </div>
                <button
                  type="button"
                  className={internalButtonClass}
                  onClick={closeGallery}
                  disabled={galleryLocked}
                  aria-label={`Cerrar imágenes de ${variant.name}`}
                >
                  Cerrar
                </button>
              </div>
              {galleryLocked ? (
                <p role="status" className="mt-3 rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-xs text-warning">
                  {galleryWork.sending
                    ? "Subiendo imágenes… Espera a que terminen para cerrar o cambiar de variante."
                    : `${galleryWork.staged === 1 ? "1 imagen sin subir" : `${galleryWork.staged} imágenes sin subir`}: `
                      + "súbelas o quítalas de la lista para cerrar o cambiar de variante."}
                </p>
              ) : null}
              <div className="mt-4">
                {galleryError ? <ErrorBox message={galleryError} /> : galleryImages === null ? (
                  <Spinner label="Cargando imágenes…" />
                ) : (
                  <ProductGallery
                    key={variant.product_id}
                    productId={variant.product_id}
                    productName={variant.name}
                    images={galleryImages}
                    onChange={(images) => galleryChanged(variant.product_id, images)}
                    onWorkChange={onGalleryWork}
                    onSettled={() => { load(); loadPalette(); }}
                    companyId={companyId}
                    stageBeforeUpload
                    renderImageActions={(image, position) => (
                      (model.image_url || "") === image.url ? (
                        <span className="min-h-9 content-center rounded-full border border-bd-border px-2.5 text-[11px] font-semibold text-foreground">
                          Portada del modelo
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={coverBusy}
                          onClick={() => void coverFrom(image)}
                          aria-label={`Usar como portada del modelo: imagen ${position}`}
                          className={`${internalButtonClass} min-h-9 px-3 py-1.5 text-xs`}
                        >
                          Usar como portada del modelo
                        </button>
                      )
                    )}
                  />
                )}
              </div>
            </section>
          );
        })() : null}
      </Panel>

      {/* PR E (API of PR C): one gallery per colour, with where each picture comes from. */}
      <FinishImagesManager
        modelId={modelId}
        modelName={model.name}
        canManage={canManage}
        companyId={companyId}
        onChanged={() => setSummaryKey((n) => n + 1)}
      />

      <ModelAccessoriesPanel modelId={modelId} companyId={companyId} canManage={canManage} />
    </div>
  );
}
