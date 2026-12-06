"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — el tarifario de parte de pago (`/admin/trade-in/tariff`, §8.1).
 *
 * Tabla con búsqueda y filtros (los aplica el servidor), insignias «Pendiente de aprobación» y «Desactivado», la
 * ficha de cada equipo con su historial, exportar e importar. Añadir e importar se ofrecen según `can` del servidor;
 * los botones de la ficha, según sus `actions`. La tabla se desplaza dentro de su contenedor, nunca la página.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  createTariffEntry,
  deviceName,
  downloadTariffExport,
  errorField,
  errorMessage,
  fetchTariff,
  formatMoney,
  formatWindow,
  saveBlob,
  type TariffFilters,
  type TariffIdentity,
  type TariffList,
  type TariffTerms,
} from "../../lib/trade-in-api";
import { FilterBar, internalButtonClass, internalPrimaryButtonClass } from "../internal-ui";
import { TariffEntryPanel } from "./TariffEntryPanel";
import { TariffBulkPanel } from "./TariffBulkPanel";
import { TariffImportPanel } from "./TariffImportPanel";
import { TariffTermsFields, emptyTerms } from "./TariffTermsFields";
import { Badge, ErrorNotice, SuccessNotice, fieldClass, labelClass } from "./trade-in-ui";

const IDENTITY_FIELDS: { key: keyof TariffIdentity; label: string; hint?: string }[] = [
  { key: "brand", label: "Marca del equipo" },
  { key: "model_name", label: "Modelo del equipo" },
  { key: "capacity", label: "Capacidad" },
  { key: "sim", label: "SIM", hint: "Vacío: la entrada vale para cualquier SIM." },
  { key: "region", label: "Región", hint: "Vacío: la entrada vale para cualquier región." },
];

