import { Shell } from "@/components/dashboard/shell";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { MetricCard } from "@/components/dashboard/metric-card";
import { DataTable } from "@/components/dashboard/data-table";

export default function Signals() {
  const { signals, isLoading } = useDashboardData();

  if (isLoading) {
    return <Shell title="Signals" eyebrow="Pipeline"><div className="p-8">Loading...</div></Shell>;
  }

  const modelColumns = [
    { header: "Model", accessorKey: "model" as const, className: "text-primary" },
    { header: "Total Signals", accessorKey: "signals" as const },
    { header: "Confirmed", accessorKey: "confirmed" as const },
    { header: "Win Rate", cell: (row: any) => (
      <span className={row.winRate >= 50 ? 'text-[#00e5a0]' : 'text-[#ff4060]'}>
        {row.winRate.toFixed(1)}%
      </span>
    )}
  ];

  return (
    <Shell title="Signals" eyebrow="Pipeline">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
        <MetricCard
          title="Total Signals"
          value={signals.total}
        />
        <MetricCard
          title="Confirmed"
          value={signals.confirmed}
          valueClassName="text-[#00e5a0]"
        />
        <MetricCard
          title="Rejected"
          value={signals.rejected}
          valueClassName="text-[#ff4060]"
        />
        <MetricCard
          title="Confirmation Rate"
          value={`${signals.rate}%`}
          progress={signals.rate}
        />
      </div>

      <div>
        <h3 className="font-semibold mb-4">Model Performance</h3>
        <DataTable data={signals.modelPerformance} columns={modelColumns} />
      </div>
    </Shell>
  );
}
