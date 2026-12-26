# Agent Note: A luck test for ranks and an outcome for fixed weights

Status: implemented

## Problem

Random entry fits only a strategy that times one symbol. For everything else `luck` was `not_applicable`, which never blocked. A rank or a rebalanced portfolio on random prices was therefore `paper_ready` whenever its market rose.

## Decision

- A rank is compared with random rankings of the same universe under the same rules. One relabelling of the symbols holds for a whole path, so a random ranking is as persistent as the real one.
- The strategy and the random paths share one fast model of the node. A test holds the model to the engine's result.
- The universe is compared with a market fund. When nearly every member beat it, `luck` fails with `hindsight_universe`. A validation with a rank therefore needs the fund's prices, and answers 409 without them.
- Fixed weights get the outcome `holding_plan` with their costs and risks. There is no skill in them to test.
- `paper_ready` requires `luck` to pass (p <= 0.05). `weak` luck ends in `review`. A strategy without a fitting test ends in `not_enough_evidence` with `luck_untested`.

## Alternatives considered

- **Running the engine on random ranks.** Rejected: 500 runs of several seconds each.
- **Fresh random picks every period.** Rejected: their results spread over many names, while a steady factor holds the same few. The comparison would call any steady ranking exceptional, in either direction.
- **Comparing the engine's own return with modelled random returns.** Rejected: whole shares and settlement days would count as skill or bad luck.
- **Detecting hindsight without a market fund.** Rejected: a universe in which everything rose is also what a rising market looks like.
- **Making the fund optional.** Rejected: the check would then be missing for exactly those who never loaded it, without a word.
- **Failing fixed weights in `luck`.** Rejected: holding 60/40 is a fair plan, and "review" would send the owner looking for a mistake.
- **Letting `weak` luck (p <= 0.20) be `paper_ready`.** Rejected: one rule in five without skill would clear the only check that asks about skill.

## Consequences

- A rule without skill can be `paper_ready` in at most 5% of cases. [`measure_false_passes.py`](../../../../backend/scripts/measure_false_passes.py) measures the rate; the results are in the [quant analysis doc](../../../../docs/subsystems/quant-analysis.md#false-passes).
- A universe of three symbols can never be `paper_ready`: six rankings cannot show a 5% chance.
- On 600 random universes with equal expected returns, half of them with unequal volatility, p was at most 0.05 in 4.5% and at most 0.20 in 19%. No factor kind stood out.
- The hindsight rule reads members as independent. A sector that beat the market as a whole is flagged as well, which is also a choice made knowing the outcome.
