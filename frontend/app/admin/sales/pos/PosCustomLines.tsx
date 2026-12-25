"use client";

/**
 * POS-CUSTOM-01 + POS-QUICK-ITEM-01 — «+ Agregar artículo rápido» (docs/adr-pos-custom-lines.md §9).
 *
 * Cualquier accesorio, equipo, repuesto, servicio u otro artículo que el catálogo todavía no tiene, en pocos pasos:
 * tipo, descripción, cantidad y precio. No crea ficha, foto, categoría, variante ni publicación.
 *
 * Lo que el catálogo no tiene, escrito por quien cobra y sumado a la misma venta. Se cobra con el mismo
 * comprobante y el mismo total que el resto de la cesta, pero nunca descuenta ni crea stock, y un producto
 * físico no se da por entregado al cobrar: la entrega se registra después en el pedido. Sólo aparece con el
 * permiso `sales.pos.custom_lines`; el servidor lo vuelve a decidir.
 */

import { useEffect, useId, useState } from "react";
import { browserPosPrefill, sweepPosPrefill } from "../../../lib/pos-prefill";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../../components/internal-ui";
import {
  CUSTOM_DESCRIPTION_MAX, CUSTOM_LINES_MAX, CUSTOM_NOTE_MAX, CUSTOM_REFERENCE_MAX, DEVICE_REASON_MIN, QUICK_CATEGORIES,
  categoryLabel, customAvailabilityLabel, customLineProblem, customLineTotal, customUnitLabel, emptyCustomLine,
  kindOf, stashForLater, type CustomLineDraft,
} from "../../lib/pos-custom-lines";

function money(value: number) {
  return value.toLocaleString("es-PE", { style: "currency", currency: "PEN" });
}

