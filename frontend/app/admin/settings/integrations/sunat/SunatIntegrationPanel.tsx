"use client";

/**
 * SUNAT-UNIFY-01 — Configuración › Integraciones › SUNAT: one administrative entry for SUNAT.
 *
 * There is ONE SUNAT integration with two layers that already existed, and this screen does not duplicate
 * either: the installation's console (provider `sunat`: environment, connection test, activation, pause —
 * `IntegrationEditor`) and each company's own credential versions (G6 — `FiscalCredentialsPanel`), which are
 * filled FROM the console's credentials, never typed twice. What this file adds is the summary the server
 * builds (`GET /api/admin/fiscal-overview/`) and the controlled copy of the console's credentials into a DRAFT.
 *
 * Rules this screen keeps: every state is the server's word (nothing derived from a guess); a draft is never
 * shown as active; BETA is never shown as production, and when the server says it would refuse to issue
 * (`effective.problem`) that refusal is shown as such, never replaced by «BETA»; no secret is ever displayed
 * (the payload has none to display). No button here changes the production state: the server switches are
 * read-only facts, and activating PRODUCCIÓN stays inside the console editor, behind its typed words.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import {
  FiscalOverviewError, fetchFiscalOverview, importInstallationCredentials,
  type CertificateFacts, type CredentialEnvironment, type FiscalOverview, type ImportState,
  type InstallationReview, type OverviewEnvironment,
} from "@/app/lib/fiscal-overview";
import type { CredentialVersion } from "@/app/lib/fiscal-credentials";
import { STATE_LABELS, STATE_TONES, testStatusLabel, type IntegrationState } from "@/app/lib/integrations";

import { internalInputClass } from "../../../components/internal-ui";
import { Button, ErrorNote, Pill, dateTime } from "../../../service/components/ServiceUi";
import { FiscalCredentialsPanel } from "../../fiscal-credentials/FiscalCredentialsPanel";
import { FiscalSeriesPanel } from "../../fiscal-series/FiscalSeriesPanel";
import { IntegrationEditor } from "../IntegrationEditor";

type Tone = "neutral" | "good" | "warn" | "bad";

export const SUNAT_SECTIONS = [
  { id: "sunat-estado", label: "Estado de SUNAT" },
  { id: "sunat-identidad", label: "Identidad fiscal de la empresa" },
  { id: "sunat-credenciales", label: "Credenciales y certificado" },
  { id: "sunat-series", label: "Series fiscales" },
  { id: "sunat-ambiente", label: "Ambiente BETA / PRODUCCIÓN" },
  { id: "sunat-pruebas", label: "Pruebas de conexión" },
  { id: "sunat-activacion", label: "Activación y pausa" },
  { id: "sunat-diagnostico", label: "Diagnóstico y auditoría" },
] as const;

const ENVIRONMENT_LABEL: Record<CredentialEnvironment, string> = { beta: "BETA", production: "PRODUCCIÓN" };
const envLabel = (environment: string | null | undefined) =>
  environment ? ENVIRONMENT_LABEL[environment as CredentialEnvironment] ?? environment : null;

/** The import state as a short pill; the server's full sentence (`review.label`) goes beside it. */
const IMPORT_PILL: Record<ImportState, { label: string; tone: Tone }> = {
  pending: { label: "Pendiente", tone: "warn" },
  prepared: { label: "Preparada (borrador)", tone: "warn" },
  active: { label: "Activa", tone: "good" },
  unavailable: { label: "No disponible", tone: "neutral" },
  not_owner: { label: "No aplica (otro RUC)", tone: "neutral" },
  blocked: { label: "Bloqueada", tone: "bad" },
  other_draft: { label: "Otro borrador abierto", tone: "warn" },
  other_active: { label: "Otra versión activa", tone: "neutral" },
};

