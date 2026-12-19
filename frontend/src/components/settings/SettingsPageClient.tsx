"use client";

import { useMemo } from "react";

import { AIProvidersPanel } from "@/components/settings/AIProvidersPanel";
import { Workspace, useTradingStatus } from "@/components/Workspace";
import { SignalLoomApiClient } from "@/lib/api";

export function SettingsPageClient({ apiClient }: { apiClient?: SignalLoomApiClient }) {
  const client = useMemo(() => apiClient ?? new SignalLoomApiClient(), [apiClient]);
  const safety = useTradingStatus(client);

  return (
    <Workspace page="/settings" safety={safety}>
      <div className="mx-auto w-full max-w-4xl">
        <AIProvidersPanel client={client} />
      </div>
    </Workspace>
  );
}
