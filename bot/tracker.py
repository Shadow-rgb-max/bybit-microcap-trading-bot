"""Сопровождение открытых сигналов: TP1/TP2/TP3, ATR-трейлинг после TP1, time-cut, TTL."""
import time

from notifier import fmt


def pct_move(side, entry, price):
    return (entry - price) / entry * 100 if side == "SHORT" else (price - entry) / entry * 100


def _hit_sl(side, sl, hi, lo):
    return hi >= sl if side == "SHORT" else lo <= sl


def _hit_tp(side, tp, hi, lo):
    return lo <= tp if side == "SHORT" else hi >= tp


def _atr_from_1m(klines, n=28):
    """Грубый ATR по 1m свечам (примерно 0.5–1× 15m ATR)."""
    if len(klines) < 3:
        return 0.0
    trs = []
    for i in range(1, len(klines)):
        h, l, pc = klines[i][2], klines[i][3], klines[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    trs = trs[-n:]
    return sum(trs) / len(trs) if trs else 0.0


def update_trades(db, bybit, tg, cfg, prices):
    open_rows = db.q("SELECT * FROM trades WHERE status='open' ORDER BY id")
    for t in open_rows:
        try:
            _update_one(db, bybit, tg, cfg, t, prices)
        except Exception as e:  # noqa
            db.log("warn", f"tracker {t['symbol']}: {e}")


def _update_one(db, bybit, tg, cfg, t, prices):
    side, entry = t["side"], t["entry"]
    shares = [cfg["tp1_share"] / 100, cfg["tp2_share"] / 100]
    shares.append(max(0.0, 1 - sum(shares)))
    sl, tp_hit, rem, real = t["sl"], t["tp_hit"], t["remaining"], t["realized_pct"]
    opened_ms = int(t["opened_at"].timestamp() * 1000)
    base_ms = t["last_check_ms"] or (opened_ms // 60_000) * 60_000
    price = prices.get(t["symbol"])
    now_ms = int(time.time() * 1000)
    age_h = (time.time() - t["opened_at"].timestamp()) / 3600

    # исходный риск в цене (для перевода % → R в time-cut)
    if t.get("tp1") and cfg.get("tp1_r"):
        risk_dist = abs(entry - t["tp1"]) / max(float(cfg["tp1_r"]), 0.1)
    else:
        risk_dist = abs(entry) * cfg.get("min_sl_pct", 2.8) / 100
    if risk_dist <= 0:
        risk_dist = abs(entry) * 0.028

    need_bars = min(1000, max(90, int(max(0, now_ms - base_ms) // 60_000) + 35))
    kl = bybit.klines(t["symbol"], "1", need_bars)
    seq = [(c[0], c[2], c[3], c[4]) for c in kl if c[0] > base_ms and c[0] + 60_000 <= now_ms]
    if price:
        seq.append((None, price, price, price))
    last_ms = base_ms
    events = []
    closed_at = None
    use_trail = bool(cfg.get("use_trailing", True))
    trail_mult = float(cfg.get("trail_atr_mult", 1.5))
    atr_1m = _atr_from_1m(kl) if kl else 0.0

    for ts, hi, lo, cl in seq:
        if ts:
            last_ms = ts

        # стоп (в т.ч. трейлинг, рассчитанный по закрытым предыдущим свечам)
        if _hit_sl(side, sl, hi, lo):
            real += rem * pct_move(side, entry, sl)
            if tp_hit == 0:
                reason = "SL"
            elif abs(sl - entry) < abs(entry) * 1e-8:
                reason = "BE"
            else:
                reason = "TRAIL" if use_trail else "SL после TP"
            closed_at = (sl, reason)
            rem = 0
            break

        # тейки
        while tp_hit < 3:
            tp = t[f"tp{tp_hit + 1}"]
            if not _hit_tp(side, tp, hi, lo):
                break
            share = shares[tp_hit] if tp_hit < 2 else rem
            share = min(share, rem)
            real += share * pct_move(side, entry, tp)
            rem -= share
            tp_hit += 1
            events.append(f"✅ TP{tp_hit} {fmt(tp)}")
            if tp_hit == 1 and not use_trail:
                # классический BE, если трейлинг выключен
                sl = entry
            elif tp_hit == 1 and use_trail:
                # подтянуть стоп хотя бы к entry (трейл дальше ужесточит)
                if side == "LONG":
                    sl = max(sl, entry)
                else:
                    sl = min(sl, entry)
            elif tp_hit == 2 and not use_trail:
                sl = t["tp1"]
            if tp_hit == 3 or rem <= 1e-6:
                closed_at = (tp, "TP3" if tp_hit == 3 else f"TP{tp_hit}")
                rem = 0
                break
        if closed_at:
            break

        # --- ATR-трейлинг после TP1 (по закрытию свечи — действует со следующего шага) ---
        if use_trail and tp_hit >= 1 and rem > 1e-6 and atr_1m > 0 and cl:
            if side == "LONG":
                new_sl = cl - trail_mult * atr_1m
                if new_sl > sl:
                    sl = new_sl
            else:
                new_sl = cl + trail_mult * atr_1m
                if new_sl < sl:
                    sl = new_sl

    # --- time-cut: нет прогресса за N часов ---
    early_h = float(cfg.get("early_time_exit_hours", 0) or 0)
    early_min_r = float(cfg.get("early_time_min_r", 0) or 0)
    if not closed_at and price and early_h > 0 and age_h >= early_h and rem > 0.4:
        # pct_move → % от entry; переводим в R
        cur_r = (pct_move(side, entry, price) / 100) * abs(entry) / risk_dist if risk_dist else 0
        if cur_r < early_min_r:
            real += rem * pct_move(side, entry, price)
            closed_at = (price, "TIME_CUT")
            rem = 0
            events.append(f"⏱ time-cut: {cur_r:.2f}R < {early_min_r}R за {early_h:.0f}ч")

    # --- TTL ---
    if not closed_at and price:
        if age_h >= cfg["signal_ttl_hours"]:
            real += rem * pct_move(side, entry, price)
            closed_at = (price, "TIMEOUT")
            rem = 0

    if closed_at:
        exit_price, reason = closed_at
        net = real - cfg["fee_pct"]
        pnl_usdt = net / 100 * t["size_usdt"]
        updated = db.q(
            """UPDATE trades SET status='closed', sl=%s, tp_hit=%s, remaining=0, realized_pct=%s, exit_price=%s,
               pnl_pct=%s, pnl_usdt=%s, close_reason=%s, closed_at=now(), last_check_ms=%s
               WHERE id=%s AND status='open' RETURNING id""",
            (sl, tp_hit, real, exit_price, net, pnl_usdt, reason, last_ms, t["id"]),
        )
        if updated:
            if cfg["notify_updates"]:
                icon = "🏁" if net > 0 else "🛑"
                msg = "\n".join(events + [f"{icon} <b>#{t['symbol']} {side}</b> закрыт: {reason}",
                                          f"Результат: <b>{net:+.2f}%</b> позиции ({pnl_usdt:+.2f}$)"])
                tg.send(msg)
            db.log("info", f"Сделка #{t['id']} {t['symbol']} закрыта: {reason} {net:+.2f}%")
    elif tp_hit != t["tp_hit"] or last_ms != t["last_check_ms"] or abs(sl - t["sl"]) > 1e-12:
        db.x("UPDATE trades SET sl=%s, tp_hit=%s, remaining=%s, realized_pct=%s, last_check_ms=%s WHERE id=%s",
             (sl, tp_hit, rem, real, last_ms, t["id"]))
        if events and cfg["notify_updates"]:
            extra = ""
            if tp_hit == 1 and use_trail:
                extra = "\nСтоп → трейлинг ATR"
            elif tp_hit == 1:
                extra = "\nСтоп перенесён в безубыток"
            tg.send(f"<b>#{t['symbol']} {side}</b>\n" + "\n".join(events) + extra)
