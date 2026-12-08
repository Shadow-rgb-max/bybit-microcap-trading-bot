"""Автотесты честного движка бэктеста, трекера сопровождения и Purged Walk-Forward автонастройки."""
import copy
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.dirname(HERE)
if BOT_DIR not in sys.path:
    sys.path.insert(0, BOT_DIR)

from autotune import BEST_VAR4_PARAMS, PRESETS, AutoTuner, _build_strict_three_way_splits, sanitize_params
from backtest import PreindexedDataset, merge_cfg, run_backtest
from config import DEFAULTS
from market_data import generate_calibrated_dataset
from regime import classify_preindexed_bar, classify_screener_rows, summarize_trades_by_regime
import tracker


class DummyDB:
    def __init__(self, open_trades):
        self.trades = open_trades
        self.closed_updates = []
        self.state_updates = []
        self.logs = []

    def q(self, sql, params=None):
        if "SELECT * FROM trades" in sql:
            return [t for t in self.trades if t["status"] == "open"]
        if "UPDATE trades SET status='closed'" in sql:
            tid = params[-1]
            for t in self.trades:
                if t["id"] == tid and t["status"] == "open":
                    t["status"] = "closed"
                    self.closed_updates.append((tid, params))
                    return [{"id": tid}]
            return []
        return []

    def x(self, sql, params=None):
        self.state_updates.append((sql, params))

    def log(self, level, msg):
        self.logs.append((level, msg))


class DummyBybit:
    def __init__(self, klines_1m):
        self._kl = klines_1m

    def klines(self, symbol, interval="1", limit=90):
        return self._kl[-limit:]


class DummyTG:
    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)
        return True


def test_tracker_no_intrabar_trailing_lookahead():
    """
    Регрессионный тест: сильная бычья свеча после TP1 (с минимумом ниже будущего трейлинг-стопа
    от закрытия этой же свечи) НЕ должна ложно выбивать позицию по стопу внутри этой же свечи.
    """
    from datetime import datetime, timezone

    opened_dt = datetime.fromtimestamp(1_700_000_000, tz=timezone.utc)
    base_ms = 1_700_000_000_000
    trade = {
        "id": 1,
        "symbol": "TESTUSDT",
        "side": "LONG",
        "entry": 100.0,
        "sl": 100.0,
        "tp1": 102.0,
        "tp2": 108.0,
        "tp3": 115.0,
        "tp_hit": 1,
        "remaining": 0.55,
        "realized_pct": 0.9,
        "size_usdt": 250.0,
        "status": "open",
        "opened_at": opened_dt,
        "last_check_ms": base_ms,
    }

    kl = []
    for k in range(30):
        ts = base_ms - (30 - k) * 60_000
        kl.append([ts, 100.0, 100.5, 100.0, 100.2, 1000.0])
    impulse_ts = base_ms + 60_000
    kl.append([impulse_ts, 100.3, 105.2, 100.2, 105.0, 5000.0])

    db = DummyDB([trade])
    bybit = DummyBybit(kl)
    tg = DummyTG()
    cfg = merge_cfg({"use_trailing": True, "trail_atr_mult": 1.5, "early_time_exit_hours": 0})

    orig_time = tracker.time.time
    tracker.time.time = lambda: (impulse_ts + 65_000) / 1000.0
    try:
        tracker.update_trades(db, bybit, tg, cfg, {"TESTUSDT": 105.0})
    finally:
        tracker.time.time = orig_time

    assert trade["status"] == "open", "Импульсная свеча в сторону позиции не должна выбивать собственный трейлинг!"
    assert len(db.closed_updates) == 0
    assert len(db.state_updates) == 1
    updated_sl = db.state_updates[0][1][0]
    assert updated_sl > 103.0


def test_fast_vs_exact_backtest_equivalence():
    """Проверяет 100% совпадение ускоренного (PreindexedDataset) и эталонного (strategy.analyze) бэктестов."""
    ds = generate_calibrated_dataset(days=18, n_symbols=12, seed=77)
    pre = PreindexedDataset(ds)

    for cfg_override in [BEST_VAR4_PARAMS, PRESETS["v1_initial"], DEFAULTS]:
        r_fast = run_backtest(pre, cfg_override, exact=False, include_details=True)
        r_exact = run_backtest(pre, cfg_override, exact=True, include_details=True)
        assert r_fast["summary"] == r_exact["summary"]
        assert r_fast["trades"] == r_exact["trades"]


