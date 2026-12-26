"use client";

import { X } from "lucide-react";
import { useEffect, useRef } from "react";

import { Button } from "@/components/ui";
import { useCopy } from "@/design-system/i18n";

/** Every shortcut of the app. Opens with "?" and from the top bar. */
export function ShortcutHelp({ onClose }: { onClose: () => void }) {
  const t = useCopy();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    // jsdom has no showModal.
    if (element?.showModal) element.showModal();
    else element?.setAttribute("open", "");
  }, []);
  const mod = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent) ? "⌘" : "Ctrl+";
  const groups: [title: string, rows: [keys: string, what: string][]][] = [
    [t("어디서나", "Anywhere"), [
      ["/", t("종목 찾기", "Find a symbol")],
      ["1 ~ 5", t("오늘, 차트, 전략, 발굴, 설정", "Today, Chart, Strategies, Discover, Settings")],
      ["B", t("지금 종목의 매수 주문서 열기", "Open a buy ticket for the current symbol")],
      ["S", t("지금 종목의 매도 주문서 열기", "Open a sell ticket for the current symbol")],
      [`${mod}K`, t("AI에게 묻기", "Ask the AI")],
      [`${mod}.`, t("오른쪽 패널 열고 닫기", "Side panel on or off")],
      [`${mod}J`, t("아래 패널 열고 닫기", "Bottom panel on or off")],
      ["?", t("이 목록", "This list")],
    ]],
    [t("주문서", "Order ticket"), [
      ["Enter", t("값을 다 넣으면 주문 버튼으로. 한 번 더 누르면 보냄", "To the order button when it is ready. Press again to send")],
      ["Esc", t("열기 전 자리로", "Back to where you were")],
    ]],
    [t("표와 도구 막대", "Tables and toolbars"), [
      ["← → ↑ ↓", t("안에서 움직이기. Tab은 다음 구역으로", "Move inside. Tab goes to the next area")],
      ["Enter", t("줄 열기", "Open the row")],
    ]],
    [t("차트", "Chart"), [["Delete", t("고른 선 지우기", "Delete the selected line")], ["Esc", t("선 긋기 그만하기", "Stop drawing")]]],
    [t("전략 규칙", "Strategy rule"), [
      [`${mod}Z`, t("되돌리기", "Undo")], [`⇧${mod}Z`, t("다시 하기", "Redo")], [`${mod}S`, t("저장", "Save")],
      ["← → ↑ ↓", t("블록 사이 움직이기", "Move between blocks")],
    ]],
  ];
  return (
    <dialog ref={dialog} aria-labelledby="shortcut-title" onClose={onClose} onClick={(event) => { if (event.target === event.currentTarget) event.currentTarget.close(); }}
      className="m-auto w-[min(44rem,calc(100vw-2rem))] rounded-lg border border-border-strong bg-surface p-0 text-foreground shadow-xl backdrop:bg-black/40">
      <div className="flex items-center justify-between border-b border-border px-4 py-2">
        <h2 id="shortcut-title" className="text-sm font-semibold">{t("키보드로 쓰기", "Keyboard shortcuts")}</h2>
        <Button size="sm" variant="ghost" className="w-7 px-0" aria-label={t("닫기", "Close")} onClick={onClose}><X size={15} aria-hidden /></Button>
      </div>
      <div className="gap-6 p-4 sm:columns-2">
        {groups.map(([title, rows]) => (
          <section key={title} className="mb-4 break-inside-avoid">
            <h3 className="mb-1 text-xs font-semibold text-muted-foreground">{title}</h3>
            <dl className="space-y-1 text-sm">
              {rows.map(([keys, what]) => (
                <div key={keys + what} className="flex items-baseline gap-3">
                  <dt className="w-20 shrink-0"><kbd className="rounded-sm border border-border-strong px-1.5 py-0.5 text-xs whitespace-nowrap">{keys}</kbd></dt>
                  <dd>{what}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
    </dialog>
  );
}
