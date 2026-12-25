/**
 * POS-CUSTOM-01 — lo que la caja vende y el catálogo no tiene (docs/adr-pos-custom-lines.md).
 *
 * Una línea personalizada la escribe quien cobra: producto físico o servicio, descripción, cantidad entera y
 * precio unitario CON IGV. Aquí sólo se comprueba que esté bien escrita antes de preguntar al servidor, que es
 * quien decide (permiso, que no sea un producto del catálogo, el total). Nunca descuenta ni crea stock.
 */

import type { PosCustomLineInput } from "./internal-api";
import type { PosPrefillStore } from "../../lib/pos-prefill";

export type CustomLineKind = "good" | "service";
/** POS-QUICK-ITEM-01: el tipo de artículo. Decide el tipo de línea: un servicio es servicio; lo demás, producto. */
export type QuickCategory = "accessory" | "device" | "spare_part" | "service" | "other";

export const QUICK_CATEGORIES: { value: QuickCategory; label: string; kind: CustomLineKind }[] = [
  { value: "accessory", label: "Accesorio", kind: "good" },
  { value: "device", label: "Equipo", kind: "good" },
  { value: "spare_part", label: "Repuesto", kind: "good" },
  { value: "service", label: "Servicio", kind: "service" },
  { value: "other", label: "Otro", kind: "good" },
];

/** Un equipo que no está en el inventario dice por qué (el servidor exige lo mismo). */
export const DEVICE_REASON_MIN = 10;

export function kindOf(category: QuickCategory): CustomLineKind {
  return category === "service" ? "service" : "good";
}

export function categoryLabel(category: QuickCategory): string {
  return QUICK_CATEGORIES.find((option) => option.value === category)?.label ?? "Artículo";
}
export type CustomAvailability = "to_deliver" | "on_order";

/** Lo que el formulario tiene mientras se escribe: todo texto, como los campos. */
export type CustomLineDraft = {
  /** Sólo para la lista de la pantalla; no viaja. */
  key: string;
  /** POS-QUICK-ITEM-01: el tipo que eligió quien cobra; `kind` se deriva de él. */
  category: QuickCategory;
  kind: CustomLineKind;
  description: string;
  quantity: string;
  unitPrice: string;
  availability: CustomAvailability;
  note: string;
  reference: string;
};

/** Los mismos límites que el servidor. */
export const CUSTOM_DESCRIPTION_MIN = 3;
export const CUSTOM_DESCRIPTION_MAX = 250;
export const CUSTOM_NOTE_MAX = 300;
export const CUSTOM_REFERENCE_MAX = 100;
export const CUSTOM_LINES_MAX = 20;
export const CUSTOM_QUANTITY_MAX = 1000;
const PRICE_MAX = 999999.99;

let counter = 0;

export function emptyCustomLine(kind: CustomLineKind = "good", category?: QuickCategory, description = ""): CustomLineDraft {
  counter += 1;
  const chosen: QuickCategory = category ?? (kind === "service" ? "service" : "accessory");
  return {
    key: `custom-${counter}`, category: chosen, kind: kindOf(chosen), description, quantity: "1", unitPrice: "",
    availability: "to_deliver", note: "", reference: "",
  };
}

const squash = (text: string) => text.split(/\s+/).filter(Boolean).join(" ");

export function customUnitLabel(kind: CustomLineKind): string {
  return kind === "service" ? "Servicio (ZZ)" : "Unidad (NIU)";
}

export function customKindLabel(kind: CustomLineKind): string {
  return kind === "service" ? "Servicio personalizado" : "Producto personalizado";
}

/**
 * POS-QUICK-ITEM-01 · B — «Guardar para futuras ventas»: abre el alta rápida que ya existe («Registrar artículo»)
 * con el nombre y el precio escritos, sin publicarlo en la tienda. Un servicio no es un artículo del catálogo.
 *
 * La descripción NO viaja en la URL (historial, registros del servidor: puede traer un IMEI o un dato del cliente):
 * se deja en el almacenamiento local de ESTE navegador bajo una clave de un solo uso que caduca, y la URL sólo lleva
 * esa clave. `null` cuando no corresponde o el navegador no permite guardar.
 */
