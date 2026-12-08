"""
Честный консервативный движок бэктестирования стратегии «Пережатая толпа» (Bybit USDT perpetual).

Ключевые принципы реалистичности (защита от «бумажного грааля»):
  * учёт реального рыночного проскальзывания и спреда тонких стаканов микрокапов (`slippage_pct`
    с масштабированием от суточного оборота монеты + повышенное проскальзывание на стоп-лоссах),
    помимо биржевой комиссии `fee_pct`;
  * консервативный порядок исполнения внутри 15m свечи: стоп проверяется строго ДО тейков,
    лимитные TP требуют проторговки уровня с микро-буфером, а резкий разворот свечи обратно
    за точку входа после касания TP1 закрывает остаток по безубытку;
  * реалистичная оценка минутного ATR для трейлинга (`~0.44x` от 15m ATR с поправкой на волатильность
    бара, а не гауссовское `1/sqrt(15)=0.26x`), согласованная с живым `tracker._atr_from_1m`;
  * поддержка Purged / Embargoed окон (`entry_end_step` отдельно от `end_step`), чтобы сделки
    обучающего окна завершались естественным путём без пересечения с Out-of-Sample фолдом;
  * расчёт статистической достоверности среднего PnL (`stderr`, `t_stat`, нижняя доверительная
    граница `lcb_avg_pnl_usdt` и усечённое среднее `trimmed_avg_pnl_usdt` без выбросов).
"""
import math
import statistics
from datetime import datetime, timezone

from config import DEFAULTS, csv_set
from market_data import BAR_MS
from strategy import analyze, clamp, passes_universe, position_size, ticker_view
from tracker import _hit_sl, _hit_tp, pct_move

WARMUP_BARS = 100  # минимум 25 часов истории до первого сигнала (24ч окно + ATR14 + 4ч OI)
DEFAULT_SLIPPAGE_PCT = 0.08  # 8 б.п. проскальзывания/спреда на рыночную ногу по умолчанию


def merge_cfg(overrides=None):
    cfg = dict(DEFAULTS)
    if "slippage_pct" not in cfg:
        cfg["slippage_pct"] = DEFAULT_SLIPPAGE_PCT
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                cfg[k] = v
    return cfg


def _liquidity_slip_mult(turnover_24h):
    """В тонких микрокапах (< $2.5M оборота) спред и проскальзывание выше, чем в ликвидных."""
    t = max(float(turnover_24h or 1_000_000.0), 250_000.0)
    return clamp((2_500_000.0 / t) ** 0.22, 0.80, 1.60)


def _trimmed_mean(vals, trim_frac=0.10):
    n = len(vals)
    if n == 0:
        return 0.0
    if n < 5:
        return sum(vals) / n
    s = sorted(vals)
    k = max(1, int(n * trim_frac))
    # Симметричная винзоризация/усечение верхнего и нижнего хвоста, чтобы 1 шальной трейд не раздувал среднее
    if 2 * k >= n:
        return statistics.median(s)
    core = s[k: n - k]
    return sum(core) / len(core)


