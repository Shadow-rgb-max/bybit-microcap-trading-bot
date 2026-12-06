import { Card, PageHeader } from "@/components/ui";

export const dynamic = "force-dynamic";

const code = "rounded bg-slate-950 px-1.5 py-0.5 font-mono text-xs text-emerald-300";

export default function InfoPage() {
  return (
    <div className="max-w-4xl space-y-6">
      <PageHeader title="Инфо" subtitle="Логика стратегии, правила входа и выхода, запуск бота." />

      <Card title="Идея стратегии">
        <div className="space-y-3 text-sm leading-relaxed text-slate-300">
          <p>
            В микрокапах с высокой концентрацией токенов у маркет-мейкера нет «классического» рынка: стакан тонкий, объёмом управляет несколько
            кошельков. Единственная реальная новость — <b className="text-slate-100">пережатая толпа с плечом</b>: когда большинство в одну сторону и платит
            за это funding, маркет-мейкеру выгодно сдвинуть цену против толпы и собрать ликвидации.
          </p>
          <p>
            Поэтому бот игнорирует паттерны, уровни и индикаторы, а измеряет только позиционирование толпы и входит против неё в момент,
            когда её начинает выносить.
          </p>
        </div>
      </Card>

      <Card title="Оценка толпы (score 0–100)">
        <table className="w-full text-sm">
          <tbody className="divide-y divide-slate-800">
            {[
              ["30", "Funding (нормирован на 8ч)", "Чем выше |funding|, тем дороже толпе держать позиции. Плюс — перегружены лонги, минус — шорты."],
              ["25", "Рост Open Interest за 4ч", "Толпа продолжает набирать позиции — запас топлива для ликвидаций растёт."],
              ["15", "Перекос buy/sell аккаунтов", "Доля аккаунтов в одну сторону (account ratio Bybit)."],
              ["15", "Концентрация: OI / оборот 24ч", "Много плеча на тонком обороте — каскад ликвидаций будет глубже."],
              ["15", "Растяжение цены за 4ч", "Цена ушла в сторону толпы: толпа в плюсе, но у неё нет запаса прочности при откате."],
              ["+5", "OI начал падать", "Первые ликвидации уже идут — бонус."],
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

      <Card title="Вход и выход">
        <ol className="list-decimal space-y-2 pl-5 text-sm leading-relaxed text-slate-300">
          <li>
            <b className="text-slate-100">Вселенная:</b> USDT perpetual Bybit с оборотом 24ч в заданном диапазоне (по умолчанию $0.3–30M) и достаточным OI;
            мейджоры в чёрном списке. Проверьте концентрацию держателей токена вручную (вайтлист/блэклист в настройках).
          </li>
          <li>
            <b className="text-slate-100">Толпа:</b> |funding| ≥ порога и score ≥ порога сигнала (по умолчанию 65). Funding &gt; 0 → ищем{" "}
            <b className="text-rose-300">SHORT</b>, funding &lt; 0 → <b className="text-emerald-300">LONG</b>.
          </li>
          <li>
            <b className="text-slate-100">Триггер на 15м (не ловим нож):</b> закрытие за экстремумом двух предыдущих свечей против толпы либо свеча-отвержение с
            длинной тенью на экстремуме. Если цена уже ушла от экстремума дальше N×ATR — вход пропускается.
          </li>
          <li>
            <b className="text-slate-100">Стоп:</b> за экстремумом + буфер ATR (мин./макс. в %). <b className="text-slate-100">Цели:</b> 1R / 2R / 3.5R; на TP1
            закрывается 50% и стоп уходит в безубыток, на TP2 — 30%, остаток на TP3.
          </li>
          <li>
            <b className="text-slate-100">Риск:</b> размер позиции считается от процента риска на сделку и расстояния до стопа, плечо ограничено максимумом.
            Сигнал закрывается по таймауту, если не отработал за заданное время.
          </li>
        </ol>
      </Card>

      <Card title="Запуск бота">
        <div className="space-y-3 text-sm leading-relaxed text-slate-300">
          <p>
            Движок — Python (папка <code className={code}>bot/</code>). Веб-интерфейс только отображает данные и управляет настройками через PostgreSQL.
          </p>
          <pre className="overflow-x-auto rounded-lg bg-slate-950 p-4 font-mono text-xs text-slate-300">{`cd bot
pip install -r requirements.txt
python main.py`}</pre>
          <p>
            Либо нажмите «Запустить бота» на главной странице. Переменная <code className={code}>DATABASE_URL</code> берётся из окружения или <code className={code}>.env</code>.
          </p>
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
          виртуальной статистике, прежде чем торговать реальными деньгами. Это не инвестиционная рекомендация.
        </p>
      </Card>
    </div>
  );
}
