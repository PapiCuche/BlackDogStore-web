/**
 * INV-TEXT-REVIEW-01 · estados de revisión de la lista pegada (Conflicto, Incompleto, Por confirmar, Reconocido, Listo
 * para registrar), su avance, el «Usar para N equipos» de costo / precio / color y la vista previa del Kardex.
 *
 * Mensajes de WhatsApp anonimizados: ni IMEI ni series reales. Los IMEI son números de prueba «35…» con su dígito de
 * control calculado aquí.
 */
import { luhnCheckDigit, previewSupplierText } from "@/app/admin/lib/inventory-text-preview";
import type { MatchResult } from "@/app/admin/lib/inventory-text-match";
import { blankUnit, newLine, type DraftLine, type ReceiptProduct } from "@/app/admin/lib/inventory-receipts";
import {
  applyMatches, applyShared, commitRows, confirmDoubt, editRow, evaluateRows, rowSignature, stageRows, type StagedRow,
} from "@/app/admin/lib/receive-list";
import {
  cents, kardexPreview, needsAttention, REVIEW_LABEL, reviewProgress, reviewRow, type ReviewState,
} from "@/app/admin/lib/receive-review";

const fakeImei = (n: number) => { const body = `35${String(n).padStart(12, "0")}`; return body + luhnCheckDigit(body); };

const product = (id: number, name: string, extra: Partial<ReceiptProduct> = {}): ReceiptProduct => ({
  id, name, is_serialized: true, requires_imei: true, condition_line: "used", ...extra,
});
const option = (p: ReceiptProduct) => ({
  product_id: p.id, name: p.name, condition_line: p.condition_line ?? "used", options: [], is_serialized: p.is_serialized,
  requires_imei: p.requires_imei, is_active: p.is_active ?? true,
});
const exact = (p: ReceiptProduct): MatchResult => ({ status: "exact", reason: "", options: [option(p)] });
const suggested = (p: ReceiptProduct): MatchResult => ({ status: "ambiguous", reason: "Coincide en parte.", options: [option(p)] });
const several = (...ps: ReceiptProduct[]): MatchResult => ({ status: "ambiguous", reason: "Varias coinciden.", options: ps.map(option) });
const none: MatchResult = { status: "none", reason: "No existe esa variante del modelo.", options: [] };

const I13 = product(13, "iPhone 13 128 GB Azul Seminuevo");
const I13N = product(14, "iPhone 13 128 GB Negro Seminuevo");
const I15 = product(15, "iPhone 15 128 GB Negro", { condition_line: "new" });

function stage(text: string, line: "new" | "used" | "accessory" = "used", options = { costs: true, prices: true }) {
  return stageRows(previewSupplierText(text, { line, origin: "own" }), options);
}

/** Every row's review, with the catalogue answering `answers` per signature (all exact on I13 unless said). */
function reviews(rows: StagedRow[], answer: (row: StagedRow) => MatchResult | undefined, lines: DraftLine[] = []) {
  const answers: Record<string, MatchResult> = {};
  for (const row of rows) { const a = answer(row); if (a) answers[rowSignature(row)] = a; }
  const linked = applyMatches(rows, answers);
  return evaluateRows({ rows: linked, lines, costs: true, prices: true })
    .map((item) => ({ item, review: reviewRow(item, answers[rowSignature(item.row)]) }));
}
const states = (list: { review: { state: ReviewState } }[]) => list.map((x) => x.review.state);

// ── WhatsApp messages (anonymised) ────────────────────────────────────────

const USED_OK = [
  "Buenas, te paso los equipos de hoy 👇",
  "iPhone 13 128GB azul",
  "Bateria 91%",
  "NS: FAKEQA0001",
  `IMEI: ${fakeImei(101)}`,
  "Costo: 1650",
].join("\n");