def _step_open_trade(tr, bar, bar_end_ms, atr15, cfg):
    """
    Обновляет одну открытую сделку на закрытии очередного 15m бара `bar = [ts, o, h, l, c, vol]`.
    Возвращает True, если сделка закрылась на этом баре.
    """
    _, _, hi, lo, cl, _ = bar
    side = tr["side"]
    entry = tr["entry"]
    sl = tr["sl"]
    tp_hit = tr["tp_hit"]
    rem = tr["remaining"]
    real = tr["realized_pct"]
    shares = tr["shares"]
    slip_leg = tr["slip_leg_pct"]

    use_trail = bool(cfg.get("use_trailing", True))
    trail_mult = float(cfg.get("trail_atr_mult", 1.8))

    # Реалистичный масштаб 1m ATR микрокапов (спред + внутриминутные тени дают ~0.44x от 15m ATR)
    bar_tr = max(0.0, hi - lo)
    rel_vol = clamp((bar_tr / atr15) if atr15 > 0 else 1.0, 0.75, 1.45)
    atr_1m_equiv = (atr15 * 0.44 * (0.85 + 0.15 * rel_vol)) if atr15 > 0 else 0.0

    closed_at = None

    # 1) Проверка стопа (строго ДО тейков внутри свечи + рыночное проскальзывание стоп-ордера)
    if _hit_sl(side, sl, hi, lo):
        if tp_hit == 0:
            reason = "SL"
            stop_slip = slip_leg * 1.25  # на импульсном срыве первичного стопа проскальзывание выше
        elif abs(sl - entry) < abs(entry) * 1e-8:
            reason = "BE"
            stop_slip = slip_leg * 0.90
        else:
            reason = "TRAIL" if use_trail else "SL после TP"
            stop_slip = slip_leg * 1.00
        real += rem * (pct_move(side, entry, sl) - stop_slip)
        closed_at = (sl, reason)
        rem = 0.0

    # 2) Проверка частичных тейков TP1 -> TP2 -> TP3
    if not closed_at:
        tp_hit_before_bar = tp_hit
        # Для лимитного TP требуем минимального прокола уровня (защита от оптимизма касания пип-в-пип)
        tp_buf_frac = (slip_leg * 0.25) / 100.0
        while tp_hit < 3:
            tp = tr["tps"][tp_hit]
            req_tp = tp * (1.0 - tp_buf_frac) if side == "SHORT" else tp * (1.0 + tp_buf_frac)
            if not _hit_tp(side, req_tp, hi, lo):
                break
            share = shares[tp_hit] if tp_hit < 2 else rem
            share = min(share, rem)
            real += share * pct_move(side, entry, tp)
            rem -= share
            tp_hit += 1
            if tp_hit == 1 and not use_trail:
                sl = entry
            elif tp_hit == 1 and use_trail:
                sl = max(sl, entry) if side == "LONG" else min(sl, entry)
            elif tp_hit == 2 and not use_trail:
                sl = tr["tps"][0]
            if tp_hit == 3 or rem <= 1e-6:
                closed_at = (tp, "TP3" if tp_hit == 3 else f"TP{tp_hit}")
                rem = 0.0
                break
            # Консервативное ограничение внутри 15m свечи: если свеча взяла TP1, но закрылась
            # резким возвратом за точку входа — остаток выбило по безубытку на этом же баре!
            if tp_hit_before_bar == 0 and tp_hit == 1 and pct_move(side, entry, cl) <= 0.0:
                real += rem * (pct_move(side, entry, sl) - slip_leg * 0.90)
                closed_at = (sl, "BE")
                rem = 0.0
                break

    # 3) Обновление ATR-трейлинга по закрытию свечи (действует со следующего бара)
    if not closed_at and use_trail and tp_hit >= 1 and rem > 1e-6 and atr_1m_equiv > 0 and cl:
        if side == "LONG":
            new_sl = cl - trail_mult * atr_1m_equiv
            if new_sl > sl:
                sl = new_sl
        else:
            new_sl = cl + trail_mult * atr_1m_equiv
            if new_sl < sl:
                sl = new_sl

    age_h = (bar_end_ms - tr["opened_ms"]) / 3_600_000.0

    # 4) Time-cut: нет минимального прогресса за early_time_exit_hours (рыночный выход со спредом)
    if not closed_at:
        early_h = float(cfg.get("early_time_exit_hours", 0) or 0)
        early_min_r = float(cfg.get("early_time_min_r", 0) or 0)
        if early_h > 0 and age_h >= early_h and rem > 0.4:
            risk_dist = tr["risk_dist"]
            cur_r = (pct_move(side, entry, cl) / 100.0) * abs(entry) / risk_dist if risk_dist > 0 else 0.0
            if cur_r < early_min_r:
                real += rem * (pct_move(side, entry, cl) - slip_leg)
                closed_at = (cl, "TIME_CUT")
                rem = 0.0

    # 5) Таймаут жизни сигнала (TTL, рыночный выход со спредом)
    if not closed_at and age_h >= float(cfg["signal_ttl_hours"]):
        real += rem * (pct_move(side, entry, cl) - slip_leg)
        closed_at = (cl, "TIMEOUT")
        rem = 0.0

    tr["sl"] = sl
    tr["tp_hit"] = tp_hit
    tr["remaining"] = rem
    tr["realized_pct"] = real

    if closed_at:
        exit_price, reason = closed_at
        _finalize_trade(tr, exit_price, reason, bar_end_ms, cfg)
        return True
    return False


