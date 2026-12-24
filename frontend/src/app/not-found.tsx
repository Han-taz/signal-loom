"use client";

import { Compass, Home } from "lucide-react";
import Link from "next/link";

import { useI18n } from "@/design-system/i18n";

const COPY = {
  ko: {
    title: "페이지를 찾을 수 없습니다",
    description: "주소가 잘못되었거나 옮겨진 페이지입니다. 주문과 자동매매 상태에는 영향이 없습니다.",
    home: "홈으로 돌아가기",
  },
  en: {
    title: "Page not found",
    description: "The address is wrong or the page has moved. Orders and autopilot are not affected.",
    home: "Back to home",
  },
};

export default function NotFound() {
  const copy = COPY[useI18n().locale];
  return (
    <main className="mx-auto flex min-h-[60vh] max-w-lg flex-col items-center justify-center gap-4 p-6 text-center text-foreground">
      <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-border bg-surface text-muted-foreground">
        <Compass size={22} aria-hidden="true" />
      </div>
      <h1 className="text-lg font-semibold">{copy.title}</h1>
      <p className="text-sm text-muted-foreground">{copy.description}</p>
      <Link
        href="/"
        className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2 text-sm font-medium text-accent-foreground transition-opacity hover:opacity-90"
      >
        <Home size={14} aria-hidden="true" />
        <span>{copy.home}</span>
      </Link>
    </main>
  );
}