function CustomLineForm({ initial, editingExisting, onSave, onCancel }: {
  initial: CustomLineDraft;
  editingExisting: boolean;
  onSave: (line: CustomLineDraft) => void;
  onCancel: () => void;
}) {
  const [line, setLine] = useState<CustomLineDraft>(initial);
  const [tried, setTried] = useState(false);
  const id = useId();
  const problem = customLineProblem(line);
  const set = (patch: Partial<CustomLineDraft>) => setLine((current) => ({ ...current, ...patch }));

  return (
    <form
      aria-label="Artículo rápido"
      className="space-y-3 rounded-lg border border-bd-border bg-background p-3"
      onSubmit={(event) => {
        event.preventDefault();
        setTried(true);
        if (!problem) onSave(line);
      }}
    >
      <fieldset>
        <legend className="mb-1 text-[11px] font-semibold text-muted">Tipo de artículo</legend>
        <div className="flex flex-wrap gap-2">
          {QUICK_CATEGORIES.map((option) => (
            <label key={option.value} className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-bd-border px-3 py-2 text-sm text-foreground has-[:checked]:border-foreground/40 has-[:checked]:bg-foreground/[0.04]">
              <input
                type="radio"
                name={`${id}-category`}
                checked={line.category === option.value}
                onChange={() => set({ category: option.value, kind: kindOf(option.value) })}
              />
              {option.label}
            </label>
          ))}
        </div>
      </fieldset>

      <label className="block space-y-1">
        <span className="text-[11px] font-semibold text-muted">Descripción (va en el comprobante)</span>
        <textarea
          required
          rows={2}
          maxLength={CUSTOM_DESCRIPTION_MAX}
          value={line.description}
          onChange={(event) => set({ description: event.target.value })}
          className={internalInputClass}
          autoFocus
          placeholder={line.kind === "good" ? "Ej.: Cargador 20 W, funda silicona, batería compatible" : "Ej.: Instalación de mica, configuración"}
        />
        <span className="block text-right text-[10px] text-muted">{line.description.length}/{CUSTOM_DESCRIPTION_MAX}</span>
      </label>

      <div className="grid grid-cols-2 gap-2">
        <label className="block space-y-1">
          <span className="text-[11px] font-semibold text-muted">Cantidad</span>
          <input
            inputMode="numeric"
            value={line.quantity}
            onChange={(event) => set({ quantity: event.target.value })}
            className={internalInputClass}
          />
        </label>
        <label className="block space-y-1">
          <span className="text-[11px] font-semibold text-muted">Precio unitario con IGV</span>
          <input
            inputMode="decimal"
            value={line.unitPrice}
            onChange={(event) => set({ unitPrice: event.target.value })}
            className={internalInputClass}
            placeholder="0.00"
          />
        </label>
      </div>

      <dl className="grid grid-cols-2 gap-2 text-[11px]">
        <div>
          <dt className="text-muted">Unidad</dt>
          <dd className="text-foreground">{customUnitLabel(line.kind)}</dd>
        </div>
        <div>
          <dt className="text-muted">Tratamiento tributario</dt>
          <dd className="text-foreground">Gravado con IGV</dd>
        </div>
      </dl>

      {line.kind === "good" ? (
        <fieldset className="space-y-1">
          <legend className="text-[11px] font-semibold text-muted">Entrega</legend>
          {(["to_deliver", "on_order"] as const).map((availability) => (
            <label key={availability} className="flex items-center gap-2 text-sm text-foreground">
              <input
                type="radio"
                name={`${id}-availability`}
                checked={line.availability === availability}
                onChange={() => set({ availability })}
              />
              {customAvailabilityLabel(availability)}
            </label>
          ))}
          <p className="text-[11px] text-muted">
            La venta queda con entrega pendiente: regístrala en el pedido cuando el cliente se lo lleve.
          </p>
          {line.category === "device" ? (
            <p role="note" className="rounded-lg border border-warning-border bg-warning-surface px-2 py-1.5 text-[11px] text-warning">
              Un equipo de la tienda se ingresa primero en inventario (con su IMEI o serie) y se vende desde el
              catálogo. Usa el artículo rápido sólo para un equipo que no entra al stock, e indica el motivo.
            </p>
          ) : (
            <p className="text-[11px] text-muted">
              ¿Es un equipo con IMEI o serie? Ingrésalo primero en inventario y véndelo desde el catálogo.
            </p>
          )}
        </fieldset>
      ) : null}

      <label className="block space-y-1">
        <span className="text-[11px] font-semibold text-muted">
          {line.category === "device"
            ? `Motivo por el que no entra al inventario (obligatorio, ${DEVICE_REASON_MIN}+ caracteres)`
            : "Observaciones internas (no van en el comprobante)"}
        </span>
        <input
          maxLength={CUSTOM_NOTE_MAX}
          value={line.note}
          onChange={(event) => set({ note: event.target.value })}
          className={internalInputClass}
        />
      </label>
      <label className="block space-y-1">
        <span className="text-[11px] font-semibold text-muted">Referencia de pedido o compra especial (opcional)</span>
        <input
          maxLength={CUSTOM_REFERENCE_MAX}
          value={line.reference}
          onChange={(event) => set({ reference: event.target.value })}
          className={internalInputClass}
        />
      </label>

      <p className="text-[11px] text-muted">
        ¿Descuento? Usa el descuento de la venta, que pide su permiso y su motivo.
      </p>
      {tried && problem ? <p role="alert" className="text-[11px] text-danger">{problem}</p> : null}
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
        <button type="submit" className={internalPrimaryButtonClass}>
          {editingExisting ? "Guardar línea" : "Agregar a la venta"}
        </button>
      </div>
    </form>
  );
}

