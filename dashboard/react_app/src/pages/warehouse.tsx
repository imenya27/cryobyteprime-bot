import { Shell } from "@/components/dashboard/shell";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { MetricCard } from "@/components/dashboard/metric-card";
import { DataTable } from "@/components/dashboard/data-table";
import { FreshnessDot } from "@/components/dashboard/freshness-dot";
import { StatusPill } from "@/components/dashboard/status-pill";
import { Database, History } from "lucide-react";

export default function Warehouse() {
  const { warehouse, isLoading } = useDashboardData();

  if (isLoading) {
    return <Shell title="Warehouse" eyebrow="Data"><div className="p-8">Loading...</div></Shell>;
  }

  const frameColumns = [
    { header: "Timeframe", accessorKey: "timeframe" as const, className: "font-bold" },
    { header: "Count", cell: (row: any) => row.count.toLocaleString() },
    { header: "Status", cell: (row: any) => (
      <StatusPill status={row.status === 'ok' ? 'ok' : 'warn'}>{row.status}</StatusPill>
    )},
    { header: "Lag (candles)", cell: (row: any) => (
      <span className={row.lag > 0 ? 'text-[#ff4060]' : 'text-[#00e5a0]'}>{row.lag}</span>
    )}
  ];

  return (
    <Shell title="Warehouse" eyebrow="Data">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-6">
        <MetricCard
          title="Health Score"
          value={`${warehouse.health}%`}
          progress={warehouse.health}
          icon={<Database className="w-4 h-4" />}
        />
        <MetricCard
          title="Total Candles"
          value={warehouse.totalCandles.toLocaleString()}
          icon={<History className="w-4 h-4" />}
        />
        <div className="bg-card border border-border/50 rounded-xl p-4 flex flex-col justify-center">
          <span className="text-sm text-muted-foreground mb-1">Oldest Candle</span>
          <div className="font-mono text-lg">{new Date(warehouse.oldestCandle).toLocaleDateString()}</div>
          <div className="mt-2">
            <FreshnessDot lastUpdate={warehouse.oldestCandle} showText />
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div>
          <h3 className="font-semibold mb-4">Frame Distribution</h3>
          <DataTable data={warehouse.frames} columns={frameColumns} />
        </div>
        
        <div className="space-y-6">
          <div className="bg-card border border-border/50 rounded-xl p-5">
            <h3 className="font-semibold mb-4 tracking-tight">Manual Controls</h3>
            <div className="space-y-3">
              <p className="text-sm text-muted-foreground">Admin controls for forcing data warehouse syncs.</p>
              <button className="w-full py-2 bg-secondary text-secondary-foreground hover:bg-secondary/80 transition-colors rounded text-sm font-medium border border-border/50">
                Trigger Full Resync
              </button>
              <button className="w-full py-2 bg-secondary text-secondary-foreground hover:bg-secondary/80 transition-colors rounded text-sm font-medium border border-border/50">
                Clear Cache
              </button>
            </div>
          </div>
        </div>
      </div>
    </Shell>
  );
}
