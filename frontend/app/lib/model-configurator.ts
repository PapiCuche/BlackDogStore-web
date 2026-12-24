"use client";

/**
 * P2 · F1 — the model page's behaviour, without its look.
 *
 * Until F1 this lived inside `ModelDetail`, mixed with the V3 markup. The V4
 * preview (`/v4/modelo/[slug]`) needs exactly the same behaviour with another
 * presentation, so it is here once and both designs call it:
 *
 *  - `useCatalogModel`: reads the model, and reads it again on demand (after a
 *    refusal such as «unit_taken»);
 *  - `useLineChoice`: which line (new / used) is shown;
 *  - `useNewLineConfigurator`: the chosen combination, its gallery, and adding
 *    one device of it to the cart (from the shelf or «bajo pedido»);
 *  - `useUsedLineConfigurator`: the filters over used devices, and buying one;
 *  - `useAccessoryCart` (P2 · F3): adding one accessory that fits the model.
 *
 * Nothing here decides a word or a colour: every label still comes from the
 * API or from `catalog-models.ts`.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { emitCartChange } from "./cart";
import { DEFAULT_CURRENCY, toItem } from "./analytics/items";
import { track } from "./analytics/service";
import { isManagedStorefrontImage } from "./storefront-media";
import {
  CartError,
  addDeviceToCart,
  chooseOption,
  addProductToCart,
  fetchCatalogModel,
  initialSelection,
  isOnOrderVariant,
  matchVariant,
  overStockOffer,
  roleOrderedAttributes,
  selectionForVariant,
  sortedAttributes,
  type CatalogModel,
  type ConditionLine,
  type ModelAccessory,
  type ModelAttribute,
  type OnOrder,
  type Selection,
  type UsedUnit,
  type Variant,
  type VariantImage,
} from "./catalog-models";

/** What the page tells the buyer after a cart write. */
export type ConfiguratorStatus = { kind: "success" | "error"; message: string } | null;

export const CONDITION_LINES: ConditionLine[] = ["new", "used"];

/**
 * The order the attributes (and so the hierarchical selection) follow:
 * `sort_order` as the company set it (V3, unchanged), or P2 · V4 `role`:
 * capacity, colour, SIM, region, then the rest (`roleOrderedAttributes`).
 */
export type AttributeOrder = "sort_order" | "role";

function orderedAttributes(attributes: ModelAttribute[], order: AttributeOrder): ModelAttribute[] {
  return order === "role" ? roleOrderedAttributes(attributes) : sortedAttributes(attributes);
}

/**
 * The refusals that mean the page's availability is stale: the model is read
 * again so it stops offering what is gone. One rule for devices and accessories.
 */
export function refusalChangedStock(error: unknown): boolean {
  return error instanceof CartError && error.code === "unit_taken";
}

export function cartErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "No se pudo agregar al carrito.";
}

// ---------------------------------------------------------------------------
// The model
// ---------------------------------------------------------------------------

/**
 * `model`: `undefined` while loading, `null` when there is no such published
 * model. `error`: why the read failed. `reload` reads it again.
 *
 * P2 · F2 — `initial`: what the server already read for this request (the V4
 * page), shown from the first paint. It is still read again here: prices and
 * availability move. Without it (V3) nothing changes: the page starts loading.
 */
export function useCatalogModel(slug: string, initial?: CatalogModel | null) {
  const [model, setModel] = useState<CatalogModel | null | undefined>(initial);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const reload = useCallback(() => setReloadKey((key) => key + 1), []);

  useEffect(() => {
    let cancelled = false;
    fetchCatalogModel(slug).then(
      (data) => { if (!cancelled) { setModel(data); setError(null); } },
      (err) => { if (!cancelled) setError(err instanceof Error ? err.message : "No se pudo cargar el modelo."); },
    );
    return () => { cancelled = true; };
  }, [slug, reloadKey]);

  return { model, error, reload };
}

/** The lines with something to show, in the page's order. */
export function offeredLines(model: CatalogModel | null | undefined): ConditionLine[] {
  return model ? CONDITION_LINES.filter((key) => (model.lines?.[key]?.count ?? 0) > 0) : [];
}

