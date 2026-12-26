"use client";

import { InternationalizationProvider } from "@astryxdesign/core/i18n";
import korean from "@astryxdesign/core/locales/ko-KR.generated.js";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import type { OrderSide, OrderStatus } from "@/lib/schemas";
import type { ExecutionPolicy } from "@/lib/workflow-schemas";

export type Locale = "ko" | "en";

const STORAGE_LOCALE_KEY = "signalloom.locale";
const ASTRYX_MESSAGES = { "ko-KR": korean };

export interface Messages {
  autopilot: {
    policies: Record<ExecutionPolicy, string>;
    glossary: [string, string][];
    runStates: Record<string, string>;
    paperOnly: string;
  };
  workspace: {
    unavailable: string;
    above: string;
    below: string;
    min: string;
    max: string;
    equity: string;
    drawdown: string;
  };
  controls: {
    localeToggleAria: string;
    localeToggleLabel: string;
    paletteToggleAria: string;
    paletteKr: string;
    paletteGlobal: string;
    themeToggleAria: string;
    themeLight: string;
    themeDark: string;
  };
  tradingMode: {
    connecting: string;
    live: string;
    paper: string;
    backtest: string;
  };
  header: {
    brokerLabel: string;
    subtitle: string;
    studioLink: string;
    designSystemLink: string;
    refreshNow: string;
    refreshing: string;
  };
  killSwitch: {
    regionLabel: string;
    title: string;
    statusUnknown: string;
    statusActive: string;
    statusDisarmed: string;
    reasonPrefix: string;
    resumeAction: string;
    activateAction: string;
    dialogActivateTitle: string;
    dialogDisarmTitle: string;
    dialogActivateDesc: string;
    dialogDisarmDesc: string;
    auditReasonLabel: string;
    reasonPlaceholderActivate: string;
    reasonPlaceholderResume: string;
    cancel: string;
    submitting: string;
    confirmActivate: string;
    confirmResume: string;
    defaultError: string;
  };
  orderForm: {
    exchange: string;
    ticker: string;
    side: string;
    orderType: string;
  };
  orderLog: {
    title: string;
    symbol: string;
    sideType: string;
    qty: string;
    limit: string;
    status: string;
    brokerIdReason: string;
    action: string;
    cancel: string;
    cancelling: string;
    empty: string;
    marketShort: string;
  };
  errors: {
    balancesLoadFailed: string;
    apiReachFailed: string;
    orderCancelFailed: string;
  };
  orderSide: Record<OrderSide, string>;
  orderKind: {
    limit: string;
    market: string;
  };
  orderStatus: Record<OrderStatus, string>;
  studio: {
    equityCurveTitle: string;
    categories: {
      data: string;
      indicator: string;
      signal: string;
      sizing: string;
      execution: string;
      rebalance: string;
    };
  };
}

