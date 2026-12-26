# Agent Note: Web search boundary and staged actions

Status: implemented

## Problem

The agent needs current news. A search sends text to another company, and its results are text by strangers that enters the same prompt as account data. The agent can also start watches, so an instruction hidden in a page could make it act or leak.

## Decision

`backend/app/search/` is off until the user connects a provider. `check_query` inspects every query in code before it leaves. Tools that start something only stage it; after web text was read in a chat, staged actions become proposals that the user accepts. Links, images, and suggestions in such a reply are filtered.

The recommended provider is the [AI connection](2026-12-25-search-through-ai-connection.md). GDELT works without a key and Tavily with one.

## Alternatives considered

- **Naver search API.** Rejected: since 2026-09-07 its terms reportedly forbid feeding results to an AI. This was read in press reports, not in the terms.
- **Brave Search API.** Rejected: its terms forbid storing results beyond transient use, and chats are stored here.
- **Google News RSS or scraping a search page.** Rejected: neither is offered for this use.
- **GDELT on by default.** Rejected: queries would leave the machine before the user agreed.
- **Prompt rules against leaks and injected instructions.** Rejected as the safeguard: a page can argue with a prompt. The prompt still states the rules.
- **Deciding at each call whether to run or to propose.** Rejected: calls of one step run at the same time, so an action could run just before the search it was planned with.
- **Blocking every search after the account was read.** Rejected: many useful questions need both, and the query check covers the leak.

## Consequences

News on "my holdings" does not work until the user names a stock. The numbers rule refuses some harmless queries. The query check matches words and cannot stop a paraphrase, so it lowers the risk of a leak and does not remove it.
