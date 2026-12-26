import { DiscoverScreen } from "@/components/discover/DiscoverScreen";

export default async function DiscoverPage({ searchParams }: { searchParams: Promise<{ tab?: string; source?: string }> }) {
  const { tab, source } = await searchParams;
  return <DiscoverScreen initialTab={tab === "people" || tab === "rank" ? tab : "signals"} initialSource={source === "us" || source === "kr" ? source : "13f"} />;
}
