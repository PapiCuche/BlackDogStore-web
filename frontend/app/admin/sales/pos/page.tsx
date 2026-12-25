"use client";

/**
 * Punto de venta — Commercial Phase C1.
 *
 * Designed around one fact: the person using this is standing at a counter with
 * a customer waiting, holding a scanner in one hand. Everything else follows.
 *
 *   THE SCAN FIELD OWNS THE FOCUS, but not rudely. A keyboard-wedge scanner
 *   types a code and presses Enter, so the caret must already be in the right
 *   box — otherwise the code lands in whatever field was last touched. Focus is
 *   returned after every scan and after a sale, and NOT while somebody is
 *   deliberately typing in the search box, the quantity, or the customer field.
 *
 *   SCANNING THE SAME ARTICLE TWICE ADDS TWO, rather than complaining about a
 *   duplicate. Two identical cables is the ordinary case.
 *
 *   THE BASKET SURVIVES A FAILURE. If the shelf is empty or the network drops,
 *   the lines stay on screen. Clearing them would mean re-scanning a full
 *   basket in front of a queue.
 *
 *   THE BROWSER NEVER DECIDES A PRICE. It shows one so the operator can read a
 *   total aloud; the server charges from its own catalogue.
 *
 *   THE TERMS BOX IS TICKED BY A PERSON, EVERY TIME. The order records that
 *   the conditions and the warranty policy were explained and accepted, and
 *   the first version asserted that automatically on the grounds that handing
 *   the article over implies it. It does not — nobody had said anything to the
 *   customer. What is recorded now is a statement the operator actually made,
 *   and the audit trail already names them.
 *
 *   ONE IDEMPOTENCY KEY PER BASKET. Minted when the basket becomes non-empty,
 *   retired only after a confirmed sale. A double click, a timeout, or a
 *   retried request therefore carries the SAME key, and the backend answers
 *   with the sale it already made instead of making a second one.
 */

import { PosDeliveryConfirm } from "./PosDeliveryConfirm";
import { PosPrintNotice } from "./PosPrintNotice";
import {
  basketHash, forgetSaleInFlight, isDefinitiveRefusal, keyAfterFailure, newSaleKey, rememberSaleInFlight,
} from "../../lib/pos-in-flight";
import { PosInFlightNotice, usePosInFlight } from "./PosInFlight";
import { retryPrintJob } from "../../lib/printing-api";
import { notifyStockChanged } from "../../../lib/stock-events";
import Link from "next/link";
import {
  PosReceiptSelector, RealEmissionConfirm, isSelectable, needsRealEmissionConfirmation, realEmissionComplete,
} from "./PosReceiptSelector";
import { environmentRefusalText, freshReceiptOptions, relabelledOptions } from "../../lib/pos-environment";
import { PosSaleSteps } from "./PosSaleSteps";
import { PosSoldUnits } from "./PosSoldUnits";
import { PosReviewPanel } from "./PosReviewPanel";
import { PosNewCustomerDialog } from "./PosNewCustomerDialog";
import { saleSteps, type StepId } from "../../lib/pos-steps";
import { PosModeSwitch, type PosMode } from "./PosModeSwitch";
import { PosCustomLines } from "./PosCustomLines";
import { customLinesPayload, customLineTotal, type CustomLineDraft } from "../../lib/pos-custom-lines";
import { PosServiceIntake } from "./PosServiceIntake";
import { PosDevicePicker } from "./PosDevicePicker";
import { AddressQuery } from "../../components/AddressQuery";
import { readDevicePanel } from "../../lib/pos-panel";
import { useMenuRequest } from "../../lib/use-menu-request";
import { PosOnOrderBadge, PosOnOrderOffer, PosProductHit, PosSupplyReason, leadTimeText, onOrderLineLabel } from "./PosOnOrder";
import { useCallback, useEffect, useRef, useState } from "react";
import { AdminShell } from "../../components/AdminShell";
import { FiscalDocumentPanel } from "../../components/FiscalDocumentPanel";
import { ReceiptCoverageNotice } from "../../components/ReceiptCoverageNotice";
import { PageHeader, internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../../components/internal-ui";
import {
  InternalControlGuard,
  type InternalContext,
} from "../../components/InternalControlGuard";
import {
  PosConflictError,
  PosEnvironmentChangedError,
  PosPriceChangedError,
  PosStockError,
  PosUnitError,
  fetchCombos,
  fetchCustomers,
  fetchPosContext,
  posLookup,
  posPreview,
  posSale,
  posSearch,
  posUnitLookup,
  type ComboOffer,
  type CustomerRow,
  type PosContext,
  type PosPreview,
  type PosProduct,
  type PosSaleResult,
  type PosUnit,
} from "../../lib/internal-api";
import { UnitConfirmation, UnitEntry } from "../../components/UnitEntry";
import {
  lineToOnOrder, lineTotal, missingSupplyReasons, newRhythm, pendingUnits, previewItems, resetRhythm, rhythmChanged, rhythmKey,
  rhythmMethod, saleItems, UNPRICED_UNIT_MESSAGE, withPreviewPrices, unitLabel, unitOfLine, unitPriceValid, unpricedUnits, withOnOrderProduct, withProduct, withQuantity,
  withSupplyReason, withUnit, withoutUnit,
  type EntryMethod, type PosLine,
} from "../../lib/unit-entry";
import {
  downloadSalesNotePdf,
  ensureSalesNote,
  printSalesNoteTicket,
} from "../../../lib/inventory";

// SERIAL-PICK-01: una línea con serie lleva los equipos que alguien identificó.
type Line = PosLine;

type Feedback = { kind: "ok" | "warn" | "error"; text: string } | null;

function money(value: string | number) {
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n)
    ? n.toLocaleString("es-PE", { style: "currency", currency: "PEN" })
    : String(value);
}

/**
 * Round-number notes an operator is likely to be handed, for THIS total.
 *
 * Computed rather than hardcoded: a fixed ladder that suits a phone sale is
 * useless for a cable, and a SaaS cannot assume either price range.
 */
function cashSuggestions(total: number): number[] {
  if (!Number.isFinite(total) || total <= 0) return [];
  const exact = Math.ceil(total * 100) / 100;
  const out = new Set<number>([exact]);
  for (const step of [10, 20, 50, 100, 200]) {
    const up = Math.ceil(total / step) * step;
    if (up >= total) out.add(up);
    if (out.size >= 4) break;
  }
  return [...out].sort((a, b) => a - b).slice(0, 4);
}

const FIELD = internalInputClass;

