"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — las reglas de valorización (`/admin/trade-in/rules`, §3.2, §6, §8.2).
 *
 * Grupos y preguntas son de la empresa y se editan en vivo (entran en la versión al proponerla). Las reglas viven en
 * versiones del conjunto entero: un borrador se edita, se propone, y otra persona lo aprueba. Cada botón de una
 * versión sale de sus `actions`; crear grupos, preguntas y borradores, del `can.manage` del servidor.
 * «Probar un caso» calcula en el servidor sin guardar nada.
 */
import { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  COMBINE_LABELS,
  EFFECT_LABELS,
  INPUT_LABELS,
  MONEY_EFFECTS,
  addRule,
  createFactor,
  createFactorGroup,
  deleteRule,
  errorField,
  errorMessage,
  fetchFactorGroups,
  fetchFactors,
  fetchRuleSet,
  fetchRuleSets,
  fetchTariff,
  formatAmount,
  formatMoney,
  formatWindow,
  openRuleDraft,
  outcomeLabel,
  previewRules,
  ruleSetAction,
  updateFactor,
  updateFactorGroup,
  type Factor,
  type FactorGroup,
  type FactorInput,
  type Rule,
  type RuleEffect,
  type RuleSet,
  type RuleSetAction,
  type RuleSetDetail,
  type RulesPreview,
  type TariffRow,
} from "../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../internal-ui";
import { Badge, DecisionForm, ErrorNotice, SuccessNotice, VersionStatusBadge, fieldClass, labelClass } from "./trade-in-ui";

type Catalogue = {
  groups: FactorGroup[];
  kinds: { value: string; label: string }[];
  factors: Factor[];
  outcomes: string[];
  manage: boolean;
};

// ---------------------------------------------------------------------------
// Groups and factors
// ---------------------------------------------------------------------------

