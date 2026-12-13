# SignalLoom 아키텍처 설계서 (SPEC)

**한국투자증권(KIS Developers)** 기반의 **국내·미국주식 통합 자동매매 플랫폼** 설계 문서입니다.
정통 퀀트/지표, 멀티 에이전트 AI, 장기 적립식·리밸런싱, 하이브리드 전략을 **단일 워크플로우(노드 그래프 + 코드) 엔진**으로 실행하며, **백테스트 → KIS 모의투자 → KIS 실전투자**까지 동일한 전략 정의로 안전하게 전환하는 것을 목표로 합니다.

---

## 1. 핵심 설계 원칙

1. **통합 전략 모델 (4-in-1):**
   - 정통 퀀트/기술적 지표, AI 멀티 에이전트 의사결정, 적립식·포트폴리오 리밸런싱, 하이브리드 전략을 모두 **DAG 기반 워크플로우 노드** 또는 **Python 코드 플러그인(`CodeNode`)**으로 표현합니다.
2. **결정론적 안전벽 (Deterministic Risk Wall):**
   - AI 에이전트나 전략 노드는 절대 증권사 주문 API를 직접 호출하지 않습니다.
   - 모든 매매 판단은 반드시 **`OrderIntent` → `RiskManager` → `ExecutionEngine` → `BrokerAdapter`** 파이프라인을 통과합니다.
3. **실행 환경 일관성 (Backtest / Paper / Live Parity):**
   - 동일한 워크플로우 JSON 및 전략 코드가 `backtest`, `kis_paper`(모의투자), `kis_live`(실전) 3가지 모드에서 어댑터만 교체해 동일하게 동작합니다.
4. **브로커 추상화 (Long-term Portability):**
   - 1차 구현은 **한국투자증권(KIS, 국내+미국)**이지만, 전략/실행 엔진은 `BrokerAdapter` 인터페이스에만 의존합니다. 추후 IBKR, 메리츠, 키움, LS 어댑터를 추가해도 전략 코드는 수정하지 않습니다.
5. **로컬 우선 · 제로 오버헤드 시작:**
   - 초기에는 SQLite(WAL 모드) + 파일/Parquet 시세 캐시로 `docker` 없이도 즉시 구동 가능하게 설계하고, 필요 시 PostgreSQL + Redis로 확장할 수 있도록 SQLAlchemy/Repository 계층을 분리합니다.

---

## 2. 전체 시스템 아키텍처

```mermaid
flowchart TB
    subgraph UI["Frontend (Next.js App Router + TypeScript)"]
        DASH["모니터링 대시보드<br/>(잔고, 수익률, 체결내역, Kill Switch)"]
        EDITOR["비주얼 노드 전략 에디터<br/>(@xyflow/react)"]
        BTUI["백테스트 & AI 판단 로그 뷰어<br/>(Lightweight Charts)"]
    end

    subgraph API["Backend API (Python / FastAPI)"]
        REST["REST API & SSE/WebSocket Push"]
        SCHED["Scheduler / Event Bus<br/>(Cron + 실시간 시세 트리거)"]
    end

    subgraph ENGINE["Core Trading Engine"]
        DAG["Workflow DAG Executor<br/>(Quant / AI Agent / Rebalance / CodeNode)"]
        BT["Backtest Simulator<br/>(KR/US 수수료·세금·슬리피지 모델)"]
        RISK["Deterministic Risk Manager<br/>(비중·손실한도·화이트리스트·Kill Switch)"]
        EXEC["Execution Engine<br/>(Idempotency, 분할주문, 체결추적)"]
    end

    subgraph BROKER["Broker Adapter Layer"]
        IFACE["BrokerAdapter Protocol"]
        KIS["KISAdapter (국내 + 미국)<br/>Token Cache / Rate Limiter / WS"]
        FUTURE["Future Adapters<br/>(IBKR / 메리츠 / 키움 / LS)"]
    end

    subgraph DATA["Storage & Integrations"]
        DB["SQLite (WAL) / PostgreSQL<br/>(전략, 주문, 체결, AI 추론 감사로그)"]
        MKT["OHLCV Cache (Parquet)"]
        LLM["LLM Providers<br/>(OpenAI / Anthropic / Gemini / Local)"]
        NOTI["Alerts (Telegram / Slack)"]
    end

    UI <--> REST
    REST --> SCHED
    SCHED --> DAG
    DAG <--> LLM
    DAG --> BT
    DAG -->|"OrderIntent"| RISK
    RISK -->|"Approved Order"| EXEC
    EXEC --> IFACE
    IFACE --> KIS
    IFACE -.-> FUTURE
    KIS -->|"실시간 시세/체결"| SCHED
    EXEC --> DB
    DAG --> DB
    BT --> MKT
    EXEC --> NOTI
    RISK --> NOTI
```

