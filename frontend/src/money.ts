// Money is integer paise. Everything here works on digits or integers, never on fractions.

const rupees = new Intl.NumberFormat("en-IN");

function split(minor: number): [string, string] {
  const digits = String(minor).padStart(3, "0");
  return [digits.slice(0, -2), digits.slice(-2)];
}

/** 124900 becomes "₹1,249.00". */
export function formatPaise(minor: number): string {
  if (!Number.isSafeInteger(minor) || minor < 0) return "unknown amount";
  const [whole, paise] = split(minor);
  return `₹${rupees.format(BigInt(whole))}.${paise}`;
}

/** 9900 becomes "99.00", the form `parseRupees` reads. */
export function paiseToInput(minor: number): string {
  return split(minor).join(".");
}

/** "99", "99.5" or "99.50" to paise; null if it is not an amount. */
export function parseRupees(text: string): number | null {
  const match = /^(\d{1,9})(?:\.(\d{1,2}))?$/.exec(text.trim());
  if (!match) return null;
  return Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
}
