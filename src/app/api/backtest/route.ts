import { execFile } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";

export const dynamic = "force-dynamic";

const execFileAsync = promisify(execFile);

const ALLOWED_SOURCES = ["auto", "bybit", "cache", "synthetic"] as const;
const ALLOWED_METRICS = ["avg_pnl_usdt", "avg_pnl_pct", "avg_r", "total_pnl_usdt"] as const;

function reportFilePath() {
  return path.join(process.cwd(), "bot", "backtest_results.json");
}

async function readSavedReport() {
  try {
    const raw = await fs.readFile(reportFilePath(), "utf-8");
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export async function GET() {
  const report = await readSavedReport();
  return Response.json({ ok: true, report });
}

export async function POST(req: Request) {
  const body = (await req.json().catch(() => ({}))) as Record<string, unknown>;

  const source = ALLOWED_SOURCES.includes(body.source as (typeof ALLOWED_SOURCES)[number])
    ? String(body.source)
    : "auto";
  const metric = ALLOWED_METRICS.includes(body.metric as (typeof ALLOWED_METRICS)[number])
    ? String(body.metric)
    : "avg_pnl_usdt";

  const days = Math.max(14, Math.min(120, Math.round(Number(body.days) || 60)));
  const symbols = Math.max(4, Math.min(40, Math.round(Number(body.symbols) || 24)));
  const trials = Math.max(40, Math.min(800, Math.round(Number(body.trials) || 260)));
  const minTrades = Math.max(8, Math.min(250, Math.round(Number(body.minTrades) || 45)));
  const maxDd = Math.max(5, Math.min(60, Number(body.maxDd) || 25));
  const wfFolds = Math.max(2, Math.min(6, Math.round(Number(body.wfFolds) || 4)));
  const holdoutRatio = Math.max(0.15, Math.min(0.3, Number(body.holdoutRatio) || 0.2));
  const slippagePct = Math.max(0, Math.min(0.5, Number.isFinite(Number(body.slippagePct)) ? Number(body.slippagePct) : 0.08));
  const withRobustness = Boolean(body.withRobustness ?? false);
  const applyDb = Boolean(body.applyDb ?? false);

  const botDir = path.join(process.cwd(), "bot");
  const outPath = reportFilePath();

  const args = [
    "autotune.py",
    "--source",
    source,
    "--metric",
    metric,
    "--days",
    String(days),
    "--symbols",
    String(symbols),
    "--trials",
    String(trials),
    "--min-trades",
    String(minTrades),
    "--max-dd",
    String(maxDd),
    "--wf-folds",
    String(wfFolds),
    "--holdout-ratio",
    String(holdoutRatio),
    "--slippage-pct",
    String(slippagePct),
    "--out",
    outPath,
  ];
  if (!withRobustness) args.push("--no-robustness");
  if (applyDb) args.push("--apply-db");

  try {
    await execFileAsync("python3", args, {
      cwd: botDir,
      timeout: 240_000,
      maxBuffer: 12 * 1024 * 1024,
      env: process.env,
    });
    const report = await readSavedReport();
    return Response.json({ ok: true, report });
  } catch (err) {
    const message = err instanceof Error ? err.message : "Ошибка выполнения автонастройки";
    return Response.json({ ok: false, error: message }, { status: 500 });
  }
}
