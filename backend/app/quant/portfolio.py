"""Correlation, risk contribution and the combined curve of several sleeves in one currency."""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal
from itertools import accumulate, combinations_with_replacement
from statistics import fmean

from app.quant.models import (
    MIN_RETURNS,
    CorrelationCell,
    PortfolioReport,
    Reason,
    RiskShare,
    SeriesPoint,
    Sleeve,
)
from app.quant.returns import common_returns
from app.quant.stats import (
    FLAT,
    annual_growth,
    growth,
    rate_from,
    series_point,
    sharpe,
    stat,
    stdev,
)

Matrix = list[list[float]]


def covariance(rows: Sequence[Sequence[float]]) -> Matrix:
    """Sample covariance of equally long rows."""
    count = len(rows[0])
    means = [fmean(row) for row in rows]
    centred = [[v - mu for v in row] for row, mu in zip(rows, means, strict=True)]
    return [[math.fsum(map(float.__mul__, a, b)) / (count - 1) for b in centred] for a in centred]


def risk_shares(cov: Matrix, holding: Sequence[float]) -> list[float] | None:
    """Each member's part of the variance. Shares sum to 1; a hedge can be negative."""
    pull = [math.fsum(c * h for c, h in zip(row, holding, strict=True)) for row in cov]
    parts = [h * p for h, p in zip(holding, pull, strict=True)]
    variance = math.fsum(parts)
    return None if variance <= FLAT**2 else [part / variance for part in parts]


def analyze_portfolio(sleeves: Sequence[Sleeve], *, periods_per_year: int) -> PortfolioReport:
    """Report on the days every sleeve has. Sleeve order never changes the result."""
    members = sorted(sleeves, key=lambda sleeve: sleeve.name)
    if not members:
        raise ValueError("at least one sleeve is required")
    if len({m.name for m in members}) != len(members):
        raise ValueError("sleeve names must be unique")
    if len({m.currency for m in members}) != 1:
        raise ValueError("all sleeves must share one currency")
    if sum((m.weight for m in members), Decimal("0")) > 1:
        raise ValueError("weights must not exceed 1 in total")

    outcome = common_returns([m.values for m in members])
    if isinstance(outcome, Reason):
        return _report(members, 0, outcome)
    count = len(outcome[0].values)
    if count < MIN_RETURNS:
        return _report(members, count, Reason.TOO_FEW_RETURNS)

    rows = [series.values for series in outcome]
    holding = [float(m.weight) for m in members]
    combined = [
        math.fsum(h * v for h, v in zip(holding, day, strict=True))
        for day in zip(*rows, strict=True)
    ]
    curve = list(accumulate(map(math.log1p, combined), initial=0.0))
    drawdown = -math.expm1(min(map(float.__sub__, curve, accumulate(curve, max))))
    root = math.sqrt(periods_per_year)
    cov = covariance(rows)
    ratio = sharpe(combined)
    return _report(
        members,
        count,
        Reason.ZERO_VARIANCE,
        cov=cov,
        spreads=[stdev(row) for row in rows],
        shares=risk_shares(cov, holding),
        curve=tuple(
            series_point(day, rate_from(level), Reason.NOT_FINITE)
            for day, level in zip(outcome[0].days, curve[1:], strict=True)
        ),
        total=rate_from(curve[-1]),
        cagr=annual_growth(growth(combined), periods_per_year, count),
        volatility=(stdev(combined) or 0.0) * root,
        annual_sharpe=None if ratio is None else ratio * root,
        drawdown=drawdown,
    )


def _report(
    members: Sequence[Sleeve],
    count: int,
    missing: Reason,
    *,
    cov: Matrix | None = None,
    spreads: Sequence[float | None] = (),
    shares: Sequence[float] | None = None,
    curve: tuple[SeriesPoint, ...] = (),
    total: float | None = None,
    cagr: float | None = None,
    volatility: float | None = None,
    annual_sharpe: float | None = None,
    drawdown: float | None = None,
) -> PortfolioReport:
    def correlation(i: int, j: int) -> float | None:
        if cov is None:
            return None
        a, b = spreads[i], spreads[j]
        if a is None or b is None:
            return None
        return 1.0 if i == j else max(-1.0, min(1.0, cov[i][j] / (a * b)))

    return PortfolioReport(
        currency=members[0].currency,
        sample=count,
        correlations=tuple(
            CorrelationCell(
                first=members[i].name,
                second=members[j].name,
                correlation=stat(correlation(i, j), count, missing),
            )
            for i, j in combinations_with_replacement(range(len(members)), 2)
        ),
        risk_shares=tuple(
            RiskShare(
                name=member.name,
                weight=member.weight,
                share=stat(None if shares is None else shares[i], count, missing),
            )
            for i, member in enumerate(members)
        ),
        curve=curve,
        total_return=stat(total, count, missing),
        cagr=stat(cagr, count, missing),
        volatility=stat(volatility, count, missing),
        sharpe=stat(annual_sharpe, count, missing),
        max_drawdown=stat(drawdown, count, missing),
    )
