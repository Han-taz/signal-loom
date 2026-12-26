"use client";

import { useCopy } from "@/design-system/i18n";

export type Face = "graph" | "outline";

/** Chooses between the graph and the sentences where both do not fit. */
export function FaceSwitch({ face, onChange }: { face: Face; onChange: (face: Face) => void }) {
  const t = useCopy();
  return (
    <div role="group" aria-label={t("보는 방식", "View")} className="inline-flex rounded-md border border-border-strong p-px">
      {(["graph", "outline"] as const).map((id) => (
        <button key={id} type="button" aria-pressed={face === id} onClick={() => onChange(id)}
          className="h-6 rounded-sm px-2.5 text-xs whitespace-nowrap font-medium text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring aria-pressed:bg-accent aria-pressed:text-accent-foreground max-[759px]:h-9">
          {id === "graph" ? t("그래프", "Graph") : t("문장", "Sentences")}
        </button>
      ))}
    </div>
  );
}
