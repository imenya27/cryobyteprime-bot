import { Shell } from "@/components/dashboard/shell";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { MetricCard } from "@/components/dashboard/metric-card";
import { DataTable } from "@/components/dashboard/data-table";
import { FreshnessDot } from "@/components/dashboard/freshness-dot";
import { StatusPill } from "@/components/dashboard/status-pill";
import { apiPost } from "@/lib/api";
import { toast } from "sonner";
import { Database, History } from "lucide-react";
import { useState } from "react";

export default function Warehouse() {
  const { warehouse, isLoading } = useDashboardData();
  const [isResyncing, setIsResyncing] = useState(false);
  const [isClearing, setIsClearing] = useState(false);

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

  const handleResync = async () => {
    if (isResyncing) return;
    setIsResyncing(true);
    try {
      const frames = warehouse.frames.length
        ? warehouse.frames.map((frame) => frame.timeframe)
        : ["M1"];
      await Promise.all(
        frames.map((timeframe) => apiPost("/api/admin/refresh_candles", { timeframe }))
      );
      toast.success(`Resync started for ${frames.length} frame${frames.length === 1 ? "" : "s"}.`);
      window.dispatchEvent(new CustomEvent("dashboard:refresh"));
    } catch (err) {
      toast.error("Failed to trigger warehouse resync.");
    } finally {
      setIsResyncing(false);
    }
  };

  const handleClearCache = async () => {
    if (isClearing) return;
    setIsClearing(true);
    try {
      toast.warning("Clear cache is not wired yet.");
    } finally {
      setIsClearing(false);
    }
  };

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
              <button
                onClick={handleResync}
                disabled={isResyncing}
                className="w-full py-2 bg-secondary text-secondary-foreground hover:bg-secondary/80 transition-colors rounded text-sm font-medium border border-border/50 disabled:opacity-60 disabled:cursor-not-allowed"
              >
                {isResyncing ? "Starting Resync..." : "Trigger Full Resync"}
              </button>
              <button
                onClick={handleClearCache}
                disabled={isClearing}
                className="w-full py-2 bg-secondary text-secondary-foreground hover:bg-secondary/80 transition-colors rounded text-sm font-medium border border-border/50 disabled:opacity-60 disabled:cursor-not-allowed"
              >
                Clear Cache
              </button>
            </div>
          </div>
        </div>
      </div>
    </Shell>
  );
}
