"""Every pass and weak cut-off of the product verdict. Policy, not statistics.

`strong` is needed for a pass and `weak` for a weak result; anything worse fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple


@dataclass(frozen=True)
class Cutoff:
    strong: Decimal
    weak: Decimal


class SampleBar(NamedTuple):
    closed_trades: int
    years: int


# Evidence: a pass needs the first bar. Meeting any one of the weak bars is weak.
SAMPLE_PASS = SampleBar(closed_trades=100, years=5)
SAMPLE_WEAK = (SampleBar(closed_trades=30, years=2), SampleBar(closed_trades=10, years=8))

# At most: share of random entries that did as well, and share of reshuffled paths that lose.
LUCK_P = Cutoff(Decimal("0.05"), Decimal("0.20"))
# A universe counts as chosen with hindsight when a fair coin would put this many of its members
# ahead of the market with at most this chance. Five of five is enough.
HINDSIGHT_P = Decimal("0.05")
# The best trade may make at most this share of the net profit. Without it there must be some left.
BEST_TRADE_SHARE = Decimal("0.5")
# How many best days are reported beside it. They are not graded: a buyer who never sells depends on
# a few days as well.
BEST_DAYS = 5
LOSING_SHARE = Cutoff(Decimal("0.20"), Decimal("0.40"))
# At least: neighbours' median Sharpe over the chosen one, and the deflated Sharpe probability.
NEIGHBOUR_RATIO = Cutoff(Decimal("0.7"), Decimal("0.4"))
DEFLATED_SHARPE = Cutoff(Decimal("0.95"), Decimal("0.80"))
# Under this many attempts the spread of their Sharpe values is unreliable.
MIN_TRIALS = 10
# A positive return at this cost multiple passes; one that is positive only at 1x is weak.
COST_MULTIPLE = Decimal("2")
# Unseen (or walk-forward test) Sharpe over the seen (training) one; positive but lower is weak.
UNSEEN_SHARPE_SHARE = Decimal("0.5")
UNSEEN_SHARE_OF_HISTORY = Decimal("0.3")
# A clear difference in risk from the held market: a Sharpe ratio this many times the lower one, and
# a maximum drawdown this small a share of the deeper one.
SAFER_SHARPE_MULTIPLE = Decimal("1.2")
SAFER_DRAWDOWN_SHARE = Decimal("0.8")
# More weak checks than this turn the verdict to review.
MAX_WEAK_CHECKS = 2
