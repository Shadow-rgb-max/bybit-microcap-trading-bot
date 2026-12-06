"""Автотесты движка бэктеста, трекера сопровождения и модуля автонастройки параметров."""
import copy
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.dirname(HERE)
if BOT_DIR not in sys.path:
    sys.path.insert(0, BOT_DIR)

from autotune import BEST_VAR4_PARAMS, PRESETS, AutoTuner, sanitize_params
from backtest import PreindexedDataset, merge_cfg, run_backtest
from config import DEFAULTS
from market_data import generate_calibrated_dataset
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
        "sl": 96.0,
        "tp1": 102.0,
        "tp2": 108.0,
        "tp3": 115.0,
        "tp_hit": 1,           # TP1 уже взят, стоп в БУ = 100.0
        "remaining": 0.55,
        "realized_pct": 0.9,
        "size_usdt": 250.0,
        "status": "open",
        "opened_at": opened_dt,
        "last_check_ms": base_ms,
    }
    trade["sl"] = 100.0

    # Строим 1m свечи с ATR ≈ 0.5; последняя закрытая свеча стартует от lo=100.2 (выше текущего sl=100.0!)
    # и мощно закрывается вверх на cl=105.0 -> новый трейл = 105.0 - 1.5*0.5 = 104.25 (> lo=100.2).
    # Раньше из-за пересчёта sl ДО проверки _hit_sl сделка ошибочно закрывалась по TRAIL на растущей свече!
    kl = []
    for k in range(30):
        ts = base_ms - (30 - k) * 60_000
        kl.append([ts, 100.0, 100.5, 100.0, 100.2, 1000.0])
    # Новая закрытая свеча импульса вверх:
    impulse_ts = base_ms + 60_000
    kl.append([impulse_ts, 100.3, 105.2, 100.2, 105.0, 5000.0])

    db = DummyDB([trade])
    bybit = DummyBybit(kl)
    tg = DummyTG()
    cfg = merge_cfg({"use_trailing": True, "trail_atr_mult": 1.5, "early_time_exit_hours": 0})

    # Мокаем текущее время чуть позже закрытия импульсной свечи
    orig_time = tracker.time.time
    tracker.time.time = lambda: (impulse_ts + 65_000) / 1000.0
    try:
        tracker.update_trades(db, bybit, tg, cfg, {"TESTUSDT": 105.0})
    finally:
        tracker.time.time = orig_time

    assert trade["status"] == "open", "Импульсная свеча в сторону позиции не должна выбивать собственный трейлинг!"
    assert len(db.closed_updates) == 0
    # При этом стоп должен подтянуться вверх от закрытия свечи для защиты на следующих барах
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
    """Изменение будущих свечей после шага T не должно менять ни один сигнал, открытый до шага T."""
    ds1 = generate_calibrated_dataset(days=16, n_symbols=10, seed=123)
    ds2 = copy.deepcopy(ds1)

    cutoff_bar = 900  # середина истории
    cutoff_ts = ds1["symbols"][0]["klines"][cutoff_bar][0]

    # Радикально искажаем будущее после cutoff_bar во втором датасете
    for sym_d in ds2["symbols"]:
        for i in range(cutoff_bar + 1, len(sym_d["klines"])):
            sym_d["klines"][i][1] *= 3.0
            sym_d["klines"][i][2] *= 3.5
            sym_d["klines"][i][3] *= 2.5
            sym_d["klines"][i][4] *= 3.0
            sym_d["funding"][i] = -0.5

    r1 = run_backtest(ds1, BEST_VAR4_PARAMS, include_details=True)
    r2 = run_backtest(ds2, BEST_VAR4_PARAMS, include_details=True)

    # Все сделки, открытые строго до cutoff_ts (и при отсутствии блокировки max_open из-за изменённых закрытий после cutoff),
    # вплоть до первого пересечения с cutoff_ts обязаны иметь идентичные точки входа!
    pre_cutoff_entries_1 = [
        (t["symbol"], t["side"], t["entry"], t["opened_at"])
        for t in r1["trades"]
        if t["opened_at"] < "2026-11-28T00:00:00+00:00" and (t["closed_at"] or "") < "2026-11-28T00:00:00+00:00"
    ]
    pre_cutoff_entries_2 = [
        (t["symbol"], t["side"], t["entry"], t["opened_at"])
        for t in r2["trades"]
        if t["opened_at"] < "2026-11-28T00:00:00+00:00" and (t["closed_at"] or "") < "2026-11-28T00:00:00+00:00"
    ]
    assert cutoff_ts > 0
    assert pre_cutoff_entries_1 == pre_cutoff_entries_2


def test_universe_filtering_excludes_blacklist_and_illiquid():
    """BTCUSDT (в чёрном списке) и LOWLIQUSDT (оборот < $300k) никогда не должны попадать в сделки."""
    ds = generate_calibrated_dataset(days=20, n_symbols=10, seed=42)
    res = run_backtest(ds, BEST_VAR4_PARAMS, include_details=True)
    traded_symbols = {t["symbol"] for t in res["trades"]}
    assert "BTCUSDT" not in traded_symbols
    assert "LOWLIQUSDT" not in traded_symbols


def test_sanitize_params_invariants():
    """Проверяет соблюдение всех ограничений параметров при любых входных данных."""
    dirty = {
        "allow_long": False,
        "allow_short": False,
        "min_sl_pct": 5.0,
        "max_sl_pct": 4.0,
        "tp1_r": 2.2,
        "tp2_r": 1.6,
        "tp3_r": 2.0,
        "tp1_share": 60,
        "tp2_share": 45,
        "early_time_exit_hours": 0,
        "early_time_min_r": 0.7,
    }
    clean = sanitize_params(dirty)
    assert clean["allow_long"] or clean["allow_short"]
    assert clean["max_sl_pct"] > clean["min_sl_pct"]
    assert clean["tp1_r"] < clean["tp2_r"] < clean["tp3_r"]
    assert clean["tp1_share"] + clean["tp2_share"] <= 90
    assert clean["early_time_min_r"] == 0.0


def test_autotuner_improves_average_pnl():
    """Модуль автонастройки должен находить параметры со средним PnL не ниже базовой конфигурации."""
    ds = generate_calibrated_dataset(days=25, n_symbols=14, seed=42)
    tuner = AutoTuner(ds, metric="avg_pnl_usdt", min_trades=15, seed=42, log=lambda *_: None)
    report = tuner.optimize(trials=60)

    opt_avg = report["optimal"]["full"]["avg_pnl_usdt"]
    var4_avg = report["presets"]["best_var4"]["full"]["avg_pnl_usdt"]
    v1_avg = report["presets"]["v1_initial"]["full"]["avg_pnl_usdt"]

    assert report["optimal"]["full"]["trades"] >= 15
    assert opt_avg >= var4_avg
    assert opt_avg >= v1_avg
    assert len(report["sensitivity"]) > 0


def test_python_and_ts_defaults_in_sync():
    """Проверяет синхронность DEFAULTS между bot/config.py и src/lib/settings-def.ts."""
    ts_path = os.path.join( os.path.dirname(BOT_DIR), "src", "lib", "settings-def.ts")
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
