"""Публичный API Bybit v5 (linear perpetual) с обходом блокировок через прокси."""
import time

import requests

from proxy import as_requests

BASES = ["https://api.bybit.com", "https://api.bytick.com"]


class BybitError(Exception):
    pass


class Bybit:
    def __init__(self, pool, log=print):
        self.pool = pool
        self.log = log
        self.mode = "direct_first"
        self.use_proxy = True
        self.direct_ok = None       # None - не проверяли
        self.direct_checked = 0
        self.route = "direct"
        self.sticky = None          # текущий рабочий прокси (держимся за него, пока не сломается)

    def configure(self, cfg):
        self.mode = cfg.get("proxy_mode", "direct_first")
        self.use_proxy = bool(cfg.get("proxy_for_bybit", True)) and self.mode != "direct_only"

    def _pick(self):
        if self.mode == "direct_only" or not self.use_proxy:
            return None
        if self.mode == "direct_first":
            if self.direct_ok is None or (self.direct_ok is False and time.time() - self.direct_checked > 600):
                return None  # (пере)проверяем прямой доступ
            if self.direct_ok:
                return None
        sticky = self.sticky
        if sticky and sticky in self.pool.bybit:
            return sticky
        self.sticky = self.pool.get("bybit")
        return self.sticky or "NONE"

    def get(self, path, params=None):
        last = None
        for attempt in range(8):
            proxy = self._pick()
            if proxy == "NONE":
                last = BybitError("нет рабочих прокси для Bybit")
                time.sleep(1)
                continue
            base = BASES[attempt % 2] if proxy is None else BASES[0]
            try:
                r = requests.get(base + path, params=params, proxies=as_requests(proxy), timeout=(8, 25 if "tickers" in path else 15))
                if r.status_code == 200:
                    j = r.json()
                    if j.get("retCode") == 0:
                        if proxy is None and self.mode == "direct_first":
                            self.direct_ok, self.direct_checked = True, time.time()
                        self.route = proxy or "direct"
                        return j["result"]
                    if j.get("retCode") == 10006:
                        time.sleep(1.5)
                        continue
                    raise BybitError(f"retCode={j.get('retCode')} {j.get('retMsg')}")
                raise BybitError(f"HTTP {r.status_code}")
            except Exception as e:  # noqa
                last = e
                if proxy is None:
                    if self.mode == "direct_first" and self.use_proxy:
                        self.direct_ok, self.direct_checked = False, time.time()
                else:
                    self.pool.bad("bybit", proxy)
                    if self.sticky == proxy:
                        self.sticky = None
        raise BybitError(str(last))

    # ---- методы ----
    def tickers(self):
        return self.get("/v5/market/tickers", {"category": "linear"})["list"]

    def open_interest(self, symbol, interval="15min", limit=17):
        """Список OI, от новых к старым."""
        res = self.get("/v5/market/open-interest",
                       {"category": "linear", "symbol": symbol, "intervalTime": interval, "limit": limit})
        return [float(x["openInterest"]) for x in res["list"]]

    def ls_ratio(self, symbol, period="1h"):
        res = self.get("/v5/market/account-ratio",
                       {"category": "linear", "symbol": symbol, "period": period, "limit": 1})
        lst = res.get("list") or []
        return float(lst[0]["buyRatio"]) if lst else None

    def klines(self, symbol, interval="15", limit=100):
        """Свечи в хронологическом порядке: [ts_ms, o, h, l, c, vol]; последняя может быть незакрытой."""
        res = self.get("/v5/market/kline",
                       {"category": "linear", "symbol": symbol, "interval": interval, "limit": limit})
        out = [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5])] for x in res["list"]]
        out.reverse()
        return out

    def klines_history(self, symbol, interval="15", start_ms=None, end_ms=None, max_bars=3000):
        """Пагинированная выгрузка исторических свечей в хронологическом порядке."""
        by_ts = {}
        cur_end = int(end_ms) if end_ms else int(time.time() * 1000)
        step_limit = 1000
        while len(by_ts) < max_bars:
            params = {"category": "linear", "symbol": symbol, "interval": str(interval), "limit": step_limit, "end": cur_end}
            if start_ms:
                params["start"] = int(start_ms)
            res = self.get("/v5/market/kline", params)
            lst = res.get("list") or []
            if not lst:
                break
            oldest = None
            for x in lst:
                ts = int(x[0])
                # x[6] = turnover (quote volume USD) в Bybit v5
                turnover = float(x[6]) if len(x) > 6 else float(x[5]) * float(x[4])
                by_ts[ts] = [ts, float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5]), turnover]
                if oldest is None or ts < oldest:
                    oldest = ts
            if len(lst) < step_limit or oldest is None:
                break
            if start_ms and oldest <= int(start_ms):
                break
            cur_end = oldest - 1
        out = [by_ts[k] for k in sorted(by_ts)]
        return out[-max_bars:]

    def open_interest_history(self, symbol, interval="15min", start_ms=None, end_ms=None, max_points=3000):
        """Пагинированная история Open Interest: список (ts_ms, oi) в хронологическом порядке."""
        by_ts = {}
        cur_end = int(end_ms) if end_ms else int(time.time() * 1000)
        cursor = None
        while len(by_ts) < max_points:
            params = {"category": "linear", "symbol": symbol, "intervalTime": interval, "limit": 200, "endTime": cur_end}
            if start_ms:
                params["startTime"] = int(start_ms)
            if cursor:
                params["cursor"] = cursor
            res = self.get("/v5/market/open-interest", params)
            lst = res.get("list") or []
            if not lst:
                break
            oldest = None
            for x in lst:
                ts = int(x["timestamp"])
                by_ts[ts] = float(x["openInterest"])
                if oldest is None or ts < oldest:
                    oldest = ts
            next_cursor = res.get("nextPageCursor")
            if next_cursor and next_cursor != cursor:
                cursor = next_cursor
            elif oldest and len(lst) >= 200:
                cursor = None
                cur_end = oldest - 1
            else:
                break
            if start_ms and oldest and oldest <= int(start_ms):
                break
        return [(ts, by_ts[ts]) for ts in sorted(by_ts)][-max_points:]

    def funding_history(self, symbol, start_ms=None, end_ms=None, max_points=500):
        """Пагинированная история ставок финансирования: список (ts_ms, rate_pct) по возрастанию времени."""
        by_ts = {}
        cur_end = int(end_ms) if end_ms else int(time.time() * 1000)
        while len(by_ts) < max_points:
            params = {"category": "linear", "symbol": symbol, "limit": 200, "endTime": cur_end}
            if start_ms:
                params["startTime"] = int(start_ms)
            res = self.get("/v5/market/funding/history", params)
            lst = res.get("list") or []
            if not lst:
                break
            oldest = None
            for x in lst:
                ts = int(x["fundingRateTimestamp"])
                by_ts[ts] = float(x["fundingRate"]) * 100.0
                if oldest is None or ts < oldest:
                    oldest = ts
            if len(lst) < 200 or oldest is None:
                break
            if start_ms and oldest <= int(start_ms):
                break
            cur_end = oldest - 1
        return [(ts, by_ts[ts]) for ts in sorted(by_ts)][-max_points:]

    def ls_ratio_history(self, symbol, period="1h", start_ms=None, end_ms=None, max_points=1000):
        """История соотношения buy/sell аккаунтов: список (ts_ms, buy_ratio) по возрастанию времени."""
        by_ts = {}
        cursor = None
        while len(by_ts) < max_points:
            params = {"category": "linear", "symbol": symbol, "period": period, "limit": 500}
            if start_ms:
                params["startTime"] = int(start_ms)
            if end_ms:
                params["endTime"] = int(end_ms)
            if cursor:
                params["cursor"] = cursor
            res = self.get("/v5/market/account-ratio", params)
            lst = res.get("list") or []
            if not lst:
                break
            for x in lst:
                ts = int(x["timestamp"])
                by_ts[ts] = float(x["buyRatio"])
            next_cursor = res.get("nextPageCursor")
            if not next_cursor or next_cursor == cursor or len(lst) < 500:
                break
            cursor = next_cursor
        return [(ts, by_ts[ts]) for ts in sorted(by_ts)][-max_points:]
