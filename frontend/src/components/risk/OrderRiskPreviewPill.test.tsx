import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { OrderRiskPreviewPill } from "@/components/risk/OrderRiskPreviewPill";
import { RiskApiClient } from "@/lib/risk-api";
import type { RiskXRayPreviewResponse } from "@/lib/risk-schemas";
import { json as jsonResponse } from "@/test/fake-server";

afterEach(cleanup);

describe("order risk preview", () => {
  it("debounces and renders OrderRiskPreviewPill with pre-order warnings & rejection reasons", async () => {
    const previewResp: RiskXRayPreviewResponse = {
      approved: false,
      rejection_reasons: ["symbol_weight_exceeds_limit:0.45>0.20"],
      risk_checks: [
        {
          rule_code: "RISK_SYMBOL_WEIGHT",
          passed: false,
          observed: "0.45",
          limit: "0.20",
          unit: "ratio",
          detail: "",
        },
      ],
      severity: "danger",
      theme_id: "semiconductors_ai",
      theme_label_ko: "반도체 · AI",
      theme_label_en: "Semiconductors & AI",
      theme_weight_before: "0.3000",
      theme_weight_after: "0.4500",
      worst_scenario_id: "semi_ai_winter",
      worst_stress_pnl_before_krw: "-1000000.00",
      worst_stress_pnl_after_krw: "-1500000.00",
      worst_stress_delta_krw: "-500000.00",
      unhedged_usd_ratio_before: "0.2000",
      unhedged_usd_ratio_after: "0.2000",
      warnings_ko: ["이 주문 후 '반도체 · AI' 비중이 45.0%로 커집니다."],
      warnings_en: ["After this order, Semiconductors & AI reaches 45.0%."],
    };

    const client = new RiskApiClient("http://test", async (input, init) => {
      if (String(input).endsWith("/api/v1/risk/xray/preview") && init?.method === "POST") {
        return jsonResponse(previewResp);
      }
      return jsonResponse({}, 404);
    });

    render(
      <OrderRiskPreviewPill
        symbol={{ exchange: "KRX", ticker: "005930" }}
        side="buy"
        quantity="20"
        referencePrice="80000"
        debounceMs={20}
        client={client}
      />,
    );

    const pill = await screen.findByTestId("order-risk-preview-pill");
    expect(pill).toHaveAttribute("data-severity", "danger");
    expect(pill).toHaveTextContent("거절됩니다 (한도에 걸림)");
    expect(pill).toHaveTextContent("30% → 45%");
    expect(pill).toHaveTextContent("-500,000원");
    expect(screen.getByTestId("order-risk-preview-reasons")).toHaveTextContent(
      "이 종목 비중이 45%가 되어 한 종목 한도 20%를 넘어요.",
    );
  });

  it("asks the server again when the halt changes", async () => {
    let asked = 0;
    const client = new RiskApiClient("http://test", async () => { asked += 1; return jsonResponse({}, 503); });
    const pill = (haltState: string) => <OrderRiskPreviewPill symbol={{ exchange: "KRX", ticker: "005930" }} side="buy" quantity="1"
      referencePrice="80000" debounceMs={1} client={client} haltState={haltState} />;
    const { rerender } = render(pill("halted"));
    await waitFor(() => expect(asked).toBe(1));
    rerender(pill("running"));
    await waitFor(() => expect(asked).toBe(2));
  });
});