export function PosCustomLines({
  lines, onChange, allowed, disabled = false, canSaveForLater = false, start = null, onStarted,
}: {
  lines: CustomLineDraft[];
  onChange: (lines: CustomLineDraft[]) => void;
  /** `can_sell_custom_lines` del contexto de la caja. */
  allowed: boolean;
  disabled?: boolean;
  /** `products.manage`: ofrece «Guardar para futuras ventas» en el alta rápida que ya existe. */
  canSaveForLater?: boolean;
  /** La búsqueda no encontró nada: abre el formulario con lo buscado. `nonce` distingue dos pedidos iguales. */
  start?: { description: string; nonce: number } | null;
  /** The start was used (or refused): the caller forgets it, so a later mount never replays an old search. */
  onStarted?: (opened: boolean) => void;
}) {
  const [editing, setEditing] = useState<CustomLineDraft | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const full = lines.length >= CUSTOM_LINES_MAX;
  useEffect(() => {
    if (!start) return;
    const timer = setTimeout(() => {
      // Never over a line being edited, nor where no line may be added now; consumed either way.
      const open = allowed && !disabled && !full && editing === null;
      if (open) setEditing(emptyCustomLine("good", "accessory", start.description));
      else if (editing !== null) setNotice("Termina o cancela la línea que estás editando para agregar otra.");
      onStarted?.(open);
    }, 0);
    return () => clearTimeout(timer);
  }, [start, allowed, disabled, full, editing, onStarted]);
  if (!allowed && lines.length === 0) return null;

  return (
    <div className="space-y-2" data-custom-lines>
      {notice ? <p role="status" className="text-[11px] text-warning">{notice}</p> : null}
      {lines.map((line) =>
        editing?.key === line.key ? null : (
          <div key={line.key} className="rounded-lg bg-background p-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="break-words text-sm text-foreground">{line.description}</p>
                <p className="text-[11px] text-muted">
                  Artículo rápido · {categoryLabel(line.category)}
                  {line.kind === "good" ? ` · ${customAvailabilityLabel(line.availability)}` : ""}
                </p>
                {canSaveForLater && line.kind !== "service" ? (
                  <button
                    type="button"
                    onClick={() => {
                      // The text waits in this browser under a one-use key; the URL carries only the key.
                      const token = typeof crypto !== "undefined" && "randomUUID" in crypto
                        ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
                      sweepPosPrefill();
                      const href = stashForLater(line, browserPosPrefill, token);
                      // `window.open` with noopener returns null by design: no success check here.
                      if (href) window.open(href, "_blank", "noopener");
                      else setNotice("Este navegador no permitió preparar el registro. Abre «Registrar artículo» desde Productos.");
                    }}
                    className="block text-left text-[11px] text-muted underline underline-offset-2 hover:text-foreground"
                  >
                    Guardar para futuras ventas
                  </button>
                ) : null}
              </div>
              <div className="flex shrink-0 gap-2">
                <button
                  type="button"
                  onClick={() => setEditing(line)}
                  aria-label={`Editar ${line.description}`}
                  disabled={disabled}
                  className="text-xs text-muted transition hover:text-foreground"
                >
                  Editar
                </button>
                <button
                  type="button"
                  onClick={() => onChange(lines.filter((other) => other.key !== line.key))}
                  aria-label={`Quitar ${line.description}`}
                  disabled={disabled}
                  className="text-xs text-muted transition hover:text-danger"
                >
                  ✕
                </button>
              </div>
            </div>
            <div className="mt-2 flex items-center justify-between text-sm">
              <span className="text-muted">{line.quantity} × {money(Number(line.unitPrice))}</span>
              <span className="font-mono text-foreground">{money(customLineTotal(line))}</span>
            </div>
          </div>
        ),
      )}

      {editing ? (
        <CustomLineForm
          key={editing.key}
          initial={editing}
          editingExisting={lines.some((line) => line.key === editing.key)}
          onCancel={() => setEditing(null)}
          onSave={(saved) => {
            const exists = lines.some((line) => line.key === saved.key);
            onChange(exists ? lines.map((line) => (line.key === saved.key ? saved : line)) : [...lines, saved]);
            setEditing(null);
          }}
        />
      ) : allowed ? (
        <button
          type="button"
          disabled={disabled || full}
          onClick={() => setEditing(emptyCustomLine("good", "accessory"))}
          className={`${internalButtonClass} w-full`}
        >
          {full ? `Máximo ${CUSTOM_LINES_MAX} artículos rápidos` : "+ Agregar artículo rápido"}
        </button>
      ) : null}
    </div>
  );
}
