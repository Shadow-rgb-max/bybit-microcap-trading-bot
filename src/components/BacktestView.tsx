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
  trimmed_avg_pnl_usdt?: number;
  std_pnl_usdt?: number;
  stderr_pnl_usdt?: number;
  t_stat?: number;
  lcb_avg_pnl_usdt?: number;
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

export type WalkForwardFold = {
  fold: number;
  train_bars: number;
  oos_bars: number;
  train: BacktestMetrics;
  oos: BacktestMetrics;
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
  methodology?: string;
  dataset: {
    source: string;
    days: number;
    symbols_count: number;
    bars_count: number;
    train_bars: number;
    val_bars: number;
    embargo_bars?: number;
    wf_folds?: number;
    wf_oos_bars?: number;
    holdout_bars?: number;
  };
  config: {
    metric: string;
    selection_criterion?: string;
    min_trades: number;
    min_oos_trades?: number;
    min_holdout_trades?: number;
    max_dd_pct: number;
    wf_folds?: number;
    holdout_ratio?: number;
    slippage_pct?: number;
    fee_pct?: number;
    hypotheses_tested_on_wf?: number;
    trials_requested: number;
    unique_evaluations: number;
    elapsed_sec: number;
  };
  optimal: {
    params: Record<string, number | boolean>;
    changed_params_count?: number;
    generalizes_oos: boolean;
    validation_checks?: Record<string, boolean>;
    wfe?: number;
    profitable_folds?: number;
    active_folds?: number;
    stability?: {
      stability_ratio: number;
      mean_neighbor_wf_score: number;
      mean_neighbor_oos_avg: number;
      min_neighbor_oos_avg: number;
      plateau_score: number;
    };
    train: BacktestMetrics;
    wf_oos?: BacktestMetrics;
    val: BacktestMetrics;
    holdout?: BacktestMetrics;
    all_oos?: BacktestMetrics;
    rolling_wfa?: {
      summary: BacktestMetrics;
      windows: Array<{
        window: string;
        trades: number;
        winrate: number;
        avg_pnl_usdt: number;
        total_pnl_usdt: number;
        profit_factor: number;
      }>;
    };
    full: BacktestMetrics;
    walk_forward_folds?: WalkForwardFold[];
    by_side: Record<string, BacktestMetrics>;
    by_reason: Record<string, BacktestMetrics>;
    by_score: Record<string, BacktestMetrics>;
    equity_curve: EquityPoint[];
    wf_oos_curve?: EquityPoint[];
    trades: SimulatedTrade[];
  };
  presets: Record<
    string,
    {
      params: Record<string, number | boolean>;
      train: BacktestMetrics;
      wf_oos?: BacktestMetrics;
      val: BacktestMetrics;
      holdout?: BacktestMetrics;
      full: BacktestMetrics;
      wfe?: number;
      profitable_folds?: number;
      active_folds?: number;
      equity_curve?: EquityPoint[];
    }
  >;
  leaderboard: Array<{
    params: Record<string, number | boolean>;
    generalizes: boolean;
    selection_score?: number;
    stability_ratio?: number;
    wfe?: number;
    train: BacktestMetrics;
    wf_oos?: BacktestMetrics;
    val: BacktestMetrics;
    holdout?: BacktestMetrics;
    full: BacktestMetrics;
  }>;
  sensitivity: SensitivityItem[];
  robustness?: {
    seeds: number[];
    runs: Array<{
      seed: number;
      regime?: string;
      v1_avg_pnl: number;
      v1_total_pnl: number;
      v1_trades: number;
      var4_avg_pnl: number;
      var4_total_pnl: number;
      var4_trades: number;
      opt_avg_pnl: number;
      opt_lcb_pnl?: number;
      opt_total_pnl: number;
      opt_winrate: number;
      opt_pf: number;
      opt_dd_pct: number;
      opt_trades: number;
    }>;
    mean_v1_avg_pnl: number;
    mean_var4_avg_pnl: number;
    mean_opt_avg_pnl: number;
    mean_v1_total_pnl: number;
    mean_var4_total_pnl: number;
    mean_opt_total_pnl: number;
    mean_opt_winrate: number;
    mean_opt_pf: number;
  };
};