def _finalize_trade(tr, exit_price, reason, closed_ms, cfg):
    net_pct = tr["realized_pct"] - float(cfg["fee_pct"])
    pnl_usdt = (net_pct / 100.0) * tr["size_usdt"]
    risk_usdt = tr["risk_usdt"]
    tr["status"] = "closed"
    tr["exit_price"] = exit_price
    tr["close_reason"] = reason
    tr["closed_ms"] = closed_ms
    tr["hold_hours"] = round((closed_ms - tr["opened_ms"]) / 3_600_000.0, 2)
    tr["pnl_pct"] = round(net_pct, 4)
    tr["pnl_usdt"] = round(pnl_usdt, 4)
    tr["r_mult"] = round(pnl_usdt / risk_usdt, 4) if risk_usdt > 0 else 0.0


class PreindexedDataset:
    """
    Предварительно индексирует свечные фичи (ATR14, экстремумы, разворотные паттерны, OI-дельты)
    по всем монетам на единой сетке 15m таймстемпов. Не зависит от настраиваемых параметров cfg!
    """

    def __init__(self, dataset):
        self.source = dataset.get("source", "unknown")
        self.days = dataset.get("days", 0)
        raw_symbols = [s for s in dataset.get("symbols", []) if len(s.get("klines", [])) > WARMUP_BARS + 5]
        self.symbols = []

        all_ts = set()
        for s in raw_symbols:
            sym = s["symbol"]
            if not sym.endswith("USDT") or "-" in sym:
                continue
            kl = s["klines"]
            oi = s["oi"]
            fr = s["funding"]
            buy = s["buy_ratio"]
            t24 = s["turnover24h"]
            oiv = s["oi_value"]
            c24 = s["change24h"]
            n = len(kl)

            atr_arr = [0.0] * n
            chg4_arr = [0.0] * n
            oi1_arr = [0.0] * n
            oi4_arr = [0.0] * n
            oi15_arr = [0.0] * n
            trig_short = [(False, 0.0, "")] * n
            trig_long = [(False, 0.0, "")] * n
            ts_to_idx = {}

            trs = [0.0] * n
            for i in range(1, n):
                h, l, pc = kl[i][2], kl[i][3], kl[i - 1][4]
                trs[i] = max(h - l, abs(h - pc), abs(l - pc))

            for i in range(n):
                ts = kl[i][0]
                ts_to_idx[ts] = i
                if i >= WARMUP_BARS:
                    all_ts.add(ts)
                if i >= 1:
                    lo_tr = max(1, i - 13)
                    win = trs[lo_tr: i + 1]
                    a = sum(win) / len(win)
                    atr_arr[i] = a
                else:
                    a = 0.0

                if i < 20 or a <= 0:
                    continue

                if i >= 17 and kl[i - 16][4]:
                    chg4_arr[i] = (kl[i][4] / kl[i - 16][4] - 1.0) * 100.0

                if i >= 4 and oi[i - 4]:
                    oi1_arr[i] = (oi[i] / oi[i - 4] - 1.0) * 100.0
                if i >= 16 and oi[i - 16]:
                    oi4_arr[i] = (oi[i] / oi[i - 16] - 1.0) * 100.0
                elif i >= 2 and oi[0]:
                    oi4_arr[i] = (oi[i] / oi[0] - 1.0) * 100.0
                if i >= 1 and oi[i - 1]:
                    oi15_arr[i] = (oi[i] / oi[i - 1] - 1.0) * 100.0

                last = kl[i]
                rng = last[2] - last[3]
                swing_hi_s = max(kl[k][2] for k in range(i - 11, i + 1))
                prev_lows = min(kl[i - 2][3], kl[i - 1][3])
                broke_s = last[4] < last[1] and last[4] < prev_lows
                wick_s = (last[2] - max(last[1], last[4])) / rng if rng > 0 else 0.0
                rej_s = wick_s >= 0.5 and last[2] >= swing_hi_s - 0.15 * a
                if broke_s or rej_s:
                    ns = []
                    if broke_s:
                        ns.append("закрытие ниже минимумов 2 предыдущих свечей")
                    if rej_s:
                        ns.append("свеча-отвержение на экстремуме")
                    trig_short[i] = (True, swing_hi_s, "; ".join(ns))

                swing_hi_l = max(-kl[k][3] for k in range(i - 11, i + 1))
                prev_lows_l = min(-kl[i - 2][2], -kl[i - 1][2])
                broke_l = (-last[4] < -last[1]) and (-last[4] < prev_lows_l)
                wick_l = (-last[3] - max(-last[1], -last[4])) / rng if rng > 0 else 0.0
                rej_l = wick_l >= 0.5 and (-last[3]) >= swing_hi_l - 0.15 * a
                if broke_l or rej_l:
                    nl = []
                    if broke_l:
                        nl.append("закрытие ниже минимумов 2 предыдущих свечей")
                    if rej_l:
                        nl.append("свеча-отвержение на экстремуме")
                    trig_long[i] = (True, swing_hi_l, "; ".join(nl))

            oi_turn_arr = [(oiv[i] / t24[i] if t24[i] else 0.0) for i in range(n)]
            liq_slip_arr = [_liquidity_slip_mult(t24[i]) for i in range(n)]
            self.symbols.append({
                "symbol": sym,
                "fundingIntervalHour": float(s.get("fundingIntervalHour") or 8.0),
                "klines": kl,
                "oi": oi,
                "funding": fr,
                "buy": buy,
                "turnover24h": t24,
                "oi_value": oiv,
                "oi_turnover": oi_turn_arr,
                "liq_slip_mult": liq_slip_arr,
                "change24h": c24,
                "atr": atr_arr,
                "chg4": chg4_arr,
                "oi1": oi1_arr,
                "oi4": oi4_arr,
                "oi15": oi15_arr,
                "trig_short": trig_short,
                "trig_long": trig_long,
                "ts_to_idx": ts_to_idx,
            })

        self.timeline = sorted(all_ts)
        self.step_bars = []
        self.step_max_abs_fr = []
        for ts in self.timeline:
            active = []
            m_fr = 0.0
            for sd in self.symbols:
                idx = sd["ts_to_idx"].get(ts)
                if idx is not None:
                    active.append((sd, idx))
                    afr = abs(sd["funding"][idx])
                    if afr > m_fr:
                        m_fr = afr
            self.step_bars.append(active)
            self.step_max_abs_fr.append(m_fr)


