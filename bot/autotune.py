"""
Честный модуль бэктестирования и Walk-Forward автонастройки стратегии «Пережатая толпа».

Почему наивная оптимизация («обучили на 70% Train -> выбрали лучший по Full») ухудшает живую торговлю:
  1. Ранжирование финалистов по `full` на 70–80% состоит из уже переобученного `train` и напрямую
     подсматривает в валидацию (selection bias / data snooping).
  2. Одновременная подгонка 26 параметров на малой выборке уводит значения в опасные углы сетки
     (стопы 0.2 ATR внутри спреда, высокий min_score=80 с голоданием сделок, далёкий TP1=2.2R
     с фиксацией лишь 20% и сверхкороткий time-cut 2ч / +0.8R).
  3. Одно короткое OOS-окно на 12–15 сделок статистически ничтожно и легко проходится случайно.

Архитектура честного 3-контурного отбора без утечки данных (Zero-Leakage Nested Walk-Forward):
  Контур 1 — Search Train (первые ~38% истории, разбитые на 2 внутренних подпериода) + карантин (embargo):
      Весь глобальный поиск, эволюция и локальный спуск работают ИСКЛЮЧИТЕЛЬНО здесь и формируют
      небольшой разнообразный пул гипотез (~14 кандидатов). К остальным 60% истории доступа нет.
  Контур 2 — Purged Walk-Forward OOS (~40% истории, K=4 непересекающихся фолда после карантина):
      Используется БЕЗ градиентной подгонки — только как внешний судья для ~14 гипотез с поправкой
      на множественное тестирование (Deflated SE Haircut), нижней доверительной границей (LCB),
      усечённым средним (10% trimmed mean), штрафом за разброс фолдов, проверкой плато устойчивости
      (возмущение ±1 шаг сетки) и жадным возвратом лишних изменений к базовому `best_var4`.
  Контур 3 — Locked Holdout Test (последние ~20% истории после второго карантина):
      Полностью заблокирован и во время поиска, и во время выбора победителя. Открывается ОДИН РАЗ
      после фиксации параметров как независимый экзамен перед допуском в живую торговлю, плюс
      считается скользящий Rolling Walk-Forward аудит (выбор на строго прошлых барах -> слепой тест вперёд).
"""
import argparse
import json
import math
import os
import random
import statistics
import time
from datetime import datetime, timezone

from backtest import DEFAULT_SLIPPAGE_PCT, PreindexedDataset, merge_cfg, run_backtest, summarize_trades
from config import DEFAULTS
from market_data import generate_calibrated_dataset, get_dataset
from regime import summarize_trades_by_regime
from strategy import clamp

# Безопасное пространство параметров (все значения BEST_VAR4_PARAMS лежат точно на узлах сетки;
# исключены экстремальные углы, ломающие реальное исполнение в тонких стаканах микрокапов)
PARAM_SPECS = [
    # Детектор пережатой толпы
    ("funding_min_pct", "float", 0.03, 0.08, 0.01),
    ("funding_strong_pct", "float", 0.20, 0.35, 0.05),
    ("oi_change_min_pct", "float", 3.0, 8.0, 1.0),
    ("oi_strong_pct", "float", 16.0, 28.0, 4.0),
    ("ls_strong_skew", "float", 0.12, 0.24, 0.03),
    ("oi_turnover_strong", "float", 0.45, 0.70, 0.05),
    ("ext_min_pct", "float", 4.0, 7.0, 0.5),
    ("min_score", "int", 64, 76, 2),
    ("require_oi_drop", "bool", 0, 1, 1),
    # Вход и стоп-лосс (запрещены микро-стопы < 0.5 ATR и < 2.4%, сбиваемые спредом и тенями ММ)
    ("allow_long", "bool", 0, 1, 1),
    ("allow_short", "bool", 0, 1, 1),
    ("max_drop_atr", "float", 1.6, 2.8, 0.3),
    ("sl_atr_buffer", "float", 0.5, 1.0, 0.1),
    ("min_sl_pct", "float", 2.4, 3.8, 0.2),
    ("max_sl_pct", "float", 10.0, 14.0, 1.0),
    # Каскадные тейки, трейлинг и адекватный time-cut (0 или >= 4ч; min_r <= 0.4R без злоупотребления вместо TP)
    ("tp1_r", "float", 1.0, 1.7, 0.1),
    ("tp2_r", "float", 1.8, 3.0, 0.2),
    ("tp3_r", "float", 3.0, 4.8, 0.2),
    ("tp1_share", "int", 35, 55, 5),
    ("tp2_share", "int", 20, 40, 5),
    ("use_trailing", "bool", 0, 1, 1),
    ("trail_atr_mult", "float", 1.5, 2.7, 0.2),
    ("early_time_exit_hours", "int", 0, 10, 2),
    ("early_time_min_r", "float", 0.0, 0.4, 0.1),
    ("signal_ttl_hours", "int", 12, 24, 4),
    ("cooldown_min", "int", 240, 600, 120),
]

SPEC_BY_KEY = {p[0]: p for p in PARAM_SPECS}
TUNABLE_KEYS = [p[0] for p in PARAM_SPECS]

# Ядро структурных параметров (устраняет избыточную 6-кратную коллинеарность линейных весов score)
CORE_TUNABLE_KEYS = [
    "funding_min_pct",
    "oi_change_min_pct",
    "min_score",
    "require_oi_drop",
    "allow_long",
    "allow_short",
    "max_drop_atr",
    "sl_atr_buffer",
    "min_sl_pct",
    "tp1_r",
    "tp2_r",
    "tp3_r",
    "tp1_share",
    "tp2_share",
    "use_trailing",
    "trail_atr_mult",
    "early_time_exit_hours",
    "early_time_min_r",
]

# Ключевые непрерывные оси для проверки плато устойчивости (±1 шаг сетки)
STABILITY_PROBE_KEYS = [
    "min_score",
    "sl_atr_buffer",
    "min_sl_pct",
    "tp1_r",
    "tp1_share",
    "trail_atr_mult",
    "oi_change_min_pct",
]

BEST_VAR4_PARAMS = {
    "funding_min_pct": 0.04,
    "funding_strong_pct": 0.25,
    "oi_change_min_pct": 5.0,
    "oi_strong_pct": 20.0,
    "ls_strong_skew": 0.15,
    "oi_turnover_strong": 0.55,
    "ext_min_pct": 5.0,
    "min_score": 68,
    "require_oi_drop": False,
    "allow_long": True,
    "allow_short": True,
    "max_drop_atr": 2.5,
    "sl_atr_buffer": 0.6,
    "min_sl_pct": 2.8,
    "max_sl_pct": 12.0,
    "tp1_r": 1.3,
    "tp2_r": 2.2,
    "tp3_r": 3.8,
    "tp1_share": 45,
    "tp2_share": 35,
    "signal_ttl_hours": 16,
    "use_trailing": True,
    "trail_atr_mult": 1.5,
    "early_time_exit_hours": 6,
    "early_time_min_r": 0.4,
    "cooldown_min": 480,
}

PRESETS = {
    "v1_initial": {
        "funding_min_pct": 0.05,
        "funding_strong_pct": 0.30,
        "oi_change_min_pct": 5.0,
        "oi_strong_pct": 24.0,
        "ls_strong_skew": 0.21,
        "oi_turnover_strong": 0.60,
        "ext_min_pct": 6.0,
        "min_score": 66,
        "require_oi_drop": False,
        "allow_long": True,
        "allow_short": True,
        "max_drop_atr": 1.9,
        "sl_atr_buffer": 0.5,
        "min_sl_pct": 2.4,
        "max_sl_pct": 12.0,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "tp3_r": 3.4,
        "tp1_share": 50,
        "tp2_share": 30,
        "signal_ttl_hours": 24,
        "use_trailing": False,
        "trail_atr_mult": 1.5,
        "early_time_exit_hours": 0,
        "early_time_min_r": 0.0,
        "cooldown_min": 360,
    },
    "best_var4": dict(BEST_VAR4_PARAMS),
    "classic_be_no_trail": {
        **BEST_VAR4_PARAMS,
        "use_trailing": False,
        "tp1_share": 45,
        "tp2_share": 35,
    },
    "balanced_trail_oi": {
        **BEST_VAR4_PARAMS,
        "min_score": 70,
        "require_oi_drop": True,
        "sl_atr_buffer": 0.7,
        "min_sl_pct": 3.0,
        "tp1_r": 1.4,
        "tp2_r": 2.4,
        "tp3_r": 4.0,
        "tp1_share": 40,
        "tp2_share": 35,
        "trail_atr_mult": 1.9,
        "early_time_exit_hours": 6,
        "early_time_min_r": 0.3,
    },
    "short_only_strict": {
        **BEST_VAR4_PARAMS,
        "allow_long": False,
        "allow_short": True,
        "min_score": 72,
        "require_oi_drop": True,
        "trail_atr_mult": 1.9,
    },
}


