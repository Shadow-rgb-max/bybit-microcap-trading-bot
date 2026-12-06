import { asc, eq } from "drizzle-orm";
import { db } from "@/db";
import { trades } from "@/db/schema";
import { Card, Empty, PageHeader, Stat, td, th } from "@/components/ui";
import { fmtMoney, fmtPct, pnlColor } from "@/lib/format";
import { getSettings, safeQuery } from "@/lib/queries";

export const dynamic = "force-dynamic";

type T = typeof trades.$inferSelect;

function summarize(list: T[]) {
  const n = list.length;
  const wins = list.filter((t) => (t.pnlUsdt ?? 0) > 0);
  const losses = list.filter((t) => (t.pnlUsdt ?? 0) <= 0);
  const gp = wins.reduce((a, t) => a + (t.pnlUsdt ?? 0), 0);
  const gl = Math.abs(losses.reduce((a, t) => a + (t.pnlUsdt ?? 0), 0));
  const total = gp - gl;
  return {
    n,
    wins: wins.length,
    winrate: n ? (wins.length / n) * 100 : 0,
    total,
    avgWin: wins.length ? gp / wins.length : 0,
    avgLoss: losses.length ? -gl / losses.length : 0,
    pf: gl > 0 ? gp / gl : gp > 0 ? Infinity : 0,
    avgPct: n ? list.reduce((a, t) => a + (t.pnlPct ?? 0), 0) / n : 0,
  };
}

