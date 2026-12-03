"use client";

import { useEffect } from "react";
import { SALES_NOTE_NOTICE } from "../../../lib/inventory";

/**
 * Una opción del selector. `enabled`, `disabled_code` y `disabled_reason` son
 * opcionales para tolerar un contexto anterior al contrato de ERP-FISCAL-6:
 * sin ellos, la opción se considera habilitada donde `branches` la liste.
 */
export type ReceiptOption = {
  value: string;
  label: string;
  branches: number[];
  enabled?: boolean;
  disabled_code?: string;
  disabled_reason?: string;
  /** C3 — el ambiente SUNAT que el servidor operaría («beta» o «production»). Sin él no se emite (C3b). */
  environment?: string;
  /** C3b — quién emite, para confirmar expresamente una emisión real. */
  issuer?: { legal_name: string; tax_id: string };
  /** C3b — la serie que usaría cada sucursal (clave: id de sucursal), para la misma confirmación. */
  series?: Record<string, string>;
};

/**
 * C3b (owner decision 2026-11-30) — a fiscal option that would issue a REAL receipt (PRODUCCIÓN) is confirmed
 * expressly before charging; the server refuses it otherwise (409 `production_confirmation_required`).
 */
export function needsRealEmissionConfirmation(option?: { value: string; environment?: string } | null): boolean {
  return Boolean(option && option.value !== "sales_note" && option.environment === "production");
}

type ConfirmedOption = { label: string; issuer?: { legal_name: string; tax_id: string }; series?: Record<string, string> };

/**
 * The words of that confirmation (owner D1): the document and its series, the environment, and who issues it
 * (razón social and RUC). `branch` picks the series of the branch that sells.
 */
/** Whether the confirmation has what D1 asks to show: issuer, RUC and the series of the selling branch. */
export function realEmissionComplete(option: ConfirmedOption, branch?: number | null): boolean {
  return Boolean(option.issuer?.legal_name && option.issuer.tax_id && branch != null && option.series?.[String(branch)]);
}

export function realEmissionText(option: ConfirmedOption, branch?: number | null): string {
  const noun = option.label.split(" · ")[0].toLowerCase();
  const series = branch != null ? option.series?.[String(branch)] : undefined;
  const issuer = option.issuer?.legal_name
    ? ` a nombre de ${option.issuer.legal_name}${option.issuer.tax_id ? `, RUC ${option.issuer.tax_id}` : ""}`
    : "";
  return `Confirmo la emisión REAL ante SUNAT (PRODUCCIÓN) de esta ${noun}${series ? `, serie ${series},` : ""}${issuer}. Gasta un correlativo real y no se deshace.`;
}

/** The checkbox of that confirmation, shared by the till and «Convertir en venta». */
export function RealEmissionConfirm({ option, branch, checked, onChange, disabled = false }: {
  option: ConfirmedOption; branch?: number | null;
  checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean;
}) {
  const complete = realEmissionComplete(option, branch);
  return (
    <label data-testid="real-emission-confirm"
      className="flex items-start gap-2 rounded-lg border border-warning-border bg-warning-surface p-3 text-xs text-foreground">
      <input type="checkbox" className="mt-0.5" checked={checked && complete} disabled={disabled || !complete}
        onChange={(event) => onChange(event.target.checked)} />
      <span>
        {complete
          ? realEmissionText(option, branch)
          : "Emisión REAL ante SUNAT (PRODUCCIÓN): faltan los datos del emisor o la serie para confirmarla. Espera a que se actualicen o vuelve a abrir la pantalla."}
      </span>
    </label>
  );
}

/** SUNAT-PROD-C3 — the badge of an electronic receipt, by the environment the server operates. */
export function fiscalBadge(environment?: string): string {
  if (environment === 'production') return 'Comprobante electrónico · SUNAT';
  if (environment === 'production_unavailable') return 'Producción elegida, no disponible';
  return 'Comprobante electrónico · BETA';
}

/**
 * C3b — a fiscal option relabelled for the environment the server says it operates NOW (after a 409
 * `environment_changed`), so nothing on screen keeps saying BETA when the next click issues in production. The
 * label is rebuilt with the server's own pattern: «<noun> electrónica» in production, «… · BETA» in tests.
 */
export function withEnvironment<T extends { value: string; label: string; environment?: string }>(
  option: T, environment: string,
): T {
  if (option.value === "sales_note") return option;
  const noun = option.label.split(" · ")[0];
  const relabelled = { ...option, environment, label: environment === "production" ? noun : `${noun} · BETA` };
  if (option.environment === environment) return relabelled;
  // Another environment: the issuer and the series read for the old one are not this one's (re-review of #476).
  // They are dropped until the fresh options arrive, so a real emission cannot be confirmed on stale data.
  const { issuer: _issuer, series: _series, ...rest } = relabelled as T & { issuer?: unknown; series?: unknown };
  void _issuer; void _series;
  return rest as T;
}

/**
 * ¿Se puede elegir ESTA opción para ESTA sucursal?
 *
 * Dos condiciones, y las dos las dicta el backend: la opción está habilitada en
 * algún sitio y esta sucursal está entre los sitios. Una serie que existe en
 * otra sucursal no habilita la actual. Esto no es autoridad —el servidor vuelve
 * a decidir al cobrar—, es no ofrecer lo que va a devolver un error.
 */
