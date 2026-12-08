"""Конфигурация: консервативные значения по умолчанию (проверены Purged Walk-Forward + Holdout) + переопределение из таблицы settings."""
import os

DEFAULTS = {
    # --- управление ---
    "bot_enabled": True,
    "scan_interval_sec": 60,
    "deep_top_n": 25,
    # --- Telegram ---
    "telegram_enabled": True,
    "telegram_token": "",
    "telegram_chat_id": "",
    "notify_updates": True,
    # --- прокси ---
    "proxy_mode": "direct_first",
    "proxy_free_enabled": True,
    "proxy_manual": "",
    "proxy_for_bybit": True,
    # --- фильтр микрокапов ---
    "min_turnover_usd": 300_000,
    "max_turnover_usd": 30_000_000,
    "min_oi_usd": 150_000,
    "blacklist": "BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,BNBUSDT,DOGEUSDT,USDCUSDT",
    "whitelist": "",
    # --- «пережатая толпа» (консервативный Walk-Forward профиль wf_v6) ---
    "funding_min_pct": 0.04,
    "funding_strong_pct": 0.25,
    "oi_change_min_pct": 5.0,
    "oi_strong_pct": 20.0,
    "ls_strong_skew": 0.15,
    "oi_turnover_strong": 0.55,
    "ext_min_pct": 5.0,
    "min_score": 68,
    "watch_score": 45,
    "require_oi_drop": True,        # подтверждение начала разгрузки OI на 15м
    # --- вход / выход (без узких стопов и без завышенного TP1) ---
    "allow_long": True,
    "allow_short": True,
    "max_drop_atr": 2.5,
    "sl_atr_buffer": 0.5,
    "min_sl_pct": 2.8,
    "max_sl_pct": 12.0,
    "tp1_r": 1.3,
    "tp2_r": 2.2,
    "tp3_r": 3.8,
    "tp1_share": 45,
    "tp2_share": 35,
    "signal_ttl_hours": 16,
    # --- трейлинг и time-cut ---
    "use_trailing": True,
    "trail_atr_mult": 1.9,
    "early_time_exit_hours": 4,
    "early_time_min_r": 0.4,
    # --- риск ---
    "deposit_usd": 1000,
    "risk_pct": 1.0,
    "max_leverage": 10,
    "fee_pct": 0.11,
    "max_open": 5,
    "cooldown_min": 480,
    "max_signals_per_scan": 2,
}


def load_env():
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, ".env"), os.path.join(here, "..", ".env")):
        if os.path.exists(p):
            for line in open(p, encoding="utf-8"):
                line = line.strip()
                if line.startswith("DATABASE_URL="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return "postgresql://postgres:postgres@127.0.0.1:5432/app_db"


DATABASE_URL = load_env()


def csv_set(s):
    return {x.strip().upper() for x in str(s or "").replace("\n", ",").split(",") if x.strip()}
