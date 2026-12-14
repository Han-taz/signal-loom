import type { Metadata } from "next";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "SignalLoom — Trading Operations Dashboard",
  description:
    "Deterministic risk, KIS KR/US execution monitoring, and Kill Switch controls for SignalLoom.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
