/**
 * POS-CUSTOM-01 — lo que la caja vende y el catálogo no tiene (docs/adr-pos-custom-lines.md).
 *
 * Una línea personalizada la escribe quien cobra: producto físico o servicio, descripción, cantidad entera y
 * precio unitario CON IGV. Aquí sólo se comprueba que esté bien escrita antes de preguntar al servidor, que es
 * quien decide (permiso, que no sea un producto del catálogo, el total). Nunca descuenta ni crea stock.
 */

import type { PosCustomLineInput } from "./internal-api";

export type CustomLineKind = "good" | "service";
export type CustomAvailability = "to_deliver" | "on_order";

/** Lo que el formulario tiene mientras se escribe: todo texto, como los campos. */
export type CustomLineDraft = {
  /** Sólo para la lista de la pantalla; no viaja. */
  key: string;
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

export function emptyCustomLine(kind: CustomLineKind = "good"): CustomLineDraft {
  counter += 1;
  return {
    key: `custom-${counter}`, kind, description: "", quantity: "1", unitPrice: "",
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