---

## 3. 모노레포 디렉터리 구조

```text
signal-loom/
├── docs/
│   └── ARCHITECTURE.md            # 본 설계서
├── backend/                       # Python 3.12+ (uv 관리)
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py                # FastAPI 엔트리포인트
│   │   ├── config.py              # Pydantic Settings (.env, paper/live 분리)
│   │   ├── domain/                # 순수 도메인 모델 (Market, Symbol, OrderIntent, Fill, Position)
│   │   ├── brokers/
│   │   │   ├── base.py            # BrokerAdapter Protocol
│   │   │   ├── kis/
│   │   │   │   ├── auth.py        # OAuth 토큰 영속 캐시 + WS approval_key
│   │   │   │   ├── rate_limit.py  # Async Token-Bucket (Paper 2 TPS / Live 20 TPS)
│   │   │   │   ├── symbols.py     # KR/US 거래소 코드 정규화 (NASD↔NAS 등)
│   │   │   │   ├── domestic.py    # 국내주식 시세·잔고·주문
│   │   │   │   ├── overseas.py    # 미국주식 시세·잔고·주문
│   │   │   │   ├── ws.py          # 실시간 체결/호가 WebSocket 클라이언트
│   │   │   │   └── adapter.py     # KISAdapter 통합 구현
│   │   │   └── sim/
│   │   │       └── backtest_broker.py  # 백테스트용 가상 체결 브로커
│   │   ├── engine/
│   │   │   ├── risk.py            # Deterministic RiskManager + Kill Switch
│   │   │   ├── execution.py       # Idempotency, 주문 상태머신, 체결 동기화
│   │   │   ├── scheduler.py       # 장시간(KR/US, 서머타임) 인식 스케줄러
│   │   │   └── backtest.py        # 이벤트 기반 백테스트 러너 & 성과 지표
│   │   ├── workflow/
│   │   │   ├── schema.py          # Node / Edge / WorkflowGraph Pydantic 스키마
│   │   │   ├── runner.py          # DAG 토폴로지 실행기 + 실행 트레이스 기록
│   │   │   └── nodes/
│   │   │       ├── triggers.py    # ScheduleTrigger, PriceTrigger, ManualTrigger
│   │   │       ├── data.py        # OHLCVNode, FundamentalNode, NewsNode
│   │   │       ├── quant.py       # IndicatorNode (RSI, MACD, BB, MA), SignalRuleNode
│   │   │       ├── ai.py          # LLMAnalystNode, DebateRouterNode, RiskReviewerNode
│   │   │       ├── portfolio.py   # DCANode(적립식), TargetWeightRebalanceNode
│   │   │       ├── code_node.py   # 샌드박스/제한된 Python 커스텀 전략 노드
│   │   │       └── action.py      # RiskGateNode, OrderIntentNode, NotifyNode
│   │   ├── notifications/         # Telegram / Slack 비동기 알림
│   │   ├── db/                    # SQLAlchemy Async 모델 & Repository
│   │   └── api/                   # FastAPI 라우터 (accounts, strategies, runs, orders, backtest, ws)
│   └── tests/
└── frontend/                      # Next.js (App Router) + TypeScript + Tailwind
    ├── src/
    │   ├── app/
    │   │   ├── page.tsx           # 대시보드 (총자산 KRW/USD, 보유종목, 최근 체결, Kill Switch)
    │   │   ├── studio/page.tsx    # 비주얼 노드 전략 에디터 (@xyflow/react)
    │   │   ├── backtest/page.tsx  # 백테스트 실행 & 수익곡선/지표 비교
    │   │   └── logs/page.tsx      # 주문·리스크 차단·AI 추론 근거 감사로그
    │   └── components/
    │       ├── flow/              # 커스텀 노드 UI, 파라미터 인스펙터, 실행 하이라이트
    │       └── charts/            # TradingView Lightweight Charts 래퍼
    └── package.json
```

---

## 4. 노드 기반 워크플로우 & 4가지 전략 표현 방식

프론트엔드(`@xyflow/react`)와 백엔드(`workflow/runner.py`)가 **동일한 JSON 그래프 스키마**를 공유합니다.

### 4.1 핵심 노드 카탈로그

