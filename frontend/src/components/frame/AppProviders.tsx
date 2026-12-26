"use client";

import type { ReactNode } from "react";

import { TradingProvider } from "@/components/frame/trading";
import { WorkbenchProvider } from "@/components/frame/workbench";
import type { SignalLoomApiClient } from "@/lib/api";

interface AppProvidersProps {
  children: ReactNode;
  apiClient?: SignalLoomApiClient;
  pollIntervalMs?: number;
}

export function AppProviders({ children, apiClient, pollIntervalMs }: AppProvidersProps) {
  return (
    <TradingProvider apiClient={apiClient} pollIntervalMs={pollIntervalMs}>
      <WorkbenchProvider>{children}</WorkbenchProvider>
    </TradingProvider>
  );
}