describe("estados de revisión", () => {
  it("las etiquetas son texto, no sólo color", () => {
    expect(REVIEW_LABEL).toEqual({
      conflict: "Conflicto", incomplete: "Incompleto", to_confirm: "Por confirmar", recognized: "Reconocido",
      ready: "Listo para registrar",
    });
  });

  it("un seminuevo completo con su variante exacta queda listo para registrar", () => {
    const [x] = reviews(stage(USED_OK), () => exact(I13));
    expect(x.item.bucket).toBe("ready");
    expect(x.review).toMatchObject({ state: "ready", missing: [], conflicts: [] });
  });

  it("un IMEI sin etiqueta queda reconocido (entra, pero nadie lo confirmó) hasta «Es correcto»", () => {
    const rows = stage(["iPhone 13 128GB azul sem", "NS: FAKEQA0002", fakeImei(102)].join("\n"));
    const [x] = reviews(rows, () => exact(I13));
    expect(x.item.bucket).toBe("ready");
    expect(x.review.state).toBe("recognized");
    expect(x.review.confirm).toContain("IMEI");
    const [after] = reviews(confirmDoubt(rows, rows[0].id, "imei"), () => exact(I13));
    expect(after.review.state).toBe("ready");
  });

  it("modelo ambiguo: conflicto hasta elegir la variante", () => {
    const [x] = reviews(stage(USED_OK), () => several(I13, I13N));
    expect(x.review.state).toBe("conflict");
    expect(x.review.conflicts.join(" ")).toMatch(/Varias variantes/);
    expect(needsAttention(x.review.state)).toBe(true);
  });

  it("una sugerencia del catálogo queda por confirmar", () => {
    const [x] = reviews(stage(USED_OK), () => suggested(I13));
    expect(x.review.state).toBe("to_confirm");
  });

  it("color equivocado (no existe esa variante): incompleto, dice qué falta y nada se inventa", () => {
    const [x] = reviews(stage(USED_OK.replace("azul", "azulino")), () => none);
    expect(x.review.state).toBe("incomplete");
    expect(x.review.missing).toContain("artículo del catálogo");
    // «azulino» is not a known colour: the row carries none, and the review names it.
    const noColour = reviews(stage("iPhone 13 128GB sem\nNS: FAKEQA0003"), () => none)[0];
    expect(noColour.review.missing).toEqual(expect.arrayContaining(["artículo del catálogo", "color"]));
  });

  it("faltan datos: sin serie ni IMEI el equipo queda incompleto, con cada campo por nombre", () => {
    const [x] = reviews(stage("iPhone 13 128GB azul seminuevo"), () => exact(I13));
    expect(x.review.state).toBe("incomplete");
    expect(x.review.missing).toEqual(expect.arrayContaining(["serie", "IMEI"]));
  });

  it("IMEI repetido en la misma lista: conflicto en las dos filas", () => {
    const twice = [USED_OK, USED_OK.replace("FAKEQA0001", "FAKEQA0009")].join("\n\n");
    const list = reviews(stage(twice), () => exact(I13));
    expect(states(list)).toEqual(["conflict", "conflict"]);
    expect(list[0].review.conflicts.join(" ")).toMatch(/repetido/);
  });

  it("IMEI que ya está en la recepción: conflicto", () => {
    const line: DraftLine = { ...newLine(I13), units: [{ ...blankUnit("used"), serial_number: "FAKEQA0100", imei: fakeImei(101) }] };
    const [x] = reviews(stage(USED_OK), () => exact(I13), [line]);
    expect(x.review.state).toBe("conflict");
  });

  it("precios contradictorios en el texto: conflicto; un solo importe sin etiqueta, por confirmar", () => {
    const contradictory = [
      "iPhone 13 128GB azul seminuevo", "NS: FAKEQA0004", `IMEI: ${fakeImei(104)}`,
      "Precio de venta 2100", "Precio de venta 2300",
    ].join("\n");
    const [x] = reviews(stage(contradictory), () => exact(I13));
    expect(x.review.state).toBe("conflict");
    expect(x.review.conflicts.join(" ")).toMatch(/importes distintos/);
    const [one] = reviews(stage(["iPhone 13 128GB azul seminuevo", "NS: FAKEQA0005", `IMEI: ${fakeImei(105)}`, "Precio: 2100"].join("\n")), () => exact(I13));
    expect(one.review.state).toBe("to_confirm");
  });

  it("un artículo desactivado elegido para la fila es un conflicto", () => {
    const off = product(16, "iPhone 13 128 GB Azul Seminuevo", { is_active: false });
    const [x] = reviews(stage(USED_OK), () => exact(off));
    expect(x.review.state).toBe("conflict");
  });

  it("sólo lo reconocido y lo listo entra a la recepción", () => {
    const text = [USED_OK, "iPhone 13 128GB azul seminuevo"].join("\n\n");
    const rows = applyMatches(stage(text), { [rowSignature(stage(text)[0])]: exact(I13) });
    const list = evaluateRows({ rows, lines: [], costs: true, prices: true }).map((item) => reviewRow(item, "exact"));
    const result = commitRows(rows, [], { costs: true, prices: true });
    const entering = rows.filter((_, i) => list[i].state === "ready" || list[i].state === "recognized").map((r) => r.id);
    expect(result.committed).toEqual(entering);
  });
});

