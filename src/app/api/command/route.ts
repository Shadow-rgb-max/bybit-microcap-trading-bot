import { eq } from "drizzle-orm";
import { db } from "@/db";
import { botState } from "@/db/schema";

export const dynamic = "force-dynamic";

const ALLOWED = ["scan_now", "test_telegram", "refresh_proxies", "autotune"];

export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as { command?: string };
  if (!body.command || !ALLOWED.includes(body.command)) {
    return Response.json({ ok: false, error: "unknown command" }, { status: 400 });
  }
  await db.insert(botState).values({ id: 1 }).onConflictDoNothing();
  await db.update(botState).set({ command: body.command }).where(eq(botState.id, 1));
  return Response.json({ ok: true });
}
