export const money = (v: number) =>
  v.toLocaleString("en-GB", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });

export const price = (v: number) =>
  v.toLocaleString("en-GB", { style: "currency", currency: "EUR", minimumFractionDigits: 2 });

export const num = (v: number) => v.toLocaleString("en-GB", { maximumFractionDigits: 1 });

export const dateTime = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "–";

export const shortDate = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });

export const poNumber = (n: number) => `PO-${n}`;