const ISSUING_SOURCE: Record<OverviewEnvironment["issuing_source"], string> = {
  company: "las credenciales propias activas de la empresa",
  installation: "las credenciales de Integraciones (la instalación)",
  none: "ninguna: esta empresa no emitiría en este ambiente",
};

const PREFLIGHT_TONE: Record<string, Tone> = { GO: "good", AVISO: "warn", "NO-GO": "bad" };

function errorMessage(error: unknown): string {
  if (error instanceof FiscalOverviewError) {
    const fields = Object.values(error.fields);
    return fields.length ? fields.join(" ") : error.message;
  }
  return error instanceof Error ? error.message : "No se pudo completar la acción.";
}

function day(value: string | null | undefined): string {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleDateString("es-PE");
}

const yesNo = (value: boolean | null | undefined) => (value === null || value === undefined ? "—" : value ? "sí" : "no");
const onOff = (value: boolean) => (value ? "Encendido" : "Apagado");

/**
 * Válido / Vencido / No vigente for a certificate the server described. The installation's carries the
 * server's own `valid_now`; a company version's only its dates, read against the clock of this screen.
 */
function certificateStatus(certificate: Pick<CertificateFacts, "not_before" | "not_after"> & { valid_now?: boolean }) {
  const now = Date.now();
  const after = certificate.not_after ? new Date(certificate.not_after).getTime() : NaN;
  const before = certificate.not_before ? new Date(certificate.not_before).getTime() : NaN;
  const valid = certificate.valid_now
    ?? (!Number.isNaN(after) && now <= after && (Number.isNaN(before) || before <= now));
  if (valid) return { label: "Válido", tone: "good" as Tone };
  if (!Number.isNaN(after) && after < now) return { label: "Vencido", tone: "bad" as Tone };
  return { label: "No vigente", tone: "bad" as Tone };
}

// -- small building blocks -------------------------------------------------------------------

function Section({ id, label, children }: { id: string; label: string; children: React.ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="scroll-mt-24 space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-5">
      <h2 id={`${id}-title`} className="font-display text-base font-semibold tracking-wide text-foreground">{label}</h2>
      {children}
    </section>
  );
}

/** One fact of the summary: its name, a pill and, when there is one, the server's detail. */
function Fact({ label, pill, tone = "neutral", detail }: { label: string; pill: string; tone?: Tone; detail?: string }) {
  return (
    <div role="group" aria-label={label} className="min-w-0 rounded-lg border border-bd-border px-3 py-2">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-muted">{label}</p>
      <div className="mt-1.5"><Pill label={pill} tone={tone} /></div>
      {detail ? <p className="mt-1.5 break-words text-xs text-muted">{detail}</p> : null}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 sm:flex-row sm:gap-2">
      <dt className="shrink-0 text-muted sm:w-56">{label}</dt>
      <dd className="min-w-0 break-words text-foreground">{children}</dd>
    </div>
  );
}

/**
 * What a section shows before the overview is in. Only the first section (`primary`) says why at length; the
 * others would repeat it.
 */
function Waiting({
  overview, error, companyId, primary = false,
}: { overview: FiscalOverview | null; error: unknown; companyId: number | null; primary?: boolean }) {
  if (overview) return null;
  if (!primary) return <p className="text-sm text-muted">{error || companyId === null ? "—" : "Cargando…"}</p>;
  if (companyId === null) {
    return <p className="text-sm text-muted">Elige una empresa en el selector del panel para ver su estado SUNAT.</p>;
  }
  return error ? <ErrorNote error={new Error(errorMessage(error))} /> : <p className="text-sm text-muted">Cargando…</p>;
}

// -- 1. Estado ------------------------------------------------------------------------------

