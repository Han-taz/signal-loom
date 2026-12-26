"use client";

import { ChevronUp, SlidersHorizontal } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Alert, Button, Input, Select } from "@/components/ui";
import { useCopy, useI18n } from "@/design-system/i18n";
import { compareDecimal, formatAmount, percent, shiftDecimal } from "@/lib/format";
import type { Assumptions, RunSettings } from "@/lib/quant";
import { DecimalStringSchema } from "@/lib/schemas";

interface AssumptionsBarProps {
  /** What the numbers on screen rest on. Null before the first test. */
  assumptions: Assumptions | null;
  whatIf: boolean;
  busy: boolean;
  onRun: (settings: RunSettings) => void;
}

/** Percent text to a fraction: "0.015" becomes "0.00015". Null when it is not a number from 0 to 3. */
function rateFrom(raw: string): string | null {
  const text = DecimalStringSchema.safeParse(raw.trim()).data;
  if (text === undefined || compareDecimal(text, "0") < 0 || compareDecimal(text, "3") > 0) return null;
  return shiftDecimal(text, -2);
}

/** The line that every number depends on. It stays at the bottom of the tab and opens into a form. */
export function AssumptionsBar({ assumptions: a, whatIf, busy, onRun }: AssumptionsBarProps) {
  const t = useCopy();
  const { locale } = useI18n();
  const [open, setOpen] = useState(false);

  const facts = a && [
    `${a.first_day} ~ ${a.last_day}`,
    t(`거래일 ${a.sessions.toLocaleString("en-US")}일`, `${a.sessions.toLocaleString("en-US")} sessions`),
    a.symbols.every(({ basis }) => basis === "split_adjusted") ? t("분할 반영, 배당 제외 가격", "Prices adjusted for splits, without dividends") : t("분할·배당 반영 가격", "Prices adjusted for splits and dividends"),
    `${t("수수료", "Commission")} ${percent(a.commission_rate)}`,
    `${t("매도 세금", "Sell tax")} ${a.sell_tax_rate === null ? t("날짜별 법정 세율", "statutory by date") : percent(a.sell_tax_rate)}`,
    `${t("슬리피지", "Slippage")} ${percent(a.slippage_rate)}`,
    a.fill_timing === "next_open" ? t("다음 날 시가에 체결", "Filled at the next open") : t("그날 종가에 체결", "Filled at the same close"),
    formatAmount(a.initial_cash, a.currency, locale),
    `${t("시세 받은 때", "Prices fetched")} ${new Date(Math.min(...a.symbols.map(({ fetched_at_utc }) => Date.parse(fetched_at_utc)))).toLocaleString(locale, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}`,
    `${t("무작위 번호", "Seed")} ${a.seed}`,
  ];
  return (
    <section aria-label={t("시험 가정", "Test assumptions")} data-testid="assumptions" className="shrink-0 border-t border-border-strong bg-surface">
      {open && <SettingsForm key={JSON.stringify(a)} assumptions={a} whatIf={whatIf} busy={busy} onRun={(settings) => { setOpen(false); onRun(settings); }} />}
      <div className="flex items-center gap-2 px-4 py-1">
        <span className="shrink-0 text-xs font-medium">{whatIf ? t("바꾼 가정", "Changed assumptions") : t("가정", "Assumptions")}</span>
        <p className="sl-tabular min-w-0 flex-1 overflow-x-auto text-xs whitespace-nowrap text-muted-foreground" tabIndex={0}>
          {facts ? facts.join(" · ") : t("10년 일봉, 기본 수수료·세금·슬리피지, 다음 날 시가에 체결", "Ten years of daily bars, default commission, tax and slippage, filled at the next open")}
        </p>
        <Button size="sm" variant="outline" aria-expanded={open} onClick={() => setOpen((current) => !current)}>
          {open ? <ChevronUp size={13} aria-hidden className="rotate-180" /> : <SlidersHorizontal size={13} aria-hidden />}{open ? t("닫기", "Close") : t("바꾸기", "Change")}
        </Button>
      </div>
    </section>
  );
}

