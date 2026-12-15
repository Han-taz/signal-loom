import "./globals.css";

import type { Metadata } from "next";
import type { ReactNode } from "react";

import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";

export const metadata: Metadata = {
  title: "SignalLoom — 자동매매 운영 대시보드",
  description:
    "결정론적 리스크 관리, 한국투자증권(KIS) 국내·미국 주문 실행 모니터링 및 전역 킬 스위치 제어 대시보드.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko" data-theme="dark" data-market-palette="kr">
      <body className="min-h-screen antialiased">
        <I18nProvider>
          <ThemeProvider>{children}</ThemeProvider>
        </I18nProvider>
      </body>
    </html>
  );
}
