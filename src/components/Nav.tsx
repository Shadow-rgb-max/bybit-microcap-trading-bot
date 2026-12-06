"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const ITEMS = [
  { href: "/", label: "Главная", icon: "◧" },
  { href: "/screener", label: "Скринер", icon: "◎" },
  { href: "/trades", label: "Сделки", icon: "⇄" },
  { href: "/stats", label: "Статистика", icon: "▤" },
  { href: "/backtest", label: "Бэктест", icon: "◈" },
  { href: "/info", label: "Инфо", icon: "ⓘ" },
  { href: "/settings", label: "Настройки", icon: "⚙" },
];

export default function Nav() {
  const path = usePathname();
  return (
    <>
      {/* десктоп */}
      <aside className="fixed inset-y-0 left-0 hidden w-56 flex-col border-r border-slate-800 bg-slate-950 md:flex">
        <div className="px-5 py-5">
          <div className="text-[11px] uppercase tracking-[0.18em] text-slate-500">Bybit · Perp</div>
          <div className="mt-1 text-lg font-semibold text-slate-100">Пережатая толпа</div>
        </div>
        <nav className="flex flex-1 flex-col gap-1 px-3">
          {ITEMS.map((it) => {
            const active = it.href === "/" ? path === "/" : path.startsWith(it.href);
            return (
              <Link
                key={it.href}
                href={it.href}
                className={`flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm transition ${
                  active
                    ? "bg-emerald-500/10 text-emerald-300 ring-1 ring-emerald-500/30"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-100"
                }`}
              >
                <span className="w-4 text-center text-base">{it.icon}</span>
                {it.label}
              </Link>
            );
          })}
        </nav>
        <div className="px-5 py-4 text-[11px] leading-snug text-slate-600">
          Сигналы не являются инвестсоветом. Микрокапы — высокий риск.
        </div>
      </aside>

      {/* мобильный */}
      <header className="sticky top-0 z-20 border-b border-slate-800 bg-slate-950/95 backdrop-blur md:hidden">
        <div className="px-4 pt-3 text-sm font-semibold text-slate-100">Пережатая толпа · Bybit</div>
        <nav className="flex gap-1 overflow-x-auto px-2 py-2">
          {ITEMS.map((it) => {
            const active = it.href === "/" ? path === "/" : path.startsWith(it.href);
            return (
              <Link
                key={it.href}
                href={it.href}
                className={`whitespace-nowrap rounded-md px-3 py-1.5 text-sm ${
                  active ? "bg-emerald-500/15 text-emerald-300" : "text-slate-400"
                }`}
              >
                {it.label}
              </Link>
            );
          })}
        </nav>
      </header>
    </>
  );
}
