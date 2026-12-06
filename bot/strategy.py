"""
Стратегия «Пережатая толпа» (Crowded Leverage Squeeze) для микрокапов Bybit perpetual.

Идея: в низколиквидных монетах с высокой концентрацией токенов у маркет-мейкера нет
«классической» техники — есть только позиционирование толпы. Когда толпа перегружена
плечом в одну сторону (высокий funding, быстрый рост OI относительно оборота, перекос
long/short аккаунтов, цена растянута в сторону толпы), ММ выгодно двинуть цену против неё
и собрать ликвидации.

Скоринг (0..100):
  30  funding (нормирован на 8ч)
  25  рост Open Interest за 4ч
  15  перекос buy/sell аккаунтов
  15  концентрация: OI / оборот 24ч
  15  растяжение цены за 4ч в сторону толпы

Вход — только после триггера разворота на 15м:
  * закрытие свечи за экстремумом двух предыдущих свечей против толпы, либо
    свеча-отвержение с длинной тенью на экстремуме;
  * цена ещё не ушла от экстремума дальше N*ATR.

Стоп — за экстремумом + буфер ATR (min_sl_pct защищает от слишком узкого стопа).
Цели — кратные риску (R). После TP1: ATR-трейлинг (см. tracker), не жёсткий BE.
Time-cut: если за early_time_exit_hours нет прогресса early_time_min_r — режем остаток.

Для LONG (толпа в шортах, funding < 0) логика зеркальна через invert().
"""
from config import csv_set


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def funding_8h_pct(t):
    fr = float(t.get("fundingRate") or 0) * 100
    interval = float(t.get("fundingIntervalHour") or 8) or 8
    return fr * 8.0 / interval


def passes_universe(t, cfg):
    sym = t.get("symbol", "")
    if not sym.endswith("USDT") or "-" in sym:
        return False
    wl, bl = csv_set(cfg["whitelist"]), csv_set(cfg["blacklist"])
    if wl and sym not in wl:
        return False
    if sym in bl:
        return False
    turnover = float(t.get("turnover24h") or 0)
    oi_val = float(t.get("openInterestValue") or 0)
    return cfg["min_turnover_usd"] <= turnover <= cfg["max_turnover_usd"] and oi_val >= cfg["min_oi_usd"]


def ticker_view(t, cfg):
    price = float(t["lastPrice"])
    turnover = float(t.get("turnover24h") or 0)
    oi_val = float(t.get("openInterestValue") or 0)
    fr = funding_8h_pct(t)
    row = {
        "symbol": t["symbol"], "price": price,
        "change24h": float(t.get("price24hPcnt") or 0) * 100,
        "turnover24h": turnover, "oiValue": oi_val,
        "oiTurnover": oi_val / turnover if turnover else 0.0,
        "funding": fr,
    }
    pre = (clamp(abs(fr) / cfg["funding_strong_pct"]) * 40
           + clamp(row["oiTurnover"] / cfg["oi_turnover_strong"]) * 30
           + clamp(abs(row["change24h"]) / 20.0) * 30)
    row["pre"] = pre if abs(fr) >= cfg["funding_min_pct"] * 0.6 else pre * 0.3
    return row


