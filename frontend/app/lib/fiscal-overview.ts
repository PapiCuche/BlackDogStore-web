/**
 * SUNAT-UNIFY-01 — Configuración › Integraciones › SUNAT: ONE picture of SUNAT for one company.
 *
 * The server builds the whole picture (`backend/store/fiscal_overview.py`) and decides who may see it (the
 * platform master only; 403 to anybody else). Nothing here derives a state: the console's, the environment
 * issuing would use (or its refusal), each environment's own versions, the import of the installation's
 * credentials, the series and the preflight are all the server's words.
 *
 * No secret travels in either direction: the overview carries masked users and the certificate's public facts,
 * and the import only sends the typed confirmation word — the credentials it copies never leave the server.
 */

import { API_BASE } from "./api";
import { fetchWithAuth } from "./auth";
import type { CredentialEnvironment, CredentialVersion, VerifyOutcome } from "./fiscal-credentials";

export type { CredentialEnvironment };

export type CertificateFacts = {
  fingerprint: string;
  not_before: string | null;
  not_after: string | null;
  self_signed: boolean | null;
  ruc_in_subject: boolean | null;
  /** Judged by the server at the time of the request. */
  valid_now: boolean;
};

/** Where copying the installation's credentials into this company stands (`fiscal_credentials.IMPORT_*`). */
export type ImportState =
  | "unavailable" | "not_owner" | "blocked" | "pending" | "prepared" | "active" | "other_draft" | "other_active";

export type InstallationReview = {
  environment: CredentialEnvironment;
  found: boolean;
  /** «consola de integraciones» or «variables del servidor», or '' when there is nothing. */
  origin: string;
  source_environment: string;
  owner: boolean;
  /** Masked by the server. */
  sol_user: string;
  certificate: CertificateFacts | null;
  problems: string[];
  state: ImportState;
  /** The server's sentence for `state`. */
  label: string;
  /** What has to be typed back to copy them. */
  confirm_word: string;
};

export type OverviewSeries = {
  document_type: string;
  document_label: string;
  series: string;
  next_number: number;
  is_active: boolean;
  branch: string | null;
};

export type PreflightCheck = { level: string; area: string; detail: string };

export type OverviewEnvironment = {
  environment: CredentialEnvironment;
  label: string;
  own_active: CredentialVersion | null;
  own_draft: CredentialVersion | null;
  import: InstallationReview;
  /** Whose credentials issuing would read in this environment. */
  issuing_source: "company" | "installation" | "none";
  series: OverviewSeries[];
  preflight: { verdict: "GO" | "NO-GO"; checks: PreflightCheck[] };
};

export type FiscalOverview = {
  company: {
    id: number;
    name: string;
    slug: string;
    ruc: string;
    has_valid_ruc: boolean;
    installation_owner: boolean;
  };
  console: {
    /** The integration state of the `sunat` provider (NOT_CONFIGURED, CONFIGURED, VALIDATED, ACTIVE…). */
    state: string;
    source: string;
    configured: boolean;
    has_draft: boolean;
    enabled: boolean;
    paused: boolean;
    environment: CredentialEnvironment | null;
    draft_environment: CredentialEnvironment | null;
    ruc: string;
    /** Masked by the server. */
    sol_user: string;
    last_tested_at: string | null;
    last_test_status: string;
    last_test_message: string;
  };
  switches: {
    production_enabled: boolean;
    consult_enabled: boolean;
    company_credentials_enabled: boolean;
  };
  /** The environment issuing would use for this company now, or why it would refuse (never a silent BETA). */
  /** `issuing_enabled`: the console's «enabled» (else FISCAL_ENABLED); off, nothing is issued now. */
  effective: { environment: CredentialEnvironment | null; problem: string; issuing_enabled?: boolean };
  environments: OverviewEnvironment[];
};

export type ImportOutcome = {
  outcome: "created" | "already_prepared" | "already_active";
  verified?: VerifyOutcome;
  review: InstallationReview;
};

export class FiscalOverviewError extends Error {
  readonly status: number;
  readonly fields: Record<string, string>;

  constructor(message: string, status: number, fields: Record<string, string> = {}) {
    super(message);
    this.name = "FiscalOverviewError";
    this.status = status;
    this.fields = fields;
  }
}

async function read<T>(res: Response, fallback: string): Promise<T> {
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (res.ok && body) return body as T;
  const fields: Record<string, string> = {};
  if (body && typeof body.errors === "object" && body.errors) {
    for (const [name, message] of Object.entries(body.errors as Record<string, unknown>)) fields[name] = String(message);
  }
  throw new FiscalOverviewError(body?.detail ? String(body.detail) : fallback, res.status, fields);
}

const company = (companyId: number) => `?company=${encodeURIComponent(String(companyId))}`;

/** Always NAMES the company on screen: another tab changing the panel's selection never swaps it. */
export async function fetchFiscalOverview(companyId: number): Promise<FiscalOverview> {
  return read(
    await fetchWithAuth(`${API_BASE}/admin/fiscal-overview/${company(companyId)}`),
    "No se pudo consultar el estado de SUNAT.",
  );
}

/**
 * Copy the installation's credentials into a DRAFT of `companyId` in `environment` (never activates). The server
 * refuses without `confirm` equal to the review's `confirm_word`, and does nothing twice.
 */
export async function importInstallationCredentials(
  companyId: number, environment: CredentialEnvironment, confirm: string,
): Promise<ImportOutcome> {
  return read(
    await fetchWithAuth(
      `${API_BASE}/admin/fiscal-credentials/${environment}/import/${company(companyId)}`,
      { method: "POST", body: JSON.stringify({ confirm }) },
    ),
    "No se pudieron copiar las credenciales.",
  );
}
