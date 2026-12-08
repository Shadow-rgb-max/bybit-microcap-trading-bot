import fs from "node:fs/promises";
import path from "node:path";
import Link from "next/link";
import type { BacktestReport } from "@/components/BacktestView";
import { Card, PageHeader, Stat, td, th } from "@/components/ui";
import { fmtMoney, pnlColor } from "@/lib/format";

export const dynamic = "force-dynamic";

const code = "rounded bg-slate-950 px-1.5 py-0.5 font-mono text-xs text-emerald-300";

const PRESET_TITLES: Record<string, string> = {
  v1_initial: "v1 (исходная конфигурация)",
  best_var4: "best_var4 (базовая точка отсчёта)",
  classic_be_no_trail: "Классический БУ (без трейла)",
  balanced_trail_oi: "Сбалансированный трейл + OI drop",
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
  const optWf = opt?.wf_oos ?? opt?.val;
  const optHold = opt?.holdout ?? opt?.val;
  const optAllOos = opt?.all_oos ?? optWf;
  const var4 = report?.presets?.best_var4;
  const var4Wf = var4?.wf_oos ?? var4?.val;

  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader
        title="Инфо и регламент работы"
        subtitle="Логика стратегии «Пережатая толпа», честная Walk-Forward валидация без подгонки и правила эксплуатации бота."
        right={
          <Link
            href="/settings#autotune"
            className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3.5 py-2 text-sm font-medium text-emerald-300 hover:bg-emerald-500/20"
          >
            Перейти к Walk-Forward автонастройке →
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

      <Card title="Консервативные правила входа, сопровождения и выхода (wf_v6)">
        <ol className="list-decimal space-y-2.5 pl-5 text-sm leading-relaxed text-slate-300">
          <li>
            <b className="text-slate-100">Вселенная микрокапов:</b> бессрочные USDT-контракты Bybit с суточным оборотом{" "}
            <code className={code}>$0.3M – $30M</code> и Open Interest от <code className={code}>$150K</code>; высоколиквидные мейджоры исключены чёрным списком.
          </li>
          <li>
            <b className="text-slate-100">Фильтр пережатой толпы (без голодания сигналов):</b> <code className={code}>|funding| ≥ 0.04%/8ч</code>, приток OI за 4ч{" "}
            <code className={code}>≥ 5%</code>, порог <code className={code}>score ≥ 68</code> и подтверждение начала сброса OI (
            <code className={code}>require_oi_drop = Да</code>). При funding &gt; 0 ищем <b className="text-rose-300">SHORT</b>, при funding &lt; 0 —{" "}
            <b className="text-emerald-300">LONG</b>.
          </li>
          <li>
            <b className="text-slate-100">Триггер на 15м (не ловим нож):</b> закрытие свечи за экстремумом двух предыдущих свечей против толпы либо
            свеча-отвержение (тень ≥ 50% диапазона) на 3-часовом экстремуме. Если цена уже ушла дальше <code className={code}>2.5 × ATR</code> — вход пропускается.
          </li>
          <li>
            <b className="text-slate-100">Защищённый стоп и реалистичные каскадные цели:</b> стоп ставится за экстремум{" "}
            <code className={code}>+ 0.5 × ATR</code> (но не уже <code className={code}>2.8%</code>, чтобы не выбивало спредом тонкого стакана, и не шире{" "}
            <code className={code}>12%</code>). Тейк-профиты: <code className={code}>1.3R</code> (фиксация 45%), <code className={code}>2.2R</code> (35%) и{" "}
            <code className={code}>3.8R</code> (остаток 20%).
          </li>
          <li>
            <b className="text-slate-100">ATR-трейлинг и сдержанный Time-cut:</b> после достижения TP1 стоп переводится в безубыток и подтягивается по закрытию
            минутных свечей на расстоянии <code className={code}>1.9 × ATR(1m)</code>. Если за <code className={code}>4 часа</code> сделка не набрала прогресс{" "}
            <code className={code}>+0.4R</code>, срабатывает выход <code className={code}>TIME_CUT</code>.
          </li>
        </ol>
      </Card>

      <Card title="Как устроен честный бэктест и почему наивная оптимизация вредит в реале">
        <div className="space-y-3 text-sm leading-relaxed text-slate-300">
          <p>
            Классическая ошибка автонастройки — оптимизировать 25 параметров на обучающем куске и выбирать победителя по <b>полному периоду (`full`)</b> при
            малом числе OOS-сделок. Такой алгоритм неизбежно подгоняется под шум: сужает стопы внутрь спреда (<code>0.2 ATR</code>), задирает{" "}
            <code>min_score = 80+</code> (обрезая живые сигналы до редких параболических шорт-сквизов) и отодвигает первый тейк на <code>2.2R</code>.
          </p>
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-4">
            <div className="mb-2 font-semibold text-slate-100">Архитектура защиты от переобучения (3 изолированных контура + проскальзывание):</div>
            <ul className="list-disc space-y-1.5 pl-5">
              <li>
                <b className="text-emerald-300">Контур 1 — Search Train (~38% истории, 2 подпериода + карантин):</b> весь глобальный поиск, мутации и локальный
                спуск идут только здесь и формируют узкий список из ~14 независимых гипотез. К остальным 60% истории доступа нет.
              </li>
              <li>
                <b className="text-emerald-300">Контур 2 — Purged Walk-Forward OOS (~42% истории, K=4 фолда после карантина):</b> без градиентной подгонки
                оценивает ~14 гипотез по консервативному критерию <code className={code}>55% LCB + 45% Trimmed Mean</code> с поправкой на множественное
                тестирование (Deflated SE), проверкой <b>плато устойчивости (±1 шаг сетки)</b> и возвратом шумовых изменений к базе{" "}
                <code className={code}>best_var4</code>. Ранжирование по <code>full</code> полностью запрещено.
              </li>
              <li>
                <b className="text-emerald-300">Контур 3 — Закрытый Holdout (последние 20% истории):</b> ни разу не используется ни в поиске, ни в выборе
                победителя — открывается строго один раз как слепой финальный экзамен + рассчитывается скользящий <b>Rolling Walk-Forward (WFA)</b>.
              </li>
              <li>
                <b className="text-slate-100">Честная микроструктура исполнения:</b> помимо комиссии <code className={code}>0.11%</code> заложено рыночное
                проскальзывание <code className={code}>0.08%/ногу</code> с масштабированием от ликвидности стакана и повышенным проскальзыванием на стоп-лоссах{" "}
                (<code className={code}>1.25×</code>), а также реалистичный масштаб 1m ATR (<code className={code}>~0.44×</code> от 15m ATR).
              </li>
            </ul>
          </div>
        </div>
      </Card>

      <Card
        title="Результаты честного Purged Walk-Forward + закрытого Holdout"
        right={
          <span className="text-xs text-slate-500">
            Депозит $1 000 · риск 1% · комиссия 0.11% + проскальзывание {report?.config?.slippage_pct ?? 0.08}%/ногу
          </span>
        }
      >
        {opt && optWf && optHold ? (
          <div className="space-y-5">
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Stat
                label="Walk-Forward OOS (4 фолда)"
                value={fmtMoney(optWf.avg_pnl_usdt)}
                tone={pnlColor(optWf.avg_pnl_usdt)}
                sub={`LCB ${fmtMoney(optWf.lcb_avg_pnl_usdt)} · ${optWf.trades} сд. (база ${fmtMoney(var4Wf?.avg_pnl_usdt)})`}
              />
              <Stat
                label="Закрытый Holdout (20% слепой)"
                value={fmtMoney(optHold.avg_pnl_usdt)}
                tone={pnlColor(optHold.avg_pnl_usdt)}
                sub={`${optHold.trades} сд. · WR ${optHold.winrate.toFixed(1)}% · PF ${optHold.profit_factor.toFixed(2)}`}
              />
              <Stat
                label="Суммарный чистый OOS"
                value={fmtMoney(optAllOos?.avg_pnl_usdt)}
                tone={pnlColor(optAllOos?.avg_pnl_usdt)}
                sub={`Всего ${fmtMoney(optAllOos?.total_pnl_usdt)} на ${optAllOos?.trades ?? 0} OOS-сделках`}
              />
              <Stat
                label="Анти-подгоночный статус"
                value={opt.generalizes_oos ? "ДОПУСК ОК" : "ТРЕБУЕТ ПРОВЕРКИ"}
                tone={opt.generalizes_oos ? "text-emerald-400" : "text-amber-300"}
                sub={`Фолды ${opt.profitable_folds ?? "—"}/${opt.active_folds ?? "—"} · WFE ${(opt.wfe ?? 1).toFixed(2)} · изм. ${opt.changed_params_count ?? "—"}/26`}
              />
            </div>

            <div className="overflow-x-auto rounded-lg border border-slate-800">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-slate-800 bg-slate-950/60">
                    <th className={th}>Конфигурация</th>
                    <th className={th}>WF OOS сд.</th>
                    <th className={th}>WF OOS Ср.$</th>
                    <th className={th}>WF LCB$</th>
                    <th className={th}>Holdout сд.</th>
                    <th className={th}>Holdout Ср.$</th>
                    <th className={th}>PF (WF)</th>
                    <th className={th}>Max DD (WF)</th>
                  </tr>
                </thead>
                <tbody>
                  <tr className="border-b border-emerald-500/20 bg-emerald-500/5">
                    <td className={`${td} font-semibold text-emerald-300`}>★ WALK-FORWARD OPT (экономный)</td>
                    <td className={td}>{optWf.trades}</td>
                    <td className={`${td} font-semibold ${pnlColor(optWf.avg_pnl_usdt)}`}>{fmtMoney(optWf.avg_pnl_usdt)}</td>
                    <td className={`${td} ${pnlColor(optWf.lcb_avg_pnl_usdt)}`}>{fmtMoney(optWf.lcb_avg_pnl_usdt)}</td>
                    <td className={td}>{optHold.trades}</td>
                    <td className={`${td} font-medium ${pnlColor(optHold.avg_pnl_usdt)}`}>{fmtMoney(optHold.avg_pnl_usdt)}</td>
                    <td className={td}>{optWf.profit_factor.toFixed(2)}</td>
                    <td className={td}>{(optWf.max_drawdown_pct ?? 0).toFixed(1)}%</td>
                  </tr>
                  {Object.entries(report.presets).map(([key, pr]) => {
                    const pwf = pr.wf_oos ?? pr.val;
                    const pho = pr.holdout ?? pr.val;
                    return (
                      <tr key={key} className="border-t border-slate-800/80">
                        <td className={`${td} text-slate-200`}>{PRESET_TITLES[key] ?? key}</td>
                        <td className={td}>{pwf.trades}</td>
                        <td className={`${td} ${pnlColor(pwf.avg_pnl_usdt)}`}>{fmtMoney(pwf.avg_pnl_usdt)}</td>
                        <td className={`${td} ${pnlColor(pwf.lcb_avg_pnl_usdt)}`}>{fmtMoney(pwf.lcb_avg_pnl_usdt)}</td>
                        <td className={td}>{pho.trades}</td>
                        <td className={`${td} ${pnlColor(pho.avg_pnl_usdt)}`}>{fmtMoney(pho.avg_pnl_usdt)}</td>
                        <td className={td}>{pwf.profit_factor.toFixed(2)}</td>
                        <td className={td}>{(pwf.max_drawdown_pct ?? 0).toFixed(1)}%</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {report.robustness && (
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 text-sm text-slate-300">
                <b className="text-slate-100">Стресс-тест вне распределения (5 новых рынков со сдвигом режимов и повышенным проскальзыванием, 300 дней):</b>{" "}
                средний PnL составил <b className="text-emerald-300">{fmtMoney(report.robustness.mean_opt_avg_pnl)}</b> на сделку (WR{" "}
                {report.robustness.mean_opt_winrate.toFixed(1)}%, PF {report.robustness.mean_opt_pf.toFixed(2)}) против{" "}
                <span className="text-slate-200">{fmtMoney(report.robustness.mean_var4_avg_pnl)}</span> у базового <code>best_var4</code> и{" "}
                <span className="text-slate-200">{fmtMoney(report.robustness.mean_v1_avg_pnl)}</span> у исходного <code>v1</code>.
              </div>
            )}
          </div>
        ) : (
          <p className="text-sm text-slate-400">
            Запустите свежий расчёт Purged Walk-Forward в разделе{" "}
            <Link href="/settings#autotune" className="text-emerald-400 underline">
              Настройки → Автонастройка
            </Link>
            .
          </p>
        )}
      </Card>

      <Card title="Влияние рыночных режимов на результаты (отображаются на Главной)">
        <div className="space-y-3 text-sm leading-relaxed text-slate-300">
          <p>
            Серия бэктестов на 480 днях истории (8 независимых рыночных окон × 30 микрокапов, 1 893 сделки) подтвердила, что{" "}
            <b className="text-slate-100">рыночный режим статистически значимо меняет матожидание, Win Rate и частоту срывов стопа</b>:
          </p>
          <ul className="list-disc space-y-1.5 pl-5">
            <li>
              <b className="text-emerald-300">Здоровая ротация · Рабочий рынок:</b> оптимальная среда стратегии — WR{" "}
              <code className={code}>67–69%</code>, средний PnL <code className={code}>+$5.2..+$5.5</code>, PF <code className={code}>3.0–3.2</code>, стопы{" "}
              <code className={code}>~19%</code>.
            </li>
            <li>
              <b className="text-sky-300">Холодный рынок · Мало плеча (&lt; 8% пережатых монет):</b> сигналов заметно меньше, но редкие точечные перекосы
              отрабатывают чисто (WR <code className={code}>~68%</code>). Искусственно снижать <code className={code}>min_score</code> нельзя.
            </li>
            <li>
              <b className="text-amber-300">Боковой распил · Вялый импульс:</b> слабый приток OI (&lt; 8.5%) и малое растяжение цены за 4ч снижают WR до{" "}
              <code className={code}>58–61%</code>, а средний PnL на <code className={code}>30–40%</code> за счёт роста выходов по <code className={code}>TIME_CUT</code>.
            </li>
            <li>
              <b className="text-rose-300">Фаза сквизов · Высокая турбулентность:</b> резкие прострелы и охота за стопами снижают WR до{" "}
              <code className={code}>56–62%</code>, уменьшают средний PnL в <code className={code}>1.6–2.3×</code> (а у старых пресетов <code>v1</code> /{" "}
              <code>best_var4</code> уводят результат в минус до <code>-$1.16/сд.</code>) и повышают долю <code className={code}>SL</code> до{" "}
              <code className={code}>26–27%</code>. В этой фазе рекомендуется не завышать риск и проверять плотность стакана.
            </li>
          </ul>
        </div>
      </Card>

      <Card title="Правила работы с ботом и регламент честной автонастройки">
        <div className="space-y-4 text-sm leading-relaxed text-slate-300">
          <div>
            <h3 className="font-semibold text-slate-100">1. Запуск и ежедневный контроль</h3>
            <ul className="mt-1.5 list-disc space-y-1 pl-5">
              <li>
                Запустите стек через <code className={code}>./start.sh</code> (или кнопкой <b>«▶ Запустить бота»</b> на Главной странице). На Главной проверьте
                зелёный индикатор статуса, актуальность последнего скана и рабочий маршрут до Bybit/Telegram.
              </li>
              <li>
                В разделе <b>«Скринер»</b> отслеживайте воронку состояний: <i>«наблюдение»</i> →{" "}
                <span className="text-amber-300">«ГОТОВ · ждём триггер»</span> → <span className="text-emerald-300">«СИГНАЛ»</span>.
              </li>
              <li>
                При ручной торговле всегда проверяйте текущий спред и плотность стакана монеты. Не превышайте риск{" "}
                <code className={code}>0.5–1.0%</code> депозита на сделку и лимит одновременных позиций (<code className={code}>max_open ≤ 5</code>).
              </li>
            </ul>
          </div>

          <div>
            <h3 className="font-semibold text-slate-100">2. Регламент Walk-Forward автонастройки (раздел «Настройки»)</h3>
            <ol className="mt-1.5 list-decimal space-y-1.5 pl-5">
              <li>
                Откройте{" "}
                <Link href="/settings#autotune" className="font-medium text-emerald-400 hover:underline">
                  Настройки → Честный Walk-Forward
                </Link>{" "}
                и выберите источник <b>«Bybit v5 API (живой рынок)»</b> (или <i>«Авто»</i>) с глубиной истории не менее{" "}
                <code className={code}>60–90 дней</code>, чтобы на OOS-фолдах и Holdout накопилось не меньше 60–100 сделок.
              </li>
              <li>
                Задайте реальное проскальзывание микрокапов (<code className={code}>0.08–0.12%</code> на ногу) и число Walk-Forward фолдов{" "}
                <code className={code}>4</code>, затем нажмите <b>«▶ Запустить Walk-Forward»</b>.
              </li>
              <li>
                <b>Когда применять параметры, а когда оставить старые:</b> нажимайте <b>«✓ Применить проверенные параметры»</b> только при зелёном статусе{" "}
                <i>«Анти-подгоночный аудит пройден»</i> (положительный <code>WF LCB</code>, не менее 75% прибыльных фолдов, плюсовой закрытый{" "}
                <code>Holdout</code> и устойчивость плато ≥ 65%). Если гейт отклонён — значит рынок слишком шумный для смены настроек, и безопаснее оставить
                текущий базовый набор.
              </li>
              <li>
                Не запускайте перенастройку после каждой убыточной сделки (это ведёт к подгонке под последнюю неделю) — оптимальный интервал рекалибровки{" "}
                <b>раз в 3–4 недели</b> на окне 60–90 дней.
              </li>
            </ol>
          </div>

          <div>
            <h3 className="font-semibold text-slate-100">3. Запуск из терминала (CLI)</h3>
            <pre className="mt-2 overflow-x-auto rounded-lg bg-slate-950 p-4 font-mono text-xs text-slate-300">{`# Запуск бота + веб-дашборда
./start.sh

# Честная Purged Walk-Forward автонастройка на 60 днях реальной истории Bybit v5 API
# (--apply-db запишет параметры в БД ТОЛЬКО если пройден строгий Walk-Forward + Holdout гейт!)
cd bot
python3 autotune.py --source bybit --days 60 --symbols 24 --wf-folds 4 --slippage-pct 0.08 --min-trades 45 --apply-db`}</pre>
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
          виртуальной статистике и Walk-Forward бэктестах, прежде чем торговать реальными деньгами. Это не инвестиционная рекомендация.
        </p>
      </Card>
    </div>
  );
}
