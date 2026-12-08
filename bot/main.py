"""
Сигнальный бот «Пережатая толпа» — Bybit USDT perpetual -> Telegram.

Запуск:  cd bot && pip install -r requirements.txt && python main.py
Настройки и управление — через веб-интерфейс (хранятся в PostgreSQL).
"""
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from bybit import Bybit
from db import DB
from notifier import Telegram, signal_text
from proxy import ProxyPool
from regime import classify_screener_rows
from strategy import analyze, passes_universe, position_size, ticker_view
from tracker import update_trades

db = DB()
pool = ProxyPool(log=lambda m: db.log("info", m))
bybit = Bybit(pool)
tg = Telegram(pool, log=lambda m: db.log("info", m))
started = datetime.now(timezone.utc)


def heartbeat(status, message="", **extra):
    db.state(status=status, message=message[:300], heartbeat_at=datetime.now(timezone.utc),
             proxies_bybit=len(pool.bybit), proxies_tg=len(pool.tg), bybit_route=bybit.route[:80],
             tg_ok=tg.last_ok, **extra)


def fetch_deep(sym, cfg):
    d = {"oi": None, "buy": None, "klines": None}
    try:
        d["oi"] = bybit.open_interest(sym, "15min", 17)
    except Exception:
        pass
    try:
        d["buy"] = bybit.ls_ratio(sym, "1h")
    except Exception:
        pass
    d["klines"] = bybit.klines(sym, "15", 100)
    return d


