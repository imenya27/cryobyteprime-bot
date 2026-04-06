import { Shell } from "@/components/dashboard/shell";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { MetricCard } from "@/components/dashboard/metric-card";
import { DataTable } from "@/components/dashboard/data-table";
import { StatusPill } from "@/components/dashboard/status-pill";

export default function Trades() {
  const { trades, isLoading } = useDashboardData();

  if (isLoading) {
    return <Shell title="Trades" eyebrow="Execution"><div className="p-8">Loading...</div></Shell>;
  }

  const tradeColumns = [
    { header: "ID", accessorKey: "id" as const },
    { header: "Time", cell: (row: any) => new Date(row.time).toLocaleTimeString() },
    { header: "Model", accessorKey: "model" as const, className: "text-primary" },
    { header: "Dir", cell: (row: any) => (
      <span className={row.direction === 'LONG' ? 'text-[#00e5a0]' : 'text-[#ff4060]'}>
        {row.direction}
      </span>
    )},
    { header: "Entry", cell: (row: any) => row.entry.toFixed(2) },
    { header: "Exit", cell: (row: any) => row.exit.toFixed(2) },
    { header: "PnL", cell: (row: any) => (
      <span className={row.pnl >= 0 ? 'text-[#00e5a0]' : 'text-[#ff4060]'}>
        {row.pnl >= 0 ? '+' : ''}{row.pnl.toFixed(2)}
      </span>
    )},
    { header: "Result", cell: (row: any) => (
      <StatusPill status={row.status === 'win' ? 'ok' : 'danger'}>
        {row.status.toUpperCase()}
      </StatusPill>
    )}
  ];

  return (
    <Shell title="Trades" eyebrow="Execution">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
        <MetricCard
          title="Total PnL"
          value={`$${trades.totalPnL.toFixed(2)}`}
          valueClassName={trades.totalPnL >= 0 ? "text-[#00e5a0]" : "text-[#ff4060]"}
        />
        <MetricCard
          title="Win Rate"
          value={`${trades.winRate}%`}
          progress={trades.winRate}
        />
        <MetricCard
          title="Wins"
          value={trades.wins}
          valueClassName="text-[#00e5a0]"
        />
        <MetricCard
          title="Losses"
          value={trades.losses}
          valueClassName="text-[#ff4060]"
        />
      </div>

      <div>
        <h3 className="font-semibold mb-4">Recent Closed Trades</h3>
        <DataTable data={trades.recentClosed} columns={tradeColumns} />
      </div>
    </Shell>
  );
}
