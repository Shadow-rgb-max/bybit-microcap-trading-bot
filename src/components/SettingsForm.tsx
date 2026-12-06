"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import BacktestView, { type BacktestReport } from "@/components/BacktestView";
import { GROUPS, type Settings, type SettingKey } from "@/lib/settings-def";

type Props = {
  initial: Settings;
  initialReport?: BacktestReport | null;
};

export default function SettingsForm({ initial, initialReport = null }: Props) {
  const router = useRouter();
  const [values, setValues] = useState<Record<string, string | number | boolean>>({ ...initial });
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);

  function set(key: string, v: string | number | boolean) {
    setValues((p) => ({ ...p, [key]: v }));
  }

  async function savePayload(nextValues: Record<string, string | number | boolean>) {
    setSaving(true);
    setStatus(null);
    try {
      const res = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(nextValues),
      });
      const j = await res.json().catch(() => ({}));
      if (res.ok) {
        setStatus({ ok: true, text: "Сохранено. Бот применит настройки на следующем цикле." });
        router.refresh();
      } else {
        setStatus({ ok: false, text: j.error || "Ошибка сохранения" });
        throw new Error(j.error || "Ошибка сохранения");
      }
    } catch (err) {
      if (!(err instanceof Error && err.message)) {
        setStatus({ ok: false, text: "Ошибка сети" });
      }
      throw err;
    } finally {
      setSaving(false);
    }
  }

  async function save() {
    await savePayload(values).catch(() => {});
  }

  async function handleApplyTunedParams(tunedParams: Record<string, number | boolean>, saveToDb: boolean) {
    const nextValues = { ...values, ...tunedParams };
    setValues(nextValues);
    if (saveToDb) {
      await savePayload(nextValues);
    }
  }

  async function danger(action: string, confirmText: string) {
    if (!confirm(confirmText)) return;
    await fetch("/api/demo", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    setStatus({ ok: true, text: "Выполнено" });
    router.refresh();
  }

  const input =
    "w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-emerald-500";

  return (
    <div className="space-y-6">
      <BacktestView initial={initialReport} onApplyParams={handleApplyTunedParams} />

      {GROUPS.map((g) => (
        <section key={g.title} className="rounded-xl border border-slate-800 bg-slate-900/60 p-5">
          <h2 className="text-base font-semibold text-slate-100">{g.title}</h2>
          {g.description && <p className="mt-1 text-sm text-slate-400">{g.description}</p>}
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            {g.fields.map((f) => {
              const v = values[f.key as SettingKey];
              return (
                <label key={f.key} className={`block ${f.type === "textarea" ? "md:col-span-2" : ""}`}>
                  {f.type === "bool" ? (
                    <span className="flex items-center gap-3 rounded-lg border border-slate-800 bg-slate-950 px-3 py-2.5">
                      <input
                        type="checkbox"
                        checked={Boolean(v)}
                        onChange={(e) => set(f.key, e.target.checked)}
                        className="h-4 w-4 accent-emerald-500"
                      />
                      <span className="text-sm text-slate-200">{f.label}</span>
                    </span>
                  ) : (
                    <>
                      <span className="mb-1 block text-sm text-slate-300">{f.label}</span>
                      {f.type === "textarea" ? (
                        <textarea
                          className={input}
                          rows={3}
                          value={String(v ?? "")}
                          onChange={(e) => set(f.key, e.target.value)}
                        />
                      ) : f.type === "select" ? (
                        <select className={input} value={String(v)} onChange={(e) => set(f.key, e.target.value)}>
                          {f.options?.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <input
                          className={input}
                          type={f.type === "password" ? "password" : f.type === "number" ? "number" : "text"}
                          step={f.step ?? "any"}
                          value={String(v ?? "")}
                          autoComplete="off"
                          onChange={(e) => set(f.key, f.type === "number" ? (e.target.value === "" ? "" : Number(e.target.value)) : e.target.value)}
                        />
                      )}
                    </>
                  )}
                  {f.hint && <span className="mt-1 block text-xs text-slate-500">{f.hint}</span>}
                </label>
              );
            })}
          </div>
        </section>
      ))}

      <div className="sticky bottom-0 -mx-1 flex flex-wrap items-center gap-3 border-t border-slate-800 bg-slate-950/95 px-1 py-3 backdrop-blur">
        <button
          onClick={save}
          disabled={saving}
          className="rounded-lg bg-emerald-500 px-5 py-2.5 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
        >
          {saving ? "Сохранение…" : "Сохранить настройки"}
        </button>
        {status && <span className={`text-sm ${status.ok ? "text-emerald-400" : "text-rose-400"}`}>{status.text}</span>}
      </div>

      <section className="rounded-xl border border-rose-900/50 bg-rose-950/20 p-5">
        <h2 className="text-base font-semibold text-rose-300">Данные</h2>
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            className="rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:border-emerald-500/50"
            onClick={() => danger("seed", "Добавить демо-сделки для просмотра интерфейса?")}
          >
            Загрузить демо-данные
          </button>
          <button
            className="rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:border-amber-500/50"
            onClick={() => danger("clear_demo", "Удалить демо-сделки?")}
          >
            Удалить демо-данные
          </button>
          <button
            className="rounded-lg border border-rose-800 px-3 py-2 text-sm text-rose-300 hover:bg-rose-900/30"
            onClick={() => danger("clear_all", "Удалить ВСЕ сделки и статистику? Это необратимо.")}
          >
            Удалить все сделки
          </button>
        </div>
      </section>
    </div>
  );
}
