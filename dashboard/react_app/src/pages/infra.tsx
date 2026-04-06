import { Shell } from "@/components/dashboard/shell";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { MetricCard } from "@/components/dashboard/metric-card";
import { DataTable } from "@/components/dashboard/data-table";
import { AdminActions } from "@/components/dashboard/admin-actions";
import { Database, ShieldCheck, Server } from "lucide-react";
import { apiPost } from "@/lib/api";
import { toast } from "sonner";

export default function Infra() {
  const { infra, isLoading } = useDashboardData();

  if (isLoading) {
    return <Shell title="Infrastructure" eyebrow="System"><div className="p-8">Loading...</div></Shell>;
  }

  const offsetColumns = [
    { header: "Topic", accessorKey: "topic" as const, className: "font-bold" },
    { header: "Current Offset", cell: (row: any) => row.offset.toLocaleString() },
    { header: "Consumer Lag", cell: (row: any) => (
      <span className={row.lag > 0 ? 'text-[#ff4060]' : 'text-[#00e5a0]'}>{row.lag}</span>
    )}
  ];

  return (
    <Shell title="Infrastructure" eyebrow="System">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-6">
        <MetricCard
          title="Redis Cache"
          value={infra.redisStatus === "ok" ? "OK" : "DOWN"}
          valueClassName={infra.redisStatus === "ok" ? "text-[#00e5a0]" : "text-[#ff4060]"}
          icon={<Database className="w-4 h-4" />}
        />
        <MetricCard
          title="PostgreSQL"
          value={infra.postgresStatus === "ok" ? "OK" : "DOWN"}
          valueClassName={infra.postgresStatus === "ok" ? "text-[#00e5a0]" : "text-[#ff4060]"}
          icon={<Server className="w-4 h-4" />}
        />
        <MetricCard
          title="Integrity Audit"
          value={infra.auditPassed ? "PASSED" : "FAILED"}
          valueClassName={infra.auditPassed ? "text-[#00e5a0]" : "text-[#ff4060]"}
          subtitle={infra.lastAudit ? `Last run: ${new Date(infra.lastAudit).toLocaleTimeString()}` : "No audit yet"}
          icon={<ShieldCheck className="w-4 h-4" />}
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div>
          <h3 className="font-semibold mb-4">Consumer Offsets</h3>
          <DataTable data={infra.consumerOffsets} columns={offsetColumns} />
        </div>
        
        <div className="space-y-6">
          <div className="bg-card border border-border/50 rounded-xl p-5">
            <h3 className="font-semibold mb-4 tracking-tight">System Controls</h3>
            <div className="space-y-4">
              <AdminActions
                title="Run Integrity Audit"
                description="Verify database consistency and cache state"
                primaryAction={{
                  label: "Run Audit",
                  onClick: async () => {
                    try {
                      await apiPost<any>("/api/admin/audit_integrity", {});
                      toast.success("Integrity audit started.");
                    } catch (err) {
                      toast.error("Failed to start integrity audit.");
                    }
                  },
                  icon: <ShieldCheck className="w-3 h-3" />
                }}
              />
              <AdminActions
                title="Restart Workers"
                description="Gracefully restart all background workers"
                primaryAction={{
                  label: "Restart",
                  variant: "destructive",
                  onClick: () => toast.warning("Restart is not wired yet."),
                }}
              />
            </div>
          </div>
        </div>
      </div>
    </Shell>
  );
}
