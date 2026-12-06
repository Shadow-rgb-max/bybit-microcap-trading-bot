"use client";

import { useState } from "react";
import { Card, Empty, SideBadge, Stat, td, th } from "@/components/ui";
import { fmtMoney, fmtPct, fmtPrice, pnlColor } from "@/lib/format";
import { GROUPS } from "@/lib/settings-def";

export type BacktestMetrics = {
  trades: number;
  wins: number;
  losses: number;
  winrate: number;
  avg_pnl_usdt: number;
  avg_pnl_pct: number;
  avg_r: number;
  median_pnl_usdt: number;
  total_pnl_usdt: number;
  profit_factor: number;
  return_pct?: number;
  final_equity?: number;
  max_drawdown_usd?: number;
  max_drawdown_pct?: number;
  sharpe?: number;
  avg_win_usdt?: number;
  avg_loss_usdt?: number;
  avg_hold_hours?: number;
};

export type EquityPoint = {
  step: number;
  ts: number | null;
  equity: number;
  drawdown_pct: number;
};

export type SimulatedTrade = {
  symbol: string;
  side: string;
  score: number;
  entry: number;
  sl_initial: number;
  exit_price: number | null;
  size_usdt: number;
  leverage: number;
  tp_hit: number;
  close_reason: string;
  pnl_pct: number;
  pnl_usdt: number;
  r_mult: number;
  hold_hours: number;
  opened_at: string;
  closed_at: string | null;
};

export type SensitivityItem = {
  param: string;
  optimal_value: number | boolean;
  default_value: number | boolean;
  avg_pnl_spread: number;
  base_avg_pnl: number;
};

export type BacktestReport = {
  generated_at: string;
  dataset: {
    source: string;
    days: number;
    symbols_count: number;
    bars_count: number;
    train_bars: number;
    val_bars: number;
  };
  config: {
    metric: string;
    min_trades: number;
    max_dd_pct: number;
    train_ratio: number;
    trials_requested: number;
    unique_evaluations: number;
    elapsed_sec: number;
  };
  optimal: {
    params: Record<string, number | boolean>;
    generalizes_oos: boolean;
    train: BacktestMetrics;
    val: BacktestMetrics;
    full: BacktestMetrics;
    by_side: Record<string, BacktestMetrics>;
    by_reason: Record<string, BacktestMetrics>;
    by_score: Record<string, BacktestMetrics>;
    equity_curve: EquityPoint[];
    trades: SimulatedTrade[];
  };
  presets: Record<
    string,
    {
      params: Record<string, number | boolean>;
      train: BacktestMetrics;
      val: BacktestMetrics;
      full: BacktestMetrics;
      equity_curve?: EquityPoint[];
    }
  >;
  robustness?: {
    seeds: number[];
    runs: {
      seed: number;
      v1_avg_pnl: number;
      v1_total_pnl: number;
      var4_avg_pnl: number;
      var4_total_pnl: number;
      opt_avg_pnl: number;
      opt_total_pnl: number;
      opt_winrate: number;
      opt_pf: number;
      opt_dd_pct: number;
      opt_trades: number;
    }[];
    mean_v1_avg_pnl: number;
    mean_var4_avg_pnl: number;
    mean_opt_avg_pnl: number;
    mean_v1_total_pnl: number;
    mean_var4_total_pnl: number;
    mean_opt_total_pnl: number;
    mean_opt_winrate: number;
    mean_opt_pf: number;
  };
  sensitivity: SensitivityItem[];
};

const PARAM_LABELS: Record<string, string> = Object.fromEntries(
  GROUPS.flatMap((g) => g.fields.map((f) => [f.key, f.label])),
);

const PRESET_TITLES: Record<string, string> = {
  v1_initial: "v1 (исходная стратегия)",
  best_var4: "best_var4 (предыдущая)",
  classic_be_no_trail: "Классический БУ (без трейла)",
  wide_trail_oi_drop: "Широкий трейл + падение OI",
  short_only_strict: "Только SHORT (строгий)",
};

function fmtParamVal(v: number | boolean | undefined) {
  if (typeof v === "boolean") return v ? "Да" : "Нет";
  if (v === undefined) return "—";
  return String(v);
}