def test_no_lookahead_leakage():
    """Изменение будущих свечей после шага T не должно менять ни один сигнал, открытый и закрытый до T."""
    from datetime import datetime, timezone

    ds1 = generate_calibrated_dataset(days=20, n_symbols=10, seed=123)
    ds2 = copy.deepcopy(ds1)

    cutoff_bar = 1000
    cutoff_ts = ds1["symbols"][0]["klines"][cutoff_bar][0]
    cutoff_iso = datetime.fromtimestamp(cutoff_ts / 1000.0, tz=timezone.utc).isoformat()

    for sym_d in ds2["symbols"]:
        for i in range(cutoff_bar + 1, len(sym_d["klines"])):
            sym_d["klines"][i][1] *= 3.0
            sym_d["klines"][i][2] *= 3.5
            sym_d["klines"][i][3] *= 2.5
            sym_d["klines"][i][4] *= 3.0
            sym_d["funding"][i] = -0.5

    r1 = run_backtest(ds1, BEST_VAR4_PARAMS, include_details=True)
    r2 = run_backtest(ds2, BEST_VAR4_PARAMS, include_details=True)

    pre_cutoff_entries_1 = [
        (t["symbol"], t["side"], t["entry"], t["opened_at"])
        for t in r1["trades"]
        if t["opened_at"] < cutoff_iso and (t["closed_at"] or "") < cutoff_iso
    ]
    pre_cutoff_entries_2 = [
        (t["symbol"], t["side"], t["entry"], t["opened_at"])
        for t in r2["trades"]
        if t["opened_at"] < cutoff_iso and (t["closed_at"] or "") < cutoff_iso
    ]
    assert cutoff_ts > 0
    assert pre_cutoff_entries_1 == pre_cutoff_entries_2


def test_walk_forward_splits_purged_and_disjoint():
    """Проверяет отсутствие пересечений между Search Train, Purged Walk-Forward OOS фолдами и Holdout."""
    sp = _build_strict_three_way_splits(5760, wf_folds=4, holdout_ratio=0.20)

    # Search Train завершает симуляцию строго до старта первого WF OOS фолда
    assert sp["search_entry_end"] < sp["search_sim_end"] <= sp["wf_start"]
    assert sp["search_sim_end"] - sp["search_entry_end"] >= sp["embargo_bars"]

    # Все WF OOS фолды идут строго последовательно без перекрытия входов и заканчиваются до Holdout
    prev_end = sp["wf_start"]
    for fd in sp["folds"]:
        assert fd["train_entry_end"] + sp["embargo_bars"] <= fd["oos_start"]
        assert fd["train_sim_end"] <= fd["oos_start"]
        assert fd["oos_start"] >= prev_end
        assert fd["oos_entry_end"] > fd["oos_start"]
        assert fd["oos_sim_end"] <= sp["holdout_start"]
        prev_end = fd["oos_entry_end"]

    assert sp["dev_entry_end"] + sp["embargo_bars"] <= sp["holdout_start"]


