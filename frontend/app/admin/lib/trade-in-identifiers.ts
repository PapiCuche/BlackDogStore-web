/**
 * TRADE-IN VALUATION PRO · fase 7 — el IMEI y la serie mientras se escriben (docs/adr-trade-in-valuation.md §2.6,
 * §3.3, §8 punto 4.1).
 *
 * Puro: sin red ni almacenamiento. Lo que se valida aquí es una ayuda para quien escribe o escanea; el servidor
 * vuelve a leer cada identificador (`trade_in_eligibility.read_imei`, `device_identity.clean_serial`) y es quien
 * decide. Un IMEI de 15 dígitos cuyo dígito verificador no cuadra NO se corrige: es el hallazgo (`imei_invalid`,
 * NO APTO PARA RECEPCIÓN), así que la pantalla lo avisa y pide confirmarlo en vez de impedirlo.
 *
 * En pantalla, fuera del campo, sólo se ven los últimos 4 (`•••• 1234`), como los muestra el servidor.
 */

export const IMEI_DIGITS = 15;
export const SERIAL_MIN = 4;
export const SERIAL_MAX = 40;
const EID_DIGITS = 32;

export type ImeiProblem = "" | "digits" | "length" | "check_digit";

/** The digits as the server reads them: spaces, dots, dashes and slashes dropped. */
export function cleanImei(raw: string): string {
  return raw.replace(/[\s.\-/]/g, "");
}

/** The Luhn check digit of the first 14 digits. */
export function luhnCheckDigit(body14: string): string {
  let sum = 0;
  for (let index = 0; index < body14.length; index += 1) {
    let digit = Number(body14[body14.length - 1 - index]);
    if (index % 2 === 0) {
      digit *= 2;
      if (digit > 9) digit -= 9;
    }
    sum += digit;
  }
  return String((10 - (sum % 10)) % 10);
}

export function imeiProblem(raw: string): ImeiProblem {
  const digits = cleanImei(raw);
  if (!digits) return "";
  if (!/^\d+$/.test(digits)) return "digits";
  if (digits.length !== IMEI_DIGITS) return "length";
  return luhnCheckDigit(digits.slice(0, 14)) === digits[14] ? "" : "check_digit";
}

export const IMEI_PROBLEM_TEXT: Record<Exclude<ImeiProblem, "">, string> = {
  digits: "El IMEI sólo lleva números.",
  length: "El IMEI son 15 dígitos.",
  check_digit:
    "El dígito verificador no cuadra. Revisa que esté bien escrito: si el equipo muestra este IMEI, el equipo queda NO APTO PARA RECEPCIÓN.",
};

/** The serial as the server keeps it: no spaces, upper case. */
export function cleanSerial(raw: string): string {
  return raw.replace(/\s+/g, "").toUpperCase();
}

export function serialProblem(raw: string): string {
  const serial = cleanSerial(raw);
  if (!serial) return "";
  const digits = raw.replace(/[\s.\-/]/g, "");
  if (digits.length === EID_DIGITS && /^\d+$/.test(digits)) {
    return "Eso es el EID de la eSIM (32 dígitos), no el número de serie: lee la serie del equipo.";
  }
  if (serial.length < SERIAL_MIN || serial.length > SERIAL_MAX) {
    return `El número de serie tiene entre ${SERIAL_MIN} y ${SERIAL_MAX} caracteres.`;
  }
  if (!/^[A-Z0-9][A-Z0-9\-/._]*$/.test(serial)) return "El número de serie sólo lleva letras, números y guiones.";
  return "";
}

/** What the screen shows of an identifier outside its field: its last four, as the server masks them. */
export function maskIdentifier(value: string): string {
  const compact = value.replace(/[\s.\-/]/g, "");
  return compact ? `•••• ${compact.slice(-4)}` : "";
}