/**
 * The buyer's choice while it is still offered; otherwise `?line=`, otherwise
 * the first line with something. `null` when no line has anything.
 */
export function useLineChoice(model: CatalogModel | null | undefined, initialLine?: string) {
  const [chosenLine, setLine] = useState<ConditionLine | null>(null);
  const offered = offeredLines(model);
  const line: ConditionLine | null =
    chosenLine && offered.includes(chosenLine)
      ? chosenLine
      : initialLine && offered.includes(initialLine as ConditionLine)
        ? (initialLine as ConditionLine)
        : offered[0] ?? null;
  return { offered, line, setLine };
}

/** The server's word when it sends one; before it, the same rule from what it sent. */
export function isModelSoldOut(model: CatalogModel): boolean {
  return model.sold_out
    ?? (!(model.variants ?? []).some((variant) => variant.available) && (model.used_units ?? []).length === 0);
}

// ---------------------------------------------------------------------------
// Where a picture comes from
// ---------------------------------------------------------------------------

/** A picture the shop did not upload (a supplier's or a manufacturer's CDN): it shows the product, not this one. */
export const REFERENCE_IMAGE_LABEL = "Imagen referencial";
/** The real photos of one used device, uploaded by the shop. */
export const DEVICE_PHOTOS_LABEL = "Fotos de este equipo";

/**
 * The caption a picture carries, or `null` for none.
 *
 * Only what the shop uploaded from its panel is the shop's own picture
 * (`isManagedStorefrontImage`). Anything else is «Imagen referencial» — also
 * on a used device, whose photos are only presented as «this device» when the
 * shop uploaded them.
 */
export function photoLabel(url: string, source: "catalog" | "device", isDemo = false): string | null {
  // CATALOG-REFERENCE-01 · PR C: a demo resource is never presented as the product, even when the shop uploaded it.
  if (isDemo || !isManagedStorefrontImage(url)) return REFERENCE_IMAGE_LABEL;
  return source === "device" ? DEVICE_PHOTOS_LABEL : null;
}

// ---------------------------------------------------------------------------
// New line
// ---------------------------------------------------------------------------

/**
 * D-PRC-8 — the colour dimension: the attribute with the `color` role; when none has it, the attributes of the
 * `color` kind (a company whose colour attribute kept the `other` role). The server applies the same rule.
 */
export function colourAttributeIds(model: CatalogModel): number[] {
  const attributes = model.attributes ?? [];
  const byRole = attributes.filter((attribute) => attribute.role === "color");
  return (byRole.length ? byRole : attributes.filter((attribute) => attribute.kind === "color"))
    .map((attribute) => attribute.id);
}

export function colourOptionOf(variant: Variant, colourIds: number[]): number | undefined {
  for (const id of colourIds) {
    const optionId = variant.options?.[String(id)];
    if (optionId != null) return optionId;
  }
  return undefined;
}

/** The pictures of `variant`'s finish: its colour (the colour dimension, D-PRC-8) on this model. */
export function finishGallery(model: CatalogModel, variant: Variant): VariantImage[] {
  const optionId = colourOptionOf(variant, colourAttributeIds(model));
  return optionId == null ? [] : model.finish_images?.[String(optionId)] ?? [];
}

/**
 * CATALOG-REFERENCE-01 · PR C (D-C-1) — what the chosen variant shows: its own pictures (its gallery, or its own
 * address from before galleries) → else its finish's (model + colour) → else nothing, which the page draws as the
 * neutral «Imagen pendiente». NEVER another colour's photo and NEVER the model's cover (`model.image_url` is one
 * colour's photo; it stays for lists) — except on a model none of whose variants has an option of a `color` role or
 * `color` kind attribute (D-PRC-8), where the cover is no other colour's photo. The server sends this already
 * resolved (`variant.gallery`); the same rule applies here when an older server does not.
 */
