"use client";

import { CalendarDays, ChartCandlestick, Compass, Settings, Workflow } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useTrading } from "@/components/frame/trading";
import { stopTroubles, unresolvedOrders } from "@/components/today/attention";
import { useCopy } from "@/design-system/i18n";
import { resourceData } from "@/lib/trading/resource";

export function NavRail() {
  const pathname = usePathname();
  const { approvals, orders, attempts, schedules } = useTrading();
  const t = useCopy();
  const unresolved = unresolvedOrders(resourceData(orders) ?? [], attempts);
  const waiting = (resourceData(approvals)?.length ?? 0) + unresolved.orders.length + unresolved.attempts.length
    + (resourceData(schedules) ?? []).flatMap(stopTroubles).length;
  const links = [
    { href: "/", label: t("오늘", "Today"), icon: CalendarDays, badge: waiting },
    { href: "/chart", label: t("차트", "Chart"), icon: ChartCandlestick },
    { href: "/strategies", label: t("전략", "Strategies"), icon: Workflow },
    { href: "/discover", label: t("발굴", "Discover"), icon: Compass },
    { href: "/settings", label: t("설정", "Settings"), icon: Settings },
  ];
  return (
    <nav className="sl-nav" aria-label={t("화면", "Screens")}>
      {links.map(({ href, label, icon: Icon, badge }) => {
        const current = href === "/" ? pathname === "/" : pathname.startsWith(href);
        return (
          <Link key={href} href={href} aria-current={current ? "page" : undefined}>
            <span className="relative">
              <Icon size={19} aria-hidden strokeWidth={current ? 2.2 : 1.7} />
              {badge ? (
                <span data-testid="today-badge" className="sl-tabular absolute -top-1.5 left-3 min-w-4 rounded-full bg-warning px-1 text-center text-[11px] leading-4 font-semibold text-danger-foreground">
                  {badge}<span className="sr-only"> {t("건 확인 필요", "need attention")}</span>
                </span>
              ) : null}
            </span>
            {label}
          </Link>
        );
      })}
    </nav>
  );
}
