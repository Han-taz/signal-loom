"use client";

import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { useMemo } from "react";

import { useTradingStatus, Workspace } from "@/components/Workspace";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui";
import { useI18n } from "@/design-system/i18n";
import { useSignalLoomTheme } from "@/design-system/theme-provider";
import { SignalLoomApiClient } from "@/lib/api";

const TOKEN_SWATCHES = [
  { name: "canvas", className: "bg-canvas border-border" },
  { name: "surface", className: "bg-surface border-border" },
  {
    name: "surface-elevated",
    className: "bg-surface-elevated border-border-strong",
  },
  { name: "accent", className: "bg-accent border-border" },
  { name: "profit (KR/Global)", className: "bg-profit border-profit-border" },
  { name: "loss (KR/Global)", className: "bg-loss border-loss-border" },
  { name: "paper", className: "bg-paper border-paper-border" },
  { name: "live", className: "bg-live border-live-border" },
  { name: "danger", className: "bg-danger border-danger-border" },
  { name: "success", className: "bg-success border-success-border" },
];

export default function DesignSystemPage() {
  const { messages } = useI18n();
  const ds = messages.designSystem;

  const client = useMemo(() => new SignalLoomApiClient(), []);
  const safety = useTradingStatus(client);
  const { theme, marketPalette, toggleTheme, toggleMarketPalette, setMarketPalette } = useSignalLoomTheme();
  const { controls, workspace } = messages;

  return (
    <Workspace page="/design-system" safety={safety}>
      <VStack gap={2}>
        <Heading level={1}>{ds.title}</Heading>
        <Text color="secondary">{ds.subtitle}</Text>
      </VStack>
      <HStack wrap="wrap" justify="between" gap={3} align="center">
        <Heading level={2}>{workspace.colors}</Heading>
        <SegmentedControl value={marketPalette} label={controls.paletteToggleAria}
          onChange={(value) => setMarketPalette(value === "kr" ? "kr" : "global")}>
          <SegmentedControlItem value="kr" label={controls.paletteKr} />
          <SegmentedControlItem value="global" label={controls.paletteGlobal} />
        </SegmentedControl>
      </HStack>
      <Grid columns={{ minWidth: 260, max: 2 }} gap={4}>
        <Card padding={5}>
          <VStack gap={3}>
            <Text weight="medium">{workspace.profit} · KRW</Text>
            <span className="sl-tabular text-3xl font-semibold text-profit">▲ +240,000 KRW</span>
            <Text type="code" color="secondary">--sl-profit</Text>
          </VStack>
        </Card>
        <Card padding={5}>
          <VStack gap={3}>
            <Text weight="medium">{workspace.loss} · USD</Text>
            <span className="sl-tabular text-3xl font-semibold text-loss">▼ −$18.20</span>
            <Text type="code" color="secondary">--sl-loss</Text>
          </VStack>
        </Card>
      </Grid>
      <VStack gap={3}>
        <Heading level={2}>{ds.tokensTitle}</Heading>
        <Text color="secondary">{ds.tokensDesc}</Text>
        <Grid columns={{ minWidth: 130, max: 5 }} gap={3}>
          {TOKEN_SWATCHES.map(({ name, className }) => (
            <VStack gap={2} key={name}>
              <div className={`h-14 rounded-lg border ${className}`} />
              <Text type="code" color="secondary">{name}</Text>
            </VStack>
          ))}
        </Grid>
      </VStack>
      <VStack gap={3}>
        <Heading level={2}>{ds.buttonsBadgesTitle}</Heading>
        <HStack wrap="wrap" gap={2} align="center">
          <Button label={theme === "dark" ? controls.themeLight : controls.themeDark} variant="primary" onClick={toggleTheme} />
          <Button label={marketPalette === "kr" ? controls.paletteGlobal : controls.paletteKr} onClick={toggleMarketPalette} />
          <Badge label={ds.approved} variant="success" />
          <Badge label={ds.rejected} variant="error" />
          <Badge label={ds.neutral} />
        </HStack>
      </VStack>
      <VStack gap={3}>
        <Heading level={2}>{ds.tableTitle}</Heading>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{messages.positions.symbol}</TableHead>
              <TableHead className="text-right">
                {messages.positions.last}
              </TableHead>
              <TableHead className="pr-0 text-right">
                {messages.positions.unrealizedPnl}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow>
              <TableCell className="font-mono font-semibold">
                KRX:005930
              </TableCell>
              <TableCell className="sl-tabular text-right font-mono">
                72,400 KRW
              </TableCell>
              <TableCell className="sl-tabular pr-0 text-right font-mono font-semibold text-profit">
                +240,000 KRW
              </TableCell>
            </TableRow>
            <TableRow>
              <TableCell className="font-mono font-semibold">
                NASDAQ:AAPL
              </TableCell>
              <TableCell className="sl-tabular text-right font-mono">
                $204.50
              </TableCell>
              <TableCell className="sl-tabular pr-0 text-right font-mono font-semibold text-loss">
                -$18.20
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </VStack>
    </Workspace>
  );
}
