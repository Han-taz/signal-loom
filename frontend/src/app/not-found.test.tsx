import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import NotFound from "@/app/not-found";
import { I18nProvider } from "@/design-system/i18n";

afterEach(cleanup);

describe("404 page", () => {
  it.each([
    ["ko", "페이지를 찾을 수 없습니다", "홈으로 돌아가기"],
    ["en", "Page not found", "Back to home"],
  ] as const)("explains the missing page in %s and links home", (locale, title, home) => {
    render(
      <I18nProvider defaultLocale={locale}>
        <NotFound />
      </I18nProvider>,
    );
    expect(screen.getByRole("heading", { name: title })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: home })).toHaveAttribute("href", "/");
  });
});
