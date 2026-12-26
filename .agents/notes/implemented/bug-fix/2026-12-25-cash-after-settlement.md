# Agent Note: Cash after settlement

Status: implemented

## Problem

KIS keeps the money of a KR purchase in `dnca_tot_amt` for two business days. The app used that field, so available cash, position sizes and the cash check ignored every recent purchase. The US balance reply has no cash field at all, so dollars were always 0 and no US purchase could pass.

## Decision

KR cash is the D+2 amount `prvs_rcdl_excc_amt`, limited by the same sum made from its parts. US cash is `ovrs_ord_psbl_amt` from the order-capacity call. The [KIS reference](../../../../docs/subsystems/broker-kis.md) states the rules for blank and zero fields.

## Alternatives considered

- **The KR order-capacity call.** Rejected: it needs a stock and a price, costs one more of about 0.8 requests a second, and returned the same amount less the commission.
- **Falling back to `dnca_tot_amt` when D+2 is blank.** Rejected: that is the overstated amount.
- **`frcr_dncl_amt_2` from the present-balance call for dollars.** Rejected: it was 0 on a paper account that KIS lets buy for $100,000.
- **`frcr_ord_psbl_amt1` for dollars.** Rejected: it counts won, which the KR balance already holds.

## Consequences

An account reading takes three requests instead of two. Points already stored in the account history keep the old cash value. If KIS takes open US purchases off the capacity, USD equity dips until they fill, which can only block purchases.
