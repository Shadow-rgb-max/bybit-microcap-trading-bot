import {
  bigint,
  boolean,
  doublePrecision,
  integer,
  jsonb,
  pgTable,
  serial,
  text,
  timestamp,
} from "drizzle-orm/pg-core";

// Настройки (одна строка id=1, JSON). Значения по умолчанию — в bot/config.py и src/lib/settings.ts
export const settings = pgTable("settings", {
  id: integer("id").primaryKey(),
  data: jsonb("data").notNull().default({}),
  updatedAt: timestamp("updated_at", { withTimezone: true }).defaultNow().notNull(),
});

// Состояние бота (одна строка id=1) + очередь команд из веб-интерфейса
export const botState = pgTable("bot_state", {
  id: integer("id").primaryKey(),
  status: text("status").notNull().default("offline"),
  message: text("message").notNull().default(""),
  heartbeatAt: timestamp("heartbeat_at", { withTimezone: true }),
  lastScanAt: timestamp("last_scan_at", { withTimezone: true }),
  startedAt: timestamp("started_at", { withTimezone: true }),
  scanned: integer("scanned").notNull().default(0),
  candidates: integer("candidates").notNull().default(0),
  scanMs: integer("scan_ms").notNull().default(0),
  proxiesBybit: integer("proxies_bybit").notNull().default(0),
  proxiesTg: integer("proxies_tg").notNull().default(0),
  bybitRoute: text("bybit_route").notNull().default("-"),
  tgOk: boolean("tg_ok"),
  command: text("command"),
});

// Скринер: микрокапы с оценкой «пережатости толпы»
export const screener = pgTable("screener", {
  symbol: text("symbol").primaryKey(),
  price: doublePrecision("price").notNull().default(0),
  change24h: doublePrecision("change_24h").notNull().default(0),
  change4h: doublePrecision("change_4h").notNull().default(0),
  turnover24h: doublePrecision("turnover_24h").notNull().default(0),
  oiValue: doublePrecision("oi_value").notNull().default(0),
  oiTurnover: doublePrecision("oi_turnover").notNull().default(0),
  oiChange1h: doublePrecision("oi_change_1h").notNull().default(0),
  oiChange4h: doublePrecision("oi_change_4h").notNull().default(0),
  funding: doublePrecision("funding").notNull().default(0), // % за 8ч
  buyRatio: doublePrecision("buy_ratio").notNull().default(0),
  score: doublePrecision("score").notNull().default(0),
  direction: text("direction").notNull().default("NONE"), // SHORT | LONG | NONE
  state: text("state").notNull().default("none"), // none | watch | ready | signal
  note: text("note").notNull().default(""),
  deep: boolean("deep").notNull().default(false),
  updatedAt: timestamp("updated_at", { withTimezone: true }).defaultNow().notNull(),
});

// Сигналы и сделки (виртуальное сопровождение каждого сигнала)
export const trades = pgTable("trades", {
  id: serial("id").primaryKey(),
  symbol: text("symbol").notNull(),
  side: text("side").notNull(), // LONG | SHORT
  entry: doublePrecision("entry").notNull(),
  sl: doublePrecision("sl").notNull(),
  slInitial: doublePrecision("sl_initial").notNull(),
  tp1: doublePrecision("tp1").notNull(),
  tp2: doublePrecision("tp2").notNull(),
  tp3: doublePrecision("tp3").notNull(),
  score: doublePrecision("score").notNull().default(0),
  reasons: text("reasons").notNull().default(""),
  funding: doublePrecision("funding").notNull().default(0),
  oiChange4h: doublePrecision("oi_change_4h").notNull().default(0),
  buyRatio: doublePrecision("buy_ratio").notNull().default(0),
  sizeUsdt: doublePrecision("size_usdt").notNull().default(0),
  leverage: doublePrecision("leverage").notNull().default(1),
  riskUsdt: doublePrecision("risk_usdt").notNull().default(0),
  status: text("status").notNull().default("open"), // open | closed
  tpHit: integer("tp_hit").notNull().default(0),
  realizedPct: doublePrecision("realized_pct").notNull().default(0),
  remaining: doublePrecision("remaining").notNull().default(1),
  exitPrice: doublePrecision("exit_price"),
  pnlPct: doublePrecision("pnl_pct"),
  pnlUsdt: doublePrecision("pnl_usdt"),
  closeReason: text("close_reason"),
  tgSent: boolean("tg_sent").notNull().default(false),
  lastCheckMs: bigint("last_check_ms", { mode: "number" }).notNull().default(0),
  openedAt: timestamp("opened_at", { withTimezone: true }).defaultNow().notNull(),
  closedAt: timestamp("closed_at", { withTimezone: true }),
});

export const botLogs = pgTable("bot_logs", {
  id: serial("id").primaryKey(),
  level: text("level").notNull().default("info"),
  message: text("message").notNull(),
  createdAt: timestamp("created_at", { withTimezone: true }).defaultNow().notNull(),
});