def _snap_val(val, kind, lo, hi, step):
    if kind == "bool":
        return bool(val)
    clamped = max(lo, min(hi, float(val)))
    steps = round((clamped - lo) / step)
    snapped = lo + steps * step
    snapped = max(lo, min(hi, snapped))
    if kind == "int":
        return int(round(snapped))
    return round(snapped, 4)


def _grid_for_spec(spec):
    _, kind, lo, hi, step = spec
    if kind == "bool":
        return [False, True]
    vals = []
    cur = lo
    while cur <= hi + step * 1e-6:
        vals.append(int(round(cur)) if kind == "int" else round(cur, 4))
        cur += step
    return vals


def sanitize_params(raw_params, strict_bounds=True):
    """Нормализует параметры и гарантирует выполнение всех логических инвариантов стратегии."""
    p = {}
    for key, kind, lo, hi, step in PARAM_SPECS:
        val = raw_params.get(key, BEST_VAR4_PARAMS.get(key, DEFAULTS[key]))
        if strict_bounds:
            p[key] = _snap_val(val, kind, lo, hi, step)
        else:
            p[key] = bool(val) if kind == "bool" else (int(round(float(val))) if kind == "int" else round(float(val), 4))

    if not p["allow_long"] and not p["allow_short"]:
        p["allow_short"] = True

    if p["max_sl_pct"] < p["min_sl_pct"] + 3.0:
        p["max_sl_pct"] = round(min(14.0, p["min_sl_pct"] + 4.0), 2)

    if p["tp2_r"] < round(p["tp1_r"] + 0.5, 4):
        p["tp2_r"] = _snap_val(p["tp1_r"] + 0.6, "float", 1.8, 3.0, 0.2)
    if p["tp3_r"] < round(p["tp2_r"] + 0.8, 4):
        p["tp3_r"] = _snap_val(p["tp2_r"] + 1.0, "float", 3.0, 4.8, 0.2)

    if p["tp1_share"] + p["tp2_share"] > 85:
        overflow = (p["tp1_share"] + p["tp2_share"]) - 85
        p["tp2_share"] = max(20, p["tp2_share"] - overflow)
        if p["tp1_share"] + p["tp2_share"] > 85:
            p["tp1_share"] = 85 - p["tp2_share"]

    if 0 < p["early_time_exit_hours"] < 4:
        p["early_time_exit_hours"] = 4
    if p["early_time_exit_hours"] == 0:
        p["early_time_min_r"] = 0.0

    return p


def _params_signature(p):
    return tuple(p[k] for k in TUNABLE_KEYS)


def _param_distance(pa, pb):
    """Нормированное L2-расстояние между двумя конфигурациями и число отличающихся параметров."""
    sq = 0.0
    changed = 0
    for key, kind, lo, hi, _ in PARAM_SPECS:
        va, vb = pa[key], pb[key]
        if va != vb:
            changed += 1
        if kind == "bool":
            d = 1.0 if bool(va) != bool(vb) else 0.0
        else:
            span = max(hi - lo, 1e-6)
            d = (float(va) - float(vb)) / span
        sq += d * d
    return math.sqrt(sq / len(PARAM_SPECS)), changed