function SettingsForm({ assumptions: a, whatIf, busy, onRun }: AssumptionsBarProps) {
  const t = useCopy();
  const [start, setStart] = useState(a?.first_day ?? "");
  const [end, setEnd] = useState(a?.last_day ?? "");
  const [cash, setCash] = useState(a?.initial_cash ?? "");
  const [commission, setCommission] = useState(a ? shiftDecimal(a.commission_rate, 2) : "");
  const [slippage, setSlippage] = useState(a ? shiftDecimal(a.slippage_rate, 2) : "");
  const [tax, setTax] = useState(a?.sell_tax_rate ? shiftDecimal(a.sell_tax_rate, 2) : "");
  const [timing, setTiming] = useState<"next_open" | "same_close">(a?.fill_timing ?? "next_open");
  const [seed, setSeed] = useState(String(a?.seed ?? 0));
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    const rates = [commission, slippage, tax].map((raw) => raw.trim() === "" ? null : rateFrom(raw));
    const wrongRate = [commission, slippage, tax].some((raw, index) => raw.trim() !== "" && rates[index] === null);
    const money = cash.trim() === "" ? null : DecimalStringSchema.safeParse(cash.replaceAll(",", "").trim()).data;
    if (wrongRate) return setError(t("비율은 0에서 3 사이의 숫자(%)로 적으세요.", "Write rates as a percentage from 0 to 3."));
    if (money === undefined || (money !== null && compareDecimal(money, "0") <= 0)) return setError(t("시작 금액은 0보다 큰 숫자여야 합니다.", "Starting cash must be a number above zero."));
    if (start && end && start >= end) return setError(t("시작일이 마지막 날보다 앞서야 합니다.", "The start must be before the end."));
    if (!/^\d{1,9}$/.test(seed.trim())) return setError(t("무작위 번호는 0 이상의 정수입니다.", "The seed is a whole number from 0."));
    setError(null);
    // A default that was not touched stays a default. Written out, a date would cut off later prices.
    const changed = <T,>(value: T, shown: T): T | null => !whatIf && value === shown ? null : value;
    onRun({
      start: changed(start || null, a?.first_day ?? null), end: changed(end || null, a?.last_day ?? null), initial_cash: changed(money, a?.initial_cash ?? null),
      commission_rate: changed(rates[0] ?? null, a?.commission_rate ?? null), slippage_rate: changed(rates[1] ?? null, a?.slippage_rate ?? null), sell_tax_rate: rates[2] ?? null,
      fill_timing: timing, seed: Number(seed),
    });
  }
  const field = "space-y-1 text-xs text-muted-foreground";
  const unset = t("기본값", "Default");
  return (
    <form onSubmit={submit} className="max-h-[40dvh] space-y-3 overflow-y-auto border-b border-border px-4 py-3">
      <p className="text-xs text-muted-foreground">{t("가정을 바꾼 시험은 참고용입니다. 전략의 판정은 늘 전체 기간과 기본 비용으로 냅니다. 비워 두면 기본값을 씁니다.", "A test with other assumptions is a what-if. The verdict always uses the whole period and the default costs. Leave a field empty for its default.")}</p>
      <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(150px,1fr))]">
        <label className={field}>{t("시작일", "Start")}<Input type="date" value={start} onChange={({ target }) => setStart(target.value)} /></label>
        <label className={field}>{t("마지막 날", "End")}<Input type="date" value={end} onChange={({ target }) => setEnd(target.value)} /></label>
        <label className={field}>{t("시작 금액", "Starting cash")}<Input inputMode="decimal" placeholder={unset} value={cash} onChange={({ target }) => setCash(target.value)} /></label>
        <label className={field}>{t("수수료 (%)", "Commission (%)")}<Input inputMode="decimal" placeholder={unset} value={commission} onChange={({ target }) => setCommission(target.value)} /></label>
        <label className={field}>{t("슬리피지 (%)", "Slippage (%)")}<Input inputMode="decimal" placeholder={unset} value={slippage} onChange={({ target }) => setSlippage(target.value)} /></label>
        <label className={field}>{t("매도 세금 (%)", "Sell tax (%)")}<Input inputMode="decimal" placeholder={t("날짜별 법정 세율", "Statutory by date")} value={tax} onChange={({ target }) => setTax(target.value)} /></label>
        <label className={field}>{t("체결 시점", "Fill")}
          <Select value={timing} onChange={({ target }) => setTiming(target.value === "same_close" ? "same_close" : "next_open")}>
            <option value="next_open">{t("다음 날 시가", "Next open")}</option>
            <option value="same_close">{t("그날 종가 (실제로는 어려움)", "Same close (hard in practice)")}</option>
          </Select>
        </label>
        <label className={field}>{t("무작위 번호", "Seed")}<Input inputMode="numeric" value={seed} onChange={({ target }) => setSeed(target.value)} /></label>
      </div>
      {error && <Alert role="alert" tone="error">{error}</Alert>}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>{t("이 가정으로 시험", "Test with these")}</Button>
        <Button type="button" variant="outline" onClick={() => { setCommission("0"); setSlippage("0"); setTax("0"); }}>{t("비용 0으로 채우기", "Set costs to zero")}</Button>
        {/* Defaults produce the verdict itself, so this is the way back from a what-if. */}
        <Button type="button" variant="outline" disabled={busy} onClick={() => onRun({})}>{t("기본 가정으로 검증", "Test with defaults")}</Button>
      </div>
    </form>
  );
}