function certificateFact(overview: FiscalOverview) {
  const installation = overview.environments.find((env) => env.import.certificate)?.import.certificate;
  if (installation) {
    const status = certificateStatus(installation);
    return { ...status, detail: `De Integraciones · vence el ${day(installation.not_after)}` };
  }
  const own = overview.environments.find((env) => env.own_active?.certificate);
  if (own?.own_active?.certificate) {
    const status = certificateStatus(own.own_active.certificate);
    return {
      ...status,
      detail: `Propio de la empresa (${ENVIRONMENT_LABEL[own.environment]}) · vence el ${day(own.own_active.certificate.not_after)}`,
    };
  }
  return { label: "No configurado", tone: "neutral" as Tone, detail: undefined };
}

function credentialsFact(overview: FiscalOverview) {
  const { console: sunat } = overview;
  if (sunat.configured) {
    return { label: "Configuradas", tone: "good" as Tone, detail: `En Integraciones${sunat.sol_user ? ` · usuario SOL ${sunat.sol_user}` : ""}` };
  }
  if (sunat.has_draft) return { label: "Borrador sin activar", tone: "warn" as Tone, detail: "En Integraciones: todavía no está activa." };
  if (overview.environments.some((env) => env.own_active)) {
    return { label: "Configuradas", tone: "good" as Tone, detail: "Sólo versiones propias de la empresa." };
  }
  return { label: "Pendientes", tone: "warn" as Tone, detail: "Escríbelas una vez en «Activación y pausa» (consola SUNAT)." };
}

function environmentFact(overview: FiscalOverview) {
  const { effective } = overview;
  // The server's refusal is the state. It is never replaced by a default environment.
  if (effective.problem) return { label: "Bloqueado: no se emite", tone: "bad" as Tone, detail: effective.problem };
  // Issuing switched off: the environment is what it WOULD be; nothing is issued now.
  const off = effective.issuing_enabled === false ? "Emisión apagada: no se emite nada ahora. " : "";
  if (off && effective.environment) {
    return { label: `${effective.environment === "production" ? "PRODUCCIÓN" : "BETA"} · emisión apagada`, tone: "warn" as Tone,
      detail: `${off}Al encenderla, el ambiente sería ${effective.environment === "production" ? "PRODUCCIÓN" : "BETA"}.` };
  }
  if (effective.environment === "production") {
    return { label: "PRODUCCIÓN", tone: "bad" as Tone, detail: "Cada comprobante tiene validez tributaria." };
  }
  if (effective.environment === "beta") return { label: "BETA", tone: "neutral" as Tone, detail: "Pruebas: nada tiene validez tributaria." };
  return { label: "Sin determinar", tone: "warn" as Tone, detail: undefined };
}

function preflightDetail(env: OverviewEnvironment) {
  const blocking = env.preflight.checks.filter((c) => c.level === "NO-GO").length;
  const warnings = env.preflight.checks.filter((c) => c.level === "AVISO").length;
  const parts = [];
  if (blocking) parts.push(`${blocking} ${blocking === 1 ? "bloqueo" : "bloqueos"}`);
  if (warnings) parts.push(`${warnings} ${warnings === 1 ? "aviso" : "avisos"}`);
  return parts.length ? parts.join(" · ") : undefined;
}