export function isSelectable(option: ReceiptOption, branch: number | null): boolean {
  return option.enabled !== false && branch !== null && option.branches.includes(branch);
}

function unavailabilityReason(option: ReceiptOption, branch: number | null): string {
  if (option.enabled === false) return option.disabled_reason || "No disponible.";
  if (branch === null) return "Selecciona una sucursal.";
  return "No disponible en esta sucursal.";
}

/**
 * SALES-UX-02 — what KIND of document the operator is about to hand over, said out loud. An internal note must
 * never read as a tax receipt, and a tax receipt must say it is still BETA while SUNAT production is off — and
 * must not say BETA once the server operates production (C3).
 */
function DocumentNature({ value, options }: { value: string; options: ReceiptOption[] }) {
  const fiscal = options.filter((option) => option.value !== 'sales_note');
  const fiscalOff = fiscal.length > 0 && fiscal.every((option) => option.disabled_code === 'FISCAL_DISABLED');
  const production = fiscal.some((option) => option.environment === 'production');
  const productionUnavailable = fiscal.some((option) => option.environment === 'production_unavailable');
  if (value === 'sales_note') {
    return (
      <div role="note" data-document-kind="internal" className="mt-3 rounded-lg border border-bd-border bg-background p-3 text-xs text-muted">
        <span className="mb-1 inline-block rounded bg-warning-surface px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide text-warning">
          Interno · no fiscal
        </span>
        <p>{SALES_NOTE_NOTICE}</p>
        {fiscalOff || fiscal.length === 0 ? (
          <p data-testid="pos-receipt-external" className="mt-2 font-medium text-warning">
            La facturación electrónica del sistema no está disponible aquí: al cobrar, emite la boleta o factura
            por SUNAT (SOL u otro medio).
          </p>
        ) : null}
      </div>
    );
  }
  if (value) {
    return (
      <div role="note" data-document-kind="fiscal" className="mt-3 rounded-lg border border-bd-border bg-background p-3 text-xs text-muted">
        <span className="mb-1 inline-block rounded bg-info-surface px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide text-info">
          {fiscalBadge(production ? 'production' : 'beta')}
        </span>
        <p>
          {production
            ? 'Comprobante real ante SUNAT: se firma con validez tributaria y su número no se recupera. '
            : 'Solo BETA: se prepara y firma el documento; enviar y consultar la aceptación son pasos posteriores. '}
          Factura requiere un cliente con RUC. Un descuento se declara en el comprobante.
        </p>
      </div>
    );
  }
  return (
    <div role="note" data-document-kind="none" className="mt-3 rounded-lg border border-bd-border bg-background p-3 text-xs text-muted">
      <ul className="space-y-1">
        <li><span className="font-medium text-foreground">Nota de venta interna:</span> registro de la venta en la tienda; no es comprobante de pago.</li>
        <li>
          <span className="font-medium text-foreground">Boleta y factura electrónicas{fiscalOff ? ': no operativas' : fiscal.length === 0 ? ': no disponibles' : ''}:</span>{' '}
          {fiscalOff ? 'la emisión electrónica está apagada en este servidor.'
            : fiscal.length === 0 ? 'no disponibles para tu cuenta.'
              : production ? 'comprobantes fiscales con validez ante SUNAT.'
                : productionUnavailable ? 'producción elegida, no disponible ahora.' : 'comprobantes fiscales (hoy en BETA).'}
        </li>
      </ul>
    </div>
  );
}

export function PosReceiptSelector({ options, branch, value, onChange, disabled = false }: {
  options: ReceiptOption[]; branch: number | null; value: string;
  onChange: (value: string) => void; disabled?: boolean;
}) {
  // Si lo elegido deja de poder elegirse —cambió la sucursal, llegó otro
  // contexto—, se suelta. Un comprobante que esta sucursal no puede emitir no
  // puede quedarse marcado esperando a que el servidor lo rechace.
  useEffect(() => {
    if (!value) return;
    const stillValid = options.some((option) => option.value === value && isSelectable(option, branch));
    if (!stillValid) onChange("");
  }, [value, branch, options, onChange]);

  const unavailable = options.filter((option) => !isSelectable(option, branch));

  return (
    <div>
      <label className="block text-xs text-muted">
        Tipo de comprobante
        <select className="mt-2 w-full rounded-lg border border-bd-border bg-surface p-2 text-foreground"
          value={value} onChange={(event) => onChange(event.target.value)} disabled={disabled}>
          <option value="">Selecciona un documento</option>
          {options.map((option) => {
            const selectable = isSelectable(option, branch);
            return (
              <option key={option.value} value={option.value} disabled={!selectable}>
                {selectable ? option.label : `${option.label} — no disponible`}
              </option>
            );
          })}
        </select>
      </label>
      {unavailable.length ? (
        <ul className="mt-2 space-y-1 text-xs text-warning" aria-label="Documentos no disponibles">
          {unavailable.map((option) => (
            <li key={option.value}>
              <span className="font-medium">{option.label}:</span> {unavailabilityReason(option, branch)}
            </li>
          ))}
        </ul>
      ) : null}
      <DocumentNature value={value} options={options} />
    </div>
  );
}