| 카테고리 | 노드 타입 | 역할 |
| :--- | :--- | :--- |
| **Trigger** | `schedule_trigger`, `ws_tick_trigger`, `manual_trigger` | 장 시작/마감/정기 주기(KR·US 타임존·서머타임 대응) 또는 실시간 시세 트리거 |
| **Data** | `ohlcv_data`, `quote_snapshot`, `news_sentiment`, `account_portfolio` | KIS/외부 시세·봉 데이터, 뉴스/공시, 현재 보유 잔고 로드 |
| **Quant** | `indicator`, `condition_filter`, `factor_ranker` | RSI/MACD/이동평균/변동성 돌파 등 기술적·팩터 지표 계산 및 조건 필터링 |
| **AI Agent** | `llm_analyst`, `multi_agent_debate`, `llm_signal_synthesizer` | 펀더멘털·기술·뉴스 애널리스트 분석, Bull/Bear 토론(TradingAgents 패턴), 구조화된 JSON 신호 출력 |
| **Portfolio** | `dca_allocator`, `rebalance_allocator`, `position_sizer` | 정기 적립식 배분, 목표 비중(예: 주식 60 / 채권 40) 괴리 리밸런싱, ATR/변동성 기반 포지션 사이징 |
| **Custom** | `python_code` | 기본 노드로 표현하기 어려운 커스텀 로직 작성 (`programgarden`의 `CodeNode` 대응) |
| **Guard & Action** | `risk_gate`, `order_intent`, `human_approval`, `notify` | 리스크 규칙 검증, 주문 의도 생성, 선택적 텔레그램 승인 대기, 알림 발송 |

### 4.2 4가지 전략 패러다임의 그래프 조합 예시

- **① 정통 퀀트:** `schedule_trigger` → `ohlcv_data` → `indicator(RSI, EMA)` → `condition_filter` → `position_sizer` → `risk_gate` → `order_intent`
- **② AI 멀티 에이전트:** `schedule_trigger` → (`ohlcv_data` + `news_sentiment`) → `llm_analyst(Tech/News/Fundamental)` → `multi_agent_debate(Bull vs Bear)` → `llm_signal_synthesizer` → `risk_gate` → `human_approval(선택)` → `order_intent`
- **③ 적립식 / 리밸런싱:** `schedule_trigger(매월/매주)` → `account_portfolio` → `rebalance_allocator(목표비중, 밴드 ±5%)` → `risk_gate` → `order_intent`
- **④ 하이브리드 (추천 기본형):** `quant` 노드가 후보 종목과 진입 타이밍을 1차 필터링 → `llm_analyst`가 악재/실적/뉴스 리스크 검증(Veto 권한) → 결정론적 `position_sizer` + `risk_gate`가 수량과 손절을 통제해 실행

---

## 5. 한국투자증권(KIS) 어댑터 기술 스펙 & 함정 방지

KIS Developers 실전 운영 시 자주 발생하는 장애 원인을 어댑터 내부에서 원천 차단합니다.

| 항목 | KIS API 제약 / 주의사항 | `KISAdapter` 설계 대응 |
| :--- | :--- | :--- |
| **모의 vs 실전 분리** | 도메인(`openapivts:29443` vs `openapi:9443`), AppKey/Secret, `tr_id`(모의는 `V` 접두 등) 모두 상이 | `TradingMode(PAPER \| LIVE)` 설정으로 도메인·키·`tr_id` 매핑 테이블을 강제 분리. 실전 모드는 `LIVE_TRADING_ENABLED=true` 이중 잠금 |
| **접근 토큰 제한** | 유효기간 24시간, 빈번한 재발급 시 **일일 발급 제한 차단** 발생 | 토큰을 DB/파일에 영속 캐싱 + 프로세스 락 적용. 만료 1시간 전 또는 `EGW00123` 에러 시에만 단발 재발급 |
| **호출 유량(Rate Limit)** | **모의투자 초당 2건(2 TPS)**, 실전 기본 초당 20건(초과 시 `EGW00201`) | 비동기 Token-Bucket Rate Limiter 내장 (기본값: Paper `1.8 TPS`, Live `18 TPS` 안전 마진) + `EGW00201` 지수 백오프 재시도 |
| **미국 거래소 코드 불일치** | 주문·잔고는 `NASD`/`NYSE`/`AMEX`, 시세 조회는 `NAS`/`NYS`/`AMS` | 내부 표준 `Exchange(KRX, NASDAQ, NYSE, AMEX)`만 사용하고, `symbols.py`에서 API 성격에 따라 자동 변환 |
| **WebSocket 실시간** | REST 토큰과 별도로 `approval_key` 발급 필요, 네트워크 단절 가능 | Heartbeat + 지수 백오프 자동 재연결 + 재연결 시 구독 목록 자동 복구 |
| **장 시간 & 환율** | 한국(09:00~15:30 KST), 미국 정규장(서머타임 22:30~05:00 / 동절기 23:30~06:00 KST) | `America/New_York` + `Asia/Seoul` IANA 타임존 및 휴장일 캘린더(`exchange_calendars`) 기반 스케줄링 |
| **거래 비용 모델 (백테스트)** | 국내(수수료+유관기관 제비용 `~0.00364%`+매도 거래세), 미국(수수료+SEC Fee) | 시장별·계좌별 설정 가능한 `FeeModel` 주입 (백테스트 과최적화 방지) |

