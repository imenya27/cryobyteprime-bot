import { Shell } from "@/components/dashboard/shell";
import { useDashboardData } from "@/lib/use-dashboard-data";
import { AdminActions } from "@/components/dashboard/admin-actions";
import { ChartCard } from "@/components/dashboard/chart-card";
import { StatusPill } from "@/components/dashboard/status-pill";
import { RefreshCw, Play } from "lucide-react";
import { Bar, BarChart, ResponsiveContainer, XAxis, YAxis, Tooltip } from "recharts";
import { apiPost } from "@/lib/api";
import { toast } from "sonner";

export default function Startup() {
  const { startup, isLoading } = useDashboardData();

  if (isLoading) {
    return <Shell title="Startup & Gaps" eyebrow="System"><div className="p-8">Loading...</div></Shell>;
  }

  const gapChartData = startup.gapBreakdown.length
    ? startup.gapBreakdown
    : [
        { name: "H4", gaps: 0 },
        { name: "H1", gaps: 0 },
        { name: "M15", gaps: 0 },
        { name: "M5", gaps: 0 },
        { name: "M1", gaps: 0 },
      ];

  return (
    <Shell title="Startup & Gaps" eyebrow="System">
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-6">
        <div className="md:col-span-2">
          <ChartCard title="Gap Audit (Missing Candles)">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={gapChartData} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                <XAxis dataKey="name" stroke="hsl(var(--muted-foreground))" fontSize={12} tickLine={false} axisLine={false} />
                <YAxis stroke="hsl(var(--muted-foreground))" fontSize={12} tickLine={false} axisLine={false} allowDecimals={false} />
                <Tooltip 
                  contentStyle={{ backgroundColor: 'hsl(var(--card))', borderColor: 'hsl(var(--border))', borderRadius: '8px' }}
                  itemStyle={{ color: 'hsl(var(--foreground))' }}
                  cursor={{ fill: 'hsl(var(--muted)/0.2)' }}
                />
                <Bar dataKey="gaps" fill="hsl(var(--destructive))" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>
        </div>
        
        <div className="space-y-6">
          <div className="bg-card border border-border/50 rounded-xl p-5">
            <h3 className="font-semibold mb-4 tracking-tight">Status</h3>
            <div className="space-y-4">
              <div className="flex justify-between items-center">
                <span className="text-sm text-muted-foreground">State</span>
                <StatusPill status={startup.status === 'ready' ? 'ok' : 'warn'}>
                  {startup.status.toUpperCase()}
                </StatusPill>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-sm text-muted-foreground">Missing Gaps</span>
                <span className="text-sm font-mono text-[#ff4060]">{startup.gapCount}</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-sm text-muted-foreground">Frames Ready</span>
                <span className="text-sm font-mono text-primary">{startup.framesReady} / {startup.totalFrames}</span>
              </div>
            </div>
          </div>
          
          <AdminActions
            title="Heal Gaps"
            description="Force fetch missing candles"
            primaryAction={{
              label: "Run Heal",
              onClick: async () => {
                try {
                  const result = await apiPost<any>("/api/admin/fix_gaps", {});
                  toast.success(`Heal started. Gaps: ${result?.gaps_found ?? 0}.`);
                } catch (err) {
                  toast.error("Failed to start gap heal.");
                }
              },
              icon: <RefreshCw className="w-3 h-3" />
            }}
          />
          
          <AdminActions
            title="Replay Event"
            description="Re-trigger specific historical event"
            primaryAction={{
              label: "Replay",
              onClick: async () => {
                try {
                  await apiPost<any>("/api/admin/replay", {});
                  toast.success("Replay started.");
                } catch (err) {
                  toast.error("Failed to start replay.");
                }
              },
              variant: "outline",
              icon: <Play className="w-3 h-3" />
            }}
          />
        </div>
      </div>

      <div>
        <h3 className="font-semibold mb-4">Startup Event Log</h3>
        <div className="bg-card border border-border/50 rounded-xl overflow-hidden">
          {startup.startupEvents.map((ev, i) => (
            <div key={ev.id} className="flex items-center gap-4 p-4 border-b border-border/50 last:border-0 hover:bg-muted/10">
              <StatusPill status={ev.type === 'ok' ? 'ok' : ev.type === 'warn' ? 'warn' : ev.type === 'info' ? 'info' : 'danger'}>
                {ev.type}
              </StatusPill>
              <div className="flex-1 text-sm font-mono">{ev.message}</div>
              <div className="text-xs text-muted-foreground">{new Date(ev.time).toLocaleTimeString()}</div>
            </div>
          ))}
        </div>
      </div>
    </Shell>
  );
}