function buildPolyline(curve: EquityPoint[] | undefined, minV: number, maxV: number, w: number, h: number) {
  if (!curve || curve.length === 0) return "";
  const span = maxV - minV || 1;
  return curve
    .map((pt, i) => {
      const x = (i / Math.max(1, curve.length - 1)) * w;
      const y = h - 12 - ((pt.equity - minV) / span) * (h - 24);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

type Props = {
  initial: BacktestReport | null;
  onApplyParams?: (params: Record<string, number | boolean>, saveToDb: boolean) => Promise<void> | void;
};

export default function BacktestView({ initial, onApplyParams }: Props) {
  const [report, setReport] = useState<BacktestReport | null>(initial);
  const [source, setSource] = useState("auto");
  const [metric, setMetric] = useState("avg_pnl_usdt");
  const [days, setDays] = useState(45);
  const [trials, setTrials] = useState(250);
  const [minTrades, setMinTrades] = useState(35);
  const [withRobustness, setWithRobustness] = useState(false);
  const [showDetails, setShowDetails] = useState(false);

  const [running, setRunning] = useState(false);
  const [applying, setApplying] = useState(false);
  const [statusMsg, setStatusMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function runOptimization() {
    setRunning(true);
    setStatusMsg({ ok: true, text: "Идёт многоэтапный бэктест и поиск параметров с максимальным средним PnL…" });
    try {
      const res = await fetch("/api/backtest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source,
          metric,
          days,
          symbols: 24,
          trials,
          minTrades,
          maxDd: 25,
          withRobustness,
        }),
      });
      const data = await res.json();
      if (res.ok && data.report) {
        setReport(data.report);
        setStatusMsg({
          ok: true,
          text: `Автонастройка завершена за ${data.report.config.elapsed_sec}с (${data.report.config.unique_evaluations} уникальных конфигураций). Нажмите «Применить оптимальные параметры», чтобы сохранить их.`,
        });
      } else {
        setStatusMsg({ ok: false, text: data.error || "Ошибка запуска бэктеста" });
      }
    } catch {
      setStatusMsg({ ok: false, text: "Сетевая ошибка при вызове /api/backtest" });
    } finally {
      setRunning(false);
    }
  }

  async function handleApply(paramsToApply: Record<string, number | boolean>, label: string) {
    setApplying(true);
    setStatusMsg(null);
    try {
      if (onApplyParams) {
        await onApplyParams(paramsToApply, true);
        setStatusMsg({
          ok: true,
          text: `${label}: параметры подставлены в форму ниже и сохранены в PostgreSQL! Бот применит их на следующем цикле.`,
        });
      } else {
        const res = await fetch("/api/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(paramsToApply),
        });
        const j = await res.json().catch(() => ({}));
        if (res.ok) {
          setStatusMsg({
            ok: true,
            text: `${label}: параметры сохранены в PostgreSQL! Бот применит их на следующем цикле.`,
          });
        } else {
          setStatusMsg({ ok: false, text: j.error || "Не удалось сохранить настройки в БД" });
        }
      }
    } catch {
      setStatusMsg({ ok: false, text: "Ошибка сохранения параметров" });
    } finally {
      setApplying(false);
    }
  }

  const inputCls =
    "w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-emerald-500";

  const opt = report?.optimal;
  const var4 = report?.presets?.best_var4;
  const v1 = report?.presets?.v1_initial;

  const W = 820;
  const H = 210;
  const allEquities = [
    ...(opt?.equity_curve?.map((p) => p.equity) ?? []),
    ...(var4?.equity_curve?.map((p) => p.equity) ?? []),
    ...(v1?.equity_curve?.map((p) => p.equity) ?? []),
    1000,
  ];
  const minEq = Math.min(...allEquities);
  const maxEq = Math.max(...allEquities);

  const optLine = buildPolyline(opt?.equity_curve, minEq, maxEq, W, H);
  const var4Line = buildPolyline(var4?.equity_curve, minEq, maxEq, W, H);
  const v1Line = buildPolyline(v1?.equity_curve, minEq, maxEq, W, H);

  const sensitivityMap = new Map(report?.sensitivity?.map((s) => [s.param, s]) ?? []);

  return (
    <section id="autotune" className="scroll-mt-6 rounded-xl border border-emerald-500/30 bg-slate-900/75 p-5 shadow-lg shadow-emerald-950/10">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="rounded bg-emerald-500/15 px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-emerald-300">
              Автонастройка
            </span>
            <h2 className="text-base font-semibold text-slate-100">
              Оптимизация параметров стратегии на максимум среднего PnL
            </h2>
          </div>
          <p className="mt-1 text-sm text-slate-400">
            Прогоняет исторический бэктест по вселенной микрокапов, отсеивает переобучение на отложенной выборке (Out-of-Sample 30%) и применяет оптимальные пороги напрямую в настройки бота.
          </p>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Источник истории</span>
          <select className={inputCls} value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="auto">Авто (Кэш → Bybit API → Модель)</option>
            <option value="bybit">Bybit v5 API (скачать свежие)</option>
            <option value="cache">Локальный кэш (bot/data)</option>
            <option value="synthetic">Калиброванная микроструктура</option>
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Целевая метрика</span>
          <select className={inputCls} value={metric} onChange={(e) => setMetric(e.target.value)}>
            <option value="avg_pnl_usdt">Макс. средний PnL ($/сделку)</option>
            <option value="avg_pnl_pct">Макс. средний PnL (% позиции)</option>
            <option value="avg_r">Макс. ожидание в R</option>
            <option value="total_pnl_usdt">Макс. суммарный PnL ($)</option>
          </select>
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Период истории, дней</span>
          <input
            type="number"
            min={7}
            max={90}
            className={inputCls}
            value={days}
            onChange={(e) => setDays(Number(e.target.value) || 45)}
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Бюджет поиска (trials)</span>
          <input
            type="number"
            min={40}
            max={800}
            step={50}
            className={inputCls}
            value={trials}
            onChange={(e) => setTrials(Number(e.target.value) || 250)}
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Мин. число сделок</span>
          <input
            type="number"
            min={10}
            max={150}
            className={inputCls}
            value={minTrades}
            onChange={(e) => setMinTrades(Number(e.target.value) || 35)}
          />
        </label>
      </div>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-800/80 pt-4">
        <label className="flex items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={withRobustness}
            onChange={(e) => setWithRobustness(e.target.checked)}
            className="h-4 w-4 accent-emerald-500"
          />
          Включить стресс-проверку на 5 независимых рыночных выборках (+10–15 сек)
        </label>

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={runOptimization}
            disabled={running || applying}
            className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
          >
            {running ? "Идёт оптимизация…" : "▶ Запустить бэктест и автонастройку"}
          </button>
          {opt && (
            <button
              type="button"
              onClick={() => handleApply(opt.params, "Оптимум AUTOTUNED")}
              disabled={running || applying}
              className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-4 py-2 text-sm font-medium text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-50"
            >
              {applying ? "Применение…" : "✓ Применить оптимальные параметры"}
            </button>
          )}
        </div>
      </div>

      {statusMsg && (
        <p className={`mt-3 text-sm ${statusMsg.ok ? "text-emerald-400" : "text-rose-400"}`}>{statusMsg.text}</p>
      )}

      {!report || !opt ? (
        <div className="mt-4">
          <Empty>Отчёт бэктеста пока не создан. Нажмите «Запустить бэктест и автонастройку» выше.</Empty>
        </div>
      ) : (
        <div className="mt-5 space-y-5">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat
              label="Средний PnL / сделку"
              value={fmtMoney(opt.full.avg_pnl_usdt)}
              tone={pnlColor(opt.full.avg_pnl_usdt)}
              sub={`${fmtPct(opt.full.avg_pnl_pct)} · ${opt.full.avg_r > 0 ? "+" : ""}${opt.full.avg_r.toFixed(2)}R (было ${fmtMoney(var4?.full.avg_pnl_usdt)})`}
            />
            <Stat
              label="Чистый PnL (полный)"
              value={fmtMoney(opt.full.total_pnl_usdt)}
              tone={pnlColor(opt.full.total_pnl_usdt)}
              sub={`${fmtPct(opt.full.return_pct)} к депозиту · ${opt.full.trades} сделок`}
            />
            <Stat
              label="Винрейт · Profit Factor"
              value={`${opt.full.winrate.toFixed(1)}% · ${opt.full.profit_factor.toFixed(2)}`}
              sub={`Макс. просадка ${(opt.full.max_drawdown_pct ?? 0).toFixed(1)}% · Sharpe ${(opt.full.sharpe ?? 0).toFixed(2)}`}
            />
            <Stat
              label="Out-of-Sample (Validation)"
              value={fmtMoney(opt.val.avg_pnl_usdt)}
              tone={pnlColor(opt.val.avg_pnl_usdt)}
              sub={`WR ${opt.val.winrate.toFixed(1)}% · ${opt.val.trades} сд. вне обучения`}
            />
          </div>

          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-semibold uppercase tracking-wide text-slate-400">
                Кривая капитала бэктеста ($1 000 старт)
              </span>
              <div className="flex flex-wrap gap-4 text-xs">
                <span className="flex items-center gap-1.5 text-emerald-300">
                  <span className="inline-block h-0.5 w-4 bg-emerald-400" /> AUTOTUNED (${opt.full.final_equity?.toFixed(0)})
                </span>
                {var4 && (
                  <span className="flex items-center gap-1.5 text-sky-300">
                    <span className="inline-block h-0.5 w-4 bg-sky-400" /> best_var4 (${var4.full.final_equity?.toFixed(0)})
                  </span>
                )}
                {v1 && (
                  <span className="flex items-center gap-1.5 text-slate-400">
                    <span className="inline-block h-0.5 w-4 bg-slate-500" /> v1 (${v1.full.final_equity?.toFixed(0)})
                  </span>
                )}
              </div>
            </div>
            <svg viewBox={`0 0 ${W} ${H}`} className="h-48 w-full" preserveAspectRatio="none">
              {v1Line && (
                <polyline
                  fill="none"
                  stroke="#64748b"
                  strokeWidth="1.5"
                  strokeDasharray="4 4"
                  points={v1Line}
                  vectorEffect="non-scaling-stroke"
                />
              )}
              {var4Line && (
                <polyline
                  fill="none"
                  stroke="#38bdf8"
                  strokeWidth="1.8"
                  strokeDasharray="6 3"
                  points={var4Line}
                  vectorEffect="non-scaling-stroke"
                />
              )}
              {optLine && (
                <>
                  <polyline
                    fill="rgba(52,211,153,0.08)"
                    stroke="none"
                    points={`0,${H} ${optLine} ${W},${H}`}
                  />
                  <polyline
                    fill="none"
                    stroke="#34d399"
                    strokeWidth="2.4"
                    points={optLine}
                    vectorEffect="non-scaling-stroke"
                  />
                </>
              )}
            </svg>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
              <span>
                Источник: {report.dataset.source} · {report.dataset.days} дн. · {report.dataset.symbols_count} монет ·{" "}
                проверено {report.config.unique_evaluations} конфигураций ({report.config.elapsed_sec}с)
              </span>
              <button
                type="button"
                onClick={() => setShowDetails((prev) => !prev)}
                className="font-medium text-emerald-400 hover:text-emerald-300"
              >
                {showDetails
                  ? "Скрыть детальные таблицы бэктеста ▴"
                  : "Показать сравнение пресетов, параметры и сделки бэктеста ▾"}
              </button>
            </div>
          </div>

          {showDetails && (
            <div className="space-y-5 pt-1">
              <Card title="Сравнение пресетов и проверка вне выборки (Train 70% / Validation 30%)">
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b border-slate-800">
                        <th className={th}>Вариант параметров</th>
                        <th className={th}>Сделок</th>
                        <th className={th}>Винрейт</th>
                        <th className={th}>Ср. PnL ($)</th>
                        <th className={th}>Train ср.</th>
                        <th className={th}>OOS Val ср.</th>
                        <th className={th}>Всего PnL</th>
                        <th className={th}>PF</th>
                        <th className={th}>Max DD</th>
                        <th className={th}>Действие</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr className="border-b border-emerald-500/20 bg-emerald-500/5">
                        <td className={`${td} font-semibold text-emerald-300`}>★ AUTOTUNED (Оптимум)</td>
                        <td className={td}>{opt.full.trades}</td>
                        <td className={td}>{opt.full.winrate.toFixed(1)}%</td>
                        <td className={`${td} font-semibold ${pnlColor(opt.full.avg_pnl_usdt)}`}>{fmtMoney(opt.full.avg_pnl_usdt)}</td>
                        <td className={`${td} ${pnlColor(opt.train.avg_pnl_usdt)}`}>{fmtMoney(opt.train.avg_pnl_usdt)}</td>
                        <td className={`${td} ${pnlColor(opt.val.avg_pnl_usdt)}`}>{fmtMoney(opt.val.avg_pnl_usdt)}</td>
                        <td className={`${td} font-semibold ${pnlColor(opt.full.total_pnl_usdt)}`}>{fmtMoney(opt.full.total_pnl_usdt)}</td>
                        <td className={td}>{opt.full.profit_factor.toFixed(2)}</td>
                        <td className={td}>{(opt.full.max_drawdown_pct ?? 0).toFixed(1)}%</td>
                        <td className={td}>
                          <button
                            type="button"
                            disabled={applying}
                            onClick={() => handleApply(opt.params, "Оптимум AUTOTUNED")}
                            className="rounded bg-emerald-500/20 px-2.5 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-500/30"
                          >
                            Применить
                          </button>
                        </td>
                      </tr>
                      {Object.entries(report.presets).map(([key, pr]) => (
                        <tr key={key} className="border-t border-slate-800/80">
                          <td className={`${td} text-slate-200`}>{PRESET_TITLES[key] ?? key}</td>
                          <td className={td}>{pr.full.trades}</td>
                          <td className={td}>{pr.full.winrate.toFixed(1)}%</td>
                          <td className={`${td} ${pnlColor(pr.full.avg_pnl_usdt)}`}>{fmtMoney(pr.full.avg_pnl_usdt)}</td>
                          <td className={`${td} ${pnlColor(pr.train.avg_pnl_usdt)}`}>{fmtMoney(pr.train.avg_pnl_usdt)}</td>
                          <td className={`${td} ${pnlColor(pr.val.avg_pnl_usdt)}`}>{fmtMoney(pr.val.avg_pnl_usdt)}</td>
                          <td className={`${td} ${pnlColor(pr.full.total_pnl_usdt)}`}>{fmtMoney(pr.full.total_pnl_usdt)}</td>
                          <td className={td}>{pr.full.profit_factor.toFixed(2)}</td>
                          <td className={td}>{(pr.full.max_drawdown_pct ?? 0).toFixed(1)}%</td>
                          <td className={td}>
                            <button
                              type="button"
                              disabled={applying}
                              onClick={() => handleApply(pr.params, PRESET_TITLES[key] ?? key)}
                              className="rounded border border-slate-700 px-2.5 py-1 text-xs text-slate-300 hover:border-slate-500"
                            >
                              Выбрать
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>

              {report.robustness && (
                <Card title="Кросс-валидация на 5 независимых рыночных выборках (вне обучения)">
                  <div className="overflow-x-auto">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-slate-800">
                          <th className={th}>Выборка</th>
                          <th className={th}>v1 Ср. PnL</th>
                          <th className={th}>best_var4 Ср. PnL</th>
                          <th className={th}>AUTOTUNED Ср. PnL</th>
                          <th className={th}>AUTOTUNED Всего</th>
                          <th className={th}>Сделок</th>
                          <th className={th}>Winrate</th>
                          <th className={th}>PF</th>
                        </tr>
                      </thead>
                      <tbody>
                        {report.robustness.runs.map((r) => (
                          <tr key={r.seed} className="border-t border-slate-800/70">
                            <td className={td}>Рынок #{r.seed}</td>
                            <td className={`${td} ${pnlColor(r.v1_avg_pnl)}`}>{fmtMoney(r.v1_avg_pnl)}</td>
                            <td className={`${td} ${pnlColor(r.var4_avg_pnl)}`}>{fmtMoney(r.var4_avg_pnl)}</td>
                            <td className={`${td} font-semibold ${pnlColor(r.opt_avg_pnl)}`}>{fmtMoney(r.opt_avg_pnl)}</td>
                            <td className={`${td} ${pnlColor(r.opt_total_pnl)}`}>{fmtMoney(r.opt_total_pnl)}</td>
                            <td className={td}>{r.opt_trades}</td>
                            <td className={td}>{r.opt_winrate.toFixed(1)}%</td>
                            <td className={td}>{r.opt_pf.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Card>
              )}

              <div className="grid gap-5 lg:grid-cols-2">
                <Card title="Сравнение параметров оптимума с best_var4">
                  <div className="max-h-[400px] overflow-y-auto">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-slate-800">
                          <th className={th}>Параметр</th>
                          <th className={th}>Было</th>
                          <th className={th}>Оптимум</th>
                          <th className={th}>Влияние Δ$</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(opt.params).map(([key, val]) => {
                          const prev = var4?.params?.[key];
                          const changed = prev !== undefined && prev !== val;
                          const sens = sensitivityMap.get(key);
                          return (
                            <tr key={key} className="border-t border-slate-800/70">
                              <td className={td}>
                                <div className="font-medium text-slate-200">{PARAM_LABELS[key] ?? key}</div>
                                <div className="font-mono text-[11px] text-slate-500">{key}</div>
                              </td>
                              <td className={`${td} text-slate-400`}>{fmtParamVal(prev)}</td>
                              <td className={`${td} font-semibold ${changed ? "text-emerald-300" : "text-slate-300"}`}>
                                {fmtParamVal(val)}
                              </td>
                              <td className={`${td} text-slate-400`}>
                                {sens ? `$${sens.avg_pnl_spread.toFixed(2)}` : "—"}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </Card>

                <div className="space-y-5">
                  <Card title="По направлению (оптимум)">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-slate-800">
                          <th className={th}>Сторона</th>
                          <th className={th}>Сделок</th>
                          <th className={th}>Винрейт</th>
                          <th className={th}>Ср. PnL</th>
                          <th className={th}>Всего PnL</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(opt.by_side).map(([side, s]) => (
                          <tr key={side} className="border-t border-slate-800">
                            <td className={td}>
                              <SideBadge side={side} />
                            </td>
                            <td className={td}>{s.trades}</td>
                            <td className={td}>{s.trades ? `${s.winrate.toFixed(1)}%` : "—"}</td>
                            <td className={`${td} ${pnlColor(s.avg_pnl_usdt)}`}>{fmtMoney(s.avg_pnl_usdt)}</td>
                            <td className={`${td} ${pnlColor(s.total_pnl_usdt)}`}>{fmtMoney(s.total_pnl_usdt)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </Card>

                  <Card title="Причины закрытия (оптимум)">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-slate-800">
                          <th className={th}>Причина</th>
                          <th className={th}>Сделок</th>
                          <th className={th}>Ср. PnL</th>
                          <th className={th}>Всего PnL</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(opt.by_reason).map(([reason, s]) => (
                          <tr key={reason} className="border-t border-slate-800">
                            <td className={`${td} font-medium text-slate-200`}>{reason}</td>
                            <td className={td}>{s.trades}</td>
                            <td className={`${td} ${pnlColor(s.avg_pnl_usdt)}`}>{fmtMoney(s.avg_pnl_usdt)}</td>
                            <td className={`${td} ${pnlColor(s.total_pnl_usdt)}`}>{fmtMoney(s.total_pnl_usdt)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </Card>
                </div>
              </div>

              <Card title="Последние сделки бэктеста (оптимум)">
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b border-slate-800">
                        <th className={th}>Монета</th>
                        <th className={th}>Сторона</th>
                        <th className={th}>Score</th>
                        <th className={th}>Вход</th>
                        <th className={th}>Выход</th>
                        <th className={th}>Длит.</th>
                        <th className={th}>Причина</th>
                        <th className={th}>R</th>
                        <th className={th}>PnL</th>
                      </tr>
                    </thead>
                    <tbody>
                      {opt.trades.slice(-15).reverse().map((t, i) => (
                        <tr key={`${t.symbol}-${t.opened_at}-${i}`} className="border-t border-slate-800/70">
                          <td className={`${td} font-medium text-slate-100`}>{t.symbol}</td>
                          <td className={td}>
                            <SideBadge side={t.side} />
                          </td>
                          <td className={td}>{t.score.toFixed(0)}</td>
                          <td className={td}>{fmtPrice(t.entry)}</td>
                          <td className={td}>{fmtPrice(t.exit_price)}</td>
                          <td className={td}>{t.hold_hours.toFixed(1)}ч</td>
                          <td className={td}>
                            <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">{t.close_reason}</span>
                          </td>
                          <td className={`${td} ${pnlColor(t.r_mult)}`}>
                            {t.r_mult > 0 ? "+" : ""}
                            {t.r_mult.toFixed(2)}R
                          </td>
                          <td className={`${td} font-medium ${pnlColor(t.pnl_usdt)}`}>
                            {fmtMoney(t.pnl_usdt)} <span className="text-xs text-slate-500">({fmtPct(t.pnl_pct)})</span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