def test_holdout_strictly_isolated_from_parameter_selection():
    """
    Математическое доказательство отсутствия утечки данных (Zero Holdout Leakage):
    Радикальное искажение последних 20% истории (Holdout) НЕ ДОЛЖНО ни на бит менять выбранные
    оптимизатором параметры `optimal['params']`, т.к. ни поиск, ни финальное ранжирование
    не имеют доступа к Holdout и не ранжируют кандидатов по `full`!
    """
    ds_clean = generate_calibrated_dataset(days=28, n_symbols=12, seed=55)
    pre_clean = PreindexedDataset(ds_clean)
    sp = _build_strict_three_way_splits(len(pre_clean.timeline), wf_folds=3, holdout_ratio=0.20)
    holdout_ts = pre_clean.timeline[sp["holdout_start"]]

    ds_corrupted = copy.deepcopy(ds_clean)
    for sym_d in ds_corrupted["symbols"]:
        for i, kl in enumerate(sym_d["klines"]):
            if kl[0] >= holdout_ts:
                kl[1] *= 0.25
                kl[2] *= 0.35
                kl[3] *= 0.15
                kl[4] *= 0.20
                sym_d["funding"][i] = 0.42
                sym_d["oi"][i] *= 2.5

    tuner_a = AutoTuner(ds_clean, min_trades=16, wf_folds=3, seed=42, log=lambda *_: None)
    tuner_b = AutoTuner(ds_corrupted, min_trades=16, wf_folds=3, seed=42, log=lambda *_: None)

    rep_a = tuner_a.optimize(trials=50)
    rep_b = tuner_b.optimize(trials=50)

    assert rep_a["optimal"]["params"] == rep_b["optimal"]["params"], (
        "Выбор параметров изменился при мутации Holdout — обнаружена утечка данных!"
    )
    assert rep_a["optimal"]["wf_oos"] == rep_b["optimal"]["wf_oos"]
    # При этом сам Holdout-результат обязан честно отразить искажение на последних 20%
    assert rep_a["optimal"]["holdout"] != rep_b["optimal"]["holdout"]


def test_slippage_reduces_net_pnl_realistically():
    """Увеличение рыночного проскальзывания должно монотонно снижать средний и суммарный PnL."""
    ds = generate_calibrated_dataset(days=20, n_symbols=12, seed=42)
    pre = PreindexedDataset(ds)

    r_zero = run_backtest(pre, {**BEST_VAR4_PARAMS, "slippage_pct": 0.0}, include_details=False)["summary"]
    r_mid = run_backtest(pre, {**BEST_VAR4_PARAMS, "slippage_pct": 0.08}, include_details=False)["summary"]
    r_high = run_backtest(pre, {**BEST_VAR4_PARAMS, "slippage_pct": 0.25}, include_details=False)["summary"]

    assert r_zero["trades"] > 10
    assert r_zero["avg_pnl_usdt"] > r_mid["avg_pnl_usdt"] > r_high["avg_pnl_usdt"]
    assert r_zero["total_pnl_usdt"] > r_mid["total_pnl_usdt"] > r_high["total_pnl_usdt"]


def test_universe_filtering_excludes_blacklist_and_illiquid():
    """BTCUSDT (в чёрном списке) и LOWLIQUSDT (оборот < $300k) никогда не должны попадать в сделки."""
    ds = generate_calibrated_dataset(days=20, n_symbols=10, seed=42)
    res = run_backtest(ds, BEST_VAR4_PARAMS, include_details=True)
    traded_symbols = {t["symbol"] for t in res["trades"]}
    assert "BTCUSDT" not in traded_symbols
    assert "LOWLIQUSDT" not in traded_symbols


def test_sanitize_params_invariants():
    """Проверяет соблюдение всех ограничений безопасности и точную посадку BEST_VAR4_PARAMS на сетку."""
    assert sanitize_params(BEST_VAR4_PARAMS) == BEST_VAR4_PARAMS

    dirty = {
        "allow_long": False,
        "allow_short": False,
        "sl_atr_buffer": 0.1,      # опасно узкий буфер -> должен подняться >= 0.5
        "min_sl_pct": 1.2,         # опасно узкий стоп -> должен подняться >= 2.4%
        "max_sl_pct": 4.0,
        "tp1_r": 2.2,
        "tp2_r": 1.6,
        "tp3_r": 2.0,
        "tp1_share": 60,
        "tp2_share": 45,
        "early_time_exit_hours": 3,
        "early_time_min_r": 0.9,
    }
    clean = sanitize_params(dirty)
    assert clean["allow_long"] or clean["allow_short"]
    assert clean["sl_atr_buffer"] >= 0.5
    assert clean["min_sl_pct"] >= 2.4
    assert clean["max_sl_pct"] > clean["min_sl_pct"]
    assert clean["tp1_r"] < clean["tp2_r"] < clean["tp3_r"]
    assert clean["tp1_share"] + clean["tp2_share"] <= 85
    assert clean["early_time_exit_hours"] >= 4
    assert clean["early_time_min_r"] <= 0.4

    disabled_tc = sanitize_params({"early_time_exit_hours": 0, "early_time_min_r": 0.4})
    assert disabled_tc["early_time_exit_hours"] == 0
    assert disabled_tc["early_time_min_r"] == 0.0


