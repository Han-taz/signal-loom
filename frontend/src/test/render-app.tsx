import { render } from "@testing-library/react";
import type { ReactElement } from "react";

import { AppFrame } from "@/components/frame/AppFrame";
import { AppProviders } from "@/components/frame/AppProviders";
import { TopBar } from "@/components/frame/TopBar";
import { ThemeControls } from "@/components/ui";
import { I18nProvider, type Locale } from "@/design-system/i18n";
import { ThemeProvider } from "@/design-system/theme-provider";
import type { SignalLoomApiClient } from "@/lib/api";
import { navigation } from "@/test/navigation";

interface RenderAppOptions {
  client: SignalLoomApiClient;
  path?: string;
  /** 0, the default, reads everything once. */
  pollIntervalMs?: number;
  locale?: Locale;
  /** `full` has the real ticket and dock. `bar` has only the top bar, which renders much faster. */
  frame?: "full" | "bar";
  /** Adds the display settings, to change language or colors during a test. */
  display?: boolean;
}

/** Renders a screen the way the root layout does, against a given server. */
export function renderApp(screen: ReactElement, { client, path = "/", locale, frame = "full", display, pollIntervalMs = 0 }: RenderAppOptions) {
  navigation.path = path;
  const content = <>{display && <ThemeControls />}{screen}</>;
  return render(
    <I18nProvider defaultLocale={locale}>
      <ThemeProvider>
        <AppProviders apiClient={client} pollIntervalMs={pollIntervalMs}>{frame === "full" ? <AppFrame>{content}</AppFrame> : <><TopBar /><main>{content}</main></>}</AppProviders>
      </ThemeProvider>
    </I18nProvider>,
  );
}
