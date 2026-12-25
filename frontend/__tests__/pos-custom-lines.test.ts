import {
  CUSTOM_DESCRIPTION_MAX,
  customLineProblem,
  customLinesPayload,
  customLineTotal,
  customUnitLabel,
  emptyCustomLine,
  holdsDelivery,
  stashForLater,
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

  it("«Guardar para futuras ventas»: la descripción no viaja en la URL, se lee una vez y caduca", () => {
    const mem = new Map<string, string>();
    const store = { get: (k: string) => mem.get(k) ?? null, set: (k: string, v: string) => { mem.set(k, v); },
      remove: (k: string) => { mem.delete(k); } };
    const line = draft({ description: " Cargador  20 W 356938035643809 ", unitPrice: "35.40" });
    const href = stashForLater(line, store, "tok1", 1000) as string;
    expect(href).toBe("/admin/products/register?from=pos&prefill=tok1");
    expect(href).not.toMatch(/Cargador|3569/);
    expect(draftFromPos(href.split("?")[1], store, 2000)).toEqual({
      name: "Cargador 20 W 356938035643809", price: "35.40", show_online: false, kind: "accessory",
    });
    expect(draftFromPos(href.split("?")[1], store, 3000)).toBeNull();           // one use
    stashForLater(line, store, "tok2", 1000);
    expect(draftFromPos("from=pos&prefill=tok2", store, 1000 + 11 * 60 * 1000)).toBeNull();   // stale
    expect(mem.size).toBe(0);
    const device = draft({ ...emptyCustomLine("good", "device"), description: "Tablet", unitPrice: "1" });
    stashForLater(device, store, "tok3", 1000);
    expect(draftFromPos("from=pos&prefill=tok3", store, 1000)).toEqual({ name: "Tablet", price: "1", show_online: false });
    expect(stashForLater(draft({ ...emptyCustomLine("service"), description: "Mano de obra" }), store, "t4")).toBeNull();
    expect(draftFromPos("from=receive&prefill=tok1", store)).toBeNull();
    expect(draftFromPos("from=pos", store)).toBeNull();
  });
});
