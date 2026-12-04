/**
 * C3b — what the till and «Convertir en venta» do with a 409 about the SUNAT environment
 * (`environment_changed`, `environment_missing`, `production_confirmation_required`). Nothing was charged; the
 * screen says why, shows the environment the server operates now and asks again with the same key.
 */
import { fiscalBadge, withEnvironment } from "../sales/pos/PosReceiptSelector";

export function environmentRefusalText(code: string, environment: string): string {
  if (code === "production_confirmation_required") {
    return "Este comprobante sería REAL ante SUNAT y no se cobró nada: confirma la emisión real y vuelve a cobrar.";
  }
  if (code === "environment_missing") {
    return `No se indicó el ambiente de SUNAT y no se cobró nada. El comprobante se emitiría como «${fiscalBadge(environment)}». Revísalo y vuelve a cobrar si es correcto.`;
  }
  return `El ambiente de SUNAT cambió y no se cobró nada. El comprobante se emitiría ahora como «${fiscalBadge(environment)}». Revísalo y vuelve a cobrar si es correcto.`;
}

/** The options relabelled at once for the environment the 409 names, before the fresh context arrives. */
export function relabelledOptions<T extends { value: string; label: string; environment?: string }>(
  options: T[], environment: string,
): T[] {
  return options.map((option) => withEnvironment(option, environment));
}

/**
 * The fresh receipt options after a refusal — enabled branches, series and issuer follow the environment too, not
 * only the label (review 2 of #476). GUARDED: applied only while the till still belongs to the company it asked
 * for; a failed read keeps the relabelled options (the server decides again on the next click anyway).
 */
export async function freshReceiptOptions<T>(
  companyId: number | null,
  load: (companyId: number | null) => Promise<{ receipt_options: T[] }>,
  stillFor: () => number | null,
): Promise<T[] | null> {
  try {
    const fresh = await load(companyId);
    return stillFor() === companyId ? fresh.receipt_options : null;
  } catch {
    return null;
  }
}