export function variantGallery(model: CatalogModel, variant: Variant | null): VariantImage[] {
  if (!variant) return [];
  if (Array.isArray(variant.gallery)) return variant.gallery;
  if (variant.images?.length) return variant.images;
  if (variant.image_url) return [{ url: variant.image_url, alt_text: "", is_primary: true, width: 0, height: 0 }];
  if (colourOptionOf(variant, colourAttributeIds(model)) != null) return finishGallery(model, variant);
  // D-PRC-8 (re-review of #372): the cover only for a model none of whose variants has an option of ANY attribute
  // with the `color` role or the `color` kind — wider than the colour dimension, as on the server.
  const anyColour = (model.attributes ?? [])
    .filter((attribute) => attribute.role === "color" || attribute.kind === "color")
    .map((attribute) => attribute.id);
  const colourless = !(model.variants ?? []).some((other) => colourOptionOf(other, anyColour) != null);
  // COVER-LICENCE-GATE: a demo cover stays labelled as one («Imagen referencial»); R25: a credited one keeps its credit.
  return colourless && model.image_url
    ? [{ url: model.image_url, alt_text: "", is_primary: true, width: 0, height: 0, is_demo: model.image_is_demo,
      credit: model.image_credit ?? null }]
    : [];
}

export type NewLineConfigurator = {
  attributes: ModelAttribute[];
  variants: Variant[];
  selection: Selection;
  /** The chosen combination; `null` when it matches no variant. */
  variant: Variant | null;
  gallery: VariantImage[];
  /** PR C: a variant is chosen and neither it nor its finish has a picture: the page shows «Imagen pendiente». */
  imagePending: boolean;
  /**
   * PR D (review of #373) — which finish the pictures belong to: the chosen variant's colour option (D-PRC-8), or
   * `"none"` when it has none (a colourless model: its pictures are not another colour's). The photo box cross-fades only while this stays the same (another thumbnail);
   * a new finish drops the previous colour's photo at once (D-C-1).
   */
  finishKey: string | null;
  imageIndex: number;
  /** The picture on show, or `null` when there is none. */
  shown: VariantImage | null;
  showImage: (index: number) => void;
  choose: (attributeIndex: number, optionId: number) => void;
  /** Re-review of #373: the buyer's remembered choices, which `choose` uses; a chip predicts its press with them. */
  preferred: Selection;
  /**
   * PR D — what the configurator moved by itself after the last choice, said in words («Capacidad cambió a 512 GB:
   * 128 GB no está disponible en Rojo.»); `null` when nothing moved.
   */
  adjusted: string | null;
  /** Adds one device of the chosen variant; `onOrder` asks the supplier for it. */
  add: (onOrder: boolean) => Promise<void>;
  busy: boolean;
  status: ConfiguratorStatus;
  /** DC3: the shelf ran out while the buyer looked, and this offer covers it. */
  offer: OnOrder | null;
  /** Something can be bought: own stock, or (DC3, D-D-2) a purchasable supplier offer. */
  available: boolean;
  /** DC3: no own device, but an offer covers it. */
  onOrder: OnOrder | null;
  /** An own device is there, and the company lets the buyer ask the supplier anyway. */
  overStock: OnOrder | null;
};

/**
 * `opts.initialVariant` (V4-VARIANT-URL, only V4): the slug of the NEW variant to start from, as the page's
 * `?variante=` named it. Read once, on the first render (so on the server too); a slug that names no variant of this
 * model leaves the usual first choice. Without it (V3) nothing changes.
 */
