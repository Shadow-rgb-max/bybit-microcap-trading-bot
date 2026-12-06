import Link from "next/link";
import { desc, eq } from "drizzle-orm";
import { db } from "@/db";
import { screener, trades } from "@/db/schema";
import AutoRefresh from "@/components/AutoRefresh";
import { Card, Empty, PageHeader, SideBadge, td, th } from "@/components/ui";
import { fmtDate, fmtMoney, fmtPct, fmtPrice, pnlColor } from "@/lib/format";
import { safeQuery } from "@/lib/queries";

export const dynamic = "force-dynamic";

export default async function TradesPage({ searchParams }: { searchParams: Promise<{ s?: string }> }) {
  const { s = "open" } = await searchParams;
  const status = s === "closed" ? "closed" : s === "all" ? "all" : "open";
  const base = db.select().from(trades);
  const rows = await safeQuery(
    () => (status === "all" ? base : base.where(eq(trades.status, status))).orderBy(desc(trades.openedAt)).limit(300),
    [],
  );
  const priceRows = await safeQuery(() => db.select({ s: screener.symbol, p: screener.price }).from(screener), []);
  const prices = new Map(priceRows.map((r) => [r.s, r.p]));

  const tabs = [
    { k: "open", l: "Открытые" },
    { k: "closed", l: "Закрытые" },
    { k: "all", l: "Все" },
  ];

  return (
    <div>
      <AutoRefresh seconds={15} />
      <PageHeader
        title="Сделки"
        subtitle="Каждый сигнал сопровождается как виртуальная сделка: частичные TP, перенос стопа в безубыток, комиссия учтена."
      />
      <div className="mb-4 flex gap-2">
        {tabs.map((t) => (
          <Link
            key={t.k}
            href={`/trades?s=${t.k}`}
            className={`rounded-full px-3 py-1 text-sm ${
              status === t.k ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/40" : "bg-slate-900 text-slate-400 hover:text-slate-200"
            }`}
          >
            {t.l}
          </Link>
        ))}
      </div>

      <Card className="!p-0">
        {rows.length === 0 ? (
          <div className="p-5">
            <Empty>Сделок нет.</Empty>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-slate-800">
                  <th className={th}>#</th>
                  <th className={th}>Открыта</th>
                  <th className={th}>Монета</th>
                  <th className={th}>Score</th>
                  <th className={th}>Вход</th>
                  <th className={th}>Стоп</th>
                  <th className={th}>TP1 / TP2 / TP3</th>
                  <th className={th}>Размер / плечо</th>
                  <th className={th}>Статус</th>
                  <th className={th}>Результат</th>
                  <th className={th}>TG</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((t) => {
                  const p = prices.get(t.symbol);
                  const mv = p ? (t.side === "SHORT" ? (t.entry - p) / t.entry : (p - t.entry) / t.entry) * 100 : null;
                  const live = mv === null ? null : t.realizedPct + t.remaining * mv;
                  return (
                    <tr key={t.id} className="border-t border-slate-800/70 align-top">
                      <td className={`${td} text-slate-500`}>{t.id}</td>
                      <td className={td}>{fmtDate(t.openedAt)}</td>
                      <td className={td}>
                        <div className="flex items-center gap-2">
                          <span className="font-medium text-slate-100">{t.symbol}</span>
                          <SideBadge side={t.side} />
                        </div>
                        <div className="mt-1 max-w-xs whitespace-normal text-xs text-slate-500">{t.reasons.replace("[DEMO] ", "")}</div>
                      </td>
                      <td className={td}>{t.score.toFixed(0)}</td>
                      <td className={td}>{fmtPrice(t.entry)}</td>
                      <td className={td}>
                        {fmtPrice(t.sl)}
                        {t.sl !== t.slInitial && <span className="ml-1 text-xs text-amber-300">(БУ)</span>}
                      </td>
                      <td className={td}>
                        {[t.tp1, t.tp2, t.tp3].map((tp, i) => (
                          <span key={i} className={`mr-2 ${t.tpHit > i ? "text-emerald-400" : "text-slate-400"}`}>
                            {t.tpHit > i ? "✓" : ""}
                            {fmtPrice(tp)}
                          </span>
                        ))}
                      </td>
                      <td className={td}>
                        ${t.sizeUsdt.toFixed(0)} · {t.leverage}x
                      </td>
                      <td className={td}>
                        {t.status === "open" ? (
                          <span className="rounded bg-sky-500/15 px-2 py-0.5 text-xs text-sky-300">открыта · TP {t.tpHit}/3</span>
                        ) : (
                          <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">{t.closeReason}</span>
                        )}
                        {t.status === "closed" && <div className="mt-1 text-xs text-slate-500">{fmtDate(t.closedAt)}</div>}
                      </td>
                      <td className={td}>
                        {t.status === "closed" ? (
                          <>
                            <div className={`font-medium ${pnlColor(t.pnlUsdt)}`}>{fmtMoney(t.pnlUsdt)}</div>
                            <div className={`text-xs ${pnlColor(t.pnlPct)}`}>{fmtPct(t.pnlPct)}</div>
                          </>
                        ) : (
                          <div className={pnlColor(live)}>{fmtPct(live)}</div>
                        )}
                      </td>
                      <td className={td}>{t.tgSent ? <span className="text-emerald-400">✓</span> : <span className="text-slate-600">—</span>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
