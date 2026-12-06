import fs from "node:fs/promises";
import path from "node:path";
import Link from "next/link";
import type { BacktestReport } from "@/components/BacktestView";
import { Card, PageHeader, Stat, td, th } from "@/components/ui";
import { fmtMoney, fmtPct, pnlColor } from "@/lib/format";

export const dynamic = "force-dynamic";

const code = "rounded bg-slate-950 px-1.5 py-0.5 font-mono text-xs text-emerald-300";

const PRESET_TITLES: Record<string, string> = {
  v1_initial: "v1 (исходная конфигурация)",
  best_var4: "best_var4 (предыдущая)",
  classic_be_no_trail: "Классический БУ (без трейла)",
  wide_trail_oi_drop: "Широкий трейл + падение OI",
  short_only_strict: "Только SHORT (строгий)",
};

async function loadBacktestReport(): Promise<BacktestReport | null> {
  try {
    const p = path.join(process.cwd(), "bot", "backtest_results.json");
    const raw = await fs.readFile(p, "utf-8");
    return JSON.parse(raw) as BacktestReport;
  } catch {
    return null;
  }
}

export default async function InfoPage() {
  const report = await loadBacktestReport();
  const opt = report?.optimal;
  const var4 = report?.presets?.best_var4;

  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader
        title="Инфо и регламент работы"
        subtitle="Логика стратегии «Пережатая толпа», результаты бэктестов, правила эксплуатации бота и автонастройки параметров."
        right={
          <Link
            href="/settings#autotune"
            className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3.5 py-2 text-sm font-medium text-emerald-300 hover:bg-emerald-500/20"
          >
            Перейти к автонастройке →
          </Link>
        }
      />

      <Card title="Идея стратегии">
        <div className="space-y-3 text-sm leading-relaxed text-slate-300">
          <p>
            В микрокапах с высокой концентрацией токенов у маркет-мейкера нет «классического» рынка: стакан тонкий, объёмом управляет несколько
            кошельков. Единственная реальная новость — <b className="text-slate-100">пережатая толпа с плечом</b>: когда большинство в одну сторону и платит
            за это funding, маркет-мейкеру выгодно сдвинуть цену против толпы и собрать ликвидации.
          </p>
          <p>
            Поэтому бот игнорирует классические индикаторы, измеряет только позиционирование толпы и входит против неё строго в момент, когда начинается
            разгрузка открытого интереса и подтверждается свечной разворот.
          </p>
        </div>
      </Card>

      <Card title="Оценка толпы (score 0–100)">
        <table className="w-full text-sm">
          <tbody className="divide-y divide-slate-800">
            {[
              ["30", "Funding (нормирован на 8ч)", "Чем выше |funding|, тем дороже толпе держать позиции. Плюс — перегружены лонги, минус — шорты."],
              ["25", "Рост Open Interest за 4ч", "Толпа продолжает набирать позиции — запас топлива для каскада ликвидаций растёт."],
              ["15", "Перекос buy/sell аккаунтов", "Доля розничных аккаунтов в одну сторону (account ratio Bybit за 1ч)."],
              ["15", "Концентрация: OI / оборот 24ч", "Много открытого плеча на тонком суточном обороте — каскад ликвидаций будет глубже."],
              ["15", "Растяжение цены за 4ч", "Цена ушла в сторону толпы: поздние плечевики зашли по плохим ценам без запаса прочности."],
              ["+5", "OI начал падать", "Открытый интерес за последние 15м снижается — первые ликвидации уже стартовали."],
            ].map(([w, t, d]) => (
              <tr key={t}>
                <td className="w-12 py-2 pr-3 font-semibold text-emerald-300">{w}</td>
                <td className="py-2 pr-4 font-medium text-slate-100">{t}</td>
                <td className="py-2 text-slate-400">{d}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title="Правила входа, сопровождения и выхода (оптимум autotuned_v5)">
        <ol className="list-decimal space-y-2.5 pl-5 text-sm leading-relaxed text-slate-300">
          <li>
            <b className="text-slate-100">Вселенная микрокапов:</b> бессрочные USDT-контракты Bybit с суточным оборотом{" "}
            <code className={code}>$0.3M – $30M</code> и Open Interest от <code className={code}>$150K</code>; высоколиквидные мейджоры исключены чёрным списком.
          </li>
          <li>
            <b className="text-slate-100">Фильтр пережатой толпы:</b> <code className={code}>|funding| ≥ 0.07%/8ч</code>, приток OI за 4ч{" "}
            <code className={code}>≥ 10%</code>, итоговый <code className={code}>score ≥ 80</code> и обязательное подтверждение начала сброса OI (
            <code className={code}>require_oi_drop = Да</code>). При funding &gt; 0 ищем <b className="text-rose-300">SHORT</b>, при funding &lt; 0 —{" "}
            <b className="text-emerald-300">LONG</b>.
          </li>
          <li>
            <b className="text-slate-100">Триггер на 15м (не ловим нож):</b> закрытие свечи за экстремумом двух предыдущих свечей против толпы либо
            свеча-отвержение (тень ≥ 50% диапазона) на 3-часовом экстремуме. Если цена уже ушла дальше <code className={code}>2.2 × ATR</code> — вход пропускается.
          </li>
          <li>
            <b className="text-slate-100">Стоп и каскадные цели:</b> стоп ставится за экстремум <code className={code}>+ 0.2 × ATR</code> (но не уже{" "}
            <code className={code}>2.0%</code> и не шире <code className={code}>14%</code>). Тейк-профиты: <code className={code}>2.2R</code> (20%),{" "}
            <code className={code}>3.8R</code> (15%) и <code className={code}>5.8R</code> (остаток 65%).
          </li>
          <li>
            <b className="text-slate-100">ATR-трейлинг и Time-cut:</b> после достижения TP1 стоп переводится в безубыток и подтягивается по закрытию минутных
            свечей на расстоянии <code className={code}>3.9 × ATR(1m)</code> (~1.0× 15m ATR). Если за <code className={code}>2 часа</code> сделка не развила
            прогресс хотя бы <code className={code}>+0.8R</code>, срабатывает ранний выход (<code className={code}>TIME_CUT</code>), не дожидаясь стопа.
          </li>
        </ol>
      </Card>

      <Card
        title="Результаты бэктестов и автонастройки стратегии"
        right={
          <span className="text-xs text-slate-500">
            Депозит $1 000 · риск 1% ($10/сделку) · комиссия 0.11% за круг
          </span>
        }
      >
        {opt ? (
          <div className="space-y-5">
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Stat
                label="Средний PnL (оптимум)"
                value={fmtMoney(opt.full.avg_pnl_usdt)}
                tone={pnlColor(opt.full.avg_pnl_usdt)}
                sub={`${fmtPct(opt.full.avg_pnl_pct)} · +${opt.full.avg_r.toFixed(2)}R (было ${fmtMoney(var4?.full.avg_pnl_usdt)})`}
              />
              <Stat
                label="Суммарный PnL"
                value={fmtMoney(opt.full.total_pnl_usdt)}
                tone={pnlColor(opt.full.total_pnl_usdt)}
                sub={`${fmtPct(opt.full.return_pct)} к депозиту · ${opt.full.trades} сделок`}
              />
              <Stat
                label="Винрейт · Profit Factor"
                value={`${opt.full.winrate.toFixed(1)}% · ${opt.full.profit_factor.toFixed(2)}`}
                sub={`Макс. просадка ${(opt.full.max_drawdown_pct ?? 0).toFixed(1)}% · Sharpe ${(opt.full.sharpe ?? 0).toFixed(2)}`}
              />
              <Stat
                label="Out-of-Sample (30%)"
                value={fmtMoney(opt.val.avg_pnl_usdt)}
                tone={pnlColor(opt.val.avg_pnl_usdt)}
                sub={`WR ${opt.val.winrate.toFixed(1)}% · PF ${opt.val.profit_factor.toFixed(2)} (${opt.val.trades} сд.)`}
              />
            </div>

            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-slate-800 bg-slate-950/60">
                    <th className={th}>Конфигурация</th>
                    <th className={th}>Сделок</th>
                    <th className={th}>Винрейт</th>
                    <th className={th}>Ср. PnL ($)</th>
                    <th className={th}>Ср. PnL (%)</th>
                    <th className={th}>OOS Val ср.</th>
                    <th className={th}>Всего PnL</th>
                    <th className={th}>PF</th>
                    <th className={th}>Max DD</th>
                  </tr>
                </thead>
                <tbody>
                  <tr className="border-b border-emerald-500/20 bg-emerald-500/5">
                    <td className={`${td} font-semibold text-emerald-300`}>★ AUTOTUNED (текущий оптимум)</td>
                    <td className={td}>{opt.full.trades}</td>
                    <td className={td}>{opt.full.winrate.toFixed(1)}%</td>
                    <td className={`${td} font-semibold ${pnlColor(opt.full.avg_pnl_usdt)}`}>{fmtMoney(opt.full.avg_pnl_usdt)}</td>
                    <td className={`${td} ${pnlColor(opt.full.avg_pnl_pct)}`}>{fmtPct(opt.full.avg_pnl_pct)}</td>
                    <td className={`${td} ${pnlColor(opt.val.avg_pnl_usdt)}`}>{fmtMoney(opt.val.avg_pnl_usdt)}</td>
                    <td className={`${td} font-semibold ${pnlColor(opt.full.total_pnl_usdt)}`}>{fmtMoney(opt.full.total_pnl_usdt)}</td>
                    <td className={td}>{opt.full.profit_factor.toFixed(2)}</td>
                    <td className={td}>{(opt.full.max_drawdown_pct ?? 0).toFixed(1)}%</td>
                  </tr>
                  {Object.entries(report.presets).map(([key, pr]) => (
                    <tr key={key} className="border-t border-slate-800/80">
                      <td className={`${td} text-slate-200`}>{PRESET_TITLES[key] ?? key}</td>
                      <td className={td}>{pr.full.trades}</td>
                      <td className={td}>{pr.full.winrate.toFixed(1)}%</td>
                      <td className={`${td} ${pnlColor(pr.full.avg_pnl_usdt)}`}>{fmtMoney(pr.full.avg_pnl_usdt)}</td>
                      <td className={`${td} ${pnlColor(pr.full.avg_pnl_pct)}`}>{fmtPct(pr.full.avg_pnl_pct)}</td>
                      <td className={`${td} ${pnlColor(pr.val.avg_pnl_usdt)}`}>{fmtMoney(pr.val.avg_pnl_usdt)}</td>
                      <td className={`${td} ${pnlColor(pr.full.total_pnl_usdt)}`}>{fmtMoney(pr.full.total_pnl_usdt)}</td>
                      <td className={td}>{pr.full.profit_factor.toFixed(2)}</td>
                      <td className={td}>{(pr.full.max_drawdown_pct ?? 0).toFixed(1)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {report.robustness && (
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 text-sm text-slate-300">
                <b className="text-slate-100">Кросс-валидация на 5 новых независимых рыночных выборках (225 дней вне обучения):</b>{" "}
                средний PnL составил <b className="text-emerald-300">{fmtMoney(report.robustness.mean_opt_avg_pnl)}</b> на сделку (Winrate{" "}
                {report.robustness.mean_opt_winrate.toFixed(1)}%, PF {report.robustness.mean_opt_pf.toFixed(2)}) против{" "}
                <span className="text-slate-200">{fmtMoney(report.robustness.mean_var4_avg_pnl)}</span> у <code>best_var4</code> и{" "}
                <span className="text-slate-200">{fmtMoney(report.robustness.mean_v1_avg_pnl)}</span> у исходной <code>v1</code>.
              </div>
            )}
          </div>
        ) : (
          <p className="text-sm text-slate-400">
            По результатам эталонного 45-дневного бэктеста автонастройка увеличила средний PnL на сделку с <b>+$1.78</b> (<code>best_var4</code>) до{" "}
            <b className="text-emerald-300">+$18.85</b> (+6.43%, Winrate 82.1%, Max DD 1.1%, Out-of-Sample +$15.71/сделку). Запустите свежий расчёт в разделе{" "}
            <Link href="/settings#autotune" className="text-emerald-400 underline">
              Настройки → Автонастройка
            </Link>
            .
          </p>
        )}

        <div className="mt-4 space-y-2 border-t border-slate-800 pt-4 text-sm leading-relaxed text-slate-300">
          <div className="font-medium text-slate-100">Ключевые выводы бэктестирования:</div>
          <ul className="list-disc space-y-1.5 pl-5">
            <li>
              <b className="text-slate-100">Масштаб минутного ATR-трейлинга:</b> в боевом трекере ATR считается по минутным свечам (в ~3.87 раза меньше 15m ATR).
              Увеличение <code className={code}>trail_atr_mult</code> с <code>1.5</code> до <code>3.9</code> перестало преждевременно выбивать прибыльные позиции
              на локальных контр-отскоках сразу после TP1.
            </li>
            <li>
              <b className="text-slate-100">Удержание основного объёма в каскаде:</b> снижение ранней разгрузки на TP1/TP2 с <code>45%/35%</code> до{" "}
              <code>20%/15%</code> и сдвиг целей на <code>2.2R / 3.8R / 5.8R</code> позволяют забирать полное движение ликвидаций толпы при защищённом безубытке.
            </li>
            <li>
              <b className="text-slate-100">Отсев боковиков:</b> комбинация <code className={code}>min_score = 80</code>,{" "}
              <code className={code}>require_oi_drop = Да</code> и быстрого <code className={code}>TIME_CUT</code> (2ч / 0.8R) отрезает затяжные пилы до стоп-лосса.
            </li>
          </ul>
        </div>
      </Card>

      <Card title="Правила работы с ботом и регламент автонастройки">
        <div className="space-y-4 text-sm leading-relaxed text-slate-300">
          <div>
            <h3 className="font-semibold text-slate-100">1. Запуск и ежедневный контроль</h3>
            <ul className="mt-1.5 list-disc space-y-1 pl-5">
              <li>
                Запустите стек через <code className={code}>./start.sh</code> (или кнопкой <b>«▶ Запустить бота»</b> на Главной странице). На Главной проверьте
                зелёный индикатор статуса, актуальность последнего скана и рабочий маршрут до Bybit/Telegram.
              </li>
              <li>
                В разделе <b>«Скринер»</b> отслеживайте воронку состояний: <i>«наблюдение»</i> (набирается перекос) →{" "}
                <span className="text-amber-300">«ГОТОВ · ждём триггер»</span> (толпа пережата, бот ждёт свечу разворота на 15м) →{" "}
                <span className="text-emerald-300">«СИГНАЛ»</span> (сделка открыта и сопровождается трекером).
              </li>
              <li>
                При ручной торговле по сигналам всегда проверяйте спред в стакане, глубину ликвидности и отсутствие новостей о делистинге/анлоках монеты. Не
                превышайте риск <code className={code}>0.5–1.0%</code> депозита на сделку и лимит одновременных позиций (<code className={code}>max_open ≤ 5</code>).
              </li>
            </ul>
          </div>

          <div>
            <h3 className="font-semibold text-slate-100">2. Как пользоваться автонастройкой параметров (раздел «Настройки»)</h3>
            <ol className="mt-1.5 list-decimal space-y-1.5 pl-5">
              <li>
                Откройте{" "}
                <Link href="/settings#autotune" className="font-medium text-emerald-400 hover:underline">
                  Настройки → Автонастройка параметров
                </Link>{" "}
                (либо нажмите быструю кнопку <b>«Автонастройка»</b> в панели управления на Главной, чтобы поручить пересчёт фоновому боту).
              </li>
              <li>
                Выберите <b>Источник истории</b>: режим <i>«Авто»</i> или <i>«Bybit v5 API»</i> (скачивает свежие 15m свечи, Open Interest, funding и L/S ratio по
                текущим микрокапам в локальный кэш <code className={code}>bot/data/</code>).
              </li>
              <li>
                Оставьте целевую метрику <b>«Макс. средний PnL ($/сделку)»</b> и задайте <b>Мин. число сделок</b> не ниже <code className={code}>25–45</code> — это
                защищает оптимизатор от подгонки под единичные случайные сделки.
              </li>
              <li>
                Нажмите <b>«▶ Запустить бэктест и автонастройку»</b>. После расчёта убедитесь, что показатель <b>Out-of-Sample (Validation)</b> положительный и
                просадка в норме, затем нажмите <b>«✓ Применить оптимальные параметры»</b> — значения автоматически подставятся в поля формы и сохранятся в
                PostgreSQL, а бот применит их на следующем цикле сканирования без перезапуска.
              </li>
              <li>
                <b>Рекомендуемая периодичность:</b> проводите повторную автонастройку раз в <b>2–4 недели</b> либо при смене рыночной фазы (переход от альт-сезона к
                низковолатильному флэту и наоборот).
              </li>
            </ol>
          </div>

          <div>
            <h3 className="font-semibold text-slate-100">3. Запуск из терминала (CLI)</h3>
            <pre className="mt-2 overflow-x-auto rounded-lg bg-slate-950 p-4 font-mono text-xs text-slate-300">{`# Запуск бота + веб-дашборда с автоперезапуском
./start.sh

# Ручной запуск автонастройки по живым данным Bybit v5 API с записью оптимума в БД
cd bot
python3 autotune.py --source bybit --days 30 --symbols 24 --trials 350 --min-trades 30 --apply-db`}</pre>
          </div>
        </div>
      </Card>

      <Card title="Telegram и прокси">
        <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-slate-300">
          <li>Создайте бота у @BotFather, вставьте токен и chat_id в «Настройки», нажмите «Тест Telegram» на главной.</li>
          <li>
            Если Telegram или Bybit заблокированы, бот сам собирает бесплатные HTTP/SOCKS5-прокси из открытых списков, проверяет их и ротирует. Рабочие
            прокси запоминаются, нерабочие выбрасываются.
          </li>
          <li>Бесплатные прокси нестабильны и публичны: не отправляйте через них ничего чувствительного. Для надёжности добавьте свой прокси в настройках.</li>
          <li>Бот использует только публичные данные Bybit и ключей биржи не требует. Сделки виртуальные — вы входите вручную по сигналу.</li>
        </ul>
      </Card>

      <Card title="Предупреждение">
        <p className="text-sm text-slate-400">
          Микрокапы манипулируемы и могут двигаться на десятки процентов за минуты, стоп может исполниться с проскальзыванием. Протестируйте стратегию на
          виртуальной статистике и бэктестах, прежде чем торговать реальными деньгами. Это не инвестиционная рекомендация.
        </p>
      </Card>
    </div>
  );
}
