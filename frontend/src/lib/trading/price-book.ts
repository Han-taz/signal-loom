import type { AccountSnapshot, Position, Quote, SymbolId } from "@/lib/schemas";
import { symbolKey } from "@/lib/symbols";
import type { Resource } from "@/lib/trading/resource";

/** The newest quote of each symbol this page has read. */
export type PriceBook = ReadonlyMap<string, Quote>;

export function withQuote(book: PriceBook, quote: Quote): PriceBook {
  const key = symbolKey(quote.symbol);
  const known = book.get(key);
  return known && known.as_of_utc >= quote.as_of_utc ? book : new Map(book).set(key, quote);
}

const readAt = (account: AccountSnapshot, position: Position): number => Date.parse(account.balances[position.currency]?.as_of_utc ?? "") || 0;

/**
 * The account with every holding at the newest price known, so that one stock has one price on a
 * screen. The account and the quotes are read at different moments.
 */
export function atNewestPrices(resource: Resource<AccountSnapshot>, book: PriceBook): Resource<AccountSnapshot> {
  if (resource.kind !== "ready" && resource.kind !== "stale") return resource;
  const { data } = resource;
  let changed = false;
  const positions = data.positions.map((position) => {
    const quote = book.get(symbolKey(position.symbol));
    if (!quote || Date.parse(quote.as_of_utc) <= readAt(data, position) || quote.last_price === position.last_price) return position;
    changed = true;
    return { ...position, last_price: quote.last_price };
  });
  return changed ? { ...resource, data: { ...data, positions } } : resource;
}

/** The newest price of a symbol, from its quote or from the account it is held in. */
export function newestQuote(symbol: SymbolId, account: AccountSnapshot | null, book: PriceBook): { price: string; asOf: string } | null {
  const key = symbolKey(symbol);
  const quote = book.get(key);
  const held = account?.positions.find((position) => symbolKey(position.symbol) === key);
  const accountAt = account && held ? account.balances[held.currency]?.as_of_utc : undefined;
  if (held && accountAt && (!quote || Date.parse(accountAt) > Date.parse(quote.as_of_utc))) return { price: held.last_price, asOf: accountAt };
  return quote ? { price: quote.last_price, asOf: quote.as_of_utc } : null;
}
