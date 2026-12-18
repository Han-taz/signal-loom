import { StudioClient } from "@/components/studio/StudioClient";

export default async function StudioPage({
  searchParams,
}: {
  searchParams: Promise<{ stock?: string; ticker?: string }>;
}) {
  const { stock, ticker } = await searchParams;
  const initialStock = stock ?? ticker;
  return <StudioClient key={initialStock} initialStock={initialStock} />;
}
