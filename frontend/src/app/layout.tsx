import "./globals.css";

import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { AppFrame } from "@/components/frame/AppFrame";
import { AppProviders } from "@/components/frame/AppProviders";
import { I18nProvider } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import { THEME_SCRIPT } from "@/design-system/theme-script";

export const metadata: Metadata = {
  title: "SignalLoom",
  description: "내 규칙으로 국내·미국 주식을 검증하고 모의투자로 운용합니다.",
};

export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // The inline script sets the theme attributes before React runs.
    <html lang="ko" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="antialiased">
        <I18nProvider>
          <ThemeProvider>
            <AppProviders>
              <AppFrame>{children}</AppFrame>
            </AppProviders>
          </ThemeProvider>
        </I18nProvider>
      </body>
    </html>
  );
}