export function useNewLineConfigurator(
  model: CatalogModel, onReload: () => void, opts: { order?: AttributeOrder; initialVariant?: string } = {},
): NewLineConfigurator {
  const order = opts.order ?? "sort_order";
  const attributes = useMemo(() => orderedAttributes(model.attributes ?? [], order), [model.attributes, order]);
  const variants = useMemo(() => model.variants ?? [], [model.variants]);
  const [state, setState] = useState<{ source: Variant[]; selection: Selection }>(() => ({
    source: variants,
    selection: selectionForVariant(variants, attributes, opts.initialVariant) ?? initialSelection(variants, attributes),
  }));
  let selection = state.selection;
  if (state.source !== variants) {
    // Fresh data (after a reload) may have sold the current choice out: it stays chosen and says so.
    // Only a choice that no longer exists starts again from the first available one.
    const still = matchVariant(variants, attributes, state.selection);
    selection = still ? state.selection : initialSelection(variants, attributes);
    setState({ source: variants, selection });
  }
  // null = the variant's primary picture (CATALOG-VARIANT-IMAGES): its gallery may list another one first.
  const [chosenImage, setChosenImage] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<ConfiguratorStatus>(null);
  const [offer, setOffer] = useState<OnOrder | null>(null);
  const [adjusted, setAdjusted] = useState<string | null>(null);
  // Review of #373: what the buyer chose for each attribute (the first choice counts), so browsing colours brings the
  // capacity they had back as soon as it exists again.
  const [preferred, setPreferred] = useState<Selection>(() => state.selection);

  const variant = matchVariant(variants, attributes, selection);
  const gallery = variantGallery(model, variant);
  const imagePending = variant !== null && gallery.length === 0;
  const colourOption = variant ? colourOptionOf(variant, colourAttributeIds(model)) : undefined;
  // No colour option: one constant key, so a capacity change on a colourless model keeps its (same) cover on screen.
  const finishKey = variant ? (colourOption != null ? `colour:${colourOption}` : "none") : null;
  const imageIndex = chosenImage ?? Math.max(0, gallery.findIndex((image) => image.is_primary));
  const shown = gallery[imageIndex] ?? gallery[0] ?? null;

  /**
   * CATALOG-REFERENCE-01 · PR D — any option a variant has can be chosen (`chooseOption`); what moved by itself to
   * keep the combination real is said («Capacidad cambió a 512 GB: 128 GB no está disponible en Rojo.»).
   */
  function choose(index: number, optionId: number) {
    const key = String(attributes[index].id);
    const wanted = { ...preferred, [key]: optionId };
    const { selection: next, changed } = chooseOption(variants, attributes, selection, index, optionId, { preferred: wanted });
    setState((current) => ({ ...current, selection: next }));
    setPreferred(wanted);
    const label = (attribute: ModelAttribute | undefined, id: number) =>
      attribute?.options.find((option) => option.id === id)?.label ?? "";
    const chosenLabel = label(attributes[index], optionId);
    setAdjusted(changed.length ? changed.map((change) => {
      const attribute = attributes.find((candidate) => candidate.id === change.attributeId);
      // A label that already ends in a full stop («EE. UU.») does not get a second one.
      const sentence = (text: string) => (text.endsWith(".") ? text : `${text}.`);
      return change.reason === "restored"
        ? sentence(`${attribute?.name ?? ""} vuelve a ${label(attribute, change.to)}`)
        : sentence(`${attribute?.name ?? ""} cambió a ${label(attribute, change.to)}: ${label(attribute, change.from)} no está disponible en ${chosenLabel}`);
    }).join(" ") : null);
    setChosenImage(null);
    setStatus(null);
    setOffer(null);
  }

  async function add(onOrder: boolean) {
    if (!variant) return;
    setBusy(true);
    setStatus(null);
    setOffer(null);
    try {
      // DC3: «bajo pedido» holds no device; the line waits for the supplier.
      await addDeviceToCart(variant.product_id, undefined, { onOrder });
      const price = onOrder ? (variant.on_order?.price ?? offer?.price ?? variant.price) : variant.price;
      setStatus({ kind: "success", message: onOrder ? "Agregado al carrito bajo pedido." : "Agregado al carrito." });
      emitCartChange();
      track({
        name: "ADD_TO_CART", item: toItem({ id: variant.product_id, name: variant.name, price }, 1),
        currency: DEFAULT_CURRENCY, value: Number(price),
      });
    } catch (error) {
      if (error instanceof CartError && error.code === "on_order_available" && error.onOrder) {
        // The last device went while the buyer looked; an offer still covers it. Their call.
        setOffer(error.onOrder);
        return;
      }
      setStatus({ kind: "error", message: cartErrorMessage(error) });
      if (refusalChangedStock(error)) onReload();
    } finally {
      setBusy(false);
    }
  }

  const onOrder = variant && isOnOrderVariant(variant) ? variant.on_order ?? null : null;
  // D-D-2: a supplier's availability is buyable only through a purchasable offer, never as stock.
  const available = variant ? (variant.availability === "supplier" ? onOrder !== null : Boolean(variant.available)) : false;
  const overStock = variant && !onOrder && variant.availability === "own_stock" ? overStockOffer(variant.on_order) : null;

  return {
    attributes, variants, selection, variant, gallery, imagePending, finishKey, imageIndex, shown,
    showImage: setChosenImage, choose, preferred, adjusted, add, busy, status, offer, available, onOrder, overStock,
  };
}

