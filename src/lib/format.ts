export function fmtPrice(x: number | null | undefined): string {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  const a = Math.abs(x);
  if (a === 0) return "0";
  if (a >= 100) return x.toFixed(2);
  if (a >= 1) return x.toFixed(4);
  if (a >= 0.0001) return x.toPrecision(4);
  return x.toFixed(8);
}

export function fmtUsd(x: number | null | undefined, digits = 0): string {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  const a = Math.abs(x);
  if (a >= 1e9) return `${(x / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(x / 1e6).toFixed(2)}M`;
  if (a >= 1e4) return `${(x / 1e3).toFixed(0)}K`;
  return x.toLocaleString("ru-RU", { maximumFractionDigits: digits });
}

export function fmtPct(x: number | null | undefined, digits = 2, sign = true): string {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  return `${sign && x > 0 ? "+" : ""}${x.toFixed(digits)}%`;
}

export function fmtMoney(x: number | null | undefined): string {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  return `${x > 0 ? "+" : x < 0 ? "−" : ""}$${Math.abs(x).toFixed(2)}`;
}

export function fmtDate(d: Date | string | null | undefined): string {
  if (!d) return "—";
  return new Date(d).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function ago(d: Date | string | null | undefined): string {
  if (!d) return "никогда";
  const s = Math.max(0, Math.floor((Date.now() - new Date(d).getTime()) / 1000));
  if (s < 60) return `${s} с назад`;
  if (s < 3600) return `${Math.floor(s / 60)} мин назад`;
  if (s < 86400) return `${Math.floor(s / 3600)} ч назад`;
  return `${Math.floor(s / 86400)} дн назад`;
}

export function pnlColor(x: number | null | undefined): string {
  if (!x) return "text-slate-400";
  return x > 0 ? "text-emerald-400" : "text-rose-400";
}