describe("avance", () => {
  it("cuenta «N de M listos», los estados y los datos pendientes", () => {
    const text = [USED_OK, "iPhone 13 128GB azul seminuevo", USED_OK.replace("FAKEQA0001", "FAKEQA0011").replace(fakeImei(101), fakeImei(111))].join("\n\n");
    const list = reviews(stage(text), () => exact(I13));
    const progress = reviewProgress(list.map((x) => x.review));
    expect(progress).toMatchObject({ total: 3, ready: 2 });
    expect(progress.byState).toMatchObject({ ready: 2, incomplete: 1, conflict: 0 });
    expect(progress.pendingFields).toBe(2); // serie e IMEI del segundo
  });
});

describe("varias cantidades: cada equipo es suyo", () => {
  it("«x3» seminuevos: tres filas, cada una pide su serie e IMEI; la batería y el estado no se copian", () => {
    const rows = stage("iPhone 13 128GB azul seminuevo x3 bateria 90% estado A");
    expect(rows).toHaveLength(3);
    for (const row of rows) expect(row).toMatchObject({ serial: "", imei: "", battery: "", grade: "", gradeText: "" });
    expect(rows[0].hints.join(" ")).toMatch(/no se copia a cada uno/);
    const list = reviews(rows, () => exact(I13));
    expect(states(list)).toEqual(["incomplete", "incomplete", "incomplete"]);
  });

  it("un solo equipo con batería la conserva", () => {
    expect(stage(USED_OK)[0].battery).toBe("91");
  });
});

