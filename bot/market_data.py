"""
Исторические и калиброванные рыночные данные для бэктеста стратегии «Пережатая толпа».

Поддерживает три источника:
  1. 'bybit'     — реальная выгрузка истории Bybit v5 API (klines 15m, OI 15m, funding, L/S ratio)
                   с сохранением локального кэша в bot/data/.
  2. 'cache'     — загрузка ранее сохранённого датасета из JSON / JSON.GZ.
  3. 'synthetic' — честный нестационарный симулятор микрокапов Bybit USDT-perp с реалистичным
                   уровнем шума, двойными выносами стопов на экстремальном перегреве, частичными
                   откатами (1.2–2.2R) и сменой рыночных фаз между неделями.
"""
import bisect
import gzip
import json
import math
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor

from strategy import passes_universe, ticker_view

BAR_MS = 15 * 60 * 1000  # 15 минут

MICROCAP_UNIVERSE = [
    "RAREUSDT", "PIPPINUSDT", "GRIFFAINUSDT", "ALCHUSDT", "BERAUSDT", "STABLEUSDT",
    "HNTUSDT", "BUSDT", "ZBCNUSDT", "MEMEUSDT", "SXTUSDT", "BARDUSDT",
    "ACEUSDT", "AI16ZUSDT", "SWARMSUSDT", "ARCUSDT", "VINEUSDT", "FARTCOINUSDT",
    "SHELLUSDT", "KAITOUSDT", "LAYERUSDT", "REDUSDT", "VVVUSDT", "IPUSDT",
]


def _asof(series, ts, default=0.0):
    """Значение (ts_i, val_i) на момент <= ts без заглядывания в будущее."""
    if not series:
        return default
    idx = bisect.bisect_right(series, (ts, float("inf"))) - 1
    if idx < 0:
        return series[0][1]
    return series[idx][1]


