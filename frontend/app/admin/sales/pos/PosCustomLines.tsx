"use client";

/**
 * POS-CUSTOM-01 — «Agregar producto o servicio personalizado» (docs/adr-pos-custom-lines.md).
 *
 * Lo que el catálogo no tiene, escrito por quien cobra y sumado a la misma venta. Se cobra con el mismo
 * comprobante y el mismo total que el resto de la cesta, pero nunca descuenta ni crea stock, y un producto
 * físico no se da por entregado al cobrar: la entrega se registra después en el pedido. Sólo aparece con el
 * permiso `sales.pos.custom_lines`; el servidor lo vuelve a decidir.
 */

import { useId, useState } from "react";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../../components/internal-ui";
import {
  CUSTOM_DESCRIPTION_MAX, CUSTOM_LINES_MAX, CUSTOM_NOTE_MAX, CUSTOM_REFERENCE_MAX, customAvailabilityLabel,
  customKindLabel, customLineProblem, customLineTotal, customUnitLabel, emptyCustomLine,
  type CustomLineDraft, type CustomLineKind,
} from "../../lib/pos-custom-lines";

function money(value: number) {
  return value.toLocaleString("es-PE", { style: "currency", currency: "PEN" });
}

function CustomLineForm({ initial, onSave, onCancel }: {
  initial: CustomLineDraft;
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
      aria-label="Producto o servicio personalizado"
      className="space-y-3 rounded-lg border border-bd-border bg-background p-3"
      onSubmit={(event) => {
        event.preventDefault();
        setTried(true);
        if (!problem) onSave(line);
      }}
    >
      <fieldset className="flex gap-2">
        <legend className="sr-only">Tipo</legend>
        {(["good", "service"] as CustomLineKind[]).map((kind) => (
          <label key={kind} className="flex flex-1 cursor-pointer items-center gap-2 rounded-lg border border-bd-border px-3 py-2 text-sm text-foreground has-[:checked]:border-foreground/40">
            <input type="radio" name={`${id}-kind`} checked={line.kind === kind} onChange={() => set({ kind })} />
            {kind === "good" ? "Producto físico" : "Servicio"}
          </label>
        ))}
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
          placeholder={line.kind === "good" ? "Ej.: Adaptador de corriente importado" : "Ej.: Configuración y migración de datos"}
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
          <p className="text-[11px] text-muted">
            ¿Es un equipo con IMEI o serie? Ingrésalo primero en inventario y véndelo desde el catálogo.
          </p>
        </fieldset>
      ) : null}

      <label className="block space-y-1">
        <span className="text-[11px] font-semibold text-muted">Observaciones internas (no van en el comprobante)</span>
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
          {initial.description ? "Guardar línea" : "Agregar a la venta"}
        </button>
      </div>
    </form>
  );
}

export function PosCustomLines({ lines, onChange, allowed, disabled = false }: {
  lines: CustomLineDraft[];
  onChange: (lines: CustomLineDraft[]) => void;
  /** `can_sell_custom_lines` del contexto de la caja. */
  allowed: boolean;
  disabled?: boolean;
}) {
  const [editing, setEditing] = useState<CustomLineDraft | null>(null);
  if (!allowed && lines.length === 0) return null;
  const full = lines.length >= CUSTOM_LINES_MAX;

  return (
    <div className="space-y-2" data-custom-lines>
      {lines.map((line) =>
        editing?.key === line.key ? null : (
          <div key={line.key} className="rounded-lg bg-background p-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="break-words text-sm text-foreground">{line.description}</p>
                <p className="text-[11px] text-muted">
                  {customKindLabel(line.kind)}
                  {line.kind === "good" ? ` · ${customAvailabilityLabel(line.availability)}` : ""}
                </p>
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
          onClick={() => setEditing(emptyCustomLine("good"))}
          className={`${internalButtonClass} w-full`}
        >
          {full ? `Máximo ${CUSTOM_LINES_MAX} líneas personalizadas` : "+ Agregar producto o servicio personalizado"}
        </button>
      ) : null}
    </div>
  );
}
