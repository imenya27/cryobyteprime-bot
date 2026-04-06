import { Shell } from "@/components/dashboard/shell";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { MetricCard } from "@/components/dashboard/metric-card";
import { DataTable } from "@/components/dashboard/data-table";
import { ChartCard } from "@/components/dashboard/chart-card";
import { StatusPill } from "@/components/dashboard/status-pill";
import { Activity as ActivityIcon, BarChart3, Radio, Server } from "lucide-react";

export default function Activity() {
  const { isLoading, activity } = useDashboardData();

  if (isLoading) {
    return <Shell title="Activity" eyebrow="System"><div className="p-8">Loading...</div></Shell>;
  }

  const activityData = activity.recent;

  const columns = [
    { header: "Time", cell: (row: any) => new Date(row.time).toLocaleTimeString() },
    { header: "Type", cell: (row: any) => (
      <StatusPill status={row.status as any}>{row.type}</StatusPill>
    )},
    { header: "Message", accessorKey: "message" as const },
  ];

  return (
    <Shell title="Activity" eyebrow="System">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
        <MetricCard title="Events (48h)" value={activity.metrics.total.toLocaleString()} icon={<ActivityIcon className="w-4 h-4" />} />
        <MetricCard title="Signals" value={activity.metrics.signals.toLocaleString()} icon={<Radio className="w-4 h-4" />} />
        <MetricCard title="Trades" value={activity.metrics.trades.toLocaleString()} icon={<BarChart3 className="w-4 h-4" />} />
        <MetricCard title="System Events" value={activity.metrics.system.toLocaleString()} icon={<Server className="w-4 h-4" />} />
      </div>

      <div className="grid lg:grid-cols-3 gap-6 mb-6">
        <div className="lg:col-span-2">
          <ChartCard title="Activity Volume (48h)">
            <div className="absolute inset-0 flex items-center justify-center text-muted-foreground text-sm border border-dashed border-border/50 rounded-lg m-2">
              Chart Placeholder
            </div>
          </ChartCard>
        </div>
        <div className="bg-card border border-border/50 rounded-xl p-5">
          <h3 className="font-semibold mb-4 tracking-tight">Event Distribution</h3>
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <span className="text-sm text-muted-foreground">Signals</span>
              <span className="text-sm font-mono">65%</span>
            </div>
            <div className="w-full bg-muted/30 h-2 rounded-full overflow-hidden">
              <div className="bg-primary h-full w-[65%]" />
            </div>
            
            <div className="flex items-center justify-between mt-4">
              <span className="text-sm text-muted-foreground">Trades</span>
              <span className="text-sm font-mono">15%</span>
            </div>
            <div className="w-full bg-muted/30 h-2 rounded-full overflow-hidden">
              <div className="bg-[#00e5a0] h-full w-[15%]" />
            </div>
            
            <div className="flex items-center justify-between mt-4">
              <span className="text-sm text-muted-foreground">System</span>
              <span className="text-sm font-mono">20%</span>
            </div>
            <div className="w-full bg-muted/30 h-2 rounded-full overflow-hidden">
              <div className="bg-[#38bdf8] h-full w-[20%]" />
            </div>
          </div>
        </div>
      </div>

      <div>
        <h3 className="font-semibold mb-4">Recent Events</h3>
        <DataTable data={activityData} columns={columns} />
      </div>
    </Shell>
  );
}