function GroupForm({ group, kinds, onSaved, onCancel }: {
  group: FactorGroup | null;
  kinds: { value: string; label: string }[];
  onSaved: (group: FactorGroup) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [name, setName] = useState(group?.name ?? "");
  const [kind, setKind] = useState(group?.kind ?? kinds[0]?.value ?? "");
  const [combine, setCombine] = useState<string>(group?.combine ?? "max");
  const [cap, setCap] = useState(group?.group_cap_percent ?? "");
  const [order, setOrder] = useState(group ? String(group.sort_order) : "");
  const [active, setActive] = useState(group?.is_active ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setField("");
    const body: Record<string, unknown> = { name: name.trim(), kind, combine };
    if (cap.trim() || group) body.group_cap_percent = cap.trim() || null;
    if (order.trim()) body.sort_order = order.trim();
    if (group) body.is_active = active;
    try {
      onSaved(group ? await updateFactorGroup(group.id, body) : await createFactorGroup(body));
    } catch (err) {
      setError(errorMessage(err, "No se pudo guardar el grupo."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  const invalid = (key: string) => (field === key ? "true" : undefined);
  return (
    <form onSubmit={submit} noValidate className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="sm:col-span-2">
          <label htmlFor={`${id}-name`} className={labelClass}>Nombre del grupo</label>
          <input id={`${id}-name`} value={name} onChange={(e) => setName(e.target.value)} maxLength={80}
            aria-invalid={invalid("name")} className={fieldClass} />
        </div>
        <div>
          <label htmlFor={`${id}-kind`} className={labelClass}>Tipo de grupo</label>
          <select id={`${id}-kind`} value={kind} onChange={(e) => setKind(e.target.value)} aria-invalid={invalid("kind")} className={fieldClass}>
            {kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor={`${id}-combine`} className={labelClass}>Cómo se combinan sus deducciones</label>
          <select id={`${id}-combine`} value={combine} onChange={(e) => setCombine(e.target.value)} className={fieldClass}>
            {Object.entries(COMBINE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor={`${id}-cap`} className={labelClass}>Tope del grupo (% del valor base)</label>
          <input id={`${id}-cap`} inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)}
            aria-invalid={invalid("group_cap_percent")} aria-describedby={`${id}-cap-hint`} className={fieldClass} />
          <p id={`${id}-cap-hint`} className="mt-1 text-[11px] text-muted">Vacío: sin tope.</p>
        </div>
        <div>
          <label htmlFor={`${id}-order`} className={labelClass}>Orden</label>
          <input id={`${id}-order`} inputMode="numeric" value={order} onChange={(e) => setOrder(e.target.value)}
            aria-invalid={invalid("sort_order")} className={fieldClass} />
        </div>
        {group ? (
          <label className="flex min-h-11 items-center gap-2 text-sm text-foreground">
            <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> Grupo activo
          </label>
        ) : null}
      </div>
      <ErrorNotice message={error} />
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Guardar grupo</button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}

function FactorForm({ factor, groups, onSaved, onCancel }: {
  factor: Factor | null;
  groups: FactorGroup[];
  onSaved: (factor: Factor) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [label, setLabel] = useState(factor?.label ?? "");
  const [code, setCode] = useState("");
  const [group, setGroup] = useState(factor ? String(factor.group) : "");
  const [input, setInput] = useState<FactorInput>(factor?.input ?? "check");
  const [options, setOptions] = useState((factor?.options ?? []).join("\n"));
  const [component, setComponent] = useState(factor?.component ?? "");
  const [brand, setBrand] = useState(factor?.applies_brand ?? "");
  const [model, setModel] = useState(factor?.applies_model_name ?? "");
  const [photo, setPhoto] = useState(factor?.requires_photo ?? false);
  const [unit, setUnit] = useState(factor?.unit ?? "");
  const [numberMax, setNumberMax] = useState(factor?.number_max ?? "");
  const [order, setOrder] = useState(factor ? String(factor.sort_order) : "");
  const [active, setActive] = useState(factor?.is_active ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setField("");
    const body: Record<string, unknown> = {
      label: label.trim(), group: group ? Number(group) : null, component: component.trim(),
      applies_brand: brand.trim(), applies_model_name: model.trim(), requires_photo: photo,
    };
    if (!factor) {
      body.input = input;
      if (code.trim()) body.code = code.trim();
    } else {
      body.is_active = active;
    }
    if (input === "choice") body.options = options.split("\n").map((o) => o.trim()).filter(Boolean);
    if (input === "number") {
      body.unit = unit.trim();
      body.number_max = numberMax.trim();
    }
    if (order.trim()) body.sort_order = order.trim();
    try {
      onSaved(factor ? await updateFactor(factor.id, body) : await createFactor(body));
    } catch (err) {
      setError(errorMessage(err, "No se pudo guardar la pregunta."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  const invalid = (key: string) => (field === key ? "true" : undefined);
  return (
    <form onSubmit={submit} noValidate className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div className="sm:col-span-2">
          <label htmlFor={`${id}-label`} className={labelClass}>Pregunta</label>
          <input id={`${id}-label`} value={label} onChange={(e) => setLabel(e.target.value)} maxLength={120}
            aria-invalid={invalid("label")} className={fieldClass} />
        </div>
        {!factor ? (
          <div>
            <label htmlFor={`${id}-code`} className={labelClass}>Código</label>
            <input id={`${id}-code`} value={code} onChange={(e) => setCode(e.target.value)} maxLength={60}
              aria-invalid={invalid("code")} aria-describedby={`${id}-code-hint`} className={fieldClass} />
            <p id={`${id}-code-hint`} className="mt-1 text-[11px] text-muted">Vacío: se forma con la pregunta. No cambia después.</p>
          </div>
        ) : null}
        <div>
          <label htmlFor={`${id}-group`} className={labelClass}>Grupo</label>
          <select id={`${id}-group`} value={group} onChange={(e) => setGroup(e.target.value)} aria-invalid={invalid("group")} className={fieldClass}>
            <option value="">Elige el grupo</option>
            {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
          </select>
        </div>
        {!factor ? (
          <div>
            <label htmlFor={`${id}-input`} className={labelClass}>Tipo de respuesta</label>
            <select id={`${id}-input`} value={input} onChange={(e) => setInput(e.target.value as FactorInput)} className={fieldClass}>
              {Object.entries(INPUT_LABELS).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
            </select>
          </div>
        ) : (
          <p className="self-end text-xs text-muted">Código «{factor.code}» · {INPUT_LABELS[factor.input]} (no cambian)</p>
        )}
        {input === "number" ? (
          <>
            <div>
              <label htmlFor={`${id}-unit`} className={labelClass}>Unidad</label>
              <input id={`${id}-unit`} value={unit} onChange={(e) => setUnit(e.target.value)} maxLength={20}
                placeholder="ciclos" aria-invalid={invalid("unit")} className={fieldClass} />
            </div>
            <div>
              <label htmlFor={`${id}-max`} className={labelClass}>Máximo aceptado</label>
              <input id={`${id}-max`} inputMode="decimal" value={numberMax} onChange={(e) => setNumberMax(e.target.value)}
                aria-invalid={invalid("number_max")} className={fieldClass} />
            </div>
          </>
        ) : null}
        {input === "choice" ? (
          <div className="sm:col-span-2 lg:col-span-3">
            <label htmlFor={`${id}-options`} className={labelClass}>Opciones (una por línea)</label>
            <textarea id={`${id}-options`} value={options} onChange={(e) => setOptions(e.target.value)} rows={3}
              aria-invalid={invalid("options")} className={fieldClass} />
          </div>
        ) : null}
        <div>
          <label htmlFor={`${id}-component`} className={labelClass}>Componente</label>
          <input id={`${id}-component`} value={component} onChange={(e) => setComponent(e.target.value)} maxLength={60}
            aria-describedby={`${id}-component-hint`} className={fieldClass} />
          <p id={`${id}-component-hint`} className="mt-1 text-[11px] text-muted">Dos preguntas del mismo componente no descuentan dos veces.</p>
        </div>
        <div>
          <label htmlFor={`${id}-brand`} className={labelClass}>Sólo para la marca</label>
          <input id={`${id}-brand`} value={brand} onChange={(e) => setBrand(e.target.value)} maxLength={80} className={fieldClass} />
        </div>
        <div>
          <label htmlFor={`${id}-model`} className={labelClass}>Sólo para el modelo</label>
          <input id={`${id}-model`} value={model} onChange={(e) => setModel(e.target.value)} maxLength={160} className={fieldClass} />
        </div>
        <div>
          <label htmlFor={`${id}-order`} className={labelClass}>Orden</label>
          <input id={`${id}-order`} inputMode="numeric" value={order} onChange={(e) => setOrder(e.target.value)}
            aria-invalid={invalid("sort_order")} className={fieldClass} />
        </div>
        <label className="flex min-h-11 items-center gap-2 text-sm text-foreground">
          <input type="checkbox" checked={photo} onChange={(e) => setPhoto(e.target.checked)} /> Pide foto
        </label>
        {factor ? (
          <label className="flex min-h-11 items-center gap-2 text-sm text-foreground">
            <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> Pregunta activa
          </label>
        ) : null}
      </div>
      <ErrorNotice message={error} />
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Guardar pregunta</button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}

function CatalogueSection({ catalogue, onChanged }: { catalogue: Catalogue; onChanged: () => void }) {
  const [editing, setEditing] = useState<null | { kind: "group"; group: FactorGroup | null } | { kind: "factor"; factor: Factor | null }>(null);
  const groupName = (id: number) => catalogue.groups.find((g) => g.id === id)?.name ?? "—";

  function saved() {
    setEditing(null);
    onChanged();
  }

  return (
    <section aria-labelledby="rules-catalogue" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="rules-catalogue" className="text-sm font-semibold text-foreground">Grupos y preguntas</h2>
          <p className="mt-0.5 text-xs text-muted">Lo que se pregunta en la evaluación. Un cambio aquí entra en las reglas cuando se propone el borrador.</p>
        </div>
        {catalogue.manage ? (
          <div className="flex flex-wrap gap-2">
            <button type="button" className={internalButtonClass} aria-expanded={editing?.kind === "group" && !editing.group}
              onClick={() => setEditing({ kind: "group", group: null })}>Nuevo grupo</button>
            <button type="button" className={internalButtonClass} aria-expanded={editing?.kind === "factor" && !editing.factor}
              onClick={() => setEditing({ kind: "factor", factor: null })}>Nueva pregunta</button>
          </div>
        ) : null}
      </div>

      {editing?.kind === "group" ? (
        <GroupForm key={editing.group?.id ?? "new"} group={editing.group} kinds={catalogue.kinds} onSaved={saved} onCancel={() => setEditing(null)} />
      ) : null}
      {editing?.kind === "factor" ? (
        <FactorForm key={editing.factor?.id ?? "new"} factor={editing.factor} groups={catalogue.groups} onSaved={saved} onCancel={() => setEditing(null)} />
      ) : null}

      {catalogue.groups.length === 0 ? (
        <p className="text-sm text-muted">Todavía no hay grupos.</p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {catalogue.groups.map((g) => (
            <li key={g.id} className="rounded-lg border border-bd-border bg-surface p-3 text-sm">
              <div className="flex items-start justify-between gap-2">
                <p className="font-semibold text-foreground">{g.name}</p>
                {!g.is_active ? <Badge tone="muted">Desactivado</Badge> : null}
              </div>
              <p className="text-xs text-muted">{g.kind_label} · {COMBINE_LABELS[g.combine]}</p>
              <p className="text-xs text-muted">{g.group_cap_percent ? `Tope ${g.group_cap_percent} % del valor base` : "Sin tope"}</p>
              {catalogue.manage ? (
                <button type="button" className="mt-2 text-xs font-semibold underline underline-offset-2"
                  onClick={() => setEditing({ kind: "group", group: g })}>
                  Editar<span className="sr-only"> el grupo {g.name}</span>
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      {catalogue.factors.length > 0 ? (
        <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
          <table className="w-full min-w-[760px] text-left text-sm">
            <caption className="sr-only">Preguntas de la evaluación</caption>
            <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
              <tr>
                <th scope="col" className="px-3 py-2">Pregunta</th>
                <th scope="col" className="px-3 py-2">Grupo</th>
                <th scope="col" className="px-3 py-2">Respuesta</th>
                <th scope="col" className="px-3 py-2">Componente</th>
                <th scope="col" className="px-3 py-2">Aplica a</th>
                <th scope="col" className="px-3 py-2"><span className="sr-only">Acciones</span></th>
              </tr>
            </thead>
            <tbody>
              {catalogue.factors.map((f) => (
                <tr key={f.id} className="border-b border-bd-border/60 align-top last:border-0">
                  <td className="px-3 py-2">
                    <span className="font-semibold">{f.label}</span>
                    <span className="block text-xs text-muted">{f.code}</span>
                    {!f.is_active ? <Badge tone="muted">Desactivado</Badge> : null}
                  </td>
                  <td className="px-3 py-2">{groupName(f.group)}</td>
                  <td className="px-3 py-2">{INPUT_LABELS[f.input]}
                    {f.input === "choice" ? <span className="block text-xs text-muted">{f.options.join(" · ")}</span> : null}
                  </td>
                  <td className="px-3 py-2">{f.component || "—"}</td>
                  <td className="px-3 py-2 text-xs text-muted">
                    {[f.applies_brand, f.applies_model_name].filter(Boolean).join(" · ") || "Todos los equipos"}
                  </td>
                  <td className="px-3 py-2 text-right">
                    {catalogue.manage ? (
                      <button type="button" className={internalButtonClass} onClick={() => setEditing({ kind: "factor", factor: f })}>
                        Editar<span className="sr-only"> la pregunta {f.label}</span>
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-sm text-muted">Todavía no hay preguntas.</p>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Rules of a version
// ---------------------------------------------------------------------------

function conditionText(rule: Rule, factor: Factor | undefined): string {
  if (rule.when_percent_gte !== null || rule.when_percent_lt !== null) {
    const unit = factor?.input === "number" ? (factor.unit ? ` ${factor.unit}` : "") : " %";
    const from = rule.when_percent_gte !== null ? `desde ${rule.when_percent_gte}${unit}` : "";
    const to = rule.when_percent_lt !== null ? `menos de ${rule.when_percent_lt}${unit}` : "";
    return [from, to].filter(Boolean).join(" y ");
  }
  return factor ? outcomeLabel(factor.input, rule.when_outcome) : rule.when_outcome;
}

function effectText(rule: Pick<Rule, "effect" | "amount" | "percent" | "max_amount">): string {
  if (rule.effect === "percent") {
    return `${rule.percent} % del valor base${rule.max_amount ? `, con tope de ${formatAmount(rule.max_amount)}` : ""}`;
  }
  if (rule.effect === "fixed") return `Resta ${formatAmount(rule.amount)}`;
  if (rule.effect === "repair_cost") return `Costo de reparación ${formatAmount(rule.amount)}`;
  return EFFECT_LABELS[rule.effect] ?? rule.effect;
}

function outcomesFor(factor: Factor, outcomes: string[]): { value: string; label: string }[] {
  if (factor.input === "boolean") return [{ value: "true", label: "Sí" }, { value: "false", label: "No" }];
  if (factor.input === "choice") return factor.options.map((o) => ({ value: o, label: o }));
  return outcomes.map((o) => ({ value: o, label: outcomeLabel("check", o) }));
}

function RuleForm({ version, factors, outcomes, onAdded }: {
  version: RuleSetDetail;
  factors: Factor[];
  outcomes: string[];
  onAdded: () => void;
}) {
  const id = useId();
  const [factorId, setFactorId] = useState("");
  const [outcome, setOutcome] = useState("");
  const [gte, setGte] = useState("");
  const [lt, setLt] = useState("");
  const [effect, setEffect] = useState<RuleEffect>("percent");
  const [amount, setAmount] = useState("");
  const [percent, setPercent] = useState("");
  const [cap, setCap] = useState("");
  const [priority, setPriority] = useState("0");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");
  const factor = factors.find((f) => String(f.id) === factorId);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!factor) {
      setError("Elige la pregunta de la regla.");
      setField("factor");
      return;
    }
    const body: Record<string, unknown> = { factor: factor.id };
    if (factor.input === "percent" || factor.input === "number") {
      if (gte.trim()) body.when_percent_gte = gte.trim();
      if (lt.trim()) body.when_percent_lt = lt.trim();
    } else {
      body.when_outcome = outcome;
    }
    body.effect = effect;
    if (MONEY_EFFECTS.includes(effect)) body.amount = amount.trim();
    if (effect === "percent") body.percent = percent.trim();
    if (effect === "percent" && cap.trim()) body.max_amount = cap.trim();
    // As typed: an integer travels as a number, anything else as text for the server to refuse on its field.
    const typed = priority.trim();
    body.priority = /^-?\d+$/.test(typed) ? Number(typed) : typed || 0;
    body.notes = notes.trim();
    setBusy(true);
    setError(null);
    setField("");
    try {
      await addRule(version.id, body);
      setOutcome("");
      setAmount("");
      setPercent("");
      setCap("");
      setNotes("");
      onAdded();
    } catch (err) {
      setError(errorMessage(err, "No se pudo añadir la regla."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  const invalid = (key: string) => (field === key ? "true" : undefined);
  return (
    <form onSubmit={submit} noValidate aria-labelledby={`${id}-title`} className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <p id={`${id}-title`} className="text-sm font-semibold text-foreground">Nueva regla</p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <label htmlFor={`${id}-factor`} className={labelClass}>Pregunta de la regla</label>
          <select id={`${id}-factor`} value={factorId} aria-invalid={invalid("factor")} className={fieldClass}
            onChange={(e) => { setFactorId(e.target.value); setOutcome(""); setGte(""); setLt(""); }}>
            <option value="">Elige la pregunta</option>
            {factors.filter((f) => f.is_active).map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
          </select>
        </div>
        {factor && (factor.input === "percent" || factor.input === "number") ? (
          <>
            <div>
              <label htmlFor={`${id}-gte`} className={labelClass}>{`Desde (${factor.input === "number" ? factor.unit || "número" : "%"})`}</label>
              <input id={`${id}-gte`} inputMode="decimal" value={gte} onChange={(e) => setGte(e.target.value)}
                aria-invalid={invalid("when_percent_gte")} className={fieldClass} />
            </div>
            <div>
              <label htmlFor={`${id}-lt`} className={labelClass}>{`Hasta, sin incluir (${factor.input === "number" ? factor.unit || "número" : "%"})`}</label>
              <input id={`${id}-lt`} inputMode="decimal" value={lt} onChange={(e) => setLt(e.target.value)}
                aria-invalid={invalid("when_percent_lt")} className={fieldClass} />
            </div>
          </>
        ) : null}
        {factor && factor.input !== "percent" && factor.input !== "number" ? (
          <div>
            <label htmlFor={`${id}-outcome`} className={labelClass}>Cuando el resultado es</label>
            <select id={`${id}-outcome`} value={outcome} onChange={(e) => setOutcome(e.target.value)}
              aria-invalid={invalid("when_outcome")} className={fieldClass}>
              <option value="">Elige el resultado</option>
              {outcomesFor(factor, outcomes).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </div>
        ) : null}
        <div>
          <label htmlFor={`${id}-effect`} className={labelClass}>Efecto</label>
          <select id={`${id}-effect`} value={effect} onChange={(e) => setEffect(e.target.value as RuleEffect)}
            aria-invalid={invalid("effect")} className={fieldClass}>
            {Object.entries(EFFECT_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        {MONEY_EFFECTS.includes(effect) ? (
          <div>
            <label htmlFor={`${id}-amount`} className={labelClass}>Importe a restar</label>
            <input id={`${id}-amount`} inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)}
              aria-invalid={invalid("amount")} className={fieldClass} />
          </div>
        ) : null}
        {effect === "percent" ? (
          <div>
            <label htmlFor={`${id}-percent`} className={labelClass}>Porcentaje del valor base</label>
            <input id={`${id}-percent`} inputMode="decimal" value={percent} onChange={(e) => setPercent(e.target.value)}
              aria-invalid={invalid("percent")} className={fieldClass} />
          </div>
        ) : null}
        {effect === "percent" ? (
          <div>
            <label htmlFor={`${id}-cap`} className={labelClass}>Tope de la regla (opcional)</label>
            <input id={`${id}-cap`} inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)}
              aria-invalid={invalid("max_amount")} className={fieldClass} />
          </div>
        ) : null}
        <div>
          <label htmlFor={`${id}-priority`} className={labelClass}>Prioridad</label>
          <input id={`${id}-priority`} inputMode="numeric" value={priority} onChange={(e) => setPriority(e.target.value)}
            aria-invalid={invalid("priority")} aria-describedby={`${id}-priority-hint`} className={fieldClass} />
          <p id={`${id}-priority-hint`} className="mt-1 text-[11px] text-muted">Entre reglas de importe de una pregunta, gana la mayor.</p>
        </div>
        <div className="sm:col-span-2">
          <label htmlFor={`${id}-notes`} className={labelClass}>Nota</label>
          <input id={`${id}-notes`} value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={300} className={fieldClass} />
        </div>
      </div>
      <ErrorNotice message={error} />
      <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Añadir regla</button>
    </form>
  );
}

function ProposeRulesForm({ version, onDone, onCancel }: {
  version: RuleSetDetail;
  onDone: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [from, setFrom] = useState("");
  const [until, setUntil] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const body: Record<string, string> = {};
    if (from) body.valid_from = from;
    if (until) body.valid_until = until;
    if (reason.trim()) body.reason = reason.trim();
    setBusy(true);
    setError(null);
    setField("");
    try {
      await ruleSetAction(version.id, "propose", body);
      onDone();
    } catch (err) {
      setError(errorMessage(err, "No se pudo proponer."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor={`${id}-from`} className={labelClass}>Vigente desde</label>
          <input id={`${id}-from`} type="date" value={from} onChange={(e) => setFrom(e.target.value)}
            aria-invalid={field === "valid_from" ? "true" : undefined} className={fieldClass} />
          <p className="mt-1 text-[11px] text-muted">Vacío: desde hoy. Las reglas no son retroactivas.</p>
        </div>
        <div>
          <label htmlFor={`${id}-until`} className={labelClass}>Vigente hasta</label>
          <input id={`${id}-until`} type="date" value={until} onChange={(e) => setUntil(e.target.value)}
            aria-invalid={field === "valid_until" ? "true" : undefined} className={fieldClass} />
        </div>
        <div className="sm:col-span-2">
          <label htmlFor={`${id}-reason`} className={labelClass}>Motivo de la propuesta</label>
          <textarea id={`${id}-reason`} value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={300}
            className={fieldClass} />
        </div>
      </div>
      <ErrorNotice message={error} />
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Enviar a aprobación</button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}

function VersionDetail({ version, catalogue, onChanged }: {
  version: RuleSetDetail;
  catalogue: Catalogue;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState<null | RuleSetAction>(null);
  const [error, setError] = useState<string | null>(null);
  const factorOf = (id: number) => catalogue.factors.find((f) => f.id === id);
  const draft = version.status === "draft";
  const { actions } = version;

  async function act(action: RuleSetAction, note: string) {
    await ruleSetAction(version.id, action, note ? { note } : {});
    setOpen(null);
    onChanged();
  }

  async function remove(rule: Rule) {
    setError(null);
    try {
      await deleteRule(rule.id);
      onChanged();
    } catch (err) {
      setError(errorMessage(err, "No se pudo quitar la regla."));
    }
  }

  return (
    <section aria-labelledby={`rule-set-${version.id}`} className="space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 id={`rule-set-${version.id}`} className="text-sm font-semibold text-foreground">
            Versión v{version.number} <VersionStatusBadge status={version.status} label={version.status_label} />
          </h3>
          <p className="mt-1 text-xs text-muted">
            {version.valid_from ? formatWindow(version.valid_from, version.valid_until) : "Sin vigencia todavía"}
            {version.reason ? ` · ${version.reason}` : ""}
            {version.decision_note ? ` · Nota: ${version.decision_note}` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {actions.propose ? <button type="button" aria-expanded={open === "propose"} onClick={() => setOpen("propose")} className={internalPrimaryButtonClass}>Proponer</button> : null}
          {actions.approve ? <button type="button" aria-expanded={open === "approve"} onClick={() => setOpen("approve")} className={internalPrimaryButtonClass}>Aprobar</button> : null}
          {actions.reject ? <button type="button" aria-expanded={open === "reject"} onClick={() => setOpen("reject")} className={internalButtonClass}>Rechazar</button> : null}
          {actions.withdraw ? <button type="button" aria-expanded={open === "withdraw"} onClick={() => setOpen("withdraw")} className={internalButtonClass}>Retirar</button> : null}
        </div>
      </div>

      {open === "propose" ? <ProposeRulesForm version={version} onDone={() => { setOpen(null); onChanged(); }} onCancel={() => setOpen(null)} /> : null}
      {open === "approve" ? (
        <DecisionForm confirmLabel="Confirmar aprobación" noteLabel="Nota de la aprobación"
          onSubmit={(note) => act("approve", note)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "reject" ? (
        <DecisionForm confirmLabel="Confirmar rechazo" noteLabel="Motivo del rechazo" required danger
          requiredMessage="Indica por qué se rechaza." onSubmit={(note) => act("reject", note)} onCancel={() => setOpen(null)} />
      ) : null}
      {open === "withdraw" ? (
        <DecisionForm confirmLabel="Confirmar retiro" noteLabel="Nota del retiro (opcional)"
          onSubmit={(note) => act("withdraw", note)} onCancel={() => setOpen(null)} />
      ) : null}

      <ErrorNotice message={error} />

      {version.rules.length === 0 ? (
        <p className="text-sm text-muted">Esta versión no tiene reglas todavía.</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
          <table className="w-full min-w-[720px] text-left text-sm">
            <caption className="sr-only">{draft ? `Reglas del borrador v${version.number}` : `Reglas de la versión v${version.number}`}</caption>
            <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
              <tr>
                <th scope="col" className="px-3 py-2">Pregunta</th>
                <th scope="col" className="px-3 py-2">Cuando</th>
                <th scope="col" className="px-3 py-2">Efecto</th>
                <th scope="col" className="px-3 py-2 text-right">Prioridad</th>
                <th scope="col" className="px-3 py-2">Nota</th>
                {actions.edit ? <th scope="col" className="px-3 py-2"><span className="sr-only">Acciones</span></th> : null}
              </tr>
            </thead>
            <tbody>
              {version.rules.map((rule) => {
                const factor = factorOf(rule.factor);
                return (
                  <tr key={rule.id} className="border-b border-bd-border/60 align-top last:border-0">
                    <td className="px-3 py-2 font-semibold">{factor?.label ?? rule.factor_code}</td>
                    <td className="px-3 py-2">{conditionText(rule, factor)}</td>
                    <td className="px-3 py-2">{effectText(rule)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{rule.priority}</td>
                    <td className="px-3 py-2 text-xs text-muted">{rule.notes || "—"}</td>
                    {actions.edit ? (
                      <td className="px-3 py-2 text-right">
                        <button type="button" className={internalButtonClass} onClick={() => void remove(rule)}>
                          Quitar<span className="sr-only"> la regla de {factor?.label ?? rule.factor_code}</span>
                        </button>
                      </td>
                    ) : null}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {actions.edit ? <RuleForm version={version} factors={catalogue.factors} outcomes={catalogue.outcomes} onAdded={onChanged} /> : null}
    </section>
  );
}

// ---------------------------------------------------------------------------
// «Probar un caso»
// ---------------------------------------------------------------------------

/** The questions a proposed or decided version computes with: its frozen snapshot (null for a draft: live ones). */
function snapshotFactors(snapshot: unknown): Factor[] | null {
  const factors = (snapshot as { factors?: Record<string, Record<string, unknown>> } | null)?.factors;
  if (!factors || !Object.keys(factors).length) return null;
  return Object.entries(factors)
    .map(([code, f]) => ({
      id: Number(f.id), code, group: Number(f.group), label: String(f.label ?? code), input: f.input as FactorInput,
      options: Array.isArray(f.options) ? (f.options as string[]) : [], component: String(f.component ?? ""),
      applies_brand: String(f.applies_brand ?? ""), applies_model_name: String(f.applies_model_name ?? ""),
      applies_product_model: (f.applies_product_model as number | null) ?? null, requires_photo: Boolean(f.requires_photo),
      sort_order: Number(f.sort_order ?? 0), is_active: f.is_active !== false,
    }))
    .sort((a, b) => a.sort_order - b.sort_order || a.label.localeCompare(b.label));
}

function TryCase({ catalogue, sets, inForce }: { catalogue: Catalogue; sets: RuleSet[]; inForce: number | null }) {
  const id = useId();
  const [term, setTerm] = useState("");
  const [devices, setDevices] = useState<TariffRow[] | null>(null);
  const [entry, setEntry] = useState("");
  const [version, setVersion] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [result, setResult] = useState<RulesPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const activeGroups = new Set(catalogue.groups.filter((g) => g.is_active).map((g) => g.id));
  const candidates = sets.filter((s) => s.status === "draft" || s.status === "pending");
  // A version that stopped being a draft or a pending one (approved, rejected, withdrawn) is no longer offered: the
  // choice falls back to «in force», for what is shown and for what is sent.
  const chosen = candidates.some((s) => String(s.id) === version) ? version : "";
  const chosenId = chosen ? Number(chosen) : inForce;
  const [frozen, setFrozen] = useState<{ id: number; factors: Factor[] | null } | null>(null);
  useEffect(() => {
    if (!chosenId) return;
    let cancelled = false;
    fetchRuleSet(chosenId)
      .then((data) => { if (!cancelled) setFrozen({ id: data.id, factors: data.status === "draft" ? null : snapshotFactors(data.snapshot) }); })
      .catch(() => { if (!cancelled) setFrozen({ id: chosenId, factors: null }); });
    return () => { cancelled = true; };
  }, [chosenId]);
  const live = catalogue.factors.filter((f) => f.is_active && activeGroups.has(f.group));
  const questions = (frozen && frozen.id === chosenId ? frozen.factors : null) ?? live;
  const labelOf = (code: string) =>
    questions.find((f) => f.code === code)?.label ?? catalogue.factors.find((f) => f.code === code)?.label ?? code;

  async function search(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      const list = await fetchTariff({ q: term.trim() || undefined, active: "true" });
      setDevices(list.results);
      setEntry(list.results.length === 1 ? String(list.results[0].id) : "");
    } catch (err) {
      setError(errorMessage(err, "No se pudo buscar en el tarifario."));
    }
  }

  async function calculate() {
    setError(null);
    setResult(null);
    if (!entry) {
      setError("Elige un equipo del tarifario.");
      return;
    }
    // Only the questions on screen: an answer typed for another version's questions would be «unknown» to these rules.
    const shown = new Set(questions.map((f) => f.code));
    const given = Object.fromEntries(Object.entries(answers).filter(([code, value]) => value !== "" && shown.has(code)));
    setBusy(true);
    try {
      setResult(await previewRules({
        tariff_entry: Number(entry), ...(chosen ? { rule_set_version: Number(chosen) } : {}), answers: given,
      }));
    } catch (err) {
      setError(errorMessage(err, "No se pudo calcular el caso."));
    } finally {
      setBusy(false);
    }
  }

  const currency = result?.tariff.currency ?? "PEN";
  return (
    <section aria-labelledby={`${id}-title`} className="space-y-4">
      <div>
        <h2 id={`${id}-title`} className="text-sm font-semibold text-foreground">Probar un caso</h2>
        <p className="mt-0.5 text-xs text-muted">Calcula cuánto se ofrecería por un equipo con estas respuestas. No guarda nada.</p>
      </div>
      <div className="space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
        <form onSubmit={search} className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="min-w-0 flex-1">
            <label htmlFor={`${id}-term`} className={labelClass}>Buscar equipo del tarifario</label>
            <input id={`${id}-term`} type="search" value={term} onChange={(e) => setTerm(e.target.value)} className={fieldClass} />
          </div>
          <button type="submit" className={internalButtonClass}>Buscar equipo</button>
        </form>
        {devices !== null ? (
          devices.length === 0 ? <p className="text-sm text-muted">Ningún equipo activo coincide.</p> : (
            <div>
              <label htmlFor={`${id}-entry`} className={labelClass}>Equipo</label>
              <select id={`${id}-entry`} value={entry} onChange={(e) => setEntry(e.target.value)} className={fieldClass}>
                <option value="">Elige el equipo</option>
                {devices.map((d) => (
                  <option key={d.id} value={d.id}>{[d.brand, d.model_name, d.capacity, d.sim, d.region].filter(Boolean).join(" · ")}</option>
                ))}
              </select>
            </div>
          )
        ) : null}
        <div>
          <label htmlFor={`${id}-version`} className={labelClass}>Reglas con las que calcular</label>
          <select id={`${id}-version`} value={chosen} onChange={(e) => setVersion(e.target.value)} className={fieldClass}>
            <option value="">Las que están en vigor hoy</option>
            {candidates.map((s) => <option key={s.id} value={s.id}>v{s.number} · {s.status_label}</option>)}
          </select>
        </div>
        {questions.length ? (
          <fieldset className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <legend className="mb-2 text-xs font-semibold text-muted">Respuestas (las que se dejan sin responder no cuentan)</legend>
            {questions.map((f) => {
              const fieldId = `${id}-answer-${f.id}`;
              const value = answers[f.code] ?? "";
              const set = (next: string) => setAnswers({ ...answers, [f.code]: next });
              return (
                <div key={f.id}>
                  <label htmlFor={fieldId} className={labelClass}>Respuesta a «{f.label}»</label>
                  {f.input === "percent" || f.input === "number" ? (
                    <input id={fieldId} inputMode="decimal" value={value} onChange={(e) => set(e.target.value)} className={fieldClass} />
                  ) : (
                    <select id={fieldId} value={value} onChange={(e) => set(e.target.value)} className={fieldClass}>
                      <option value="">Sin responder</option>
                      {outcomesFor(f, catalogue.outcomes).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                    </select>
                  )}
                </div>
              );
            })}
          </fieldset>
        ) : null}
        <ErrorNotice message={error} />
        <button type="button" onClick={calculate} disabled={busy} className={internalPrimaryButtonClass}>Calcular</button>

        {result ? (
          <section aria-label="Resultado de la prueba" className="space-y-3 rounded-lg border border-bd-border bg-background p-4 text-sm">
            <dl className="grid gap-3 sm:grid-cols-4">
              <div><dt className="text-xs text-muted">Valor base</dt><dd className="tabular-nums">{formatMoney(result.totals.base, currency)}</dd></div>
              <div><dt className="text-xs text-muted">Deducciones</dt><dd className="tabular-nums">{formatMoney(result.totals.deductions, currency)}</dd></div>
              <div><dt className="text-xs text-muted">Valor calculado</dt>
                <dd className="font-bold tabular-nums">{result.totals.computed_value === null ? "Sin valor" : formatMoney(result.totals.computed_value, currency)}</dd></div>
              <div><dt className="text-xs text-muted">Elegibilidad</dt><dd className="font-semibold">{result.eligibility_label}</dd></div>
            </dl>
            <p className="text-xs text-muted">
              Tarifa v{result.tariff.number} · reglas v{result.rules.number} ({result.rules.status === "approved" ? "aprobadas" : "sin aprobar"})
            </p>
            {result.lines.length ? (
              <ul className="space-y-1">
                {result.lines.map((line) => (
                  <li key={`${line.factor}-${line.rule_id}`} className={line.suppressed_by ? "text-muted" : "text-foreground"}>
                    «{labelOf(line.factor)}»: {formatMoney(line.amount, currency)}
                    {line.suppressed_by === "@cap" ? " · No suma: el grupo ya llegó a su tope." : null}
                    {line.suppressed_by && line.suppressed_by !== "@cap"
                      ? ` · No se cuenta dos veces: ya se descontó por «${labelOf(line.suppressed_by)}».` : null}
                  </li>
                ))}
              </ul>
            ) : <p className="text-muted">Ninguna regla de importe se aplicó.</p>}
            {result.status_rules.length ? (
              <ul className="space-y-1">
                {result.status_rules.map((rule) => (
                  <li key={`${rule.factor}-${rule.rule_id}`}>{EFFECT_LABELS[rule.effect] ?? rule.effect} por «{labelOf(rule.factor)}»</li>
                ))}
              </ul>
            ) : null}
          </section>
        ) : null}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// The screen
// ---------------------------------------------------------------------------

export function RulesWorkspace() {
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null);
  const [sets, setSets] = useState<{ results: RuleSet[]; in_force: number | null; can: { manage: boolean; approve: boolean } } | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [detail, setDetail] = useState<RuleSetDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [empty, setEmpty] = useState(false);
  const [busy, setBusy] = useState(false);

  const [catalogueTick, setCatalogueTick] = useState(0);
  const [setsTick, setSetsTick] = useState(0);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    Promise.all([fetchFactorGroups(), fetchFactors()])
      .then(([groups, factors]) => {
        if (cancelled) return;
        setCatalogue({
          groups: groups.results, kinds: groups.kinds, factors: factors.results, outcomes: factors.check_outcomes,
          manage: groups.can?.manage === true && factors.can?.manage === true,
        });
      })
      .catch((err) => { if (!cancelled) setError(errorMessage(err, "No se pudieron cargar las reglas.")); });
    return () => { cancelled = true; };
  }, [catalogueTick]);

  /** The list of versions, and which one is open: `prefer`, else the one open now, else a draft, a pending one, the one in force. */
  const applySets = useCallback((list: NonNullable<typeof sets>, prefer?: number) => {
    setSets(list);
    setSelected((current) => {
      if (prefer) return prefer;
      if (current && list.results.some((s) => s.id === current)) return current;
      const open = list.results.find((s) => s.status === "draft") ?? list.results.find((s) => s.status === "pending");
      return open?.id ?? list.in_force ?? list.results[0]?.id ?? null;
    });
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchRuleSets()
      .then((list) => { if (!cancelled) applySets(list); })
      .catch((err) => { if (!cancelled) setError(errorMessage(err, "No se pudieron cargar las versiones de reglas.")); });
    return () => { cancelled = true; };
  }, [setsTick, applySets]);

  useEffect(() => {
    if (selected === null) return;
    let cancelled = false;
    fetchRuleSet(selected)
      .then((data) => { if (!cancelled) setDetail(data); })
      .catch((err) => { if (!cancelled) setError(errorMessage(err, "No se pudo cargar la versión de reglas.")); });
    return () => { cancelled = true; };
  }, [selected, tick]);

  const changed = useCallback(() => {
    setSetsTick((n) => n + 1);
    setTick((n) => n + 1);
  }, []);

  const hasDraft = useMemo(() => (sets?.results ?? []).some((s) => s.status === "draft"), [sets]);

  async function openDraft() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const draft = await openRuleDraft(empty ? { empty: true } : {});
      const dropped = draft.dropped_rules ?? [];
      if (dropped.length) {
        const names = dropped.map((d) => d.factor).join(", ");
        setNotice(dropped.length === 1
          ? `Borrador abierto. Esta regla no se copió: ${names} (su pregunta o su grupo está desactivado).`
          : `Borrador abierto. Estas reglas no se copiaron: ${names} (su pregunta o su grupo está desactivado).`);
      } else {
        setNotice("Borrador abierto.");
      }
      applySets(await fetchRuleSets(), draft.id);
      setTick((n) => n + 1);
    } catch (err) {
      setError(errorMessage(err, "No se pudo abrir el borrador."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-8">
      <ErrorNotice message={error} />
      {catalogue ? <CatalogueSection catalogue={catalogue} onChanged={() => { setCatalogueTick((n) => n + 1); setTick((n) => n + 1); }} /> : (
        <p className="text-sm text-muted">Cargando las reglas…</p>
      )}

      <section aria-labelledby="rules-versions" className="space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="rules-versions" className="text-sm font-semibold text-foreground">Versiones de las reglas</h2>
            <p className="mt-0.5 text-xs text-muted">Cada versión es el conjunto entero. Una aprobada no se edita: se abre un borrador nuevo.</p>
          </div>
          {sets?.can.manage && !hasDraft ? (
            <div className="flex flex-wrap items-center gap-3">
              <label className="flex min-h-11 items-center gap-2 text-sm text-foreground">
                <input type="checkbox" checked={empty} onChange={(e) => setEmpty(e.target.checked)} /> Empezar vacío
              </label>
              <button type="button" onClick={openDraft} disabled={busy} className={internalPrimaryButtonClass}>Abrir borrador</button>
            </div>
          ) : null}
        </div>
        <SuccessNotice message={notice} />

        {sets && sets.results.length === 0 ? <p className="text-sm text-muted">Todavía no hay versiones de reglas.</p> : null}
        {sets && sets.results.length > 0 ? (
          <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
            <table className="w-full min-w-[640px] text-left text-sm">
              <caption className="sr-only">Versiones de reglas</caption>
              <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
                <tr>
                  <th scope="col" className="px-3 py-2">Versión</th>
                  <th scope="col" className="px-3 py-2">Estado</th>
                  <th scope="col" className="px-3 py-2">Vigencia</th>
                  <th scope="col" className="px-3 py-2">Propuso</th>
                  <th scope="col" className="px-3 py-2">Decidió</th>
                  <th scope="col" className="px-3 py-2"><span className="sr-only">Acciones</span></th>
                </tr>
              </thead>
              <tbody>
                {sets.results.map((s) => (
                  <tr key={s.id} className={`border-b border-bd-border/60 last:border-0 ${selected === s.id ? "bg-foreground/[0.03]" : ""}`}>
                    <td className="px-3 py-2 font-semibold">v{s.number}
                      {sets.in_force === s.id ? <span className="ml-2"><Badge tone="success">En vigor</Badge></span> : null}
                    </td>
                    <td className="px-3 py-2"><VersionStatusBadge status={s.status} label={s.status_label} /></td>
                    <td className="px-3 py-2 tabular-nums">{s.valid_from ? formatWindow(s.valid_from, s.valid_until) : "—"}</td>
                    <td className="px-3 py-2">{s.proposed_by || s.created_by || "—"}</td>
                    <td className="px-3 py-2">{s.decided_by || "—"}{s.approval_kind === "self" ? " (propia)" : ""}</td>
                    <td className="px-3 py-2 text-right">
                      <button type="button" className={internalButtonClass} aria-pressed={selected === s.id} onClick={() => setSelected(s.id)}>
                        Ver<span className="sr-only"> la versión v{s.number}</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}

        {detail && catalogue && detail.id === selected ? <VersionDetail version={detail} catalogue={catalogue} onChanged={changed} /> : null}
      </section>

      {catalogue && sets ? <TryCase catalogue={catalogue} sets={sets.results} inForce={sets.in_force} /> : null}
    </div>
  );
}
