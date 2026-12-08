"""
Классификатор рыночных режимов микрокапов Bybit USDT-perp (без заглядывания в будущее)
и аналитика влияния рыночного режима на результаты бэктеста.

Использует строго наблюдаемый на текущем шаге кросс-секционный срез вселенной (`screener`):
  1. Волатильность и тени (`volatility_regime`): Сжатый флэт / Рабочая / Турбулентная (выносы стопов)
  2. Широта и направление 24ч (`breadth_regime`): Широкий слив / Нейтральная ротация / Широкий альт-памп
  3. Перегрев плеча и Funding (`crowding_regime`): Холодный рынок / Локальный перекос / Массовый перегрев
  4. Фаза Open Interest у лидеров (`oi_regime`): Накачка плеча / Смешанная / Активная разгрузка
  5. Сводный режим для стратегии «Пережатая толпа» (`overall_regime`):
       - 'favorable'       — Здоровая ротация (рабочий рынок, макс. матожидание)
       - 'cold'            — Холодный рынок (мало пережатого плеча, редкие точечные сделки)
       - 'choppy'          — Боковой распил (вялый импульс, повышенная доля TIME_CUT)
       - 'squeeze_hazard'  — Турбулентные сквизы (повышенный риск 2-й волны и срыва стопов)
"""
import math
import statistics
from datetime import datetime


OVERALL_REGIME_META = {
    "favorable": {
        "label": "Здоровая ротация (рабочий рынок)",
        "tone": "emerald",
        "advice": "Оптимальная среда стратегии: умеренная волатильность и направленная разгрузка локальных перегибов.",
    },
    "cold": {
        "label": "Холодный рынок (мало плеча)",
        "tone": "sky",
        "advice": "Пережатых монет мало — сигналов меньше обычного, но точечные перекосы отрабатывают качественно. Не снижайте порог score.",
    },
    "choppy": {
        "label": "Боковой распил (вялый импульс)",
        "tone": "amber",
        "advice": "Слабое растяжение цены и вялый приток OI — выше доля выходов по TIME_CUT. Входить только по чётким триггерам.",
    },
    "squeeze_hazard": {
        "label": "Параболические сквизы и турбулентность",
        "tone": "rose",
        "advice": "Высокий разброс движений и резкие прострелы — риск выноса стопов 2-й волной выше нормы. Не завышайте риск и проверяйте спред.",
    },
}


