// Определение настроек: консервативные значения по умолчанию (проверены Purged Walk-Forward + Holdout) и описание полей формы.

export const DEFAULTS = {
  bot_enabled: true,
  scan_interval_sec: 60,
  deep_top_n: 25,
  telegram_enabled: true,
  telegram_token: "",
  telegram_chat_id: "",
  notify_updates: true,
  proxy_mode: "direct_first",
  proxy_free_enabled: true,
  proxy_manual: "",
  proxy_for_bybit: true,
  min_turnover_usd: 300000,
  max_turnover_usd: 30000000,
  min_oi_usd: 150000,
  blacklist: "BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,BNBUSDT,DOGEUSDT,USDCUSDT",
  whitelist: "",
  funding_min_pct: 0.04,
  funding_strong_pct: 0.25,
  oi_change_min_pct: 5,
  oi_strong_pct: 20,
  ls_strong_skew: 0.15,
  oi_turnover_strong: 0.55,
  ext_min_pct: 5,
  min_score: 68,
  watch_score: 45,
  require_oi_drop: true,
  allow_long: true,
  allow_short: true,
  max_drop_atr: 2.5,
  sl_atr_buffer: 0.5,
  min_sl_pct: 2.8,
  max_sl_pct: 12,
  tp1_r: 1.3,
  tp2_r: 2.2,
  tp3_r: 3.8,
  tp1_share: 45,
  tp2_share: 35,
  signal_ttl_hours: 16,
  use_trailing: true,
  trail_atr_mult: 1.9,
  early_time_exit_hours: 4,
  early_time_min_r: 0.4,
  deposit_usd: 1000,
  risk_pct: 1,
  max_leverage: 10,
  fee_pct: 0.11,
  max_open: 5,
  cooldown_min: 480,
  max_signals_per_scan: 2,
};

export type Settings = typeof DEFAULTS;
export type SettingKey = keyof Settings;

export type Field = {
  key: SettingKey;
  label: string;
  type: "number" | "bool" | "text" | "password" | "textarea" | "select";
  hint?: string;
  options?: { value: string; label: string }[];
  step?: number;
};

export type Group = { title: string; description?: string; fields: Field[] };

