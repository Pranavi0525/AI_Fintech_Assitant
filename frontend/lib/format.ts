/** Indian digit grouping: 1234567.5 -> "Rs 12,34,567.50" (2 decimals only when needed). */
export function inr(value: unknown): string {
  const n = typeof value === "string" ? Number(value) : (value as number);
  if (typeof n !== "number" || !Number.isFinite(n)) return "n/a";
  const neg = n < 0;
  const abs = Math.abs(n);
  const hasPaise = Math.round(abs * 100) % 100 !== 0;
  const fixed = abs.toFixed(hasPaise ? 2 : 0);
  const [whole, frac] = fixed.split(".");
  let grouped = whole;
  if (whole.length > 3) {
    const tail = whole.slice(-3);
    let head = whole.slice(0, -3);
    const parts: string[] = [];
    while (head.length > 2) {
      parts.unshift(head.slice(-2));
      head = head.slice(0, -2);
    }
    if (head) parts.unshift(head);
    grouped = parts.join(",") + "," + tail;
  }
  return `${neg ? "-" : ""}Rs ${grouped}${frac ? "." + frac : ""}`;
}

export function pct(value: unknown, digits = 1): string {
  const n = typeof value === "string" ? Number(value) : (value as number);
  return typeof n === "number" && Number.isFinite(n) ? `${n.toFixed(digits)}%` : "n/a";
}

export function shortDate(value: unknown): string {
  if (!value) return "";
  const d = new Date(String(value).includes("T") || String(value).includes("Z") ? String(value) : String(value).replace(" ", "T") + "Z");
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export function newIdempotencyKey(): string {
  const rand = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2) + Date.now().toString(36);
  return `ui-${rand}`.slice(0, 80); // payments accepts 8-80 chars of letters, digits and . _ : -
}