def classify_screener_rows(rows, cfg):
    """
    Принимает список строк скринера (или срез вселенной на баре t) и возвращает
    словарь текущих рыночных режимов и числовых индикаторов.
    """
    if not rows:
        return None

    n = len(rows)
    funding_min = float(cfg.get("funding_min_pct", 0.04) or 0.04)

    c24 = [float(r.get("change24h", 0.0) or 0.0) for r in rows]
    abs_c24 = sorted(abs(x) for x in c24)
    med_c24 = statistics.median(c24)
    disp_c24 = statistics.median(abs_c24)
    p80_c24 = abs_c24[min(n - 1, int(0.80 * n))]

    up_count = sum(1 for x in c24 if x > 2.0)
    down_count = sum(1 for x in c24 if x < -2.0)
    up_share = (up_count / n) * 100.0
    down_share = (down_count / n) * 100.0

    overloaded = [r for r in rows if abs(float(r.get("funding", 0.0) or 0.0)) >= funding_min]
    ov_share = (len(overloaded) / n) * 100.0
    short_candidates = sum(1 for r in overloaded if float(r.get("funding", 0.0) or 0.0) > 0)
    long_candidates = sum(1 for r in overloaded if float(r.get("funding", 0.0) or 0.0) < 0)

    # Глубоко проанализированные монеты (deep=True либо перегруженные монеты с рассчитанным oiChange4h/change4h)
    deep_rows = [
        r for r in overloaded
        if r.get("deep", True) and (r.get("oiChange4h", 0.0) != 0.0 or r.get("change4h", 0.0) != 0.0)
    ]
    if not deep_rows:
        deep_rows = sorted(overloaded, key=lambda r: abs(float(r.get("funding", 0.0) or 0.0)), reverse=True)[:25]

    med_oi4 = statistics.median([float(r.get("oiChange4h", 0.0) or 0.0) for r in deep_rows]) if deep_rows else 0.0
    med_abs_chg4 = (
        statistics.median([abs(float(r.get("change4h", 0.0) or 0.0)) for r in deep_rows]) if deep_rows else 0.0
    )
    oi_drop_share = (
        sum(1 for r in deep_rows if float(r.get("oiChange1h", 0.0) or 0.0) < 0.0) / len(deep_rows) * 100.0
        if deep_rows
        else 0.0
    )
    ready_count = sum(1 for r in rows if r.get("state") in ("ready", "signal"))
    signal_count = sum(1 for r in rows if r.get("state") == "signal")

    # 1. Режим волатильности
    if disp_c24 >= 6.5 or p80_c24 >= 13.5 or med_abs_chg4 >= 5.5:
        vol_code = "high"
        vol_label = "Турбулентная (сквизы / тени)"
    elif disp_c24 < 4.8 and med_abs_chg4 < 3.6:
        vol_code = "low"
        vol_label = "Сжатый флэт"
    else:
        vol_code = "normal"
        vol_label = "Рабочая волатильность"

    # 2. Широта и импульс 24ч
    if med_c24 >= 2.5 or up_share >= 58.0:
        breadth_code = "bull_pump"
        breadth_label = "Широкий альт-памп"
    elif med_c24 <= -2.5 or down_share >= 58.0:
        breadth_code = "bear_flush"
        breadth_label = "Широкий слив (риск-офф)"
    else:
        breadth_code = "rotation"
        breadth_label = "Нейтральная ротация"

    # 3. Перегрев плеча (Funding)
    if ov_share < 8.0:
        crowd_code = "cold"
        crowd_label = "Холодный (плеча мало)"
    elif ov_share >= 20.0 or (ov_share >= 14.0 and med_oi4 >= 14.0):
        crowd_code = "overheated"
        crowd_label = "Массовый перегрев"
    else:
        crowd_code = "localized"
        crowd_label = "Точечный перекос"

    # 4. Фаза Open Interest у лидеров
    if not deep_rows or ov_share < 5.0:
        oi_code = "idle"
        oi_label = "Спокойный OI"
    elif oi_drop_share >= 45.0:
        oi_code = "unwinding"
        oi_label = "Разгрузка OI (каскады)"
    elif med_oi4 >= 10.0:
        oi_code = "building"
        oi_label = "Накачка плеча"
    else:
        oi_code = "mixed"
        oi_label = "Вялый / смешанный OI"

    # 5. Сводный режим благоприятности для стратегии
    if ov_share < 8.0:
        overall_code = "cold"
    elif disp_c24 >= 6.5 and med_abs_chg4 >= 5.2:
        overall_code = "squeeze_hazard"
    elif med_oi4 < 8.5 and med_abs_chg4 < 3.8:
        overall_code = "choppy"
    else:
        overall_code = "favorable"

    meta = OVERALL_REGIME_META[overall_code]
    return {
        "overall_code": overall_code,
        "overall_label": meta["label"],
        "overall_tone": meta["tone"],
        "advice": meta["advice"],
        "volatility": {"code": vol_code, "label": vol_label},
        "breadth": {"code": breadth_code, "label": breadth_label},
        "crowding": {"code": crowd_code, "label": crowd_label},
        "oi_phase": {"code": oi_code, "label": oi_label},
        "metrics": {
            "universe_count": n,
            "overloaded_count": len(overloaded),
            "overloaded_share_pct": round(ov_share, 1),
            "short_candidates": short_candidates,
            "long_candidates": long_candidates,
            "ready_count": ready_count,
            "signal_count": signal_count,
            "median_change_24h_pct": round(med_c24, 2),
            "dispersion_24h_pct": round(disp_c24, 2),
            "p80_abs_change_24h_pct": round(p80_c24, 2),
            "up_share_pct": round(up_share, 1),
            "down_share_pct": round(down_share, 1),
            "median_oi_change_4h_pct": round(med_oi4, 1),
            "median_abs_change_4h_pct": round(med_abs_chg4, 2),
            "oi_unwinding_share_pct": round(oi_drop_share, 1),
        },
    }


