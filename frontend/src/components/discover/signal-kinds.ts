import type { RadarSignalKind } from "@/lib/radar-schemas";

/** Thresholds repeat `backend/app/radar/scoring.py`. The evidence of each signal shows the measured ones. */
export const SIGNAL_NAMES: Record<RadarSignalKind, { ko: string; en: string; meaningKo: string; meaningEn: string }> = {
  us_kr_spillover: { ko: "미국 급등락 연동", en: "US move, Korean peer", meaningKo: "간밤 크게 움직인 미국 대표주와 함께 움직이는 국내 종목입니다.", meaningEn: "A Korean symbol tied to a US leader that moved sharply overnight." },
  rsi_oversold: { ko: "RSI 35 이하", en: "RSI 35 or lower", meaningKo: "14일 RSI가 35 이하입니다. RSI는 최근 오른 날과 내린 날의 힘을 0에서 100으로 나타냅니다.", meaningEn: "14-day RSI is 35 or lower. RSI rates recent gains against losses from 0 to 100." },
  dip_pullback: { ko: "고점 대비 하락", en: "Pullback", meaningKo: "최근 20일 고점보다 7% 이상 내려왔습니다.", meaningEn: "At least 7% below the 20-day high." },
  turtle_breakout: { ko: "20일 신고가", en: "20-day high", meaningKo: "종가가 직전 20거래일 최고가를 넘었습니다.", meaningEn: "Closed above the highest price of the previous 20 days." },
  bollinger_bounce: { ko: "볼린저 하단", en: "Lower Bollinger band", meaningKo: "20일 평균에서 아래로 많이 벗어난 자리입니다. 볼린저 밴드는 평균 위아래로 가격이 보통 머무는 폭입니다.", meaningEn: "Near the bottom of the band where prices usually stay around the 20-day average." },
  disparity_oversold: { ko: "20일선 아래로 이탈", en: "Below 20-day average", meaningKo: "20일 이동평균보다 5% 이상 낮습니다.", meaningEn: "At least 5% below the 20-day average." },
  macd_turn: { ko: "MACD 상승 전환", en: "MACD turned up", meaningKo: "짧은 평균과 긴 평균의 차이가 하락에서 상승으로 바뀌었습니다.", meaningEn: "The gap between a short and a long average turned from falling to rising." },
};