function StatusSummary({ overview }: { overview: FiscalOverview }) {
  const cert = certificateFact(overview);
  const creds = credentialsFact(overview);
  const environment = environmentFact(overview);
  return (
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      <Fact label="Empresa" pill={overview.company.name} />
      <Fact
        label="RUC" pill={overview.company.ruc || "Sin RUC"}
        tone={overview.company.has_valid_ruc ? "neutral" : "bad"}
        detail={overview.company.has_valid_ruc ? undefined : "El RUC de la ficha no es válido."}
      />
      <Fact label="Certificado" pill={cert.label} tone={cert.tone} detail={cert.detail} />
      <Fact label="Credenciales" pill={creds.label} tone={creds.tone} detail={creds.detail} />
      {overview.environments.map((env) => {
        const pill = IMPORT_PILL[env.import.state] ?? { label: env.import.state, tone: "neutral" as Tone };
        return (
          <Fact
            key={`g6-${env.environment}`} label={`Migración G6 · ${ENVIRONMENT_LABEL[env.environment]}`}
            pill={pill.label} tone={pill.tone} detail={env.import.label}
          />
        );
      })}
      <Fact label="Ambiente" pill={environment.label} tone={environment.tone} detail={environment.detail} />
      <Fact
        label="G6 (credenciales por empresa)" pill={onOff(overview.switches.company_credentials_enabled)}
        tone={overview.switches.company_credentials_enabled ? "good" : "neutral"}
      />
      {overview.environments.map((env) => {
        const active = env.series.filter((s) => s.is_active).length;
        return (
          <Fact
            key={`series-${env.environment}`} label={`Series · ${ENVIRONMENT_LABEL[env.environment]}`}
            pill={active ? "Configuradas" : "Faltan"} tone={active ? "good" : "warn"}
            detail={`${active} ${active === 1 ? "serie activa" : "series activas"}`}
          />
        );
      })}
      {overview.environments.map((env) => (
        <Fact
          key={`preflight-${env.environment}`} label={`Preflight ${ENVIRONMENT_LABEL[env.environment]}`}
          pill={env.preflight.verdict} tone={env.preflight.verdict === "GO" ? "good" : "bad"} detail={preflightDetail(env)}
        />
      ))}
    </div>
  );
}

// -- 2. Identidad ---------------------------------------------------------------------------

function Identity({ overview }: { overview: FiscalOverview }) {
  const { company } = overview;
  return (
    <div className="space-y-3 text-sm">
      <dl className="space-y-2">
        <Row label="Empresa">{company.name}</Row>
        <Row label="RUC">{company.has_valid_ruc ? company.ruc : `${company.ruc || "Sin RUC"} (no es válido)`}</Row>
        <Row label="Credenciales de Integraciones">
          {company.installation_owner
            ? "Son de esta empresa: su RUC es el de la Clave SOL de Integraciones."
            : "No son de esta empresa: no emite con ellas."}
        </Row>
        {overview.console.ruc ? <Row label="RUC de la Clave SOL de Integraciones">{overview.console.ruc}</Row> : null}
      </dl>
      <p className="text-xs text-muted">
        El nombre y el RUC se cambian en{" "}
        <Link href="/admin/settings" className="font-medium text-foreground underline">Configuración › Empresa</Link>.
      </p>
    </div>
  );
}

// -- 3. Credenciales ------------------------------------------------------------------------

function OwnVersionLine({ label, version, draft }: { label: string; version: CredentialVersion | null; draft?: boolean }) {
  if (!version) return <Row label={label}>Ninguna</Row>;
  return (
    <Row label={label}>
      {`Versión ${version.version}${draft ? " (borrador, sin activar)" : ""} · usuario SOL ${version.sol_user}`}
      {version.certificate ? ` · certificado vence el ${day(version.certificate.not_after)}` : ""}
    </Row>
  );
}

function ImportConfirm({
  review, production, onConfirm, onCancel, busy,
}: {
  review: InstallationReview; production: boolean; busy: boolean;
  onConfirm: (typed: string) => void; onCancel: () => void;
}) {
  const [typed, setTyped] = useState("");
  const inputId = `sunat-import-${review.environment}`;
  const matches = typed.trim() === review.confirm_word;
  return (
    <form
      aria-label={`Copiar credenciales ${production ? "PRODUCCIÓN" : "BETA"}`}
      className="space-y-3 rounded-lg border border-warning-border bg-warning-surface px-3 py-3 text-xs text-warning"
      onSubmit={(event) => { event.preventDefault(); if (matches && !busy) onConfirm(typed.trim()); }}
    >
      <p>Crea un BORRADOR de esta empresa con las credenciales que ya escribiste en Integraciones; no activa nada.</p>
      {production ? <p className="font-semibold">Es PRODUCCIÓN. Activarlo requiere el GO del propietario.</p> : null}
      <label htmlFor={inputId} className="block text-foreground">{`Escribe ${review.confirm_word} para confirmar`}</label>
      <input
        id={inputId} className={internalInputClass} value={typed} autoComplete="off"
        onChange={(event) => setTyped(event.target.value)}
      />
      <div className="flex flex-wrap gap-2">
        <button
          type="submit" disabled={!matches || busy}
          className="rounded-xl border border-primary bg-primary px-3 py-2 text-xs font-semibold text-background transition hover:opacity-90 disabled:opacity-30"
        >
          Copiar a un borrador
        </button>
        <Button onClick={onCancel} disabled={busy}>Cancelar</Button>
      </div>
    </form>
  );
}

