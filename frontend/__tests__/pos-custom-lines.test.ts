import {
  CUSTOM_DESCRIPTION_MAX,
  customLineProblem,
  customLinesPayload,
  customLineTotal,
  customUnitLabel,
  emptyCustomLine,
  holdsDelivery,
  saveForLaterHref,
  type CustomLineDraft,
} from "../app/admin/lib/pos-custom-lines";
import { draftFromPos } from "../app/lib/registration";

const draft = (over: Partial<CustomLineDraft> = {}): CustomLineDraft => ({
  ...emptyCustomLine("good"),
  description: "Adaptador especial",
  quantity: "2",
  unitPrice: "59.90",
  ...over,
});

describe("POS-CUSTOM-01 · líneas personalizadas de la caja", () => {
  it("una línea completa no tiene problemas y viaja con su forma de servidor", () => {
    expect(customLineProblem(draft())).toBeNull();
    expect(customLinesPayload([draft({ note: "  recoge viernes ", reference: "OC-1" })])).toEqual([
      {
        kind: "good", category: "accessory", description: "Adaptador especial", quantity: 2, unit_price: "59.90",
        availability: "to_deliver", tax_treatment: "taxed", note: "recoge viernes", reference: "OC-1",
      },
    ]);
  });

  it("un servicio no lleva entrega y declara su unidad de servicio", () => {
    const service = draft({ ...emptyCustomLine("service"), description: "Configuración", quantity: "1", unitPrice: "80" });
    expect(customLineProblem(service)).toBeNull();
    expect(customLinesPayload([service])[0]).not.toHaveProperty("availability");
    expect(customUnitLabel("service")).toMatch(/ZZ/);
    expect(customUnitLabel("good")).toMatch(/NIU/);
  });

  it("explica la descripción que falta o sobra", () => {
    expect(customLineProblem(draft({ description: " ab " }))).toMatch(/descripción/i);
    expect(customLineProblem(draft({ description: "x".repeat(CUSTOM_DESCRIPTION_MAX + 1) }))).toMatch(/250/);
  });

  it("rechaza cantidades que no son enteras y positivas", () => {
    for (const quantity of ["0", "-1", "1.5", "dos", ""]) {
      expect(customLineProblem(draft({ quantity }))).toMatch(/cantidad/i);
    }
  });

  it("rechaza precios sin valor, con más de dos decimales o desmedidos", () => {
    for (const unitPrice of ["0", "0.00", "-3", "10.001", "abc", "", "1000000"]) {
      expect(customLineProblem(draft({ unitPrice }))).toMatch(/precio/i);
    }
  });

  it("suma el total de la línea al céntimo", () => {
    expect(customLineTotal(draft({ quantity: "3", unitPrice: "33.33" }))).toBeCloseTo(99.99, 2);
    expect(customLineTotal(draft({ unitPrice: "abc" }))).toBe(0);
  });

  it("un producto físico deja la entrega pendiente; un servicio no", () => {
    expect(holdsDelivery([draft()])).toBe(true);
    expect(holdsDelivery([draft({ ...emptyCustomLine("service"), description: "Servicio", unitPrice: "1" })])).toBe(false);
  });

  it("POS-QUICK-ITEM-01: cada tipo decide su clase de línea", () => {
    for (const category of ["accessory", "device", "spare_part", "other"] as const) {
      expect(emptyCustomLine("good", category).kind).toBe("good");
    }
    const service = emptyCustomLine("good", "service", "Instalación de mica");
    expect(service.kind).toBe("service");
    expect(service.description).toBe("Instalación de mica");
    expect(customLinesPayload([{ ...service, unitPrice: "10" }])[0]).toMatchObject({ kind: "service", category: "service" });
  });

  it("un equipo no registrado pide el motivo", () => {
    const device = draft({ ...emptyCustomLine("good", "device"), description: "Tablet usada", unitPrice: "300" });
    expect(customLineProblem(device)).toMatch(/motivo/i);
    expect(customLineProblem({ ...device, note: "Equipo en consignación de un cliente" })).toBeNull();
  });

  it("«Guardar para futuras ventas» abre el alta rápida sin publicar; un servicio no", () => {
    const href = saveForLaterHref(draft({ description: " Cargador  20 W ", unitPrice: "35.40" }));
    expect(href).toBe("/admin/products/register?from=pos&name=Cargador+20+W&price=35.40&type=accessory");
    expect(saveForLaterHref(draft({ ...emptyCustomLine("good", "device"), description: "Tablet" }))).not.toMatch(/type=/);
    expect(saveForLaterHref(draft({ ...emptyCustomLine("service"), description: "Mano de obra" }))).toBeNull();
    expect(draftFromPos("?from=pos&name=Cargador+20+W&price=35.40&type=accessory")).toEqual({
      name: "Cargador 20 W", price: "35.40", show_online: false, kind: "accessory",
    });
    expect(draftFromPos("?from=pos&name=X&price=abc")).toEqual({ name: "X", price: "", show_online: false });
    expect(draftFromPos("?from=receive")).toBeNull();
  });
});
