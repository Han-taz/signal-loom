"use client";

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

export type Locale = "ko" | "en";

const STORAGE_LOCALE_KEY = "signalloom.locale";

export interface Messages {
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
  balances: {
    sectionLabel: string;
    krwTitle: string;
    usdTitle: string;
    cashAvailable: string;
  };
  positions: {
    title: string;
    symbol: string;
    qty: string;
    avgCost: string;
    last: string;
    marketValue: string;
    unrealizedPnl: string;
    empty: string;
  };
  orderForm: {
    regionLabel: string;
    title: string;
    description: string;
    exchange: string;
    exchangeKrx: string;
    exchangeNasdaq: string;
    exchangeNyse: string;
    exchangeAmex: string;
    ticker: string;
    tickerPlaceholder: string;
    side: string;
    sideBuy: string;
    sideSell: string;
    orderType: string;
    orderTypeLimit: string;
    orderTypeMarket: string;
    quantity: string;
    limitPrice: string;
    referencePrice: string;
    rationale: string;
    defaultRationale: string;
    submit: string;
    submitting: string;
    invalidFields: string;
    submitFailed: string;
    submittedPrefix: string;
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
  designSystem: {
    title: string;
    subtitle: string;
    backToDashboard: string;
    tokensTitle: string;
    tokensDesc: string;
    buttonsBadgesTitle: string;
    alertsFormsTitle: string;
    alertInfo: string;
    alertSuccess: string;
    alertWarning: string;
    alertError: string;
    tickerInput: string;
    exchangeSelect: string;
    tableTitle: string;
    approved: string;
    rejected: string;
    neutral: string;
  };
}

export const MESSAGES: Record<Locale, Messages> = {
  ko: {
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
      designSystemLink: "디자인 시스템",
      refreshNow: "새로고침",
      refreshing: "갱신 중...",
    },
    killSwitch: {
      regionLabel: "전역 킬 스위치",
      title: "전역 킬 스위치",
      statusUnknown: "상태 미확인 (자동 차단 모드)",
      statusActive: "발동됨 — 모든 신규 주문 차단",
      statusDisarmed: "해제됨 — 리스크 엔진 정상 가동",
      reasonPrefix: "사유",
      resumeAction: "거래 재개...",
      activateAction: "킬 스위치 발동...",
      dialogActivateTitle: "전역 킬 스위치를 발동할까요?",
      dialogDisarmTitle: "전역 킬 스위치를 해제할까요?",
      dialogActivateDesc:
        "모든 전략의 신규 주문 제출을 즉시 차단합니다. 계속 진행할까요?",
      dialogDisarmDesc:
        "킬 스위치를 해제하고 리스크 검증을 거친 신규 주문 제출을 다시 허용할까요?",
      auditReasonLabel: "감사 로그 사유",
      reasonPlaceholderActivate: "예: 급격한 변동성 대응",
      reasonPlaceholderResume: "예: 정상 상태 확인 완료",
      cancel: "취소",
      submitting: "처리 중...",
      confirmActivate: "킬 스위치 발동 확인",
      confirmResume: "거래 재개 확인",
      defaultError: "킬 스위치 상태 변경에 실패했습니다.",
    },
    balances: {
      sectionLabel: "계좌 잔고",
      krwTitle: "국내 계좌 (KRW)",
      usdTitle: "미국 계좌 (USD)",
      cashAvailable: "주문 가능 현금",
    },
    positions: {
      title: "보유 종목",
      symbol: "종목",
      qty: "수량",
      avgCost: "평균단가",
      last: "현재가",
      marketValue: "평가금액",
      unrealizedPnl: "평가손익",
      empty: "보유 중인 종목이 없습니다.",
    },
    orderForm: {
      regionLabel: "주문 의도 제출",
      title: "테스트 주문 의도 제출 (리스크 검증)",
      description:
        "모든 주문 의도는 한국투자증권(KIS) 전송 전 RiskManager와 ExecutionEngine을 반드시 통과합니다.",
      exchange: "거래소",
      exchangeKrx: "KRX (한국)",
      exchangeNasdaq: "NASDAQ (미국)",
      exchangeNyse: "NYSE (미국)",
      exchangeAmex: "AMEX (미국)",
      ticker: "종목코드",
      tickerPlaceholder: "005930 또는 AAPL",
      side: "매매구분",
      sideBuy: "매수 (BUY)",
      sideSell: "매도 (SELL)",
      orderType: "주문유형",
      orderTypeLimit: "지정가 (LIMIT)",
      orderTypeMarket: "시장가 (KRX 전용)",
      quantity: "수량 (Decimal)",
      limitPrice: "지정가 (Decimal)",
      referencePrice: "기준가 (Decimal)",
      rationale: "주문 사유",
      defaultRationale: "대시보드 수동 테스트 주문",
      submit: "주문 의도 제출",
      submitting: "주문 제출 중...",
      invalidFields: "주문 입력값이 올바르지 않습니다.",
      submitFailed: "주문 제출에 실패했습니다.",
      submittedPrefix: "주문 의도가 접수되었습니다",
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
    designSystem: {
      title: "SignalLoom 디자인 시스템",
      subtitle:
        "CSS 시맨틱 토큰 기반 shadcn/ui + Radix UI 컴포넌트 (다크/라이트 및 KR/글로벌 시장 팔레트 지원)",
      backToDashboard: "대시보드로 돌아가기",
      tokensTitle: "시맨틱 컬러 토큰",
      tokensDesc:
        "상단의 다크/라이트 및 KR/글로벌 팔레트를 전환해 JS 스타일 계산 없이 토큰이 바뀌는지 확인하세요 (F.1, F.3).",
      buttonsBadgesTitle: "버튼 및 배지",
      alertsFormsTitle: "알림 및 폼 컨트롤",
      alertInfo: "안내: KIS 모의투자 어댑터 기본 속도 제한은 1.0 TPS입니다.",
      alertSuccess: "성공: 주문 의도가 RiskManager 검증을 통과했습니다.",
      alertWarning: "경고: 시세 피드를 다시 연결하는 중입니다.",
      alertError: "오류: 전역 킬 스위치가 활성화되어 있습니다.",
      tickerInput: "종목코드 입력",
      exchangeSelect: "거래소 선택",
      tableTitle: "고정폭(Tabular) 금융 테이블",
      approved: "승인",
      rejected: "거부",
      neutral: "기본",
    },
  },
  en: {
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
      designSystemLink: "Design System",
      refreshNow: "Refresh Now",
      refreshing: "Refreshing...",
    },
    killSwitch: {
      regionLabel: "Global Kill Switch",
      title: "Global Kill Switch",
      statusUnknown: "UNKNOWN (FAIL-CLOSED)",
      statusActive: "ACTIVE — ALL NEW ORDERS BLOCKED",
      statusDisarmed: "DISARMED — RISK ENGINE ARMED",
      reasonPrefix: "Reason",
      resumeAction: "Resume Trading...",
      activateAction: "Activate Kill Switch...",
      dialogActivateTitle: "Activate Global Kill Switch?",
      dialogDisarmTitle: "Disarm Global Kill Switch?",
      dialogActivateDesc:
        "Confirm blocking all new order submissions across all strategies?",
      dialogDisarmDesc:
        "Confirm disarming Kill Switch and re-enabling risk-gated order submission?",
      auditReasonLabel: "Audit reason",
      reasonPlaceholderActivate: "e.g. unexpected volatility",
      reasonPlaceholderResume: "e.g. verified healthy",
      cancel: "Cancel",
      submitting: "Submitting...",
      confirmActivate: "Confirm Activate Kill Switch",
      confirmResume: "Confirm Resume Trading",
      defaultError: "Failed to update Kill Switch",
    },
    balances: {
      sectionLabel: "Account Balances",
      krwTitle: "Domestic Account (KRW)",
      usdTitle: "US Account (USD)",
      cashAvailable: "Cash Available",
    },
    positions: {
      title: "Open Positions",
      symbol: "Symbol",
      qty: "Qty",
      avgCost: "Avg Cost",
      last: "Last",
      marketValue: "Market Value",
      unrealizedPnl: "Unrealized PnL",
      empty: "No open positions.",
    },
    orderForm: {
      regionLabel: "Submit Order Intent",
      title: "Submit Test OrderIntent (Risk-Gated)",
      description:
        "Every intent passes RiskManager and ExecutionEngine before reaching KIS.",
      exchange: "Exchange",
      exchangeKrx: "KRX (Korea)",
      exchangeNasdaq: "NASDAQ (US)",
      exchangeNyse: "NYSE (US)",
      exchangeAmex: "AMEX (US)",
      ticker: "Ticker",
      tickerPlaceholder: "005930 or AAPL",
      side: "Side",
      sideBuy: "BUY",
      sideSell: "SELL",
      orderType: "Order Type",
      orderTypeLimit: "LIMIT",
      orderTypeMarket: "MARKET (KRX only)",
      quantity: "Quantity (Decimal)",
      limitPrice: "Limit Price (Decimal)",
      referencePrice: "Reference Price (Decimal)",
      rationale: "Rationale",
      defaultRationale: "manual dashboard test intent",
      submit: "Submit OrderIntent",
      submitting: "Submitting Intent...",
      invalidFields: "Invalid order intent fields",
      submitFailed: "Order submission failed",
      submittedPrefix: "OrderIntent submitted",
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
    designSystem: {
      title: "SignalLoom Design System",
      subtitle:
        "shadcn/ui + Radix UI primitives powered by CSS semantic tokens (Dark/Light & KR/Global market palettes)",
      backToDashboard: "Back to Dashboard",
      tokensTitle: "Semantic Color Tokens",
      tokensDesc:
        "Toggle Dark/Light and KR/Global controls above to verify token transitions without JS style math (F.1, F.3).",
      buttonsBadgesTitle: "Buttons & Badges",
      alertsFormsTitle: "Alerts & Form Controls",
      alertInfo: "Info: KIS Paper adapter default rate limit is 1.0 TPS.",
      alertSuccess: "Success: OrderIntent passed RiskManager.",
      alertWarning: "Warning: Market data feed reconnecting.",
      alertError: "Error: Global Kill Switch is active.",
      tickerInput: "Ticker Input",
      exchangeSelect: "Exchange Select",
      tableTitle: "Tabular Financial Table",
      approved: "Approved",
      rejected: "Rejected",
      neutral: "Neutral",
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

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (ctx === null) {
    throw new Error("useI18n must be used inside I18nProvider");
  }
  return ctx;
}
