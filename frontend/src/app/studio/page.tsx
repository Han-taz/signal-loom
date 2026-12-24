import { StudioClient } from "@/components/studio/StudioClient";
import type { StudioQuery } from "@/lib/recipes";

export default async function StudioPage({
  searchParams,
}: {
  searchParams: Promise<StudioQuery>;
}) {
  const { stock, ticker, exchange, technique } = await searchParams;
  const query = { stock, ticker, exchange, technique };
  return <StudioClient key={JSON.stringify(query)} initialQuery={query} />;
}