export const MESSAGES: Record<Locale, Messages> = {
  ko: {
    autopilot: {
      policies: { DRY_RUN: "신호만 구경하기", APPROVAL_REQUIRED: "내 승인 후 주문", AUTO: "모의투자 자동매매" },
      glossary: [
        ["모의투자란?", "진짜 돈 대신 가상 자금으로 주문을 연습해요."],
        ["추세 추종이란?", "가격이 오르는 흐름을 확인한 뒤 사고, 흐름이 약해지면 팔아요."],
        ["최대 낙폭이란?", "계좌가 이전 최고점에서 가장 많이 내려간 비율이에요."],
        ["신호만 확인이란?", "사거나 팔 조건이 맞아도 주문하지 않고 알려주기만 해요."],
      ],
      runStates: { completed: "실행 완료", dry_run: "신호 확인 완료", awaiting_approval: "승인 대기", skipped_market_closed: "장 마감으로 건너뜀",
        blocked_kill_switch: "전체 정지로 막음", halted_node_error: "규칙 실행 중단", error: "실행 실패" },
      paperOnly: "거래 가능한 모의투자 계좌에서만 시작하거나 시험할 수 있어요.",
    },
    workspace: {
      unavailable: "데이터를 확인할 수 없습니다.",
      above: "상향 돌파",
      below: "하향 돌파",
      min: "최저",
      max: "최고",
      equity: "평가자산",
      drawdown: "낙폭",
    },
    controls: {
      localeToggleAria: "표시 언어 전환 (한국어 / 영어)",
      localeToggleLabel: "EN",
      paletteToggleAria: "시장 등락 색상 팔레트 전환",
      paletteKr: "KR (빨강/파랑)",
      paletteGlobal: "글로벌 (초록/빨강)",
      themeToggleAria: "다크/라이트 테마 전환",
      themeLight: "라이트",
      themeDark: "다크",
    },
    tradingMode: {
      connecting: "연결 중",
      live: "실전매매",
      paper: "모의투자",
      backtest: "백테스트",
    },
    header: {
      brokerLabel: "증권사",
      subtitle: "결정론적 리스크 · 주문 실행 코어",
      studioLink: "간편 자동매매",
      designSystemLink: "디자인 시스템",
      refreshNow: "새로고침",
      refreshing: "갱신 중...",
    },
    killSwitch: {
      regionLabel: "전체 정지",
      title: "전체 정지",
      statusUnknown: "정지 여부 모름",
      statusActive: "전체 정지 중",
      statusDisarmed: "정지 꺼짐",
      reasonPrefix: "사유",
      resumeAction: "거래 재개",
      activateAction: "전체 정지",
      dialogActivateTitle: "모든 주문을 정지할까요?",
      dialogDisarmTitle: "거래를 다시 시작할까요?",
      dialogActivateDesc:
        "새 주문이 모두 막힙니다. 손절 매도와 직접 하는 매도도 막히므로 보유 종목은 직접 지켜봐야 합니다.",
      dialogDisarmDesc:
        "위험 한도를 통과한 주문이 다시 나갑니다. 켜져 있는 자동매매도 바로 다시 주문할 수 있습니다.",
      auditReasonLabel: "사유 (기록에 남습니다)",
      reasonPlaceholderActivate: "예: 급격한 변동성 대응",
      reasonPlaceholderResume: "예: 정상 상태 확인 완료",
      cancel: "취소",
      submitting: "처리 중...",
      confirmActivate: "전체 정지",
      confirmResume: "거래 재개",
      defaultError: "서버가 확인해 주지 않았습니다.",
    },
    orderForm: {
      exchange: "거래소",
      ticker: "종목코드",
      side: "매매구분",
      orderType: "주문유형",
    },
    orderLog: {
      title: "주문 감사 로그",
      symbol: "종목",
      sideType: "구분 / 유형",
      qty: "수량",
      limit: "지정가",
      status: "상태",
      brokerIdReason: "증권사 주문번호 / 사유",
      action: "작업",
      cancel: "취소",
      cancelling: "취소 중...",
      empty: "기록된 주문이 아직 없습니다.",
      marketShort: "시장가",
    },
    errors: {
      balancesLoadFailed: "증권사 계좌 잔고 조회에 실패했습니다.",
      apiReachFailed: "SignalLoom 백엔드 API에 연결할 수 없습니다.",
      orderCancelFailed: "주문 취소에 실패했습니다.",
    },
    orderSide: {
      buy: "매수",
      sell: "매도",
    },
    orderKind: {
      limit: "지정가",
      market: "시장가",
    },
    orderStatus: {
      pending_submit: "전송 대기",
      submitted: "접수됨",
      partially_filled: "부분체결",
      filled: "체결완료",
      cancelled: "취소됨",
      rejected: "거부됨",
      unknown_submit: "상태 미확인",
    },
    studio: {
      equityCurveTitle: "자산 곡선 (Equity Curve)",
      categories: {
        data: "데이터",
        indicator: "지표",
        signal: "신호",
        sizing: "투자 규모",
        execution: "주문",
        rebalance: "리밸런싱",
      },
    },
  },
  en: {
    autopilot: {
      policies: { DRY_RUN: "Signals only", APPROVAL_REQUIRED: "Ask me first", AUTO: "Automatic paper orders" },
      glossary: [
        ["What is paper trading?", "Practice placing orders with virtual funds instead of real money."],
        ["What is trend following?", "Buy after prices start rising and sell when that trend weakens."],
        ["What is maximum drawdown?", "The biggest drop from a previous account high during a test."],
        ["What does signals only mean?", "You get alerts when a rule matches, but no orders are placed."],
      ],
      runStates: { completed: "Run complete", dry_run: "Signals checked", awaiting_approval: "Waiting for approval", skipped_market_closed: "Skipped: market closed",
        blocked_kill_switch: "Blocked by emergency stop", halted_node_error: "Rule stopped", error: "Run failed" },
      paperOnly: "Starting or testing requires a verified paper account with trading enabled.",
    },
    workspace: {
      unavailable: "Data unavailable.",
      above: "Crosses above",
      below: "Crosses below",
      min: "Min",
      max: "Max",
      equity: "Equity",
      drawdown: "Drawdown",
    },
    controls: {
      localeToggleAria: "Switch display language (Korean / English)",
      localeToggleLabel: "한국어",
      paletteToggleAria: "Toggle market profit/loss color palette",
      paletteKr: "KR (Red/Blue)",
      paletteGlobal: "Global (Green/Red)",
      themeToggleAria: "Toggle dark or light theme",
      themeLight: "Light",
      themeDark: "Dark",
    },
    tradingMode: {
      connecting: "CONNECTING",
      live: "LIVE TRADING",
      paper: "PAPER MODE",
      backtest: "BACKTEST",
    },
    header: {
      brokerLabel: "Broker",
      subtitle: "Deterministic Risk & Execution Core",
      studioLink: "Easy autopilot",
      designSystemLink: "Design System",
      refreshNow: "Refresh Now",
      refreshing: "Refreshing...",
    },
    killSwitch: {
      regionLabel: "Halt all trading",
      title: "Global Kill Switch",
      statusUnknown: "Halt unknown",
      statusActive: "Halted",
      statusDisarmed: "Not halted",
      reasonPrefix: "Reason",
      resumeAction: "Resume",
      activateAction: "Halt all",
      dialogActivateTitle: "Halt all orders?",
      dialogDisarmTitle: "Resume trading?",
      dialogActivateDesc:
        "Every new order is blocked. That includes stop-loss sells and sells you place yourself, so watch your holdings.",
      dialogDisarmDesc:
        "Orders that pass the risk limits go out again. Enabled strategies may order right away.",
      auditReasonLabel: "Audit reason",
      reasonPlaceholderActivate: "e.g. unexpected volatility",
      reasonPlaceholderResume: "e.g. verified healthy",
      cancel: "Cancel",
      submitting: "Submitting...",
      confirmActivate: "Halt all",
      confirmResume: "Resume trading",
      defaultError: "The server did not confirm the change",
    },
    orderForm: {
      exchange: "Exchange",
      ticker: "Ticker",
      side: "Side",
      orderType: "Order Type",
    },
    orderLog: {
      title: "Order Audit Log",
      symbol: "Symbol",
      sideType: "Side / Type",
      qty: "Qty",
      limit: "Limit",
      status: "Status",
      brokerIdReason: "Broker ID / Reason",
      action: "Action",
      cancel: "Cancel",
      cancelling: "Cancelling...",
      empty: "No orders recorded yet.",
      marketShort: "MKT",
    },
    errors: {
      balancesLoadFailed: "Failed to load broker balances",
      apiReachFailed: "Failed to reach SignalLoom API",
      orderCancelFailed: "Order cancellation failed",
    },
    orderSide: {
      buy: "BUY",
      sell: "SELL",
    },
    orderKind: {
      limit: "LIMIT",
      market: "MARKET",
    },
    orderStatus: {
      pending_submit: "pending_submit",
      submitted: "submitted",
      partially_filled: "partially_filled",
      filled: "filled",
      cancelled: "cancelled",
      rejected: "rejected",
      unknown_submit: "unknown_submit",
    },
    studio: {
      equityCurveTitle: "Equity Curve",
      categories: {
        data: "Data",
        indicator: "Indicator",
        signal: "Signal",
        sizing: "Sizing",
        execution: "Execution",
        rebalance: "Rebalance",
      },
    },
  },
};