def classify_preindexed_bar(pre, bar_ts, cfg):
    """Извлекает кросс-секционный срез на момент `bar_ts` из `PreindexedDataset` без заглядывания вперёд."""
    from config import csv_set

    wl, bl = csv_set(cfg.get("whitelist", "")), csv_set(cfg.get("blacklist", ""))
    min_turn = float(cfg["min_turnover_usd"])
    max_turn = float(cfg["max_turnover_usd"])
    min_oi = float(cfg["min_oi_usd"])

    rows = []
    for s in pre.symbols:
        sym = s["symbol"]
        if wl and sym not in wl:
            continue
        if sym in bl:
            continue
        i = s["ts_to_idx"].get(bar_ts)
        if i is None:
            continue
        t24 = s["turnover24h"][i]
        oiv = s["oi_value"][i]
        if not (min_turn <= t24 <= max_turn and oiv >= min_oi):
            continue
        rows.append({
            "symbol": sym,
            "change24h": s["change24h"][i],
            "funding": s["funding"][i],
            "turnover24h": t24,
            "oiValue": oiv,
            "oiTurnover": s["oi_turnover"][i],
            "change4h": s["chg4"][i],
            "oiChange1h": s["oi1"][i],
            "oiChange4h": s["oi4"][i],
            "deep": True,
        })
    return classify_screener_rows(rows, cfg)


def summarize_trades_by_regime(pre, trades_list, cfg, bar_ms=15 * 60 * 1000):
    """Группирует сделки бэктеста по рыночному режиму на момент входа (`opened_at`)."""
    buckets = {k: [] for k in OVERALL_REGIME_META}
    cache = {}
    for tr in trades_list:
        opened_ms = int(datetime.fromisoformat(tr["opened_at"]).timestamp() * 1000)
        bar_ts = opened_ms - bar_ms
        if bar_ts not in cache:
            cache[bar_ts] = classify_preindexed_bar(pre, bar_ts, cfg)
        snap = cache[bar_ts]
        if not snap:
            continue
        buckets[snap["overall_code"]].append(tr)

    out = {}
    for code, meta in OVERALL_REGIME_META.items():
        trs = buckets[code]
        n = len(trs)
        if n == 0:
            out[code] = {
                "label": meta["label"],
                "trades": 0,
                "winrate": 0.0,
                "avg_pnl_usdt": 0.0,
                "total_pnl_usdt": 0.0,
                "profit_factor": 0.0,
                "sl_rate_pct": 0.0,
                "median_hold_hours": 0.0,
            }
            continue
        pnls = [float(t["pnl_usdt"]) for t in trs]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]
        gp = sum(wins)
        gl = abs(sum(losses))
        pf = (gp / gl) if gl > 1e-9 else (99.0 if gp > 0 else 0.0)
        sl_cnt = sum(1 for t in trs if t.get("close_reason") == "SL")
        med_h = statistics.median([float(t.get("hold_hours", 0.0)) for t in trs])
        sd = statistics.stdev(pnls) if n > 1 else abs(pnls[0])
        se = sd / math.sqrt(n)
        out[code] = {
            "label": meta["label"],
            "trades": n,
            "winrate": round(len(wins) / n * 100.0, 2),
            "avg_pnl_usdt": round(sum(pnls) / n, 4),
            "stderr_pnl_usdt": round(se, 4),
            "total_pnl_usdt": round(sum(pnls), 2),
            "profit_factor": round(min(pf, 99.0), 3),
            "sl_rate_pct": round(sl_cnt / n * 100.0, 1),
            "median_hold_hours": round(med_h, 2),
        }
    return out
