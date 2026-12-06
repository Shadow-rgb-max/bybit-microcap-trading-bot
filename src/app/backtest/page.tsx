import fs from "node:fs/promises";
import path from "node:path";
import BacktestView, { type BacktestReport } from "@/components/BacktestView";
import { PageHeader } from "@/components/ui";

export const dynamic = "force-dynamic";

async function loadInitialReport(): Promise<BacktestReport | null> {
  try {
    const p = path.join(process.cwd(), "bot", "backtest_results.json");
    const raw = await fs.readFile(p, "utf-8");
    return JSON.parse(raw) as BacktestReport;
  } catch {
    return null;
  }
}

export default async function BacktestPage() {
  const report = await loadInitialReport();
  return (
    <div>
      <PageHeader
        title="Бэктест и автонастройка"
        subtitle="Многоэтапный поиск оптимальных параметров стратегии «Пережатая толпа» на максимум среднего PnL с валидацией вне выборки."
      />
      <BacktestView initial={report} />
    </div>
  );
}