const FIELD_LABELS: Record<string, string> = {};
for (const g of GROUPS) {
  for (const f of g.fields) {
    FIELD_LABELS[f.key] = f.label;
  }
}

const PRESET_TITLES: Record<string, string> = {
  v1_initial: "v1 (исходная конфигурация)",
  best_var4: "best_var4 (базовая точка отсчёта)",
  classic_be_no_trail: "Классический БУ (без трейла)",
  balanced_trail_oi: "Сбалансированный трейл + OI drop",
  wide_trail_oi_drop: "Широкий трейл + падение OI",
  short_only_strict: "Только SHORT (строгий)",
};

const CHECK_LABELS: Record<string, string> = {
  sufficient_oos_trades: "Достаточно сделок на WF OOS и Holdout",
  positive_wf_lcb: "Положительная нижняя граница LCB на WF OOS",
  fold_consistency: "Прибыль минимум на 75% фолдов Walk-Forward",
  positive_holdout: "Прибыль на закрытом Holdout-тесте (20%)",
  healthy_wfe: "Walk-Forward Efficiency ≥ 0.45 (нет обвала OOS к Train)",
  plateau_stable: "Устойчивое плато при сдвиге параметров ±1 шаг",
  drawdown_ok: "Просадка в пределах лимита на OOS и Holdout",
  beats_baseline_oos: "Не хуже базового best_var4 строго вне выборки",
};

function fmtVal(v: number | boolean | undefined): string {
  if (v === undefined) return "—";
  if (typeof v === "boolean") return v ? "Да" : "Нет";
  return Number.isInteger(v) ? String(v) : String(Number(v.toFixed(4)));
}

