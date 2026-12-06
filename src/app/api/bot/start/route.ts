import { spawn, spawnSync } from "node:child_process";
import { botOnline, getBotState } from "@/lib/queries";

export const dynamic = "force-dynamic";

// Запускает Python-бота (bot/main.py) фоновым процессом на том же сервере.
export async function POST() {
  const state = await getBotState();
  if (botOnline(state)) {
    return Response.json({ ok: true, message: "Бот уже работает" });
  }
  const cwd = process.cwd();
  const check = spawnSync("python3", ["-c", "import requests, psycopg2"], { cwd });
  if (check.error || check.status !== 0) {
    return Response.json(
      {
        ok: false,
        error:
          "Не найден python3 или зависимости. Выполните: pip install -r bot/requirements.txt, затем python bot/main.py",
      },
      { status: 500 },
    );
  }
  const child = spawn("python3", ["main.py"], {
    cwd: `${cwd}/bot`,
    detached: true,
    stdio: "ignore",
    env: process.env,
  });
  child.unref();
  return Response.json({ ok: true, message: "Бот запускается…" });
}
