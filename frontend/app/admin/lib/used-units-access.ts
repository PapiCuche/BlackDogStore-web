/**
 * INV-RECEIVE-PRICE-03 — «Equipos seminuevos»: three authorities, apart. One never implies another, and the server
 * checks each again on every change:
 *
 *   · `inventory.adjust`  the device's data and photos (battery, cosmetic grade, details for the buyer);
 *   · `products.manage`   its SALE PRICE — the catalogue's decision. The price lives on the device's ficha, whose
 *                         route needs `inventory.adjust` too, so the price is editable only with both;
 *   · `costs.view`        its acquisition cost, shown apart and never edited on that screen.
 */
import type { InternalAccess } from "./internal-access";

export function usedUnitsAccess(access: Pick<InternalAccess, "can">) {
  const canEdit = access.can("inventory.adjust", ["inventory", "admin", "superadmin"]);
  // Only to word the refusal right: managing products without the stockroom's permission is not «not a pricer».
  const canManageProducts = access.can("products.manage", ["admin", "superadmin"]);
  return {
    canEdit,
    canManagePrice: canEdit && canManageProducts,
    canManageProducts,
    canSeeCost: access.can("costs.view", ["admin", "superadmin"]),
    // USED-READY-01: approving a device's inspection is its own authority (not `inventory.adjust`).
    canInspect: access.can("inventory.units.inspect", ["admin", "superadmin"]),
  };
}

/** The filters a link may preselect (`?product=<id>&precio=sin|con`). Anything else in the address is ignored. */
export function usedUnitsLinkFilters(search: string): { product: string; priced: "" | "yes" | "no" } {
  const params = new URLSearchParams(search);
  const product = (params.get("product") ?? "").trim();
  const precio = (params.get("precio") ?? "").trim();
  return {
    product: /^\d{1,10}$/.test(product) ? product : "",
    priced: precio === "sin" ? "no" : precio === "con" ? "yes" : "",
  };
}

/** UNIT-HOLD-01 — the device whose ficha a link opens (`?unit=<id>`, from «Retenciones de fotos de equipos»). */
export function usedUnitLinkUnit(search: string): string {
  const unit = (new URLSearchParams(search).get("unit") ?? "").trim();
  return /^\d{1,10}$/.test(unit) ? unit : "";
}

/** The link to the devices of one article, optionally only those without a price. */
export const usedUnitsHref = (productId: number, onlyUnpriced = false) =>
  `/admin/inventory/used?product=${productId}${onlyUnpriced ? "&precio=sin" : ""}`;
