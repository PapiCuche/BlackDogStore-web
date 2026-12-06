"use client";

/**
 * Paso 1 · Identificación (docs/adr-trade-in-valuation.md §8 punto 4.1).
 *
 * La sucursal, el equipo del tarifario (selector o búsqueda), su IMEI o su serie y el propósito. Al continuar se
 * registra la comprobación del equipo (los identificadores viajan una vez: el servidor guarda sólo un resumen con
 * clave y los últimos 4) y se abre la evaluación. Lo escrito se olvida en cuanto el servidor lo recibe.
 */
import { useEffect, useState } from "react";
import { IMEI_PROBLEM_TEXT, imeiProblem, serialProblem } from "../../../lib/trade-in-identifiers";
import { explainError, type Explained } from "../../../lib/trade-in-assessment-flow";
import {
  closeCheck,
  createAssessment,
  createCheck,
  type Assessment,
  type AssessmentContext,
  type DeviceCheck,
  type TariffChoice,
} from "../../../lib/trade-in-assessment-api";
import { searchQuoteProducts, type QuoteProductHit } from "../../../lib/sales-quotes-api";
import { formatMoney } from "../../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { DecisionForm, fieldClass, labelClass } from "../trade-in-ui";
import { ExplainedNotice, IdentifierField } from "./assessment-ui";
import { TariffDevicePicker, TariffSearch, choiceWords } from "./TariffDevicePicker";

type Purpose = "valuation_only" | "trade_towards";

