"""Отправка сообщений в Telegram: напрямую и/или через бесплатные прокси с ротацией."""
import html
import time

import requests

from proxy import as_requests


class Telegram:
    def __init__(self, pool, log=print):
        self.pool = pool
        self.log = log
        self.cfg = {}
        self.last_ok = None

    def configure(self, cfg):
        self.cfg = cfg

    def enabled(self):
        return bool(self.cfg.get("telegram_enabled") and self.cfg.get("telegram_token")
                    and self.cfg.get("telegram_chat_id"))

    def _post(self, chat_id, text, proxy):
        url = f"https://api.telegram.org/bot{self.cfg['telegram_token']}/sendMessage"
        r = requests.post(url, data={"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                     "disable_web_page_preview": "true"},
                          proxies=as_requests(proxy), timeout=12)
        if r.status_code == 200:
            return True
        if r.status_code in (400, 401, 403, 404):  # проблема в токене/чате, ротация не поможет
            raise ValueError(f"Telegram: {r.status_code} {r.text[:150]}")
        raise RuntimeError(f"HTTP {r.status_code}")

    def send(self, text):
        if not self.enabled():
            return False
        token = self.cfg["telegram_token"]
        mode = self.cfg.get("proxy_mode", "direct_first")
        chats = [c.strip() for c in str(self.cfg["telegram_chat_id"]).split(",") if c.strip()]
        ok_all = True
        for chat in chats:
            sent = False
            routes = []
            if mode in ("direct_first", "direct_only"):
                routes.append(None)
            if mode != "direct_only":
                routes += ["PROXY"] * 8
            for route in routes:
                proxy = None
                if route == "PROXY":
                    proxy = self.pool.get("tg", token=token)
                    if not proxy:
                        time.sleep(1)
                        continue
                try:
                    if self._post(chat, text, proxy):
                        sent = True
                        self.last_ok = True
                        if proxy:
                            self.log(f"Telegram отправлен через прокси {proxy}")
                        break
                except ValueError as e:
                    self.log(str(e))
                    self.last_ok = False
                    return False
                except Exception:
                    if proxy:
                        self.pool.bad("tg", proxy)
            ok_all = ok_all and sent
        if not ok_all:
            self.last_ok = False
            self.log("Не удалось отправить сообщение в Telegram")
        return ok_all


def fmt(x):
    x = float(x)
    if x == 0:
        return "0"
    if abs(x) >= 100:
        return f"{x:.2f}"
    if abs(x) >= 1:
        return f"{x:.4f}"
    return f"{x:.6g}" if abs(x) >= 0.0001 else f"{x:.8f}"


def signal_text(tr, cfg):
    e = html.escape
    icon = "🔴" if tr["side"] == "SHORT" else "🟢"
    sl_pct = abs(tr["sl"] - tr["entry"]) / tr["entry"] * 100
    lines = [
        f"{icon} <b>{tr['side']} #{e(tr['symbol'])}</b> · Bybit Perp",
        f"Score: <b>{tr['score']:.0f}/100</b> · стратегия «Пережатая толпа»",
        "",
        f"Вход: <code>{fmt(tr['entry'])}</code>",
        f"Стоп: <code>{fmt(tr['sl'])}</code> (−{sl_pct:.2f}%)",
        f"TP1: <code>{fmt(tr['tp1'])}</code> ({cfg['tp1_share']}%, затем стоп в БУ)",
        f"TP2: <code>{fmt(tr['tp2'])}</code> ({cfg['tp2_share']}%)",
        f"TP3: <code>{fmt(tr['tp3'])}</code> ({100 - cfg['tp1_share'] - cfg['tp2_share']}%)",
        "",
        f"Размер: ${tr['sizeUsdt']:.0f} · плечо ~{tr['leverage']}x · риск ${tr['riskUsdt']:.2f} "
        f"({cfg['risk_pct']}% депозита)",
        f"<i>{e(tr['reasons'])}</i>",
    ]
    return "\n".join(lines)
