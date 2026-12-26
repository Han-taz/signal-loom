# Subsystem: Copilot Agent

Reference contract for `backend/app/copilot/` and `backend/app/search/`. The agent reads data, proposes strategy changes, and starts watches. It has no tool that orders, enables a strategy, loosens a limit, or raises a permission. `scripts/verify_invariants.py` rejects an import of a broker adapter, the execution engine, or the scheduler from both packages.

## Tools

| Group | Tools | Effect |
|---|---|---|
| Read | quotes, indicators, account, limits, receipts, radar, 13F, economic calendar, `list_watches` | None |
| Web | `web_search`, present only while a provider is connected | Sends a checked query |
| Actions | `create_watch`, `delete_watch` | Staged, see below |

No tool changes a strategy. A model only words a wish, see [Strategy changes](#strategy-changes). `GET /api/v1/copilot/capabilities` lists what is available now.

The indicator, account and limit tools return `facts_ko`: finished Korean names with values and judgements, such as the position inside the 60-day range in percent, or what a limit does. The values of the last daily bar carry its date in their name, so that they are not taken for those of a period. The model copies them and judges no number itself. `copilot/plain_facts.py` owns the words. The indicator tool describes the last `lookback` days but reads enough earlier bars for a [settled RSI](workflow-engine.md).

`copilot/share_answers.py` answers "내 주식 몇 주를 지켜 줘?" and "왜 안 팔았어?" from the server's records, also with a model connected. It names only causes that a record shows, and says so when none does. Every count comes with what still prevents a sale: a paused strategy, a missing approval, a rule without a stop, the full stop. The tool `get_strategy_shares` gives a model the same sentences. "내 삼성전자 5주를 지켜 줘" is answered there too: with the state, and with the one setting that changes it. A model's line that sends the user to "내 주식 수 알려주기" is taken out while no strategy shows that button.

### Words of a reply

`_in_plain_words` runs once on the finished reply. [`plain_words.py`](../../backend/app/copilot/plain_words.py) owns the rules:

- `KRX:005930` becomes the stock's name, a UTC time becomes Korean time, and IDs, field names and state codes become the words of the screens, such as 되돌리기, 감시, 승인 후 주문. Formulas, links and local times stay. Cards and change rows keep their internal names, because buttons send them back.
- `APP_FACTS` in `agent.py` says what the features of the app do. The model explains them only from there. Dates of US releases come from the calendar that 야간 보호 follows.
- A question such as "진행할까요?" is dropped from an answer and from the text beside a card, because nothing on the screen answers it. A question the agent needs answered is a reply of its own, with options.
- **Only the server says that the app cannot do something.** A sentence of the model that says so is dropped beside a strategy, and its reason for a part left out is replaced by the known reason, or by the formula block. In other answers the prompt lists what rules can use. "거래량 조건도 만들 수 있어?" is answered as a question and builds nothing.

## Turn stream

`POST /api/v1/copilot/stream` answers with JSON lines. The status line is sent before the turn starts, so a failure is a record too.

| Record | When |
|---|---|
| `{"type": "step", "step", "tool", "label_ko", "label_en", "state", "summary"}` | A tool starts (`running`), and again when it ends (`done` or `failed`) |
| `{"type": "meta", …}` and the surface envelopes | After the turn |
| `{"type": "done", …}` | Last. Holds every field of the `/copilot/turn` response |
| `{"type": "error", "code", "message"}` | Last, instead of `done`. The message has no internal detail |

Closing the connection cancels the model call. A turn that is already saving finishes its save, so a client that stopped should read the thread before it says that nothing happened. The client may choose the `thread_id` of a new chat. The thread exists only after its first answer is stored, so a client remembers the ID then and not when it asks. Until then `GET /copilot/threads/{id}` is 404.

## Actions

An action tool is an `ActionTool` with `prepare`, which validates, and `run`. A call only stages the prepared action. The turn decides after the model has finished:

- No web text in the chat: the actions run, and `extras.actions` reports each result.
- A `web_search` returned something in this turn or earlier in the stored chat: each action becomes an entry in `extras.action_proposals`. `POST /api/v1/agent/proposals/{id}/accept` runs it once. The order of calls inside the turn does not matter.
- History came without a stored chat: it counts as web text, because nothing shows that it is not.
- The user stopped the turn, or the model failed: nothing runs.

`create_watch` refuses a price that is already reached. "17만원 되면" names no direction, and the wrong one would fire at the next check, so the model is told the price and the other operator.

A new action tool joins `CopilotDataPorts.actions` and gets this behaviour without further code. Action proposals and change sets live in memory for 60 minutes, so a restart ends them.

## Web search

The user connects a provider with `PUT /api/v1/agent/search`. Nothing is sent before that. Settings and keys are in `web_search.json` beside the database, readable by the owner only. No endpoint returns a key.

| Provider | Key | Limits |
|---|---|---|
| AI connection (recommended) | None, uses the connected LiteLLM gateway | A model of the gateway searches with `web_search_options`. Korean queries, 5 to 10 seconds, billed by the AI provider. Connecting runs a real search and stores the first model that returned news, Claude Haiku before Sonnet. The user may choose another, which is tried first too. Gemini models are refused, because their links hide the publisher. |
| [GDELT DOC 2.0](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) | None | Titles only, last three months, English query words; Korean company names are translated. The date is when GDELT saw the article. One request every six seconds, and a 60-second pause after a refusal. GDELT refused 21 of 27 spaced requests on 2026-12-25, so treat it as a trial, not as a dependable source. |
| [Tavily](https://docs.tavily.com/documentation/api-reference/endpoint/search) | Yes | Korean queries, excerpts, and an estimated publication date. One credit per search. Its terms allow it to keep queries. |

`GET /agent/search` also returns `recommended`, `fallback`, `model`, and `models` per provider. `PUT` and `/test` take `model` for `ai`. A failed `PUT` is 422 and changes nothing. Providers the user turned on earlier stay as fallbacks, in order, when the active one fails. A provider that was never turned on receives nothing. Turning search off clears them, and deleting a key affects only its own provider.

From the AI connection only the search records count: title, address, quoted page text, and the age of the page. The model's own words are dropped, so an address it invents cannot appear. The age is a day count, so `date_kind` is `updated` and the time is always noon UTC. Pages older than the requested days are left out, and so are undated pages that the model did not quote.

**Second query.** When a provider returns nothing, `newest_first()` sends the first three words of the checked query with "이번 주 뉴스" or "news this week", once. Dates and event names in a query bring up articles about the event, which are then rightly dropped as too old. The second query only drops words, so it needs no other check.

**No news.** `copilot/news_answer.py` decides after the model has answered. If a search was made and none returned a page, or the user asked for news and no search ran, the model's text is replaced: the reply says that no news was found, why, and shows only the values that other tools returned. If the message asks for nothing current, the model's text stays under that notice. A model that answers a request for news without searching is sent back once.

**Outgoing.** `check_query` runs before every search and fails closed.

- It refuses numbers except years, dates, quarters, filing forms, and index names. A product code such as HBM4 passes if the user wrote it.
- It refuses amounts in words, personal wording, addresses, links, and names of saved strategies.
- It compares the text as a reader sees it: NFKC form, without invisible characters. Letters outside Hangul and Latin are refused. The provider receives this form.
- A held stock may be named only if the user named it in this chat or has it open. Names come from the catalog and from the broker's balance. A word that points to the stock counts as its name: `hynix` for SK Hynix, a group name, a nickname, a Korean spelling, and all of these joined, split, or attached to another word. A group name in the user's words excuses only itself. A word is private unless `company_names.py` lists it as a topic, so a new catalog entry is covered at once. If a held stock has no known name, only common words and the user's own may leave.
- When the account cannot be read, the last reading counts. Without one, every listed stock counts as held.
- It cannot recognise a person's name, because the app does not know any. It also cannot recognise a product or an event that the catalog does not link to a stock.

**Incoming.** Results are untrusted data. Titles and excerpts lose markup and invisible characters, and only plain `http` and `https` addresses are kept. After web text was read, `_without_web_links` filters the finished reply once: text, cards, tool calls, extras, and the chat title. Only links that a search returned stay. A link counts as the same when it differs in percent-encoding, Unicode form or `&amp;`, and the reply then gets the spelling of the search. A link sign without a link is removed. Everything else loses its addresses and the bracket pairs that Markdown needs for a link. The notes of proposed actions and the texts of a proposed graph are filtered before they are stored. The reply carries no suggestions, because a click on one would send web-written text as the user's words.

**A strategy that never buys** is not offered. The chat names the contradiction, asks when to buy, and suggests three rules, whether a model or the rules built it.

A turn makes at most three searches and five actions.

### What only the server may say

[`truth.py`](../../backend/app/copilot/truth.py) runs on every text of a model:

- A sentence that claims that something of the app was applied, saved, started, ordered or alerted is taken out. The lines under the answer come from the actions that really ran. If there are none, one line says that nothing changed.
- "적용됐어?" and "저장됐어?" are answered without a model: from the graphs a change set made, the stored strategy, its schedules and the watches.
- An answer about the open strategy starts with its rule in the reader's sentences (`rule_sentences`). A sentence of the model that states a rule the graph does not have, or joins several settings in one sentence, is taken out. "RSI 70 이상일 때 7% 손절로 팔아요" was such a sentence: each part was true and the whole was not.
- The next turn's model reads which proposed changes were applied and which were not.

## Strategy changes

Only the app's reader changes a strategy. Each request becomes a card in `extras.change_set`. [`settle.py`](../../backend/app/copilot/settle.py) makes them, and a card does exactly what it says:

- `title_ko` and `also_ko` are read from the graphs before and after the card, as the difference of their `Fact` values. `request` holds the user's words. A change without a difference makes no card.
- [`rule_edits.py`](../../backend/app/copilot/rule_edits.py) reads a message clause by clause. A clause counts when every word of it is read. It is built again for each selection, so "손절 5%" and "익절 10%" stand alone although they share a block.
- Conditions go through [`signal_edits.py`](../../backend/app/copilot/signal_edits.py), which decides how a new one joins: "때만" has to hold as well, "때도" is enough alone, "말고" and "바꿔" replace. When the words leave that open, the answer is a question.
- [`signal_rewrite.py`](../../backend/app/copilot/signal_rewrite.py) then rewires the graph, reads it back, and fails unless it buys and sells on exactly the wanted conditions.
- "매도 조건 없애줘" with several selling rules lists them and asks which one. "전부" removes all, one card for each. When no rule would sell any more, `warnings` says so.
- A clause that removes and names a whole condition ("데드크로스 매도 빼줘") drops that rule, or says that there is none. It never goes to the reader that adds conditions.
- "이미 그렇게 되어 있어요" about a sale also lists every other rule that sells. "데드크로스에만 팔아" is not done while a stop sells too, so the answer asks which rule goes.
- A sale at a time or after some days ("주말 전에", "일주일 뒤") has no rule. It gets a reason and no other sale in its place.
- While a part is unread, no card takes a sale or a stop away. The rest of the sentence may have been its replacement.
- Two values for one setting, a level that can never happen, buying and selling on the same state, and a rule after which the strategy never buys get a reason and no card.
- A strategy with several orders or a formula without words only gets what stands beside its rule: stops, size, one share of a portfolio, one more condition.
- `requires` lists rows without which a row is not valid or would do something else.
- `/apply` and `/preview` also return `rule_ko` and `rule_en`, the whole strategy after the choice in sentences. The pane previews all cards together.
- `POST /api/v1/agent/change-sets/{id}/apply` and `/preview` take `change_ids` and the current canvas. The server replays the selection from the original graph in the original order, so the order of clicks does not change the result. It returns 409 if the canvas is neither the original nor a graph this set returned, so undo and redo keep working.
- `/drop` rules rows out together with rows that need them.
- The older card with `proposal_id` still applies everything at once. Applying never saves.

### Everyday words

[`glossary.py`](../../backend/app/copilot/glossary.py) is one table of trading words as people type them ("데크", "로스컷", "치아라"), each with the word of the app that it means. It serves four readers: `everyday.py`, the prompt of `rephrase.py`, `GET /api/v1/copilot/glossary`, and the 용어사전 view of the pane.

- When the clause reader leaves a part unread, [`everyday.py`](../../backend/app/copilot/everyday.py) says the whole message again in the app's sentences, using the rules that the strategy has. "A 말고 B", "A는 두고 B만 빼", "A만 남기고", "8에서 5로" and "반으로" are read this way. The clause reader then follows these sentences like any other message.
- It is used whole or not at all. One word that is not in the table stops it, and the answer names the word.
- A rule that the message wants to keep has to be there afterwards, or nothing is offered.
- A reason before the wish ("너무 출렁거려서요, ...") is left out only when its ending marks it as a reason, or when it holds no number, no negation and no word of a rule. The answer lists what was left out.
- Where the clause reader asks a question, the question stays. "비중 5% 줄여줘" can mean by or to.
- To add a word, put it into `TERMS` with a pattern that also matches the words in `says`. `tests/test_glossary.py` reads every word and sends every example, and compares readings with an oracle that runs both rules on random prices.

### What a model may do

1. The rules read the message ([sentence rules](workflow-engine.md#strategy-sentences)). If every part has a change or a reason, no model is asked.
2. Otherwise [`rephrase.py`](../../backend/app/copilot/rephrase.py) asks a model to say the whole wish in sentences that the reader knows, and to name what no sentence can say. It gets one correction.
3. The reader follows each sentence once on the open strategy. A sentence is dropped when a part is not read or nothing changes, and when it brings a number, an index, a stock or an "or" that the message does not have, puts a number on the other side, keeps a value that was to be replaced, or weakens a sale that the message does not name. For a new strategy it is also dropped when it turns a buying condition that the reader had read into another one, such as a crossing into being above the line.
4. The reply shows the sentences and builds nothing. For a change to a strategy, `outcome()` in [`changes.py`](../../backend/app/copilot/changes.py) follows each sentence and prints below it what changes and every rule that would sell afterwards. The sentences of a question get the same lines. These lines are read from the graph, so they stay true when a model misses "only" or "and". Checks on the words lower the number of wrong offers; the printed result is what the owner relies on. "이렇게 이해했습니다" stands only over a whole new strategy that has every number of the message.
5. A press sends the sentence as the user's message, and step 1 builds it.

Every suggestion of every reply passes `_that_work`, which follows it once, so a button never leads to a refusal. Without a model the reasons and the reader's own ideas remain.

A model's free text is checked as well ([`truth.py`](../../backend/app/copilot/truth.py)). Sentences about 전체 정지, 야간 보호 and 위험 한도 are replaced by fixed text of the app, because a model with these facts in its prompt still wrote that the stop button lets sales through. On a question about the open strategy, its rules come first, read from the graph. Sentences about whether it runs, how near a crossing is and what a repeated signal buys are taken out, and what remains stands under "AI가 덧붙인 설명 (틀릴 수 있어요)".

`extras.checks` holds one row for each part. For a new strategy the server reads the finished graph and compares it with every phrase ([`read_back.py`](../../backend/app/copilot/read_back.py)).

| `status` | Meaning |
|---|---|
| `done` | The graph does this. `asked` says it in one sentence |
| `differs` | Understood, but the graph has something else. `asked` and `built` say both |
| `not_checked` | Not in the strategy. `reason` says why |
| `not_asked` | Only for a new strategy: the graph does this and nobody asked |

- `not_understood` holds every `differs` and `not_checked` entry.
- The warnings also stand in the reply text, which is what the pane shows. `extras.warnings` names a strategy that can never buy, an indicator with too few bars, an AI node that does not wait for the rules before it, and a change that leaves no selling rule. `/strategy-dna/compile` puts the first three in `warnings`.
- A number without an indicator ("30 이하면 사고") builds nothing. The reply proposes the sentence with RSI in it.
- Without a model, an edit is offered only when every clause was read.

The card of a new strategy shows a field only for a setting the strategy has, and its button starts from the graph that was shown.

### Proof

`tests/test_rule_corpus.py` generates edits and new strategies together with the rule that each one asks for, written as code. `tests/rule_lab.py` runs that rule and the offered graph on random prices and compares the days on which they buy and sell. It imports nothing of the reader, and one test compares it with the blocks that trade. `tests/fixtures/typed_requests.json` holds messages that another model typed, with their rules and the sentences that solar-pro4 gave back.

## Decisions

- [Web search boundary and staged actions](../../.agents/notes/implemented/architecture/2026-12-25-web-search-boundary.md)
- [The graph decides what is done](../../.agents/notes/implemented/architecture/2026-12-25-read-back-check.md)
- [The owner confirms a sentence, never an unread graph](../../.agents/notes/implemented/architecture/2026-12-26-confirmed-sentences.md)
- [Cards come from the graphs, not from the model](../../.agents/notes/implemented/architecture/2026-12-26-cards-from-the-graph.md)
- [Separable change sets](../../.agents/notes/implemented/feature/2026-12-25-separable-change-sets.md)
