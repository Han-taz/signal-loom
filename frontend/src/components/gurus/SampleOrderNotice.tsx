import type { SmartMoneyEvent } from "@/lib/smart-money-schemas";

/** Illustrative rows the backend serves when the official source is unset or unreachable. */
export function isSampleEvent(event: SmartMoneyEvent): boolean {
  return event.data_origin === "curated_snapshot" || event.data_origin === "unconfigured";
}

export function SampleOrderNotice({ ko }: { ko: boolean }) {
  return (
    <div className="mt-1 text-[11px] text-muted-foreground">
      {ko ? "예시 데이터라 주문할 수 없어요" : "Sample data, ordering is off"}
    </div>
  );
}
