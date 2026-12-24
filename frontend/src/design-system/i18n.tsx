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
    dashboard: string;
    nav: string;
    navToggle: string;
    daily: string;
    asOf: string;
    unavailable: string;
    blocked: string;
    normal: string;
    halted: string;
    unknown: string;
    builder: string;
    canvas: string;
    view: string;
    edit: string;
    sample: string;
    noSample: string;
    stale: string;
    results: string;
    fills: string;
    schedules: string;
    json: string;
    lookback: string;
    period: string;
    indicator: string;
    sma: string;
    ema: string;
    momentum: string;
    source: string;
    left: string;
    leftField: string;
    right: string;
    rightField: string;
    threshold: string;
    comparison: string;
    above: string;
    below: string;
    then: string;
    otherwise: string;
    bull: string;
    bear: string;
    neutral: string;
    size: string;
    fixed: string;
    fraction: string;
    exit: string;
    offset: string;
    weight: string;
    drift: string;
    addWeight: string;
    remove: string;
    symbol: string;
    duplicate: string;
    next: string;
    policyAuto: string;
    policyDry: string;
    policyApproval: string;
    min: string;
    max: string;
    equity: string;
    drawdown: string;
    tax: string;
    colors: string;
    profit: string;
    loss: string;
    appearance: string;
    bars: string;
    wins: string;
    losses: string;
    sampleSchedule: string;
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
  studio: {
    title: string;
    subtitle: string;
    backToDashboard: string;
    presetsTitle: string;
    presetsBrowse: string;
    presetsSearch: string;
    savedTitle: string;
    savedEmpty: string;
    loadSaved: string;
    deleteSaved: string;
    workflowIdLabel: string;
    workflowNameLabel: string;
    executionPolicyLabel: string;
    saveWorkflow: string;
    savingWorkflow: string;
    savedSuccess: string;
    saveFailed: string;
    runBacktest: string;
    runningBacktest: string;
    inspectorEmpty: string;
    deleteNode: string;
    backtestTitle: string;
    backtestDesc: string;
    initialCashKrw: string;
    initialCashUsd: string;
    fillTimingLabel: string;
    fillNextOpen: string;
    fillSameClose: string;
    killSwitchSim: string;
    metricReturn: string;
    metricMdd: string;
    metricTradesWinRate: string;
    metricCosts: string;
    metricFinalEquity: string;
    equityCurveTitle: string;
    fillsTitle: string;
    fillsEmpty: string;
    rejectionsTitle: string;
    rejectionsEmpty: string;
    fillPrice: string;
    commissionTax: string;
    realizedPnl: string;
    reason: string;
    timestamp: string;
    backtestEmpty: string;
    categories: {
      data: string;
      indicator: string;
      signal: string;
      sizing: string;
      execution: string;
      rebalance: string;
    };
    blocks: {
      add: string;
      addAfter: string;
      search: string;
      noMatch: string;
      nextHint: string;
      layout: string;
      duplicate: string;
      undo: string;
      redo: string;
      fixTitle: string;
      noticeTitle: string;
      all: string;
      any: string;
      stopLoss: string;
      takeProfit: string;
      trailing: string;
      tranche: string;
      ports: Record<string, string>;
    };
    scheduler: {
      title: string;
      desc: string;
      scheduleId: string;
      scheduleName: string;
      workflowId: string;
      intervalSeconds: string;
      policy: string;
      marketHoursOnly: string;
      createAction: string;
      creatingAction: string;
      empty: string;
      enabledBadge: string;
      pausedBadge: string;
      enableBtn: string;
      pauseBtn: string;
      runNowBtn: string;
      runningBtn: string;
      deleteBtn: string;
      lastStatus: string;
      saveWorkflowFirstHint: string;
      runSummaryPrefix: string;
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
        blocked_kill_switch: "긴급 중지로 차단", halted_node_error: "규칙 실행 중단", error: "실행 실패" },
      paperOnly: "거래 가능한 모의투자 계좌에서만 시작하거나 시험할 수 있어요.",
    },
    workspace: {
      dashboard: "홈",
      nav: "작업 공간",
      navToggle: "메뉴 접기 또는 펼치기",
      daily: "오늘 손익",
      asOf: "기준",
      unavailable: "데이터를 확인할 수 없습니다.",
      blocked: "거래가 중지되었거나 상태를 확인할 수 없어 주문할 수 없습니다.",
      normal: "거래 가능",
      halted: "주문 차단",
      unknown: "상태 미확인",
      builder: "간편 빌더",
      canvas: "노드 캔버스",
      view: "편집 방식",
      edit: "선택한 노드 설정",
      sample: "샘플 데이터 · 실시간 아님",
      noSample: "일치하는 샘플이 없습니다. 삼성전자, AAPL, MSFT 중 같은 통화의 종목을 선택하세요.",
      stale: "전략 또는 설정이 변경되었습니다. 백테스트를 다시 실행하세요.",
      results: "백테스트",
      fills: "체결 내역",
      schedules: "스케줄러",
      json: "고급 JSON 보기",
      lookback: "조회 기간 (봉)",
      period: "지표 기간 (봉)",
      indicator: "기술 지표",
      sma: "단순 이동평균",
      ema: "지수 이동평균",
      momentum: "모멘텀",
      source: "입력 노드",
      left: "기준 지표",
      leftField: "기준 필드",
      right: "비교 지표",
      rightField: "비교 필드",
      threshold: "기준값",
      comparison: "비교 조건",
      above: "상향 돌파",
      below: "하향 돌파",
      then: "조건 충족 시",
      otherwise: "그 외",
      bull: "상승",
      bear: "하락",
      neutral: "중립",
      size: "수량 계산 방식",
      fixed: "고정 수량",
      fraction: "자산 비중 (0~1)",
      exit: "하락 신호에 전량 매도",
      offset: "지정가 조정 (bp)",
      weight: "목표 비중 (0~1)",
      drift: "허용 편차 (0~0.5)",
      addWeight: "종목 추가",
      remove: "제거",
      symbol: "거래소:종목코드",
      duplicate: "동일한 종목을 두 번 추가할 수 없습니다.",
      next: "다음 단계",
      policyAuto: "자동 주문",
      policyDry: "신호만 확인",
      policyApproval: "승인 후 주문",
      min: "최저",
      max: "최고",
      equity: "평가자산",
      drawdown: "낙폭",
      tax: "세금",
      colors: "금융 색상",
      profit: "이익",
      loss: "손실",
      appearance: "화면 설정",
      bars: "봉 수",
      wins: "승",
      losses: "패",
      sampleSchedule: "모의투자 주기 실행",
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
      regionLabel: "전역 킬 스위치",
      title: "전역 킬 스위치",
      statusUnknown: "상태 미확인 (자동 차단 모드)",
      statusActive: "발동됨 — 모든 신규 주문 차단",
      statusDisarmed: "해제됨 — 리스크 엔진 정상 가동",
      reasonPrefix: "사유",
      resumeAction: "거래 재개",
      activateAction: "긴급 중지",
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
      regionLabel: "주문 요청",
      title: "수동 주문",
      description:
        "주문 요청은 위험 한도를 확인한 뒤 증권사에 전달됩니다.",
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
      orderTypeLimit: "지정가 · 가격을 직접 정해요",
      orderTypeMarket: "시장가 · 지금 거래되는 가격",
      quantity: "수량",
      limitPrice: "지정가",
      referencePrice: "기준가",
      rationale: "주문 사유",
      defaultRationale: "대시보드 수동 주문",
      submit: "주문 요청",
      submitting: "주문 제출 중...",
      invalidFields: "주문 입력값이 올바르지 않습니다.",
      submitFailed: "주문 제출에 실패했습니다.",
      submittedPrefix: "주문 요청이 접수되었습니다",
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
        "Meta Astryx Neutral · 한국과 글로벌 시장의 손익 색상",
      backToDashboard: "대시보드로 돌아가기",
      tokensTitle: "시맨틱 컬러 토큰",
      tokensDesc:
        "시장에 따라 손익 색상이 바뀝니다. 거래 중지와 경고 색상은 그대로 유지됩니다.",
      buttonsBadgesTitle: "버튼 및 배지",
      alertsFormsTitle: "알림 및 폼 컨트롤",
      alertInfo: "안내: KIS 모의투자 어댑터 기본 속도 제한은 1.0 TPS입니다.",
      alertSuccess: "주문 요청이 위험 한도 검사를 통과했습니다.",
      alertWarning: "경고: 시세 피드를 다시 연결하는 중입니다.",
      alertError: "오류: 전역 킬 스위치가 활성화되어 있습니다.",
      tickerInput: "종목코드 입력",
      exchangeSelect: "거래소 선택",
      tableTitle: "금융 테이블 예시",
      approved: "승인",
      rejected: "거부",
      neutral: "기본",
    },
    studio: {
      title: "비주얼 전략 스튜디오",
      subtitle: "전략을 선택하고 단계별 설정을 바꿔 성과를 비교하세요.",
      backToDashboard: "대시보드로",
      presetsTitle: "기본 전략 프리셋",
      presetsBrowse: "전략 둘러보기",
      presetsSearch: "이름, 종목, 지표로 찾기",
      savedTitle: "저장된 전략",
      savedEmpty: "저장된 전략이 아직 없습니다.",
      loadSaved: "불러오기",
      deleteSaved: "삭제",
      workflowIdLabel: "전략 ID",
      workflowNameLabel: "전략 이름",
      executionPolicyLabel: "실행 정책",
      saveWorkflow: "전략 저장",
      savingWorkflow: "저장 중...",
      savedSuccess: "전략이 저장되었습니다",
      saveFailed: "전략 저장에 실패했습니다",
      runBacktest: "백테스트 실행",
      runningBacktest: "백테스트 실행 중...",
      inspectorEmpty: "캔버스에서 노드를 클릭해 설정을 편집하세요.",
      deleteNode: "노드 삭제",
      backtestTitle: "시뮬레이션 설정",
      backtestDesc:
        "실제 주문 없이 수수료, 세금, 슬리피지를 반영합니다.",
      initialCashKrw: "초기 자본 (KRW)",
      initialCashUsd: "초기 자본 (USD)",
      fillTimingLabel: "체결 타이밍",
      fillNextOpen: "다음 봉 시가 (선행편향 방지)",
      fillSameClose: "당일 종가 (즉시 체결)",
      killSwitchSim: "킬 스위치 발동 시뮬레이션",
      metricReturn: "총 수익률",
      metricMdd: "최대 낙폭 (MDD)",
      metricTradesWinRate: "체결 / 승률",
      metricCosts: "총 수수료 · 세금",
      metricFinalEquity: "최종 평가자산",
      equityCurveTitle: "자산 곡선 (Equity Curve)",
      fillsTitle: "시뮬레이션 체결 내역",
      fillsEmpty: "체결된 주문이 없습니다.",
      rejectionsTitle: "리스크 / 브로커 거부 내역",
      rejectionsEmpty: "거부된 주문이 없습니다.",
      fillPrice: "체결가",
      commissionTax: "수수료 / 세금",
      realizedPnl: "실현손익",
      reason: "사유",
      timestamp: "시각 (UTC)",
      backtestEmpty: "백테스트를 실행하면 성과와 체결 내역을 확인할 수 있습니다.",
      categories: {
        data: "데이터",
        indicator: "지표",
        signal: "신호",
        sizing: "투자 규모",
        execution: "주문",
        rebalance: "리밸런싱",
      },
      blocks: {
        add: "블록 추가",
        addAfter: "다음 블록 추가",
        search: "블록 검색 (예: 이동평균, 손절)",
        noMatch: "맞는 블록이 없어요. 다른 말로 찾아보세요.",
        nextHint: "고르면 자동으로 연결돼요.",
        layout: "자동 정렬",
        duplicate: "복제",
        undo: "되돌리기",
        redo: "다시 하기",
        fixTitle: "저장하기 전에 고칠 점",
        noticeTitle: "확인할 점",
        all: "모두 맞을 때",
        any: "하나라도 맞을 때",
        stopLoss: "손절",
        takeProfit: "익절",
        trailing: "추적 손절",
        tranche: "분할 매수",
        ports: { left_node_id: "기준", right_node_id: "비교" },
      },
      scheduler: {
        title: "자동 실행 설정",
        desc: "저장한 전략을 지정된 주기로 실행합니다. 새 스케줄은 일시중지 상태로 등록됩니다.",
        scheduleId: "스케줄 ID",
        scheduleName: "스케줄 이름",
        workflowId: "대상 저장 전략",
        intervalSeconds: "실행 주기 (초)",
        policy: "실행 정책",
        marketHoursOnly: "정규장 시간만 실행",
        createAction: "스케줄 등록",
        creatingAction: "등록 중...",
        empty: "등록된 자동매매 스케줄이 없습니다.",
        enabledBadge: "가동 중",
        pausedBadge: "일시중지",
        enableBtn: "켜기",
        pauseBtn: "중지",
        runNowBtn: "지금 1회 실행",
        runningBtn: "실행 중...",
        deleteBtn: "삭제",
        lastStatus: "최근 상태",
        saveWorkflowFirstHint: "먼저 상단에서 '전략 저장'을 눌러 전략을 저장해야 스케줄에 연결할 수 있습니다.",
        runSummaryPrefix: "실행 완료",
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
      dashboard: "Home",
      nav: "Workspace",
      navToggle: "Toggle navigation",
      daily: "Daily P&L",
      asOf: "As of",
      unavailable: "Data unavailable.",
      blocked: "Trading is halted or unconfirmed. Orders are disabled.",
      normal: "Trading enabled",
      halted: "Orders blocked",
      unknown: "Status unknown",
      builder: "Guided builder",
      canvas: "Node canvas",
      view: "Editor mode",
      edit: "Edit selected node",
      sample: "Sample data · Not live",
      noSample: "No matching samples. Choose Samsung, AAPL or MSFT in one currency.",
      stale: "The strategy or settings changed. Run a new backtest.",
      results: "Backtest",
      fills: "Fills",
      schedules: "Scheduler",
      json: "View advanced JSON",
      lookback: "Lookback (bars)",
      period: "Indicator period (bars)",
      indicator: "Indicator",
      sma: "Simple moving average",
      ema: "Exponential moving average",
      momentum: "Momentum",
      source: "Input node",
      left: "Left input",
      leftField: "Left field",
      right: "Right input",
      rightField: "Right field",
      threshold: "Threshold",
      comparison: "Comparison",
      above: "Crosses above",
      below: "Crosses below",
      then: "When true",
      otherwise: "Otherwise",
      bull: "Bullish",
      bear: "Bearish",
      neutral: "Neutral",
      size: "Sizing method",
      fixed: "Fixed quantity",
      fraction: "Equity fraction (0–1)",
      exit: "Exit on bearish signal",
      offset: "Limit offset (bp)",
      weight: "Target weight (0–1)",
      drift: "Drift threshold (0–0.5)",
      addWeight: "Add symbol",
      remove: "Remove",
      symbol: "Exchange:ticker",
      duplicate: "Each symbol must be unique.",
      next: "Next step",
      policyAuto: "Automatic orders",
      policyDry: "Dry run",
      policyApproval: "Approval required",
      min: "Min",
      max: "Max",
      equity: "Equity",
      drawdown: "Drawdown",
      tax: "Tax",
      colors: "Market colors",
      profit: "Profit",
      loss: "Loss",
      appearance: "Display settings",
      bars: "Bars",
      wins: "Wins",
      losses: "Losses",
      sampleSchedule: "Paper trading loop",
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
      title: "Manual order",
      description:
        "Orders are checked against risk limits before routing to the broker.",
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
      quantity: "Quantity",
      limitPrice: "Limit Price",
      referencePrice: "Reference Price",
      rationale: "Rationale",
      defaultRationale: "Manual dashboard order",
      submit: "Request order",
      submitting: "Submitting...",
      invalidFields: "Check the order details.",
      submitFailed: "Order submission failed",
      submittedPrefix: "Order request received",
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
        "Meta Astryx Neutral · Korean and global market color conventions",
      backToDashboard: "Back to Dashboard",
      tokensTitle: "Semantic Color Tokens",
      tokensDesc:
        "Market colors change with the palette. Halt and warning colors stay the same.",
      buttonsBadgesTitle: "Buttons & Badges",
      alertsFormsTitle: "Alerts & Form Controls",
      alertInfo: "Info: KIS Paper adapter default rate limit is 1.0 TPS.",
      alertSuccess: "The order passed risk checks.",
      alertWarning: "Warning: Market data feed reconnecting.",
      alertError: "Error: Global Kill Switch is active.",
      tickerInput: "Ticker Input",
      exchangeSelect: "Exchange Select",
      tableTitle: "Sample financial table",
      approved: "Approved",
      rejected: "Rejected",
      neutral: "Neutral",
    },
    studio: {
      title: "Visual Strategy Studio",
      subtitle: "Choose a strategy, adjust its steps and compare results.",
      backToDashboard: "Dashboard",
      presetsTitle: "Strategy Presets",
      presetsBrowse: "Browse strategies",
      presetsSearch: "Search by name, stock or indicator",
      savedTitle: "Saved Workflows",
      savedEmpty: "No saved workflows yet.",
      loadSaved: "Load",
      deleteSaved: "Delete",
      workflowIdLabel: "Workflow ID",
      workflowNameLabel: "Workflow Name",
      executionPolicyLabel: "Execution Policy",
      saveWorkflow: "Save Workflow",
      savingWorkflow: "Saving...",
      savedSuccess: "Workflow saved",
      saveFailed: "Failed to save workflow",
      runBacktest: "Run Backtest",
      runningBacktest: "Running Backtest...",
      inspectorEmpty: "Select a node on the canvas to inspect or edit its config.",
      deleteNode: "Delete Node",
      backtestTitle: "Simulation settings",
      backtestDesc:
        "Includes fees, taxes and slippage without placing real orders.",
      initialCashKrw: "Initial Cash (KRW)",
      initialCashUsd: "Initial Cash (USD)",
      fillTimingLabel: "Fill Timing",
      fillNextOpen: "Next Bar Open (No Look-Ahead)",
      fillSameClose: "Same Bar Close",
      killSwitchSim: "Simulate Active Kill Switch",
      metricReturn: "Total Return",
      metricMdd: "Max Drawdown (MDD)",
      metricTradesWinRate: "Fills / Win Rate",
      metricCosts: "Fees & Tax",
      metricFinalEquity: "Final Equity",
      equityCurveTitle: "Equity Curve",
      fillsTitle: "Simulated Fills",
      fillsEmpty: "No fills executed.",
      rejectionsTitle: "Risk / Broker Rejections",
      rejectionsEmpty: "No orders rejected.",
      fillPrice: "Fill Price",
      commissionTax: "Fee / Tax",
      realizedPnl: "Realized PnL",
      reason: "Reason",
      timestamp: "Time (UTC)",
      backtestEmpty: "Click 'Run Backtest' above to simulate this workflow.",
      categories: {
        data: "Data",
        indicator: "Indicator",
        signal: "Signal",
        sizing: "Sizing",
        execution: "Execution",
        rebalance: "Rebalance",
      },
      blocks: {
        add: "Add block",
        addAfter: "Add next block",
        search: "Search blocks (e.g. moving average, stop-loss)",
        noMatch: "No matching block. Try another word.",
        nextHint: "It connects automatically.",
        layout: "Tidy up",
        duplicate: "Duplicate",
        undo: "Undo",
        redo: "Redo",
        fixTitle: "Fix before saving",
        noticeTitle: "Worth checking",
        all: "All must agree",
        any: "Any one is enough",
        stopLoss: "Stop-loss",
        takeProfit: "Take-profit",
        trailing: "Trailing stop",
        tranche: "Buy in steps",
        ports: { left_node_id: "Left", right_node_id: "Right" },
      },
      scheduler: {
        title: "Auto-Trading Scheduler (Paper/Live Loop)",
        desc: "Run a saved strategy at a fixed interval. New schedules start paused.",
        scheduleId: "Schedule ID",
        scheduleName: "Schedule Name",
        workflowId: "Saved Workflow",
        intervalSeconds: "Interval (sec)",
        policy: "Execution Policy",
        marketHoursOnly: "Regular Market Hours Only",
        createAction: "Add Schedule",
        creatingAction: "Saving...",
        empty: "No recurring schedules registered yet.",
        enabledBadge: "Active",
        pausedBadge: "Paused",
        enableBtn: "Enable",
        pauseBtn: "Pause",
        runNowBtn: "Run Now",
        runningBtn: "Running...",
        deleteBtn: "Delete",
        lastStatus: "Last Status",
        saveWorkflowFirstHint: "Save a workflow first above before attaching a recurring schedule.",
        runSummaryPrefix: "Run finished",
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