def atr(candles, n=14):
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i][2], candles[i][3], candles[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        return 0.0
    trs = trs[-n:]
    return sum(trs) / len(trs)


def invert(candles):
    return [[c[0], -c[1], -c[3], -c[2], -c[4], c[5]] for c in candles]


def short_trigger(closed, price, a, cfg):
    """Триггер шорта на (возможно инвертированных) закрытых свечах. Возвращает (ok, swing_hi, notes)."""
    if len(closed) < 20 or a <= 0:
        return False, None, ["мало данных"]
    recent = closed[-12:]
    swing_hi = max(c[2] for c in recent)
    last = closed[-1]
    prev_lows = min(closed[-3][3], closed[-2][3])
    broke = last[4] < last[1] and last[4] < prev_lows
    rng = last[2] - last[3]
    wick = (last[2] - max(last[1], last[4])) / rng if rng > 0 else 0
    rejected = wick >= 0.5 and last[2] >= swing_hi - 0.15 * a
    notes = []
    if broke:
        notes.append("закрытие ниже минимумов 2 предыдущих свечей")
    if rejected:
        notes.append("свеча-отвержение на экстремуме")
    if not (broke or rejected):
        return False, swing_hi, ["ждём подтверждения разворота"]
    if (swing_hi - price) / a > cfg["max_drop_atr"]:
        return False, swing_hi, ["поезд ушёл: цена далеко от экстремума"]
    return True, swing_hi, notes


def analyze(t_row, deep, cfg):
    """
    t_row — результат ticker_view; deep — dict с oi (новые первыми), buy, klines (хронолог.).
    Возвращает dict для screener и, при триггере, ключ 'signal'.
    """
    fr = t_row["funding"]
    out = dict(t_row)
    out.update(change4h=0.0, oiChange1h=0.0, oiChange4h=0.0, buyRatio=0.0, score=0.0,
               direction="NONE", state="none", note="", deep=False)
    if abs(fr) < cfg["funding_min_pct"]:
        out["note"] = "funding слабый — толпа не перегружена"
        return out

    s = 1 if fr > 0 else -1   # +1: толпа в лонгах -> ищем SHORT
    out["direction"] = "SHORT" if s > 0 else "LONG"
    if deep is None:
        out["note"] = "в очереди на глубокий анализ"
        out["score"] = round(t_row["pre"] * 0.6, 1)
        return out

    oi = deep.get("oi") or []
    oi1 = (oi[0] / oi[4] - 1) * 100 if len(oi) > 4 and oi[4] else 0.0
    oi4 = (oi[0] / oi[16] - 1) * 100 if len(oi) > 16 and oi[16] else (
        (oi[0] / oi[-1] - 1) * 100 if len(oi) > 2 and oi[-1] else 0.0)
    oi15 = (oi[0] / oi[1] - 1) * 100 if len(oi) > 1 and oi[1] else 0.0
    buy = deep.get("buy")
    kl = deep.get("klines") or []
    closed = kl[:-1] if len(kl) > 1 else []
    chg4 = 0.0
    if len(closed) > 17 and closed[-17][4]:
        chg4 = (closed[-1][4] / closed[-17][4] - 1) * 100

    f_sc = clamp(abs(fr) / cfg["funding_strong_pct"])
    oi_sc = clamp(oi4 / cfg["oi_strong_pct"])
    ls_sc = clamp(((buy - 0.5) * s) / cfg["ls_strong_skew"]) if buy else 0.0
    conc_sc = clamp(t_row["oiTurnover"] / cfg["oi_turnover_strong"])
    ext_sc = clamp(s * chg4 / (cfg["ext_min_pct"] * 2))
    score = 30 * f_sc + 25 * oi_sc + 15 * ls_sc + 15 * conc_sc + 15 * ext_sc
    if s * chg4 < cfg["ext_min_pct"] * 0.3:
        score *= 0.85

    reasons = [
        f"funding {fr:+.3f}%/8ч ({'лонги платят' if s > 0 else 'шорты платят'})",
        f"OI 4ч {oi4:+.1f}%",
        f"OI/оборот {t_row['oiTurnover']:.2f}",
        f"цена 4ч {chg4:+.1f}%",
    ]
    if buy:
        reasons.append(f"buy-аккаунтов {buy * 100:.0f}%")
    if oi15 < 0 and oi4 > cfg["oi_change_min_pct"]:
        score += 5
        reasons.append("OI начал падать (ликвидации стартуют)")
    score = min(100.0, score)

    out.update(change4h=chg4, oiChange1h=oi1, oiChange4h=oi4, buyRatio=buy or 0.0,
               score=round(score, 1), deep=True)

    if score < cfg["watch_score"]:
        out["note"] = "толпа не перегружена достаточно"
        return out
    if score < cfg["min_score"]:
        out["state"] = "watch"
        out["note"] = "наблюдение: набирается перекос"
        return out

    # Опционально: ждать начала падения OI (best_var4 по умолчанию False)
    if cfg.get("require_oi_drop") and oi4 > cfg["oi_change_min_pct"] and oi15 >= 0:
        out["state"] = "ready"
        out["note"] = "перекос есть — ждём начала падения OI"
        return out

    # --- триггер входа ---
    price = t_row["price"]
    cs = closed if s > 0 else invert(closed)
    p = price if s > 0 else -price
    a = atr(cs)
    ok, swing, notes = short_trigger(cs, p, a, cfg)
    if not ok:
        out["state"] = "ready"
        out["note"] = "перекос есть — " + notes[0]
        return out

    entry = p
    sl = swing + cfg["sl_atr_buffer"] * a
    risk = sl - entry
    min_risk = abs(entry) * cfg["min_sl_pct"] / 100
    if risk < min_risk:
        sl, risk = entry + min_risk, min_risk
    if risk / abs(entry) * 100 > cfg["max_sl_pct"]:
        out["state"] = "ready"
        out["note"] = "стоп слишком широкий — пропуск"
        return out
    tps = [entry - risk * cfg[k] for k in ("tp1_r", "tp2_r", "tp3_r")]
    sgn = 1 if s > 0 else -1
    levels = [x * sgn for x in (entry, sl, *tps)]
    out["state"] = "signal"
    out["note"] = "; ".join(notes)
    out["signal"] = {
        "symbol": t_row["symbol"], "side": out["direction"], "entry": levels[0], "sl": levels[1],
        "tp1": levels[2], "tp2": levels[3], "tp3": levels[4], "score": out["score"],
        "reasons": "; ".join(reasons + notes), "funding": fr, "oiChange4h": oi4, "buyRatio": buy or 0.0,
    }
    return out


def position_size(entry, sl, cfg):
    """Размер позиции от риска на сделку. Возвращает (size_usdt, leverage, risk_usdt)."""
    risk_usdt = cfg["deposit_usd"] * cfg["risk_pct"] / 100
    dist = abs(entry - sl) / entry if entry else 0
    size = risk_usdt / dist if dist > 0 else 0
    max_size = cfg["deposit_usd"] * cfg["max_leverage"]
    if size > max_size:
        size = max_size
        risk_usdt = size * dist
    lev = max(1.0, size / cfg["deposit_usd"]) if cfg["deposit_usd"] else 1.0
    return round(size, 2), round(lev, 1), round(risk_usdt, 2)
