import { NewStrategyScreen } from "@/components/strategy/NewStrategyScreen";
import type { StudioQuery } from "@/lib/recipes";

export default async function NewStrategyPage({ searchParams }: { searchParams: Promise<StudioQuery> }) {
  const { stock, ticker, exchange, technique } = await searchParams;
  const query = { stock, ticker, exchange, technique };
  return <NewStrategyScreen key={JSON.stringify(query)} query={query} />;
}
