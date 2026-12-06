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
