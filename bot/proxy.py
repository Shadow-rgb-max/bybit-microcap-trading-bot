"""Пул бесплатных прокси: сбор из открытых списков, проверка на Telegram и Bybit."""
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

SOURCES = [
    ("http", "https://api.proxyscrape.com/v2/?request=getproxies&protocol=http&timeout=8000&country=all&ssl=all&anonymity=all"),
    ("http", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt"),
    ("http", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt"),
    ("http", "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/https.txt"),
    ("socks5", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt"),
    ("socks5", "https://raw.githubusercontent.com/hookzof/socks5_list/master/proxy.txt"),
]

TG_TEST = "https://api.telegram.org/"
BYBIT_TEST = "https://api.bybit.com/v5/market/time"


def as_requests(proxy):
    return {"http": proxy, "https": proxy} if proxy else None


def normalize(line, scheme="http"):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "://" in line:
        return line
    if ":" in line and line.replace(".", "").replace(":", "").isdigit():
        return f"{scheme}://{line}"
    return None


class ProxyPool:
    def __init__(self, log=print):
        self.log = log
        self.lock = threading.RLock()
        self.refresh_lock = threading.Lock()
        self.tg = []
        self.bybit = []
        self._raw = []
        self._raw_at = 0
        self.manual = []
        self.free_enabled = True

    def configure(self, cfg):
        self.free_enabled = bool(cfg.get("proxy_free_enabled", True))
        manual = []
        for line in str(cfg.get("proxy_manual", "")).splitlines():
            p = normalize(line)
            if p:
                manual.append(p)
        self.manual = manual

    # ---- сбор ----
    def _fetch_raw(self):
        if time.time() - self._raw_at < 900 and self._raw:
            return self._raw
        found = []
        for scheme, url in SOURCES:
            try:
                r = requests.get(url, timeout=12)
                if r.status_code == 200:
                    n = 0
                    for line in r.text.splitlines():
                        p = normalize(line, scheme)
                        if p:
                            found.append(p)
                            n += 1
                    self.log(f"Прокси-источник {url.split('/')[2]}: {n}")
            except Exception:
                continue
        found = list(dict.fromkeys(found))
        random.shuffle(found)
        self._raw = found
        self._raw_at = time.time()
        return found

    def _check(self, proxy, kind, token=""):
        try:
            if kind == "tg":
                url = f"https://api.telegram.org/bot{token}/getMe" if token else TG_TEST
                r = requests.get(url, proxies=as_requests(proxy), timeout=7)
                return r.status_code < 500 and (r.status_code != 403)
            t0 = time.time()
            r = requests.get(BYBIT_TEST, proxies=as_requests(proxy), timeout=7)
            return r.status_code == 200 and r.json().get("retCode") == 0 and time.time() - t0 < 5
        except Exception:
            return False

    def refresh(self, kind, want=6, sample=400, token=""):
        """Найти рабочие прокси (kind: 'tg' | 'bybit'). Ручные проверяются первыми."""
        candidates = list(self.manual)
        if self.free_enabled:
            candidates += self._fetch_raw()[:sample]
        candidates = list(dict.fromkeys(candidates))
        good = []
        if not candidates:
            return good
        ex = ThreadPoolExecutor(max_workers=60)
        futs = {ex.submit(self._check, p, kind, token): p for p in candidates}
        try:
            for f in as_completed(futs, timeout=60):
                if f.result():
                    good.append(futs[f])
                    if len(good) >= want:
                        break
        except Exception:
            pass
        ex.shutdown(wait=False, cancel_futures=True)
        with self.lock:
            lst = self.tg if kind == "tg" else self.bybit
            for p in good:
                if p not in lst:
                    lst.append(p)
        self.log(f"Рабочих прокси для {kind}: +{len(good)} (проверено до {len(candidates)})")
        return good

    def get(self, kind, token=""):
        lst = self.tg if kind == "tg" else self.bybit
        with self.lock:
            if lst:
                return random.choice(lst)
        with self.refresh_lock:          # один поток обновляет, остальные ждут
            with self.lock:
                if lst:
                    return random.choice(lst)
            got = self.refresh(kind, token=token, want=8)
            return got[0] if got else None

    def bad(self, kind, proxy):
        with self.lock:
            lst = self.tg if kind == "tg" else self.bybit
            if proxy in lst:
                lst.remove(proxy)