export default async function StatsPage() {
  const cfg = await getSettings();
  const closed = await safeQuery(() => db.select().from(trades).where(eq(trades.status, "closed")).orderBy(asc(trades.closedAt)), []);
  const all = summarize(closed);

  // кривая капитала и просадка
  let eq0 = cfg.deposit_usd;
  let peak = eq0;
  let maxDd = 0;
  const curve = [eq0];
  for (const t of closed) {
    eq0 += t.pnlUsdt ?? 0;
    curve.push(eq0);
    peak = Math.max(peak, eq0);
    maxDd = Math.max(maxDd, ((peak - eq0) / peak) * 100);
  }
  const W = 800;
  const H = 220;
  const min = Math.min(...curve);
  const max = Math.max(...curve);
  const span = max - min || 1;
  const pts = curve
    .map((v, i) => `${(i / Math.max(1, curve.length - 1)) * W},${H - 10 - ((v - min) / span) * (H - 20)}`)
    .join(" ");
  const up = curve[curve.length - 1] >= curve[0];

  const bySide = ["SHORT", "LONG"].map((side) => ({ label: side, ...summarize(closed.filter((t) => t.side === side)) }));
  const reasons = new Map<string, { n: number; pnl: number }>();
  for (const t of closed) {
    const k = t.closeReason ?? "—";
    const cur = reasons.get(k) ?? { n: 0, pnl: 0 };
    cur.n += 1;
    cur.pnl += t.pnlUsdt ?? 0;
    reasons.set(k, cur);
  }
  const buckets = [
    { label: "65–74", lo: 0, hi: 75 },
    { label: "75–84", lo: 75, hi: 85 },
    { label: "85–100", lo: 85, hi: 101 },
  ].map((b) => ({ ...b, ...summarize(closed.filter((t) => t.score >= b.lo && t.score < b.hi)) }));

  // по дням
  const byDay = new Map<string, number>();
  for (const t of closed) {
    const d = new Date(t.closedAt ?? t.openedAt).toLocaleDateString("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit" });
    byDay.set(d, (byDay.get(d) ?? 0) + (t.pnlUsdt ?? 0));
  }
  const days = [...byDay.entries()].slice(-14);
  const dayMax = Math.max(1, ...days.map(([, v]) => Math.abs(v)));

  return (
    <div>
      <PageHeader title="Статистика" subtitle="Результаты виртуальных сделок по сигналам бота (с учётом комиссии и частичных фиксаций)." />

      {closed.length === 0 ? (
        <Empty>Закрытых сделок пока нет. Статистика появится после первых закрытых сигналов.</Empty>
      ) : (
        <>
          <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label="Чистый PnL" value={fmtMoney(all.total)} tone={pnlColor(all.total)} sub={`${fmtPct((all.total / cfg.deposit_usd) * 100)} к депозиту`} />
            <Stat label="Винрейт" value={`${all.winrate.toFixed(1)}%`} sub={`${all.wins} из ${all.n}`} />
            <Stat label="Profit factor" value={Number.isFinite(all.pf) ? all.pf.toFixed(2) : "∞"} sub={`ср. сделка ${fmtPct(all.avgPct)}`} />
            <Stat label="Макс. просадка" value={`${maxDd.toFixed(1)}%`} tone={maxDd > 15 ? "text-rose-400" : "text-slate-100"} sub={`ср. плюс ${fmtMoney(all.avgWin)} / минус ${fmtMoney(all.avgLoss)}`} />
          </div>

          <Card title="Кривая капитала" className="mb-6" right={<span className="text-xs text-slate-500">${curve[curve.length - 1].toFixed(2)}</span>}>
            <svg viewBox={`0 0 ${W} ${H}`} className="h-56 w-full" preserveAspectRatio="none">
              <polyline fill="none" stroke={up ? "#34d399" : "#fb7185"} strokeWidth="2" points={pts} vectorEffect="non-scaling-stroke" />
              <polyline fill={up ? "rgba(52,211,153,0.08)" : "rgba(251,113,133,0.08)"} stroke="none" points={`0,${H} ${pts} ${W},${H}`} />
            </svg>
          </Card>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card title="PnL по дням (14 последних)">
              <div className="flex h-40 items-center gap-1">
                {days.map(([d, v]) => (
                  <div key={d} className="flex h-full flex-1 flex-col items-center justify-center" title={`${d}: ${fmtMoney(v)}`}>
                    <div className="flex h-1/2 w-full items-end">
                      {v > 0 && <div className="w-full rounded-t bg-emerald-500" style={{ height: `${(v / dayMax) * 100}%` }} />}
                    </div>
                    <div className="flex h-1/2 w-full items-start">
                      {v < 0 && <div className="w-full rounded-b bg-rose-500" style={{ height: `${(Math.abs(v) / dayMax) * 100}%` }} />}
                    </div>
                    <span className="mt-1 text-[9px] text-slate-500">{d.slice(0, 5)}</span>
                  </div>
                ))}
              </div>
            </Card>

            <Card title="По направлению">
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={th}>Сторона</th>
                    <th className={th}>Сделок</th>
                    <th className={th}>Винрейт</th>
                    <th className={th}>PF</th>
                    <th className={th}>PnL</th>
                  </tr>
                </thead>
                <tbody>
                  {bySide.map((s) => (
                    <tr key={s.label} className="border-t border-slate-800">
                      <td className={td}>{s.label}</td>
                      <td className={td}>{s.n}</td>
                      <td className={td}>{s.n ? `${s.winrate.toFixed(0)}%` : "—"}</td>
                      <td className={td}>{s.n ? (Number.isFinite(s.pf) ? s.pf.toFixed(2) : "∞") : "—"}</td>
                      <td className={`${td} ${pnlColor(s.total)}`}>{fmtMoney(s.total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>

            <Card title="Причины закрытия">
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={th}>Причина</th>
                    <th className={th}>Сделок</th>
                    <th className={th}>PnL</th>
                  </tr>
                </thead>
                <tbody>
                  {[...reasons.entries()].map(([k, v]) => (
                    <tr key={k} className="border-t border-slate-800">
                      <td className={td}>{k}</td>
                      <td className={td}>{v.n}</td>
                      <td className={`${td} ${pnlColor(v.pnl)}`}>{fmtMoney(v.pnl)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>

            <Card title="Эффективность по score">
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={th}>Score</th>
                    <th className={th}>Сделок</th>
                    <th className={th}>Винрейт</th>
                    <th className={th}>PnL</th>
                  </tr>
                </thead>
                <tbody>
                  {buckets.map((b) => (
                    <tr key={b.label} className="border-t border-slate-800">
                      <td className={td}>{b.label}</td>
                      <td className={td}>{b.n}</td>
                      <td className={td}>{b.n ? `${b.winrate.toFixed(0)}%` : "—"}</td>
                      <td className={`${td} ${pnlColor(b.total)}`}>{fmtMoney(b.total)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-3 text-xs text-slate-500">Если высокий score не даёт лучшего результата — поднимите порог сигнала в настройках.</p>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