describe("«Usar para N equipos»: costo, precio y color, nunca identificadores", () => {
  const three = () => applyMatches(stage("iPhone 13 128GB azul seminuevo x3"), { [rowSignature(stage("iPhone 13 128GB azul seminuevo x3")[0])]: exact(I13) })
    .map((row, i) => ({ ...row, serial: `FAKEQA00${20 + i}`, imei: fakeImei(120 + i), battery: String(85 + i), grade: "31" }));

  it("el costo llena las filas sin costo y respeta el que ya estaba", () => {
    const rows = three();
    rows[1] = { ...rows[1], cost: "1500" };
    const result = applyShared(rows, rows.map((r) => r.id), { cost: "1600.50" });
    expect(result.rows.map((r) => r.cost)).toEqual(["1600.50", "1500", "1600.50"]);
    expect(result.kept).toEqual([rows[1].id]);
    // Identifiers, battery and grade stay each device's own.
    expect(result.rows.map((r) => [r.serial, r.imei, r.battery, r.grade])).toEqual(rows.map((r) => [r.serial, r.imei, r.battery, r.grade]));
    expect(result.rows.every((r) => r.product?.id === I13.id)).toBe(true);
  });

  it("el precio sólo va a seminuevos de un artículo seminuevo", () => {
    const rows = three();
    expect(applyShared(rows, [rows[0].id], { price: "1899" }).rows[0].price).toBe("1899");
    const fresh = applyMatches(stage("iPhone 15 128 negro x2", "new"), { [rowSignature(stage("iPhone 15 128 negro x2", "new")[0])]: exact(I15) });
    expect(applyShared(fresh, fresh.map((r) => r.id), { price: "1899" }).rows).toBe(fresh);
  });

  it("el color mueve las filas a otra combinación y suelta su artículo", () => {
    const rows = three();
    const result = applyShared(rows, rows.map((r) => r.id), { colour: "negro" });
    expect(result.rows.every((r) => r.colour === "negro" && r.product === null)).toBe(true);
    expect(result.rows.map((r) => r.imei)).toEqual(rows.map((r) => r.imei));
  });

  it("un importe inválido o un color vacío no cambian nada", () => {
    const rows = three();
    expect(applyShared(rows, rows.map((r) => r.id), { cost: "12,50" }).rows).toBe(rows);
    expect(applyShared(rows, rows.map((r) => r.id), { colour: "  " }).rows).toBe(rows);
    expect(applyShared(rows, rows.map((r) => r.id), { price: "0" }).rows).toBe(rows);
  });

  it("sólo las filas elegidas", () => {
    const rows = three();
    const result = applyShared(rows, [rows[2].id], { cost: "999" });
    expect(result.rows.map((r) => r.cost)).toEqual(["", "", "999"]);
    expect(editRow(result.rows, rows[2].id, { cost: "" })[2].cost).toBe("");
  });
});

describe("vista previa del Kardex", () => {
  const cable: ReceiptProduct = { id: 50, name: "Cable USB-C", is_serialized: false, requires_imei: false, condition_line: "new" };

  it("cuenta unidades, un movimiento de entrada por artículo y el costo total", () => {
    const phones: DraftLine = { ...newLine(I13), units: [
      { ...blankUnit("used"), serial_number: "FAKEQA0200", imei: fakeImei(200), cost: "1650" },
      { ...blankUnit("used"), serial_number: "FAKEQA0201", imei: fakeImei(201), cost: "1600.50" },
      { ...blankUnit("used"), serial_number: "FAKEQA0202", imei: fakeImei(202), cost: "" },
    ] };
    const cables: DraftLine = { ...newLine(cable), quantity: "5", unitCost: "12.50", byUnit: false, units: [] };
    const preview = kardexPreview([phones, cables], { costs: true });
    expect(preview).toMatchObject({ units: 8, devices: 3, quantityUnits: 5, movements: 2, totalCost: 325050 + 6250, uncosted: 1 });
    expect(preview.lines.map((l) => [l.name, l.units, l.cost])).toEqual([["iPhone 13 128 GB Azul Seminuevo", 3, 325050], ["Cable USB-C", 5, 6250]]);
  });

  it("sin permiso de costos no lee ningún importe", () => {
    const cables: DraftLine = { ...newLine(cable), quantity: "2", unitCost: "12.50", byUnit: false, units: [] };
    const preview = kardexPreview([cables], { costs: false });
    expect(preview.totalCost).toBeNull();
    expect(preview.lines[0].cost).toBeNull();
  });

  it("una línea vacía no es un movimiento", () => {
    expect(kardexPreview([{ ...newLine(I13), units: [blankUnit("used")] }], { costs: true }).movements).toBe(0);
  });

  it("los importes se suman en céntimos", () => {
    expect([cents("0.10"), cents("0.2"), cents("12"), cents("12,5"), cents("")]).toEqual([10, 20, 1200, null, null]);
  });
});
