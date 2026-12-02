// Formatting helpers for the decision engine views. Inputs are fractions, outputs tabular strings.

const DASH = "–";

export function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return DASH;
  return `${(v * 100).toFixed(digits)}%`;
}

export function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return DASH;
  return v.toLocaleString("fr-FR", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function shares(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return DASH;
  return Number.isInteger(v) ? String(v) : v.toFixed(3);
}

export function money(v: number | null | undefined, ccy = "EUR", digits = 0): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return DASH;
  return new Intl.NumberFormat("fr-FR", {
    style: "currency",
    currency: ccy === "GBp" ? "GBP" : ccy,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(ccy === "GBp" ? v / 100 : v);
}

/** Splits machine warning codes ("code:detail") into a translated head and raw detail. */
export function splitWarning(code: string): { key: string; detail: string } {
  const i = code.indexOf(":");
  return i < 0 ? { key: code, detail: "" } : { key: code.slice(0, i), detail: code.slice(i + 1) };
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return DASH;
  return iso.slice(0, 10);
}
