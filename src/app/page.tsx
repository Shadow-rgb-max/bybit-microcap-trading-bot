import { desc, eq } from "drizzle-orm";
import { db } from "@/db";
import { botLogs, screener, trades } from "@/db/schema";
import AutoRefresh from "@/components/AutoRefresh";
import BotControls from "@/components/BotControls";
import { Card, Empty, PageHeader, ScoreBar, SideBadge, Stat, StateBadge, td, th } from "@/components/ui";
import { ago, fmtDate, fmtMoney, fmtPct, fmtPrice, pnlColor } from "@/lib/format";
import { computeMarketRegimes, type RegimeTone } from "@/lib/market-regime";
import { botOnline, getBotState, getSettings, safeQuery, summarizeAllTimeTrades } from "@/lib/queries";

export const dynamic = "force-dynamic";

const STATUS_LABEL: Record<string, string> = {
  running: "работает",
  scanning: "сканирует",
  paused: "на паузе",
  starting: "запускается",
  error: "ошибка",
  offline: "не запущен",
};

const TONE_BADGE: Record<RegimeTone, string> = {
  emerald: "border-emerald-500/35 bg-emerald-500/10 text-emerald-300",
  sky: "border-sky-500/35 bg-sky-500/10 text-sky-300",
  amber: "border-amber-500/35 bg-amber-500/10 text-amber-300",
  rose: "border-rose-500/35 bg-rose-500/10 text-rose-300",
};

const TONE_DOT: Record<RegimeTone, string> = {
  emerald: "bg-emerald-400",
  sky: "bg-sky-400",
  amber: "bg-amber-400",
  rose: "bg-rose-400",
};

const TONE_TEXT: Record<RegimeTone, string> = {
  emerald: "text-emerald-300",
  sky: "text-sky-300",
  amber: "text-amber-300",
  rose: "text-rose-300",
};

