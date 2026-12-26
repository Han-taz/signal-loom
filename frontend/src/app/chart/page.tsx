import { ChartScreen } from "@/components/chart/ChartScreen";
import { parseSymbolKey } from "@/lib/symbols";

export default async function ChartPage({ searchParams }: { searchParams: Promise<{ symbol?: string }> }) {
  return <ChartScreen requested={parseSymbolKey((await searchParams).symbol)} />;
}