function buildPolyline(curve: EquityPoint[] | undefined, minEq: number, maxEq: number, w: number, h: number): string {
  if (!curve || curve.length === 0) return "";
  const span = maxEq - minEq || 1;
  const n = Math.max(1, curve.length - 1);
  return curve
    .map((pt, idx) => {
      const x = (idx / n) * w;
      const y = h - 12 - ((pt.equity - minEq) / span) * (h - 24);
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
  const [days, setDays] = useState(initial?.dataset?.days ?? 60);
  const [symbols, setSymbols] = useState(initial?.dataset?.symbols_count ? Math.min(40, initial.dataset.symbols_count + 2) : 24);
  const [trials, setTrials] = useState(260);
  const [minTrades, setMinTrades] = useState(initial?.config?.min_trades ?? 45);
  const [wfFolds, setWfFolds] = useState(initial?.config?.wf_folds ?? 4);
  const [slippagePct, setSlippagePct] = useState(initial?.config?.slippage_pct ?? 0.08);
  const [metric, setMetric] = useState("avg_pnl_usdt");
  const [withRobustness, setWithRobustness] = useState(true);

  const [running, setRunning] = useState(false);
  const [applying, setApplying] = useState(false);
  const [showDetails, setShowDetails] = useState(false);
  const [banner, setBanner] = useState<{ ok: boolean; text: string } | null>(null);

  async function runOptimization() {
    setRunning(true);
    setBanner(null);
    try {
      const res = await fetch("/api/backtest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source,
          days,
          symbols,
          trials,
          minTrades,
          wfFolds,
          slippagePct,
          metric,
          withRobustness,
          applyDb: false,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.ok) {
        setBanner({ ok: false, text: data.error || "Не удалось выполнить бэктест" });
      } else {
        setReport(data.report);
        const opt = data.report?.optimal;
        const wf = opt?.wf_oos ?? opt?.val;
        const ho = opt?.holdout ?? opt?.val;
        setBanner({
          ok: Boolean(opt?.generalizes_oos),
          text: opt?.generalizes_oos
            ? `Честный Walk-Forward завершён: WF OOS ср. PnL ${fmtMoney(wf?.avg_pnl_usdt)} (${wf?.trades} сд.), закрытый Holdout ${fmtMoney(ho?.avg_pnl_usdt)} (${ho?.trades} сд.). Допуск пройден.`
            : `Расчёт завершён, но защита от переобучения отклонила параметры (WF OOS ${fmtMoney(wf?.avg_pnl_usdt)}, Holdout ${fmtMoney(ho?.avg_pnl_usdt)}). Рекомендуется увеличить число дней истории или оставить базовые настройки.`,
        });
      }
    } catch {
      setBanner({ ok: false, text: "Сетевая ошибка при запуске автонастройки" });
    } finally {
      setRunning(false);
    }
  }

  async function applyParams(paramsToApply: Record<string, number | boolean>, label: string, requireConfirm = false) {
    if (requireConfirm) {
      const proceed = confirm(
        "Внимание: этот набор НЕ прошёл строгую анти-подгоночную проверку Walk-Forward + Holdout. Все равно применить его в настройки?",
      );
      if (!proceed) return;
    }
    setApplying(true);
    setBanner(null);
    try {
      if (onApplyParams) {
        await onApplyParams(paramsToApply, true);
        setBanner({
          ok: true,
          text: `Параметры (${label}) подставлены в форму ниже и сохранены. Бот применит их на следующем цикле.`,
        });
      } else {
        const res = await fetch("/api/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(paramsToApply),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.ok) {
          setBanner({ ok: false, text: data.error || "Ошибка сохранения параметров" });
        } else {
          setBanner({
            ok: true,
            text: `Параметры (${label}) сохранены в настройки бота.`,
          });
        }
      }
    } catch {
      setBanner({ ok: false, text: "Ошибка сохранения параметров" });
    } finally {
      setApplying(false);
    }
  }

  const inputCls =
    "w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-emerald-500";

  const opt = report?.optimal;
  const optWf = opt?.wf_oos ?? opt?.val;
  const optHold = opt?.holdout ?? opt?.val;
  const optAllOos = opt?.all_oos ?? optWf;
  const var4 = report?.presets?.best_var4;
  const var4Wf = var4?.wf_oos ?? var4?.val;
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
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-emerald-500/15 px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-emerald-300">
              Честный Walk-Forward
            </span>
            <h2 className="text-base font-semibold text-slate-100">
              Автонастройка параметров без переобучения (Purged Walk-Forward + закрытый Holdout)
            </h2>
          </div>
          <p className="mt-1 text-sm text-slate-400">
            Никакого ранжирования по полному периоду: гипотезы ищутся только на раннем контуре, отбираются по {report?.config?.wf_folds ?? wfFolds}{" "}
            непересекающимся OOS-фолдам с учётом проскальзывания, LCB и плато устойчивости, а затем проходят слепой экзамен на закрытом Holdout (20%).
          </p>
        </div>

        {opt && (
          <button
            onClick={() => applyParams(opt.params, "Walk-Forward оптимум", !opt.generalizes_oos)}
            disabled={applying || running}
            className={`rounded-lg px-4 py-2 text-sm font-semibold disabled:opacity-50 ${
              opt.generalizes_oos
                ? "bg-emerald-500 text-slate-950 hover:bg-emerald-400"
                : "border border-amber-500/50 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
            }`}
          >
            {applying
              ? "Применение…"
              : opt.generalizes_oos
                ? "✓ Применить проверенные параметры"
                : "⚠ Применить (не пройден OOS-гейт)"}
          </button>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-7">
        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Источник истории</span>
          <select className={inputCls} value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="auto">Авто (кэш → Bybit → сим.)</option>
            <option value="bybit">Bybit v5 API (живой рынок)</option>
            <option value="cache">Локальный кэш</option>
            <option value="synthetic">Нестационарная сим.</option>
          </select>
        </label>

        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Целевая метрика (OOS)</span>
          <select className={inputCls} value={metric} onChange={(e) => setMetric(e.target.value)}>
            <option value="avg_pnl_usdt">Ср. PnL ($ · LCB + Trimmed)</option>
            <option value="avg_pnl_pct">Ср. PnL (% позиции)</option>
            <option value="avg_r">Ср. R-мультипликатор</option>
            <option value="total_pnl_usdt">Суммарный PnL ($)</option>
          </select>
        </label>

        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Дней истории</span>
          <input
            type="number"
            min={14}
            max={120}
            className={inputCls}
            value={days}
            onChange={(e) => setDays(Number(e.target.value) || 60)}
          />
        </label>

        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Монет / Итераций</span>
          <div className="grid grid-cols-2 gap-1.5">
            <input
              type="number"
              min={6}
              max={40}
              title="Число монет"
              className={inputCls}
              value={symbols}
              onChange={(e) => setSymbols(Number(e.target.value) || 24)}
            />
            <input
              type="number"
              min={60}
              max={800}
              step={20}
              title="Итераций поиска"
              className={inputCls}
              value={trials}
              onChange={(e) => setTrials(Number(e.target.value) || 260)}
            />
          </div>
        </label>

        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">WF фолдов / Мин. сд.</span>
          <div className="grid grid-cols-2 gap-1.5">
            <input
              type="number"
              min={2}
              max={6}
              title="Число Purged Walk-Forward фолдов"
              className={inputCls}
              value={wfFolds}
              onChange={(e) => setWfFolds(Number(e.target.value) || 4)}
            />
            <input
              type="number"
              min={15}
              max={200}
              title="Мин. сделок за период"
              className={inputCls}
              value={minTrades}
              onChange={(e) => setMinTrades(Number(e.target.value) || 45)}
            />
          </div>
        </label>

        <label className="block">
          <span className="mb-1 block text-xs text-slate-400">Проскальз./ногу, %</span>
          <input
            type="number"
            min={0}
            max={0.5}
            step={0.02}
            className={inputCls}
            value={slippagePct}
            onChange={(e) => setSlippagePct(Number(e.target.value))}
          />
        </label>

        <div className="flex flex-col justify-end">
          <button
            onClick={runOptimization}
            disabled={running}
            className="w-full rounded-lg border border-emerald-500/60 bg-emerald-500/15 px-3 py-2 text-sm font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
          >
            {running ? "Идёт WF-тест…" : "▶ Запустить Walk-Forward"}
          </button>
        </div>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
        <label className="inline-flex cursor-pointer items-center gap-2">
          <input
            type="checkbox"
            checked={withRobustness}
            onChange={(e) => setWithRobustness(e.target.checked)}
            className="h-3.5 w-3.5 accent-emerald-500"
          />
          <span>Включить стресс-тест на 5 рынках со сдвигом режимов и повышенным проскальзыванием</span>
        </label>
        {report && (
          <span className="text-slate-500">
            Источник: <b className="text-slate-300">{report.dataset.source}</b> · {report.dataset.days} дн. · проскальзывание{" "}
            {report.config.slippage_pct ?? 0.08}%/ногу + комиссия {report.config.fee_pct ?? 0.11}% · карантин{" "}
            {((report.dataset.embargo_bars ?? 96) * 15) / 60}ч · {report.config.unique_evaluations} прогонов за {report.config.elapsed_sec}с
          </span>
        )}
      </div>

      {banner && (
        <div
          className={`mt-3 rounded-lg border px-3.5 py-2.5 text-sm ${
            banner.ok
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
              : "border-amber-500/40 bg-amber-500/10 text-amber-200"
          }`}
        >
          {banner.text}
        </div>
      )}

      {!opt ? (
        <div className="mt-4">
          <Empty>Отчёт автонастройки пока не создан. Нажмите «▶ Запустить Walk-Forward» выше.</Empty>
        </div>
      ) : (
        <div className="mt-5 space-y-4">
          {/* Статус анти-подгоночного гейта */}
          <div
            className={`flex flex-wrap items-center justify-between gap-3 rounded-lg border px-3.5 py-2.5 text-xs ${
              opt.generalizes_oos
                ? "border-emerald-500/30 bg-emerald-950/30 text-emerald-200"
                : "border-amber-500/40 bg-amber-950/30 text-amber-200"
            }`}
          >
            <div>
              <b>{opt.generalizes_oos ? "✓ Анти-подгоночный аудит пройден:" : "⚠ Предупреждение защиты от подгонки:"}</b>{" "}
              прибыльных OOS-фолдов <b>{opt.profitable_folds ?? "—"}/{opt.active_folds ?? "—"}</b> · Walk-Forward Efficiency{" "}
              <b>{(opt.wfe ?? 1).toFixed(2)}</b> · устойчивость плато (±1 шаг){" "}
              <b>{((opt.stability?.stability_ratio ?? 1) * 100).toFixed(0)}%</b> · изменено параметров{" "}
              <b>{opt.changed_params_count ?? "—"}/26</b> (остальные сохранены от <code>best_var4</code>).
            </div>
            {opt.rolling_wfa && (
              <div className="text-slate-300">
                Скользящий слепой Rolling WFA:{" "}
                <b className={pnlColor(opt.rolling_wfa.summary.avg_pnl_usdt)}>{fmtMoney(opt.rolling_wfa.summary.avg_pnl_usdt)}/сд.</b> (
                {opt.rolling_wfa.summary.trades} сд., PF {opt.rolling_wfa.summary.profit_factor.toFixed(2)})
              </div>
            )}
          </div>

          {/* 4 главные карточки СТРОГО ВНЕ ВЫБОРКИ */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat
              label="Walk-Forward OOS (судья)"
              value={fmtMoney(optWf?.avg_pnl_usdt)}
              tone={pnlColor(optWf?.avg_pnl_usdt)}
              sub={`LCB ${fmtMoney(optWf?.lcb_avg_pnl_usdt)} · ${optWf?.trades ?? 0} сд. (база ${fmtMoney(var4Wf?.avg_pnl_usdt)})`}
            />
            <Stat
              label="Закрытый Holdout (20% слепой)"
              value={fmtMoney(optHold?.avg_pnl_usdt)}
              tone={pnlColor(optHold?.avg_pnl_usdt)}
              sub={`${optHold?.trades ?? 0} сд. · WR ${(optHold?.winrate ?? 0).toFixed(1)}% · PF ${(optHold?.profit_factor ?? 0).toFixed(2)}`}
            />
            <Stat
              label="Весь чистый OOS (WF + Holdout)"
              value={fmtMoney(optAllOos?.avg_pnl_usdt)}
              tone={pnlColor(optAllOos?.avg_pnl_usdt)}
              sub={`Всего ${fmtMoney(optAllOos?.total_pnl_usdt)} на ${optAllOos?.trades ?? 0} OOS-сделках`}
            />
            <Stat
              label="Риск и стат. значимость (WF)"
              value={`PF ${(optWf?.profit_factor ?? 0).toFixed(2)} · DD ${(optWf?.max_drawdown_pct ?? 0).toFixed(1)}%`}
              sub={`t-stat ${(optWf?.t_stat ?? 0).toFixed(2)} · WR ${(optWf?.winrate ?? 0).toFixed(1)}%`}
            />
          </div>

          <div className="grid gap-4 lg:grid-cols-12">
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 lg:col-span-6">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="font-medium text-slate-300">Сравнительная кривая капитала ($1 000 старт, с учётом проскальзывания)</span>
                <div className="flex flex-wrap gap-3">
                  <span className="flex items-center gap-1 text-emerald-300">
                    <span className="inline-block h-2 w-2 rounded-full bg-emerald-400" /> WF-Оптимум (${(opt.full.final_equity ?? 1000).toFixed(0)})
                  </span>
                  {var4 && (
                    <span className="flex items-center gap-1 text-sky-300">
                      <span className="inline-block h-2 w-2 rounded-full bg-sky-400" /> best_var4 (${(var4.full.final_equity ?? 1000).toFixed(0)})
                    </span>
                  )}
                  {v1 && (
                    <span className="flex items-center gap-1 text-slate-400">
                      <span className="inline-block h-2 w-2 rounded-full bg-slate-500" /> v1 (${(v1.full.final_equity ?? 1000).toFixed(0)})
                    </span>
                  )}
                </div>
              </div>
              <svg viewBox={`0 0 ${W} ${H}`} className="h-44 w-full" preserveAspectRatio="none">
                {v1Line && (
                  <polyline
                    fill="none"
                    stroke="#64748b"
                    strokeWidth="1.5"
                    strokeDasharray="4 3"
                    points={v1Line}
                    vectorEffect="non-scaling-stroke"
                  />
                )}
                {var4Line && (
                  <polyline fill="none" stroke="#38bdf8" strokeWidth="1.8" points={var4Line} vectorEffect="non-scaling-stroke" />
                )}
                {optLine && (
                  <>
                    <polyline fill="none" stroke="#34d399" strokeWidth="2.4" points={optLine} vectorEffect="non-scaling-stroke" />
                    <polyline fill="rgba(52,211,153,0.08)" stroke="none" points={`0,${H} ${optLine} ${W},${H}`} />
                  </>
                )}
              </svg>
            </div>

            <div className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950/60 p-3 lg:col-span-6">
              <div className="mb-2 text-xs font-medium text-slate-300">
                Честное сравнение строго вне выборки (Full показан только справочно)
              </div>
              <table className="w-full">
                <thead>
                  <tr className="border-b border-slate-800">
                    <th className={th}>Набор</th>
                    <th className={th}>WF сд.</th>
                    <th className={th}>WF Ср.$</th>
                    <th className={th}>WF LCB</th>
                    <th className={th}>Holdout</th>
                    <th className={th}>Full(спр.)</th>
                    <th className={th}></th>
                  </tr>
                </thead>
                <tbody>
                  <tr className="border-b border-emerald-500/20 bg-emerald-500/5">
                    <td className={`${td} font-semibold text-emerald-300`}>★ WF-OPT</td>
                    <td className={td}>{optWf?.trades ?? 0}</td>
                    <td className={`${td} font-semibold ${pnlColor(optWf?.avg_pnl_usdt)}`}>{fmtMoney(optWf?.avg_pnl_usdt)}</td>
                    <td className={`${td} ${pnlColor(optWf?.lcb_avg_pnl_usdt)}`}>{fmtMoney(optWf?.lcb_avg_pnl_usdt)}</td>
                    <td className={`${td} font-medium ${pnlColor(optHold?.avg_pnl_usdt)}`}>
                      {fmtMoney(optHold?.avg_pnl_usdt)} <span className="text-[11px] text-slate-500">({optHold?.trades ?? 0})</span>
                    </td>
                    <td className={`${td} text-slate-400`}>{fmtMoney(opt.full.avg_pnl_usdt)}</td>
                    <td className={td}>
                      <button
                        onClick={() => applyParams(opt.params, "WF-OPT", !opt.generalizes_oos)}
                        className="rounded border border-emerald-500/40 px-2 py-0.5 text-xs text-emerald-300 hover:bg-emerald-500/15"
                      >
                        Применить
                      </button>
                    </td>
                  </tr>
                  {Object.entries(report.presets).map(([key, pr]) => {
                    const pwf = pr.wf_oos ?? pr.val;
                    const pho = pr.holdout ?? pr.val;
                    return (
                      <tr key={key} className="border-t border-slate-800/80">
                        <td className={`${td} text-slate-200`}>{PRESET_TITLES[key] ?? key}</td>
                        <td className={td}>{pwf.trades}</td>
                        <td className={`${td} ${pnlColor(pwf.avg_pnl_usdt)}`}>{fmtMoney(pwf.avg_pnl_usdt)}</td>
                        <td className={`${td} ${pnlColor(pwf.lcb_avg_pnl_usdt)}`}>{fmtMoney(pwf.lcb_avg_pnl_usdt)}</td>
                        <td className={`${td} ${pnlColor(pho.avg_pnl_usdt)}`}>
                          {fmtMoney(pho.avg_pnl_usdt)} <span className="text-[11px] text-slate-500">({pho.trades})</span>
                        </td>
                        <td className={`${td} text-slate-400`}>{fmtMoney(pr.full.avg_pnl_usdt)}</td>
                        <td className={td}>
                          <button
                            onClick={() => applyParams(pr.params, PRESET_TITLES[key] ?? key)}
                            className="rounded border border-slate-700 px-2 py-0.5 text-xs text-slate-300 hover:border-slate-500"
                          >
                            Применить
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="flex items-center justify-between pt-1">
            <button
              type="button"
              onClick={() => setShowDetails((v) => !v)}
              className="text-xs font-medium text-emerald-400 hover:text-emerald-300"
            >
              {showDetails
                ? "▲ Скрыть пофолдовый отчёт Walk-Forward, чек-лист переобучения и сделки"
                : "▼ Показать пофолдовый отчёт Walk-Forward, чек-лист переобучения, стресс-тесты и сделки"}
            </button>
          </div>

          {showDetails && (
            <div className="space-y-4 border-t border-slate-800 pt-4">
              {/* Пофолдовая таблица Walk-Forward + чек-лист анти-подгонки */}
              <div className="grid gap-4 lg:grid-cols-12">
                {opt.walk_forward_folds && opt.walk_forward_folds.length > 0 && (
                  <Card title="Пофолдовая стабильность Purged Walk-Forward + закрытый Holdout" className="lg:col-span-8">
                    <div className="overflow-x-auto">
                      <table className="w-full">
                        <thead>
                          <tr>
                            <th className={th}>Участок времени</th>
                            <th className={th}>Prior Train ср.</th>
                            <th className={th}>OOS Сделок</th>
                            <th className={th}>OOS Винрейт</th>
                            <th className={th}>OOS Ср. PnL</th>
                            <th className={th}>OOS Всего</th>
                            <th className={th}>OOS PF</th>
                          </tr>
                        </thead>
                        <tbody>
                          {opt.walk_forward_folds.map((fd) => (
                            <tr key={fd.fold} className="border-t border-slate-800">
                              <td className={`${td} font-medium text-slate-200`}>WF Фолд #{fd.fold} (после карантина)</td>
                              <td className={`${td} text-slate-400`}>
                                {fmtMoney(fd.train.avg_pnl_usdt)} ({fd.train.trades})
                              </td>
                              <td className={td}>{fd.oos.trades}</td>
                              <td className={td}>{fd.oos.winrate.toFixed(1)}%</td>
                              <td className={`${td} font-semibold ${pnlColor(fd.oos.avg_pnl_usdt)}`}>{fmtMoney(fd.oos.avg_pnl_usdt)}</td>
                              <td className={`${td} ${pnlColor(fd.oos.total_pnl_usdt)}`}>{fmtMoney(fd.oos.total_pnl_usdt)}</td>
                              <td className={td}>{fd.oos.profit_factor.toFixed(2)}</td>
                            </tr>
                          ))}
                          {optHold && (
                            <tr className="border-t border-emerald-500/30 bg-emerald-500/5">
                              <td className={`${td} font-semibold text-emerald-300`}>Закрытый Holdout (20%, слепой тест)</td>
                              <td className={`${td} text-slate-500`}>не исп. в отборе</td>
                              <td className={td}>{optHold.trades}</td>
                              <td className={td}>{optHold.winrate.toFixed(1)}%</td>
                              <td className={`${td} font-semibold ${pnlColor(optHold.avg_pnl_usdt)}`}>{fmtMoney(optHold.avg_pnl_usdt)}</td>
                              <td className={`${td} ${pnlColor(optHold.total_pnl_usdt)}`}>{fmtMoney(optHold.total_pnl_usdt)}</td>
                              <td className={td}>{optHold.profit_factor.toFixed(2)}</td>
                            </tr>
                          )}
                        </tbody>
                      </table>
                    </div>
                  </Card>
                )}

                {opt.validation_checks && (
                  <Card title="Чек-лист защиты от подгонки" className="lg:col-span-4">
                    <ul className="space-y-2 text-xs">
                      {Object.entries(opt.validation_checks).map(([k, passed]) => (
                        <li key={k} className="flex items-start gap-2">
                          <span className={passed ? "font-bold text-emerald-400" : "font-bold text-rose-400"}>
                            {passed ? "✓" : "✗"}
                          </span>
                          <span className={passed ? "text-slate-200" : "text-rose-300"}>{CHECK_LABELS[k] ?? k}</span>
                        </li>
                      ))}
                    </ul>
                  </Card>
                )}
              </div>

              {report.robustness && (
                <Card
                  title="Стресс-тест вне распределения (5 новых рынков со сдвигом режимов и проскальзыванием)"
                  right={
                    <span className="text-xs text-emerald-300">
                      Средний PnL: WF-OPT {fmtMoney(report.robustness.mean_opt_avg_pnl)} vs best_var4 {fmtMoney(report.robustness.mean_var4_avg_pnl)}
                    </span>
                  }
                >
                  <div className="overflow-x-auto">
                    <table className="w-full">
                      <thead>
                        <tr>
                          <th className={th}>Рынок / Режим</th>
                          <th className={th}>v1 ср. PnL</th>
                          <th className={th}>best_var4 ср. PnL</th>
                          <th className={th}>WF-OPT ср. PnL</th>
                          <th className={th}>WF-OPT всего</th>
                          <th className={th}>Винрейт</th>
                          <th className={th}>PF</th>
                          <th className={th}>Max DD</th>
                        </tr>
                      </thead>
                      <tbody>
                        {report.robustness.runs.map((r) => (
                          <tr key={r.seed} className="border-t border-slate-800">
                            <td className={`${td} font-mono text-xs text-slate-300`}>
                              #{r.seed} {r.regime ? `(${r.regime})` : ""}
                            </td>
                            <td className={`${td} ${pnlColor(r.v1_avg_pnl)}`}>
                              {fmtMoney(r.v1_avg_pnl)} <span className="text-xs text-slate-500">({r.v1_trades})</span>
                            </td>
                            <td className={`${td} ${pnlColor(r.var4_avg_pnl)}`}>
                              {fmtMoney(r.var4_avg_pnl)} <span className="text-xs text-slate-500">({r.var4_trades})</span>
                            </td>
                            <td className={`${td} font-semibold ${pnlColor(r.opt_avg_pnl)}`}>
                              {fmtMoney(r.opt_avg_pnl)} <span className="text-xs text-slate-500">({r.opt_trades})</span>
                            </td>
                            <td className={`${td} ${pnlColor(r.opt_total_pnl)}`}>{fmtMoney(r.opt_total_pnl)}</td>
                            <td className={td}>{r.opt_winrate.toFixed(1)}%</td>
                            <td className={td}>{r.opt_pf.toFixed(2)}</td>
                            <td className={td}>{r.opt_dd_pct.toFixed(1)}%</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Card>
              )}

              <Card
                title="Параметры стратегии (экономные изменения относительно базового best_var4)"
                right={<span className="text-xs text-slate-500">Лишние шумовые правки автоматически возвращены к best_var4</span>}
              >
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr>
                        <th className={th}>Параметр</th>
                        <th className={th}>Ключ</th>
                        <th className={th}>База (best_var4)</th>
                        <th className={th}>WF-Оптимум</th>
                        <th className={th}>Влияние на WF OOS ср. PnL</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(opt.params).map(([k, val]) => {
                        const sens = sensitivityMap.get(k);
                        const baseV = sens?.default_value ?? var4?.params?.[k];
                        const changed = baseV !== undefined && fmtVal(baseV) !== fmtVal(val);
                        return (
                          <tr key={k} className={`border-t border-slate-800 ${changed ? "bg-emerald-500/5" : ""}`}>
                            <td className={`${td} font-medium text-slate-200`}>{FIELD_LABELS[k] ?? k}</td>
                            <td className={`${td} font-mono text-xs text-slate-500`}>{k}</td>
                            <td className={`${td} text-slate-400`}>{fmtVal(baseV)}</td>
                            <td className={`${td} font-semibold ${changed ? "text-emerald-300" : "text-slate-200"}`}>{fmtVal(val)}</td>
                            <td className={td}>
                              {sens ? <span className="text-xs text-slate-300">Δ ${sens.avg_pnl_spread.toFixed(2)} / сд.</span> : "—"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </Card>

              <Card title={`Последние сделки симуляции (показаны последние ${Math.min(25, opt.trades.length)} из ${opt.trades.length})`}>
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr>
                        <th className={th}>Монета</th>
                        <th className={th}>Сторона</th>
                        <th className={th}>Score</th>
                        <th className={th}>Вход</th>
                        <th className={th}>Выход</th>
                        <th className={th}>Причина</th>
                        <th className={th}>Длит.</th>
                        <th className={th}>R</th>
                        <th className={th}>PnL</th>
                      </tr>
                    </thead>
                    <tbody>
                      {opt.trades.slice(-25).reverse().map((t, idx) => (
                        <tr key={`${t.symbol}-${t.opened_at}-${idx}`} className="border-t border-slate-800/70">
                          <td className={`${td} font-medium text-slate-100`}>{t.symbol}</td>
                          <td className={td}>
                            <SideBadge side={t.side} />
                          </td>
                          <td className={td}>{t.score.toFixed(1)}</td>
                          <td className={td}>{fmtPrice(t.entry)}</td>
                          <td className={td}>{fmtPrice(t.exit_price)}</td>
                          <td className={td}>
                            <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                              {t.close_reason} (TP {t.tp_hit}/3)
                            </span>
                          </td>
                          <td className={td}>{t.hold_hours.toFixed(1)}ч</td>
                          <td className={`${td} ${pnlColor(t.r_mult)}`}>{t.r_mult >= 0 ? `+${t.r_mult.toFixed(2)}R` : `${t.r_mult.toFixed(2)}R`}</td>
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