export const GROUPS: Group[] = [
  {
    title: "Бот",
    fields: [
      { key: "bot_enabled", label: "Бот включён", type: "bool", hint: "Если выключить — скан приостанавливается" },
      { key: "scan_interval_sec", label: "Интервал скана, сек", type: "number", hint: "Минимум 20" },
      { key: "deep_top_n", label: "Кандидатов в глубокий анализ", type: "number", hint: "Чем больше — тем дольше скан через прокси" },
    ],
  },
  {
    title: "Telegram",
    description: "Создайте бота у @BotFather, узнайте chat_id (например, через @userinfobot) и нажмите /start у бота.",
    fields: [
      { key: "telegram_enabled", label: "Отправлять сигналы в Telegram", type: "bool" },
      { key: "telegram_token", label: "Токен бота", type: "password", hint: "123456:ABC-DEF…" },
      { key: "telegram_chat_id", label: "Chat ID", type: "text", hint: "Можно несколько через запятую" },
      { key: "notify_updates", label: "Уведомлять о TP / SL", type: "bool" },
    ],
  },
  {
    title: "Прокси",
    fields: [
      { key: "proxy_mode", label: "Режим", type: "select", options: [
        { value: "direct_first", label: "Сначала напрямую" },
        { value: "proxy_only", label: "Только прокси" },
        { value: "direct_only", label: "Только напрямую" },
      ]},
      { key: "proxy_free_enabled", label: "Собирать бесплатные прокси", type: "bool" },
      { key: "proxy_manual", label: "Свои прокси", type: "textarea", hint: "По одному в строке: http://ip:port или socks5://ip:port" },
      { key: "proxy_for_bybit", label: "Прокси для Bybit", type: "bool" },
    ],
  },
  {
    title: "Вселенная микрокапов",
    fields: [
      { key: "min_turnover_usd", label: "Мин. оборот 24ч, $", type: "number" },
      { key: "max_turnover_usd", label: "Макс. оборот 24ч, $", type: "number" },
      { key: "min_oi_usd", label: "Мин. Open Interest, $", type: "number" },
      { key: "blacklist", label: "Чёрный список", type: "textarea" },
      { key: "whitelist", label: "Белый список (пусто = все)", type: "textarea" },
    ],
  },
  {
    title: "Пережатая толпа",
    fields: [
      { key: "funding_min_pct", label: "Мин. |funding| %/8ч", type: "number", step: 0.01 },
      { key: "funding_strong_pct", label: "Funding на макс. баллы, %", type: "number", step: 0.01 },
      { key: "oi_change_min_pct", label: "Мин. рост OI 4ч, %", type: "number" },
      { key: "oi_strong_pct", label: "Рост OI 4ч на макс. баллы, %", type: "number" },
      { key: "ls_strong_skew", label: "Перекос L/S на макс. баллы", type: "number", step: 0.05 },
      { key: "oi_turnover_strong", label: "OI / оборот на макс. баллы", type: "number", step: 0.05 },
      { key: "ext_min_pct", label: "Растяжение цены за 4ч, %", type: "number" },
      { key: "min_score", label: "Порог сигнала (score)", type: "number" },
      { key: "watch_score", label: "Порог наблюдения (score)", type: "number" },
      { key: "require_oi_drop", label: "Ждать начала падения OI", type: "bool", hint: "Строже: меньше сделок, иногда лучше вход" },
    ],
  },
  {
    title: "Вход и выход",
    fields: [
      { key: "allow_short", label: "Разрешить SHORT (толпа в лонгах)", type: "bool" },
      { key: "allow_long", label: "Разрешить LONG (толпа в шортах)", type: "bool" },
      { key: "max_drop_atr", label: "Макс. отход от экстремума, ATR", type: "number", step: 0.1, hint: "Дальше — вход считается опоздавшим" },
      { key: "sl_atr_buffer", label: "Буфер стопа за экстремумом, ATR", type: "number", step: 0.1 },
      { key: "min_sl_pct", label: "Мин. стоп, %", type: "number", step: 0.1 },
      { key: "max_sl_pct", label: "Макс. стоп, %", type: "number", step: 0.1 },
      { key: "tp1_r", label: "TP1, R", type: "number", step: 0.1 },
      { key: "tp2_r", label: "TP2, R", type: "number", step: 0.1 },
      { key: "tp3_r", label: "TP3, R", type: "number", step: 0.1 },
      { key: "tp1_share", label: "Доля закрытия на TP1, %", type: "number" },
      { key: "tp2_share", label: "Доля закрытия на TP2, %", type: "number", hint: "Остаток закрывается на TP3 / трейлом" },
      { key: "signal_ttl_hours", label: "Время жизни сигнала, ч", type: "number" },
      { key: "use_trailing", label: "ATR-трейлинг после TP1", type: "bool", hint: "Вместо жёсткого BE" },
      { key: "trail_atr_mult", label: "Множитель ATR для трейла", type: "number", step: 0.1 },
      { key: "early_time_exit_hours", label: "Time-cut, часов", type: "number", hint: "0 = выкл. Если нет прогресса — закрыть остаток" },
      { key: "early_time_min_r", label: "Мин. прогресс для time-cut, R", type: "number", step: 0.1 },
    ],
  },
  {
    title: "Риск (виртуальный счёт)",
    fields: [
      { key: "deposit_usd", label: "Депозит, $", type: "number" },
      { key: "risk_pct", label: "Риск на сделку, %", type: "number", step: 0.1 },
      { key: "max_leverage", label: "Макс. плечо", type: "number" },
      { key: "fee_pct", label: "Комиссия за круг, %", type: "number", step: 0.01 },
      { key: "max_open", label: "Макс. открытых сигналов", type: "number" },
      { key: "cooldown_min", label: "Пауза по монете, мин", type: "number" },
      { key: "max_signals_per_scan", label: "Макс. сигналов за скан", type: "number" },
    ],
  },
];
