# Agent Note: Search through the AI connection

Status: implemented

## Problem

GDELT refused both searches of the first real chat. The model then filled its answer with market commentary from memory under a heading that looked current. The owner's LiteLLM gateway already offers models that search the web.

## Decision

`backend/app/search/ai_provider.py` searches with a gateway model and is the recommended provider. It reads only the structured search records of the reply. Connecting runs one real search and stores the model that worked. Providers the user turned on earlier take over when it fails.

`backend/app/copilot/news_answer.py` replaces the model's text when a chat needs news and no search returned any.

## Alternatives considered

- **Taking headlines from the model's text.** Rejected: a model can invent a title, an address, or a date.
- **Trusting the gateway's list of models that can search.** Rejected: Gemini models are on it, but their links hide the publisher behind a redirect. One real search is the proof.
- **Falling back to GDELT for everyone.** Rejected: the query would go to a service the user did not turn on.
- **Turning the search on when a gateway is connected.** Rejected: a search may cost money and sends text away.
- **A stricter prompt instead of a replaced answer.** Rejected: the prompt already forbade news from memory.
- **Removing single sentences that look like news.** Rejected: no rule tells a remembered claim from a checked one.

## Consequences

Each search bills about $0.01 plus tokens at December 2026 prices. A mixed question whose search failed loses the model's prose and shows the values that tools returned. Only LiteLLM gateways can search; a direct Anthropic or OpenAI connection cannot yet.