function PosContent({ ctx, deviceRequest, deviceWanted, onDeviceHandled }: {
  ctx: InternalContext;
  /** NAV-SALES-01: requests counted by the page, which outlives this component (a company switch remounts it). */
  deviceRequest: number;
  deviceWanted: boolean;
  onDeviceHandled: () => void;
}) {
  const companyId = ctx.selectedCompanyId;
  // C3b: which company the till belongs to NOW, for a read that answers after it changed.
  const companyRef = useRef(companyId);
  useEffect(() => { companyRef.current = companyId; }, [companyId]);
  const serviceSlug = ctx.dashboard?.company?.slug ?? null;
  const capabilities = ctx.dashboard?.access.capabilities ?? [];
  // POS-SVC-01. Switching leaves the basket as it was: a service is not a sale.
  const [mode, setMode] = useState<PosMode>("products");
  // NAV-SALES-01 — «Venta rápida de equipo» (`?panel=equipo`): back to selling, and the device block opens with the
  // caret in the model search. The page keeps the request until the block says it took the focus, so a remount
  // finds it handled; the basket is left as it was. A pending request switches to selling once.
  const [modeFor, setModeFor] = useState(0);
  if (deviceWanted && deviceRequest !== modeFor) {
    setModeFor(deviceRequest);
    setMode("products");
  }

  const [context, setContext] = useState<PosContext | null>(null);
  const [loading, setLoading] = useState(true);
  const [fatal, setFatal] = useState<string | null>(null);

  const [branch, setBranch] = useState<number | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  // POS-CUSTOM-01: lo que el catálogo no tiene, escrito por quien cobra. Viaja aparte de `lines`.
  const [customLines, setCustomLines] = useState<CustomLineDraft[]>([]);
  const basketSize = lines.length + customLines.length;
  const [payment, setPayment] = useState("cash");
  const [receiptType, setReceiptTypeState] = useState("");
  // C3b (owner, 2026-11-30): a REAL receipt (PRODUCCIÓN) is confirmed expressly, for THIS document and environment;
  // choosing another document, or the server saying another environment, asks again.
  const [realConfirmed, setRealConfirmed] = useState(false);
  const setReceiptType = useCallback((value: string) => {
    setReceiptTypeState(value);
    setRealConfirmed(false);
  }, []);
  const [feedback, setFeedback] = useState<Feedback>(null);
  // DC3: un producto escaneado sin estante que una oferta cubre — la opción, a la vista.
  const [onOrderOffer, setOnOrderOffer] = useState<PosProduct | null>(null);
  const [charging, setCharging] = useState(false);
  const [done, setDone] = useState<PosSaleResult | null>(null);
  // Qué documento se está preparando, para que el botón lo diga y no se puedan
  // lanzar los dos a la vez.
  const [printing, setPrinting] = useState<"ticket" | "a4" | null>(null);
  const [printError, setPrintError] = useState<string | null>(null);
  // Unticked on every new basket. The record this produces says a person
  // confirmed they explained the terms, so it has to be a person's act.
  const [terms, setTerms] = useState(false);

  const [scan, setScan] = useState("");
  const [term, setTerm] = useState("");
  const [found, setFound] = useState<PosProduct[]>([]);
  // POS-QUICK-ITEM-01: the term whose search has ANSWERED (empty or not), so «no está en el catálogo» is never
  // said while the search is still running.
  const [searchedFor, setSearchedFor] = useState("");
  const [quickStart, setQuickStart] = useState<{ description: string; nonce: number } | null>(null);
  // The search term goes only when the form really opened with it; otherwise the cashier keeps what was typed.
  const forgetQuickStart = useCallback((opened: boolean) => {
    setQuickStart(null);
    if (opened) setTerm("");
  }, []);

  // --- the enriched sale ---------------------------------------------------
  const [customer, setCustomer] = useState<CustomerRow | null>(null);
  const [customerTerm, setCustomerTerm] = useState("");
  const [customerHits, setCustomerHits] = useState<CustomerRow[]>([]);
  const [pickingCustomer, setPickingCustomer] = useState(false);
  // SALES-UX-02: «Nuevo cliente» opens over the till; the basket and the sale key stay where they are.
  const [creatingCustomer, setCreatingCustomer] = useState(false);

  const [seller, setSeller] = useState<number | null>(null);

  const [couponCode, setCouponCode] = useState("");
  const [manualType, setManualType] = useState<"" | "percent" | "amount">("");
  const [manualValue, setManualValue] = useState("");
  const [manualReason, setManualReason] = useState("");

  const [received, setReceived] = useState("");
  const [paymentReference, setPaymentReference] = useState("");
  const [saleNotes, setSaleNotes] = useState("");

  // Priced BY THE SERVER. The browser shows what the till will actually
  // charge, rather than a number it computed itself and hoped matched.
  const [preview, setPreview] = useState<PosPreview | null>(null);
  // INV-COM-01C: what the shown preview was computed FOR. The total is only sent as `expected_total` while it still
  // belongs to the basket on screen; a stale one would turn every quick charge into a false «price changed».
  const [previewFor, setPreviewFor] = useState<string>("");
  const [previewError, setPreviewError] = useState<string | null>(null);
  // Combos this branch can actually complete right now.
  const [combos, setCombos] = useState<ComboOffer[]>([]);

  const scanRef = useRef<HTMLInputElement | null>(null);
  // SERIAL-PICK-01: el ritmo de las teclas del campo de escaneo, y el equipo
  // escrito a mano que espera a que alguien diga «sí, es este».
  const scanRhythm = useRef(newRhythm());
  const [unitToConfirm, setUnitToConfirm] = useState<{ unit: PosUnit; product: PosProduct } | null>(null);
  const linesRef = useRef<Line[]>([]);
  // Held across renders and across retries: the same basket keeps one key.
  const keyRef = useRef<string | null>(newSaleKey());
  // AUTH-C (owner, points 4–5): a sale sent before signing in again whose
  // answer never came. Until it is resolved, nothing else is charged.
  const inFlight = usePosInFlight(companyId, ctx.user.id);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      setLoading(true);
      try {
        const c = await fetchPosContext(companyId);
        if (cancelled) return;
        setContext(c);
        setBranch(c.default_branch);
        setSeller(c.seller.id);
        setPayment(c.payment_methods[0]?.value ?? "cash");
        setFatal(null);
      } catch (err) {
        if (!cancelled) {
          setFatal(err instanceof Error ? err.message : "No se pudo abrir la caja.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [companyId]);

  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(() => {
      if (branch === null) {
        setCombos([]);
        return;
      }
      void (async () => {
        const offers = await fetchCombos(companyId, branch);
        if (!cancelled) setCombos(offers);
      })();
    }, 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [branch, companyId, done]);

  useEffect(() => {
    linesRef.current = lines;
  }, [lines]);

  const focusScan = useCallback(() => {
    // Only when nothing else is deliberately focused — stealing the caret out
    // of the quantity box while somebody edits it is worse than losing a scan.
    const active = document.activeElement;
    if (active && active !== document.body && active !== scanRef.current) return;
    scanRef.current?.focus();
  }, []);

  const addProduct = useCallback((p: PosProduct) => {
    // Sobre `linesRef`, como `addUnit`: `withProduct` rechaza sumar del estante
    // a una línea bajo pedido (DC3), y ese motivo se muestra.
    try {
      const next = withProduct(linesRef.current, p);
      linesRef.current = next;
      setLines(next);
      setFeedback(
        p.is_serialized
          ? { kind: "warn", text: `${p.name}: escanea el IMEI o la serie del equipo que se lleva.` }
          : { kind: "ok", text: `${p.name} · ${money(p.price)}` },
      );
    } catch (err) {
      setFeedback({ kind: "error", text: err instanceof Error ? err.message : "No se pudo añadir." });
    }
  }, []);

  /** DC3 — una unidad bajo pedido, al precio de la oferta y sin equipo. Siempre a propósito. */
  const addOnOrder = useCallback((p: PosProduct) => {
    try {
      const next = withOnOrderProduct(linesRef.current, p);
      linesRef.current = next;
      setLines(next);
      setOnOrderOffer(null);
      setFeedback({
        kind: "ok",
        text: `${p.name} · ${onOrderLineLabel(p.on_order?.lead_time_days)} · ${money(p.on_order?.price ?? p.price)}`,
      });
    } catch (err) {
      setFeedback({ kind: "error", text: err instanceof Error ? err.message : "No se pudo añadir bajo pedido." });
    }
  }, []);

  /**
   * SERIAL-PICK-01 — un equipo identificado entra en la línea de su producto.
   * `withUnit` rechaza el que ya está en la venta; ese motivo se muestra.
   */
  const addUnit = useCallback((unit: PosUnit, product: PosProduct, method: EntryMethod) => {
    // Sobre `linesRef` y no sobre el estado que vio quien llamó: dos lecturas
    // seguidas llegan con la red de por medio, y la segunda no puede pisar a la primera.
    try {
      const next = withUnit(linesRef.current, unit, { ...product, is_serialized: true }, method);
      linesRef.current = next;
      setLines(next);
      // INV-COM-01C: a used device is quoted at ITS price, not at the product's.
      const own = unit.priced_by === "unit" || product.priced_by === "unit";
      setFeedback({ kind: "ok", text: `${product.name} · ${unitLabel(unit)} · ${own ? money(Number(unit.sale_price)) : money(product.price)}` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Ese equipo no se pudo añadir.",
      });
    }
  }, []);

  async function handleScan(code: string) {
    const clean = code.trim();
    if (!clean || branch === null) return;
    // Cómo llegó el código, medido en sus teclas: lo que se escribe a mano no
    // se acepta sin validar y confirmar.
    const method = rhythmMethod(scanRhythm.current, clean);
    resetRhythm(scanRhythm.current);
    setScan("");
    setUnitToConfirm(null);
    setOnOrderOffer(null);
    try {
      const product = await posLookup(companyId, branch, clean);
      if (product === null) {
        // No es el código de un producto: puede ser el IMEI o la serie de un equipo.
        try {
          const found = await posUnitLookup(companyId, branch, clean, method);
          if (method === "scanner") addUnit(found.unit, found.product, "scanner");
          else setUnitToConfirm(found);
        } catch (err) {
          const unknown = err instanceof PosUnitError && err.code === "not_found";
          setFeedback({
            kind: "error",
            text: unknown
              ? `Código no encontrado: ${clean}`
              : err instanceof Error ? err.message : "No se pudo comprobar ese equipo.",
          });
        }
        return;
      }
      if (product.available <= 0) {
        setFeedback({
          kind: "warn",
          text: product.on_order
            ? `${product.name} sin stock en esta sucursal. Se puede vender bajo pedido.`
            : `${product.name} sin stock en esta sucursal.`,
        });
        if (product.on_order) setOnOrderOffer(product);
        return;
      }
      addProduct(product);
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Error al leer el código.",
      });
    } finally {
      focusScan();
    }
  }

  useEffect(() => {
    let cancelled = false;
    // Clearing happens inside the timer rather than in the effect body: setting
    // state synchronously while the effect runs schedules a second render
    // before the first has committed.
    const timer = setTimeout(() => {
      if (branch === null || term.trim().length < 2) {
        setFound([]);
        setSearchedFor("");
        return;
      }
      void (async () => {
        try {
          const results = await posSearch(companyId, branch, term.trim());
          if (!cancelled) {
            setFound(results);
            setSearchedFor(`${branch}:${term.trim()}`);
          }
        } catch {
          if (!cancelled) {
            setFound([]);
            setSearchedFor("");
          }
        }
      })();
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [term, branch, companyId]);

  // Customer search, debounced like the product one.
  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(() => {
      if (customerTerm.trim().length < 2) {
        setCustomerHits([]);
        return;
      }
      void (async () => {
        try {
          const page = await fetchCustomers(companyId, { search: customerTerm.trim() });
          if (!cancelled) setCustomerHits(page.results.slice(0, 8));
        } catch {
          if (!cancelled) setCustomerHits([]);
        }
      })();
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [customerTerm, companyId]);

  // THE TOTAL COMES FROM THE SERVER.
  //
  // Recomputing a coupon percentage in the browser would mean the number the
  // operator reads aloud is produced by different code from the number that is
  // charged — and the customer is standing there when they disagree.
  useEffect(() => {
    let cancelled = false;
    if (branch === null || basketSize === 0) {
      const timer = setTimeout(() => {
        setPreview(null);
        setPreviewError(null);
      }, 0);
      return () => clearTimeout(timer);
    }
    const inputsKey = JSON.stringify([
      branch, previewItems(lines), customer?.id ?? null, seller, payment, couponCode.trim(), manualType, manualValue, manualReason,
      customLinesPayload(customLines),
    ]);
    const timer = setTimeout(() => {
      void (async () => {
        try {
          const p = await posPreview(companyId, {
            branch,
            items: previewItems(lines),
            ...(customLines.length ? { custom_lines: customLinesPayload(customLines) } : {}),
            customer: customer?.id ?? null,
            seller,
            payment_method: payment,
            coupon_code: couponCode.trim(),
            manual_discount_type: manualType,
            manual_discount_value: manualValue || null,
            discount_reason: manualReason,
          });
          if (!cancelled) {
            setPreview(p);
            setLines((current) => withPreviewPrices(current, p));
            setPreviewFor(inputsKey);
            setPreviewError(null);
          }
        } catch (err) {
          if (!cancelled) {
            setPreview(null);
            setPreviewError(err instanceof Error ? err.message : "No se pudo calcular.");
          }
        }
      })();
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [
    branch, lines, customLines, basketSize, customer, seller, payment, couponCode,
    manualType, manualValue, manualReason, companyId,
  ]);

  const subtotal = lines.reduce((sum, l) => sum + lineTotal(l), 0)
    + customLines.reduce((sum, line) => sum + customLineTotal(line), 0);
  const unpriced = unpricedUnits(lines);
  const currentInputs = JSON.stringify([
    branch, previewItems(lines), customer?.id ?? null, seller, payment, couponCode.trim(), manualType, manualValue, manualReason,
    customLinesPayload(customLines),
  ]);
  // The total on screen is the one of THESE inputs. While a newer one is being priced, nobody charges against the old one.
  const previewStale = basketSize > 0 && previewError === null && (preview === null || previewFor !== currentInputs);
  const total = preview ? Number(preview.total) : subtotal;
  const discount = preview ? Number(preview.discount) : 0;
  // POS-CUSTOM-01: the typed lines count too (a service is one unit of service).
  const units = lines.reduce((sum, l) => sum + l.quantity, 0)
    + customLines.reduce((sum, line) => sum + (Number(line.quantity) || 0), 0);
  const isCash = payment === "cash";
  const change = isCash && received ? Number(received) - total : null;

  const unitsMissing = pendingUnits(lines);
  // Bajo pedido con estante: sólo quien puede pedirlo así escribe el motivo. Sin
  // ese permiso nada cambia aquí: la negativa del servidor es lo que se muestra.
  const canOrderOverStock = Boolean(context?.can_order_over_stock);
  const reasonsMissing = canOrderOverStock ? missingSupplyReasons(lines) : 0;

  // SALES-UX-02: the path of the sale. It only reads the state above; every figure still comes from the server.
  const steps = saleSteps({
    hasLines: basketSize > 0, unitsMissing, unpriced, customerChosen: customer !== null,
    customerIsRuc: customer?.document_type === "ruc", receiptType, paymentChosen: payment !== "",
    isCash, received, total, previewReady: preview !== null && previewFor === currentInputs && !previewStale, terms,
    supplyReasonsMissing: reasonsMissing, previewError, sendingBlocked: inFlight.blocking, branchChosen: branch !== null,
    receiptSelectable: (context?.receipt_options ?? []).some((option) => option.value === receiptType && isSelectable(option, branch)),
  });
  // The fixed total bar must not hide a control reached with the keyboard.
  useEffect(() => {
    if (basketSize === 0) return;
    const root = document.documentElement;
    const before = root.style.scrollPaddingBottom;
    root.style.scrollPaddingBottom = "6rem";
    return () => { root.style.scrollPaddingBottom = before; };
  }, [basketSize]);
  const goStep = useCallback((id: StepId) => {
    if (id === "products") {
      // «Productos» is where the next device is scanned, not the cart further down.
      const scan = document.getElementById("pos-scan");
      scan?.scrollIntoView({ behavior: "smooth", block: "center" });
      scan?.focus();
      return;
    }
    document.getElementById(`pos-step-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  function setQuantity(productId: number, quantity: number) {
    setLines((prev) => withQuantity(prev, productId, quantity));
  }

  // C3b: the fiscal option on screen, and whether it would issue a REAL receipt (to be confirmed expressly).
  const chosenReceipt = (context?.receipt_options ?? []).find((o) => o.value === receiptType) ?? null;
  const needsRealConfirmation = needsRealEmissionConfirmation(chosenReceipt);
  // Only a confirmation made with the issuer and the series on screen counts (re-review of #476).
  const realConfirmedNow = realConfirmed && chosenReceipt !== null && realEmissionComplete(chosenReceipt, branch);

  async function charge() {
    if (charging || !basketSize || branch === null || !terms) return;
    if (needsRealConfirmation && !realConfirmedNow) return;
    const saleKey = keyRef.current;
    if (!saleKey) {
      setFeedback({
        kind: "error",
        text: "Este navegador no puede generar una clave segura para la venta. Usa un navegador actualizado para cobrar.",
      });
      return;
    }
    if (inFlight.isBlocking()) {
      setFeedback({ kind: "error", text: "Antes de cobrar, revisa el aviso de la venta anterior." });
      return;
    }
    if (!context?.receipt_options.some((option) =>
      option.value === receiptType && option.enabled !== false && option.branches.includes(branch))) {
      setFeedback({ kind: "error", text: "Selecciona un comprobante habilitado para esta sucursal." });
      return;
    }
    if (receiptType === "factura" && customer?.document_type !== "ruc") {
      setFeedback({ kind: "error", text: "Selecciona un cliente con RUC para la factura." });
      return;
    }
    if (isCash && (received === "" || Number(received) < total)) return;
    if (unitsMissing > 0) {
      setFeedback({
        kind: "error",
        text: `Falta identificar ${unitsMissing} equipo${unitsMissing === 1 ? "" : "s"}: escanea su IMEI o su serie.`,
      });
      return;
    }
    if (reasonsMissing > 0) {
      setFeedback({
        kind: "error",
        text: "Indica el motivo para pedir al proveedor lo que hay en esta sucursal.",
      });
      return;
    }
    if (unpriced > 0) {
      setFeedback({ kind: "error", text: UNPRICED_UNIT_MESSAGE });
      return;
    }
    if (previewStale) return;
    setCharging(true);
    setFeedback(null);
    // Kept until the answer is definitive: if it never arrives and the session
    // closes, the till asks the server about THIS key after signing in again.
    rememberSaleInFlight({
      key: saleKey,
      basket: basketHash(customLines.length ? [saleItems(lines), customLinesPayload(customLines)] : saleItems(lines)),
      user: ctx.user.id, company: companyId,
    });
    try {
      const result = await posSale(companyId, {
        branch,
        items: saleItems(lines),
        ...(customLines.length ? { custom_lines: customLinesPayload(customLines) } : {}),
        customer: customer?.id ?? null,
        seller,
        payment_method: payment,
        idempotency_key: saleKey,
        // INV-COM-01C: the total the cashier read, only while it is the one of THIS basket.
        ...(preview && previewFor === currentInputs ? { expected_total: preview.total } : {}),
        receipt_type: receiptType,
        // C3: the SUNAT environment this screen showed; if the server would issue in another, it answers 409.
        // C3b: a fiscal receipt ALWAYS says it (a missing one is refused, never read as BETA) and, in PRODUCCIÓN,
        // carries the explicit confirmation of the real emission.
        ...((() => {
          const shown = chosenReceipt?.environment;
          return receiptType !== "sales_note" && shown ? { expected_environment: shown } : {};
        })()),
        ...(needsRealConfirmation ? { confirm_real_emission: realConfirmedNow } : {}),
        terms_confirmed: terms,
        coupon_code: couponCode.trim(),
        manual_discount_type: manualType,
        manual_discount_value: manualValue || null,
        discount_reason: manualReason,
        amount_received: isCash ? received : null,
        payment_reference: paymentReference,
        sale_notes: saleNotes,
      });
      forgetSaleInFlight();
      setDone(result);
      setLines([]);
      setCustomLines([]);
      setQuickStart(null);
      setTerms(false);
      setRealConfirmed(false);
      setCustomer(null);
      setCouponCode("");
      setManualType("");
      setManualValue("");
      setManualReason("");
      setReceived("");
      setPaymentReference("");
      setSaleNotes("");
      setPreview(null);
      // A new basket gets a new key. Retiring it only HERE is what makes a
      // retry of the request above idempotent rather than a second sale.
      keyRef.current = newSaleKey();
      // «Consultar disponibilidad», open in another tab, asks the server again.
      notifyStockChanged();
    } catch (err) {
      // A refusal is an answer: nothing was sold under this key. A lost answer,
      // a server error or a closed session is not, and the mark stays.
      if (err instanceof PosStockError || err instanceof PosConflictError || err instanceof PosPriceChangedError
        || isDefinitiveRefusal(err)) {
        forgetSaleInFlight();
      }
      // A key spent on «no se cobró» (another tab, a duplicated tab) is never
      // sent again: the next attempt gets a new one, or none — and then the
      // till refuses to charge with its clear message.
      keyRef.current = keyAfterFailure(err, keyRef.current);
      if (err instanceof PosPriceChangedError) {
        // Nothing was charged. The fresh pricing replaces the old one and the cashier charges again, knowing.
        if (err.preview) {
          const fresh = err.preview;
          setPreview(fresh);
          setLines((current) => withPreviewPrices(current, fresh));
          setPreviewFor(currentInputs);
        }
        setFeedback({
          kind: "warn",
          text: `El precio cambió: el total era ${money(Number(err.expected))} y ahora es ${money(Number(err.current))}. Revisa el nuevo total y vuelve a cobrar.`,
        });
      } else if (err instanceof PosEnvironmentChangedError) {
        // C3b: nothing was charged. The till shows the environment the server operates now and the cashier
        // charges again, knowingly; the basket and its key stay.
        // The server said which environment it operates now: options and labels follow it at once, without
        // waiting for (or trusting) a reload that could fail or answer for another company.
        const environment = err.environment;
        setContext((current) => current && {
          ...current,
          receipt_options: relabelledOptions(current.receipt_options, environment),
        });
        // Whatever was confirmed was confirmed for what the screen said before: it is asked again.
        setRealConfirmed(false);
        setFeedback({ kind: "warn", text: environmentRefusalText(err.code, environment) });
        // Then the fresh options (enabled branches, series, issuer) — guarded: only for this same company, and a
        // failed read keeps the relabelled ones (review 2 of #476).
        const askedFor = companyId;
        void freshReceiptOptions(askedFor, fetchPosContext, () => companyRef.current).then((options) => {
          if (options === null) return;
          setContext((current) => current && { ...current, receipt_options: options });
          setRealConfirmed(false);
        });
      } else if (err instanceof PosStockError) {
        const extra = err.elsewhere.length
          ? ` Disponible en: ${err.elsewhere
              .map((e) => `${e.branch} (${e.quantity})`)
              .join(", ")}.`
          : "";
        setFeedback({ kind: "error", text: err.message + extra });
      } else if (err instanceof PosConflictError) {
        setFeedback({
          kind: "error",
          text: `${err.message} Pedido existente: #${err.existingOrder ?? "?"}.`,
        });
      } else {
        setFeedback({
          kind: "error",
          text: err instanceof Error ? err.message : "No se pudo cobrar.",
        });
      }
      // The basket is intentionally left intact.
    } finally {
      setCharging(false);
      focusScan();
    }
  }

  if (loading) {
    return (
      <AdminShell user={ctx.user} dashboard={ctx.dashboard} onSelectCompany={ctx.selectCompany}>
        <p className="py-8 text-sm text-muted">Abriendo caja…</p>
      </AdminShell>
    );
  }
  if (fatal || !context) {
    return (
      <AdminShell user={ctx.user} dashboard={ctx.dashboard} onSelectCompany={ctx.selectCompany}>
        <div className="rounded-xl border border-danger-border bg-danger-surface px-5 py-4 text-sm text-danger">
          {fatal ?? "No se pudo abrir el punto de venta."}
        </div>
      </AdminShell>
    );
  }

  /**
   * Prepara el documento y lo entrega.
   *
   * LA NOTA SE CREA AL IMPRIMIR, NO AL COBRAR.
   *
   * Es deliberado. Generarla dentro de la venta metería la reserva de un
   * correlativo interno dentro de la transacción que ya mueve stock y cobra: un
   * fallo al numerar tumbaría un cobro que sí ocurrió. Y gastaría un número por
   * cada venta que nadie llega a imprimir.
   *
   * No abre la puerta a duplicados: `ensureSalesNote` mira primero y sólo crea
   * si no hay, y el backend guarda una nota por pedido en una relación
   * uno-a-uno. Imprimir cinco veces devuelve cinco veces LA MISMA nota con el
   * mismo correlativo.
   */
  async function handleRetryPrint(jobId: number) {
    setPrintError(null);
    try {
      const job = await retryPrintJob(companyId, jobId);
      setDone((sale) => (sale ? {
        ...sale, print_job: { id: job.id, status: job.status, printer: job.printer_name },
      } : sale));
    } catch (err) {
      setPrintError(err instanceof Error ? err.message : "No se pudo reenviar el ticket.");
    }
  }

  async function handlePrint(kind: "ticket" | "a4") {
    if (!done || printing) return;
    setPrinting(kind);
    setPrintError(null);
    try {
      const note = await ensureSalesNote(done.order_id);
      if (kind === "ticket") {
        const outcome = await printSalesNoteTicket(done.order_id, note.number);
        // Un botón que promete imprimir y sólo descarga deja al operador
        // mirando una impresora que no ha recibido nada.
        if (outcome === "downloaded") {
          setPrintError(
            "El navegador no abrió el diálogo de impresión; el ticket se " +
            "descargó. Ábrelo e imprímelo desde el visor.",
          );
        }
      } else {
        await downloadSalesNotePdf(done.order_id, note.number, "a4");
      }
    } catch (err) {
      setPrintError(
        err instanceof Error ? err.message : "No se pudo preparar el documento.",
      );
    } finally {
      setPrinting(null);
    }
  }

  if (mode === "service" && serviceSlug) {
    return (
      <AdminShell user={ctx.user} dashboard={ctx.dashboard} onSelectCompany={ctx.selectCompany}>
        <div className="space-y-5">
          <PageHeader
            eyebrow="Ventas"
            title="Punto de venta"
            description="Recibe un equipo para servicio técnico y asígnalo a un técnico. No es una venta: no cobra, no mueve stock y no emite comprobante."
          />
          <PosModeSwitch mode={mode} onChange={setMode} capabilities={capabilities} />
          <PosServiceIntake slug={serviceSlug} may={(cap) => capabilities.includes(cap)} />
        </div>
      </AdminShell>
    );
  }

  if (done) {
    const isFiscalReceipt = done.receipt_type === "factura" || done.receipt_type === "boleta";
    // El backend sólo manda opciones fiscales a quien tiene `sales.fiscal.issue`;
    // si la opción está en el contexto, esta persona puede firmar. El servidor
    // lo vuelve a comprobar en cada acción del panel.
    const canIssueFiscal = (context?.receipt_options ?? []).some(
      (option) => option.value === done.receipt_type,
    );
    return (
      <AdminShell user={ctx.user} dashboard={ctx.dashboard} onSelectCompany={ctx.selectCompany}>
        <div className="mx-auto max-w-lg space-y-5 py-10 text-center">
          <p className="text-sm uppercase tracking-widest text-success">
            Venta registrada
          </p>
          <p className="font-display text-3xl text-foreground">{money(done.total)}</p>
          <div className="space-y-1 rounded-xl border border-bd-border bg-surface p-5 text-left text-sm text-muted">
            <p>Pedido #{done.order_id}</p>
            <p>
              {done.receipt_type === "sales_note"
                ? `Nota interna: ${done.document_number}`
                : isFiscalReceipt
                  // C3b: the environment of THIS receipt (also when the sale was answered again), not the console's.
                  ? `Comprobante electrónico: ${done.document_number || "—"}${done.document_environment === "production" ? " · PRODUCCIÓN" : done.document_environment === "beta" ? " · BETA" : ""}`
                  : "Sin documento"}
            </p>
            <p>Cliente: {done.customer || "Sin identificar"}</p>
            <p>Vendedor: {done.seller || "—"}</p>
            <p>Sucursal: {done.branch.name}</p>
            <PosSoldUnits items={done.items} />
            {done.items.some((item) => item.line_kind === "custom_good") ? (
              // POS-CUSTOM-01: un producto escrito a mano no se entregó al cobrar; el pedido lo espera.
              <p data-custom-delivery-pending className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-warning">
                Entrega pendiente: esta venta tiene productos personalizados. Registra la entrega en el pedido
                #{done.order_id} cuando el cliente se los lleve.
              </p>
            ) : null}
            <p className="pt-2">Subtotal: {money(done.subtotal)}</p>
            {Number(done.discount) > 0 ? (
              <p>
                Descuento: −{money(done.discount)}
                {done.discount_reason ? ` (${done.discount_reason})` : ""}
              </p>
            ) : null}
            {/*
              EL DESGLOSE QUE IMPRIMIRÁ EL TICKET, no uno recalculado aquí. Si
              esta pantalla dividiera el total por su cuenta, el operador podría
              leer en voz alta una cifra distinta de la del papel que entrega.
            */}
            {/*
              Con guarda, igual que la previsualización. El servidor manda `tax`
              en toda venta nueva, pero una pantalla que revienta con
              `undefined` deja al operador sin el resumen de una venta que YA se
              cobró — y eso es peor que no enseñar el desglose.
            */}
            {done.tax ? (
              <>
                <p>{done.tax.base_label}: {money(done.tax.taxable_amount)}</p>
                {done.tax.tax_treatment === "taxed" ? (
                  <p>{done.tax.tax_label}: {money(done.tax.tax_amount)}</p>
                ) : null}
              </>
            ) : null}
            <p className="text-foreground">Total: {money(done.total)}</p>
            <p className="pt-2">
              Medio de pago:{" "}
              {context.payment_methods.find((m) => m.value === done.payment_method)?.label ??
                done.payment_method}
            </p>
            {/* Cash and change ONLY when cash was involved — a card sale has
                no change, and printing a zero would imply otherwise. */}
            {done.amount_received !== null ? (
              <>
                <p>Efectivo recibido: {money(done.amount_received)}</p>
                <p className="text-foreground">Vuelto: {money(done.change_amount ?? "0")}</p>
              </>
            ) : null}
            {done.payment_reference ? <p>Referencia: {done.payment_reference}</p> : null}
            {/* Null unless this operator may see earnings. */}
            {done.commission ? (
              <p className="pt-2 text-muted">Comisión: {money(done.commission)}</p>
            ) : null}
          </div>
          {/*
            NOTE-NOT-SUBSTITUTE: la nota de venta no reemplaza a la boleta o
            factura. Si la venta no tiene comprobante en el sistema, quien cobra
            lo lee aquí, antes de entregar nada. El texto es del servidor.
          */}
          <ReceiptCoverageNotice coverage={done.receipt_coverage} />

          {printError ? (
            <p className="rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">
              {printError}
            </p>
          ) : null}

          {/* El ticket lo imprime la tienda: si el local tiene impresora
              propia, la venta ya dejó su trabajo en la cola. */}
          <PosPrintNotice job={done.print_job} onRetry={(id) => void handleRetryPrint(id)} />

          {/*
            FISCAL-ANNUL-01 · PR-4: imprimir no es entregar. Quien está en el mostrador dice, con un
            toque, si el comprobante llegó al cliente: esa entrega es la que cierra la baja.
          */}
          {isFiscalReceipt && done.document_number ? (
            <PosDeliveryConfirm orderId={done.order_id} documentNumber={done.document_number} />
          ) : null}

          {/*
            EL COMPROBANTE REAL, no una nota interna disfrazada. Para factura y
            boleta se muestra el FiscalDocument tal como está —tipo, serie y
            correlativo, ambiente, estado— con el mismo panel que usa la ficha
            del pedido: firmar, descargar XML/PDF y, para la factura, enviar.
            La boleta se informa por el Resumen Diario, nunca sola. Nada aquí
            afirma aceptación sin CDR: el estado lo pone el backend.
          */}
          {isFiscalReceipt ? (
            <div className="text-left">
              <FiscalDocumentPanel
                orderId={done.order_id}
                isPaid
                receiptType={done.receipt_type}
                canIssue={canIssueFiscal}
              />
            </div>
          ) : null}

          {/*
            Imprimir va primero y destacado: en mostrador, con el cliente
            delante, es lo siguiente que ocurre siempre. Sólo para la nota
            interna: un comprobante electrónico se imprime desde su panel, y
            crear una nota interna para «imprimir» una factura sería crear un
            segundo documento que nadie pidió.
          */}
          {done.receipt_type === "sales_note" ? (
            <div className="flex flex-wrap justify-center gap-3">
              <button
                type="button"
                onClick={() => void handlePrint("ticket")}
                disabled={printing !== null}
                className="rounded-lg bg-foreground px-4 py-2 text-sm font-semibold text-background transition hover:bg-foreground/90 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {printing === "ticket" ? "Preparando…" : "Imprimir ticket"}
              </button>
              <button
                type="button"
                onClick={() => void handlePrint("a4")}
                disabled={printing !== null}
                className="rounded-lg border border-bd-border px-4 py-2 text-sm text-foreground transition hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {printing === "a4" ? "Generando…" : "PDF A4"}
              </button>
            </div>
          ) : null}

          <div className="flex flex-wrap justify-center gap-3">
            <button
              type="button"
              onClick={() => {
                setDone(null);
                setPrintError(null);
                setTimeout(focusScan, 0);
              }}
              className={internalPrimaryButtonClass}
            >
              Nueva venta
            </button>
            <Link
              href={`/admin/orders/${done.order_id}`}
              className={internalButtonClass}
            >
              Ver pedido y documentos
            </Link>
          </div>
        </div>
      </AdminShell>
    );
  }

  return (
    <AdminShell user={ctx.user} dashboard={ctx.dashboard} onSelectCompany={ctx.selectCompany}>
      <div className="space-y-5">
        <PageHeader
          eyebrow="Ventas"
          title="Punto de venta"
          description="Escanea productos, confirma cliente y medio de pago, y cobra con el total calculado por el servidor."
          actions={
            <>
              <label className="flex items-center gap-2 text-xs font-semibold text-muted">
                <span>Sucursal</span>
                <select
                  value={branch ?? ""}
                  onChange={(e) => setBranch(e.target.value ? Number(e.target.value) : null)}
                  className="rounded-lg border border-bd-border bg-background px-3 py-2 text-sm text-foreground outline-none focus:border-foreground/30"
                >
                  <option value="">Selecciona…</option>
                  {context.branches.map((b) => (
                    <option key={b.id} value={b.id}>{b.name}</option>
                  ))}
                </select>
              </label>
              <span className="text-xs text-muted">Vendedor: {context.seller.username}</span>
            </>
          }
        />
        {inFlight.mark && inFlight.state && (
          <PosInFlightNotice
            mark={inFlight.mark}
            state={inFlight.state}
            onRecheck={() => void inFlight.recheck()}
            onDecideNotCharged={() => void inFlight.decideNotCharged()}
            onAcknowledge={inFlight.acknowledge}
          />
        )}
        {/* POS-SVC-01. Selling products and taking a device in for service are
            two screens of the same till, not two lines of one basket. */}
        {serviceSlug ? <PosModeSwitch mode={mode} onChange={setMode} capabilities={capabilities} /> : null}

        {branch === null ? (
          <p className="rounded-xl border border-warning-border bg-warning-surface px-5 py-4 text-sm text-warning">
            Selecciona la sucursal desde la que vas a vender. El stock se descuenta de
            esa sucursal y de ninguna otra.
          </p>
        ) : null}

        {basketSize || customer || receiptType ? <PosSaleSteps steps={steps} onGo={goStep} /> : null}

        <div className="grid gap-4 lg:grid-cols-[1fr_22rem]">
          {/* --- entrada --------------------------------------------- */}
          <div className="space-y-4">
            <section className="rounded-xl border border-bd-border bg-surface p-4 sm:p-5">
              <label
                className="mb-1.5 block text-[11px] font-semibold uppercase tracking-widest text-muted"
                htmlFor="pos-scan"
              >
                Escanear código
              </label>
              <input
                id="pos-scan"
                ref={scanRef}
                autoFocus
                autoComplete="off"
                disabled={branch === null}
                className={`${FIELD} font-mono text-base`}
                placeholder="Escanea o escribe el código y pulsa Enter"
                value={scan}
                onChange={(e) => {
                  rhythmChanged(scanRhythm.current, e.target.value);
                  setScan(e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void handleScan(scan);
                    return;
                  }
                  if (e.key === "Escape") {
                    resetRhythm(scanRhythm.current);
                    setScan("");
                    return;
                  }
                  rhythmKey(scanRhythm.current, e.key, performance.now());
                }}
              />
              {unitToConfirm ? (
                <div className="mt-3">
                  <UnitConfirmation
                    unit={unitToConfirm.unit}
                    onConfirm={() => {
                      addUnit(unitToConfirm.unit, unitToConfirm.product, "manual");
                      setUnitToConfirm(null);
                      scanRef.current?.focus();
                    }}
                    onReject={() => {
                      setUnitToConfirm(null);
                      scanRef.current?.focus();
                    }}
                  />
                </div>
              ) : null}

            {feedback ? (
              <p
                className={`rounded-lg px-4 py-2.5 text-sm ${
                  feedback.kind === "ok"
                    ? "border border-success-border bg-success-surface text-success"
                    : feedback.kind === "warn"
                      ? "border border-warning-border bg-warning-surface text-warning"
                      : "border border-danger-border bg-danger-surface text-danger"
                }`}
                role="status"
                aria-live="polite"
              >
                {feedback.text}
              </p>
            ) : null}
            {onOrderOffer ? (
              <div className="mt-2">
                <PosOnOrderOffer
                  product={onOrderOffer}
                  onAdd={(p) => { addOnOrder(p); focusScan(); }}
                  onDismiss={() => setOnOrderOffer(null)}
                />
              </div>
            ) : null}
            </section>

            <div>
              <label
                className="mb-1.5 block text-[11px] font-semibold uppercase tracking-widest text-muted"
                htmlFor="pos-search"
              >
                Buscar producto
              </label>
              <input
                id="pos-search"
                autoComplete="off"
                disabled={branch === null}
                className={FIELD}
                placeholder="Por nombre o código"
                value={term}
                onChange={(e) => setTerm(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    setTerm("");
                    focusScan();
                  }
                }}
              />
            </div>

            {combos.length && lines.length === 0 ? (
              <div className="space-y-2">
                <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                  Combos disponibles
                </p>
                {combos.map((combo) => (
                  <button
                    key={combo.id}
                    type="button"
                    disabled={combo.available_sets < 1}
                    onClick={() => {
                      // Adds the REAL components. The same promotion engine
                      // then detects them — there is no second discount path.
                      setLines(
                        combo.components.map((c) => ({
                          product: c.product_id,
                          name: c.product_name,
                          price: c.price,
                          quantity: c.quantity,
                          available: c.available,
                          // Un componente con serie se identifica igual: el combo
                          // llena la cesta, no dice qué equipo sale.
                          isSerialized: Boolean(c.is_serialized),
                          requiresImei: Boolean(c.requires_imei),
                          units: [],
                        })),
                      );
                      focusScan();
                    }}
                    className="flex w-full min-w-0 items-start justify-between gap-3 rounded-xl border border-bd-border bg-surface px-4 py-3 text-left text-sm transition hover:border-foreground/25 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block break-words text-foreground">{combo.name}</span>
                      <span className="block text-[11px] text-muted">
                        {combo.components
                          .map((c) => `${c.quantity}× ${c.product_name}`)
                          .join(" + ")}
                      </span>
                    </span>
                    <span className="shrink-0 text-right">
                      <span className="block whitespace-nowrap font-mono text-foreground">
                        {money(combo.combo_amount)}
                      </span>
                      <span className="block text-[11px] text-success">
                        ahorro {money(combo.discount_amount)}
                      </span>
                      {combo.available_sets < 1 ? (
                        <span className="block text-[11px] text-danger">
                          sin stock para completarlo
                        </span>
                      ) : null}
                    </span>
                  </button>
                ))}
              </div>
            ) : null}

            {found.length ? (
              <div className="overflow-hidden rounded-xl border border-bd-border bg-surface">
                {found.map((p) => (
                  <PosProductHit
                    key={p.id}
                    product={p}
                    onAdd={(hit) => {
                      if (hit.available <= 0) {
                        setFeedback({
                          kind: "warn",
                          text: hit.on_order ? `${hit.name} sin stock aquí. Puedes agregarlo bajo pedido.` : `${hit.name} sin stock aquí.`,
                        });
                        return;
                      }
                      addProduct(hit);
                      setTerm("");
                      focusScan();
                    }}
                    onAddOnOrder={(hit) => {
                      addOnOrder(hit);
                      setTerm("");
                      focusScan();
                    }}
                  />
                ))}
              </div>
            ) : null}

            {/* POS-QUICK-ITEM-01: lo buscado no está en el catálogo → venderlo como artículo rápido, con lo escrito. */}
            {context?.can_sell_custom_lines && found.length === 0 && term.trim().length >= 3
              && searchedFor === `${branch}:${term.trim()}` ? (
              <div data-quick-item-hint className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed border-bd-border bg-surface px-4 py-3 text-sm">
                <span className="text-muted">«{term.trim()}» no está en el catálogo.</span>
                <button
                  type="button"
                  className={internalButtonClass}
                  onClick={() => {
                    setQuickStart({ description: term.trim(), nonce: Date.now() });
                    document.getElementById("pos-step-products")?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }}
                >
                  + Agregar artículo rápido
                </button>
              </div>
            ) : null}

            {/* CATALOG-REFERENCE-01 · PR F — el mismo catálogo: modelo → capacidad → color → SIM/región. */}
            <PosDevicePicker
              companyId={companyId}
              branch={branch}
              onAddProduct={(p) => { addProduct(p); focusScan(); }}
              onAddOnOrder={(p) => { addOnOrder(p); focusScan(); }}
              onReceived={(unit, product, method) => {
                // POS-ORDER-ARRIVAL-01: as the form read it — the scanner or by hand.
                addUnit(unit, product, method);
                notifyStockChanged();
              }}
              focusRequested={deviceWanted}
              onFocusHandled={onDeviceHandled}
            />
          </div>

          {/* --- carrito --------------------------------------------- */}
          <div id="pos-step-products" className="scroll-mt-24 space-y-3 rounded-xl border border-bd-border bg-surface p-5 lg:sticky lg:top-24 lg:self-start">
            <div className="flex items-baseline justify-between">
              <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                Carrito
              </p>
              {basketSize ? (
                <button
                  type="button"
                  onClick={() => {
                    if (window.confirm("¿Vaciar el carrito?")) {
                      setLines([]);
                      setCustomLines([]);
                      focusScan();
                    }
                  }}
                  className="text-[11px] text-muted transition hover:text-muted"
                >
                  Vaciar
                </button>
              ) : null}
            </div>

            {basketSize === 0 ? (
              <p className="py-8 text-center text-sm text-muted">
                Escanea un producto para empezar.
              </p>
            ) : (
              <div className="space-y-2">
                {lines.map((l) => (
                  <div key={l.product} className="rounded-lg bg-background p-3">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm text-foreground">{l.name}</p>
                        {l.onOrder ? <PosOnOrderBadge days={l.leadTimeDays} /> : null}
                      </div>
                      <button
                        type="button"
                        onClick={() => setQuantity(l.product, 0)}
                        aria-label={`Quitar ${l.name}`}
                        className="text-xs text-muted transition hover:text-danger"
                      >
                        ✕
                      </button>
                    </div>
                    <div className="mt-2 flex items-center justify-between">
                      <input
                        type="number"
                        min={1}
                        value={l.quantity}
                        aria-label={`Cantidad de ${l.name}`}
                        onChange={(e) => setQuantity(l.product, Number(e.target.value))}
                        className="w-20 rounded border border-bd-border bg-background px-2 py-1 text-sm text-foreground outline-none"
                      />
                      <span className="font-mono text-sm text-foreground">
                        {money(lineTotal(l))}
                      </span>
                    </div>
                    {l.isSerialized ? (
                      <div className="mt-2 space-y-2 border-t border-bd-border pt-2">
                        {l.units.map((picked) => (
                          <div key={picked.id} className="flex items-center justify-between gap-2 text-[11px]">
                            <span className="break-all font-mono text-foreground">{unitLabel(picked)}</span>
                            {/* INV-COM-01C: the ficha and the price of THIS device — the cost is never shown here. */}
                            {l.pricedBy === "unit" ? (
                              <span className="shrink-0 text-muted" data-unit-ficha>
                                {[
                                  picked.condition_label,
                                  picked.battery_health != null ? `batería ${picked.battery_health}%` : "",
                                  picked.cosmetic_grade ?? "",
                                ].filter(Boolean).join(" · ")}
                                {" · "}
                                <strong className="font-mono text-foreground">{unitPriceValid(picked.price) ? money(Number(picked.price)) : "sin precio"}</strong>
                              </span>
                            ) : null}
                            <span className="shrink-0 text-muted">
                              {picked.method === "manual" ? "A mano" : "Lector"}
                            </span>
                            <button
                              type="button"
                              onClick={() => setLines((prev) => withoutUnit(prev, l.product, picked.id))}
                              aria-label={`Quitar el equipo ${picked.imei || picked.serial_number}`}
                              className="shrink-0 text-muted transition hover:text-danger"
                            >
                              ✕
                            </button>
                          </div>
                        ))}
                        {l.units.length < l.quantity ? (
                          <>
                            <p className="text-[11px] text-warning">
                              Falta identificar {l.quantity - l.units.length} equipo
                              {l.quantity - l.units.length === 1 ? "" : "s"}.
                            </p>
                            <UnitEntry
                              requiresImei={l.requiresImei}
                              disabled={branch === null}
                              lookup={async (code, method) => {
                                const found = await posUnitLookup(companyId, branch as number, code, method);
                                return unitOfLine(found.unit, l);
                              }}
                              onPicked={(unit, method) => {
                                addUnit(unit, { id: l.product, name: l.name, price: l.price, available: l.available, barcode: "" }, method);
                              }}
                            />
                          </>
                        ) : null}
                      </div>
                    ) : null}
                    {canOrderOverStock ? (
                      <PosSupplyReason
                        line={l}
                        onChange={(reason) => setLines((prev) => withSupplyReason(prev, l.product, reason))}
                      />
                    ) : null}
                    {!l.onOrder && l.quantity > l.available ? (
                      <div className="mt-1.5 space-y-1">
                        <p className="text-[11px] text-warning">
                          Sólo hay {l.available} en esta sucursal.
                        </p>
                        {l.offer ? (
                          // DC3: la línea pasa ENTERA a bajo pedido; no se mezcla con el estante.
                          <button
                            type="button"
                            onClick={() => {
                              const next = lineToOnOrder(linesRef.current, l.product);
                              linesRef.current = next;
                              setLines(next);
                            }}
                            className="text-[11px] font-semibold text-warning underline underline-offset-2"
                          >
                            Pasar la línea a bajo pedido ({leadTimeText(l.offer.lead_time_days)}) · {money(l.offer.price)} c/u
                          </button>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            )}

            {/* POS-CUSTOM-01: lo que no está en el catálogo, en la misma venta. */}
            <PosCustomLines
              lines={customLines}
              onChange={setCustomLines}
              allowed={Boolean(context?.can_sell_custom_lines)}
              disabled={branch === null || charging}
              canSaveForLater={capabilities.includes("products.manage")}
              start={quickStart}
              onStarted={forgetQuickStart}
            />

            {/* --- cliente --------------------------------------------- */}
            <h3 id="pos-step-customer" className="flex scroll-mt-24 items-center gap-2 border-t border-bd-border pt-3 text-[11px] font-semibold uppercase tracking-widest text-muted">
              <span aria-hidden="true" className="flex h-5 w-5 items-center justify-center rounded-full border border-bd-border text-[10px] text-foreground">2</span>
              Cliente <span className="font-normal normal-case tracking-normal">(opcional salvo para factura)</span>
            </h3>
            <div className="pt-2">
              {customer ? (
                <div className="flex items-center justify-between rounded-lg bg-background px-3 py-2 text-sm">
                  <span className="text-foreground">{customer.display_name}</span>
                  <button
                    type="button"
                    onClick={() => setCustomer(null)}
                    className="text-xs text-muted transition hover:text-danger"
                  >
                    Quitar
                  </button>
                </div>
              ) : pickingCustomer ? (
                <div className="space-y-2">
                  <input
                    autoFocus
                    className={FIELD}
                    placeholder="Nombre, documento o teléfono"
                    value={customerTerm}
                    onChange={(e) => setCustomerTerm(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") {
                        setPickingCustomer(false);
                        setCustomerTerm("");
                        focusScan();
                      }
                    }}
                  />
                  {customerHits.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => {
                        setCustomer(c);
                        setPickingCustomer(false);
                        setCustomerTerm("");
                        focusScan();
                      }}
                      className="block w-full rounded bg-background px-3 py-2 text-left text-sm text-foreground transition hover:bg-foreground/[0.05]"
                    >
                      {c.display_name}
                      {c.document_number ? (
                        <span className="ml-2 font-mono text-[11px] text-muted">
                          {c.document_number}
                        </span>
                      ) : null}
                    </button>
                  ))}
                  <div className="flex gap-3 text-xs">
                    <button
                      type="button"
                      onClick={() => {
                        setPickingCustomer(false);
                        setCustomerTerm("");
                        focusScan();
                      }}
                      className="text-muted transition hover:text-muted"
                    >
                      Cancelar
                    </button>
                    {context.can_manage_customers ? (
                      <button
                        type="button"
                        onClick={() => setCreatingCustomer(true)}
                        className="text-muted underline underline-offset-2 transition hover:text-foreground"
                      >
                        Nuevo cliente
                      </button>
                    ) : null}
                  </div>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setPickingCustomer(true)}
                  className="w-full rounded-xl border border-dashed border-bd-border px-3 py-2.5 text-sm text-muted transition hover:border-foreground/25 hover:text-foreground"
                >
                  Buscar cliente (opcional)
                </button>
              )}
              {receiptType === "factura" && customer?.document_type !== "ruc" ? (
                <p role="alert" className="mt-2 text-xs text-warning">La factura necesita un cliente con RUC.</p>
              ) : null}
            </div>

            {/* --- vendedor -------------------------------------------- */}
            <div className="border-t border-bd-border pt-3">
              <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-widest text-muted">
                Vendedor
              </p>
              {context.can_assign_seller && context.sellers.length ? (
                <select
                  value={seller ?? ""}
                  onChange={(e) => setSeller(e.target.value ? Number(e.target.value) : null)}
                  className={FIELD}
                >
                  {context.sellers.map((sl) => (
                    <option key={sl.id} value={sl.id}>
                      {sl.name}
                    </option>
                  ))}
                </select>
              ) : (
                // Read-only when the operator may not reassign: offering a
                // control the backend would refuse is worse than not offering it.
                <p className="text-sm text-foreground">{context.seller.name}</p>
              )}
            </div>


            <h3 id="pos-step-payment" className="flex scroll-mt-24 items-center gap-2 border-t border-bd-border pt-3 text-[11px] font-semibold uppercase tracking-widest text-muted">
              <span aria-hidden="true" className="flex h-5 w-5 items-center justify-center rounded-full border border-bd-border text-[10px] text-foreground">3</span>
              Forma de pago
            </h3>
            <div className="pt-2">
              <label
                className="mb-1.5 block text-[11px] font-semibold uppercase tracking-widest text-muted"
                htmlFor="pos-payment"
              >
                Medio de pago
              </label>
              <select
                id="pos-payment"
                value={payment}
                onChange={(e) => setPayment(e.target.value)}
                className={FIELD}
              >
                {context.payment_methods.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </div>

            {/* --- efectivo -------------------------------------------- */}
            {isCash ? (
              <div className="border-t border-bd-border pt-3">
                <label
                  className="mb-1.5 block text-[11px] font-semibold uppercase tracking-widest text-muted"
                  htmlFor="pos-received"
                >
                  Efectivo recibido
                </label>
                <input
                  id="pos-received"
                  type="number"
                  min={0}
                  step="0.01"
                  className={FIELD}
                  value={received}
                  onChange={(e) => setReceived(e.target.value)}
                />
                <div className="mt-2 flex flex-wrap gap-2">
                  {/* Calculated from THIS total, not a hardcoded ladder of
                      amounts that only suits one price range. */}
                  {cashSuggestions(total).map((amount) => (
                    <button
                      key={amount}
                      type="button"
                      onClick={() => setReceived(String(amount))}
                      className="rounded border border-bd-border px-2.5 py-1 text-xs text-muted transition hover:border-foreground/25 hover:text-foreground"
                    >
                      {money(amount)}
                    </button>
                  ))}
                </div>
                {change !== null && change >= 0 ? (
                  <p className="mt-2 text-sm text-muted">
                    Vuelto: <span className="text-foreground">{money(change)}</span>
                  </p>
                ) : received !== "" ? (
                  <p className="mt-2 text-sm text-warning">
                    El efectivo no alcanza para el total.
                  </p>
                ) : null}
              </div>
            ) : (
              <div className="border-t border-bd-border pt-3">
                <label
                  className="mb-1.5 block text-[11px] font-semibold uppercase tracking-widest text-muted"
                  htmlFor="pos-ref"
                >
                  Referencia del pago (opcional)
                </label>
                <input
                  id="pos-ref"
                  className={FIELD}
                  maxLength={100}
                  placeholder="N.º de operación o autorización"
                  value={paymentReference}
                  onChange={(e) => setPaymentReference(e.target.value)}
                />
              </div>
            )}

            {/* SALES-UX-02: la entrega de un equipo como parte de pago NO es un cobro todavía (TRADE-IN-01C). Se anuncia, no se habilita. */}
            <div className="rounded-lg border border-dashed border-bd-border px-3 py-2 text-xs text-muted" data-trade-in-placeholder>
              <p className="font-medium text-foreground">Equipo como parte de pago</p>
              <p>Aún no disponible: antes necesita valorización y aprobación. No se registra ningún crédito en esta venta.</p>
            </div>

            {/* --- descuento ------------------------------------------- */}
            <div className="space-y-2 border-t border-bd-border pt-3">
              <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                Descuento
              </p>
              {preview?.promotions?.length ? (
                <p className="rounded-lg border border-success-border bg-success-surface px-3 py-2 text-xs text-success">
                  Una promoción automática ya está aplicada. No se combina con
                  códigos ni descuentos manuales.
                </p>
              ) : null}
              <input
                className={FIELD}
                placeholder="Código promocional"
                value={couponCode}
                disabled={manualType !== "" || Boolean(preview?.promotions?.length)}
                onChange={(e) => setCouponCode(e.target.value)}
              />
              {context.can_apply_discount ? (
                <>
                  <div className="flex gap-2">
                    <select
                      value={manualType}
                      disabled={couponCode.trim() !== ""}
                      onChange={(e) => {
                        setManualType(e.target.value as "" | "percent" | "amount");
                        if (!e.target.value) {
                          setManualValue("");
                          setManualReason("");
                        }
                      }}
                      className={`${FIELD} flex-1`}
                    >
                      <option value="">Sin descuento manual</option>
                      <option value="percent">Porcentaje</option>
                      <option value="amount">Monto</option>
                    </select>
                    {manualType ? (
                      <input
                        type="number"
                        min={0}
                        className={`${FIELD} w-28`}
                        placeholder={manualType === "percent" ? "%" : "S/"}
                        value={manualValue}
                        onChange={(e) => setManualValue(e.target.value)}
                      />
                    ) : null}
                  </div>
                  {manualType ? (
                    <input
                      className={FIELD}
                      placeholder="Motivo del descuento (obligatorio)"
                      maxLength={200}
                      value={manualReason}
                      onChange={(e) => setManualReason(e.target.value)}
                    />
                  ) : null}
                </>
              ) : null}
              {previewError ? (
                <p className="text-xs text-danger">{previewError}</p>
              ) : null}
            </div>

            <div className="space-y-1 border-t border-bd-border pt-3 text-sm">
              <div className="flex justify-between text-muted">
                <span>Subtotal</span>
                <span className="font-mono">{money(preview && previewFor === currentInputs ? Number(preview.subtotal) : subtotal)}</span>
              </div>
              {/* A promotion is NAMED, because an unexplained reduction on a
                  till display is something an operator cannot answer for. */}
              {preview?.promotions?.length
                ? preview.promotions.map((p) => (
                    <div key={p.id} className="flex justify-between text-success">
                      <span>
                        ✓ {p.name}
                        {p.applications > 1 ? ` ×${p.applications}` : ""}
                      </span>
                      <span className="font-mono">−{money(p.discount_amount)}</span>
                    </div>
                  ))
                : discount > 0 ? (
                    <div className="flex justify-between text-success">
                      <span>
                        Descuento
                        {preview?.discount_source === "coupon" ? " (cupón)" : ""}
                      </span>
                      <span className="font-mono">−{money(discount)}</span>
                    </div>
                  ) : null}
              {/*
                El desglose lo manda el servidor con la previsualización, del
                MISMO cálculo que hará la venta. Si el cliente pregunta cuánto
                es de IGV antes de pagar, la respuesta ya está en pantalla y es
                la que va a salir impresa.
              */}
              {preview?.tax ? (
                <>
                  <div className="flex justify-between text-muted">
                    <span>{preview.tax.base_label}</span>
                    <span className="font-mono">{money(preview.tax.taxable_amount)}</span>
                  </div>
                  {preview.tax.tax_treatment === "taxed" ? (
                    <div className="flex justify-between text-muted">
                      <span>{preview.tax.tax_label}</span>
                      <span className="font-mono">{money(preview.tax.tax_amount)}</span>
                    </div>
                  ) : null}
                </>
              ) : null}
              <div className="flex items-baseline justify-between pt-1">
                <span className="text-xs text-muted">
                  {units} unidad{units === 1 ? "" : "es"}
                </span>
                <span className="font-display text-2xl text-foreground">{money(total)}</span>
              </div>
              {preview?.commission ? (
                <p className="pt-1 text-right text-[11px] text-muted">
                  Comisión estimada: {money(preview.commission.amount)}
                </p>
              ) : null}
            </div>

            <h3 id="pos-step-receipt" className="flex scroll-mt-24 items-center gap-2 border-t border-bd-border pt-3 text-[11px] font-semibold uppercase tracking-widest text-muted">
              <span aria-hidden="true" className="flex h-5 w-5 items-center justify-center rounded-full border border-bd-border text-[10px] text-foreground">4</span>
              Comprobante
            </h3>
            <PosReceiptSelector options={context.receipt_options ?? []} branch={branch}
              value={receiptType} onChange={setReceiptType} disabled={charging} />

            <h3 id="pos-step-review" className="flex scroll-mt-24 items-center gap-2 border-t border-bd-border pt-3 text-[11px] font-semibold uppercase tracking-widest text-muted">
              <span aria-hidden="true" className="flex h-5 w-5 items-center justify-center rounded-full border border-bd-border text-[10px] text-foreground">5</span>
              Revisar y cobrar
            </h3>
            <PosReviewPanel
              lines={lines}
              preview={preview !== null && previewFor === currentInputs ? preview : null}
              error={previewError}
              customerName={customer?.display_name ?? null}
              sellerName={context.sellers.find((sl) => sl.id === seller)?.name ?? context.seller.name}
              paymentLabel={context.payment_methods.find((m) => m.value === payment)?.label ?? payment}
              received={isCash ? received : null}
              document={(() => {
                const option = (context.receipt_options ?? []).find((o) => o.value === receiptType);
                return option ? { value: option.value, label: option.label, environment: option.environment } : null;
              })()}
            />

            <div className="border-t border-bd-border pt-3">
              <label
                className="mb-1.5 block text-[11px] font-semibold uppercase tracking-widest text-muted"
                htmlFor="pos-notes"
              >
                Observaciones (opcional)
              </label>
              <textarea
                id="pos-notes"
                rows={2}
                maxLength={1000}
                className={FIELD}
                placeholder="Nota interna sobre esta venta"
                value={saleNotes}
                onChange={(e) => setSaleNotes(e.target.value)}
              />
              <p className="mt-1 text-[11px] text-muted">
                Sobre esta venta, no sobre el cliente. Sólo control interno.
              </p>
            </div>

            <label className="flex items-start gap-2 border-t border-bd-border pt-3 text-xs text-muted">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={terms}
                disabled={charging}
                onChange={(e) => setTerms(e.target.checked)}
              />
              <span>
                Confirmo que informé al cliente las condiciones de venta y la
                política de garantía, y que fueron aceptadas.
              </span>
            </label>
            {needsRealConfirmation && chosenReceipt ? (
              <RealEmissionConfirm option={chosenReceipt} branch={branch} checked={realConfirmed} disabled={charging}
                onChange={setRealConfirmed} />
            ) : null}

            <button
              type="button"
              disabled={
                charging ||
                basketSize === 0 ||
                branch === null ||
                !terms ||
                (needsRealConfirmation && !realConfirmedNow) ||
                unitsMissing > 0 ||
                unpriced > 0 ||
                reasonsMissing > 0 ||
                previewError !== null ||
                previewStale ||
                inFlight.blocking ||
                (isCash && (received === "" || Number(received) < total))
              }
              onClick={() => void charge()}
              className={`w-full ${internalPrimaryButtonClass} py-3.5 disabled:bg-transparent disabled:text-muted`}
            >
              {charging ? "Cobrando…" : "Cobrar"}
            </button>
            <p className="text-center text-[11px] text-muted">
              El precio, el descuento y el total los calcula el servidor.
            </p>
          </div>
        </div>
      </div>
      {basketSize > 0 ? (
        <>
          {/* SALES-UX-02: en un móvil la revisión queda lejos del escáner; esta barra siempre dice cuánto es y lleva a ella. */}
          <div className="h-16 lg:hidden" aria-hidden="true" />
          <div data-pos-mobile-bar className="fixed inset-x-0 bottom-0 z-30 border-t border-bd-border bg-surface/95 px-4 pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-2 backdrop-blur lg:hidden">
            <div className="mx-auto flex max-w-3xl items-center justify-between gap-3">
              <div>
                <p className="text-[11px] text-muted">{units} unidad{units === 1 ? "" : "es"}</p>
                <p className="font-display text-lg leading-tight text-foreground">
                  {preview !== null && previewFor === currentInputs ? money(total) : previewError ? "—" : "Calculando…"}
                </p>
              </div>
              <button type="button" onClick={() => goStep("review")} className={internalPrimaryButtonClass}>
                Ir a revisar
              </button>
            </div>
          </div>
        </>
      ) : null}
      {creatingCustomer ? (
        <PosNewCustomerDialog
          companyId={companyId}
          onClose={() => { setCreatingCustomer(false); focusScan(); }}
          onCreated={(created, duplicates) => {
            setCustomer(created);
            setCreatingCustomer(false);
            setPickingCustomer(false);
            setCustomerTerm("");
            if (duplicates.length) {
              setFeedback({
                kind: "warn",
                text: `Cliente registrado. Ojo: ${duplicates.length === 1 ? "ya hay otro" : `ya hay ${duplicates.length} más`} con el mismo teléfono o correo (${duplicates.map((d) => d.display_name).join(", ")}). Revisa que no sea un duplicado.`,
              });
            }
            focusScan();
          }}
        />
      ) : null}
    </AdminShell>
  );
}

export default function PosPage() {
  // NAV-SALES-01: the menu opens the till with `?panel=equipo`, also while it is already open (same route, the page
  // stays mounted). Each arrival at that address is one request; once handled the parameter leaves the address, so
  // the same entry clicked again is a new one.
  const device = useMenuRequest(readDevicePanel, "/admin/sales/pos");
  return (
    <>
      <AddressQuery onChange={device.onQuery} />
      <InternalControlGuard>
        {(ctx) => (
          <PosContent
            ctx={ctx}
            deviceRequest={device.request}
            deviceWanted={device.pending !== null}
            onDeviceHandled={device.done}
          />
        )}
      </InternalControlGuard>
    </>
  );
}