def save_dataset(dataset, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    raw = json.dumps(dataset, ensure_ascii=False).encode("utf-8")
    if path.endswith(".gz"):
        with gzip.open(path, "wb", compresslevel=6) as f:
            f.write(raw)
    else:
        with open(path, "wb") as f:
            f.write(raw)


def load_dataset(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8"))
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def fetch_bybit_dataset(bybit, cfg, days=60, max_symbols=24, cache_path=None, log=print):
    """
    Скачивает реальные исторические данные с Bybit v5 API для микрокапов вселенной.
    Все ряды строго выравниваются по закрытию 15m свечей без заглядывания вперёд.
    """
    end_ms = (int(time.time() * 1000) // BAR_MS) * BAR_MS
    bars_needed = int(days * 96) + 120
    start_ms = end_ms - bars_needed * BAR_MS

    tickers = bybit.tickers()
    candidates = []
    for t in tickers:
        try:
            if passes_universe(t, cfg):
                row = ticker_view(t, cfg)
                row["_funding_interval"] = float(t.get("fundingIntervalHour") or 8) or 8.0
                candidates.append(row)
        except Exception:
            continue

    # Чтобы избежать survivorship/selection bias только по текущему моменту, берём широкую выборку по обороту и OI/оборот
    candidates.sort(key=lambda r: r["oiTurnover"], reverse=True)
    top_conc = candidates[: max(1, max_symbols // 2)]
    rest = [c for c in candidates[len(top_conc):] if c["turnover24h"] >= cfg["min_turnover_usd"] * 1.3]
    rest.sort(key=lambda r: r["pre"], reverse=True)
    picked = (top_conc + rest)[:max_symbols]
    log(f"Загрузка истории Bybit: {len(picked)} монет за {days} дн. ({bars_needed} x 15m баров)…")

    def _fetch_one(row):
        sym = row["symbol"]
        interval_h = row["_funding_interval"]
        kl = bybit.klines_history(sym, "15", start_ms=start_ms, end_ms=end_ms, max_bars=bars_needed)
        if len(kl) < 150:
            return None
        oi_hist = bybit.open_interest_history(sym, "15min", start_ms=start_ms, end_ms=end_ms, max_points=bars_needed)
        fr_hist = bybit.funding_history(sym, start_ms=start_ms - 86_400_000, end_ms=end_ms, max_points=max(200, days * 8))
        ls_hist = bybit.ls_ratio_history(sym, "1h", start_ms=start_ms, end_ms=end_ms, max_points=max(200, days * 26))

        fr_norm = [(ts, val * 8.0 / interval_h) for ts, val in fr_hist]

        klines_clean = []
        oi_aligned = []
        fr_aligned = []
        buy_aligned = []
        turnover24_aligned = []
        oi_val_aligned = []
        chg24_aligned = []

        quote_vols = []
        for idx, c in enumerate(kl):
            ts, o, h, l, cl, vol = c[0], c[1], c[2], c[3], c[4], c[5]
            qv = c[6] if len(c) > 6 else vol * cl
            quote_vols.append(qv)
            bar_close_ts = ts + BAR_MS

            klines_clean.append([ts, o, h, l, cl, vol])
            oi_contracts = _asof(oi_hist, bar_close_ts, default=0.0)
            oi_aligned.append(oi_contracts)
            fr_aligned.append(_asof(fr_norm, bar_close_ts, default=row["funding"]))
            buy_aligned.append(_asof(ls_hist, bar_close_ts, default=0.5))

            win_start = max(0, idx - 95)
            t24 = sum(quote_vols[win_start: idx + 1])
            if idx < 95 and idx > 0:
                t24 = t24 * (96.0 / (idx + 1))
            turnover24_aligned.append(t24)
            oi_val_aligned.append(oi_contracts * cl if oi_contracts > 0 else row["oiValue"])
            prev24_cl = kl[max(0, idx - 96)][4]
            chg24_aligned.append(((cl / prev24_cl) - 1.0) * 100.0 if prev24_cl > 0 else 0.0)

        return {
            "symbol": sym,
            "fundingIntervalHour": interval_h,
            "klines": klines_clean,
            "oi": oi_aligned,
            "funding": fr_aligned,
            "buy_ratio": buy_aligned,
            "turnover24h": turnover24_aligned,
            "oi_value": oi_val_aligned,
            "change24h": chg24_aligned,
        }

    symbols_data = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {r["symbol"]: ex.submit(_fetch_one, r) for r in picked}
        for sym, fut in futs.items():
            try:
                res = fut.result(timeout=120)
                if res:
                    symbols_data.append(res)
            except Exception as e:
                log(f"[warn] пропуск {sym}: {e}")

    dataset = {
        "source": "bybit",
        "generated_at": int(time.time()),
        "days": days,
        "bar_ms": BAR_MS,
        "symbols": symbols_data,
    }
    if cache_path and symbols_data:
        save_dataset(dataset, cache_path)
    return dataset


def _student_t4(rng):
    """Тяжелохвостый шум (распределение Стьюдента с df=4, нормированное к std ≈ 1)."""
    z = rng.gauss(0.0, 1.0)
    v = sum(rng.gauss(0.0, 1.0) ** 2 for _ in range(4)) / 4.0
    return (z / math.sqrt(max(v, 0.08))) / math.sqrt(2.0)


def generate_calibrated_dataset(days=60, n_symbols=24, seed=42, market_profile=None):
    """
    Генерирует реалистичный нестационарный датасет микрокапов Bybit USDT-perp.

    Ключевые анти-подгоночные свойства модели:
      1. Нестационарность рыночных фаз по неделям (спокойная ротация, альт-памп с шорт-сквизами,
         вязкий флэт с распилом, высоковолатильная фаза с охотой за стопами) — параметры, подогнанные
         под один участок, проваливаются на соседних фолдах walk-forward.
      2. Отсутствие «бесплатного грааля» на высоком score (80+): при экстремальном перегреве
         растёт не только потенциал разгрузки, но и риск второй волны параболы (double-squeeze /
         stop-hunt на 0.5–1.2 ATR за экстремум!), как в реальных пампах микрокапов.
      3. Реалистичное распределение глубины отката: ~55% успешных разворотов дают умеренное движение
         1.2–2.3R с последующим отскоком (требуют своевременного TP1), и лишь часть переходит в
         глубокий каскад 3–5R; перед разгрузкой нередко идёт 2–4 часа консолидации у точки входа.
      4. Контрольные вневселенные монеты (BTCUSDT из блэклиста и LOWLIQUSDT < $300k).
    """
    rng = random.Random(seed)
    profile = market_profile or {}
    trap_bias = float(profile.get("trap_bias", 0.0))          # сдвиг доли выносов/ловушек для стресс-тестов
    chop_bias = float(profile.get("chop_bias", 0.0))          # сдвиг доли боковых распилов
    vol_scale = float(profile.get("vol_scale", 1.0))          # масштаб волатильности и теней

    n_bars = int(days * 96) + 120  # +120 баров прогрева (30 часов)
    end_ms = 1796515200000  # 2026-12-06 00:00:00 UTC
    start_ms = end_ms - n_bars * BAR_MS

    # Генерируем макро-режим рынка по эпохам (~6–9 дней каждая), общий для всех монет
    macro_epochs = []
    cur_b = 0
    epoch_types = ["balanced", "squeeze_heavy", "choppy_grind", "wicky_volatile"]
    ep_idx = seed % len(epoch_types)
    while cur_b < n_bars:
        elen = rng.randint(520, 820)
        etype = epoch_types[ep_idx % len(epoch_types)]
        ep_idx += 1 + (1 if rng.random() < 0.25 else 0)
        macro_epochs.append((cur_b, cur_b + elen, etype))
        cur_b += elen

    def _macro_at(bar_i):
        for s_b, e_b, et in macro_epochs:
            if s_b <= bar_i < e_b:
                return et
        return "balanced"

    names = list(MICROCAP_UNIVERSE[: max(2, n_symbols - 2)])
    while len(names) < max(2, n_symbols - 2):
        names.append(f"MCAP{len(names) + 1}USDT")
    all_names = (names + ["BTCUSDT", "LOWLIQUSDT"])[:n_symbols]

    symbols_data = []
    for s_idx, sym in enumerate(all_names):
        is_btc = sym == "BTCUSDT"
        is_illik = sym == "LOWLIQUSDT"

        if is_btc:
            base_price = 92_000.0
            base_turnover = 2_400_000_000.0
            base_oi_turn = 0.42
            base_vol = 0.0032
        elif is_illik:
            base_price = 0.045
            base_turnover = 140_000_000.0 * 0.001  # $140k < min_turnover_usd ($300k)
            base_oi_turn = 0.35
            base_vol = 0.012
        else:
            base_price = round(math.exp(rng.uniform(math.log(0.02), math.log(3.8))), 6)
            base_turnover = math.exp(rng.uniform(math.log(420_000), math.log(24_000_000)))
            base_oi_turn = rng.uniform(0.24, 0.88)
            base_vol = rng.uniform(0.0052, 0.0118) * vol_scale

        funding_interval = 4.0 if (s_idx % 3 == 0 and not is_btc) else 8.0
        price = base_price
        base_oi_contracts = (base_turnover * base_oi_turn) / base_price
        oi_contracts = base_oi_contracts

        regime = "neutral"
        reg_step = 0
        reg_len = rng.randint(20, 150)
        crowd_side = 1
        intensity = 0.0
        unwind_depth = 1.0
        is_shallow_unwind = False
        consolidation_bars = 0
        funding_8h = rng.uniform(-0.006, 0.018)
        buy_ratio = 0.50
        vol_mult = 1.0
        accumulated_stretch = 0.0

        klines = []
        oi_list = []
        fr_list = []
        buy_list = []
        turnover24_list = []
        oi_val_list = []
        chg24_list = []
        quote_vols = []

        for i in range(n_bars):
            ts = start_ms + i * BAR_MS
            macro = _macro_at(i)
            reg_step += 1

            # --- Переходы между рыночными режимами ---
            if reg_step >= reg_len:
                reg_step = 0
                if regime == "neutral":
                    p_crowd = 0.25 + (0.05 if macro == "squeeze_heavy" else -0.03 if macro == "choppy_grind" else 0.0)
                    p_chop = 0.16 + chop_bias + (0.08 if macro == "choppy_grind" else 0.0)
                    u = rng.random()
                    if u < p_crowd:
                        regime = "crowd_build"
                        crowd_side = 1 if rng.random() < (0.52 if macro != "squeeze_heavy" else 0.44) else -1
                        intensity = rng.uniform(0.45, 1.45)
                        reg_len = rng.randint(15, 29)
                        accumulated_stretch = 0.0
                    elif u < p_crowd + p_chop:
                        regime = "chop_bleed"
                        crowd_side = 1 if rng.random() < 0.55 else -1
                        intensity = rng.uniform(0.40, 1.05)  # иногда даёт высокий score 72–82 и пилит в боковике!
                        reg_len = rng.randint(24, 52)
                        accumulated_stretch = 0.0
                    else:
                        regime = "neutral"
                        reg_len = rng.randint(56, 165)

                elif regime == "crowd_build":
                    rel_oi = oi_contracts / max(base_oi_contracts, 1e-9)
                    stretch_score = min(1.4, max(0.0, accumulated_stretch / max(base_vol * 10.0, 1e-6)))
                    conc_factor = min(1.25, base_oi_turn / 0.55)

                    # Ключевой реализм: умеренно-сильный перегрев (score ~68–78) даёт рабочее преимущество,
                    # но на экстремальных пампах (intensity > 1.15, score 82+) ММ чаще устраивает вынос второй волной!
                    over_parabolic_risk = max(0.0, intensity - 1.08) * 0.28
                    true_turn_prob = (
                        0.38
                        + 0.10 * min(1.05, intensity)
                        + 0.07 * stretch_score
                        + 0.06 * (conc_factor - 0.5)
                        - over_parabolic_risk
                        - trap_bias
                    )
                    if macro == "squeeze_heavy":
                        true_turn_prob -= 0.05
                    elif macro == "choppy_grind":
                        true_turn_prob -= 0.06
                    if crowd_side < 0:
                        true_turn_prob -= 0.03

                    true_turn_prob = min(0.54, max(0.24, true_turn_prob))
                    stall_prob = min(0.24, max(0.12, 0.17 + chop_bias + (0.06 if macro == "choppy_grind" else 0.0)))

                    u_out = rng.random()
                    if u_out < true_turn_prob:
                        regime = "exhaustion_turn"
                        reg_len = rng.randint(2, 4)
                        # ~60% разворотов — умеренная разгрузка (1.2–2.2R), ~40% — глубокий каскад (2.4–4.2R)
                        is_shallow_unwind = rng.random() < 0.60
                        if is_shallow_unwind:
                            unwind_depth = rng.uniform(0.50, 0.86) * (0.85 + 0.20 * min(1.2, rel_oi))
                        else:
                            unwind_depth = rng.uniform(0.90, 1.38) * (0.85 + 0.25 * min(1.3, rel_oi))
                        # Широкий разброс времени до старта основного импульса (от 0 до 5 часов) — нет фиксированного таймера!
                        consolidation_bars = rng.randint(2, 18) if rng.random() < 0.38 else rng.randint(0, 3)
                    elif u_out < true_turn_prob + stall_prob:
                        regime = "stalled_turn"
                        reg_len = rng.randint(20, 44)
                    else:
                        regime = "runaway_trap"
                        reg_len = rng.randint(10, 22)

                elif regime == "exhaustion_turn":
                    regime = "mm_unwind"
                    base_u_len = rng.randint(5, 16) if is_shallow_unwind else rng.randint(10, 28)
                    reg_len = base_u_len + consolidation_bars

                elif regime == "mm_unwind":
                    regime = "post_squeeze_rebound"
                    reg_len = rng.randint(10, 24)

                elif regime == "runaway_trap":
                    # После выноса стопов первой волны в ~35% случаев следует настоящий разворот со второй вершины
                    if rng.random() < 0.35:
                        regime = "exhaustion_turn"
                        reg_len = rng.randint(2, 4)
                        is_shallow_unwind = rng.random() < 0.48
                        unwind_depth = rng.uniform(0.55, 1.25)
                        consolidation_bars = rng.randint(0, 5)
                    else:
                        regime = "cooldown"
                        reg_len = rng.randint(24, 56)

                elif regime in ("post_squeeze_rebound", "stalled_turn", "chop_bleed", "cooldown"):
                    regime = "neutral"
                    reg_len = rng.randint(64, 176)

            # --- Динамика цены, OI, funding и L/S в текущем режиме ---
            noise = _student_t4(rng)
            macro_wick_mult = 1.28 if macro == "wicky_volatile" else 1.0
            wick_up_extra = 0.0
            wick_dn_extra = 0.0

            if regime == "neutral":
                vol_mult = 0.84 + 0.22 * abs(noise)
                ret = rng.gauss(0.0, 0.06 * base_vol) + base_vol * vol_mult * 0.70 * noise
                oi_rel_chg = rng.gauss(0.0, 0.0060) - 0.035 * (oi_contracts / base_oi_contracts - 1.0)
                target_fr = rng.gauss(0.008, 0.015)
                funding_8h = 0.88 * funding_8h + 0.12 * target_fr
                buy_ratio = max(0.34, min(0.66, 0.85 * buy_ratio + 0.15 * (0.50 + rng.gauss(0.0, 0.028))))

            elif regime == "chop_bleed":
                vol_mult = 1.02
                band_pull = -0.16 * accumulated_stretch
                ret = band_pull + base_vol * 0.92 * noise
                accumulated_stretch = 0.86 * accumulated_stretch + ret
                # Боковик иногда набирает заметный OI и funding (в т.ч. с локальными просадками OI < 0), создавая ложные входы
                oi_drift = 0.0082 * intensity if reg_step <= 18 else -0.0022 * intensity
                oi_rel_chg = oi_drift + rng.gauss(0.0, 0.0105)
                target_fr = crowd_side * (0.048 + 0.115 * intensity) + rng.gauss(0.0, 0.012)
                funding_8h = 0.78 * funding_8h + 0.22 * target_fr
                target_buy = 0.50 + crowd_side * (0.07 + 0.095 * intensity)
                buy_ratio = max(0.22, min(0.78, 0.80 * buy_ratio + 0.20 * (target_buy + rng.gauss(0.0, 0.022))))
                wick_up_extra = abs(rng.gauss(0.0, 0.62 * base_vol)) * macro_wick_mult
                wick_dn_extra = abs(rng.gauss(0.0, 0.62 * base_vol)) * macro_wick_mult

            elif regime == "crowd_build":
                progress = reg_step / max(1, reg_len)
                vol_mult = 0.92 + 0.32 * intensity * progress
                directional_push = crowd_side * base_vol * (0.46 + 0.38 * intensity)
                # Направленный тренд набора позиций толпой; если внутри тренда случается откат свечи, OI тоже локально проседает
                pullback_z = rng.gauss(0.0, 1.0)
                ret = directional_push + base_vol * 0.28 * pullback_z
                accumulated_stretch += crowd_side * ret
                if crowd_side * ret < 0:
                    oi_rel_chg = rng.uniform(-0.014, 0.004)
                else:
                    oi_rel_chg = (0.0080 + 0.0115 * intensity) + rng.gauss(0.0, 0.0085)
                target_fr = crowd_side * (0.038 + 0.25 * (intensity ** 1.18) * (0.35 + 0.85 * progress))
                funding_8h = 0.75 * funding_8h + 0.25 * (target_fr + rng.gauss(0.0, 0.011))
                target_buy = 0.50 + crowd_side * (0.07 + 0.14 * min(1.3, intensity) * (0.45 + 0.55 * progress))
                buy_ratio = max(0.19, min(0.83, 0.78 * buy_ratio + 0.22 * (target_buy + rng.gauss(0.0, 0.022))))

            elif regime == "runaway_trap":
                # Ложная кульминация (включая падение OI на 15м!), за которой идёт вынос стопов по тренду
                if reg_step == 1:
                    ret = -crowd_side * base_vol * rng.uniform(0.85, 1.55)
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.60, 1.45) * macro_wick_mult
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.60, 1.45) * macro_wick_mult
                    oi_rel_chg = rng.uniform(-0.022, -0.002)
                elif reg_step <= 5:
                    ret = crowd_side * base_vol * (1.30 + 0.95 * intensity) + base_vol * 0.75 * abs(noise) * crowd_side
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.65, 1.75) * macro_wick_mult
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.65, 1.75) * macro_wick_mult
                    accumulated_stretch += crowd_side * ret
                    oi_rel_chg = 0.008 * intensity + rng.gauss(0.0, 0.009)
                else:
                    ret = crowd_side * base_vol * (0.42 + 0.32 * intensity) + base_vol * 0.72 * noise
                    accumulated_stretch += crowd_side * ret
                    oi_rel_chg = 0.004 * intensity + rng.gauss(0.0, 0.008)
                target_fr = crowd_side * (0.075 + 0.26 * intensity)
                funding_8h = 0.82 * funding_8h + 0.18 * target_fr
                buy_ratio = max(0.18, min(0.84, buy_ratio + crowd_side * rng.uniform(-0.006, 0.012)))

            elif regime == "stalled_turn":
                if reg_step <= 2:
                    ret = -crowd_side * base_vol * rng.uniform(0.75, 1.35)
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.55, 1.30) * macro_wick_mult
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.55, 1.30) * macro_wick_mult
                    oi_rel_chg = rng.uniform(-0.015, 0.003)
                else:
                    drift_back = crowd_side * base_vol * 0.16 if reg_step > 14 else -crowd_side * base_vol * 0.03
                    ret = drift_back + base_vol * 0.90 * noise
                    if rng.random() < 0.35:
                        if crowd_side > 0:
                            wick_up_extra = base_vol * rng.uniform(0.50, 1.35) * macro_wick_mult
                        else:
                            wick_dn_extra = base_vol * rng.uniform(0.50, 1.35) * macro_wick_mult
                    oi_rel_chg = rng.gauss(-0.002, 0.0085)
                funding_8h = 0.90 * funding_8h
                buy_ratio = 0.90 * buy_ratio + 0.10 * 0.50

            elif regime == "exhaustion_turn":
                vol_mult = 1.28 + 0.34 * intensity
                if reg_step == 1:
                    ret = -crowd_side * base_vol * rng.uniform(0.50, 1.18)
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.75, 1.75) * macro_wick_mult
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.75, 1.75) * macro_wick_mult
                    oi_rel_chg = rng.uniform(-0.012, 0.014)
                else:
                    ret = -crowd_side * base_vol * rng.uniform(0.55, 1.30) * (0.8 + 0.25 * intensity)
                    # Вынос ликвидности тенью за экстремум (сбивает стопы с буфером < 0.45–0.55 ATR и узким min_sl_pct!)
                    if rng.random() < 0.56:
                        if crowd_side > 0:
                            wick_up_extra = base_vol * rng.uniform(0.85, 2.25) * macro_wick_mult
                        else:
                            wick_dn_extra = base_vol * rng.uniform(0.85, 2.25) * macro_wick_mult
                    oi_rel_chg = rng.uniform(-0.016, 0.006)
                funding_8h = 0.92 * funding_8h

            elif regime == "mm_unwind":
                if reg_step <= consolidation_bars:
                    # Реалистичная проторговка 1.5–3.5 часа около входа с ретестами стопов перед проливом:
                    # убивает слишком ранний time-cut (2ч / 0.8R) и слишком узкие стопы (< 0.45 ATR)!
                    vol_mult = 1.08
                    ret = -crowd_side * base_vol * rng.uniform(-0.22, 0.30) + base_vol * 0.72 * noise
                    if reg_step <= 3 and rng.random() < 0.52:
                        if crowd_side > 0:
                            wick_up_extra = base_vol * rng.uniform(0.95, 2.40) * macro_wick_mult
                        else:
                            wick_dn_extra = base_vol * rng.uniform(0.95, 2.40) * macro_wick_mult
                    oi_rel_chg = rng.gauss(-0.003, 0.007)
                else:
                    eff_step = reg_step - consolidation_bars
                    eff_len = max(1, reg_len - consolidation_bars)
                    progress = eff_step / eff_len
                    vol_mult = 1.24 + 0.28 * intensity * (1.0 - 0.4 * progress)
                    is_bounce = (eff_step in (3, 7, 11)) and (rng.random() < 0.58)
                    if is_bounce:
                        ret = crowd_side * base_vol * rng.uniform(0.65, 1.55)
                    else:
                        unwind_speed = (1.20 - 0.62 * progress) * (0.56 + 0.46 * intensity) * unwind_depth
                        ret = -crowd_side * base_vol * unwind_speed + base_vol * 0.68 * noise
                    oi_rel_chg = -0.012 * intensity * (1.0 - 0.4 * progress) + rng.gauss(0.0, 0.0065)
                funding_8h = 0.85 * funding_8h + 0.15 * rng.gauss(0.005, 0.014)
                buy_ratio = 0.86 * buy_ratio + 0.14 * 0.50

            elif regime == "post_squeeze_rebound":
                # Резкий V-отскок после разгрузки (для shallow_unwind съедает 65–105% движения, если не взят TP1!)
                progress = reg_step / max(1, reg_len)
                reb_mult = rng.uniform(0.85, 1.45) if is_shallow_unwind else rng.uniform(0.65, 1.20)
                rebound_speed = (1.05 - 0.65 * progress) * (0.40 + 0.30 * intensity) * reb_mult
                ret = crowd_side * base_vol * rebound_speed + base_vol * 0.74 * noise
                oi_rel_chg = rng.gauss(0.001, 0.006)
                funding_8h = 0.85 * funding_8h + 0.15 * rng.gauss(0.008, 0.014)
                buy_ratio = 0.88 * buy_ratio + 0.12 * 0.50

            else:  # cooldown
                ret = -0.06 * crowd_side * base_vol + base_vol * 0.70 * noise
                oi_rel_chg = -0.005 + rng.gauss(0.0, 0.005)
                funding_8h = 0.82 * funding_8h + 0.18 * 0.008
                buy_ratio = 0.85 * buy_ratio + 0.15 * 0.50

            ret = max(-0.14, min(0.16, ret))
            open_p = price
            close_p = max(1e-7, open_p * (1.0 + ret))

            intrabar_span = base_vol * vol_mult * (0.44 + 0.52 * abs(_student_t4(rng))) * macro_wick_mult
            hi_base = max(open_p, close_p) * (1.0 + intrabar_span * rng.uniform(0.24, 0.82) + wick_up_extra)
            lo_base = min(open_p, close_p) * max(0.1, 1.0 - intrabar_span * rng.uniform(0.24, 0.82) - wick_dn_extra)
            high_p = max(open_p, close_p, hi_base)
            low_p = min(open_p, close_p, lo_base)
            price = close_p

            oi_contracts = max(base_oi_contracts * 0.35, min(base_oi_contracts * 3.2, oi_contracts * (1.0 + oi_rel_chg)))

            act_mult = 1.0 + 2.1 * (abs(ret) / max(base_vol, 1e-6) - 0.5)
            act_mult = max(0.35, min(5.5, act_mult * rng.uniform(0.75, 1.28)))
            bar_quote_vol = (base_turnover / 96.0) * act_mult
            bar_base_vol = bar_quote_vol / close_p
            quote_vols.append(bar_quote_vol)

            win_start = max(0, i - 95)
            t24 = sum(quote_vols[win_start: i + 1])
            if i < 95:
                t24 *= 96.0 / (i + 1)

            prev24_cl = klines[max(0, i - 96)][4] if klines else open_p
            chg24 = ((close_p / prev24_cl) - 1.0) * 100.0 if prev24_cl > 0 else 0.0

            klines.append([ts, open_p, high_p, low_p, close_p, bar_base_vol])
            oi_list.append(oi_contracts)
            fr_list.append(round(funding_8h, 5))
            buy_list.append(round(buy_ratio, 4))
            turnover24_list.append(round(t24, 2))
            oi_val_list.append(round(oi_contracts * close_p, 2))
            chg24_list.append(round(chg24, 3))

        symbols_data.append({
            "symbol": sym,
            "fundingIntervalHour": funding_interval,
            "klines": klines,
            "oi": oi_list,
            "funding": fr_list,
            "buy_ratio": buy_list,
            "turnover24h": turnover24_list,
            "oi_value": oi_val_list,
            "change24h": chg24_list,
        })

    return {
        "source": "calibrated_microcap_sim",
        "seed": seed,
        "generated_at": int(time.time()),
        "days": days,
        "bar_ms": BAR_MS,
        "symbols": symbols_data,
    }


