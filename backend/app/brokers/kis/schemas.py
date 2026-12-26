"""Private Pydantic v2 wire schemas for KIS REST API payloads (D.1, G.4)."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class KisOAuthTokenPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    access_token: str = Field(min_length=1)
    expires_in: int = Field(gt=0)


class KisEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rt_cd: str
    msg_cd: str = ""
    msg1: str = ""


class KisDomesticQuoteOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stck_prpr: Decimal
    acml_vol: int = 0


class KisDomesticQuoteResponse(KisEnvelope):
    output: KisDomesticQuoteOutput | None = None


class KisOverseasQuoteOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # Blank for a symbol that KIS does not list on this exchange.
    last: str = ""
    tvol: str = ""


class KisOverseasQuoteResponse(KisEnvelope):
    output: KisOverseasQuoteOutput | None = None


class KisDomesticPositionItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pdno: str
    prdt_name: str = ""
    hldg_qty: Decimal
    pchs_avg_pric: Decimal
    prpr: Decimal


class KisDomesticSummaryItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tot_evlu_amt: Decimal
    # Deposit once the trades of yesterday and today have settled (D+2).
    prvs_rcdl_excc_amt: str = ""
    # Deposit now. A purchase leaves it untouched for two days.
    dnca_tot_amt: str = ""
    bfdy_buy_amt: str = ""
    thdt_buy_amt: str = ""
    bfdy_sll_amt: str = ""
    thdt_sll_amt: str = ""
    bfdy_tlex_amt: str = ""
    thdt_tlex_amt: str = ""


class KisDomesticBalanceResponse(KisEnvelope):
    output1: list[KisDomesticPositionItem] = Field(default_factory=list)
    output2: list[KisDomesticSummaryItem] = Field(default_factory=list)


class KisOverseasPositionItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ovrs_pdno: str
    ovrs_item_name: str = ""
    ovrs_excg_cd: str
    ovrs_cblc_qty: Decimal
    pchs_avg_pric: Decimal
    now_pric2: Decimal


class KisOverseasBalanceResponse(KisEnvelope):
    output1: list[KisOverseasPositionItem] = Field(default_factory=list)


class KisOverseasOrderCapacity(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tr_crcy_cd: str
    # Own dollars plus reusable sale proceeds. Won that KIS could exchange is not in it.
    ovrs_ord_psbl_amt: Decimal


class KisOverseasOrderCapacityResponse(KisEnvelope):
    output: KisOverseasOrderCapacity | None = None


class KisOrderOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ODNO: str = Field(min_length=1)
    KRX_FWDG_ORD_ORGNO: str = ""


class KisOrderResponse(KisEnvelope):
    output: KisOrderOutput | None = None


class KisDomesticDailyBarItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stck_bsop_date: str = ""
    stck_oprc: str = ""
    stck_hgpr: str = ""
    stck_lwpr: str = ""
    stck_clpr: str = ""
    acml_vol: str = "0"


class KisDomesticDailyChartResponse(KisEnvelope):
    output2: list[KisDomesticDailyBarItem] = Field(default_factory=list)


class KisOverseasDailyBarItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    xymd: str = ""
    open: str = ""
    high: str = ""
    low: str = ""
    clos: str = ""
    tvol: str = "0"


class KisOverseasDailyChartResponse(KisEnvelope):
    output2: list[KisOverseasDailyBarItem] = Field(default_factory=list)


class KisDomesticFillItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    odno: str = ""
    orgn_odno: str = ""
    ord_dt: str = ""
    ord_tmd: str = ""
    pdno: str = ""
    sll_buy_dvsn_cd: str = ""
    ord_qty: str = "0"
    ord_unpr: str = "0"
    tot_ccld_qty: str = "0"
    rmn_qty: str = "0"
    avg_prvs: str = "0"
    cncl_yn: str = ""
    cncl_cfrm_qty: str = "0"
    rjct_qty: str = "0"
    rjct_rson: str = ""
    excg_id_dvsn_cd: str = "KRX"


class KisDomesticFillsResponse(KisEnvelope):
    output1: list[KisDomesticFillItem] = Field(default_factory=list)


class KisOverseasFillItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    odno: str = ""
    orgn_odno: str = ""
    dmst_ord_dt: str = ""
    thco_ord_tmd: str = ""
    pdno: str = ""
    ovrs_excg_cd: str = ""
    sll_buy_dvsn_cd: str = ""
    ft_ord_qty: str = "0"
    ft_ord_unpr3: str = "0"
    ft_ccld_qty: str = "0"
    nccs_qty: str = ""
    rvse_cncl_dvsn: str = ""
    ft_ccld_unpr3: str = "0"
    prcs_stat_name: str = ""
    rjct_rson: str = ""


class KisOverseasFillsResponse(KisEnvelope):
    output: list[KisOverseasFillItem] = Field(default_factory=list)
