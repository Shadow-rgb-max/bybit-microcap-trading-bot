import type { screener } from "@/db/schema";
import type { Settings } from "./settings-def";

export type ScreenerRow = typeof screener.$inferSelect;

export type OverallRegimeCode = "favorable" | "cold" | "choppy" | "squeeze_hazard";
export type RegimeTone = "emerald" | "sky" | "amber" | "rose";

export interface RegimeDimension {
  code: string;
  label: string;
  tone: RegimeTone;
  sub: string;
}

export interface MarketRegimeSnapshot {
  overallCode: OverallRegimeCode;
  overallLabel: string;
  overallTone: RegimeTone;
  advice: string;
  backtestRef: string;
  volatility: RegimeDimension;
  breadth: RegimeDimension;
  crowding: RegimeDimension;
  oiPhase: RegimeDimension;
  metrics: {
    universeCount: number;
    overloadedCount: number;
    overloadedSharePct: number;
    shortCandidates: number;
    longCandidates: number;
    readyCount: number;
    signalCount: number;
    medianChange24hPct: number;
    dispersion24hPct: number;
    upSharePct: number;
    downSharePct: number;
    medianOiChange4hPct: number;
    medianAbsChange4hPct: number;
    oiUnwindingSharePct: number;
  };
}

function median(vals: number[]): number {
  if (vals.length === 0) return 0;
  const s = [...vals].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 === 1 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

const OVERALL_META: Record<
  OverallRegimeCode,
  { label: string; tone: RegimeTone; advice: string; backtestRef: string }
> = {
  favorable: {
    label: "Здоровая ротация · Рабочий рынок",
    tone: "emerald",
    advice:
      "Оптимальная среда стратегии: умеренная волатильность и направленный набор плеча дают чистые каскады разгрузки.",
    backtestRef: "Бэктест режима: WR ~65–69% · ср. PnL +$4.2..+$5.5 · PF 2.5–3.2",
  },
  cold: {
    label: "Холодный рынок · Мало плеча",
    tone: "sky",
    advice:
      "Пережатых монет мало — сигналов меньше обычного, но редкие точечные перекосы отрабатывают качественно. Не занижайте min_score.",
    backtestRef: "Бэктест режима: WR ~66–68% · ср. PnL +$4.8..+$5.1 · низкая частота сделок",
  },
  choppy: {
    label: "Боковой распил · Вялый импульс",
    tone: "amber",
    advice:
      "Слабое растяжение цены за 4ч и вялый приток OI — выше доля выходов по TIME_CUT и распила у входа. Брать только сильные триггеры.",
    backtestRef: "Бэктест режима: WR ~58–61% · ср. PnL снижается на ~30–40% · выше доля TIME_CUT",
  },
  squeeze_hazard: {
    label: "Фаза сквизов · Высокая турбулентность",
    tone: "rose",
    advice:
      "Резкие прострелы и высокий разброс движений — повышен риск выноса стопов второй волной пампа. Не завышайте риск и проверяйте стакан.",
    backtestRef: "Бэктест режима: WR ~56–62% · ср. PnL ниже в 1.6–2.3× · доля стопов выше на +6..8 п.п.",
  },
};

export function computeMarketRegimes(rows: ScreenerRow[], cfg: Settings): MarketRegimeSnapshot | null {
  if (!rows || rows.length === 0) return null;

  const n = rows.length;
  const fundingMin = Number(cfg.funding_min_pct || 0.04);

  const c24 = rows.map((r) => Number(r.change24h || 0));
  const absC24Sorted = c24.map((x) => Math.abs(x)).sort((a, b) => a - b);
  const medC24 = median(c24);
  const dispC24 = median(absC24Sorted);
  const p80C24 = absC24Sorted[Math.min(n - 1, Math.floor(0.8 * n))] ?? 0;

  const upShare = (c24.filter((x) => x > 2.0).length / n) * 100;
  const downShare = (c24.filter((x) => x < -2.0).length / n) * 100;

  const overloaded = rows.filter((r) => Math.abs(Number(r.funding || 0)) >= fundingMin);
  const ovShare = (overloaded.length / n) * 100;
  const shortCandidates = overloaded.filter((r) => Number(r.funding || 0) > 0).length;
  const longCandidates = overloaded.filter((r) => Number(r.funding || 0) < 0).length;

  let deepRows = overloaded.filter((r) => r.deep && (r.oiChange4h !== 0 || r.change4h !== 0));
  if (deepRows.length === 0) {
    deepRows = [...overloaded].sort((a, b) => Math.abs(b.funding) - Math.abs(a.funding)).slice(0, 25);
  }

  const medOi4 = deepRows.length > 0 ? median(deepRows.map((r) => Number(r.oiChange4h || 0))) : 0;
  const medAbsChg4 = deepRows.length > 0 ? median(deepRows.map((r) => Math.abs(Number(r.change4h || 0)))) : 0;
  const oiDropShare =
    deepRows.length > 0
      ? (deepRows.filter((r) => Number(r.oiChange1h || 0) < 0).length / deepRows.length) * 100
      : 0;

  const readyCount = rows.filter((r) => r.state === "ready" || r.state === "signal").length;
  const signalCount = rows.filter((r) => r.state === "signal").length;

  // 1. Волатильность и тени
  let volatility: RegimeDimension;
  if (dispC24 >= 6.5 || p80C24 >= 13.5 || medAbsChg4 >= 5.5) {
    volatility = {
      code: "high",
      label: "Турбулентная (выносы)",
      tone: "rose",
      sub: `разброс 24ч ${dispC24.toFixed(1)}% · импульс 4ч ${medAbsChg4.toFixed(1)}%`,
    };
  } else if (dispC24 < 4.8 && medAbsChg4 < 3.6) {
    volatility = {
      code: "low",
      label: "Сжатый флэт",
      tone: "amber",
      sub: `разброс 24ч ${dispC24.toFixed(1)}% · импульс 4ч ${medAbsChg4.toFixed(1)}%`,
    };
  } else {
    volatility = {
      code: "normal",
      label: "Рабочая",
      tone: "emerald",
      sub: `разброс 24ч ${dispC24.toFixed(1)}% · импульс 4ч ${medAbsChg4.toFixed(1)}%`,
    };
  }

  // 2. Широта и направление 24ч
  let breadth: RegimeDimension;
  if (medC24 >= 2.5 || upShare >= 58) {
    breadth = {
      code: "bull_pump",
      label: "Широкий альт-памп",
      tone: "amber",
      sub: `мед. ${medC24 >= 0 ? "+" : ""}${medC24.toFixed(1)}% · ↑${upShare.toFixed(0)}% / ↓${downShare.toFixed(0)}%`,
    };
  } else if (medC24 <= -2.5 || downShare >= 58) {
    breadth = {
      code: "bear_flush",
      label: "Слив рынка (риск-офф)",
      tone: "sky",
      sub: `мед. ${medC24.toFixed(1)}% · ↑${upShare.toFixed(0)}% / ↓${downShare.toFixed(0)}%`,
    };
  } else {
    breadth = {
      code: "rotation",
      label: "Нейтральная ротация",
      tone: "emerald",
      sub: `мед. ${medC24 >= 0 ? "+" : ""}${medC24.toFixed(1)}% · ↑${upShare.toFixed(0)}% / ↓${downShare.toFixed(0)}%`,
    };
  }

  // 3. Перегрев плеча и перекос сторон
  let crowding: RegimeDimension;
  const skewNote = `в SHORT ${shortCandidates} / в LONG ${longCandidates}`;
  if (ovShare < 8.0) {
    crowding = {
      code: "cold",
      label: "Холодный (мало плеча)",
      tone: "sky",
      sub: `пережато ${overloaded.length}/${n} (${ovShare.toFixed(0)}%) · ${skewNote}`,
    };
  } else if (ovShare >= 20.0 || (ovShare >= 14.0 && medOi4 >= 14.0)) {
    crowding = {
      code: "overheated",
      label: "Массовый перегрев",
      tone: "rose",
      sub: `пережато ${overloaded.length}/${n} (${ovShare.toFixed(0)}%) · ${skewNote}`,
    };
  } else {
    crowding = {
      code: "localized",
      label: "Точечный перекос",
      tone: "emerald",
      sub: `пережато ${overloaded.length}/${n} (${ovShare.toFixed(0)}%) · ${skewNote}`,
    };
  }

  // 4. Фаза Open Interest у лидеров
  let oiPhase: RegimeDimension;
  if (deepRows.length === 0 || ovShare < 5.0) {
    oiPhase = {
      code: "idle",
      label: "Спокойный OI",
      tone: "sky",
      sub: `готовых сетапов: ${readyCount} (сигналов ${signalCount})`,
    };
  } else if (oiDropShare >= 45.0) {
    oiPhase = {
      code: "unwinding",
      label: "Разгрузка OI (каскады)",
      tone: "emerald",
      sub: `OI 4ч ${medOi4 >= 0 ? "+" : ""}${medOi4.toFixed(1)}% · сброс у ${oiDropShare.toFixed(0)}% · сетапов ${readyCount}`,
    };
  } else if (medOi4 >= 10.0) {
    oiPhase = {
      code: "building",
      label: "Накачка плеча",
      tone: "emerald",
      sub: `OI 4ч +${medOi4.toFixed(1)}% · сброс у ${oiDropShare.toFixed(0)}% · сетапов ${readyCount}`,
    };
  } else {
    oiPhase = {
      code: "mixed",
      label: "Вялый / смешанный OI",
      tone: "amber",
      sub: `OI 4ч ${medOi4 >= 0 ? "+" : ""}${medOi4.toFixed(1)}% · сброс у ${oiDropShare.toFixed(0)}% · сетапов ${readyCount}`,
    };
  }

  // 5. Сводный режим
  let overallCode: OverallRegimeCode;
  if (ovShare < 8.0) {
    overallCode = "cold";
  } else if (dispC24 >= 6.5 && medAbsChg4 >= 5.2) {
    overallCode = "squeeze_hazard";
  } else if (medOi4 < 8.5 && medAbsChg4 < 3.8) {
    overallCode = "choppy";
  } else {
    overallCode = "favorable";
  }

  const meta = OVERALL_META[overallCode];
  return {
    overallCode,
    overallLabel: meta.label,
    overallTone: meta.tone,
    advice: meta.advice,
    backtestRef: meta.backtestRef,
    volatility,
    breadth,
    crowding,
    oiPhase,
    metrics: {
      universeCount: n,
      overloadedCount: overloaded.length,
      overloadedSharePct: Number(ovShare.toFixed(1)),
      shortCandidates,
      longCandidates,
      readyCount,
      signalCount,
      medianChange24hPct: Number(medC24.toFixed(2)),
      dispersion24hPct: Number(dispC24.toFixed(2)),
      upSharePct: Number(upShare.toFixed(1)),
      downSharePct: Number(downShare.toFixed(1)),
      medianOiChange4hPct: Number(medOi4.toFixed(1)),
      medianAbsChange4hPct: Number(medAbsChg4.toFixed(2)),
      oiUnwindingSharePct: Number(oiDropShare.toFixed(1)),
    },
  };
}