function NewEntryForm({ today, onCreated, onCancel }: {
  today: string;
  onCreated: (id: number) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [identity, setIdentity] = useState<TariffIdentity>({ brand: "", model_name: "", capacity: "", sim: "", region: "" });
  const [terms, setTerms] = useState<TariffTerms>(emptyTerms);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setField("");
    try {
      const created = await createTariffEntry(identity, terms);
      onCreated(created.id);
    } catch (err) {
      setError(errorMessage(err, "No se pudo añadir el equipo."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate aria-labelledby={`${id}-title`}
      className="space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
      <div>
        <h2 id={`${id}-title`} className="text-sm font-semibold text-foreground">Añadir equipo al tarifario</h2>
        <p className="mt-1 text-xs text-muted">El primer precio de un equipo siempre espera aprobación. La identidad no cambia después.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {IDENTITY_FIELDS.map(({ key, label, hint }) => (
          <div key={key}>
            <label htmlFor={`${id}-${key}`} className={labelClass}>{label}</label>
            <input id={`${id}-${key}`} value={identity[key]}
              onChange={(event) => setIdentity({ ...identity, [key]: event.target.value })}
              aria-invalid={field === key ? "true" : undefined}
              aria-required={key === "brand" || key === "model_name" ? "true" : undefined}
              className={fieldClass} />
            {hint ? <p className="mt-1 text-[11px] text-muted">{hint}</p> : null}
          </div>
        ))}
      </div>
      <TariffTermsFields terms={terms} onChange={setTerms} invalidField={field} today={today} />
      <ErrorNotice message={error} />
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Guardar equipo</button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}

export function TariffWorkspace() {
  const [term, setTerm] = useState("");
  const [filters, setFilters] = useState<TariffFilters>({ active: "true", page: 1 });
  const [data, setData] = useState<TariffList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [panel, setPanel] = useState<null | "new" | "import" | "bulk">(null);
  // Devices chosen for an operation in bulk (D1). Kept across pages; cleared after it is applied.
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [reload, setReload] = useState(0);
  const lastOpener = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setFilters((current) => (current.q === (term.trim() || undefined) ? current : { ...current, q: term.trim() || undefined, page: 1 }));
    }, 300);
    return () => window.clearTimeout(timer);
  }, [term]);

  useEffect(() => {
    let cancelled = false;
    fetchTariff(filters)
      .then((list) => { if (!cancelled) { setData(list); setError(null); } })
      .catch((err) => { if (!cancelled) setError(errorMessage(err, "No se pudo cargar el tarifario.")); });
    return () => { cancelled = true; };
  }, [filters, reload]);

  const refresh = useCallback(() => setReload((n) => n + 1), []);

  function filter(patch: TariffFilters) {
    setFilters((current) => ({ ...current, ...patch, page: 1 }));
  }

  async function exportXlsx() {
    setError(null);
    try {
      const { blob, filename } = await downloadTariffExport(filters);
      saveBlob(blob, filename);
    } catch (err) {
      setError(errorMessage(err, "No se pudo exportar el tarifario."));
    }
  }

  const can = data?.can ?? { manage: false, approve: false };
  const pages = data ? Math.max(1, Math.ceil(data.count / data.page_size)) : 1;
  const page = filters.page ?? 1;

  return (
    <div className="space-y-5">
      <FilterBar>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className={`${labelClass} sm:col-span-2`}>
            Buscar
            <input type="search" value={term} onChange={(event) => setTerm(event.target.value)}
              placeholder="Marca, modelo, capacidad, SIM o región" className={fieldClass} />
          </label>
          <label className={labelClass}>
            Marca
            <select value={filters.brand ?? ""} onChange={(event) => filter({ brand: event.target.value || undefined })} className={fieldClass}>
              <option value="">Todas</option>
              {(data?.brands ?? []).map((brand) => <option key={brand} value={brand}>{brand}</option>)}
            </select>
          </label>
          <label className={labelClass}>
            Estado
            <select value={filters.active ?? "true"} onChange={(event) => filter({ active: event.target.value as TariffFilters["active"] })}
              className={fieldClass}>
              <option value="true">Activos</option>
              <option value="false">Desactivados</option>
              <option value="all">Todos</option>
            </select>
          </label>
          <label className="flex min-h-11 items-center gap-2 text-sm text-foreground sm:col-span-2">
            <input type="checkbox" checked={Boolean(filters.pending)} onChange={(event) => filter({ pending: event.target.checked })} />
            Sólo con cambios pendientes
          </label>
          <label className={labelClass}>
            Sin evaluaciones en
            <select value={filters.unassessed_days ?? ""} onChange={(event) => filter({ unassessed_days: Number(event.target.value) || undefined })}
              className={fieldClass}>
              <option value="">Cualquier fecha</option>
              <option value="30">30 días</option>
              <option value="90">90 días</option>
              <option value="180">180 días</option>
              <option value="365">un año</option>
            </select>
          </label>
        </div>
      </FilterBar>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted">
          {data ? `${data.count} ${data.count === 1 ? "equipo" : "equipos"} · ${data.pending_count} ${data.pending_count === 1 ? "cambio pendiente" : "cambios pendientes"} de aprobación` : ""}
        </p>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={exportXlsx} className={internalButtonClass}>Exportar a Excel</button>
          {can.manage ? (
            <>
              <button type="button" aria-expanded={panel === "bulk"} disabled={chosen.size === 0}
                onClick={() => setPanel(panel === "bulk" ? null : "bulk")} className={internalButtonClass}>
                {`Operaciones en bloque (${chosen.size})`}
              </button>
              <button type="button" aria-expanded={panel === "import"} onClick={() => setPanel(panel === "import" ? null : "import")}
                className={internalButtonClass}>Importar Excel</button>
              <button type="button" aria-expanded={panel === "new"} onClick={() => setPanel(panel === "new" ? null : "new")}
                className={internalPrimaryButtonClass}>Añadir equipo</button>
            </>
          ) : null}
        </div>
      </div>

      <SuccessNotice message={notice} />
      {panel === "import" && can.manage ? <TariffImportPanel onApplied={refresh} /> : null}
      {panel === "bulk" && can.manage && chosen.size ? (
        <TariffBulkPanel entries={[...chosen]} onClose={() => setPanel(null)}
          onApplied={() => { setChosen(new Set()); refresh(); }} />
      ) : null}
      {panel === "new" && can.manage ? (
        <NewEntryForm
          today={data?.today ?? ""}
          onCancel={() => setPanel(null)}
          onCreated={(created) => {
            setPanel(null);
            setNotice("Equipo añadido: su primer precio queda pendiente de aprobación.");
            setSelected(created);
            refresh();
          }}
        />
      ) : null}

      <ErrorNotice message={error} />

      {data === null && !error ? (
        <p className="rounded-xl border border-bd-border bg-surface px-5 py-10 text-center text-sm text-muted">Cargando el tarifario…</p>
      ) : null}
      {data && data.results.length === 0 ? (
        <p className="rounded-xl border border-bd-border bg-surface px-5 py-10 text-center text-sm text-muted">No hay equipos con estos filtros.</p>
      ) : null}

      {data && data.results.length > 0 ? (
        <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
          <table className="w-full min-w-[820px] text-left text-sm">
            <caption className="sr-only">Tarifario de parte de pago</caption>
            <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
              <tr>
                {can.manage ? <th scope="col" className="w-10 px-4 py-3"><span className="sr-only">Elegir</span></th> : null}
                <th scope="col" className="px-4 py-3">Equipo</th>
                <th scope="col" className="px-4 py-3 text-right">Valor base</th>
                <th scope="col" className="px-4 py-3 text-right">Máximo</th>
                <th scope="col" className="px-4 py-3">Vigencia</th>
                <th scope="col" className="px-4 py-3">Estado</th>
                <th scope="col" className="px-4 py-3"><span className="sr-only">Acciones</span></th>
              </tr>
            </thead>
            <tbody>
              {data.results.map((row) => (
                <tr key={row.id} className={`border-b border-bd-border/60 align-top last:border-0 ${selected === row.id ? "bg-foreground/[0.03]" : ""}`}>
                  {can.manage ? (
                    <td className="px-4 py-3">
                      <input type="checkbox" className="h-5 w-5" checked={chosen.has(row.id)}
                        aria-label={`Elegir ${row.brand} ${row.model_name} ${deviceName(row)}`}
                        onChange={(event) => setChosen((current) => {
                          const next = new Set(current);
                          if (event.target.checked) next.add(row.id); else next.delete(row.id);
                          return next;
                        })} />
                    </td>
                  ) : null}
                  <td className="px-4 py-3">
                    <span className="block text-xs text-muted">{row.brand}</span>
                    <span className="font-semibold">{row.model_name}</span>
                    <span className="block text-xs text-muted">{deviceName(row)}</span>
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">{row.current ? formatMoney(row.current.base_reception_value, row.current.currency) : "—"}</td>
                  <td className="px-4 py-3 text-right tabular-nums">{row.current ? formatMoney(row.current.max_reception_value, row.current.currency) : "—"}</td>
                  <td className="px-4 py-3 tabular-nums">{row.current ? formatWindow(row.current.valid_from, row.current.valid_until) : "—"}</td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1.5">
                      {!row.is_active ? <Badge tone="muted">Desactivado</Badge> : null}
                      {row.pending ? <Badge tone="warning">Pendiente de aprobación</Badge> : null}
                      {!row.current ? <Badge tone="danger">Sin precio en vigor</Badge> : null}
                      {row.is_active && row.current && !row.pending ? <Badge tone="success">En vigor</Badge> : null}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-right">
                    <button type="button" className={internalButtonClass}
                      aria-expanded={selected === row.id} aria-controls="tariff-entry-panel"
                      onClick={(event) => { lastOpener.current = event.currentTarget; setSelected(selected === row.id ? null : row.id); }}>
                      Ver ficha<span className="sr-only"> de {row.brand} {row.model_name} {deviceName(row)}</span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {pages > 1 ? (
        <nav aria-label="Páginas del tarifario" className="flex items-center justify-between text-sm">
          <button type="button" className={internalButtonClass} disabled={page <= 1}
            onClick={() => setFilters((c) => ({ ...c, page: page - 1 }))}>Anterior</button>
          <span className="text-muted">Página {page} de {pages}</span>
          <button type="button" className={internalButtonClass} disabled={page >= pages}
            onClick={() => setFilters((c) => ({ ...c, page: page + 1 }))}>Siguiente</button>
        </nav>
      ) : null}

      <div id="tariff-entry-panel">
        {selected !== null ? (
          <TariffEntryPanel
            key={selected}
            entryId={selected}
            onChanged={refresh}
            onClose={() => { setSelected(null); lastOpener.current?.focus(); }}
          />
        ) : null}
      </div>
    </div>
  );
}
