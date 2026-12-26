"use client";

import { useEffect, useState } from "react";

import { useTrading } from "@/components/frame/trading";
import { useCopy, useI18n } from "@/design-system/i18n";
import { describeMarket, marketState } from "@/lib/trading/market-calendar";
import { resourceData } from "@/lib/trading/resource";

/** Session state of both markets, from the shared calendar. */
export function MarketHours() {
  const { calendar } = useTrading();
  const { locale } = useI18n();
  const t = useCopy();
  // Set after mount, because the server's clock may disagree with the browser's.
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const timer = window.setInterval(() => setNow(new Date()), 30_000);
    return () => window.clearInterval(timer);
  }, []);
  if (!now) return null;
  const until = resourceData(calendar);
  const limits = !until ? t("휴장일을 읽지 못해 요일과 시각만으로 판단합니다.", "Holidays could not be read, so this is based on weekday and time only.")
    : until.calendar_status !== "ok" ? t(`${until.valid_until} 이후의 휴장일은 모릅니다.`, `Holidays after ${until.valid_until} are not known.`) : "";
  return (
    <span className="sl-top-item sl-top-optional" data-testid="market-states">
      {([["kr", t("국내", "KR")], ["us", t("미국", "US")]] as const).map(([region, label]) => {
        const { open, text, detail } = describeMarket(marketState(calendar, region, now), locale);
        return (
          <span key={region} className="inline-flex items-center gap-1" title={[detail, limits].filter(Boolean).join(" ")}>
            <span aria-hidden className={`size-1.5 rounded-full ${open ? "bg-success" : "border border-muted-foreground"}`} />{label} {text}
          </span>
        );
      })}
    </span>
  );
}
