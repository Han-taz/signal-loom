import { StudioClient } from "@/components/studio/StudioClient";

export default async function StudioPage({ searchParams }: { searchParams: Promise<{ stock?: string }> }) {
  const { stock } = await searchParams;
  return <StudioClient key={stock} initialStock={stock} />;
}
