import { SETTINGS_TABS } from "@/components/settings/settings-tabs";
import { SettingsScreen } from "@/components/settings/SettingsScreen";

export default async function SettingsPage({ searchParams }: { searchParams: Promise<{ tab?: string }> }) {
  const { tab } = await searchParams;
  return <SettingsScreen initialTab={SETTINGS_TABS.find((id) => id === tab) ?? "limits"} />;
}
