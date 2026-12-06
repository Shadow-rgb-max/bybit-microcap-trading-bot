import type { Metadata } from "next";
import type { ReactNode } from "react";
import Nav from "@/components/Nav";
import "./globals.css";

export const metadata: Metadata = {
  title: "Пережатая толпа — сигнальный бот Bybit",
  description: "Скринер и сигналы по микрокапам Bybit perpetual на основе перекоса позиций толпы.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ru">
      <body className="min-h-screen bg-slate-950 text-slate-200 antialiased">
        <Nav />
        <main className="mx-auto max-w-7xl px-4 py-6 md:ml-56 md:px-8 md:py-8">{children}</main>
      </body>
    </html>
  );
}
