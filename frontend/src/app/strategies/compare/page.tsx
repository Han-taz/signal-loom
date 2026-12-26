import { CompareScreen } from "@/components/compare/CompareScreen";

export default async function Page({ searchParams }: { searchParams: Promise<{ ids?: string | string[] }> }) {
  const { ids } = await searchParams;
  return <CompareScreen initialIds={(Array.isArray(ids) ? ids.join(",") : ids ?? "").split(",").filter(Boolean)} />;
}
