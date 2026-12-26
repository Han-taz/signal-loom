# Agent Note: Settled indicators

Status: implemented

## Problem

The chat showed RSI(14) 47.29 and the chart 47.82 for the same close. RSI, EMA and MACD carry every earlier bar with them, and each reader started at another bar. A strategy with a 60-bar price node compared a third value.

## Decision

`backend/app/workflow/warmup.py` states how many bars make the first one weigh less than 1 in 10,000. The runner tells each price node to read that many for the indicators it feeds, and the chat, the radar, the strategy check and the chart load the same number.

## Alternatives considered

- **Raising the default `lookback`.** Rejected: saved strategies keep their number, and other nodes read `closes` and `bar_count` of that window.
- **Computing every value from a fixed window.** Rejected: exact agreement would need a second definition of each indicator and would slow long charts.
- **Letting the chart use 60 bars too.** Rejected: that spreads the inaccurate value.

## Consequences

Nine of the recorded backtests changed and were recorded again; the others did not. Backtests still start unsettled on the first bars of their range. On a paper account the first run of a 200-day EMA may miss its time limit while about 13 pages load.