// ---------------------------------------------------------------------------
// The variant in the address (V4-VARIANT-URL, only V4)
// ---------------------------------------------------------------------------

/** The query parameter that names the chosen NEW variant: `/v4/modelo/<slug>?variante=<variant slug>`. */
export const VARIANT_PARAM = "variante";

/**
 * `location`'s path, query and anchor with `?variante=` set to `slug` — or removed, for `null` — in its place;
 * every other parameter (UTM tags…) stays.
 */
export function addressWithVariant(
  location: Pick<Location, "pathname" | "search" | "hash">, slug: string | null,
): string {
  const params = new URLSearchParams(location.search);
  if (slug) params.set(VARIANT_PARAM, slug);
  else params.delete(VARIANT_PARAM);
  const query = params.toString();
  return `${location.pathname}${query ? `?${query}` : ""}${location.hash}`;
}

/**
 * Keeps `?variante=` on the chosen variant, so the address can be shared as it is. Only on a CHANGE (the buyer's,
 * or fresh data that moved the choice): arriving writes nothing. `slug` is always a variant's own slug from the
 * payload.
 *
 * `window.history.replaceState`, not `router.replace`: no new history entry, no scroll, and NO navigation — the page
 * is dynamic, so `router.replace` would ask the server for it again (a model read and a config read) on every chip.
 * Next 16 patches `replaceState`: it keeps its own history state and updates `useSearchParams` / `usePathname`
 * without a request.
 */
export function useVariantInUrl(slug: string | null) {
  const written = useRef(slug);
  useEffect(() => {
    if (written.current === slug) return;
    written.current = slug;
    const { pathname, search, hash } = window.location;
    const next = addressWithVariant({ pathname, search, hash }, slug);
    if (next !== `${pathname}${search}${hash}`) window.history.replaceState(null, "", next);
  }, [slug]);
}

// ---------------------------------------------------------------------------
// Used line
// ---------------------------------------------------------------------------

export type UsedLineFilter = { name: string; values: string[] };

export type UsedLineConfigurator = {
  attributes: ModelAttribute[];
  /** Attribute names in the model's order, so every device's options read the same. */
  order: string[];
  units: UsedUnit[];
  /** One filter per attribute, offering only the values some device actually has. */
  filterable: UsedLineFilter[];
  filters: Record<string, string>;
  setFilter: (name: string, value: string) => void;
  visible: UsedUnit[];
  busyUnit: string | null;
  status: ConfiguratorStatus;
  /** The device `status` is about: a page that shows one device at a time says it only next to that one. */
  statusUnit: UsedUnit | null;
  buy: (unit: UsedUnit) => Promise<void>;
};

export function useUsedLineConfigurator(
  model: CatalogModel, onReload: () => void, opts: { order?: AttributeOrder } = {},
): UsedLineConfigurator {
  const attributeOrder = opts.order ?? "sort_order";
  const attributes = useMemo(
    () => orderedAttributes(model.attributes ?? [], attributeOrder), [model.attributes, attributeOrder],
  );
  const order = attributes.map((a) => a.name);
  const units = model.used_units ?? [];
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [busyUnit, setBusyUnit] = useState<string | null>(null);
  const [said, setSaid] = useState<{ status: ConfiguratorStatus; unit: UsedUnit | null }>({ status: null, unit: null });

  const filterable = attributes
    .map((attribute) => {
      const present = new Set(units.map((unit) => unit.options?.[attribute.name]).filter(Boolean) as string[]);
      const values = [
        ...attribute.options.map((o) => o.label).filter((label) => present.has(label)),
        ...[...present].filter((label) => !attribute.options.some((o) => o.label === label)),
      ];
      return { name: attribute.name, values };
    })
    .filter((f) => f.values.length > 1);

  const visible = units.filter((unit) =>
    Object.entries(filters).every(([name, value]) => !value || unit.options?.[name] === value),
  );

  function setFilter(name: string, value: string) {
    setFilters((current) => ({ ...current, [name]: value }));
  }

  async function buy(unit: UsedUnit) {
    setBusyUnit(unit.id);
    setSaid({ status: null, unit: null });
    try {
      await addDeviceToCart(unit.product_id, unit.id);
      setSaid({ status: { kind: "success", message: "Equipo agregado al carrito. Lo reservamos para ti por un tiempo." }, unit });
      emitCartChange();
      track({
        name: "ADD_TO_CART", item: toItem({ id: unit.product_id, name: model.name, price: unit.price }, 1),
        currency: DEFAULT_CURRENCY, value: Number(unit.price),
      });
    } catch (error) {
      setSaid({ status: { kind: "error", message: cartErrorMessage(error) }, unit });
      if (refusalChangedStock(error)) onReload();
    } finally {
      setBusyUnit(null);
    }
  }

  return {
    attributes, order, units, filterable, filters, setFilter, visible, busyUnit,
    status: said.status, statusUnit: said.unit, buy,
  };
}

