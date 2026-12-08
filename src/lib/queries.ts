import fs from "node:fs/promises";
import path from "node:path";
import { eq } from "drizzle-orm";
import { db } from "@/db";
import { botState, settings } from "@/db/schema";
import { DEFAULTS, type Settings } from "./settings-def";

const OVERRIDE_PATH = path.join(process.cwd(), "bot", "settings_override.json");

export async function safeQuery<T>(fn: () => Promise<T>, fallback: T): Promise<T> {
  try {
    return await fn();
  } catch {
    return fallback;
  }
}

export async function getSettings(): Promise<Settings> {
  let data: Partial<Settings> = {};
  try {
    const rows = await db.select().from(settings).where(eq(settings.id, 1));
    data = (rows[0]?.data ?? {}) as Partial<Settings>;
  } catch {
    try {
      const raw = await fs.readFile(OVERRIDE_PATH, "utf-8");
      data = JSON.parse(raw) as Partial<Settings>;
    } catch {
      data = {};
    }
  }
  const merged: Record<string, unknown> = { ...DEFAULTS };
  for (const [k, v] of Object.entries(data)) {
    if (k in DEFAULTS && v !== null && v !== undefined) merged[k] = v;
  }
  return merged as Settings;
}

export async function saveSettingsFallback(next: Record<string, unknown>): Promise<void> {
  await fs.mkdir(path.dirname(OVERRIDE_PATH), { recursive: true });
  await fs.writeFile(OVERRIDE_PATH, JSON.stringify(next, null, 2), "utf-8");
}

export async function getBotState() {
  try {
    const rows = await db.select().from(botState).where(eq(botState.id, 1));
    return rows[0] ?? null;
  } catch {
    return null;
  }
}

export type BotState = NonNullable<Awaited<ReturnType<typeof getBotState>>>;

export function botOnline(s: BotState | null): boolean {
  if (!s?.heartbeatAt) return false;
  return Date.now() - new Date(s.heartbeatAt).getTime() < 120_000;
}

export interface TradeLite {
  status: string;
  pnlUsdt: number | null;
  openedAt: Date;
  closedAt: Date | null;
}

function medianNum(vals: number[]): number | null {
  if (vals.length === 0) return null;
  const s = [...vals].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 === 1 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

export function summarizeAllTimeTrades(allTrades: TradeLite[], openCount: number, online: boolean) {
  const closedTrades = allTrades.filter((t) => t.status === "closed");
  const closedCount = closedTrades.length;
  const totalTrades = closedCount + openCount;

  const wins = closedTrades.filter((t) => (t.pnlUsdt ?? 0) > 0).length;
  const winrate = closedCount > 0 ? (wins / closedCount) * 100 : null;
  const totalPnl = closedTrades.reduce((acc, t) => acc + (t.pnlUsdt ?? 0), 0);
  const avgPnl = closedCount > 0 ? totalPnl / closedCount : null;

  const holdHoursList = closedTrades
    .filter((t) => t.closedAt && t.openedAt)
    .map((t) => Math.max(0, (new Date(t.closedAt!).getTime() - new Date(t.openedAt).getTime()) / 3_600_000));
  const medianHoldHours = medianNum(holdHoursList);
  const avgHoldHours =
    holdHoursList.length > 0 ? holdHoursList.reduce((a, b) => a + b, 0) / holdHoursList.length : null;

  let periodDays: number | null = null;
  let tradesPerDay: number | null = null;
  if (allTrades.length > 0) {
    const openedTimes = allTrades.map((t) => new Date(t.openedAt).getTime());
    const activityTimes = allTrades.map((t) => new Date(t.closedAt ?? t.openedAt).getTime());
    const firstOpenedMs = Math.min(...openedTimes);
    const lastActivityMs = Math.max(...activityTimes);
    const nowMs = Date.now();
    const endMs =
      online || openCount > 0 || nowMs - lastActivityMs < 7 * 86_400_000
        ? Math.max(nowMs, lastActivityMs)
        : lastActivityMs;
    periodDays = Math.max(1, (endMs - firstOpenedMs) / 86_400_000);
    tradesPerDay = totalTrades / periodDays;
  }

  return {
    totalTrades,
    closedCount,
    openCount,
    wins,
    winrate,
    totalPnl,
    avgPnl,
    medianHoldHours,
    avgHoldHours,
    periodDays,
    tradesPerDay,
  };
}

