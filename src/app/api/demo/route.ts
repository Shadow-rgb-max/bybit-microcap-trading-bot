import { like, sql } from "drizzle-orm";
import { db } from "@/db";
import { screener, trades } from "@/db/schema";

export const dynamic = "force-dynamic";

const DEMO = "[DEMO] ";

function rng(seed: number) {
  let s = seed;
  return () => {
    s = (s * 1664525 + 1013904223) % 4294967296;
    return s / 4294967296;
  };
}

export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as { action?: string };

  if (body.action === "clear_demo") {
    await db.delete(trades).where(like(trades.reasons, `${DEMO}%`));
    return Response.json({ ok: true });
  }
  if (body.action === "clear_all") {
    await db.delete(trades);
    return Response.json({ ok: true });
  }
  if (body.action !== "seed") {
    return Response.json({ ok: false }, { status: 400 });
  }

  const r = rng(42);
  const names = ["RAREUSDT", "MEMEUSDT", "SXTUSDT", "ZBCNUSDT", "BARDUSDT", "ACEUSDT", "BERAUSDT", "PIPPINUSDT", "GRIFFAINUSDT", "ALCHUSDT"];
  const now = Date.now();
  const rows: (typeof trades.$inferInsert)[] = [];
  for (let i = 0; i < 28; i++) {
    const side = r() > 0.45 ? "SHORT" : "LONG";
    const entry = 0.02 + r() * 2;
    const riskPct = 2 + r() * 4;
    const k = side === "SHORT" ? 1 : -1;
    const sl = entry * (1 + (k * riskPct) / 100);
    const tp = (m: number) => entry * (1 - (k * riskPct * m) / 100);
    const roll = r();
    let tpHit = 0;
    let reason = "SL";
    let realized = -riskPct;
    if (roll > 0.62) {
      tpHit = 3; reason = "TP3";
      realized = 0.5 * riskPct * 1 + 0.3 * riskPct * 2 + 0.2 * riskPct * 3.5;
    } else if (roll > 0.48) {
      tpHit = 2; reason = "SL после TP";
      realized = 0.5 * riskPct * 1 + 0.3 * riskPct * 2 + 0.2 * riskPct * 1;
    } else if (roll > 0.36) {
      tpHit = 1; reason = "BE";
      realized = 0.5 * riskPct;
    }
    const net = realized - 0.11;
    const size = 1000 * 0.01 / (riskPct / 100);
    const opened = now - (30 - i) * 6.5 * 3600_000;
    const sym = names[i % names.length];
    rows.push({
      symbol: sym, side, entry, sl: tpHit ? entry : sl, slInitial: sl, tp1: tp(1), tp2: tp(2), tp3: tp(3.5),
      score: Math.round(66 + r() * 28),
      reasons: `${DEMO}funding ${side === "SHORT" ? "+" : "-"}${(0.1 + r() * 0.6).toFixed(3)}%/8ч; OI 4ч +${(8 + r() * 25).toFixed(1)}%; OI/оборот ${(0.4 + r() * 0.9).toFixed(2)}; закрытие ниже минимумов 2 предыдущих свечей`,
      funding: (side === "SHORT" ? 1 : -1) * (0.1 + r() * 0.6),
      oiChange4h: 8 + r() * 25,
      buyRatio: side === "SHORT" ? 0.6 + r() * 0.15 : 0.25 + r() * 0.15,
      sizeUsdt: Math.round(size), leverage: Math.max(1, Math.round((size / 1000) * 10) / 10), riskUsdt: 10,
      status: "closed", tpHit, realizedPct: realized, remaining: 0,
      exitPrice: tpHit === 3 ? tp(3.5) : tpHit ? entry : sl,
      pnlPct: net, pnlUsdt: (net / 100) * size, closeReason: reason, tgSent: true,
      openedAt: new Date(opened), closedAt: new Date(opened + (1 + r() * 9) * 3600_000),
    });
  }
  // два открытых сигнала
  for (let i = 0; i < 2; i++) {
    const side = i === 0 ? "SHORT" : "LONG";
    const entry = i === 0 ? 0.4123 : 1.284;
    const k = side === "SHORT" ? 1 : -1;
    const risk = 3.2;
    rows.push({
      symbol: names[i], side, entry, sl: entry * (1 + (k * risk) / 100), slInitial: entry * (1 + (k * risk) / 100),
      tp1: entry * (1 - (k * risk) / 100), tp2: entry * (1 - (k * risk * 2) / 100), tp3: entry * (1 - (k * risk * 3.5) / 100),
      score: i === 0 ? 82 : 74, reasons: `${DEMO}funding ${i === 0 ? "+0.412" : "−0.286"}%/8ч; OI 4ч +18.4%; свеча-отвержение на экстремуме`,
      funding: i === 0 ? 0.412 : -0.286, oiChange4h: 18.4, buyRatio: i === 0 ? 0.68 : 0.31,
      sizeUsdt: 312, leverage: 1, riskUsdt: 10, status: "open",
      openedAt: new Date(now - (i + 1) * 47 * 60_000),
    });
  }
  await db.insert(trades).values(rows);

  const cnt = await db.select({ n: sql<number>`count(*)::int` }).from(screener);
  if (!cnt[0]?.n) {
    const demoRows = names.map((symbol, i) => {
      const dirShort = i % 3 !== 0;
      const score = Math.round(88 - i * 5.5);
      const state = score >= 65 ? (i < 2 ? "signal" : "ready") : score >= 45 ? "watch" : "none";
      return {
        symbol, price: 0.1 + r() * 2, change24h: (dirShort ? 1 : -1) * (6 + r() * 30), change4h: (dirShort ? 1 : -1) * (3 + r() * 14),
        turnover24h: 500_000 + r() * 12_000_000, oiValue: 400_000 + r() * 6_000_000, oiTurnover: 0.2 + r() * 0.9,
        oiChange1h: r() * 6 - 1, oiChange4h: 4 + r() * 28, funding: (dirShort ? 1 : -1) * (0.08 + r() * 0.8),
        buyRatio: dirShort ? 0.58 + r() * 0.15 : 0.25 + r() * 0.15, score, direction: dirShort ? "SHORT" : "LONG",
        state, note: "демо-данные", deep: true,
      };
    });
    await db.insert(screener).values(demoRows).onConflictDoNothing();
  }
  return Response.json({ ok: true });
}