function InstallationCredentials({
  env, companyId, onImported,
}: { env: OverviewEnvironment; companyId: number; onImported: () => Promise<void> }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const review = env.import;
  const production = env.environment === "production";
  const prefix = ENVIRONMENT_LABEL[env.environment];
  const basePill = IMPORT_PILL[review.state] ?? { label: review.state, tone: "neutral" as Tone };
  // A copy that is in place but has problems (e.g. an expired certificate) is never shown in green.
  const pill = review.problems.length && basePill.tone === "good" ? { ...basePill, tone: "warn" as Tone } : basePill;
  const certificate = review.certificate;

  const copy = async (typed: string) => {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await importInstallationCredentials(companyId, env.environment, typed);
      if (result.outcome === "created") {
        setNotice(`Borrador creado con las credenciales de Integraciones. No se activó nada.${
          result.verified?.message ? ` Comprobación: ${result.verified.message}` : ""}`);
      } else if (result.outcome === "already_prepared") {
        setNotice("Ya había un borrador con exactamente esas credenciales: no se cambió nada.");
      } else {
        setNotice("La versión activa ya tiene exactamente esas credenciales: no se cambió nada.");
      }
      setAsking(false);
      await onImported();
    } catch (err) {
      setError(errorMessage(err));
      // A refusal may come from a change made elsewhere (another draft appeared): show the state as it is now.
      await onImported().catch(() => undefined);
    } finally {
      setBusy(false);
    }
  };

  return (
    <article aria-label={`Credenciales de Integraciones ${prefix}`} className="space-y-3 rounded-lg border border-bd-border p-3 sm:p-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-foreground">{prefix}</h3>
        <Pill label={pill.label} tone={pill.tone} />
      </header>
      <p className="text-xs text-muted">{review.label}</p>
      <dl className="space-y-1.5 text-xs">
        <Row label="Credenciales de Integraciones">
          {review.found
            ? `Encontradas · origen: ${review.origin || "—"}${review.source_environment ? ` (${envLabel(review.source_environment)})` : ""}`
            : "No hay"}
        </Row>
        {review.sol_user ? <Row label="Usuario SOL">{review.sol_user}</Row> : null}
        {certificate ? (
          <Row label="Certificado">
            {`${certificateStatus(certificate).label} · huella ${certificate.fingerprint}… · del ${day(certificate.not_before)} al ${
              day(certificate.not_after)} · autofirmado: ${yesNo(certificate.self_signed)} · RUC en el certificado: ${
              yesNo(certificate.ruc_in_subject)}`}
          </Row>
        ) : null}
        <OwnVersionLine label="Versión propia activa" version={env.own_active} />
        <OwnVersionLine label="Borrador propio" version={env.own_draft} draft />
        <Row label="Emitiría con">{ISSUING_SOURCE[env.issuing_source] ?? env.issuing_source}</Row>
      </dl>
      {review.problems.length ? (
        <ul aria-label={`Problemas ${prefix}`} className="list-disc space-y-1 pl-5 text-xs text-danger">
          {review.problems.map((problem) => <li key={problem}>{problem}</li>)}
        </ul>
      ) : null}
      {review.state === "pending" && !asking ? (
        <Button tone="primary" onClick={() => { setAsking(true); setNotice(""); setError(""); }}>
          Copiar desde Integraciones (sin volver a escribirlas)
        </Button>
      ) : null}
      {review.state === "pending" && asking ? (
        <ImportConfirm
          review={review} production={production} busy={busy}
          onConfirm={(typed) => void copy(typed)} onCancel={() => setAsking(false)}
        />
      ) : null}
      {notice ? <p role="status" className="text-xs text-foreground">{notice}</p> : null}
      {error ? <p role="alert" className="text-xs text-danger">{error}</p> : null}
    </article>
  );
}

