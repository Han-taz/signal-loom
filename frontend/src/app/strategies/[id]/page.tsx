import { StrategyDetailScreen } from "@/components/strategy/StrategyDetailScreen";

interface StrategyPageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ tab?: string }>;
}

export default async function StrategyPage({ params, searchParams }: StrategyPageProps) {
  const { id } = await params;
  const { tab } = await searchParams;
  const workflowId = decodeURIComponent(id);
  return <StrategyDetailScreen key={workflowId} workflowId={workflowId} initialTab={tab} />;
}
