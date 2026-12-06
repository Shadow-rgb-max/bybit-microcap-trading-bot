import Link from "next/link";
import { desc } from "drizzle-orm";
import { db } from "@/db";
import { screener } from "@/db/schema";
import AutoRefresh from "@/components/AutoRefresh";
import { Card, Empty, PageHeader, ScoreBar, SideBadge, StateBadge, td, th } from "@/components/ui";
import { ago, fmtPct, fmtPrice, fmtUsd, pnlColor } from "@/lib/format";
import { getBotState, getSettings, safeQuery } from "@/lib/queries";

export const dynamic = "force-dynamic";

const FILTERS = [
  { key: "all", label: "Все" },
  { key: "signal", label: "Сигналы" },
  { key: "ready", label: "Готовы" },
  { key: "watch", label: "Наблюдение" },
  { key: "short", label: "SHORT" },
  { key: "long", label: "LONG" },
];

export default async function ScreenerPage({ searchParams }: { searchParams: Promise<{ f?: string; q?: string }> }) {
  const { f = "all", q = "" } = await searchParams;
  const [all, state, cfg] = await Promise.all([
    safeQuery(() => db.select().from(screener).orderBy(desc(screener.score)), []),
    getBotState(),
    getSettings(),
  ]);
  const query = q.trim().toUpperCase();
  const rows = all.filter((r) => {
    if (query && !r.symbol.includes(query)) return false;
    if (f === "signal" || f === "ready" || f === "watch") return r.state === f;
    if (f === "short") return r.direction === "SHORT";
    if (f === "long") return r.direction === "LONG";
    return true;
  });
  const href = (key: string) => `/screener?f=${key}${query ? `&q=${query}` : ""}`;

  return (
    <div>
      <AutoRefresh seconds={20} />
      <PageHeader
        title="Скринер"
        subtitle={`Микрокапы Bybit perp: оборот $${fmtUsd(cfg.min_turnover_usd)}–$${fmtUsd(cfg.max_turnover_usd)}. Обновлено ${ago(state?.lastScanAt)}.`}
        right={
          <form action="/screener" className="flex gap-2">
            <input type="hidden" name="f" value={f} />
            <input
              name="q"
              defaultValue={q}
              placeholder="Поиск монеты"
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm outline-none focus:border-emerald-500"
            />
            <button className="rounded-lg border border-slate-700 px-3 py-2 text-sm hover:border-emerald-500/50">Найти</button>
          </form>
        }
      />

      <div className="mb-4 flex flex-wrap gap-2">
        {FILTERS.map((x) => (
          <Link
            key={x.key}
            href={href(x.key)}
            className={`rounded-full px-3 py-1 text-sm ${
              f === x.key ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/40" : "bg-slate-900 text-slate-400 hover:text-slate-200"
            }`}
          >
            {x.label}
          </Link>
        ))}
      </div>

      <Card className="!p-0">
        {rows.length === 0 ? (
          <div className="p-5">
            <Empty>Нет данных. Запустите бота на главной странице — скринер заполнится после первого скана.</Empty>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-slate-800">
                  <th className={th}>Монета</th>
                  <th className={th}>Толпа</th>
                  <th className={th}>Score</th>
                  <th className={th}>Статус</th>
                  <th className={th}>Funding 8ч</th>
                  <th className={th}>OI 1ч</th>
                  <th className={th}>OI 4ч</th>
                  <th className={th}>OI/оборот</th>
                  <th className={th}>Buy-акк.</th>
                  <th className={th}>Цена 4ч</th>
                  <th className={th}>24ч</th>
                  <th className={th}>Оборот</th>
                  <th className={th}>OI $</th>
                  <th className={th}>Цена</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.symbol} className="border-t border-slate-800/70 hover:bg-slate-900/80" title={r.note}>
                    <td className={`${td} font-medium text-slate-100`}>
                      <a href={`https://www.bybit.com/trade/usdt/${r.symbol}`} target="_blank" rel="noreferrer" className="hover:text-emerald-300">
                        {r.symbol.replace("USDT", "")}
                      </a>
                    </td>
                    <td className={td}>
                      {r.direction === "SHORT" && <span className="text-xs text-slate-400">в лонгах → </span>}
                      {r.direction === "LONG" && <span className="text-xs text-slate-400">в шортах → </span>}
                      {r.direction !== "NONE" ? <SideBadge side={r.direction} /> : <span className="text-slate-600">—</span>}
                    </td>
                    <td className={td}>
                      <ScoreBar score={r.score} />
                    </td>
                    <td className={td}>
                      <StateBadge state={r.state} />
                    </td>
                    <td className={`${td} ${r.funding > 0 ? "text-rose-300" : "text-emerald-300"}`}>{r.funding.toFixed(3)}%</td>
                    <td className={td}>{r.deep ? fmtPct(r.oiChange1h, 1) : "—"}</td>
                    <td className={td}>{r.deep ? fmtPct(r.oiChange4h, 1) : "—"}</td>
                    <td className={td}>{r.oiTurnover.toFixed(2)}</td>
                    <td className={td}>{r.deep && r.buyRatio ? `${(r.buyRatio * 100).toFixed(0)}%` : "—"}</td>
                    <td className={`${td} ${pnlColor(r.change4h)}`}>{r.deep ? fmtPct(r.change4h, 1) : "—"}</td>
                    <td className={`${td} ${pnlColor(r.change24h)}`}>{fmtPct(r.change24h, 1)}</td>
                    <td className={td}>${fmtUsd(r.turnover24h)}</td>
                    <td className={td}>${fmtUsd(r.oiValue)}</td>
                    <td className={td}>{fmtPrice(r.price)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <p className="mt-3 text-xs text-slate-500">
        Score ≥ {cfg.min_score} + подтверждение разворота на 15м = сигнал. «Готов» — перекос есть, ждём триггер. Наведите на строку, чтобы увидеть
        пояснение. Знак funding: плюс — перегружены лонги (ищем SHORT), минус — перегружены шорты (ищем LONG).
      </p>
    </div>
  );
}