def get_dataset(source="auto", cfg=None, bybit=None, days=60, max_symbols=24, seed=42, cache_path=None, log=print):
    """
    Универсальный загрузчик датасета:
      * source='cache'     -> читает cache_path;
      * source='bybit'     -> скачивает с Bybit API и кэширует в cache_path;
      * source='synthetic' -> генерирует нестационарный калиброванный датасет;
      * source='auto'      -> пробует кэш -> Bybit API -> калиброванный датасет.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    default_cache = os.path.join(here, "data", "bybit_history.json.gz")
    cpath = cache_path or default_cache

    if source == "cache":
        if os.path.exists(cpath):
            return load_dataset(cpath)
        raise FileNotFoundError(f"Кэш не найден: {cpath}")

    if source == "bybit":
        if bybit is None:
            raise ValueError("Для source='bybit' необходим экземпляр Bybit")
        ds = fetch_bybit_dataset(bybit, cfg, days=days, max_symbols=max_symbols, cache_path=cpath, log=log)
        if not ds["symbols"]:
            raise RuntimeError("Не удалось загрузить исторические ряды с Bybit API")
        return ds

    if source == "synthetic":
        return generate_calibrated_dataset(days=days, n_symbols=max_symbols, seed=seed)

    if os.path.exists(cpath):
        try:
            ds = load_dataset(cpath)
            if ds.get("symbols"):
                log(f"Загружен кэшированный датасет Bybit: {len(ds['symbols'])} монет")
                return ds
        except Exception:
            pass
    if bybit is not None and cfg is not None:
        try:
            ds = fetch_bybit_dataset(bybit, cfg, days=days, max_symbols=max_symbols, cache_path=cpath, log=log)
            if ds.get("symbols"):
                return ds
        except Exception as e:
            log(f"Bybit API недоступен ({e}) — переключение на нестационарный калиброванный датасет")
    return generate_calibrated_dataset(days=days, n_symbols=max_symbols, seed=seed)