export function IdentifyStep({
  context, check, onOpened, onCheck, onClosed,
}: {
  context: AssessmentContext;
  /** The check taken up was closed here: the wizard starts over. */
  onClosed?: () => void;
  /** A check registered in an earlier try whose assessment did not open: it is not registered twice. */
  check: DeviceCheck | null;
  onCheck: (check: DeviceCheck) => void;
  onOpened: (assessment: Assessment) => void;
}) {
  const [branch, setBranch] = useState<number | "">(context.default_branch ?? (context.branches.length === 1 ? context.branches[0].id : ""));
  const [mode, setMode] = useState<"picker" | "search">(context.can.use_catalog ? "picker" : "search");
  const [entry, setEntry] = useState<TariffChoice | null>(null);
  const [noImei, setNoImei] = useState(false);
  const [imei, setImei] = useState("");
  const [imei2, setImei2] = useState("");
  const [serial, setSerial] = useState("");
  const [confirmedInvalid, setConfirmedInvalid] = useState(false);
  const [purpose, setPurpose] = useState<Purpose>("valuation_only");
  const [productTerm, setProductTerm] = useState("");
  const [products, setProducts] = useState<QuoteProductHit[]>([]);
  const [product, setProduct] = useState<QuoteProductHit | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [explained, setExplained] = useState<Explained | null>(null);
  const [closing, setClosing] = useState(false);

  const imeiText = imeiProblem(imei);
  const imei2Text = imeiProblem(imei2);
  const serialText = serialProblem(serial);
  const badCheckDigit = !noImei && (imeiText === "check_digit" || imei2Text === "check_digit");

  const productBranch = check ? check.branch : branch;
  const searchingProducts = purpose === "trade_towards" && typeof productBranch === "number" && productTerm.trim().length >= 2;
  useEffect(() => {
    if (!searchingProducts) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      searchQuoteProducts(productBranch as number, productTerm.trim())
        .then((data) => { if (!cancelled) setProducts(data.results); })
        .catch(() => { if (!cancelled) setProducts([]); });
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [searchingProducts, productBranch, productTerm]);

  function firstProblem(): string {
    const target = purpose === "trade_towards" && !product ? "Elige el producto que compra el cliente." : "";
    if (check) return entry ? target : "Elige el equipo del tarifario.";
    if (branch === "") return "Elige la sucursal.";
    if (!entry) return "Elige el equipo del tarifario.";
    if (noImei) {
      if (!serial) return "Un equipo sin IMEI se identifica por su número de serie.";
      if (serialText) return serialText;
    } else {
      if (!imei) return "Escribe o escanea el IMEI (o marca que el equipo no tiene IMEI).";
      if (imeiText && imeiText !== "check_digit") return `IMEI 1: ${IMEI_PROBLEM_TEXT[imeiText]}`;
      if (imei2Text && imei2Text !== "check_digit") return `IMEI 2: ${IMEI_PROBLEM_TEXT[imei2Text]}`;
      if (imei2 && imei2 === imei) return "El IMEI 2 no puede ser igual al IMEI 1.";
      if (serial && serialText) return serialText;
      if (badCheckDigit && !confirmedInvalid) return "Confirma que el IMEI está bien escrito o corrígelo.";
    }
    return target;
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const found = firstProblem();
    setProblem(found || null);
    setExplained(null);
    if (found || !entry) return;
    setBusy(true);
    try {
      let registered = check;
      if (!registered) {
        registered = await createCheck({
          branch: branch as number, has_imei: !noImei,
          ...(noImei ? { serial } : { imei, ...(imei2 ? { imei2 } : {}), ...(serial ? { serial } : {}) }),
        });
        // The identifiers have reached the server, which keeps only a keyed digest and the last four: forget them.
        setImei("");
        setImei2("");
        setSerial("");
        onCheck(registered);
      }
      const opened = await createAssessment({
        device_check: registered.id, tariff_entry: entry.id, purpose,
        target_product: purpose === "trade_towards" ? product?.id ?? null : null,
      });
      onOpened(opened);
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-6">
      {!check ? (
        <div>
          <label htmlFor="tradein-branch" className={labelClass}>Sucursal donde se evalúa *</label>
          <select id="tradein-branch" value={branch} onChange={(event) => setBranch(event.target.value ? Number(event.target.value) : "")}
            className={fieldClass}>
            <option value="">Elige la sucursal</option>
            {context.branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
        </div>
      ) : (
        <div className="space-y-2 rounded-lg border border-bd-border bg-background px-4 py-3 text-sm">
          <p>{`Equipo registrado en ${check.branch_name}: ${check.has_imei ? `IMEI ${check.imei}` : `serie ${check.serial}`}. Elige su equipo del tarifario para abrir la evaluación, o cierra la comprobación si el cliente no sigue.`}</p>
          {check.actions.close && !closing ? (
            <button type="button" className={internalButtonClass} onClick={() => setClosing(true)}>Cerrar la comprobación</button>
          ) : null}
          {closing ? (
            <DecisionForm confirmLabel="Cerrar la comprobación" noteLabel="Motivo del cierre (sin identificadores)" required danger
              onSubmit={async (reason) => {
                onCheck(await closeCheck(check.id, reason));
                setClosing(false);
                onClosed?.();
              }}
              onCancel={() => setClosing(false)} />
          ) : null}
        </div>
      )}

      <section aria-labelledby="tradein-device" className="space-y-3">
        <h3 id="tradein-device" className="text-sm font-semibold text-foreground">Equipo</h3>
        {context.can.use_catalog ? (
          <div role="radiogroup" aria-label="Cómo elegir el equipo" className="flex flex-wrap gap-2">
            {(["picker", "search"] as const).map((value) => (
              <label key={value} className={`inline-flex min-h-11 cursor-pointer items-center rounded-lg border px-3 py-2 text-sm has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-foreground/30 ${mode === value ? "border-foreground font-semibold" : "border-bd-border"}`}>
                <input type="radio" className="sr-only" name="tradein-mode" checked={mode === value}
                  onChange={() => { setMode(value); setEntry(null); }} />
                {value === "picker" ? "Selector de equipos" : "Buscar en el tarifario"}
              </label>
            ))}
          </div>
        ) : null}
        {mode === "picker" && context.can.use_catalog ? (
          <TariffDevicePicker chosen={entry} onChoose={setEntry} canManageTariff={context.can.manage_tariff} />
        ) : (
          <TariffSearch chosen={entry} onChoose={setEntry} />
        )}
        {entry && mode === "search" ? <p role="status" className="text-sm text-success">{`Elegido: ${choiceWords(entry)}`}</p> : null}
      </section>

      {!check ? (
        <section aria-labelledby="tradein-identity" className="space-y-3">
          <h3 id="tradein-identity" className="text-sm font-semibold text-foreground">IMEI o número de serie</h3>
          <label className="flex min-h-11 items-center gap-2 text-sm">
            <input type="checkbox" checked={noImei} onChange={(event) => { setNoImei(event.target.checked); setConfirmedInvalid(false); }} />
            El equipo no tiene IMEI (portátil, tableta sólo Wi-Fi)
          </label>
          <div className="grid gap-3 sm:grid-cols-2">
            {!noImei ? (
              <>
                <IdentifierField id="tradein-imei" label="IMEI 1" kind="imei" value={imei} onChange={setImei} required
                  problem={imeiText ? IMEI_PROBLEM_TEXT[imeiText] : ""} hint="Con el lector o a mano. Fuera del campo se ven sólo los últimos 4." />
                <IdentifierField id="tradein-imei2" label="IMEI 2 (doble SIM)" kind="imei" value={imei2} onChange={setImei2}
                  problem={imei2Text ? IMEI_PROBLEM_TEXT[imei2Text] : ""} hint="Si el equipo tiene dos, también se verifica." />
              </>
            ) : null}
            <IdentifierField id="tradein-serial" label={noImei ? "Número de serie" : "Número de serie (opcional)"} kind="serial"
              value={serial} onChange={setSerial} required={noImei} problem={serialText} />
          </div>
          {badCheckDigit ? (
            <label className="flex items-start gap-2 rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-sm">
              <input type="checkbox" className="mt-1" checked={confirmedInvalid} onChange={(event) => setConfirmedInvalid(event.target.checked)} />
              <span>Lo revisé: el equipo muestra este IMEI. Se registra tal cual y el equipo queda NO APTO PARA RECEPCIÓN.</span>
            </label>
          ) : null}
        </section>
      ) : null}

      <fieldset className="space-y-3">
        <legend className="text-sm font-semibold text-foreground">Propósito</legend>
        <label className="flex min-h-11 items-center gap-2 text-sm">
          <input type="radio" name="tradein-purpose" checked={purpose === "valuation_only"} onChange={() => setPurpose("valuation_only")} />
          Sólo valorización: cuánto pagaría la empresa y hasta cuándo
        </label>
        <label className="flex min-h-11 items-center gap-2 text-sm">
          <input type="radio" name="tradein-purpose" checked={purpose === "trade_towards"} disabled={!context.can.choose_target}
            onChange={() => setPurpose("trade_towards")} />
          Parte de pago hacia otro equipo
        </label>
        {!context.can.choose_target ? (
          <p className="text-xs text-muted">Elegir el equipo que compra el cliente pide el permiso de elaborar cotizaciones de venta.</p>
        ) : null}
        {purpose === "trade_towards" ? (
          <div className="space-y-2">
            <label htmlFor="tradein-target" className={labelClass}>Producto que compra el cliente</label>
            <input id="tradein-target" type="search" value={productTerm} onChange={(event) => setProductTerm(event.target.value)}
              disabled={productBranch === ""} placeholder={productBranch === "" ? "Elige antes la sucursal" : "Nombre o código"} className={fieldClass} />
            {product ? (
              <p className="text-sm">{`Elegido: ${product.name} (${formatMoney(product.price)}, precio de hoy en caja)`}
                <button type="button" className={`${internalButtonClass} ml-2`} onClick={() => setProduct(null)}>Quitar</button>
              </p>
            ) : null}
            {searchingProducts && !product && products.length ? (
              <ul className="divide-y divide-bd-border rounded-lg border border-bd-border bg-background" aria-label="Productos">
                {products.map((hit) => (
                  <li key={hit.id}>
                    <button type="button" disabled={hit.priced_by === "unit"}
                      onClick={() => { setProduct(hit); setProductTerm(""); }}
                      className="flex min-h-11 w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-foreground/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30 disabled:cursor-not-allowed disabled:opacity-50">
                      <span>{hit.name}</span>
                      <span className="text-xs text-muted">{hit.priced_by === "unit" ? "Se cotiza por equipo: no se elige aquí" : formatMoney(hit.price)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}
      </fieldset>

      {problem ? <p role="alert" className="text-sm text-danger">{problem}</p> : null}
      <ExplainedNotice explained={explained} />
      <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>
        {check ? "Abrir la evaluación" : "Registrar el equipo y continuar"}
      </button>
    </form>
  );
}
