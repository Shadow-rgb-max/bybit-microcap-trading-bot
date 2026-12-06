import type { ReactNode } from "react";

export function PageHeader({ title, subtitle, right }: { title: string; subtitle?: string; right?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-2xl font-semibold text-slate-100">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-400">{subtitle}</p>}
      </div>
      {right}
    </div>
  );
}

export function Card({ title, children, right, className = "" }: { title?: string; children: ReactNode; right?: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-slate-800 bg-slate-900/60 p-5 ${className}`}>
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between">
          {title && <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-400">{title}</h2>}
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="text-xs uppercase tracking-wide text-slate-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${tone ?? "text-slate-100"}`}>{value}</div>
      {sub && <div className="mt-1 text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

export function SideBadge({ side }: { side: string }) {
  const short = side === "SHORT";
  return (
    <span
      className={`inline-block rounded px-2 py-0.5 text-xs font-semibold ${
        short ? "bg-rose-500/15 text-rose-300" : "bg-emerald-500/15 text-emerald-300"
      }`}
    >
      {side}
    </span>
  );
}

const STATE_STYLE: Record<string, string> = {
  signal: "bg-emerald-500/20 text-emerald-300",
  ready: "bg-amber-500/20 text-amber-300",
  watch: "bg-sky-500/15 text-sky-300",
  none: "bg-slate-800 text-slate-500",
};
const STATE_LABEL: Record<string, string> = {
  signal: "СИГНАЛ",
  ready: "ГОТОВ · ждём триггер",
  watch: "наблюдение",
  none: "—",
};

export function StateBadge({ state }: { state: string }) {
  return (
    <span className={`inline-block whitespace-nowrap rounded px-2 py-0.5 text-xs font-medium ${STATE_STYLE[state] ?? STATE_STYLE.none}`}>
      {STATE_LABEL[state] ?? state}
    </span>
  );
}

export function ScoreBar({ score }: { score: number }) {
  const color = score >= 65 ? "bg-emerald-500" : score >= 45 ? "bg-amber-500" : "bg-slate-600";
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-16 overflow-hidden rounded bg-slate-800">
        <div className={`h-full ${color}`} style={{ width: `${Math.min(100, score)}%` }} />
      </div>
      <span className="w-8 text-right text-xs tabular-nums text-slate-300">{score.toFixed(0)}</span>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-slate-800 p-8 text-center text-sm text-slate-500">{children}</div>;
}

export const th = "px-3 py-2 text-left text-xs font-medium uppercase tracking-wide text-slate-500 whitespace-nowrap";
export const td = "px-3 py-2.5 text-sm whitespace-nowrap";
