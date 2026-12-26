# Agent Note: One Reader for Strategy Sentences

Status: implemented

## Problem

The rule parser searched the sentence once per setting, and three other pattern lists guessed afterwards which words had been used: `prompt_reading.py`, `check_create_request`, and `_sides_disagree`. The lists disagreed. "200일선 위에서 RSI 30 이하 매수" lost its 200-day filter without a word, "계속 보유" added a sell rule, and "손절 5% 익절 10%" set the target to 5%. In a corpus of 844 generated sentences, 120 came out right.

## Decision

`sentence.py` is the only reader. It assigns every word to one token, and a token is either read, with the settings it stands for, or unread. The strategy is assembled from those settings alone. After the build, the graph is read back and compared with them in both directions. The chat uses the same result to refuse a request and names the unread parts.

## Alternatives considered

- **More patterns in the old lists:** Rejected. Each missing wording was a silent change of the rule, and the lists had to agree with each other by hand.
- **Refuse every sentence with two conditions:** Rejected, because the engine supports both joins.
- **Nested joins in `EntryRuleSpec`:** Not needed for the reported cases. The parser names the part it cannot express.
- **A holding period in the engine:** Rejected here. It needs purchase dates per position in live runs, backtests, and Shadow Arena.

## Consequences

- A new wording needs a row in `sentence_words.py` and a line in the corpus. Without it, the wording is reported as unread.
- Endings are listed, so an unusual ending is reported even if its meaning is clear.
- "돌파" and "이탈" of a moving average stay states. A missed run on the day of a crossing would otherwise skip the sale.
- A graph that a model builds with the workflow tools does not pass through this reader. The chat compares its report with the message by shared words only.
