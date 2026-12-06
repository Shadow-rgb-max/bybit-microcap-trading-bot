import fs from "node:fs/promises";
import path from "node:path";
import type { BacktestReport } from "@/components/BacktestView";
import SettingsForm from "@/components/SettingsForm";
import { PageHeader } from "@/components/ui";
import { getSettings } from "@/lib/queries";

export const dynamic = "force-dynamic";

async function loadBacktestReport(): Promise<BacktestReport | null> {
  try {
    const p = path.join(process.cwd(), "bot", "backtest_results.json");
    const raw = await fs.readFile(p, "utf-8");
    return JSON.parse(raw) as BacktestReport;
  } catch {
    return null;
  }
}

export default async function SettingsPage() {
  const [settings, report] = await Promise.all([getSettings(), loadBacktestReport()]);
  return (
    <div>
      <PageHeader
        title="Настройки и автонастройка"
        subtitle="Автоматический подбор оптимальных параметров на максимум среднего PnL и ручная конфигурация бота (подхватывается без перезапуска)."
      />
      <SettingsForm initial={settings} initialReport={report} />
    </div>
  );
}
