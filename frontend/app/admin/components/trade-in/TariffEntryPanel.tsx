"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — la ficha de un equipo del tarifario: precio en vigor, cambio pendiente,
 * historial de versiones (nada se reescribe) y lo que se puede hacer AHORA según `actions` del servidor (§4, §8.1).
 * Un botón que el servidor no ofrece no se dibuja; uno que sí, lo vuelve a decidir el servidor al pulsarlo.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { formatAdminDate } from "../../../lib/admin";
import {
  WARNING_LABELS,
  copyTariffEntry,
  decideTariffVersion,
  deviceName,
  errorField,
  errorMessage,
  fetchTariffEntry,
  formatMoney,
  formatWindow,
  proposeTariffPrice,
  setTariffEntryActive,
  type TariffDetail,
  type TariffTerms,
  type TariffVersion,
  type VersionDecision,
} from "../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../internal-ui";
import { TariffTermsFields, emptyTerms } from "./TariffTermsFields";
import { Badge, DecisionForm, ErrorNotice, SuccessNotice, VersionStatusBadge, fieldClass, labelClass } from "./trade-in-ui";

/**
 * D1 — this device into another configuration (another capacity, SIM or region): a NEW entry whose first price, copied
 * from the latest approved one, waits for an approver.
 */
function CopyEntryForm({ entry, onDone, onCancel }: {
  entry: TariffDetail;
  onDone: (message: string) => void;
  onCancel: () => void;
}) {
  const [words, setWords] = useState({ capacity: entry.capacity, sim: entry.sim, region: entry.region, reason: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await copyTariffEntry(entry.id, words);
      onDone("Equipo duplicado en otra configuración: su primer precio queda pendiente de aprobación.");
    } catch (err) {
      setError(errorMessage(err, "No se pudo duplicar el equipo."));
    } finally {
      setBusy(false);
    }
  }
  const field = (key: "capacity" | "sim" | "region" | "reason", label: string) => (
    <div>
      <label htmlFor={`tariff-copy-${entry.id}-${key}`} className={labelClass}>{label}</label>
      <input id={`tariff-copy-${entry.id}-${key}`} value={words[key]} maxLength={key === "reason" ? 300 : 40}
        onChange={(e) => setWords({ ...words, [key]: e.target.value })} className={fieldClass} />
    </div>
  );
  return (
    <form onSubmit={submit} noValidate className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <p className="text-sm font-semibold text-foreground">Duplicar en otra configuración</p>
      <div className="grid gap-3 sm:grid-cols-3">
        {field("capacity", "Capacidad")}
        {field("sim", "SIM")}
        {field("region", "Región")}
      </div>
      {field("reason", "Motivo")}
      <ErrorNotice message={error} />
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Duplicar</button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}

type Open = null | "propose" | "approve" | "reject" | "withdraw" | "deactivate" | "reactivate" | "copy";

function termsFrom(version: TariffVersion | null): TariffTerms {
  if (!version) return emptyTerms();
  return {
    ...emptyTerms(),
    base_reception_value: version.base_reception_value,
    max_reception_value: version.max_reception_value,
    refurbishment_cost: version.refurbishment_cost ?? "",
    resale_value: version.resale_value ?? "",
    target_margin: version.target_margin ?? "",
    // The end of the price in force carries over: leaving it empty would make the new price open-ended (and ask
    // for approval as a longer validity) without anybody meaning it. The start stays empty: «from today».
    valid_until: version.valid_until ?? "",
  };
}

function ProposeForm({ entry, onDone, onCancel }: {
  entry: TariffDetail;
  onDone: (message: string, updated?: TariffDetail) => void;
  onCancel: () => void;
}) {
  const [terms, setTerms] = useState<TariffTerms>(() => termsFrom(entry.current));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setField("");
    try {
      const result = await proposeTariffPrice(entry.id, terms);
      const version = result.version;
      const message = version.status === "pending"
        ? `Queda pendiente de aprobación: ${version.approval_reasons.map((r) => r.label).join(" · ") || "lo decide quien aprueba"}.`
        : `Aprobado por la política de la empresa: vale desde ${version.valid_from}.`;
      onDone(message, result.entry);
    } catch (err) {
      setError(errorMessage(err, "No se pudo proponer el precio."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <p className="text-sm font-semibold text-foreground">Nuevo precio</p>
      <TariffTermsFields terms={terms} onChange={setTerms} invalidField={field} today={entry.today} />
      <ErrorNotice message={error} />
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Enviar propuesta</button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}

function VersionHistory({ versions }: { versions: TariffVersion[] }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
      <table className="w-full min-w-[860px] text-left text-sm">
        <caption className="sr-only">Historial de versiones</caption>
        <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
          <tr>
            <th scope="col" className="px-3 py-2">Versión</th>
            <th scope="col" className="px-3 py-2">Estado</th>
            <th scope="col" className="px-3 py-2 text-right">Base</th>
            <th scope="col" className="px-3 py-2 text-right">Máximo</th>
            <th scope="col" className="px-3 py-2">Vigencia</th>
            <th scope="col" className="px-3 py-2">Propuso</th>
            <th scope="col" className="px-3 py-2">Decidió</th>
            <th scope="col" className="px-3 py-2">Motivo y nota</th>
          </tr>
        </thead>
        <tbody>
          {versions.map((v) => (
            <tr key={v.id} className="border-b border-bd-border/60 align-top last:border-0">
              <td className="px-3 py-2 font-semibold">v{v.number}
                <span className="block text-xs font-normal text-muted">{v.source === "import" ? "Excel" : "Panel"}</span>
              </td>
              <td className="px-3 py-2"><VersionStatusBadge status={v.status} label={v.status_label} /></td>
              <td className="px-3 py-2 text-right tabular-nums">{formatMoney(v.base_reception_value, v.currency)}</td>
              <td className="px-3 py-2 text-right tabular-nums">{formatMoney(v.max_reception_value, v.currency)}</td>
              <td className="px-3 py-2 tabular-nums">{formatWindow(v.valid_from, v.valid_until)}</td>
              <td className="px-3 py-2">{v.proposed_by || "—"}
                {v.proposed_at ? <span className="block text-xs text-muted">{formatAdminDate(v.proposed_at)}</span> : null}
              </td>
              <td className="px-3 py-2">{v.decided_by || "—"}
                {v.decided_at ? <span className="block text-xs text-muted">{formatAdminDate(v.decided_at)}</span> : null}
                {v.approval_kind === "self" ? <span className="block text-xs text-muted">Aprobación propia</span> : null}
                {v.approval_kind === "policy" ? <span className="block text-xs text-muted">Por la política</span> : null}
              </td>
              <td className="px-3 py-2 text-xs text-muted">
                {v.reason || "—"}
                {v.decision_note ? <span className="block">Nota: {v.decision_note}</span> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function TariffEntryPanel({ entryId, onChanged, onClose }: {
  entryId: number;
  onChanged: () => void;
  onClose: () => void;
}) {
  const [entry, setEntry] = useState<TariffDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [open, setOpen] = useState<Open>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  const load = useCallback(async () => {
    try {
      setEntry(await fetchTariffEntry(entryId));
      setError(null);
    } catch (err) {
      setError(errorMessage(err, "No se pudo cargar el equipo del tarifario."));
    }
  }, [entryId]);

  useEffect(() => {
    // Another entry is another mount (the list keys this panel by id): nothing to reset here.
    let cancelled = false;
    fetchTariffEntry(entryId)
      .then((data) => { if (!cancelled) { setEntry(data); setError(null); } })
      .catch((err) => { if (!cancelled) setError(errorMessage(err, "No se pudo cargar el equipo del tarifario.")); });
    return () => { cancelled = true; };
  }, [entryId]);

  useEffect(() => {
    if (entry) heading.current?.focus();
  }, [entry?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  /** After a write: show what the server answered, or read the card again when it answered only a part. */
  async function settle(message: string, updated?: TariffDetail | { id: number }) {
    setOpen(null);
    setNotice(message);
    if (updated && "versions" in updated) setEntry(updated);
    else await load();
    onChanged();
  }

  async function decide(decision: VersionDecision, note: string) {
    const pending = entry?.pending;
    if (!pending) return;
    const result = await decideTariffVersion(pending.id, decision, note);
    const label = { approve: "Cambio aprobado.", reject: "Cambio rechazado.", withdraw: "Cambio retirado." }[decision];
    await settle(label, result.entry);
  }

  async function toggle(active: boolean, reason: string) {
    if (!entry) return;
    const updated = await setTariffEntryActive(entry.id, active, reason);
    await settle(active ? "Equipo reactivado." : "Equipo desactivado: no se valoriza hasta reactivarlo.", updated);
  }

  if (error && !entry) return <ErrorNotice message={error} />;
  if (!entry) return <p className="text-sm text-muted">Cargando la ficha…</p>;

  const { actions, current, pending } = entry;
  const internal = current ?? pending;
  const of = current ? "" : ", del cambio pendiente";

  return (
    <section aria-labelledby={`tariff-entry-${entry.id}`} className="space-y-5 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={`tariff-entry-${entry.id}`} ref={heading} tabIndex={-1} className="text-lg font-bold text-foreground outline-none">
            {entry.brand} {entry.model_name}
          </h2>
          <p className="text-sm text-muted">{deviceName(entry) || "Sin capacidad, SIM ni región"}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {!entry.is_active ? <Badge tone="muted">Desactivado</Badge> : null}
            {pending ? <Badge tone="warning">Pendiente de aprobación</Badge> : null}
            {!current ? <Badge tone="danger">Sin precio en vigor</Badge> : null}
            {entry.product_model_name ? <Badge>Catálogo: {entry.product_model_name}</Badge> : null}
          </div>
          {!entry.is_active && entry.deactivation_reason ? (
            <p className="mt-2 text-xs text-muted">Desactivado: {entry.deactivation_reason}{entry.deactivated_by ? ` · ${entry.deactivated_by}` : ""}</p>
          ) : null}
        </div>
        <button type="button" onClick={onClose} className={internalButtonClass}>Cerrar ficha</button>
      </div>

      <SuccessNotice message={notice} />

      <dl className="grid gap-3 text-sm sm:grid-cols-3">
        <div><dt className="text-xs text-muted">Valor base en vigor</dt>
          <dd className="font-semibold tabular-nums">{current ? formatMoney(current.base_reception_value, current.currency) : "—"}</dd></div>
        <div><dt className="text-xs text-muted">Máximo autorizado</dt>
          <dd className="font-semibold tabular-nums">{current ? formatMoney(current.max_reception_value, current.currency) : "—"}</dd></div>
        <div><dt className="text-xs text-muted">Vigencia</dt>
          <dd className="tabular-nums">{current ? formatWindow(current.valid_from, current.valid_until) : "—"}</dd></div>
        {internal ? (
          <>
            <div><dt className="text-xs text-muted">Reacondicionamiento (interno{of})</dt>
              <dd className="tabular-nums">{formatMoney(internal.refurbishment_cost, internal.currency)}</dd></div>
            <div><dt className="text-xs text-muted">Reventa estimada (interno{of})</dt>
              <dd className="tabular-nums">{formatMoney(internal.resale_value, internal.currency)}</dd></div>
            <div><dt className="text-xs text-muted">Margen buscado (interno{of})</dt>
              <dd className="tabular-nums">{formatMoney(internal.target_margin, internal.currency)}</dd></div>
          </>
        ) : null}
      </dl>

      {pending ? (
        <div className="space-y-2 rounded-lg border border-warning-border bg-warning-surface p-4 text-sm">
          <p className="font-semibold text-foreground">
            Cambio pendiente · v{pending.number}: base {formatMoney(pending.base_reception_value, pending.currency)}, máximo{" "}
            {formatMoney(pending.max_reception_value, pending.currency)}, {formatWindow(pending.valid_from, pending.valid_until)}
          </p>
          <p className="text-muted">Propuesto por {pending.proposed_by || "—"}{pending.reason ? ` · ${pending.reason}` : ""}</p>
          {pending.approval_reasons.length ? (
            <ul className="list-disc pl-5">
              {pending.approval_reasons.map((reason) => <li key={reason.code}>{reason.label}</li>)}
            </ul>
          ) : null}
          {pending.warnings.map((code) => <p key={code} className="text-foreground">{WARNING_LABELS[code] ?? code}</p>)}
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        {actions.propose ? (
          <button type="button" aria-expanded={open === "propose"} onClick={() => setOpen(open === "propose" ? null : "propose")}
            className={internalPrimaryButtonClass}>Proponer precio</button>
        ) : null}
        {actions.approve ? (
          <button type="button" aria-expanded={open === "approve"} onClick={() => setOpen("approve")} className={internalPrimaryButtonClass}>Aprobar</button>
        ) : null}
        {actions.reject ? (
          <button type="button" aria-expanded={open === "reject"} onClick={() => setOpen("reject")} className={internalButtonClass}>Rechazar</button>
        ) : null}
        {actions.withdraw ? (
          <button type="button" aria-expanded={open === "withdraw"} onClick={() => setOpen("withdraw")} className={internalButtonClass}>Retirar</button>
        ) : null}
        {actions.deactivate ? (
          <button type="button" aria-expanded={open === "deactivate"} onClick={() => setOpen("deactivate")} className={internalButtonClass}>Desactivar</button>
        ) : null}
        {actions.reactivate ? (
          <button type="button" aria-expanded={open === "reactivate"} onClick={() => setOpen("reactivate")} className={internalButtonClass}>Reactivar</button>
        ) : null}
        {actions.propose && current ? (
          <button type="button" aria-expanded={open === "copy"} onClick={() => setOpen(open === "copy" ? null : "copy")}
            className={internalButtonClass}>Duplicar en otra configuración</button>
        ) : null}
      </div>

      {open === "propose" ? (
        <ProposeForm entry={entry} onDone={(message, updated) => void settle(message, updated)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "copy" ? (
        <CopyEntryForm entry={entry} onDone={(message) => void settle(message)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "approve" ? (
        <DecisionForm confirmLabel="Confirmar aprobación" noteLabel="Nota de la aprobación"
          onSubmit={(note) => decide("approve", note)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "reject" ? (
        <DecisionForm confirmLabel="Confirmar rechazo" noteLabel="Motivo del rechazo" required danger
          requiredMessage="Indica por qué se rechaza el cambio."
          onSubmit={(note) => decide("reject", note)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "withdraw" ? (
        <DecisionForm confirmLabel="Confirmar retiro" noteLabel="Nota del retiro (opcional)"
          onSubmit={(note) => decide("withdraw", note)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "deactivate" ? (
        <DecisionForm confirmLabel="Confirmar desactivación" noteLabel="Motivo de la desactivación" required danger
          requiredMessage="Indica por qué se desactiva."
          onSubmit={(reason) => toggle(false, reason)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "reactivate" ? (
        <DecisionForm confirmLabel="Confirmar reactivación" noteLabel="Motivo de la reactivación" required
          requiredMessage="Indica por qué se reactiva."
          onSubmit={(reason) => toggle(true, reason)} onCancel={() => setOpen(null)} />
      ) : null}

      <div className="space-y-2">
        <h3 className="text-sm font-semibold text-foreground">Historial de versiones</h3>
        <VersionHistory versions={entry.versions} />
      </div>
    </section>
  );
}
