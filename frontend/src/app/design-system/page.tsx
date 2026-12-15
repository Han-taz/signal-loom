"use client";

import Link from "next/link";

import {
  Alert,
  Badge,
  Button,
  Card,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  ThemeControls,
} from "@/components/ui";
import { useI18n } from "@/design-system/i18n";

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

  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-foreground">
            {ds.title}
          </h1>
          <p className="mt-1 text-xs text-muted-foreground">{ds.subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" asChild>
            <Link href="/">{ds.backToDashboard}</Link>
          </Button>
          <ThemeControls />
        </div>
      </header>

      <Card>
        <CardHeader>
          <CardTitle>{ds.tokensTitle}</CardTitle>
          <CardDescription>{ds.tokensDesc}</CardDescription>
        </CardHeader>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {TOKEN_SWATCHES.map((swatch) => (
            <div
              key={swatch.name}
              className="rounded-md border border-border bg-canvas p-2.5"
            >
              <div
                className={`h-8 w-full rounded-sm border ${swatch.className}`}
              />
              <p className="mt-2 font-mono text-xs text-foreground">
                {swatch.name}
              </p>
            </div>
          ))}
        </div>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{ds.buttonsBadgesTitle}</CardTitle>
        </CardHeader>
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="primary">Primary</Button>
            <Button variant="secondary">Secondary</Button>
            <Button variant="danger">Danger</Button>
            <Button variant="success">Success</Button>
            <Button variant="outline">Outline</Button>
            <Button variant="ghost">Ghost</Button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="paper">{messages.tradingMode.paper}</Badge>
            <Badge tone="live">{messages.tradingMode.live}</Badge>
            <Badge tone="backtest">{messages.tradingMode.backtest}</Badge>
            <Badge tone="profit">+4.25%</Badge>
            <Badge tone="loss">-1.80%</Badge>
            <Badge tone="success">{ds.approved}</Badge>
            <Badge tone="danger">{ds.rejected}</Badge>
            <Badge tone="neutral">{ds.neutral}</Badge>
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{ds.alertsFormsTitle}</CardTitle>
        </CardHeader>
        <div className="space-y-3">
          <Alert tone="info">{ds.alertInfo}</Alert>
          <Alert tone="success">{ds.alertSuccess}</Alert>
          <Alert tone="warning">{ds.alertWarning}</Alert>
          <Alert tone="error">{ds.alertError}</Alert>
          <div className="grid grid-cols-1 gap-3 pt-2 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="ds-input">{ds.tickerInput}</Label>
              <Input
                id="ds-input"
                defaultValue="005930"
                className="sl-tabular font-mono"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="ds-select">{ds.exchangeSelect}</Label>
              <Select id="ds-select" defaultValue="KRX">
                <option value="KRX">KRX</option>
                <option value="NASDAQ">NASDAQ</option>
              </Select>
            </div>
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{ds.tableTitle}</CardTitle>
        </CardHeader>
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
      </Card>
    </div>
  );
}