---

## 6. 리스크 관리 & 안전장치 (AI 자동매매 필수 가드레일)

1. **주문 멱등성 (Idempotency Key):**
   - `(strategy_id, run_id, symbol, side, time_bucket)` 기반 고유 키를 DB에 선기록해 재시도나 스케줄 중복 실행 시 이중 주문을 방지합니다.
2. **하드 리스크 한도 (`RiskConfig`):**
   - 1회 최대 주문 금액 및 계좌 대비 최대 단일 종목 비중 (예: 15%)
   - 일일 최대 손실 한도 (예: `-3%` 도달 시 당일 신규 매수 자동 차단)
   - 최대 낙폭(MDD) 서킷 브레이커 & 허용 종목 화이트리스트 / 블랙리스트
   - AI 에이전트 일일 LLM API 비용 상한 (토큰 폭주 방지)
3. **Global Kill Switch:**
   - 웹 대시보드 상단 및 텔레그램 `/kill` 명령으로 즉시 모든 전략 중지 + 신규 주문 차단 (+ 옵션: 미체결 주문 일괄 취소).
4. **승인 모드 (Human-in-the-Loop, 전략별 토글):**
   - 실전 전환 초기나 AI 전략의 경우 `AUTO` 대신 `APPROVAL_REQUIRED`로 설정해, 텔레그램/웹에서 근거를 보고 버튼 클릭 시에만 KIS로 주문을 전송할 수 있습니다.
5. **완전한 감사 로그 (Audit Trail):**
   - 모든 `WorkflowRun`의 입력 데이터 스냅샷, 지표 수치, AI 프롬프트·응답 근거, 리스크 검증 결과, KIS 주문번호·체결가를 DB에 영구 저장해 사후 복기를 지원합니다.

---

## 7. 단계별 구현 로드맵

### Phase 1 — KIS 모의투자 코어 & 모니터링 MVP *(우선 구현)*
- [ ] 모노레포 초기화 (`backend` FastAPI + `frontend` Next.js + SQLite WAL)
- [ ] `BrokerAdapter` 인터페이스 및 **`KISAdapter` (국내 + 미국 모의투자/실전)** 구현
  - 토큰 영속 캐시, 2/20 TPS Rate Limiter, 거래소 코드 매핑, 잔고/현재가/일봉/지정가·시장가 주문/취소
- [ ] `RiskManager` (단일 종목 한도, 일일 손실 한도, 멱등성, Kill Switch) + `ExecutionEngine`
- [ ] 텔레그램/슬랙 알림 연동
- [ ] 기본 모니터링 대시보드 (KRW/USD 잔고, 보유종목, 수동 테스트 주문, Kill Switch, 실행 로그)
- [ ] 검증: KIS 모의투자 계좌에서 국내 1종목 + 미국 1종목 시세 조회 → 리스크 통과 → 모의 주문/취소 E2E 테스트

### Phase 2 — 통합 워크플로우 엔진 & 비주얼 노드 에디터
- [ ] `WorkflowGraph` JSON 스키마 & DAG 실행기 (`workflow/runner.py`)
- [ ] 기본 노드 구현: `Trigger`, `OHLCV`, `Indicator(RSI/MACD/EMA/BB)`, `Condition`, `DCA/Rebalance`, `Python CodeNode`, `RiskGate`, `OrderIntent`, `Notify`
- [ ] Next.js `@xyflow/react` 기반 비주얼 전략 에디터 UI (노드 드래그&드롭, 파라미터 편집, JSON 저장, 단건 Dry-Run 실행 시각화)

### Phase 3 — 백테스트 엔진 & 전략 리포트
- [ ] 과거 시세(국내/미국 OHLCV) 수집·Parquet 캐싱 파이프라인
- [ ] 동일한 `WorkflowGraph`를 과거 데이터로 재생하는 이벤트 기반 백테스터 (`BacktestBroker` + KR/US 수수료·세금·슬리피지)
- [ ] 웹 백테스트 결과 페이지 (Equity Curve, Drawdown, CAGR, Sharpe, MDD, 승률, 거래별 매매 타점 차트)

### Phase 4 — AI 멀티 에이전트 노드 & 고도화
- [ ] `LLMAnalystNode`, `MultiAgentDebateNode` (Bull/Bear 토론 + 리스크 검토, 구조화 출력 스키마 강제)
- [ ] 뉴스/공시/재무 데이터 노드 및 KIS WebSocket 실시간 시세 트리거 연동
- [ ] 텔레그램 Human-in-the-Loop 주문 승인 워크플로우
- [ ] 실전 전환 체크리스트 및 추가 브로커 어댑터(IBKR / 메리츠 / 키움 등) 확장