// -- 4. Series ------------------------------------------------------------------------------

function SeriesTable({ env }: { env: OverviewEnvironment }) {
  const prefix = ENVIRONMENT_LABEL[env.environment];
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold text-foreground">{prefix}</h3>
      {env.series.length === 0 ? (
        <p className="text-xs text-muted">{`Sin series en ${prefix}.`}</p>
      ) : (
        <div className="overflow-x-auto">
          <table aria-label={`Series ${prefix}`} className="w-full min-w-[28rem] text-left text-xs">
            <thead className="uppercase tracking-wide text-muted">
              <tr>
                <th className="pb-2 pr-3">Tipo</th><th className="pb-2 pr-3">Serie</th><th className="pb-2 pr-3">Dónde</th>
                <th className="pb-2 pr-3">Siguiente número</th><th className="pb-2">Estado</th>
              </tr>
            </thead>
            <tbody>
              {env.series.map((row) => (
                <tr key={`${row.document_type}-${row.series}-${row.branch ?? ""}`} className="border-t border-bd-border">
                  <td className="py-1.5 pr-3">{row.document_label}</td>
                  <td className="py-1.5 pr-3 font-mono">{row.series}</td>
                  <td className="py-1.5 pr-3">{row.branch ?? "Toda la empresa"}</td>
                  <td className="py-1.5 pr-3">{row.next_number}</td>
                  <td className="py-1.5">{row.is_active ? "Activa" : "Inactiva"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// -- 5. Ambiente ----------------------------------------------------------------------------

function Environment({ overview }: { overview: FiscalOverview }) {
  const { console: sunat, switches, effective } = overview;
  return (
    <div className="space-y-3 text-sm">
      <dl className="space-y-2">
        <Row label="Ambiente de la consola">{envLabel(sunat.environment) ?? "Sin configuración activa"}</Row>
        {sunat.has_draft ? (
          <Row label="Ambiente del borrador de la consola">{`${envLabel(sunat.draft_environment) ?? "—"} (borrador, sin activar)`}</Row>
        ) : null}
        <Row label="Ambiente efectivo para esta empresa">
          {effective.problem ? `Bloqueado: ${effective.problem}` : envLabel(effective.environment) ?? "Sin determinar"}
        </Row>
        <Row label="FISCAL_PRODUCTION_ENABLED">{onOff(switches.production_enabled)}</Row>
        <Row label="FISCAL_CONSULT_ENABLED">{onOff(switches.consult_enabled)}</Row>
        <Row label="FISCAL_COMPANY_CREDENTIALS_ENABLED">{onOff(switches.company_credentials_enabled)}</Row>
      </dl>
      <p role="note" className="rounded-lg border border-bd-border px-3 py-2 text-xs text-muted">
        Estos tres son interruptores del servidor: no se cambian desde el panel. Los cambia sólo el operador, con el GO
        del propietario.
      </p>
    </div>
  );
}

// -- 6. Pruebas -----------------------------------------------------------------------------

function LastTest({ overview }: { overview: FiscalOverview }) {
  const { console: sunat } = overview;
  if (!sunat.last_tested_at) return <p className="text-sm text-muted">La consola SUNAT todavía no se ha probado.</p>;
  return (
    <dl className="space-y-2 text-sm">
      <Row label="Última prueba">{`${testStatusLabel(sunat.last_test_status)} · ${dateTime(sunat.last_tested_at)}`}</Row>
      {sunat.last_test_message ? <Row label="Respuesta">{sunat.last_test_message}</Row> : null}
    </dl>
  );
}

// -- 8. Diagnóstico -------------------------------------------------------------------------

function Preflight({ env }: { env: OverviewEnvironment }) {
  const prefix = ENVIRONMENT_LABEL[env.environment];
  return (
    <div className="space-y-2">
      <h3 className="flex flex-wrap items-center gap-2 text-sm font-semibold text-foreground">
        {`Preflight ${prefix}`}
        <Pill label={env.preflight.verdict} tone={env.preflight.verdict === "GO" ? "good" : "bad"} />
      </h3>
      <ul aria-label={`Comprobaciones ${prefix}`} className="space-y-1.5 text-xs">
        {env.preflight.checks.map((check, at) => (
          <li key={`${check.area}-${at}`} className="flex flex-wrap items-start gap-2">
            <Pill label={check.level} tone={PREFLIGHT_TONE[check.level] ?? "neutral"} />
            <span className="font-semibold text-foreground">{check.area}</span>
            <span className="min-w-0 basis-full break-words text-muted sm:basis-auto sm:flex-1">{check.detail}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// -- the screen -----------------------------------------------------------------------------

export function SunatIntegrationPanel({ companyId }: { companyId: number | null }) {
  const router = useRouter();
  const [overview, setOverview] = useState<FiscalOverview | null>(null);
  const [error, setError] = useState<unknown>(null);
  // Bumped after an import: the embedded G6 panel reloads its versions (a draft appeared).
  const [credentialsKey, setCredentialsKey] = useState(0);
  const [manageSeries, setManageSeries] = useState(false);
  // Bumped to read the overview again (after an action here, or on «Actualizar estado»).
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (companyId === null) return undefined;
    let cancelled = false;
    fetchFiscalOverview(companyId).then(
      // Only the answer still wanted, and only for the company on screen.
      (next) => { if (!cancelled && next.company.id === companyId) { setOverview(next); setError(null); } },
      (err) => { if (!cancelled) setError(err); },
    );
    return () => { cancelled = true; };
  }, [companyId, reloadKey]);

  const refresh = useCallback(() => setReloadKey((key) => key + 1), []);
  const imported = useCallback(async () => {
    refresh();
    setCredentialsKey((key) => key + 1);
  }, [refresh]);

  const consoleState = overview?.console.state as IntegrationState | undefined;

  return (
    <div className="space-y-6">
      <nav aria-label="Secciones de SUNAT" className="rounded-xl border border-bd-border bg-surface p-3">
        <ul className="flex flex-wrap gap-2">
          {SUNAT_SECTIONS.map((section) => (
            <li key={section.id}>
              <a
                href={`#${section.id}`}
                className="inline-block rounded-full border border-bd-border px-3 py-1.5 text-xs text-muted transition hover:border-foreground/25 hover:text-foreground"
              >
                {section.label}
              </a>
            </li>
          ))}
        </ul>
      </nav>

      <Section id="sunat-estado" label="Estado de SUNAT">
        <Waiting overview={overview} error={error} companyId={companyId} primary />
        {overview ? (
          <>
            {consoleState ? (
              <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
                <span>Consola SUNAT:</span>
                <Pill label={STATE_LABELS[consoleState] ?? overview.console.state} tone={STATE_TONES[consoleState] ?? "neutral"} />
                {overview.console.paused ? <Pill label="En pausa" tone="warn" /> : null}
              </div>
            ) : null}
            <StatusSummary overview={overview} />
            <div><Button onClick={refresh}>Actualizar estado</Button></div>
            {error ? <ErrorNote error={new Error(errorMessage(error))} /> : null}
          </>
        ) : null}
      </Section>

      <Section id="sunat-identidad" label="Identidad fiscal de la empresa">
        {overview ? <Identity overview={overview} /> : <Waiting overview={overview} error={error} companyId={companyId} />}
      </Section>

      <Section id="sunat-credenciales" label="Credenciales y certificado">
        {overview && companyId !== null ? (
          <div className="space-y-4">
            <p className="text-sm text-muted">
              Las credenciales se escriben una sola vez, en la consola SUNAT («Activación y pausa»). Cada empresa las
              copia a su propia versión (G6) sin volver a escribirlas.
            </p>
            <div className="grid gap-3 lg:grid-cols-2">
              {overview.environments.map((env) => (
                <InstallationCredentials key={env.environment} env={env} companyId={companyId} onImported={imported} />
              ))}
            </div>
            <h3 className="font-display text-sm font-semibold tracking-wide text-foreground">Versiones propias de la empresa (G6)</h3>
            <FiscalCredentialsPanel key={`${companyId}-${credentialsKey}`} companyId={companyId} onChanged={refresh} />
          </div>
        ) : <Waiting overview={overview} error={error} companyId={companyId} />}
      </Section>

      <Section id="sunat-series" label="Series fiscales">
        {overview && companyId !== null ? (
          <div className="space-y-4">
            <div className="grid gap-4 lg:grid-cols-2">
              {overview.environments.map((env) => <SeriesTable key={env.environment} env={env} />)}
            </div>
            <details
              className="rounded-lg border border-bd-border p-3"
              onToggle={(event) => { if ((event.currentTarget as HTMLDetailsElement).open) setManageSeries(true); }}
            >
              <summary className="cursor-pointer text-sm font-semibold text-foreground">Gestionar series</summary>
              {/* Mounted on first open: the series editor asks the server only when somebody wants it. */}
              {manageSeries ? (
                <div className="mt-3">
                  <FiscalSeriesPanel key={companyId} company={companyId} onChanged={refresh} />
                </div>
              ) : null}
            </details>
          </div>
        ) : <Waiting overview={overview} error={error} companyId={companyId} />}
      </Section>

      <Section id="sunat-ambiente" label="Ambiente BETA / PRODUCCIÓN">
        {overview ? <Environment overview={overview} /> : <Waiting overview={overview} error={error} companyId={companyId} />}
      </Section>

      <Section id="sunat-pruebas" label="Pruebas de conexión">
        {overview ? <LastTest overview={overview} /> : <Waiting overview={overview} error={error} companyId={companyId} />}
        <p className="text-xs text-muted">
          La prueba se lanza desde la consola SUNAT, en{" "}
          <a href="#sunat-activacion" className="font-medium text-foreground underline">Activación y pausa</a>.
        </p>
      </Section>

      <Section id="sunat-activacion" label="Activación y pausa">
        <p role="note" className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-xs text-warning">
          Activar PRODUCCIÓN requiere el GO del propietario y seguir el runbook. Para detener la emisión, lo normal es
          pausar; «Desactivar» es sólo para emergencias.
        </p>
        <IntegrationEditor id="sunat" companyId={null} onBack={() => router.push("/admin/settings/integrations")} />
      </Section>

      <Section id="sunat-diagnostico" label="Diagnóstico y auditoría">
        {overview ? (
          <div className="space-y-4">
            <div className="grid gap-4 lg:grid-cols-2">
              {overview.environments.map((env) => <Preflight key={env.environment} env={env} />)}
            </div>
            <div className="space-y-1">
              <h3 className="text-sm font-semibold text-foreground">Última prueba de la consola</h3>
              <LastTest overview={overview} />
            </div>
          </div>
        ) : <Waiting overview={overview} error={error} companyId={companyId} />}
      </Section>
    </div>
  );
}
