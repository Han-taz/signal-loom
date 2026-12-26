import type { ReactNode } from "react";

interface SectionHeaderProps {
  title: string;
  /** One line, only when the title cannot say it. */
  hint?: ReactNode;
  count?: number;
  actions?: ReactNode;
  level?: 1 | 2 | 3;
}

export function SectionHeader({ title, hint, count, actions, level = 2 }: SectionHeaderProps) {
  const Heading = `h${level}` as const;
  return (
    <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-3 gap-y-1">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
        <Heading className={level === 1 ? "text-lg font-semibold" : "text-sm font-semibold"}>
          {title}
          {count !== undefined && <span className="sl-tabular ml-1.5 font-normal text-muted-foreground">{count}</span>}
        </Heading>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