def _open_trade_record(sg, opened_ms, liq_mult, cfg):
    size, lev, risk_usdt = position_size(sg["entry"], sg["sl"], cfg)
    s1 = cfg["tp1_share"] / 100.0
    s2 = cfg["tp2_share"] / 100.0
    s3 = max(0.0, 1.0 - s1 - s2)
    risk_dist = abs(sg["entry"] - sg["tp1"]) / max(float(cfg["tp1_r"]), 0.1) if cfg.get("tp1_r") else abs(sg["entry"] - sg["sl"])
    if risk_dist <= 0:
        risk_dist = abs(sg["entry"]) * 0.028

    base_slip = max(0.0, float(cfg.get("slippage_pct", DEFAULT_SLIPPAGE_PCT) or 0.0))
    slip_leg = base_slip * liq_mult

    return {
        "symbol": sg["symbol"],
        "side": sg["side"],
        "entry": sg["entry"],
        "sl": sg["sl"],
        "sl_initial": sg["sl"],
        "tps": [sg["tp1"], sg["tp2"], sg["tp3"]],
        "shares": [s1, s2, s3],
        "risk_dist": risk_dist,
        "slip_leg_pct": slip_leg,
        "score": sg["score"],
        "reasons": sg["reasons"],
        "funding": sg["funding"],
        "oi_change_4h": sg["oiChange4h"],
        "buy_ratio": sg["buyRatio"],
        "size_usdt": size,
        "leverage": lev,
        "risk_usdt": risk_usdt,
        "status": "open",
        "tp_hit": 0,
        "remaining": 1.0,
        # Рыночный вход сразу несёт издержку половины спреда / taker slippage
        "realized_pct": -slip_leg,
        "opened_ms": opened_ms,
        "closed_ms": None,
        "exit_price": None,
        "close_reason": None,
        "pnl_pct": 0.0,
        "pnl_usdt": 0.0,
        "r_mult": 0.0,
        "hold_hours": 0.0,
    }


