import { eq } from "drizzle-orm";
import { db } from "@/db";
import { botState, settings } from "@/db/schema";
import { DEFAULTS, type Settings } from "./settings-def";

export async function getSettings(): Promise<Settings> {
  const rows = await db.select().from(settings).where(eq(settings.id, 1));
  const data = (rows[0]?.data ?? {}) as Partial<Settings>;
  const merged: Record<string, unknown> = { ...DEFAULTS };
  for (const [k, v] of Object.entries(data)) {
    if (k in DEFAULTS && v !== null && v !== undefined) merged[k] = v;
  }
  return merged as Settings;
}

export async function getBotState() {
  const rows = await db.select().from(botState).where(eq(botState.id, 1));
  return rows[0] ?? null;
}

export type BotState = NonNullable<Awaited<ReturnType<typeof getBotState>>>;

export function botOnline(s: BotState | null): boolean {
  if (!s?.heartbeatAt) return false;
  return Date.now() - new Date(s.heartbeatAt).getTime() < 120_000;
}