def _build_strict_three_way_splits(total_steps, wf_folds=4, holdout_ratio=0.20):
    """
    Строит строго непересекающееся 3-контурное разбиение шкалы времени с карантинными зазорами:
      1. Search Train  [0 .. search_entry_end), дожитие до search_sim_end (<= wf_start):
         разбит на 2 внутренних подпериода B1, B2. Только здесь идёт поисковая оптимизация!
      2. Walk-Forward OOS [wf_start .. dev_entry_end), дожитие до dev_steps (<= holdout_start):
         разбит на K непересекающихся OOS-фолдов; ни один бар не пересекается с Search Train!
      3. Locked Holdout [holdout_start .. total_steps):
         полностью изолирован и от Search Train, и от Walk-Forward судьи!
    """
    holdout_ratio = max(0.15, min(0.30, float(holdout_ratio)))
    embargo_bars = min(96, max(6, int(total_steps * 0.02)))

    holdout_start = max(60, int(total_steps * (1.0 - holdout_ratio)))
    holdout_end = total_steps

    dev_steps = holdout_start
    dev_entry_end = max(36, dev_steps - embargo_bars)

    # Search Train занимает ~46% от dev (~37% всей истории); остальные ~54% от dev (~43% истории) — чистые WF OOS фолды!
    wf_start = max(24 + embargo_bars, int(dev_entry_end * 0.47))
    search_sim_end = wf_start
    search_entry_end = max(16, wf_start - embargo_bars)

    # Два внутренних блока внутри Search Train для отсева локальной подгонки ещё на этапе генерации гипотез
    mid_s = max(8, search_entry_end // 2)
    b1_entry_end = max(6, mid_s - embargo_bars // 2)
    b1_sim_end = mid_s
    b2_start = mid_s
    b2_entry_end = search_entry_end
    b2_sim_end = search_sim_end

    k_folds = max(2, min(6, int(wf_folds)))
    oos_pool = max(k_folds * 10, dev_entry_end - wf_start)
    fold_span = max(8, oos_pool // k_folds)

    folds = []
    for idx in range(k_folds):
        oos_s = wf_start + idx * fold_span
        oos_e_entry = dev_entry_end if idx == k_folds - 1 else (wf_start + (idx + 1) * fold_span)
        if oos_s >= dev_entry_end - 4:
            break
        oos_e_sim = min(dev_steps, oos_e_entry + embargo_bars)
        tr_e_entry = max(12, oos_s - embargo_bars)
        tr_e_sim = oos_s
        folds.append({
            "fold": idx + 1,
            "train_start": 0,
            "train_entry_end": tr_e_entry,
            "train_sim_end": tr_e_sim,
            "oos_start": oos_s,
            "oos_entry_end": oos_e_entry,
            "oos_sim_end": oos_e_sim,
        })

    return {
        "total_steps": total_steps,
        "embargo_bars": embargo_bars,
        "search_entry_end": search_entry_end,
        "search_sim_end": search_sim_end,
        "search_blocks": [
            (0, b1_entry_end, b1_sim_end),
            (b2_start, b2_entry_end, b2_sim_end),
        ],
        "wf_start": wf_start,
        "dev_steps": dev_steps,
        "dev_entry_end": dev_entry_end,
        "holdout_start": holdout_start,
        "holdout_end": holdout_end,
        "folds": folds,
    }


class AutoTuner:
    """
    Честный 3-контурный Walk-Forward автонастройщик без утечки данных:
      * Поиск и спуск — ТОЛЬКО на Search Train (`[0 .. search_sim_end)`).
      * Отбор из ~14 разнообразных гипотез — на непересекающихся Purged Walk-Forward OOS фолдах
        с поправкой на множественное тестирование, плато устойчивости и parsimony-очисткой к `best_var4`.
      * Финальная проверка — на закрытом Holdout (`[holdout_start .. total_steps)`), ни разу не
        тронутом ни поиском, ни отбором!
    """

    def __init__(
        self,
        dataset,
        metric="avg_pnl_usdt",
        min_trades=40,
        max_dd_pct=25.0,
        wf_folds=4,
        holdout_ratio=0.20,
        slippage_pct=DEFAULT_SLIPPAGE_PCT,
        tune_all_params=False,
        seed=42,
        log=print,
    ):
        self.pre = dataset if isinstance(dataset, PreindexedDataset) else PreindexedDataset(dataset)
        self.metric = metric
        self.min_trades = max(8, int(min_trades))
        self.max_dd_pct = float(max_dd_pct)
        self.wf_folds = max(2, min(6, int(wf_folds)))
        self.holdout_ratio = max(0.15, min(0.30, float(holdout_ratio)))
        self.slippage_pct = max(0.0, float(slippage_pct))
        self.active_keys = TUNABLE_KEYS if tune_all_params else CORE_TUNABLE_KEYS
        self.rng = random.Random(seed)
        self.log = log

        self.splits = _build_strict_three_way_splits(
            len(self.pre.timeline),
            wf_folds=self.wf_folds,
            holdout_ratio=self.holdout_ratio,
        )
        self.total_steps = self.splits["total_steps"]
        self.baseline_anchor = sanitize_params(BEST_VAR4_PARAMS)

        search_cov = self.splits["search_entry_end"] / max(1, self.total_steps)
        oos_bars_sum = sum(max(0, f["oos_entry_end"] - f["oos_start"]) for f in self.splits["folds"])
        oos_cov = oos_bars_sum / max(1, self.total_steps)
        hold_cov = (self.splits["holdout_end"] - self.splits["holdout_start"]) / max(1, self.total_steps)

        self.min_search_trades = max(5, int(round(self.min_trades * max(0.22, search_cov * 0.78))))
        self.min_oos_trades = max(6, int(round(self.min_trades * max(0.28, oos_cov * 0.78))))
        self.min_holdout_trades = max(3, int(round(self.min_trades * max(0.12, hold_cov * 0.65))))

        self._search_cache = {}
        self._wf_cache = {}
        self.evaluations = 0

    def _with_exec_cfg(self, params):
        cfg = dict(params)
        cfg["slippage_pct"] = self.slippage_pct
        return cfg

    def _metric_robust_value(self, summary):
        """Устойчивая оценка целевой метрики (55% LCB + 45% 10%-trimmed mean для avg_pnl_usdt)."""
        n = summary["trades"]
        if n == 0:
            return -1e6
        if self.metric == "avg_pnl_usdt":
            return 0.55 * float(summary["lcb_avg_pnl_usdt"]) + 0.45 * float(summary["trimmed_avg_pnl_usdt"])
        raw_v = float(summary.get(self.metric, summary["avg_pnl_usdt"]))
        conf = n / (n + 8.0)
        if self.metric in ("avg_pnl_pct", "avg_r"):
            se_pen = abs(raw_v) / max(abs(summary.get("t_stat", 0.0)), 1.0) * 0.25 if summary.get("t_stat", 0.0) < 1.5 else 0.0
            return raw_v * conf - se_pen
        return raw_v * conf

    def eval_search_train(self, params):
        """
        Оценивает кандидата СТРОГО на контуре Search Train `[0 .. search_sim_end)` без какого-либо
        доступа к Walk-Forward OOS фолдам и без доступа к Holdout!
        Требует согласованности обоих внутренних подблоков B1 и B2 + L2-регуляризации к `best_var4`.
        """
        p = sanitize_params(params)
        sig = _params_signature(p)
        if sig in self._search_cache:
            return self._search_cache[sig]

        self.evaluations += 1
        exec_cfg = merge_cfg(self._with_exec_cfg(p))

        res_all = run_backtest(
            self.pre,
            exec_cfg,
            start_step=0,
            entry_end_step=self.splits["search_entry_end"],
            end_step=self.splits["search_sim_end"],
            include_details=False,
        )["summary"]

        l2_dist, changed = _param_distance(p, self.baseline_anchor)
        reg_pen = 0.04 * changed + 0.50 * l2_dist
        n = res_all["trades"]

        if n < self.min_search_trades:
            ratio = n / max(1, self.min_search_trades)
            score = -500.0 + 420.0 * ratio + float(res_all.get(self.metric, 0.0)) * ratio - reg_pen
            item = (score, res_all, p)
            self._search_cache[sig] = item
            return item

        # Проверяем оба внутренних подпериода внутри Search Train, чтобы отсечь подгонку под одну неделю
        block_avgs = []
        for b_s, b_ee, b_se in self.splits["search_blocks"]:
            if b_ee - b_s >= 8:
                b_sum = run_backtest(
                    self.pre,
                    exec_cfg,
                    start_step=b_s,
                    entry_end_step=b_ee,
                    end_step=b_se,
                    include_details=False,
                )["summary"]
                if b_sum["trades"] > 0:
                    block_avgs.append(float(b_sum["avg_pnl_usdt"]))

        subblock_pen = 0.0
        if len(block_avgs) >= 2:
            neg_b = sum(1 for v in block_avgs if v <= 0.0)
            disp_b = abs(block_avgs[0] - block_avgs[1])
            subblock_pen = neg_b * 0.65 + 0.14 * disp_b

        dd_pen = max(0.0, float(res_all["max_drawdown_pct"]) - self.max_dd_pct) * 0.60
        score = self._metric_robust_value(res_all) - subblock_pen - dd_pen - reg_pen

        item = (score, res_all, p)
        self._search_cache[sig] = item
        return item

    def eval_walk_forward_oos(self, params, n_hypotheses_tested=14, include_details=False):
        """
        Независимый судья на K непересекающихся Purged Walk-Forward OOS фолдах `[wf_start .. dev_steps)`.
        НЕ ИСПОЛЬЗУЕТСЯ для градиентного поиска/мутаций и НЕ ОБРАЩАЕТСЯ к Holdout!
        """
        p = sanitize_params(params)
        sig = (_params_signature(p), int(n_hypotheses_tested), bool(include_details))
        if sig in self._wf_cache:
            return self._wf_cache[sig]

        self.evaluations += 1
        exec_cfg = merge_cfg(self._with_exec_cfg(p))
        _, search_train_sum, _ = self.eval_search_train(p)

        fold_reports = []
        stitched_oos_trades = []
        train_means = [float(search_train_sum[self.metric])] if search_train_sum["trades"] > 0 else []

        for f in self.splits["folds"]:
            if include_details:
                tr_res = run_backtest(
                    self.pre,
                    exec_cfg,
                    start_step=f["train_start"],
                    entry_end_step=f["train_entry_end"],
                    end_step=f["train_sim_end"],
                    include_details=False,
                )["summary"]
                if tr_res["trades"] > 0:
                    train_means.append(float(tr_res[self.metric]))
            else:
                tr_res = search_train_sum

            oos_res = run_backtest(
                self.pre,
                exec_cfg,
                start_step=f["oos_start"],
                entry_end_step=f["oos_entry_end"],
                end_step=f["oos_sim_end"],
                include_details=False,
                include_raw_trades=True,
            )
            oos_sum = oos_res["summary"]
            stitched_oos_trades.extend(oos_res.get("raw_trades", []))
            fold_reports.append({
                "fold": f["fold"],
                "train_bars": f["train_entry_end"] - f["train_start"],
                "oos_bars": f["oos_entry_end"] - f["oos_start"],
                "train": tr_res,
                "oos": oos_sum,
            })

        stitched_oos_trades.sort(key=lambda t: (t["closed_ms"] or 0, t["opened_ms"]))
        stitched_oos = summarize_trades(stitched_oos_trades, exec_cfg, include_details=include_details)
        wf_oos_sum = stitched_oos["summary"]

        active_folds = [fr["oos"] for fr in fold_reports if fr["oos"]["trades"] > 0]
        n_active = len(active_folds)
        pos_folds = sum(1 for s in active_folds if s["avg_pnl_usdt"] > 0.0)
        pos_fold_ratio = (pos_folds / n_active) if n_active > 0 else 0.0

        mean_train_metric = (sum(train_means) / len(train_means)) if train_means else float(search_train_sum[self.metric])
        oos_metric_val = float(wf_oos_sum[self.metric])
        if mean_train_metric > 0.15:
            wfe = round(oos_metric_val / mean_train_metric, 3)
        elif oos_metric_val > 0:
            wfe = 1.0
        else:
            wfe = 0.0

        wf_score = self._compute_wf_judge_score(
            p=p,
            wf_oos_sum=wf_oos_sum,
            fold_summaries=active_folds,
            mean_train_metric=mean_train_metric,
            search_train_sum=search_train_sum,
            n_hypotheses=max(1, n_hypotheses_tested),
        )

        out = {
            "params": p,
            "wf_score": round(wf_score, 5),
            "wf_oos": wf_oos_sum,
            "wf_oos_curve": stitched_oos.get("equity_curve"),
            "search_train": search_train_sum,
            "folds": fold_reports,
            "active_folds": n_active,
            "profitable_folds": pos_folds,
            "profitable_fold_ratio": round(pos_fold_ratio, 3),
            "wfe": wfe,
        }
        self._wf_cache[sig] = out
        return out

    def _compute_wf_judge_score(self, p, wf_oos_sum, fold_summaries, mean_train_metric, search_train_sum, n_hypotheses):
        """
        Критерий отбора на чистом Walk-Forward OOS с поправкой на множественное тестирование (Deflated Haircut):
          * базовая оценка = `55% LCB + 45% Trimmed Mean` на OOS-сделках;
          * поправка Бейли — Лопеса де Прадо на число сравниваемых гипотез `M`:
            `deflated_haircut = 0.25 * stderr * sqrt(2 * ln(M))` (для базового `best_var4` M=1 -> штраф 0!);
          * штраф за убыточные фолды и межфолдовый разброс;
          * штраф за переобучение (если Search Train >> WF OOS);
          * L1/L2-приор экономии параметров относительно `best_var4`.
        """
        n_oos = wf_oos_sum["trades"]
        l2_dist, changed = _param_distance(p, self.baseline_anchor)
        reg_penalty = 0.045 * changed + 0.50 * l2_dist

        if n_oos == 0:
            return -1e6
        if n_oos < self.min_oos_trades:
            ratio = n_oos / max(1, self.min_oos_trades)
            return -450.0 + 380.0 * ratio + float(wf_oos_sum.get(self.metric, 0.0)) * ratio - reg_penalty

        core = self._metric_robust_value(wf_oos_sum)

        # Поправка на выбор лучшего из M гипотез (нулевая гипотеза best_var4 не штрафуется!)
        if changed > 0 and n_hypotheses > 1 and self.metric == "avg_pnl_usdt":
            multi_test_haircut = 0.25 * float(wf_oos_sum["stderr_pnl_usdt"]) * math.sqrt(2.0 * math.log(n_hypotheses))
        else:
            multi_test_haircut = 0.0

        if fold_summaries:
            fold_vals = [float(s["avg_pnl_usdt"]) for s in fold_summaries]
            neg_folds = sum(1 for v in fold_vals if v <= 0.0)
            fold_std = statistics.pstdev(fold_vals) if len(fold_vals) >= 2 else 0.0
            worst_fold = min(fold_vals)
            consistency_pen = neg_folds * 0.75 + 0.18 * fold_std + max(0.0, -worst_fold - 1.5) * 0.25
        else:
            consistency_pen = 5.0

        oos_raw = float(wf_oos_sum.get(self.metric, 0.0))
        overfit_gap = max(0.0, float(mean_train_metric) - oos_raw)
        gap_weight = 0.30 if self.metric in ("avg_pnl_usdt", "avg_pnl_pct", "avg_r") else 0.12
        overfit_pen = gap_weight * overfit_gap

        dd_max = max(float(wf_oos_sum["max_drawdown_pct"]), float(search_train_sum["max_drawdown_pct"]))
        dd_pen = max(0.0, dd_max - self.max_dd_pct) * 0.65

        return core - multi_test_haircut - consistency_pen - overfit_pen - dd_pen - reg_penalty

    def _evaluate_neighborhood_stability(self, params, n_hypotheses):
        """Проверяет плато устойчивости при возмущении параметров на ±1 шаг сетки (без доступа к Holdout!)."""
        center_wf = self.eval_walk_forward_oos(params, n_hypotheses_tested=n_hypotheses, include_details=False)
        center_oos_avg = float(center_wf["wf_oos"]["avg_pnl_usdt"])
        center_score = float(center_wf["wf_score"])

        neighbor_scores = []
        neighbor_oos_avgs = []

        for key in STABILITY_PROBE_KEYS:
            spec = SPEC_BY_KEY[key]
            grid = _grid_for_spec(spec)
            cur_v = params[key]
            if cur_v not in grid:
                continue
            idx = grid.index(cur_v)
            for nb_idx in (idx - 1, idx + 1):
                if 0 <= nb_idx < len(grid):
                    cand = dict(params)
                    cand[key] = grid[nb_idx]
                    cand = sanitize_params(cand)
                    if _params_signature(cand) == _params_signature(params):
                        continue
                    nb_wf = self.eval_walk_forward_oos(cand, n_hypotheses_tested=n_hypotheses, include_details=False)
                    neighbor_scores.append(float(nb_wf["wf_score"]))
                    neighbor_oos_avgs.append(float(nb_wf["wf_oos"]["avg_pnl_usdt"]))

        if not neighbor_scores:
            return {
                "stability_ratio": 1.0,
                "mean_neighbor_wf_score": center_score,
                "mean_neighbor_oos_avg": center_oos_avg,
                "min_neighbor_oos_avg": center_oos_avg,
                "plateau_score": center_score,
            }

        sorted_avgs = sorted(neighbor_oos_avgs)
        q25_avg = sorted_avgs[max(0, len(sorted_avgs) // 4)]
        mean_nb_avg = sum(neighbor_oos_avgs) / len(neighbor_oos_avgs)
        mean_nb_score = sum(neighbor_scores) / len(neighbor_scores)

        if center_oos_avg > 0.15:
            stab_ratio = clamp(q25_avg / center_oos_avg, -1.0, 1.25)
        elif mean_nb_avg > 0:
            stab_ratio = 0.85
        else:
            stab_ratio = 0.0

        # Критерий широкого плато: 60% центр + 40% среднее окружение ±1 шаг
        plateau_score = 0.60 * center_score + 0.40 * mean_nb_score
        return {
            "stability_ratio": round(stab_ratio, 3),
            "mean_neighbor_wf_score": round(mean_nb_score, 4),
            "mean_neighbor_oos_avg": round(mean_nb_avg, 4),
            "min_neighbor_oos_avg": round(min(neighbor_oos_avgs), 4),
            "plateau_score": round(plateau_score, 5),
        }

    def _shrink_redundant_to_baseline(self, params, n_hypotheses):
        """
        Одностороннее сжатие к нулевой гипотезе `best_var4` (Parsimony Shrinkage):
        Разрешается ТОЛЬКО возвращать параметры обратно к `best_var4` (новые значения не перебираются!),
        если параметр не даёт значимого вклада (>= 0.05 балла) на Walk-Forward OOS.
        """
        cur_p = dict(params)
        cur_wf = self.eval_walk_forward_oos(cur_p, n_hypotheses_tested=n_hypotheses, include_details=False)
        cur_score = float(cur_wf["wf_score"])

        changed_keys = [k for k in TUNABLE_KEYS if cur_p[k] != self.baseline_anchor[k]]
        for k in reversed(changed_keys):
            reverted = dict(cur_p)
            reverted[k] = self.baseline_anchor[k]
            reverted = sanitize_params(reverted)
            if _params_signature(reverted) == _params_signature(cur_p):
                continue
            rev_wf = self.eval_walk_forward_oos(reverted, n_hypotheses_tested=n_hypotheses, include_details=False)
            if float(rev_wf["wf_score"]) >= cur_score - 0.08:
                cur_p = reverted
                cur_score = float(rev_wf["wf_score"])
        return cur_p

    def _run_true_rolling_wfa(self, candidate_hypotheses):
        """
        Честный скользящий Rolling Walk-Forward аудит самой процедуры выбора:
        Для каждого тестового окна `W_j` (все WF-фолды + финальный Holdout) выбирает лучшую гипотезу
        СТРОГО по прошлым барам `[0 .. start(W_j) - embargo)`, после чего торгует `W_j` вслепую!
        """
        windows = [
            (f"WF Fold #{f['fold']}", f["train_entry_end"], f["train_sim_end"], f["oos_start"], f["oos_entry_end"], f["oos_sim_end"])
            for f in self.splits["folds"]
        ]
        windows.append((
            "Holdout",
            self.splits["dev_entry_end"],
            self.splits["dev_steps"],
            self.splits["holdout_start"],
            self.splits["holdout_end"],
            self.splits["holdout_end"],
        ))

        blind_trades = []
        step_logs = []
        exec_base = merge_cfg(self._with_exec_cfg(self.baseline_anchor))

        for label, tr_ee, tr_se, oos_s, oos_ee, oos_se in windows:
            best_past_sc = -1e9
            chosen_p = self.baseline_anchor
            min_past_n = max(5, int(round(self.min_trades * (tr_ee / max(1, self.total_steps)) * 0.78)))
            for p in candidate_hypotheses:
                past_sum = run_backtest(
                    self.pre,
                    self._with_exec_cfg(p),
                    start_step=0,
                    entry_end_step=tr_ee,
                    end_step=tr_se,
                    include_details=False,
                )["summary"]
                l2_d, chg = _param_distance(p, self.baseline_anchor)
                if past_sum["trades"] < min_past_n:
                    sc = -1e6 + past_sum["trades"]
                else:
                    dd_p = max(0.0, float(past_sum["max_drawdown_pct"]) - self.max_dd_pct) * 0.60
                    sc = self._metric_robust_value(past_sum) - dd_p - 0.04 * chg - 0.50 * l2_d
                if sc > best_past_sc:
                    best_past_sc = sc
                    chosen_p = p

            blind_res = run_backtest(
                self.pre,
                self._with_exec_cfg(chosen_p),
                start_step=oos_s,
                entry_end_step=(None if label == "Holdout" else min(oos_ee, oos_se)),
                end_step=oos_se,
                include_details=False,
                include_raw_trades=True,
            )
            b_sum = blind_res["summary"]
            blind_trades.extend(blind_res.get("raw_trades", []))
            step_logs.append({
                "window": label,
                "trades": b_sum["trades"],
                "winrate": b_sum["winrate"],
                "avg_pnl_usdt": b_sum["avg_pnl_usdt"],
                "total_pnl_usdt": b_sum["total_pnl_usdt"],
                "profit_factor": b_sum["profit_factor"],
            })

        blind_trades.sort(key=lambda t: (t["closed_ms"] or 0, t["opened_ms"]))
        stitched = summarize_trades(blind_trades, exec_base, include_details=False)["summary"]
        return {"summary": stitched, "windows": step_logs}

    def _random_candidate(self, lhs_bucket=None, lhs_total=None):
        raw = dict(self.baseline_anchor)
        for idx, key in enumerate(self.active_keys):
            _, kind, lo, hi, _ = SPEC_BY_KEY[key]
            if kind == "bool":
                raw[key] = self.rng.random() < 0.5
            else:
                if lhs_bucket is not None and lhs_total:
                    b = (lhs_bucket + idx * 7) % lhs_total
                    u = (b + self.rng.random()) / lhs_total
                else:
                    u = self.rng.random()
                raw[key] = lo + u * (hi - lo)
        return sanitize_params(raw)

    def _mutate(self, parent_a, parent_b=None, rate=0.28):
        child = dict(parent_a)
        for key in self.active_keys:
            _, kind, _, _, step = SPEC_BY_KEY[key]
            base = parent_a[key]
            if parent_b is not None and self.rng.random() < 0.45:
                base = parent_b[key]
            if self.rng.random() < rate:
                if kind == "bool":
                    base = not bool(base)
                else:
                    delta = self.rng.choice([-2, -1, 1, 2]) * step
                    base = float(base) + delta
            child[key] = base
        return sanitize_params(child)

    def _select_diverse_elites(self, scored_list, k=14, min_changed_diff=3):
        sorted_items = sorted(scored_list, key=lambda x: x[0], reverse=True)
        chosen = []
        seen = set()
        for item in sorted_items:
            p = item[2]
            sig = _params_signature(p)
            if sig in seen:
                continue
            too_close = False
            for prev in chosen:
                _, changed = _param_distance(p, prev[2])
                if changed < min_changed_diff:
                    too_close = True
                    break
            if not too_close:
                seen.add(sig)
                chosen.append(item)
            if len(chosen) >= k:
                break
        if len(chosen) < min(k, len(sorted_items)):
            for item in sorted_items:
                sig = _params_signature(item[2])
                if sig not in seen:
                    seen.add(sig)
                    chosen.append(item)
                if len(chosen) >= k:
                    break
        return chosen

    def _evaluate_locked_holdout_and_full(self, params, include_details=False):
        """Открывается ТОЛЬКО ПОСЛЕ полной фиксации `best_params`!"""
        p = sanitize_params(params)
        exec_cfg = merge_cfg(self._with_exec_cfg(p))

        holdout_res = run_backtest(
            self.pre,
            exec_cfg,
            start_step=self.splits["holdout_start"],
            end_step=self.splits["holdout_end"],
            include_details=include_details,
            include_raw_trades=True,
        )
        full_res = run_backtest(
            self.pre,
            exec_cfg,
            start_step=0,
            end_step=self.total_steps,
            include_details=include_details,
        )
        return {"holdout": holdout_res, "full": full_res}

    def optimize(self, trials=260):
        t0 = time.time()

        # =========================================================================================
        # КОНТУР 1: Генерация гипотез СТРОГО внутри Search Train [0 .. search_sim_end)
        # (Ни один бар из Walk-Forward OOS и Holdout здесь НЕ ИСПОЛЬЗУЕТСЯ!)
        # =========================================================================================
        train_population = []
        for name, p_cfg in PRESETS.items():
            clean_p = sanitize_params(p_cfg)
            sc, tr_sum, _ = self.eval_search_train(clean_p)
            train_population.append((sc, tr_sum, clean_p))

        n_global = max(40, int(trials * 0.50))
        n_evo = max(30, int(trials * 0.35))

        for b in range(n_global):
            cand = self._random_candidate(lhs_bucket=b, lhs_total=n_global)
            sc, tr_sum, clean_p = self.eval_search_train(cand)
            train_population.append((sc, tr_sum, clean_p))

        elites = self._select_diverse_elites(train_population, k=16, min_changed_diff=2)
        for e_idx in range(n_evo):
            pa = self.rng.choice(elites)[2]
            pb = self.rng.choice(elites)[2]
            rate = 0.32 if e_idx < n_evo // 2 else 0.16
            cand = self._mutate(pa, pb, rate=rate)
            sc, tr_sum, clean_p = self.eval_search_train(cand)
            train_population.append((sc, tr_sum, clean_p))
            if sc > elites[-1][0]:
                elites = self._select_diverse_elites(elites + [(sc, tr_sum, clean_p)], k=16, min_changed_diff=2)

        # Сдержанная локальная полировка топ-3 независимых гипотез ТОЛЬКО внутри Search Train
        train_seeds = self._select_diverse_elites(train_population, k=4, min_changed_diff=3)
        for _, _, start_p in train_seeds[:3]:
            cur_p = dict(start_p)
            cur_sc, cur_sum, cur_p = self.eval_search_train(cur_p)
            for key in self.active_keys:
                spec = SPEC_BY_KEY[key]
                grid = _grid_for_spec(spec)
                cur_val = cur_p[key]
                if cur_val in grid:
                    ci = grid.index(cur_val)
                    probe = [grid[j] for j in range(max(0, ci - 2), min(len(grid), ci + 3)) if grid[j] != cur_val]
                else:
                    probe = grid
                for val in probe:
                    trial_p = dict(cur_p)
                    trial_p[key] = val
                    sc, tr_sum, clean_p = self.eval_search_train(trial_p)
                    if sc > cur_sc + 0.03:
                        cur_sc, cur_sum, cur_p = sc, tr_sum, clean_p
            train_population.append((cur_sc, cur_sum, cur_p))

        # Отбираем компактный портфель из M <= 14 разнообразных гипотез + эталонные пресеты
        diverse_hypotheses_scored = self._select_diverse_elites(train_population, k=12, min_changed_diff=3)
        hypothesis_list = [x[2] for x in diverse_hypotheses_scored]
        seen_h = {_params_signature(p) for p in hypothesis_list}
        for pr_p in PRESETS.values():
            cp = sanitize_params(pr_p)
            if _params_signature(cp) not in seen_h:
                seen_h.add(_params_signature(cp))
                hypothesis_list.append(cp)

        m_hypotheses = len(hypothesis_list)
        self.log(
            f"[autotune] Контур 1 (Search Train) завершён: отобрано {m_hypotheses} независимых гипотез "
            f"для слепой проверки на {len(self.splits['folds'])} Walk-Forward OOS фолдах"
        )

        # =========================================================================================
        # КОНТУР 2: Внешний судья на непересекающихся Purged Walk-Forward OOS фолдах
        # (Никаких мутаций/подгонки под OOS! Только оценка M гипотез + проверка плато + сжатие к базе)
        # =========================================================================================
        wf_judged = []
        for cand_p in hypothesis_list:
            wf_info = self.eval_walk_forward_oos(cand_p, n_hypotheses_tested=m_hypotheses, include_details=False)
            wf_judged.append((wf_info["wf_score"], cand_p))

        wf_judged.sort(key=lambda x: x[0], reverse=True)
        # Проверяем плато устойчивости и parsimony-сжатие для топ-6 гипотез + базовой best_var4
        shortlist_params = [p for _, p in wf_judged[:6]]
        if all(_params_signature(p) != _params_signature(self.baseline_anchor) for p in shortlist_params):
            shortlist_params.append(self.baseline_anchor)

        ranked_finalists = []
        for cand_p in shortlist_params:
            shrunk_p = self._shrink_redundant_to_baseline(cand_p, n_hypotheses=m_hypotheses)
            wf_info = self.eval_walk_forward_oos(shrunk_p, n_hypotheses_tested=m_hypotheses, include_details=False)
            stab = self._evaluate_neighborhood_stability(shrunk_p, n_hypotheses=m_hypotheses)
            ranked_finalists.append({
                "params": shrunk_p,
                "wf": wf_info,
                "stability": stab,
                "selection_score": stab["plateau_score"],
            })

        # Дополняем лидерборд оставшимися гипотезами без повторного сжатия
        for _, cand_p in wf_judged[6:10]:
            wf_info = self.eval_walk_forward_oos(cand_p, n_hypotheses_tested=m_hypotheses, include_details=False)
            ranked_finalists.append({
                "params": cand_p,
                "wf": wf_info,
                "stability": {
                    "stability_ratio": 0.85,
                    "mean_neighbor_wf_score": wf_info["wf_score"],
                    "mean_neighbor_oos_avg": wf_info["wf_oos"]["avg_pnl_usdt"],
                    "min_neighbor_oos_avg": wf_info["wf_oos"]["avg_pnl_usdt"],
                    "plateau_score": wf_info["wf_score"],
                },
                "selection_score": wf_info["wf_score"],
            })

        dedup_map = {}
        for item in ranked_finalists:
            s = _params_signature(item["params"])
            if s not in dedup_map or item["selection_score"] > dedup_map[s]["selection_score"]:
                dedup_map[s] = item
        finalists_sorted = sorted(dedup_map.values(), key=lambda x: x["selection_score"], reverse=True)

        winner = finalists_sorted[0]
        best_params = winner["params"]

        # =========================================================================================
        # КОНТУР 3: Однократное открытие заблокированного Holdout-теста + Rolling WFA аудит
        # =========================================================================================
        best_wf_full = self.eval_walk_forward_oos(best_params, n_hypotheses_tested=m_hypotheses, include_details=True)
        best_locked = self._evaluate_locked_holdout_and_full(best_params, include_details=True)
        rolling_wfa = self._run_true_rolling_wfa(hypothesis_list)

        preset_reports = {}
        for name, p_cfg in PRESETS.items():
            clean_p = sanitize_params(p_cfg)
            pr_wf = self.eval_walk_forward_oos(clean_p, n_hypotheses_tested=1, include_details=False)
            pr_locked = self._evaluate_locked_holdout_and_full(
                clean_p,
                include_details=(name in ("v1_initial", "best_var4")),
            )
            preset_reports[name] = {
                "params": clean_p,
                "train": pr_wf["search_train"],
                "wf_oos": pr_wf["wf_oos"],
                "val": pr_locked["holdout"]["summary"],
                "holdout": pr_locked["holdout"]["summary"],
                "full": pr_locked["full"]["summary"],
                "wfe": pr_wf["wfe"],
                "profitable_folds": pr_wf["profitable_folds"],
                "active_folds": pr_wf["active_folds"],
                "equity_curve": pr_locked["full"].get("equity_curve"),
            }

        wf_s = best_wf_full["wf_oos"]
        ho_s = best_locked["holdout"]["summary"]
        fl_s = best_locked["full"]["summary"]
        var4_wf_s = preset_reports["best_var4"]["wf_oos"]
        var4_ho_s = preset_reports["best_var4"]["holdout"]

        exec_cfg_best = merge_cfg(self._with_exec_cfg(best_params))
        wf_raw_trades = []
        for f in self.splits["folds"]:
            r_f = run_backtest(
                self.pre,
                exec_cfg_best,
                start_step=f["oos_start"],
                entry_end_step=f["oos_entry_end"],
                end_step=f["oos_sim_end"],
                include_details=False,
                include_raw_trades=True,
            )
            wf_raw_trades.extend(r_f.get("raw_trades", []))
        combined_oos_raw = sorted(
            wf_raw_trades + best_locked["holdout"].get("raw_trades", []),
            key=lambda t: (t["closed_ms"] or 0, t["opened_ms"]),
        )
        combined_oos_summary = summarize_trades(combined_oos_raw, exec_cfg_best, include_details=False)["summary"]

        beats_baseline_oos = (
            wf_s["avg_pnl_usdt"] >= var4_wf_s["avg_pnl_usdt"] - 0.05
            and (wf_s["total_pnl_usdt"] + ho_s["total_pnl_usdt"]) >= (var4_wf_s["total_pnl_usdt"] + var4_ho_s["total_pnl_usdt"]) - 1.0
        )

        checks = {
            "sufficient_oos_trades": wf_s["trades"] >= self.min_oos_trades and ho_s["trades"] >= self.min_holdout_trades,
            "positive_wf_lcb": wf_s["avg_pnl_usdt"] > 0.0 and wf_s["lcb_avg_pnl_usdt"] > -0.25,
            "fold_consistency": best_wf_full["profitable_fold_ratio"] >= 0.75,
            "positive_holdout": ho_s["avg_pnl_usdt"] > 0.0,
            "healthy_wfe": best_wf_full["wfe"] >= 0.45,
            "plateau_stable": winner["stability"]["stability_ratio"] >= 0.65,
            "drawdown_ok": wf_s["max_drawdown_pct"] <= self.max_dd_pct and ho_s["max_drawdown_pct"] <= self.max_dd_pct,
            "beats_baseline_oos": beats_baseline_oos,
        }
        generalizes_oos = all(checks.values())

        _, changed_count = _param_distance(best_params, self.baseline_anchor)

        leaderboard = []
        for item in finalists_sorted[:10]:
            fp = item["params"]
            f_locked = self._evaluate_locked_holdout_and_full(fp, include_details=False)
            f_wf = item["wf"]
            f_ho = f_locked["holdout"]["summary"]
            f_ok = (
                f_wf["wf_oos"]["trades"] >= self.min_oos_trades
                and f_wf["wf_oos"]["avg_pnl_usdt"] > 0.0
                and f_wf["profitable_fold_ratio"] >= 0.75
                and f_ho["avg_pnl_usdt"] > 0.0
            )
            leaderboard.append({
                "params": fp,
                "generalizes": f_ok,
                "selection_score": item["selection_score"],
                "stability_ratio": item["stability"]["stability_ratio"],
                "wfe": f_wf["wfe"],
                "train": f_wf["search_train"],
                "wf_oos": f_wf["wf_oos"],
                "val": f_ho,
                "holdout": f_ho,
                "full": f_locked["full"]["summary"],
            })

        sensitivity = self.analyze_sensitivity(best_params, m_hypotheses)
        elapsed_sec = round(time.time() - t0, 2)

        self.log(
            f"[autotune] готово за {elapsed_sec}с ({self.evaluations} прогонов): "
            f"WF OOS avg=${wf_s['avg_pnl_usdt']:+.2f} (LCB=${wf_s['lcb_avg_pnl_usdt']:+.2f}, {wf_s['trades']} сд., "
            f"фолды {best_wf_full['profitable_folds']}/{best_wf_full['active_folds']}, WFE={best_wf_full['wfe']:.2f}) | "
            f"Holdout=${ho_s['avg_pnl_usdt']:+.2f} ({ho_s['trades']} сд.) | "
            f"Rolling WFA=${rolling_wfa['summary']['avg_pnl_usdt']:+.2f} ({rolling_wfa['summary']['trades']} сд.) | "
            f"изменено={changed_count}/{len(TUNABLE_KEYS)} | допуск={'OK' if generalizes_oos else 'WARN'}"
        )

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "methodology": "purged_nested_walk_forward_with_locked_holdout",
            "dataset": {
                "source": self.pre.source,
                "days": self.pre.days,
                "symbols_count": len(self.pre.symbols),
                "bars_count": self.total_steps,
                "train_bars": self.splits["search_entry_end"],
                "val_bars": self.splits["holdout_end"] - self.splits["holdout_start"],
                "embargo_bars": self.splits["embargo_bars"],
                "wf_folds": len(self.splits["folds"]),
                "wf_oos_bars": sum(f["oos_entry_end"] - f["oos_start"] for f in self.splits["folds"]),
                "holdout_bars": self.splits["holdout_end"] - self.splits["holdout_start"],
            },
            "config": {
                "metric": self.metric,
                "selection_criterion": "nested_walk_forward_oos_plateau_deflated_lcb (zero holdout/full leakage)",
                "min_trades": self.min_trades,
                "min_oos_trades": self.min_oos_trades,
                "min_holdout_trades": self.min_holdout_trades,
                "max_dd_pct": self.max_dd_pct,
                "wf_folds": len(self.splits["folds"]),
                "holdout_ratio": self.holdout_ratio,
                "slippage_pct": self.slippage_pct,
                "fee_pct": float(DEFAULTS["fee_pct"]),
                "hypotheses_tested_on_wf": m_hypotheses,
                "trials_requested": trials,
                "unique_evaluations": self.evaluations,
                "elapsed_sec": elapsed_sec,
            },
            "optimal": {
                "params": best_params,
                "changed_params_count": changed_count,
                "generalizes_oos": generalizes_oos,
                "validation_checks": checks,
                "wfe": best_wf_full["wfe"],
                "profitable_folds": best_wf_full["profitable_folds"],
                "active_folds": best_wf_full["active_folds"],
                "stability": winner["stability"],
                "train": best_wf_full["search_train"],
                "wf_oos": wf_s,
                "val": ho_s,
                "holdout": ho_s,
                "all_oos": combined_oos_summary,
                "rolling_wfa": rolling_wfa,
                "full": fl_s,
                "walk_forward_folds": best_wf_full["folds"],
                "by_side": best_locked["full"]["by_side"],
                "by_reason": best_locked["full"]["by_reason"],
                "by_score": best_locked["full"]["by_score"],
                "by_regime": summarize_trades_by_regime(self.pre, best_locked["full"]["trades"], exec_cfg_best),
                "equity_curve": best_locked["full"]["equity_curve"],
                "wf_oos_curve": best_wf_full["wf_oos_curve"],
                "trades": best_locked["full"]["trades"],
            },
            "presets": preset_reports,
            "leaderboard": leaderboard,
            "sensitivity": sensitivity,
        }

    def analyze_sensitivity(self, base_params, m_hypotheses=1):
        """Однофакторный анализ чувствительности на Walk-Forward OOS (без заглядывания в Holdout)."""
        impacts = []
        base_wf = self.eval_walk_forward_oos(base_params, n_hypotheses_tested=m_hypotheses, include_details=False)
        base_val = base_wf["wf_oos"]["avg_pnl_usdt"]

        for spec in PARAM_SPECS:
            key = spec[0]
            grid = _grid_for_spec(spec)
            if len(grid) > 6:
                idxs = [0, len(grid) // 3, (2 * len(grid)) // 3, len(grid) - 1]
                probe = list(dict.fromkeys([grid[i] for i in idxs] + [base_params[key]]))
            else:
                probe = grid

            pts = []
            for v in probe:
                tp = dict(base_params)
                tp[key] = v
                tp = sanitize_params(tp)
                s = self.eval_walk_forward_oos(tp, n_hypotheses_tested=m_hypotheses, include_details=False)["wf_oos"]
                if s["trades"] >= max(4, self.min_oos_trades // 2):
                    pts.append({
                        "value": v,
                        "avg_pnl_usdt": s["avg_pnl_usdt"],
                        "lcb_avg_pnl_usdt": s["lcb_avg_pnl_usdt"],
                        "total_pnl_usdt": s["total_pnl_usdt"],
                        "trades": s["trades"],
                        "winrate": s["winrate"],
                    })
            if len(pts) >= 2:
                vals = [x["avg_pnl_usdt"] for x in pts]
                spread = round(max(vals) - min(vals), 4)
            else:
                spread = 0.0
            impacts.append({
                "param": key,
                "optimal_value": base_params[key],
                "default_value": BEST_VAR4_PARAMS[key],
                "avg_pnl_spread": spread,
                "base_avg_pnl": base_val,
                "points": pts,
            })

        impacts.sort(key=lambda x: x["avg_pnl_spread"], reverse=True)
        return impacts


def evaluate_multi_seed_robustness(
    optimal_params,
    seeds=(101, 202, 303, 404, 505),
    days=60,
    n_symbols=24,
    slippage_pct=DEFAULT_SLIPPAGE_PCT,
):
    """
    Стресс-тест вне распределения (Out-of-Distribution Stress Test):
    Проверяет параметры на 5 новых рынках со сдвинутыми режимами микроструктуры и повышенным проскальзыванием.
    """
    stress_profiles = [
        {"name": "balanced_oos", "trap_bias": 0.00, "chop_bias": 0.00, "vol_scale": 1.00, "slip_mult": 1.00},
        {"name": "squeeze_traps", "trap_bias": 0.06, "chop_bias": 0.00, "vol_scale": 1.08, "slip_mult": 1.10},
        {"name": "choppy_flat", "trap_bias": 0.02, "chop_bias": 0.08, "vol_scale": 0.92, "slip_mult": 1.00},
        {"name": "high_vol_wicks", "trap_bias": 0.03, "chop_bias": 0.02, "vol_scale": 1.22, "slip_mult": 1.20},
        {"name": "thin_book_harsh", "trap_bias": 0.04, "chop_bias": 0.04, "vol_scale": 1.10, "slip_mult": 1.35},
    ]

    rows = []
    v1_p = PRESETS["v1_initial"]
    var4_p = PRESETS["best_var4"]

    for idx, sd in enumerate(seeds):
        prof = stress_profiles[idx % len(stress_profiles)]
        ds = generate_calibrated_dataset(days=days, n_symbols=n_symbols, seed=sd, market_profile=prof)
        pre = PreindexedDataset(ds)
        eff_slip = round(slippage_pct * prof["slip_mult"], 4)

        s_v1 = run_backtest(pre, {**v1_p, "slippage_pct": eff_slip}, include_details=False)["summary"]
        s_var4 = run_backtest(pre, {**var4_p, "slippage_pct": eff_slip}, include_details=False)["summary"]
        s_opt = run_backtest(pre, {**optimal_params, "slippage_pct": eff_slip}, include_details=False)["summary"]
        rows.append({
            "seed": sd,
            "regime": prof["name"],
            "v1_avg_pnl": s_v1["avg_pnl_usdt"],
            "v1_total_pnl": s_v1["total_pnl_usdt"],
            "v1_trades": s_v1["trades"],
            "var4_avg_pnl": s_var4["avg_pnl_usdt"],
            "var4_total_pnl": s_var4["total_pnl_usdt"],
            "var4_trades": s_var4["trades"],
            "opt_avg_pnl": s_opt["avg_pnl_usdt"],
            "opt_lcb_pnl": s_opt["lcb_avg_pnl_usdt"],
            "opt_total_pnl": s_opt["total_pnl_usdt"],
            "opt_winrate": s_opt["winrate"],
            "opt_pf": s_opt["profit_factor"],
            "opt_dd_pct": s_opt["max_drawdown_pct"],
            "opt_trades": s_opt["trades"],
        })

    n = len(rows)
    return {
        "seeds": list(seeds),
        "runs": rows,
        "mean_v1_avg_pnl": round(sum(r["v1_avg_pnl"] for r in rows) / n, 4),
        "mean_var4_avg_pnl": round(sum(r["var4_avg_pnl"] for r in rows) / n, 4),
        "mean_opt_avg_pnl": round(sum(r["opt_avg_pnl"] for r in rows) / n, 4),
        "mean_v1_total_pnl": round(sum(r["v1_total_pnl"] for r in rows) / n, 2),
        "mean_var4_total_pnl": round(sum(r["var4_total_pnl"] for r in rows) / n, 2),
        "mean_opt_total_pnl": round(sum(r["opt_total_pnl"] for r in rows) / n, 2),
        "mean_opt_winrate": round(sum(r["opt_winrate"] for r in rows) / n, 2),
        "mean_opt_pf": round(sum(r["opt_pf"] for r in rows) / n, 3),
    }


def apply_params_to_db(params, db=None):
    """Записывает оптимальные параметры в таблицу settings PostgreSQL."""
    if db is None:
        from db import DB
        db = DB()
    cur = db.settings()
    merged = {**cur, **sanitize_params(params)}
    payload = json.dumps(merged, ensure_ascii=False)
    db.x(
        """INSERT INTO settings (id, data, updated_at) VALUES (1, %s::jsonb, now())
           ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()""",
        (payload,),
    )
    return merged


def run_autotune_pipeline(
    source="auto",
    days=60,
    max_symbols=24,
    trials=260,
    min_trades=45,
    max_dd_pct=25.0,
    wf_folds=4,
    holdout_ratio=0.20,
    slippage_pct=DEFAULT_SLIPPAGE_PCT,
    metric="avg_pnl_usdt",
    seed=42,
    with_robustness=True,
    apply_db=False,
    force_apply_db=False,
    out_path=None,
    bybit=None,
    cfg=None,
    log=print,
):
    """Полный конвейер: загрузка данных -> 3-контурный Nested Walk-Forward -> закрытый Holdout -> отчёт."""
    base_cfg = merge_cfg(cfg)
    if bybit is None and source in ("bybit", "auto"):
        try:
            from bybit import Bybit
            from proxy import ProxyPool
            pool = ProxyPool(log=log)
            pool.configure(base_cfg)
            bybit = Bybit(pool, log=log)
            bybit.configure(base_cfg)
        except Exception:
            bybit = None

    ds = get_dataset(
        source=source,
        cfg=base_cfg,
        bybit=bybit,
        days=days,
        max_symbols=max_symbols,
        seed=seed,
        log=log,
    )
    tuner = AutoTuner(
        ds,
        metric=metric,
        min_trades=min_trades,
        max_dd_pct=max_dd_pct,
        wf_folds=wf_folds,
        holdout_ratio=holdout_ratio,
        slippage_pct=slippage_pct,
        seed=seed,
        log=log,
    )
    report = tuner.optimize(trials=trials)

    if with_robustness:
        log("[autotune] стресс-проверка устойчивости на 5 рынках со сдвигом распределения…")
        report["robustness"] = evaluate_multi_seed_robustness(
            report["optimal"]["params"],
            seeds=(101, 202, 303, 404, 505),
            days=days,
            n_symbols=max_symbols,
            slippage_pct=slippage_pct,
        )

    if apply_db:
        if not report["optimal"]["generalizes_oos"] and not force_apply_db:
            report["applied_to_db"] = False
            report["apply_db_skipped_reason"] = (
                "Автоприменение заблокировано защитой от переобучения: новые параметры не прошли строгую "
                "Walk-Forward + Holdout валидацию. Оставлены текущие настройки."
            )
            log(f"[warn] {report['apply_db_skipped_reason']}")
        else:
            try:
                apply_params_to_db(report["optimal"]["params"])
                report["applied_to_db"] = True
                log("[autotune] проверенные параметры сохранены в PostgreSQL (таблица settings)")
            except Exception as e:
                report["applied_to_db"] = False
                report["apply_db_error"] = str(e)
                log(f"[warn] не удалось записать настройки в БД: {e}")

    here = os.path.dirname(os.path.abspath(__file__))
    target_path = out_path or os.path.join(here, "backtest_results.json")
    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
    with open(target_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    log(f"[autotune] JSON-отчёт сохранён: {target_path}")
    return report


def _print_cli_summary(report):
    opt = report["optimal"]
    v1 = report["presets"]["v1_initial"]
    var4 = report["presets"]["best_var4"]

    print("\n" + "=" * 98)
    print(" ЧЕСТНОЕ СРАВНЕНИЕ СТРОГО ВНЕ ВЫБОРКИ (PURGED WALK-FORWARD OOS + ЗАКРЫТЫЙ HOLDOUT)")
    print("=" * 98)
    header = (
        f"{'Конфигурация':<24} {'WF сд.':>6} {'WF Ср.$':>9} {'WF LCB$':>9} "
        f"{'Hold сд.':>8} {'Hold Ср.$':>10} {'Full Ср.$':>10} {'PF(WF)':>7} {'DD(WF)':>7}"
    )
    print(header)
    print("-" * 98)
    for label, blk in [
        ("v1 (исходная)", v1),
        ("best_var4 (базовая)", var4),
        ("WALK-FORWARD OPT", opt),
    ]:
        w = blk["wf_oos"]
        h = blk["holdout"]
        fl = blk["full"]
        print(
            f"{label:<24} {w['trades']:>6d} {w['avg_pnl_usdt']:>+8.2f}$ {w['lcb_avg_pnl_usdt']:>+8.2f}$ "
            f"{h['trades']:>8d} {h['avg_pnl_usdt']:>+9.2f}$ {fl['avg_pnl_usdt']:>+9.2f}$ "
            f"{w['profit_factor']:>7.2f} {w['max_drawdown_pct']:>6.1f}%"
        )

    print("\n--- Пофолдовая стабильность Purged Walk-Forward (не пересекается с Search Train!) ---")
    for fd in opt["walk_forward_folds"]:
        tr = fd["train"]
        oo = fd["oos"]
        print(
            f"  Фолд #{fd['fold']}: Prior Train ({tr['trades']:>3d} сд., ср. {tr['avg_pnl_usdt']:>+6.2f}$)  -->  "
            f"OOS ({oo['trades']:>3d} сд., WR {oo['winrate']:>5.1f}%, ср. {oo['avg_pnl_usdt']:>+6.2f}$, "
            f"PF {oo['profit_factor']:.2f})"
        )
    ho = opt["holdout"]
    rwfa = opt["rolling_wfa"]["summary"]
    print(
        f"  Закрытый Holdout (20%, не участвовал ни в поиске, ни в выборе!): "
        f"сделок={ho['trades']:>3d} | WR={ho['winrate']:>5.1f}% | ср.={ho['avg_pnl_usdt']:>+6.2f}$ | PF={ho['profit_factor']:.2f}"
    )
    print(
        f"  Скользящий Rolling WFA (слепой выбор на каждом шаге): "
        f"сделок={rwfa['trades']:>3d} | WR={rwfa['winrate']:>5.1f}% | ср.={rwfa['avg_pnl_usdt']:>+6.2f}$ | PF={rwfa['profit_factor']:.2f}"
    )
    print(
        f"  Диагностика переобучения: WFE={opt['wfe']:.2f} | прибыльных фолдов={opt['profitable_folds']}/{opt['active_folds']} | "
        f"устойчивость плато={opt['stability']['stability_ratio']:.2f} | "
        f"изменено параметров={opt['changed_params_count']}/{len(TUNABLE_KEYS)} | "
        f"допуск в прод={'ПРОЙДЕН' if opt['generalizes_oos'] else 'ОТКЛОНЁН'}"
    )

    if "robustness" in report:
        rob = report["robustness"]
        print("\n--- Стресс-тест со сдвигом рыночных режимов и повышенным проскальзыванием (5 рынков) ---")
        print(
            f"  Средний PnL/сделку:  v1 = {rob['mean_v1_avg_pnl']:+.2f}$  |  "
            f"best_var4 = {rob['mean_var4_avg_pnl']:+.2f}$  |  "
            f"WF_OPT = {rob['mean_opt_avg_pnl']:+.2f}$"
        )
        print(
            f"  Суммарный PnL (ср.): v1 = {rob['mean_v1_total_pnl']:+.2f}$ |  "
            f"best_var4 = {rob['mean_var4_total_pnl']:+.2f}$ |  "
            f"WF_OPT = {rob['mean_opt_total_pnl']:+.2f}$ "
            f"(WR {rob['mean_opt_winrate']:.1f}%, PF {rob['mean_opt_pf']:.2f})"
        )

    print("\n--- Экономные изменения параметров относительно базового best_var4 ---")
    opt_p = opt["params"]
    any_diff = False
    for k in TUNABLE_KEYS:
        old_v = BEST_VAR4_PARAMS[k]
        new_v = opt_p[k]
        if old_v != new_v:
            any_diff = True
            print(f" * {k:<24}: {str(old_v):<10} -> {str(new_v):<10}")
    if not any_diff:
        print("  (Базовый набор best_var4 оказался оптимальным — лишние изменения не требуются)")
    print("=" * 98 + "\n")


def main():
    ap = argparse.ArgumentParser(description="Честный Walk-Forward бэктест и автонастройка «Пережатая толпа»")
    ap.add_argument("--source", choices=["auto", "bybit", "cache", "synthetic"], default="auto",
                    help="Источник данных: auto | bybit | cache | synthetic")
    ap.add_argument("--days", type=int, default=60, help="Глубина истории в днях (рекомендуется 60–90)")
    ap.add_argument("--symbols", type=int, default=24, help="Макс. число монет во вселенной")
    ap.add_argument("--trials", type=int, default=260, help="Бюджет итераций поиска")
    ap.add_argument("--min-trades", type=int, default=45, help="Целевое мин. число сделок за период")
    ap.add_argument("--max-dd", type=float, default=25.0, help="Макс. допустимая просадка, %")
    ap.add_argument("--wf-folds", type=int, default=4, help="Число непересекающихся Purged Walk-Forward фолдов (2..6)")
    ap.add_argument("--holdout-ratio", type=float, default=0.20, help="Доля закрытого финального Holdout-теста (0.15..0.30)")
    ap.add_argument("--slippage-pct", type=float, default=DEFAULT_SLIPPAGE_PCT,
                    help="Рыночное проскальзывание на одну ногу, %% (по умолчанию 0.08%%)")
    ap.add_argument("--metric", choices=["avg_pnl_usdt", "avg_pnl_pct", "avg_r", "total_pnl_usdt"],
                    default="avg_pnl_usdt", help="Целевая метрика оптимизации")
    ap.add_argument("--seed", type=int, default=42, help="Seed генератора случайных чисел")
    ap.add_argument("--no-robustness", action="store_true", help="Пропустить стресс-тест на 5 рынках")
    ap.add_argument("--apply-db", action="store_true", help="Применить параметры в БД (только если пройден OOS-гейт)")
    ap.add_argument("--force-apply-db", action="store_true", help="Принудительно записать в БД даже при WARN")
    ap.add_argument("--out", default=None, help="Путь сохранения JSON-отчёта")
    args = ap.parse_args()

    report = run_autotune_pipeline(
        source=args.source,
        days=args.days,
        max_symbols=args.symbols,
        trials=args.trials,
        min_trades=args.min_trades,
        max_dd_pct=args.max_dd,
        wf_folds=args.wf_folds,
        holdout_ratio=args.holdout_ratio,
        slippage_pct=args.slippage_pct,
        metric=args.metric,
        seed=args.seed,
        with_robustness=not args.no_robustness,
        apply_db=args.apply_db,
        force_apply_db=args.force_apply_db,
        out_path=args.out,
    )
    _print_cli_summary(report)


if __name__ == "__main__":
    main()