def _evaluate_fast_signal(sd, i, cfg):
    """Быстрый расчёт analyze() по предвычисленным индикаторам — 1-в-1 со strategy.analyze."""
    fr = sd["funding"][i]
    s = 1 if fr > 0 else -1
    oi4 = sd["oi4"][i]
    oi15 = sd["oi15"][i]
    buy = sd["buy"][i]
    chg4 = sd["chg4"][i]
    oi_turn = sd["oi_turnover"][i]

    f_sc = clamp(abs(fr) / cfg["funding_strong_pct"])
    oi_sc = clamp(oi4 / cfg["oi_strong_pct"])
    ls_sc = clamp(((buy - 0.5) * s) / cfg["ls_strong_skew"]) if buy else 0.0
    conc_sc = clamp(oi_turn / cfg["oi_turnover_strong"])
    ext_sc = clamp(s * chg4 / (cfg["ext_min_pct"] * 2.0))
    score = 30.0 * f_sc + 25.0 * oi_sc + 15.0 * ls_sc + 15.0 * conc_sc + 15.0 * ext_sc
    if s * chg4 < cfg["ext_min_pct"] * 0.3:
        score *= 0.85
    if oi15 < 0 and oi4 > cfg["oi_change_min_pct"]:
        score += 5.0
    score = round(min(100.0, score), 1)

    if score < cfg["watch_score"] or score < cfg["min_score"]:
        return None
    if cfg.get("require_oi_drop") and oi4 > cfg["oi_change_min_pct"] and oi15 >= 0:
        return None

    has_pat, swing, notes_str = sd["trig_short"][i] if s > 0 else sd["trig_long"][i]
    if not has_pat:
        return None

    price = sd["klines"][i][4]
    p = price if s > 0 else -price
    a = sd["atr"][i]
    if a <= 0 or (swing - p) / a > cfg["max_drop_atr"]:
        return None

    entry = p
    sl = swing + cfg["sl_atr_buffer"] * a
    risk = sl - entry
    min_risk = abs(entry) * cfg["min_sl_pct"] / 100.0
    if risk < min_risk:
        sl, risk = entry + min_risk, min_risk
    if risk / abs(entry) * 100.0 > cfg["max_sl_pct"]:
        return None

    tp1 = entry - risk * cfg["tp1_r"]
    tp2 = entry - risk * cfg["tp2_r"]
    tp3 = entry - risk * cfg["tp3_r"]
    sgn = 1.0 if s > 0 else -1.0

    return {
        "symbol": sd["symbol"],
        "side": "SHORT" if s > 0 else "LONG",
        "entry": entry * sgn,
        "sl": sl * sgn,
        "tp1": tp1 * sgn,
        "tp2": tp2 * sgn,
        "tp3": tp3 * sgn,
        "score": score,
        "reasons": f"funding {fr:+.3f}%/8ч; OI 4ч {oi4:+.1f}%; OI/оборот {oi_turn:.2f}; цена 4ч {chg4:+.1f}%; {notes_str}",
        "funding": fr,
        "oiChange4h": oi4,
        "buyRatio": buy or 0.0,
    }


def _evaluate_exact_signal(sd, i, t_dict, cfg):
    """Эталонный вызов strategy.ticker_view + strategy.analyze."""
    t_row = ticker_view(t_dict, cfg)
    kl_win = sd["klines"][max(0, i - 98): i + 1]
    cl_p = sd["klines"][i][4]
    kl_for_analyze = kl_win + [[sd["klines"][i][0] + BAR_MS, cl_p, cl_p, cl_p, cl_p, 0.0]]
    oi_win = list(reversed(sd["oi"][max(0, i - 16): i + 1]))
    deep = {"oi": oi_win, "buy": sd["buy"][i], "klines": kl_for_analyze}
    res = analyze(t_row, deep, cfg)
    return res.get("signal")


