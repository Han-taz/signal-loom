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

const TOKEN_SWATCHES = [
  { name: "canvas", className: "bg-canvas border-border" },
  { name: "surface", className: "bg-surface border-border" },
  { name: "surface-elevated", className: "bg-surface-elevated border-border-strong" },
  { name: "accent", className: "bg-accent border-border" },
  { name: "profit (KR/Global)", className: "bg-profit border-profit-border" },
  { name: "loss (KR/Global)", className: "bg-loss border-loss-border" },
  { name: "paper", className: "bg-paper border-paper-border" },
  { name: "live", className: "bg-live border-live-border" },
  { name: "danger", className: "bg-danger border-danger-border" },
  { name: "success", className: "bg-success border-success-border" },
];

export default function DesignSystemPage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6 px-4 py-6 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border pb-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-foreground">
            SignalLoom Design System
          </h1>
          <p className="mt-1 text-xs text-muted-foreground">
            shadcn/ui + Radix UI primitives powered by CSS semantic tokens (Dark/Light &amp; KR/Global market palettes)
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" asChild>
            <Link href="/">Back to Dashboard</Link>
          </Button>
          <ThemeControls />
        </div>
      </header>

      <Card>
        <CardHeader>
          <CardTitle>Semantic Color Tokens</CardTitle>
          <CardDescription>
            Toggle Dark/Light and KR/Global controls above to verify token transitions without JS style math (F.1, F.3).
          </CardDescription>
        </CardHeader>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {TOKEN_SWATCHES.map((swatch) => (
            <div
              key={swatch.name}
              className="rounded-md border border-border bg-canvas p-2.5"
            >
              <div className={`h-8 w-full rounded-sm border ${swatch.className}`} />
              <p className="mt-2 font-mono text-xs text-foreground">{swatch.name}</p>
            </div>
          ))}
        </div>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Buttons &amp; Badges</CardTitle>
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
            <Badge tone="paper">Paper Mode</Badge>
            <Badge tone="live">Live Trading</Badge>
            <Badge tone="backtest">Backtest</Badge>
            <Badge tone="profit">+4.25%</Badge>
            <Badge tone="loss">-1.80%</Badge>
            <Badge tone="success">Approved</Badge>
            <Badge tone="danger">Rejected</Badge>
            <Badge tone="neutral">Neutral</Badge>
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Alerts &amp; Form Controls</CardTitle>
        </CardHeader>
        <div className="space-y-3">
          <Alert tone="info">Info: KIS Paper adapter rate limit is 1.8 TPS.</Alert>
          <Alert tone="success">Success: OrderIntent passed RiskManager.</Alert>
          <Alert tone="warning">Warning: Market data feed reconnecting.</Alert>
          <Alert tone="error">Error: Global Kill Switch is active.</Alert>
          <div className="grid grid-cols-1 gap-3 pt-2 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="ds-input">Ticker Input</Label>
              <Input id="ds-input" defaultValue="005930" className="sl-tabular font-mono" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="ds-select">Exchange Select</Label>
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
          <CardTitle>Tabular Financial Table</CardTitle>
        </CardHeader>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Symbol</TableHead>
              <TableHead className="text-right">Last</TableHead>
              <TableHead className="pr-0 text-right">Unrealized PnL</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow>
              <TableCell className="font-mono font-semibold">KRX:005930</TableCell>
              <TableCell className="sl-tabular text-right font-mono">72,400 KRW</TableCell>
              <TableCell className="sl-tabular pr-0 text-right font-mono font-semibold text-profit">
                +240,000 KRW
              </TableCell>
            </TableRow>
            <TableRow>
              <TableCell className="font-mono font-semibold">NASDAQ:AAPL</TableCell>
              <TableCell className="sl-tabular text-right font-mono">$204.50</TableCell>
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
