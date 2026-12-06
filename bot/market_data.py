"""
Исторические и калиброванные рыночные данные для бэктеста стратегии «Пережатая толпа».

Поддерживает три источника:
  1. 'bybit'     — реальная выгрузка истории Bybit v5 API (klines 15m, OI 15m, funding, L/S ratio)
                   с сохранением локального кэша в bot/data/.
  2. 'cache'     — загрузка ранее сохранённого датасета из JSON / JSON.GZ.
  3. 'synthetic' — калиброванный многорежимный симулятор микрокапов Bybit USDT-perp
                   (накопление плеча толпы, сквизы ликвидаций, ложные пробои / stop-hunt,
                   безоткатные параболы против контртренда, боковики с повышенным funding).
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
    # series отсортирован по возрастанию ts_i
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


def fetch_bybit_dataset(bybit, cfg, days=30, max_symbols=24, cache_path=None, log=print):
    """
    Скачивает реальные исторические данные с Bybit v5 API для микрокапов вселенной.
    Все ряды строго выравниваются по закрытию 15m свечей без заглядывания вперёд.
    """
    end_ms = (int(time.time() * 1000) // BAR_MS) * BAR_MS
    bars_needed = int(days * 96) + 110  # запас 110 свечей (~27.5ч) для 24h окна и ATR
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

    # Берём сбалансированную выборку: часть лидеров по текущему pre-score + ликвидные микрокапы
    candidates.sort(key=lambda r: r["pre"], reverse=True)
    top_half = candidates[: max(1, max_symbols // 2)]
    rest = [c for c in candidates[len(top_half):] if c["turnover24h"] >= cfg["min_turnover_usd"] * 1.5]
    rest.sort(key=lambda r: r["oiTurnover"], reverse=True)
    picked = (top_half + rest)[:max_symbols]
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

        # Нормируем ставку финансирования к 8 часам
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
    # Для df=4 дисперсия равна df/(df-2) = 2 -> делим на sqrt(2)
    return (z / math.sqrt(max(v, 0.08))) / math.sqrt(2.0)


def generate_calibrated_dataset(days=45, n_symbols=24, seed=42):
    """
    Генерирует реалистичный многорежимный датасет микрокапов Bybit USDT-perp.

    Моделирует причинно-следственную микроструктуру без подгонки под конкретные пороги:
      * нейтральное движение (около базовой ставки Bybit +0.01%/8ч) с тяжёлыми хвостами;
      * эпизоды перегрева толпы в LONG или SHORT (рост цены в сторону толпы, приток OI
        с естественным внутричасным шумом фиксаций, рост |funding|, перекос buy/sell);
      * стохастическая развилка в пике перегрева:
          - каскад ликвидаций против толпы разной глубины (иногда мелкий откат 1-1.5R с возвратом,
            иногда глубокий сквиз на 3-5R с промежуточными контр-отскоками и stop-hunt тенями);
          - либо ложная разгрузка (включая локальное падение OI!) с последующим выносом стопов дальше по тренду;
      * вязкие боковики с повышенным funding (проверка фильтрации шума и time-cut);
      * контрольные вневселенные монеты (BTCUSDT из блэклиста и неликвид), проверяющие фильтр вселенной.
    """
    rng = random.Random(seed)
    n_bars = int(days * 96) + 120  # +120 баров прогрева (30 часов)
    end_ms = 1796515200000  # 2026-12-06 00:00:00 UTC
    start_ms = end_ms - n_bars * BAR_MS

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
            base_turnover = 140_000.0
            base_oi_turn = 0.35
            base_vol = 0.012
        else:
            base_price = round(math.exp(rng.uniform(math.log(0.02), math.log(3.8))), 6)
            base_turnover = math.exp(rng.uniform(math.log(450_000), math.log(22_000_000)))
            base_oi_turn = rng.uniform(0.24, 0.88)
            base_vol = rng.uniform(0.0050, 0.0112)

        funding_interval = 4.0 if (s_idx % 3 == 0 and not is_btc) else 8.0
        price = base_price
        base_oi_contracts = (base_turnover * base_oi_turn) / base_price
        oi_contracts = base_oi_contracts

        regime = "neutral"
        # Рассинхронизируем стартовые фазы монет, чтобы эпизоды распределялись равномерно по времени
        reg_step = 0
        reg_len = rng.randint(20, 180)
        crowd_side = 1
        intensity = 0.0
        unwind_depth = 1.0
        funding_8h = rng.uniform(-0.005, 0.018)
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
            reg_step += 1

            # --- Переходы между рыночными режимами ---
            if reg_step >= reg_len:
                reg_step = 0
                if regime == "neutral":
                    u = rng.random()
                    if u < 0.24:
                        regime = "crowd_build"
                        crowd_side = 1 if rng.random() < 0.58 else -1
                        intensity = rng.uniform(0.42, 1.40)
                        reg_len = rng.randint(16, 30)
                        accumulated_stretch = 0.0
                    elif u < 0.38:
                        regime = "chop_bleed"
                        crowd_side = 1 if rng.random() < 0.55 else -1
                        intensity = rng.uniform(0.32, 0.78)
                        reg_len = rng.randint(24, 52)
                        accumulated_stretch = 0.0
                    else:
                        regime = "neutral"
                        reg_len = rng.randint(64, 180)

                elif regime == "crowd_build":
                    # Вероятность настоящего сквиза зависит от реально накопленного навеса плеча и растяжения,
                    # но всегда остаётся рыночная неопределённость (ложные вершины / слабые откаты / выносы)
                    rel_oi = oi_contracts / max(base_oi_contracts, 1e-9)
                    stretch_score = min(1.5, max(0.0, accumulated_stretch / max(base_vol * 10.0, 1e-6)))
                    conc_factor = min(1.3, base_oi_turn / 0.55)
                    edge = 0.28 + 0.16 * min(1.4, intensity) + 0.12 * stretch_score + 0.10 * (conc_factor - 0.5)
                    if crowd_side < 0:
                        # Шорты толпы сквизят резко, но при слабом перегреве падение чаще продолжается
                        edge -= 0.05
                    u_out = rng.random()
                    if u_out < min(0.68, max(0.28, edge)):
                        regime = "exhaustion_turn"
                        reg_len = rng.randint(2, 4)
                        # Глубина будущего сквиза варьируется от скромного 1.2R до каскадного 4-6R
                        unwind_depth = rng.uniform(0.55, 1.55) * (0.75 + 0.35 * min(1.3, rel_oi))
                    elif u_out < min(0.84, max(0.45, edge + 0.18)):
                        # Вялый откат в боковик (частично даёт небольшой плюс/БУ или режется по time-cut)
                        regime = "stalled_turn"
                        reg_len = rng.randint(18, 36)
                    else:
                        # Ложный разворот (в т.ч. со сбросом части OI!) и мощный вынос дальше по тренду толпы
                        regime = "runaway_trap"
                        reg_len = rng.randint(10, 22)

                elif regime == "exhaustion_turn":
                    regime = "mm_unwind"
                    # Реальный каскад ликвидаций на микрокапах быстрый и резкий: 6-18 свечей (1.5-4.5 часа)
                    reg_len = rng.randint(6, 18)

                elif regime == "mm_unwind":
                    # После сбора ликвидаций ММ откупает/закрывает позицию -> V-образный отскок 45-95% движения!
                    regime = "post_squeeze_rebound"
                    reg_len = rng.randint(10, 24)

                elif regime == "runaway_trap":
                    if rng.random() < 0.38:
                        regime = "exhaustion_turn"
                        reg_len = rng.randint(2, 4)
                        unwind_depth = rng.uniform(0.60, 1.35)
                    else:
                        regime = "cooldown"
                        reg_len = rng.randint(24, 56)

                elif regime in ("post_squeeze_rebound", "stalled_turn", "chop_bleed", "cooldown"):
                    regime = "neutral"
                    reg_len = rng.randint(72, 192)

            # --- Динамика цены, OI, funding и L/S в текущем режиме ---
            noise = _student_t4(rng)
            wick_up_extra = 0.0
            wick_dn_extra = 0.0

            if regime == "neutral":
                vol_mult = 0.82 + 0.22 * abs(noise)
                ret = rng.gauss(0.0, 0.06 * base_vol) + base_vol * vol_mult * 0.68 * noise
                oi_rel_chg = rng.gauss(0.0, 0.0055) - 0.035 * (oi_contracts / base_oi_contracts - 1.0)
                target_fr = rng.gauss(0.008, 0.014)  # базовая нейтральная ставка ~ +0.01%/8ч
                funding_8h = 0.88 * funding_8h + 0.12 * target_fr
                buy_ratio = max(0.34, min(0.66, 0.85 * buy_ratio + 0.15 * (0.50 + rng.gauss(0.0, 0.028))))

            elif regime == "chop_bleed":
                vol_mult = 0.96
                band_pull = -0.18 * accumulated_stretch
                ret = band_pull + base_vol * 0.85 * noise
                accumulated_stretch = 0.84 * accumulated_stretch + ret
                # В начале боковика OI подрастает на 6-14%, затем дышит вверх-вниз, провоцируя ложные сигналы при низком min_score
                oi_drift = 0.0065 * intensity if reg_step <= 16 else -0.0015 * intensity
                oi_rel_chg = oi_drift + rng.gauss(0.0, 0.0095)
                target_fr = crowd_side * (0.044 + 0.075 * intensity) + rng.gauss(0.0, 0.009)
                funding_8h = 0.80 * funding_8h + 0.20 * target_fr
                target_buy = 0.50 + crowd_side * (0.06 + 0.075 * intensity)
                buy_ratio = max(0.24, min(0.76, 0.82 * buy_ratio + 0.18 * (target_buy + rng.gauss(0.0, 0.02))))
                wick_up_extra = abs(rng.gauss(0.0, 0.52 * base_vol))
                wick_dn_extra = abs(rng.gauss(0.0, 0.52 * base_vol))

            elif regime == "crowd_build":
                # Плавный тренд набора позиций толпой (без ложных разворотных обвалов посередине импульса)
                progress = reg_step / max(1, reg_len)
                vol_mult = 1.0 + 0.35 * intensity * progress
                # Умеренный шум во время направленного набора, чтобы свечи шли ступенями по тренду
                directional_push = crowd_side * base_vol * (0.42 + 0.38 * intensity)
                ret = directional_push + base_vol * 0.42 * rng.gauss(0.0, 1.0)
                accumulated_stretch += crowd_side * ret
                # OI растёт в среднем за 4ч, но на отдельных 15m свечах бывает фиксация (oi15 < 0 ~30% времени)
                oi_rel_chg = (0.0075 + 0.0115 * intensity) + rng.gauss(0.0, 0.0095)
                target_fr = crowd_side * (0.038 + 0.26 * (intensity ** 1.2) * (0.35 + 0.85 * progress))
                funding_8h = 0.75 * funding_8h + 0.25 * (target_fr + rng.gauss(0.0, 0.010))
                target_buy = 0.50 + crowd_side * (0.07 + 0.14 * min(1.3, intensity) * (0.45 + 0.55 * progress))
                buy_ratio = max(0.20, min(0.82, 0.78 * buy_ratio + 0.22 * (target_buy + rng.gauss(0.0, 0.02))))

            elif regime == "runaway_trap":
                # Ложная вершина/дно: первые 1-2 свечи дают разворотный паттерн И сброс части OI,
                # после чего резкая импульсная свеча толпы/ММ срывает стопы!
                if reg_step == 1:
                    ret = -crowd_side * base_vol * rng.uniform(0.85, 1.55)
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.60, 1.40)
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.60, 1.40)
                    oi_rel_chg = rng.uniform(-0.018, -0.001)
                elif reg_step <= 4:
                    # Резкий вынос стопов за 15-45 минут (как в реальных сквизах микрокапов)
                    ret = crowd_side * base_vol * (1.45 + 1.05 * intensity) + base_vol * 0.75 * abs(noise) * crowd_side
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.65, 1.65)
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.65, 1.65)
                    accumulated_stretch += crowd_side * ret
                    oi_rel_chg = 0.009 * intensity + rng.gauss(0.0, 0.008)
                else:
                    ret = crowd_side * base_vol * (0.48 + 0.38 * intensity) + base_vol * 0.70 * noise
                    accumulated_stretch += crowd_side * ret
                    oi_rel_chg = 0.005 * intensity + rng.gauss(0.0, 0.008)
                target_fr = crowd_side * (0.075 + 0.28 * intensity)
                funding_8h = 0.82 * funding_8h + 0.18 * target_fr
                buy_ratio = max(0.18, min(0.84, buy_ratio + crowd_side * rng.uniform(-0.006, 0.012)))

            elif regime == "stalled_turn":
                # Разворотный сигнал появляется, но сквиз вязнет и уходит в пилу (проверка time-cut и min_sl_pct!)
                if reg_step <= 2:
                    ret = -crowd_side * base_vol * rng.uniform(0.70, 1.30)
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.50, 1.25)
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.50, 1.25)
                    oi_rel_chg = rng.uniform(-0.012, 0.003)
                else:
                    drift_back = crowd_side * base_vol * 0.12 if reg_step > 12 else -crowd_side * base_vol * 0.04
                    ret = drift_back + base_vol * 0.85 * noise
                    oi_rel_chg = rng.gauss(-0.002, 0.008)
                funding_8h = 0.90 * funding_8h
                buy_ratio = 0.90 * buy_ratio + 0.10 * 0.50

            elif regime == "exhaustion_turn":
                # Настоящая кульминация с выносом ликвидности за экстремумом (stop-hunt тень ММ)
                vol_mult = 1.30 + 0.35 * intensity
                if reg_step == 1:
                    ret = -crowd_side * base_vol * rng.uniform(0.45, 1.15)
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.75, 1.70)
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.75, 1.70)
                    # На первой разворотной свече OI часто ещё растёт по инерции лимиток толпы
                    oi_rel_chg = rng.uniform(-0.008, 0.014)
                else:
                    # Вторая свеча часто тестирует тень (слишком узкий стоп < 2% или малый sl_atr_buffer выбивает!)
                    ret = -crowd_side * base_vol * rng.uniform(0.65, 1.45) * (0.8 + 0.3 * intensity)
                    if rng.random() < 0.48:
                        if crowd_side > 0:
                            wick_up_extra = base_vol * rng.uniform(0.70, 1.80)
                        else:
                            wick_dn_extra = base_vol * rng.uniform(0.70, 1.80)
                    oi_rel_chg = rng.uniform(-0.016, 0.005)
                funding_8h = 0.92 * funding_8h

            elif regime == "mm_unwind":
                # Каскадная разгрузка позиций толпы (1.5-4.5 часа):
                # В начале (бары 1-2) ММ нередко делает финальный ретест экстремума (снимает слишком узкие стопы < 0.4 ATR),
                # а по ходу каскада случаются резкие микро-отскоки
                progress = reg_step / max(1, reg_len)
                vol_mult = 1.25 + 0.30 * intensity * (1.0 - 0.4 * progress)
                if reg_step <= 2 and rng.random() < 0.44:
                    # Ретест экстремума тенью перед основным проливом/сквизом
                    if crowd_side > 0:
                        wick_up_extra = base_vol * rng.uniform(0.85, 2.05)
                    else:
                        wick_dn_extra = base_vol * rng.uniform(0.85, 2.05)
                is_bounce = (reg_step in (4, 8, 12)) and (rng.random() < 0.55)
                if is_bounce:
                    ret = crowd_side * base_vol * rng.uniform(0.55, 1.35)
                else:
                    unwind_speed = (1.25 - 0.65 * progress) * (0.58 + 0.52 * intensity) * unwind_depth
                    ret = -crowd_side * base_vol * unwind_speed + base_vol * 0.65 * noise
                oi_rel_chg = -0.013 * intensity * (1.0 - 0.4 * progress) + rng.gauss(0.0, 0.006)
                funding_8h = 0.84 * funding_8h + 0.16 * rng.gauss(0.005, 0.014)
                buy_ratio = 0.85 * buy_ratio + 0.15 * 0.50

            elif regime == "post_squeeze_rebound":
                # После ликвидации плечевиков цена отскакивает обратно на 45-95% движения (наказывает пересиживание без TP/трейла!)
                progress = reg_step / max(1, reg_len)
                rebound_speed = (1.0 - 0.65 * progress) * (0.36 + 0.28 * intensity) * rng.uniform(0.7, 1.25)
                ret = crowd_side * base_vol * rebound_speed + base_vol * 0.72 * noise
                oi_rel_chg = rng.gauss(0.001, 0.006)
                funding_8h = 0.85 * funding_8h + 0.15 * rng.gauss(0.008, 0.014)
                buy_ratio = 0.88 * buy_ratio + 0.12 * 0.50

            else:  # cooldown
                ret = -0.08 * crowd_side * base_vol + base_vol * 0.68 * noise
                oi_rel_chg = -0.005 + rng.gauss(0.0, 0.005)
                funding_8h = 0.82 * funding_8h + 0.18 * 0.008
                buy_ratio = 0.85 * buy_ratio + 0.15 * 0.50

            ret = max(-0.14, min(0.16, ret))
            open_p = price
            close_p = max(1e-7, open_p * (1.0 + ret))

            intrabar_span = base_vol * vol_mult * (0.42 + 0.50 * abs(_student_t4(rng)))
            hi_base = max(open_p, close_p) * (1.0 + intrabar_span * rng.uniform(0.22, 0.80) + wick_up_extra)
            lo_base = min(open_p, close_p) * max(0.1, 1.0 - intrabar_span * rng.uniform(0.22, 0.80) - wick_dn_extra)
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


def get_dataset(source="auto", cfg=None, bybit=None, days=45, max_symbols=24, seed=42, cache_path=None, log=print):
    """
    Универсальный загрузчик датасета:
      * source='cache'     -> читает cache_path;
      * source='bybit'     -> скачивает с Bybit API и кэширует в cache_path;
      * source='synthetic' -> генерирует калиброванный датасет;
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

    # auto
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
            log(f"Bybit API недоступен ({e}) — переключение на калиброванный многорежимный датасет")
    return generate_calibrated_dataset(days=days, n_symbols=max_symbols, seed=seed)