def run_backtest(
    dataset_or_pre,
    cfg=None,
    start_step=0,
    end_step=None,
    entry_end_step=None,
    exact=False,
    include_details=True,
    include_raw_trades=False,
):
    """
    Запускает портфельный бэктест стратегии на диапазоне шагов [start_step, end_step).
    Если передан `entry_end_step` (для Purged Walk-Forward), новые входы разрешены строго
    в [start_step, entry_end_step), а уже открытые сделки доживают естественным образом до end_step
    (внутри embargo-зазора перед началом следующего фолда).
    """
    cfg = merge_cfg(cfg)
    pre = dataset_or_pre if isinstance(dataset_or_pre, PreindexedDataset) else PreindexedDataset(dataset_or_pre)
    total_steps = len(pre.timeline)
    if total_steps == 0:
        return summarize_trades([], cfg, include_details=include_details, include_raw_trades=include_raw_trades)

    s_step = max(0, int(start_step))
    e_step = min(total_steps, int(end_step) if end_step is not None else total_steps)
    if s_step >= e_step:
        return summarize_trades([], cfg, include_details=include_details, include_raw_trades=include_raw_trades)

    wl = csv_set(cfg["whitelist"])
    bl = csv_set(cfg["blacklist"])
    min_turn = float(cfg["min_turnover_usd"])
    max_turn = float(cfg["max_turnover_usd"])
    min_oi = float(cfg["min_oi_usd"])
    f_min = float(cfg["funding_min_pct"])
    f_strong = float(cfg["funding_strong_pct"])
    oit_strong = float(cfg["oi_turnover_strong"])
    deep_top_n = int(cfg["deep_top_n"])
    allow_long = bool(cfg["allow_long"])
    allow_short = bool(cfg["allow_short"])
    max_open = int(cfg["max_open"])
    cooldown_ms = int(cfg["cooldown_min"]) * 60_000
    max_per_scan = int(cfg["max_signals_per_scan"])

    allowed_syms = {
        sd["symbol"]
        for sd in pre.symbols
        if (not wl or sd["symbol"] in wl) and (sd["symbol"] not in bl)
    }

    if entry_end_step is not None:
        last_entry_step = min(e_step - 1, int(entry_end_step) - 1)
    else:
        tail_guard_bars = min(max(4, int(float(cfg["signal_ttl_hours"]) * 2)), max(0, (e_step - s_step) // 8))
        last_entry_step = e_step - 1 - tail_guard_bars

    open_trades = []
    closed_trades = []
    last_opened_by_sym = {}

    step_bars = pre.step_bars
    step_max_fr = pre.step_max_abs_fr
    timeline = pre.timeline

    for step in range(s_step, e_step):
        ts = timeline[step]
        bar_end_ms = ts + BAR_MS

        # 1) Обновление открытых сделок
        if open_trades:
            still_open = []
            for tr in open_trades:
                sd = tr["_sd"]
                idx = sd["ts_to_idx"].get(ts)
                if idx is not None:
                    if _step_open_trade(tr, sd["klines"][idx], bar_end_ms, sd["atr"][idx], cfg):
                        closed_trades.append(tr)
                    else:
                        still_open.append(tr)
                else:
                    still_open.append(tr)
            open_trades = still_open

        if step > last_entry_step or len(open_trades) >= max_open:
            continue
        if step_max_fr[step] < f_min:
            continue

        active_list = step_bars[step]

        # 2) Отбор вселенной микрокапов
        cand = []
        for sd, idx in active_list:
            if sd["symbol"] not in allowed_syms:
                continue
            fr = sd["funding"][idx]
            if abs(fr) < f_min:
                continue
            t24 = sd["turnover24h"][idx]
            if not (min_turn <= t24 <= max_turn and sd["oi_value"][idx] >= min_oi):
                continue
            cand.append((sd, idx, fr))

        if not cand:
            continue

        if len(cand) > deep_top_n:
            scored_cand = []
            for sd, idx, fr in cand:
                pre_sc = (
                    clamp(abs(fr) / f_strong) * 40.0
                    + clamp(sd["oi_turnover"][idx] / oit_strong) * 30.0
                    + clamp(abs(sd["change24h"][idx]) / 20.0) * 30.0
                )
                scored_cand.append((pre_sc, sd, idx))
            scored_cand.sort(key=lambda x: x[0], reverse=True)
            cand = [(sd, idx, sd["funding"][idx]) for _, sd, idx in scored_cand[:deep_top_n]]

        # 3) Глубокий анализ кандидатов
        signals = []
        for sd, idx, fr in cand:
            if exact:
                interval_h = sd["fundingIntervalHour"]
                t_dict = {
                    "symbol": sd["symbol"],
                    "lastPrice": sd["klines"][idx][4],
                    "price24hPcnt": sd["change24h"][idx] / 100.0,
                    "turnover24h": sd["turnover24h"][idx],
                    "openInterestValue": sd["oi_value"][idx],
                    "fundingRate": (fr / 100.0) * (interval_h / 8.0),
                    "fundingIntervalHour": interval_h,
                }
                sg = _evaluate_exact_signal(sd, idx, t_dict, cfg)
                if sg is not None:
                    sg["_sd"] = sd
                    sg["_liq"] = sd["liq_slip_mult"][idx]
                    signals.append(sg)
            else:
                has_pat = sd["trig_short"][idx][0] if fr > 0 else sd["trig_long"][idx][0]
                if not has_pat:
                    continue
                sg = _evaluate_fast_signal(sd, idx, cfg)
                if sg is not None:
                    sg["_sd"] = sd
                    sg["_liq"] = sd["liq_slip_mult"][idx]
                    signals.append(sg)

        if not signals:
            continue

        # 4) Открытие новых виртуальных сделок
        signals.sort(key=lambda s: -s["score"])
        opened = 0
        for sg in signals:
            if opened >= max_per_scan or len(open_trades) >= max_open:
                break
            if sg["side"] == "LONG" and not allow_long:
                continue
            if sg["side"] == "SHORT" and not allow_short:
                continue
            prev_ts = last_opened_by_sym.get(sg["symbol"])
            if prev_ts is not None and (bar_end_ms - prev_ts) < cooldown_ms:
                continue
            tr = _open_trade_record(sg, bar_end_ms, sg["_liq"], cfg)
            tr["_sd"] = sg["_sd"]
            open_trades.append(tr)
            last_opened_by_sym[sg["symbol"]] = bar_end_ms
            opened += 1

    # Принудительное закрытие остатка на границе окна (с учётом выходного проскальзывания)
    if open_trades:
        last_ts = timeline[e_step - 1]
        last_end_ms = last_ts + BAR_MS
        for tr in open_trades:
            sd = tr["_sd"]
            idx = sd["ts_to_idx"].get(last_ts)
            last_cl = sd["klines"][idx][4] if idx is not None else tr["entry"]
            tr["realized_pct"] += tr["remaining"] * (pct_move(tr["side"], tr["entry"], last_cl) - tr["slip_leg_pct"])
            tr["remaining"] = 0.0
            _finalize_trade(tr, last_cl, "TIMEOUT", last_end_ms, cfg)
            closed_trades.append(tr)

    closed_trades.sort(key=lambda t: (t["closed_ms"] or 0, t["opened_ms"]))
    return summarize_trades(closed_trades, cfg, include_details=include_details, include_raw_trades=include_raw_trades)


def _calc_subset(trades_list):
    n = len(trades_list)
    if n == 0:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "winrate": 0.0,
            "avg_pnl_usdt": 0.0,
            "avg_pnl_pct": 0.0,
            "avg_r": 0.0,
            "median_pnl_usdt": 0.0,
            "trimmed_avg_pnl_usdt": 0.0,
            "std_pnl_usdt": 0.0,
            "stderr_pnl_usdt": 0.0,
            "t_stat": 0.0,
            "lcb_avg_pnl_usdt": 0.0,
            "total_pnl_usdt": 0.0,
            "profit_factor": 0.0,
        }
    pnls = [t["pnl_usdt"] for t in trades_list]
    pcts = [t["pnl_pct"] for t in trades_list]
    rs = [t["r_mult"] for t in trades_list]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gp = sum(wins)
    gl = abs(sum(losses))
    pf = (gp / gl) if gl > 1e-9 else (99.99 if gp > 0 else 0.0)

    mean_pnl = sum(pnls) / n
    trimmed_pnl = _trimmed_mean(pnls, trim_frac=0.10)
    if n >= 2:
        std_pnl = statistics.stdev(pnls)
    else:
        std_pnl = abs(mean_pnl) + 10.0
    stderr_pnl = std_pnl / math.sqrt(n)
    t_stat = (mean_pnl / stderr_pnl) if stderr_pnl > 1e-9 else 0.0
    # Консервативная нижняя доверительная оценка (LCB) с байесовской поправкой на малые выборки
    sample_penalty = math.sqrt((n + 8.0) / n)
    lcb_pnl = (mean_pnl * (n / (n + 6.0))) - 0.85 * stderr_pnl * sample_penalty

    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "winrate": round(len(wins) / n * 100.0, 2),
        "avg_pnl_usdt": round(mean_pnl, 4),
        "avg_pnl_pct": round(sum(pcts) / n, 4),
        "avg_r": round(sum(rs) / n, 4),
        "median_pnl_usdt": round(statistics.median(pnls), 4),
        "trimmed_avg_pnl_usdt": round(trimmed_pnl, 4),
        "std_pnl_usdt": round(std_pnl, 4),
        "stderr_pnl_usdt": round(stderr_pnl, 4),
        "t_stat": round(t_stat, 3),
        "lcb_avg_pnl_usdt": round(lcb_pnl, 4),
        "total_pnl_usdt": round(sum(pnls), 2),
        "profit_factor": round(min(pf, 99.99), 3),
    }