def scan_once(cfg):
    t0 = time.time()
    tickers = bybit.tickers()
    prices = {t["symbol"]: float(t["lastPrice"]) for t in tickers if t.get("lastPrice")}

    # 1) сопровождение открытых сигналов
    update_trades(db, bybit, tg, cfg, prices)

    # 2) вселенная микрокапов
    rows = []
    for t in tickers:
        try:
            if passes_universe(t, cfg):
                rows.append(ticker_view(t, cfg))
        except Exception:
            continue
    rows.sort(key=lambda r: r["pre"], reverse=True)
    # только перегруженные по funding идут на глубокий анализ
    cand = [r for r in rows if abs(r["funding"]) >= cfg["funding_min_pct"]][: int(cfg["deep_top_n"])]

    deep = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {r["symbol"]: ex.submit(fetch_deep, r["symbol"], cfg) for r in cand}
        for sym, f in futs.items():
            try:
                deep[sym] = f.result(timeout=90)
            except Exception as e:  # noqa
                db.log("warn", f"deep {sym}: {e}")

    results = [analyze(r, deep.get(r["symbol"]), cfg) for r in rows]

    # 3) запись скринера
    now = datetime.now(timezone.utc)
    vals = [(
        r["symbol"], r["price"], r["change24h"], r["change4h"], r["turnover24h"], r["oiValue"], r["oiTurnover"],
        r["oiChange1h"], r["oiChange4h"], r["funding"], r["buyRatio"], r["score"], r["direction"], r["state"],
        r["note"][:200], r["deep"], now) for r in results]
    db.x("DELETE FROM screener")
    db.many("""INSERT INTO screener (symbol, price, change_24h, change_4h, turnover_24h, oi_value, oi_turnover,
               oi_change_1h, oi_change_4h, funding, buy_ratio, score, direction, state, note, deep, updated_at)
               VALUES %s""", vals)

    # 4) новые сигналы
    signals = sorted([r["signal"] for r in results if r.get("signal")], key=lambda s: -s["score"])
    opened = 0
    for sg in signals:
        if opened >= cfg["max_signals_per_scan"]:
            break
        if sg["side"] == "LONG" and not cfg["allow_long"]:
            continue
        if sg["side"] == "SHORT" and not cfg["allow_short"]:
            continue
        n_open = db.q("SELECT count(*) AS n FROM trades WHERE status='open'")[0]["n"]
        if n_open >= cfg["max_open"]:
            db.log("info", f"Лимит открытых сигналов ({cfg['max_open']}) — {sg['symbol']} пропущен")
            break
        recent = db.q("SELECT 1 FROM trades WHERE symbol=%s AND opened_at > now() - make_interval(mins => %s)",
                      (sg["symbol"], int(cfg["cooldown_min"])))
        if recent:
            continue
        size, lev, risk = position_size(sg["entry"], sg["sl"], cfg)
        sg.update(sizeUsdt=size, leverage=lev, riskUsdt=risk)
        sent = tg.send(signal_text(sg, cfg)) if tg.enabled() else False
        db.x("""INSERT INTO trades (symbol, side, entry, sl, sl_initial, tp1, tp2, tp3, score, reasons, funding,
                oi_change_4h, buy_ratio, size_usdt, leverage, risk_usdt, tg_sent, last_check_ms)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
             (sg["symbol"], sg["side"], sg["entry"], sg["sl"], sg["sl"], sg["tp1"], sg["tp2"], sg["tp3"],
              sg["score"], sg["reasons"][:500], sg["funding"], sg["oiChange4h"], sg["buyRatio"], size, lev, risk,
              sent, 0))
        db.log("signal", f"{sg['side']} {sg['symbol']} score={sg['score']} вход {sg['entry']} (TG: {'да' if sent else 'нет'})")
        opened += 1

    ms = int((time.time() - t0) * 1000)
    reg = classify_screener_rows(results, cfg)
    reg_tag = f" · режим: {reg['overall_label']}" if reg else ""
    db.state(last_scan_at=now, scanned=len(rows), candidates=len(cand), scan_ms=ms)
    heartbeat("running", f"скан ок: {len(rows)} микрокапов, {len(cand)} глубоко, {opened} сигналов{reg_tag}")
    db.log("info", f"Скан: микрокапов {len(rows)}, глубоко {len(cand)}, сигналов {opened}, {ms} мс{reg_tag}")


def handle_command(cmd, cfg):
    if cmd == "test_telegram":
        ok = tg.send("✅ <b>Тест</b>: бот «Пережатая толпа» подключён к Telegram.")
        db.log("info", f"Тест Telegram: {'успешно' if ok else 'ошибка'}")
        heartbeat("running", "тест Telegram: " + ("успешно" if ok else "ошибка"))
    elif cmd == "refresh_proxies":
        pool.configure(cfg)
        pool.refresh("tg", token=cfg["telegram_token"])
        pool.refresh("bybit")
        heartbeat("running", "прокси обновлены")
    elif cmd == "autotune":
        heartbeat("scanning", "идёт честная Walk-Forward автонастройка параметров…")
        db.log("info", "Запущена Purged Walk-Forward автонастройка параметров (с закрытым Holdout)")
        from autotune import run_autotune_pipeline
        rep = run_autotune_pipeline(
            source="auto",
            days=60,
            max_symbols=24,
            trials=240,
            min_trades=40,
            wf_folds=4,
            with_robustness=False,
            apply_db=True,
            bybit=bybit,
            cfg=cfg,
            log=lambda m: db.log("info", m),
        )
        wf_s = rep["optimal"]["wf_oos"]
        ho_s = rep["optimal"]["holdout"]
        if rep.get("applied_to_db"):
            msg = (
                f"WF-автонастройка применена: WF OOS {wf_s['avg_pnl_usdt']:+.2f}$ ({wf_s['trades']} сд.), "
                f"Holdout {ho_s['avg_pnl_usdt']:+.2f}$ ({ho_s['trades']} сд.)"
            )
            db.log("info", msg)
        else:
            msg = (
                f"WF-автонастройка отклонена защитой от подгонки (WF {wf_s['avg_pnl_usdt']:+.2f}$, "
                f"Holdout {ho_s['avg_pnl_usdt']:+.2f}$) — оставлены текущие настройки"
            )
            db.log("warn", msg)
        heartbeat("running", msg)


def main():
    db.log("info", "Бот запущен")
    db.state(started_at=started, status="starting", message="запуск")
    last_scan = 0.0
    while True:
        try:
            cfg = db.settings()
            pool.configure(cfg)
            bybit.configure(cfg)
            tg.configure(cfg)
            cmd = db.pop_command()
            if cmd and cmd != "scan_now":
                handle_command(cmd, cfg)
            if not cfg["bot_enabled"]:
                heartbeat("paused", "бот приостановлен в настройках")
                time.sleep(5)
                continue
            if cmd == "scan_now" or time.time() - last_scan >= max(20, int(cfg["scan_interval_sec"])):
                last_scan = time.time()
                heartbeat("scanning", "идёт скан…")
                try:
                    scan_once(cfg)
                except Exception as e:  # noqa
                    db.log("error", f"Ошибка скана: {e}")
                    heartbeat("error", str(e))
            else:
                heartbeat("running", "ожидание следующего скана")
        except KeyboardInterrupt:
            raise
        except Exception:
            print(traceback.format_exc(), flush=True)
            time.sleep(5)
        time.sleep(3)


if __name__ == "__main__":
    main()
