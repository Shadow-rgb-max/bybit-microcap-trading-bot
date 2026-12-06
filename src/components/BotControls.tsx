"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

type Props = { online: boolean; enabled: boolean };

export default function BotControls({ online, enabled }: Props) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string>("");

  async function call(key: string, url: string, body?: unknown, method = "POST") {
    setBusy(key);
    setMsg("");
    try {
      const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
      const j = await res.json().catch(() => ({}));
      setMsg(j.error || j.message || (res.ok ? "Готово" : "Ошибка"));
      router.refresh();
    } catch {
      setMsg("Ошибка сети");
    } finally {
      setBusy(null);
    }
  }

  async function toggle() {
    setBusy("toggle");
    const cur = await fetch("/api/settings").then((r) => r.json());
    await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...cur, bot_enabled: !enabled }),
    });
    setBusy(null);
    router.refresh();
  }

  const btn =
    "rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 transition hover:border-emerald-500/50 hover:text-emerald-300 disabled:opacity-50";

  return (
    <div>
      <div className="flex flex-wrap gap-2">
        {!online && (
          <button
            className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            disabled={busy !== null}
            onClick={() => call("start", "/api/bot/start")}
          >
            {busy === "start" ? "Запуск…" : "▶ Запустить бота"}
          </button>
        )}
        <button className={btn} disabled={busy !== null || !online} onClick={() => call("scan", "/api/command", { command: "scan_now" })}>
          Скан сейчас
        </button>
        <button className={btn} disabled={busy !== null || !online} onClick={() => call("tg", "/api/command", { command: "test_telegram" })}>
          Тест Telegram
        </button>
        <button className={btn} disabled={busy !== null || !online} onClick={() => call("px", "/api/command", { command: "refresh_proxies" })}>
          Обновить прокси
        </button>
        <button className={btn} disabled={busy !== null || !online} onClick={() => call("tune", "/api/command", { command: "autotune" })}>
          Автонастройка
        </button>
        <button className={btn} disabled={busy !== null} onClick={toggle}>
          {enabled ? "⏸ Пауза" : "▶ Возобновить"}
        </button>
      </div>
      {msg && <p className="mt-2 text-xs text-slate-400">{msg}</p>}
    </div>
  );
}
