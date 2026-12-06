"""
Модуль бэктестирования и автонастройки оптимальных параметров стратегии «Пережатая толпа».

Целевая функция по умолчанию: максимальный средний PnL на сделку (`avg_pnl_usdt`, $)
при соблюдении минимально статистически значимого числа сделок (`min_trades`),
контроле просадки (`max_dd_pct`) и проверке вне выборки (Chronological Train / Validation Split).

Алгоритм 4-этапной оптимизации (AutoTuner):
  1. Оценка эталонных пресетов (исходный v1, текущий best_var4, классический БУ, SHORT-only и др.).
  2. Глобальный стратифицированный поиск (Latin-Hypercube / Random Search с проверкой ограничений).
  3. Эволюционное скрещивание и адаптивная мутация лучших элитных конфигураций.
  4. Покоординатный подъём (Coordinate Ascent) по каждому параметру и связанным парам
     с отсевом переобученных конфигураций на отложенной (Out-of-Sample) выборке.

Использование из командной строки:
  cd bot
  python3 autotune.py --source auto --days 45 --trials 350 --min-trades 30
  python3 autotune.py --source bybit --days 30 --apply-db
"""
import argparse
import json
import os
import random
import time
from datetime import datetime, timezone

from backtest import PreindexedDataset, merge_cfg, run_backtest
from config import DEFAULTS
from market_data import generate_calibrated_dataset, get_dataset

# Описание пространства настраиваемых параметров: (ключ, тип, мин, макс, шаг)
PARAM_SPECS = [
    # Детектор пережатой толпы
    ("funding_min_pct", "float", 0.02, 0.12, 0.01),
    ("funding_strong_pct", "float", 0.16, 0.44, 0.02),
    ("oi_change_min_pct", "float", 2.0, 10.0, 1.0),
    ("oi_strong_pct", "float", 12.0, 32.0, 2.0),
    ("ls_strong_skew", "float", 0.10, 0.28, 0.02),
    ("oi_turnover_strong", "float", 0.35, 0.80, 0.05),
    ("ext_min_pct", "float", 3.0, 9.0, 0.5),
    ("min_score", "int", 58, 86, 2),
    ("require_oi_drop", "bool", 0, 1, 1),
    # Вход и стоп-лосс
    ("allow_long", "bool", 0, 1, 1),
    ("allow_short", "bool", 0, 1, 1),
    ("max_drop_atr", "float", 1.2, 3.4, 0.2),
    ("sl_atr_buffer", "float", 0.2, 1.4, 0.1),
    ("min_sl_pct", "float", 1.4, 4.4, 0.2),
    ("max_sl_pct", "float", 8.0, 14.0, 1.0),
    # Тейк-профиты, трейлинг и time-cut
    ("tp1_r", "float", 0.8, 2.2, 0.1),
    ("tp2_r", "float", 1.6, 3.8, 0.2),
    ("tp3_r", "float", 2.8, 6.2, 0.2),
    ("tp1_share", "int", 20, 60, 5),
    ("tp2_share", "int", 15, 45, 5),
    ("use_trailing", "bool", 0, 1, 1),
    ("trail_atr_mult", "float", 1.2, 6.0, 0.3),
    ("early_time_exit_hours", "int", 0, 12, 1),
    ("early_time_min_r", "float", 0.0, 0.8, 0.1),
    ("signal_ttl_hours", "int", 10, 32, 2),
    ("cooldown_min", "int", 180, 720, 60),
]