def summarize_trades(closed_trades, cfg, include_details=True, include_raw_trades=False):
    deposit = float(cfg.get("deposit_usd", 1000) or 1000)
    base = _calc_subset(closed_trades)
    n = base["trades"]

    eq = deposit
    peak = deposit
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    curve = [{"step": 0, "ts": None, "equity": round(deposit, 2), "drawdown_pct": 0.0}]

    pnls = [t["pnl_usdt"] for t in closed_trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]

    for idx, t in enumerate(closed_trades, start=1):
        eq += t["pnl_usdt"]
        if eq > peak:
            peak = eq
        dd_usd = peak - eq
        dd_pct = (dd_usd / peak * 100.0) if peak > 0 else 0.0
        if dd_usd > max_dd_usd:
            max_dd_usd = dd_usd
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
        if include_details:
            curve.append({
                "step": idx,
                "ts": t["closed_ms"],
                "equity": round(eq, 2),
                "drawdown_pct": round(dd_pct, 2),
            })

    if n >= 2:
        mean_p = sum(pnls) / n
        std_p = statistics.stdev(pnls)
        sharpe = (mean_p / std_p * math.sqrt(n)) if std_p > 1e-9 else 0.0
    else:
        sharpe = 0.0

    avg_hold = (sum(t["hold_hours"] for t in closed_trades) / n) if n else 0.0

    summary = {
        **base,
        "return_pct": round((base["total_pnl_usdt"] / deposit) * 100.0, 2) if deposit > 0 else 0.0,
        "final_equity": round(eq, 2),
        "max_drawdown_usd": round(max_dd_usd, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "sharpe": round(sharpe, 3),
        "avg_win_usdt": round(sum(wins) / len(wins), 4) if wins else 0.0,
        "avg_loss_usdt": round(sum(losses) / len(losses), 4) if losses else 0.0,
        "avg_hold_hours": round(avg_hold, 2),
    }

    if not include_details:
        out = {"summary": summary}
        if include_raw_trades:
            out["raw_trades"] = closed_trades
        return out

    by_side = {
        side: _calc_subset([t for t in closed_trades if t["side"] == side])
        for side in ("SHORT", "LONG")
    }

    reasons_set = sorted({t["close_reason"] or "OTHER" for t in closed_trades})
    by_reason = {
        r: _calc_subset([t for t in closed_trades if (t["close_reason"] or "OTHER") == r])
        for r in reasons_set
    }

    score_buckets = [
        ("60–69", 0.0, 70.0),
        ("70–79", 70.0, 80.0),
        ("80–89", 80.0, 90.0),
        ("90–100", 90.0, 101.0),
    ]
    by_score = {
        label: _calc_subset([t for t in closed_trades if lo <= t["score"] < hi])
        for label, lo, hi in score_buckets
    }

    trades_out = []
    for t in closed_trades:
        trades_out.append({
            "symbol": t["symbol"],
            "side": t["side"],
            "score": t["score"],
            "entry": round(t["entry"], 6),
            "sl_initial": round(t["sl_initial"], 6),
            "exit_price": round(t["exit_price"], 6) if t["exit_price"] is not None else None,
            "size_usdt": t["size_usdt"],
            "leverage": t["leverage"],
            "tp_hit": t["tp_hit"],
            "close_reason": t["close_reason"],
            "pnl_pct": round(t["pnl_pct"], 2),
            "pnl_usdt": round(t["pnl_usdt"], 2),
            "r_mult": round(t["r_mult"], 2),
            "hold_hours": t["hold_hours"],
            "opened_at": datetime.fromtimestamp(t["opened_ms"] / 1000.0, tz=timezone.utc).isoformat(),
            "closed_at": datetime.fromtimestamp(t["closed_ms"] / 1000.0, tz=timezone.utc).isoformat() if t["closed_ms"] else None,
        })

    out = {
        "summary": summary,
        "by_side": by_side,
        "by_reason": by_reason,
        "by_score": by_score,
        "equity_curve": curve,
        "trades": trades_out,
    }
    if include_raw_trades:
        out["raw_trades"] = closed_trades
    return out
