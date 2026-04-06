import { Shell } from "@/components/dashboard/shell";
import { MetricCard } from "@/components/dashboard/metric-card";
import { DataTable } from "@/components/dashboard/data-table";
import { StatusPill } from "@/components/dashboard/status-pill";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { useSession } from "@/lib/use-session";
import { Activity, Box, Wallet, TrendingUp, Zap } from "lucide-react";
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartCard } from "@/components/dashboard/chart-card";

export default function Overview() {
  const { overview, isLoading } = useDashboardData();
  const { session } = useSession();

  if (isLoading) {
    return (
      <Shell title="Mission Control" eyebrow="Overview">
        <div className="flex items-center justify-center h-64">
          <div className="animate-spin w-8 h-8 border-4 border-primary border-t-transparent rounded-full" />
        </div>
      </Shell>
    );
  }

  const envSource = String(overview.accountEnv || session?.env || "live").toLowerCase();
  const envLabel = envSource.includes("demo")
    ? "Demo"
    : envSource.includes("live") || envSource.includes("real")
      ? "Live"
      : envSource.toUpperCase();
  const currency = String(overview.accountCurrency || "USD").toUpperCase();
  const currencyPrefix = currency === "USD" ? "$" : `${currency} `;
  const formatMoney = (value: number) =>
    `${value < 0 ? "-" : ""}${currencyPrefix}${Math.abs(value).toFixed(2)}`;
  const accountBalance = Number.isFinite(overview.balance) ? overview.balance : 0;
  const accountPnl = overview.initialBalance > 0 ? accountBalance - overview.initialBalance : overview.pnl;
  const balanceSubtitle = overview.accountLogin ? `Login ${overview.accountLogin}` : currency;

  const signalsColumns = [
    { header: "ID", accessorKey: "id" as const, className: "text-primary" },
    { header: "Time", cell: (row: any) => new Date(row.time).toLocaleTimeString() },
    { header: "Model", accessorKey: "model" as const },
    { header: "Dir", cell: (row: any) => (
      <span className={row.direction === 'LONG' ? 'text-[#00e5a0]' : 'text-[#ff4060]'}>
        {row.direction}
      </span>
    )},
    { header: "Price", cell: (row: any) => row.price.toFixed(2) },
    { header: "Status", cell: (row: any) => (
      <StatusPill status={row.status === 'confirmed' ? 'ok' : row.status === 'rejected' ? 'danger' : 'info'}>
        {row.status}
      </StatusPill>
    )}
  ];

  const positionsColumns = [
    { header: "ID", accessorKey: "id" as const },
    { header: "Model", accessorKey: "model" as const },
    { header: "Dir", cell: (row: any) => (
      <span className={row.direction === 'LONG' ? 'text-[#00e5a0]' : 'text-[#ff4060]'}>
        {row.direction}
      </span>
    )},
    { header: "Entry", cell: (row: any) => row.entry.toFixed(2) },
    { header: "Current", cell: (row: any) => row.current.toFixed(2) },
    { header: "PnL", cell: (row: any) => (
      <span className={row.pnl >= 0 ? 'text-[#00e5a0]' : 'text-[#ff4060]'}>
        {row.pnl >= 0 ? '+' : ''}{row.pnl.toFixed(2)}
      </span>
    )},
    { header: "Dur", accessorKey: "duration" as const }
  ];

  return (
    <Shell title="Mission Control" eyebrow="Overview">
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-4 mb-6">
        <MetricCard
          title={`My ${envLabel} Account Balance`}
          value={formatMoney(accountBalance)}
          subtitle={balanceSubtitle}
          icon={<Wallet className="w-4 h-4" />}
        />
        <MetricCard
          title={`My ${envLabel} Account PnL`}
          value={formatMoney(accountPnl)}
          trend={accountPnl >= 0 ? "up" : "down"}
          icon={<TrendingUp className="w-4 h-4" />}
          valueClassName={accountPnl >= 0 ? 'text-[#00e5a0]' : 'text-[#ff4060]'}
          sparklineData={overview.sparklineData}
        />
        <MetricCard
          title="Win Rate"
          value={`${overview.winRate}%`}
          progress={overview.winRate}
          icon={<Activity className="w-4 h-4" />}
        />
        <MetricCard
          title="Open Trades"
          value={overview.openTrades}
          icon={<Box className="w-4 h-4" />}
        />
        <MetricCard
          title="Signals Today"
          value={overview.signalsToday}
          subtitle={`Active Models: ${overview.activeModels}`}
          icon={<Zap className="w-4 h-4" />}
        />
      </div>

      <div className="grid lg:grid-cols-3 gap-6 mb-6">
        <div className="lg:col-span-2">
          <ChartCard title="PnL History (24h)">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={overview.pnlHistory} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                <defs>
                  <linearGradient id="pnlGradient" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="hsl(var(--primary))" stopOpacity={0.3} />
                    <stop offset="95%" stopColor="hsl(var(--primary))" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <XAxis dataKey="time" stroke="hsl(var(--muted-foreground))" fontSize={12} tickLine={false} axisLine={false} />
                <YAxis stroke="hsl(var(--muted-foreground))" fontSize={12} tickLine={false} axisLine={false} tickFormatter={val => `$${val}`} />
                <Tooltip 
                  contentStyle={{ backgroundColor: 'hsl(var(--card))', borderColor: 'hsl(var(--border))', borderRadius: '8px' }}
                  itemStyle={{ color: 'hsl(var(--foreground))' }}
                />
                <Area type="monotone" dataKey="value" stroke="hsl(var(--primary))" fillOpacity={1} fill="url(#pnlGradient)" />
              </AreaChart>
            </ResponsiveContainer>
          </ChartCard>
        </div>
        <div className="bg-card border border-border/50 rounded-xl p-5">
          <h3 className="font-semibold mb-4 tracking-tight">System Posture</h3>
          <div className="space-y-4">
            <div className="flex justify-between items-center">
              <span className="text-sm text-muted-foreground">Overall Status</span>
              <StatusPill status={overview.systemStatus === 'ok' ? 'ok' : 'danger'}>
                {overview.systemStatus.toUpperCase()}
              </StatusPill>
            </div>
            <div className="flex justify-between items-center">
              <span className="text-sm text-muted-foreground">Warehouse Health</span>
              <span className="text-sm font-mono text-[#00e5a0]">{overview.warehouseHealth}%</span>
            </div>
            <div className="flex justify-between items-center">
              <span className="text-sm text-muted-foreground">Last Signal</span>
              <span className="text-xs font-mono bg-muted/50 px-2 py-1 rounded">{overview.lastSignal}</span>
            </div>
            <div className="pt-4 border-t border-border/50">
              <button
                onClick={() => { window.location.href = "/activity"; }}
                className="w-full py-2 bg-primary/10 text-primary hover:bg-primary/20 transition-colors rounded text-sm font-medium border border-primary/20"
              >
                View Full Logs
              </button>
            </div>
          </div>
        </div>
      </div>

      <div className="grid lg:grid-cols-2 gap-6">
        <div>
          <h3 className="font-semibold mb-4">Recent Signals</h3>
          <DataTable data={overview.recentSignals} columns={signalsColumns} />
        </div>
        <div>
          <h3 className="font-semibold mb-4">Open Positions</h3>
          <DataTable data={overview.openPositions} columns={positionsColumns} />
        </div>
      </div>
    </Shell>
  );
}