TUNABLE_KEYS = [p[0] for p in PARAM_SPECS]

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
        "oi_strong_pct": 25.0,
        "ls_strong_skew": 0.20,
        "oi_turnover_strong": 0.60,
        "ext_min_pct": 6.0,
        "min_score": 65,
        "require_oi_drop": False,
        "allow_long": True,
        "allow_short": True,
        "max_drop_atr": 2.0,
        "sl_atr_buffer": 0.5,
        "min_sl_pct": 1.5,
        "max_sl_pct": 12.0,
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "tp3_r": 3.5,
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
        "tp1_share": 40,
        "tp2_share": 35,
    },
    "wide_trail_oi_drop": {
        **BEST_VAR4_PARAMS,
        "require_oi_drop": True,
        "trail_atr_mult": 3.6,
        "tp1_share": 30,
        "tp2_share": 35,
        "tp1_r": 1.5,
        "tp2_r": 2.8,
        "tp3_r": 4.8,
    },
    "short_only_strict": {
        **BEST_VAR4_PARAMS,
        "allow_long": False,
        "allow_short": True,
        "min_score": 74,
        "require_oi_drop": True,
        "trail_atr_mult": 3.6,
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


def sanitize_params(raw_params):
    """Нормализует параметры и гарантирует выполнение всех логических инвариантов стратегии."""
    p = {}
    for key, kind, lo, hi, step in PARAM_SPECS:
        val = raw_params.get(key, DEFAULTS[key])
        p[key] = _snap_val(val, kind, lo, hi, step)

    # Хотя бы одно направление должно быть включено
    if not p["allow_long"] and not p["allow_short"]:
        p["allow_short"] = True

    # Инвариант стопов
    if p["max_sl_pct"] < p["min_sl_pct"] + 2.0:
        p["max_sl_pct"] = round(min(14.0, p["min_sl_pct"] + 3.0), 2)

    # Строгая монотонность целей TP1 < TP2 < TP3 с минимальным зазором
    if p["tp2_r"] < round(p["tp1_r"] + 0.4, 4):
        p["tp2_r"] = _snap_val(p["tp1_r"] + 0.6, "float", 1.6, 3.8, 0.2)
    if p["tp3_r"] < round(p["tp2_r"] + 0.6, 4):
        p["tp3_r"] = _snap_val(p["tp2_r"] + 0.8, "float", 2.8, 6.2, 0.2)

    # Сумма долей TP1 + TP2 <= 90%, чтобы оставался хвост под TP3 / трейлинг (и <= 100% для API)
    if p["tp1_share"] + p["tp2_share"] > 90:
        overflow = (p["tp1_share"] + p["tp2_share"]) - 90
        p["tp2_share"] = max(15, p["tp2_share"] - overflow)
        if p["tp1_share"] + p["tp2_share"] > 90:
            p["tp1_share"] = 90 - p["tp2_share"]

    # Для 15m стратегии time-cut либо выключен (0ч), либо не менее 2 часов (8 свечей)
    if p["early_time_exit_hours"] == 1:
        p["early_time_exit_hours"] = 2
    if p["early_time_exit_hours"] == 0:
        p["early_time_min_r"] = 0.0

    return p


def _params_signature(p):
    return tuple(p[k] for k in TUNABLE_KEYS)


class AutoTuner:
    """
    Автонастройщик параметров стратегии с защитой от переобучения.
    Максимизирует средний PnL на сделку (`avg_pnl_usdt` или выбранную метрику).
    """

    def __init__(
        self,
        dataset,
        metric="avg_pnl_usdt",
        min_trades=30,
        max_dd_pct=25.0,
        train_ratio=0.70,
        seed=42,
        log=print,
    ):
        self.pre = dataset if isinstance(dataset, PreindexedDataset) else PreindexedDataset(dataset)
        self.metric = metric
        self.min_trades = max(5, int(min_trades))
        self.max_dd_pct = float(max_dd_pct)
        self.train_ratio = max(0.5, min(0.85, float(train_ratio)))
        self.rng = random.Random(seed)
        self.log = log

        total_steps = len(self.pre.timeline)
        self.split_step = int(total_steps * self.train_ratio)
        self.total_steps = total_steps

        # Минимальные пороги числа сделок на обучающем и проверочном окнах
        self.min_train_trades = max(8, int(round(self.min_trades * self.train_ratio * 0.72)))
        self.min_val_trades = max(4, int(round(self.min_trades * (1.0 - self.train_ratio) * 0.55)))

        self._train_cache = {}
        self._full_cache = {}
        self.evaluations = 0

    def eval_train(self, params):
        p = sanitize_params(params)
        sig = _params_signature(p)
        if sig in self._train_cache:
            return self._train_cache[sig]
        self.evaluations += 1
        res = run_backtest(self.pre, p, start_step=0, end_step=self.split_step, include_details=False)["summary"]
        score = self._train_objective(res)
        item = (score, res, p)
        self._train_cache[sig] = item
        return item

    def eval_splits(self, params, include_details=False):
        p = sanitize_params(params)
        sig = (_params_signature(p), include_details)
        if sig in self._full_cache:
            return self._full_cache[sig]
        train_res = run_backtest(self.pre, p, start_step=0, end_step=self.split_step, include_details=include_details)
        val_res = run_backtest(self.pre, p, start_step=self.split_step, end_step=self.total_steps, include_details=include_details)
        full_res = run_backtest(self.pre, p, start_step=0, end_step=self.total_steps, include_details=include_details)
        out = {"params": p, "train": train_res, "val": val_res, "full": full_res}
        self._full_cache[sig] = out
        return out

    def _train_objective(self, summary):
        """
        Целевая функция на обучающей выборке:
          * основной критерий — средний PnL на сделку (`avg_pnl_usdt` / выбранная метрика);
          * мягкая байесовская регуляризация на объём выборки n / (n + 6), чтобы при равном среднем
            предпочитать статистически более надёжные наборы;
          * штраф за недостаточное количество сделок (< min_train_trades) и за превышение max_dd_pct.
        """
        n = summary["trades"]
        if n == 0:
            return -1e6
        val = float(summary.get(self.metric, summary["avg_pnl_usdt"]))
        dd = float(summary["max_drawdown_pct"])

        if n < self.min_train_trades:
            # Гладкий штраф за дефицит сделок, сохраняющий градиент к области допустимых решений
            ratio = n / max(1, self.min_train_trades)
            return -500.0 + 400.0 * ratio + val * ratio

        confidence = n / (n + 6.0)
        dd_penalty = max(0.0, dd - self.max_dd_pct) * 0.5
        return val * confidence - dd_penalty

    def _random_candidate(self, lhs_bucket=None, lhs_total=None):
        raw = {}
        for idx, (key, kind, lo, hi, step) in enumerate(PARAM_SPECS):
            if kind == "bool":
                raw[key] = self.rng.random() < 0.5
            else:
                if lhs_bucket is not None and lhs_total:
                    # Стратифицированное сэмплирование по интервалу
                    b = (lhs_bucket + idx * 7) % lhs_total
                    u = (b + self.rng.random()) / lhs_total
                else:
                    u = self.rng.random()
                raw[key] = lo + u * (hi - lo)
        return sanitize_params(raw)

    def _mutate(self, parent_a, parent_b=None, rate=0.32):
        child = {}
        for key, kind, lo, hi, step in PARAM_SPECS:
            base = parent_a[key]
            if parent_b is not None and self.rng.random() < 0.45:
                base = parent_b[key]
            if self.rng.random() < rate:
                if kind == "bool":
                    base = not bool(base)
                else:
                    delta = self.rng.choice([-3, -2, -1, 1, 2, 3]) * step
                    base = float(base) + delta
            child[key] = base
        return sanitize_params(child)

    def optimize(self, trials=320):
        t0 = time.time()
        history = []

        # --- Этап 1: Базовые пресеты ---
        preset_reports = {}
        population = []
        for name, p_cfg in PRESETS.items():
            sc, tr_sum, clean_p = self.eval_train(p_cfg)
            population.append((sc, tr_sum, clean_p))
            splits = self.eval_splits(clean_p, include_details=(name in ("v1_initial", "best_var4")))
            preset_reports[name] = {
                "params": clean_p,
                "train": splits["train"]["summary"],
                "val": splits["val"]["summary"],
                "full": splits["full"]["summary"],
                "equity_curve": splits["full"].get("equity_curve"),
            }
            history.append({
                "stage": "preset",
                "trial": len(history) + 1,
                "name": name,
                "train_metric": tr_sum[self.metric],
                "train_trades": tr_sum["trades"],
            })

        # Распределяем бюджет испытаний между глобальным поиском, эволюцией и локальной полировкой
        n_global = max(40, int(trials * 0.45))
        n_evo = max(30, int(trials * 0.35))

        # --- Этап 2: Стратифицированный глобальный поиск ---
        for b in range(n_global):
            cand = self._random_candidate(lhs_bucket=b, lhs_total=n_global)
            sc, tr_sum, clean_p = self.eval_train(cand)
            population.append((sc, tr_sum, clean_p))
            if (b + 1) % 50 == 0:
                best_so_far = max(population, key=lambda x: x[0])
                self.log(
                    f"[autotune] global {b + 1}/{n_global}: best train {self.metric}={best_so_far[1][self.metric]:+.3f} "
                    f"(trades={best_so_far[1]['trades']})"
                )

        # --- Этап 3: Эволюционный поиск вокруг топ-элиты ---
        population.sort(key=lambda x: x[0], reverse=True)
        elites = population[: max(10, min(24, len(population) // 5))]
        for e_idx in range(n_evo):
            pa = self.rng.choice(elites)[2]
            pb = self.rng.choice(elites)[2]
            rate = 0.35 if e_idx < n_evo // 2 else 0.18
            cand = self._mutate(pa, pb, rate=rate)
            sc, tr_sum, clean_p = self.eval_train(cand)
            population.append((sc, tr_sum, clean_p))
            if sc > elites[-1][0]:
                # Обновляем пул элит без дубликатов
                sigs = {_params_signature(x[2]) for x in elites}
                if _params_signature(clean_p) not in sigs:
                    elites.append((sc, tr_sum, clean_p))
                    elites.sort(key=lambda x: x[0], reverse=True)
                    elites = elites[:24]

        # --- Этап 4: Покоординатный подъём (Coordinate Ascent) для топ-3 независимых кандидатов ---
        population.sort(key=lambda x: x[0], reverse=True)
        unique_top = []
        seen_sigs = set()
        for item in population:
            s = _params_signature(item[2])
            if s not in seen_sigs:
                seen_sigs.add(s)
                unique_top.append(item)
            if len(unique_top) >= 4:
                break

        polished_candidates = []
        for seed_rank, (_, _, start_p) in enumerate(unique_top[:3]):
            cur_p = dict(start_p)
            cur_sc, cur_sum, cur_p = self.eval_train(cur_p)
            for _pass in range(2):
                improved = False
                for spec in PARAM_SPECS:
                    key = spec[0]
                    grid = _grid_for_spec(spec)
                    cur_val = cur_p[key]
                    # Проверяем соседей и опорные точки оси
                    if len(grid) > 7 and cur_val in grid:
                        ci = grid.index(cur_val)
                        probe = [grid[j] for j in range(max(0, ci - 3), min(len(grid), ci + 4))]
                        probe += [grid[0], grid[len(grid) // 2], grid[-1]]
                        probe = list(dict.fromkeys(probe))
                    else:
                        probe = grid
                    for val in probe:
                        if val == cur_p[key]:
                            continue
                        trial_p = dict(cur_p)
                        trial_p[key] = val
                        sc, tr_sum, clean_p = self.eval_train(trial_p)
                        if sc > cur_sc + 1e-6:
                            cur_sc, cur_sum, cur_p = sc, tr_sum, clean_p
                            improved = True
                if not improved:
                    break
            polished_candidates.append((cur_sc, cur_sum, cur_p))

        # --- Отбор финального оптимума с проверкой на Out-of-Sample (Validation) ---
        all_elites = polished_candidates + unique_top[:16]
        dedup_elites = []
        seen_final = set()
        for sc, tr_sum, p in all_elites:
            s = _params_signature(p)
            if s not in seen_final:
                seen_final.add(s)
                dedup_elites.append(p)

        evaluated_finalists = []
        for p in dedup_elites:
            sp = self.eval_splits(p, include_details=False)
            tr_s = sp["train"]["summary"]
            vl_s = sp["val"]["summary"]
            fl_s = sp["full"]["summary"]
            generalizes = (
                fl_s["trades"] >= self.min_trades
                and vl_s["trades"] >= self.min_val_trades
                and vl_s["avg_pnl_usdt"] > 0.0
                and fl_s["max_drawdown_pct"] <= self.max_dd_pct
            )
            evaluated_finalists.append({
                "params": p,
                "generalizes": generalizes,
                "train": tr_s,
                "val": vl_s,
                "full": fl_s,
            })

        valid_pool = [f for f in evaluated_finalists if f["generalizes"]]
        if valid_pool:
            # Среди всех обобщающихся конфигураций выбираем конфигурацию с САМЫМ ВЫСОКИМ средним PnL!
            valid_pool.sort(
                key=lambda f: (
                    f["full"][self.metric],
                    f["val"][self.metric],
                    f["full"]["profit_factor"],
                ),
                reverse=True,
            )
            winner_meta = valid_pool[0]
        else:
            # Резервный выбор при очень коротком датасете: максимум целевой метрики с >= min_trades // 2
            fallback_pool = [f for f in evaluated_finalists if f["full"]["trades"] >= max(5, self.min_trades // 2)]
            pool_to_use = fallback_pool or evaluated_finalists
            pool_to_use.sort(key=lambda f: f["full"][self.metric], reverse=True)
            winner_meta = pool_to_use[0]

        best_params = winner_meta["params"]
        best_full_details = self.eval_splits(best_params, include_details=True)

        # Топ-10 лучших конфигураций для таблицы лидерборда
        leaderboard_src = sorted(
            evaluated_finalists,
            key=lambda f: (1 if f["generalizes"] else 0, f["full"][self.metric], f["val"][self.metric]),
            reverse=True,
        )[:10]

        sensitivity = self.analyze_sensitivity(best_params)
        elapsed_sec = round(time.time() - t0, 2)

        self.log(
            f"[autotune] готово за {elapsed_sec}с ({self.evaluations} уник. прогонов): "
            f"оптимум {self.metric}={best_full_details['full']['summary'][self.metric]:+.3f}, "
            f"сделок={best_full_details['full']['summary']['trades']}, "
            f"OOS avg_pnl=${best_full_details['val']['summary']['avg_pnl_usdt']:+.2f}"
        )

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "dataset": {
                "source": self.pre.source,
                "days": self.pre.days,
                "symbols_count": len(self.pre.symbols),
                "bars_count": self.total_steps,
                "train_bars": self.split_step,
                "val_bars": self.total_steps - self.split_step,
            },
            "config": {
                "metric": self.metric,
                "min_trades": self.min_trades,
                "max_dd_pct": self.max_dd_pct,
                "train_ratio": self.train_ratio,
                "trials_requested": trials,
                "unique_evaluations": self.evaluations,
                "elapsed_sec": elapsed_sec,
            },
            "optimal": {
                "params": best_params,
                "generalizes_oos": winner_meta["generalizes"],
                "train": best_full_details["train"]["summary"],
                "val": best_full_details["val"]["summary"],
                "full": best_full_details["full"]["summary"],
                "by_side": best_full_details["full"]["by_side"],
                "by_reason": best_full_details["full"]["by_reason"],
                "by_score": best_full_details["full"]["by_score"],
                "equity_curve": best_full_details["full"]["equity_curve"],
                "trades": best_full_details["full"]["trades"],
            },
            "presets": preset_reports,
            "leaderboard": leaderboard_src,
            "sensitivity": sensitivity,
        }

    def analyze_sensitivity(self, base_params):
        """Однофакторный анализ чувствительности среднего PnL вокруг оптимальной точки."""
        impacts = []
        base_sum = run_backtest(self.pre, base_params, include_details=False)["summary"]
        base_val = base_sum["avg_pnl_usdt"]

        for spec in PARAM_SPECS:
            key = spec[0]
            grid = _grid_for_spec(spec)
            if len(grid) > 7:
                # Берём 5 равномерных точек по диапазону + текущее значение
                idxs = [0, len(grid) // 4, len(grid) // 2, (3 * len(grid)) // 4, len(grid) - 1]
                probe = list(dict.fromkeys([grid[i] for i in idxs] + [base_params[key]]))
            else:
                probe = grid

            pts = []
            for v in probe:
                tp = dict(base_params)
                tp[key] = v
                tp = sanitize_params(tp)
                s = run_backtest(self.pre, tp, include_details=False)["summary"]
                if s["trades"] >= max(5, self.min_trades // 2):
                    pts.append({
                        "value": v,
                        "avg_pnl_usdt": s["avg_pnl_usdt"],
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


def evaluate_multi_seed_robustness(optimal_params, seeds=(101, 202, 303, 404, 505), days=45, n_symbols=24):
    """
    Проверяет найденные параметры на независимых рыночных реализациях (не участвовавших в настройке!),
    сравнивая оптимум против исходного v1 и текущего best_var4.
    """
    rows = []
    v1_p = PRESETS["v1_initial"]
    var4_p = PRESETS["best_var4"]

    for sd in seeds:
        ds = generate_calibrated_dataset(days=days, n_symbols=n_symbols, seed=sd)
        pre = PreindexedDataset(ds)
        s_v1 = run_backtest(pre, v1_p, include_details=False)["summary"]
        s_var4 = run_backtest(pre, var4_p, include_details=False)["summary"]
        s_opt = run_backtest(pre, optimal_params, include_details=False)["summary"]
        rows.append({
            "seed": sd,
            "v1_avg_pnl": s_v1["avg_pnl_usdt"],
            "v1_total_pnl": s_v1["total_pnl_usdt"],
            "v1_trades": s_v1["trades"],
            "var4_avg_pnl": s_var4["avg_pnl_usdt"],
            "var4_total_pnl": s_var4["total_pnl_usdt"],
            "var4_trades": s_var4["trades"],
            "opt_avg_pnl": s_opt["avg_pnl_usdt"],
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
    days=45,
    max_symbols=24,
    trials=320,
    min_trades=30,
    max_dd_pct=25.0,
    metric="avg_pnl_usdt",
    seed=42,
    with_robustness=True,
    apply_db=False,
    out_path=None,
    bybit=None,
    cfg=None,
    log=print,
):
    """Полный конвейер: загрузка данных -> оптимизация -> кросс-проверка устойчивости -> сохранение отчёта."""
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
        seed=seed,
        log=log,
    )
    report = tuner.optimize(trials=trials)

    if with_robustness:
        log("[autotune] проверка устойчивости на 5 независимых рыночных выборках…")
        report["robustness"] = evaluate_multi_seed_robustness(
            report["optimal"]["params"],
            seeds=(101, 202, 303, 404, 505),
            days=days,
            n_symbols=max_symbols,
        )

    if apply_db:
        try:
            apply_params_to_db(report["optimal"]["params"])
            report["applied_to_db"] = True
            log("[autotune] оптимальные параметры сохранены в PostgreSQL (таблица settings)")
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

    print("\n" + "=" * 88)
    print(" СРАВНЕНИЕ КОНФИГУРАЦИЙ НА ПОЛНОМ ПЕРИОДЕ БЭКТЕСТА")
    print("=" * 88)
    header = f"{'Конфигурация':<24} {'Сделок':>7} {'Winrate':>8} {'Ср. PnL $':>11} {'Ср. PnL %':>10} {'Всего PnL':>11} {'PF':>7} {'MaxDD':>7}"
    print(header)
    print("-" * 88)
    for label, s in [
        ("v1 (исходная)", v1["full"]),
        ("best_var4 (текущая)", var4["full"]),
        ("AUTOTUNED (оптимум)", opt["full"]),
    ]:
        print(
            f"{label:<24} {s['trades']:>7d} {s['winrate']:>7.1f}% "
            f"{s['avg_pnl_usdt']:>+10.2f}$ {s['avg_pnl_pct']:>+9.2f}% "
            f"{s['total_pnl_usdt']:>+10.2f}$ {s['profit_factor']:>7.2f} {s['max_drawdown_pct']:>6.1f}%"
        )

    print("\n--- Проверка вне выборки (Train 70% vs Out-of-Sample Validation 30%) ---")
    for split_lbl, s in [("Train (обучение)", opt["train"]), ("Validation (OOS)", opt["val"])]:
        print(
            f"  {split_lbl:<20}: сделок={s['trades']:>3d} | winrate={s['winrate']:>5.1f}% | "
            f"ср. PnL={s['avg_pnl_usdt']:>+6.2f}$ ({s['avg_pnl_pct']:>+5.2f}%) | "
            f"всего={s['total_pnl_usdt']:>+8.2f}$ | PF={s['profit_factor']:.2f}"
        )

    if "robustness" in report:
        rob = report["robustness"]
        print("\n--- Стресс-тест на 5 новых независимых рынках (225 дней вне обучения) ---")
        print(
            f"  Средний PnL/сделку:  v1 = {rob['mean_v1_avg_pnl']:+.2f}$  |  "
            f"best_var4 = {rob['mean_var4_avg_pnl']:+.2f}$  |  "
            f"AUTOTUNED = {rob['mean_opt_avg_pnl']:+.2f}$"
        )
        print(
            f"  Суммарный PnL (ср.): v1 = {rob['mean_v1_total_pnl']:+.2f}$ |  "
            f"best_var4 = {rob['mean_var4_total_pnl']:+.2f}$ |  "
            f"AUTOTUNED = {rob['mean_opt_total_pnl']:+.2f}$ "
            f"(WR {rob['mean_opt_winrate']:.1f}%, PF {rob['mean_opt_pf']:.2f})"
        )

    print("\n--- Ключевые изменённые оптимальные параметры (относительно best_var4) ---")
    opt_p = opt["params"]
    for k in TUNABLE_KEYS:
        old_v = BEST_VAR4_PARAMS[k]
        new_v = opt_p[k]
        marker = " *" if old_v != new_v else "  "
        print(f"{marker} {k:<24}: {str(old_v):<10} -> {str(new_v):<10}")
    print("=" * 88 + "\n")


def main():
    ap = argparse.ArgumentParser(description="Бэктест и автонастройка стратегии «Пережатая толпа»")
    ap.add_argument("--source", choices=["auto", "bybit", "cache", "synthetic"], default="auto",
                    help="Источник данных: auto | bybit | cache | synthetic")
    ap.add_argument("--days", type=int, default=45, help="Глубина истории в днях (по умолчанию 45)")
    ap.add_argument("--symbols", type=int, default=24, help="Макс. число монет во вселенной")
    ap.add_argument("--trials", type=int, default=350, help="Бюджет итераций глобального/эволюционного поиска")
    ap.add_argument("--min-trades", type=int, default=35, help="Мин. число сделок за весь период для валидности")
    ap.add_argument("--max-dd", type=float, default=25.0, help="Макс. допустимая просадка, %")
    ap.add_argument("--metric", choices=["avg_pnl_usdt", "avg_pnl_pct", "avg_r", "total_pnl_usdt"],
                    default="avg_pnl_usdt", help="Целевая метрика оптимизации")
    ap.add_argument("--seed", type=int, default=42, help="Seed генератора случайных чисел")
    ap.add_argument("--no-robustness", action="store_true", help="Пропустить мульти-сид стресс-тест")
    ap.add_argument("--apply-db", action="store_true", help="Применить найденные параметры в БД PostgreSQL")
    ap.add_argument("--out", default=None, help="Путь сохранения JSON-отчёта")
    args = ap.parse_args()

    report = run_autotune_pipeline(
        source=args.source,
        days=args.days,
        max_symbols=args.symbols,
        trials=args.trials,
        min_trades=args.min_trades,
        max_dd_pct=args.max_dd,
        metric=args.metric,
        seed=args.seed,
        with_robustness=not args.no_robustness,
        apply_db=args.apply_db,
        out_path=args.out,
    )
    _print_cli_summary(report)


if __name__ == "__main__":
    main()
