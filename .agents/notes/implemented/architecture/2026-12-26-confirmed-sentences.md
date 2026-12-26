# Agent Note: The owner confirms a sentence, never an unread graph

Status: implemented

## Problem

Three user tests in a row failed on edits by chat. In the third, 3 of 36 requests to the real model changed a sale against the request, and nothing said so. "120일선 아래에서 사고 아래로 내려가면 팔아" came back with a sale above the line. Each round had added checks around a graph that a model had built. All of them shared one premise: a change that the reader could not confirm may be offered with a note.

A simulation of generated requests then showed that the reader itself was wrong in 5% of the edits: "파는 조건을 X로 바꿔줘" added a condition instead of replacing the old one, and an "or" was lost.

## Decision

- **Only the reader builds.** A change to what is bought, when it is sold, a stop, the size or the permission is offered only from words that were read completely, and only when the graph, read back, does exactly that.
- **A model translates.** It says the wish in the reader's sentences. The server follows each sentence once, compares numbers, sides, index and stock with the message, and shows what is left. The owner presses the sentence, and the reader builds it.
- **The offer shows its result.** Below each sentence stand the change and every rule that would sell, read from the graph after the sentence. Six rounds of checks on the words each missed another one ("only", "and", "instead of"), so the words are no longer what the owner has to trust.
- **Vague words give choices.** Two or three sentences with example numbers, and no guess on the graph.
- **The app reads its own words.** `condition_words.py` holds one wording for each condition and the way back, so that every sentence the app writes can be sent to it.
- **An oracle outside the reader decides in the tests.** It runs the requested rule and the offered graph on random prices.

The tool loop that let a model edit and create graphs, the check of its operations, the sentence compiler prompt, and `/strategy-dna/refine` are gone.

## Alternatives considered

- **More checks on graphs that a model builds.** Rejected: this was the premise that failed three times.
- **Build at once from the translated sentence.** Rejected: a translation can be wrong as well. solar-pro4 once turned "20일선 닿으면 팔아" into a sale below the line. The owner has to see the sentence first.
- **Only the reader, without a model.** Rejected: it read 6 of 54 messages typed the way people type.
- **Compare the settings of the graph in the corpus test.** Rejected: that repeats the reader's own view of the graph. A reversed sale shows up on a price path whatever the reader believes.

## Consequences

A wish in everyday words needs one more press. A strategy for several stocks can no longer be made in the chat, only from the library and the editor. What the reader does not know is refused, so its vocabulary limits the chat, and a new wording goes into `sentence_words.py` or `spoken.py` together with a case in `test_rule_corpus.py`.