export function stashForLater(line: CustomLineDraft, store: PosPrefillStore, token: string, now = Date.now()): string | null {
  if (line.kind === "service") return null;
  try {
    store.set(token, JSON.stringify({
      name: squash(line.description), price: line.unitPrice.trim(),
      ...(line.category !== "device" ? { type: "accessory" } : {}), at: now,
    }));
  } catch {
    return null;
  }
  return `/admin/products/register?from=pos&prefill=${encodeURIComponent(token)}`;
}

export function customAvailabilityLabel(availability: CustomAvailability): string {
  return availability === "on_order" ? "Bajo pedido" : "En tienda · entrega por registrar";
}

/** Qué le falta a la línea para poder cobrarla, o `null`. Las palabras son para quien cobra. */
export function customLineProblem(line: CustomLineDraft): string | null {
  const description = squash(line.description);
  if (description.length < CUSTOM_DESCRIPTION_MIN) {
    return `Escribe una descripción de al menos ${CUSTOM_DESCRIPTION_MIN} caracteres.`;
  }
  if (description.length > CUSTOM_DESCRIPTION_MAX) {
    return `La descripción admite ${CUSTOM_DESCRIPTION_MAX} caracteres.`;
  }
  if (!/^\d+$/.test(line.quantity.trim()) || Number(line.quantity) < 1) {
    return "La cantidad es un número entero mayor que cero.";
  }
  if (Number(line.quantity) > CUSTOM_QUANTITY_MAX) return `Cantidad máxima por línea: ${CUSTOM_QUANTITY_MAX}.`;
  const price = line.unitPrice.trim();
  if (!/^\d+(\.\d{1,2})?$/.test(price) || Number(price) <= 0) {
    return "Indica el precio unitario con IGV, mayor que cero y con dos decimales como máximo.";
  }
  if (Number(price) > PRICE_MAX) return "El precio unitario es demasiado alto.";
  if (squash(line.note).length > CUSTOM_NOTE_MAX) return `La observación admite ${CUSTOM_NOTE_MAX} caracteres.`;
  if (line.category === "device" && squash(line.note).length < DEVICE_REASON_MIN) {
    return "Un equipo que no está en el inventario lleva el motivo en la observación (por ejemplo, equipo en consignación).";
  }
  if (squash(line.reference).length > CUSTOM_REFERENCE_MAX) {
    return `La referencia admite ${CUSTOM_REFERENCE_MAX} caracteres.`;
  }
  return null;
}

/** El total de la línea para mostrarlo mientras el servidor calcula; el que se cobra es el suyo. */
export function customLineTotal(line: CustomLineDraft): number {
  const price = Number(line.unitPrice);
  const quantity = Number(line.quantity);
  if (!Number.isFinite(price) || !Number.isFinite(quantity)) return 0;
  return Math.round(price * quantity * 100) / 100;
}

/** Un producto físico escrito a mano no se da por entregado al cobrar. */
export function holdsDelivery(lines: CustomLineDraft[]): boolean {
  return lines.some((line) => line.kind === "good");
}

export function customLinesPayload(lines: CustomLineDraft[]): PosCustomLineInput[] {
  return lines.map((line) => {
    const note = squash(line.note);
    const reference = squash(line.reference);
    return {
      kind: line.kind,
      category: line.category,
      description: squash(line.description),
      quantity: Number(line.quantity),
      unit_price: line.unitPrice.trim(),
      ...(line.kind === "good" ? { availability: line.availability } : {}),
      tax_treatment: "taxed" as const,
      ...(note ? { note } : {}),
      ...(reference ? { reference } : {}),
    };
  });
}