def test_autotuner_walk_forward_out_of_sample():
    """Walk-Forward автонастройка должна находить параметры с положительным WF OOS и без переобучения."""
    ds = generate_calibrated_dataset(days=36, n_symbols=16, seed=42)
    tuner = AutoTuner(ds, metric="avg_pnl_usdt", min_trades=20, wf_folds=3, seed=42, log=lambda *_: None)
    report = tuner.optimize(trials=70)

    opt_wf = report["optimal"]["wf_oos"]
    var4_wf = report["presets"]["best_var4"]["wf_oos"]

    assert opt_wf["trades"] >= tuner.min_oos_trades
    assert opt_wf["avg_pnl_usdt"] >= var4_wf["avg_pnl_usdt"]
    assert report["optimal"]["changed_params_count"] <= 12
    assert len(report["optimal"]["walk_forward_folds"]) == 3


def test_python_and_ts_defaults_in_sync():
    """Проверяет синхронность DEFAULTS между bot/config.py и src/lib/settings-def.ts."""
    ts_path = os.path.join(os.path.dirname(BOT_DIR), "src", "lib", "settings-def.ts")
    ts_text = open(ts_path, encoding="utf-8").read()
    m = re.search(r"export const DEFAULTS = \{([^}]+)\};", ts_text, re.S)
    assert m is not None
    block = m.group(1)
    for k, py_val in DEFAULTS.items():
        if isinstance(py_val, str):
            continue
        pat = rf"\b{re.escape(k)}\s*:\s*([^\s,]+)"
        km = re.search(pat, block)
        assert km is not None, f"Missing {k} in settings-def.ts"
        raw = km.group(1)
        if isinstance(py_val, bool):
            assert (raw == "true") == py_val, f"Mismatch for {k}: {raw} vs {py_val}"
        else:
            assert abs(float(raw) - float(py_val)) < 1e-9, f"Mismatch for {k}: {raw} vs {py_val}"


def test_market_regime_classifier_and_breakdown():
    """Проверяет классификацию рыночных режимов без заглядывания вперёд и разбивку сделок бэктеста."""
    assert classify_screener_rows([], DEFAULTS) is None

    # 1. Холодный рынок (< 8% перегруженных монет)
    cold_rows = [
        {"symbol": f"C{i}USDT", "change24h": 0.8, "funding": 0.005, "oiChange4h": 1.0, "change4h": 0.5, "oiChange1h": 0.1, "deep": True}
        for i in range(20)
    ]
    cold_snap = classify_screener_rows(cold_rows, DEFAULTS)
    assert cold_snap["overall_code"] == "cold"
    assert cold_snap["crowding"]["code"] == "cold"

    # 2. Фаза сквизов и высокой турбулентности
    squeeze_rows = [
        {
            "symbol": f"S{i}USDT",
            "change24h": 14.0 if i % 2 == 0 else -9.5,
            "funding": 0.18 if i < 6 else 0.01,
            "oiChange4h": 18.0 if i < 6 else 2.0,
            "change4h": 8.5 if i < 6 else 1.5,
            "oiChange1h": 2.5,
            "deep": True,
        }
        for i in range(20)
    ]
    sq_snap = classify_screener_rows(squeeze_rows, DEFAULTS)
    assert sq_snap["overall_code"] == "squeeze_hazard"
    assert sq_snap["volatility"]["code"] == "high"

    # 3. Разбивка реального бэктеста по режимам сходится по числу сделок 1-в-1
    ds = generate_calibrated_dataset(days=24, n_symbols=14, seed=101)
    pre = PreindexedDataset(ds)
    cfg = merge_cfg(DEFAULTS)
    res = run_backtest(pre, cfg, include_details=True)
    by_reg = summarize_trades_by_regime(pre, res["trades"], cfg)
    total_counted = sum(v["trades"] for v in by_reg.values())
    assert total_counted == len(res["trades"])
    assert classify_preindexed_bar(pre, pre.timeline[-1], cfg) is not None