// ---------------------------------------------------------------------------
// Accessories (P2 · F3)
// ---------------------------------------------------------------------------

/** The accessory's picture: its primary one, else its first, else its `image_url`; `null` for none. */
export function accessoryPicture(accessory: ModelAccessory): { url: string; alt_text: string } | null {
  const images = accessory.images ?? [];
  const image = images.find((candidate) => candidate.is_primary) ?? images[0];
  if (image?.url) return { url: image.url, alt_text: image.alt_text };
  return accessory.image_url ? { url: accessory.image_url, alt_text: "" } : null;
}

export type AccessoryCart = {
  /** DC3: no own stock, but an offer covers it — sold «bajo pedido», at the offer's price. */
  onOrder: OnOrder | null;
  /** Own stock is there, and the company lets the buyer ask the supplier anyway (`over_stock`). */
  overStock: OnOrder | null;
  /** Something can be added: own stock, or an offer. `none` (sold out) adds nothing. */
  purchasable: boolean;
  /** The price the buyer pays: the offer's when it is on order. */
  price: string;
  /** Adds ONE of it; `onOrder` asks the supplier. */
  add: (onOrder: boolean) => Promise<void>;
  busy: boolean;
  status: ConfiguratorStatus;
  /** DC3: the shelf ran out while the buyer looked, and this offer covers it. */
  offer: OnOrder | null;
};

/**
 * One accessory into the cart, by the same path as the product page
 * (`ProductDetail`: `addProductToCart`, quantity 1). A refusal is said in the
 * server's words; an offer that would cover a shelf that ran out is shown,
 * never taken alone. A refusal that says the stock changed (`unit_taken`, as
 * for a device) calls `onReload`, so the card stops saying «En stock».
 */
export function useAccessoryCart(accessory: ModelAccessory, onReload?: () => void): AccessoryCart {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<ConfiguratorStatus>(null);
  const [offer, setOffer] = useState<OnOrder | null>(null);
  const onOrder = isOnOrderVariant(accessory) ? accessory.on_order ?? null : null;
  const purchasable = accessory.availability === "own_stock" || onOrder !== null;
  const overStock = accessory.availability === "own_stock" ? overStockOffer(accessory.on_order) : null;

  async function add(asOnOrder: boolean) {
    if (!purchasable && !asOnOrder) return;
    setBusy(true);
    setStatus(null);
    setOffer(null);
    try {
      await addProductToCart(accessory.id, 1, { onOrder: asOnOrder });
      const price = asOnOrder ? (onOrder?.price ?? offer?.price ?? overStock?.price ?? accessory.price) : accessory.price;
      setStatus({ kind: "success", message: asOnOrder ? "Agregado al carrito bajo pedido." : "Agregado al carrito." });
      emitCartChange();
      track({
        name: "ADD_TO_CART", item: toItem({ id: accessory.id, name: accessory.name, price }, 1),
        currency: DEFAULT_CURRENCY, value: Number(price),
      });
    } catch (error) {
      if (error instanceof CartError && error.code === "on_order_available" && error.onOrder) {
        setOffer(error.onOrder);
        return;
      }
      setStatus({ kind: "error", message: cartErrorMessage(error) });
      if (refusalChangedStock(error)) onReload?.();
    } finally {
      setBusy(false);
    }
  }

  return {
    onOrder, overStock, purchasable, price: onOrder ? onOrder.price : accessory.price, add, busy, status, offer,
  };
}