export default async function HomePage() {
  const [state, cfg] = await Promise.all([getBotState(), getSettings()]);
  const online = botOnline(state);

  const [open, recent, allScreener, logs, allTrades] = await Promise.all([
    safeQuery(() => db.select().from(trades).where(eq(trades.status, "open")).orderBy(desc(trades.openedAt)), []),
    safeQuery(() => db.select().from(trades).orderBy(desc(trades.openedAt)).limit(8), []),
    safeQuery(() => db.select().from(screener).orderBy(desc(screener.score)), []),
    safeQuery(() => db.select().from(botLogs).orderBy(desc(botLogs.id)).limit(10), []),
    safeQuery(
      () =>
        db
          .select({
            status: trades.status,
            pnlUsdt: trades.pnlUsdt,
            openedAt: trades.openedAt,
            closedAt: trades.closedAt,
          })
          .from(trades),
      [],
    ),
  ]);

  const top = allScreener.slice(0, 6);
  const prices = new Map(allScreener.map((r) => [r.symbol, r.price]));
  const regime = computeMarketRegimes(allScreener, cfg);

  const {
    totalTrades,
    closedCount,
    openCount,
    wins,
    winrate,
    totalPnl,
    avgPnl,
    medianHoldHours,
    avgHoldHours,
    periodDays,
    tradesPerDay,
  } = summarizeAllTimeTrades(allTrades, open.length, online);

  const status = online ? (state?.status ?? "running") : "offline";
  const dot = !online
    ? "bg-slate-600"
    : state?.status === "error"
      ? "bg-rose-500"
      : state?.status === "paused"
        ? "bg-amber-400"
        : "bg-emerald-400";

  return (
    <div>
      <AutoRefresh seconds={15} />
      <PageHeader
        title="Главная"
        subtitle="Стратегия «Пережатая толпа»: ищем микрокапы, где толпа перегружена плечом, и входим против неё после разворота."
      />

      <Card className="mb-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <span className={`h-2.5 w-2.5 rounded-full ${dot} ${online ? "animate-pulse" : ""}`} />
              <span className="text-lg font-semibold text-slate-100">Бот: {STATUS_LABEL[status] ?? status}</span>
            </div>
            <p className="mt-1 text-sm text-slate-400">
              {online ? state?.message : "Бот не отвечает. Запустите его кнопкой ниже или командой python bot/main.py"}
            </p>
            <dl className="mt-3 grid grid-cols-2 gap-x-8 gap-y-1 text-sm sm:grid-cols-4">
              <div>
                <dt className="text-xs text-slate-500">Последний скан</dt>
                <dd>{ago(state?.lastScanAt)}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Микрокапов / глубоко</dt>
                <dd>
                  {state?.scanned ?? 0} / {state?.candidates ?? 0}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Маршрут Bybit</dt>
                <dd className="max-w-[200px] truncate" title={state?.bybitRoute}>
                  {state?.bybitRoute ?? "-"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Прокси (Bybit / TG)</dt>
                <dd>
                  {state?.proxiesBybit ?? 0} / {state?.proxiesTg ?? 0}
                  {state?.tgOk === true && <span className="ml-2 text-emerald-400">TG ✓</span>}
                  {state?.tgOk === false && <span className="ml-2 text-rose-400">TG ✗</span>}
                </dd>
              </div>
            </dl>
            {!cfg.telegram_token && (
              <p className="mt-3 text-sm text-amber-300">
                Telegram не настроен — укажите токен и chat_id в разделе «Настройки», иначе сигналы будут только в интерфейсе.
              </p>
            )}
          </div>
          <BotControls online={online} enabled={cfg.bot_enabled} />
        </div>
      </Card>

      <Card
        className="mb-6"
        title="Текущие рыночные режимы"
        right={
          regime ? (
            <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${TONE_BADGE[regime.overallTone]}`}>
              <span className={`h-2 w-2 rounded-full ${TONE_DOT[regime.overallTone]}`} />
              {regime.overallLabel}
            </span>
          ) : (
            <span className="text-xs text-slate-500">нет данных скана</span>
          )
        }
      >
        {!regime ? (
          <div className="rounded-lg border border-dashed border-slate-800 px-4 py-4 text-sm text-slate-400">
            Ожидание первого скана вселенной микрокапов — после запуска бота (или загрузки демо-данных в «Настройки → Данные») здесь
            автоматически отобразятся текущие рыночные режимы.
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3.5 py-2.5 text-xs">
              <span className="text-slate-300">{regime.advice}</span>
              <span className="font-mono text-slate-400">{regime.backtestRef}</span>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {[
                { title: "Волатильность и тени", dim: regime.volatility },
                { title: "Широта рынка 24ч", dim: regime.breadth },
                { title: "Перегрев плеча (Funding)", dim: regime.crowding },
                { title: "Фаза Open Interest", dim: regime.oiPhase },
              ].map(({ title, dim }) => (
                <div key={title} className="rounded-lg border border-slate-800/90 bg-slate-950/50 p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] uppercase tracking-wide text-slate-500">{title}</span>
                    <span className={`h-2 w-2 shrink-0 rounded-full ${TONE_DOT[dim.tone]}`} />
                  </div>
                  <div className={`mt-1 text-sm font-semibold ${TONE_TEXT[dim.tone]}`}>{dim.label}</div>
                  <div className="mt-1 text-xs text-slate-400">{dim.sub}</div>
                </div>
              ))}
            </div>
          </div>
        )}
      </Card>

      <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <Stat
          label="Сделок"
          value={totalTrades}
          sub={`${closedCount} закрыто · ${openCount} открыто`}
        />
        <Stat
          label="Win Rate"
          value={winrate !== null ? `${Number.isInteger(Number(winrate.toFixed(1))) ? winrate.toFixed(0) : winrate.toFixed(1)}%` : "—"}
          sub={closedCount > 0 ? `${wins} в плюс из ${closedCount}` : "за весь период"}
        />
        <Stat
          label="Средний PnL"
          value={avgPnl !== null ? fmtMoney(avgPnl) : "—"}
          tone={avgPnl !== null ? pnlColor(avgPnl) : undefined}
          sub={closedCount > 0 ? `всего ${fmtMoney(totalPnl)}` : `депозит $${cfg.deposit_usd}`}
        />
        <Stat
          label="В сделке"
          value={medianHoldHours !== null ? `${medianHoldHours.toFixed(1)} ч` : "—"}
          sub={avgHoldHours !== null ? `медиана · ср. ${avgHoldHours.toFixed(1)} ч` : "медиана"}
        />
        <Stat
          label="Сделок в день"
          value={tradesPerDay !== null ? tradesPerDay.toFixed(1) : "—"}
          sub={periodDays !== null ? `за ${periodDays >= 10 ? Math.round(periodDays) : periodDays.toFixed(1)} дн. (весь период)` : "за весь период"}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Открытые позиции" right={<a className="text-xs text-emerald-400" href="/trades">все сделки →</a>}>
          {open.length === 0 ? (
            <Empty>Открытых сигналов нет — бот ждёт подтверждения разворота на перегруженных монетах.</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={th}>Монета</th>
                    <th className={th}>Вход</th>
                    <th className={th}>Сейчас</th>
                    <th className={th}>PnL</th>
                    <th className={th}>TP</th>
                  </tr>
                </thead>
                <tbody>
                  {open.map((t) => {
                    const p = prices.get(t.symbol);
                    const mv = p ? (t.side === "SHORT" ? (t.entry - p) / t.entry : (p - t.entry) / t.entry) * 100 : null;
                    const total = mv === null ? null : t.realizedPct + t.remaining * mv;
                    return (
                      <tr key={t.id} className="border-t border-slate-800">
                        <td className={td}>
                          <span className="font-medium text-slate-100">{t.symbol.replace("USDT", "")}</span>{" "}
                          <SideBadge side={t.side} />
                        </td>
                        <td className={td}>{fmtPrice(t.entry)}</td>
                        <td className={td}>{fmtPrice(p)}</td>
                        <td className={`${td} ${pnlColor(total)}`}>{fmtPct(total)}</td>
                        <td className={td}>{t.tpHit}/3</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="Лидеры скринера" right={<a className="text-xs text-emerald-400" href="/screener">весь скринер →</a>}>
          {top.length === 0 ? (
            <Empty>Скринер пуст — дождитесь первого скана бота.</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <tbody>
                  {top.map((r) => (
                    <tr key={r.symbol} className="border-t border-slate-800 first:border-0">
                      <td className={`${td} font-medium text-slate-100`}>{r.symbol.replace("USDT", "")}</td>
                      <td className={td}>{r.direction !== "NONE" ? <SideBadge side={r.direction} /> : "—"}</td>
                      <td className={`${td} ${pnlColor(-r.funding)}`}>{r.funding.toFixed(3)}%</td>
                      <td className={td}>
                        <ScoreBar score={r.score} />
                      </td>
                      <td className={td}>
                        <StateBadge state={r.state} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="Последние сигналы">
          {recent.length === 0 ? (
            <Empty>
              Сигналов пока нет. Чтобы посмотреть интерфейс на примере, загрузите демо-данные в «Настройки → Данные».
            </Empty>
          ) : (
            <ul className="space-y-2">
              {recent.map((t) => (
                <li key={t.id} className="flex items-center justify-between gap-3 rounded-lg bg-slate-950/60 px-3 py-2 text-sm">
                  <span className="flex items-center gap-2">
                    <SideBadge side={t.side} />
                    <span className="font-medium text-slate-100">{t.symbol}</span>
                    <span className="text-xs text-slate-500">{fmtDate(t.openedAt)}</span>
                  </span>
                  <span className={t.status === "open" ? "text-sky-300" : pnlColor(t.pnlUsdt)}>
                    {t.status === "open" ? "открыт" : `${t.closeReason} · ${fmtMoney(t.pnlUsdt)}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Журнал бота">
          {logs.length === 0 ? (
            <Empty>Журнал пуст.</Empty>
          ) : (
            <ul className="space-y-1 font-mono text-xs">
              {logs.map((l) => (
                <li key={l.id} className="flex gap-2">
                  <span className="shrink-0 text-slate-600">{fmtDate(l.createdAt)}</span>
                  <span className={l.level === "error" ? "text-rose-400" : l.level === "signal" ? "text-emerald-300" : l.level === "warn" ? "text-amber-300" : "text-slate-400"}>
                    {l.message}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