interface I18nContextValue {
  locale: Locale;
  messages: Messages;
  setLocale: (next: Locale) => void;
  toggleLocale: () => void;
}

const I18nContext = createContext<I18nContextValue | null>(null);

interface I18nProviderProps {
  children: ReactNode;
  defaultLocale?: Locale;
}

export function I18nProvider({
  children,
  defaultLocale = "ko",
}: I18nProviderProps) {
  const [locale, setLocaleState] = useState<Locale>(defaultLocale);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(STORAGE_LOCALE_KEY);
      const next: Locale =
        saved === "ko" || saved === "en" ? saved : defaultLocale;
      setLocaleState(next);
      if (typeof document !== "undefined") {
        document.documentElement.lang = next;
      }
    } catch {
      if (typeof document !== "undefined") {
        document.documentElement.lang = defaultLocale;
      }
    }
  }, [defaultLocale]);

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    if (typeof document !== "undefined") {
      document.documentElement.lang = next;
    }
    try {
      window.localStorage.setItem(STORAGE_LOCALE_KEY, next);
    } catch {
      // Storage unavailable
    }
  }, []);

  const toggleLocale = useCallback(() => {
    setLocale(locale === "ko" ? "en" : "ko");
  }, [locale, setLocale]);

  const value = useMemo<I18nContextValue>(
    () => ({
      locale,
      messages: MESSAGES[locale],
      setLocale,
      toggleLocale,
    }),
    [locale, setLocale, toggleLocale],
  );

  return (
    <I18nContext.Provider value={value}>
      <InternationalizationProvider locale={locale === "ko" ? "ko-KR" : "en"} messages={ASTRYX_MESSAGES}>
        {children}
      </InternationalizationProvider>
    </I18nContext.Provider>
  );
}

export function useI18n(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (ctx === null) {
    throw new Error("useI18n must be used inside I18nProvider");
  }
  return ctx;
}

/** Picks the active language for copy that is used once and does not need a catalog key. */
export function useCopy(): (ko: string, en: string) => string {
  const { locale } = useI18n();
  return useCallback((ko: string, en: string) => (locale === "ko" ? ko : en), [locale]);
}
