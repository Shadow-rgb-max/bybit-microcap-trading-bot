import { sql } from "drizzle-orm";
import { db } from "@/db";
import { settings } from "@/db/schema";
import { getSettings, saveSettingsFallback } from "@/lib/queries";
import { DEFAULTS } from "@/lib/settings-def";

export const dynamic = "force-dynamic";

export async function GET() {
  return Response.json(await getSettings());
}

export async function PUT(req: Request) {
  const body = (await req.json().catch(() => null)) as Record<string, unknown> | null;
  if (!body || typeof body !== "object") {
    return Response.json({ ok: false, error: "bad body" }, { status: 400 });
  }
  const current = await getSettings();
  const next: Record<string, unknown> = { ...current };
  for (const [k, def] of Object.entries(DEFAULTS)) {
    if (!(k in body)) continue;
    const v = body[k];
    if (typeof def === "number") {
      const n = Number(v);
      if (!Number.isFinite(n)) {
        return Response.json({ ok: false, error: `Некорректное число: ${k}` }, { status: 400 });
      }
      next[k] = n;
    } else if (typeof def === "boolean") {
      next[k] = Boolean(v);
    } else {
      next[k] = String(v ?? "").trim();
    }
  }
  if (Number(next.tp1_share) + Number(next.tp2_share) > 100) {
    return Response.json({ ok: false, error: "Сумма долей TP1 и TP2 не может быть больше 100%" }, { status: 400 });
  }
  try {
    await db
      .insert(settings)
      .values({ id: 1, data: next })
      .onConflictDoUpdate({ target: settings.id, set: { data: next, updatedAt: sql`now()` } });
  } catch {
    await saveSettingsFallback(next);
  }
  return Response.json({ ok: true });
}
