import { Menu, Pause, Power, RefreshCw, ServerOff } from "lucide-react";
import { EnvBadge } from "./env-badge";
import { SessionChip } from "./session-chip";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { ButtonGroup } from "@/components/ui/button-group";
import { useState, useEffect, useMemo, useCallback } from "react";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import { apiGet, apiPost } from "@/lib/api";
import { useSession } from "@/lib/use-session";

interface TopbarProps {
  title: string;
  eyebrow?: string;
  onMenuClick: () => void;
}

export function Topbar({ title, eyebrow, onMenuClick }: TopbarProps) {
  const { session, refresh: refreshSession } = useSession();
  const [healthOk, setHealthOk] = useState(false);
  const [killSwitch, setKillSwitch] = useState(false);
  const [pause, setPause] = useState(false);
  const [executionMode, setExecutionMode] = useState("detect_only");
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [countdown, setCountdown] = useState(15);

  const normalizeExecutionMode = useCallback(
    (mode?: string | null) => {
      if (!mode) return "detect_only";
      const cleaned = String(mode).toLowerCase();
      if (cleaned === "execute_live" || cleaned === "execute_demo") {
        return (session?.env || "").toLowerCase() === "demo"
          ? "demo_execution"
          : "live_execution";
      }
      if (cleaned === "demo") return "demo_execution";
      if (cleaned === "live") return "live_execution";
      if (cleaned === "detect") return "detect_only";
      return cleaned;
    },
    [session?.env],
  );

  const triggerRefresh = useCallback(() => {
    window.dispatchEvent(new CustomEvent("dashboard:refresh"));
  }, []);

  useEffect(() => {
    if (!autoRefresh) return;
    
    const timer = setInterval(() => {
      setCountdown((prev) => {
        if (prev <= 1) {
          triggerRefresh();
          return 15;
        }
        return prev - 1;
      });
    }, 1000);
    
    return () => clearInterval(timer);
  }, [autoRefresh]);

  useEffect(() => {
    let isMounted = true;
    apiGet<any>("/health")
      .then(() => {
        if (isMounted) setHealthOk(true);
      })
      .catch(() => {
        if (isMounted) setHealthOk(false);
      });
    return () => {
      isMounted = false;
    };
  }, []);

  useEffect(() => {
    const control = session?.control_state;
    if (control) {
      setKillSwitch(Boolean(control.kill_switch));
      setPause(Boolean(control.pause));
      const nextMode = normalizeExecutionMode(
        control.execution_effective || control.execution_mode,
      );
      setExecutionMode(nextMode);
    }
  }, [session, normalizeExecutionMode]);

  const envLabel = useMemo(() => {
    const env = (session?.env || "live").toUpperCase();
    if (env === "DEMO") return "DEMO";
    if (env === "STAGING") return "STAGING";
    return "LIVE";
  }, [session?.env]);

  const handleKillSwitch = async (checked: boolean) => {
    setKillSwitch(checked);
    try {
      await apiPost("/api/admin/kill_switch", { enabled: checked });
      await refreshSession();
      if (checked) {
        toast.error("Kill switch ACTIVATED. All trading stopped.");
      } else {
        toast.success("Kill switch deactivated. Trading resumed.");
      }
    } catch (err) {
      toast.error("Failed to toggle kill switch.");
      setKillSwitch(!checked);
    }
  };

  const handlePause = async (checked: boolean) => {
    setPause(checked);
    try {
      await apiPost("/api/admin/pause", { enabled: checked });
      await refreshSession();
      if (checked) {
        toast.warning("System paused. No new signals will be processed.");
      } else {
        toast.success("System unpaused. Signal processing resumed.");
      }
    } catch (err) {
      toast.error("Failed to toggle pause.");
      setPause(!checked);
    }
  };

  const handleExecutionMode = async (mode: string) => {
    if (mode === executionMode) return;
    const previous = executionMode;
    setExecutionMode(mode);
    try {
      await apiPost("/api/admin/execution_mode", { mode });
      await refreshSession();
      toast.success(`Execution mode updated to ${mode.replace("_", " ")}.`);
    } catch (err) {
      toast.error("Failed to update execution mode.");
      setExecutionMode(previous);
    }
  };

  return (
    <header className="sticky top-0 z-30 h-16 border-b border-border/50 bg-background/80 backdrop-blur-xl flex items-center justify-between px-4 md:px-6">
      <div className="flex items-center gap-4">
        <button 
          onClick={onMenuClick}
          className="md:hidden p-2 -ml-2 text-muted-foreground hover:text-foreground focus:outline-none"
        >
          <Menu className="w-5 h-5" />
        </button>
        
        <div>
          {eyebrow && <div className="text-[10px] font-bold text-primary uppercase tracking-wider leading-none mb-1">{eyebrow}</div>}
          <h1 className="text-lg font-bold leading-none">{title}</h1>
        </div>
        
        <div className="hidden lg:flex items-center gap-2 ml-4">
          <div className="px-2 py-0.5 bg-muted/30 border border-border/50 rounded text-[10px] font-mono text-muted-foreground">
            R75-PRO
          </div>
          <div className="px-2 py-0.5 bg-muted/30 border border-border/50 rounded text-[10px] font-mono text-muted-foreground">
            V75
          </div>
        </div>
      </div>
      
      <div className="flex items-center gap-3 md:gap-4">
        {/* Controls - hide on small mobile */}
        <div className="hidden md:flex items-center gap-4 border-r border-border/50 pr-4">
          <div className="flex items-center gap-2">
            <span className="text-[10px] font-medium uppercase text-muted-foreground">Mode</span>
            <ButtonGroup className="bg-muted/20 rounded-md border border-border/50 p-0.5">
              {[
                { label: "Detect", value: "detect_only" },
                { label: "Demo", value: "demo_execution" },
                { label: "Live", value: "live_execution" },
              ].map((mode) => (
                <Button
                  key={mode.value}
                  variant={executionMode === mode.value ? "secondary" : "ghost"}
                  size="sm"
                  aria-pressed={executionMode === mode.value}
                  className={cn(
                    "h-7 px-2 text-[10px]",
                    executionMode !== mode.value && "text-muted-foreground opacity-70 hover:text-foreground",
                  )}
                  onClick={() => handleExecutionMode(mode.value)}
                >
                  {mode.label}
                </Button>
              ))}
            </ButtonGroup>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[10px] font-medium uppercase text-muted-foreground">Auto</span>
            <div className="flex items-center gap-1">
              <Switch 
                checked={autoRefresh} 
                onCheckedChange={setAutoRefresh}
                className="scale-75 origin-left"
              />
              {autoRefresh && (
                <span className="text-[10px] font-mono w-4 text-center">{countdown}s</span>
              )}
            </div>
          </div>
          
          <div className="flex items-center gap-3 bg-muted/20 px-3 py-1.5 rounded-md border border-border/50">
            <div className="flex items-center gap-2">
              <Pause className={cn("w-3.5 h-3.5", pause ? "text-warning" : "text-muted-foreground")} />
              <Switch 
                checked={pause} 
                onCheckedChange={handlePause}
                className="scale-75 origin-left data-[state=checked]:bg-[#f5c842]"
              />
            </div>
            <div className="w-[1px] h-4 bg-border/50 mx-1" />
            <div className="flex items-center gap-2">
              <Power className={cn("w-3.5 h-3.5", killSwitch ? "text-destructive" : "text-muted-foreground")} />
              <Switch 
                checked={killSwitch} 
                onCheckedChange={handleKillSwitch}
                className="scale-75 origin-left data-[state=checked]:bg-[#ff4060]"
              />
            </div>
          </div>
        </div>

        <EnvBadge env={envLabel as any} className="hidden sm:flex" />
        
        <div className="w-[1px] h-6 bg-border/50 hidden sm:block" />
        
        <div className="flex items-center gap-3">
          <button
            className="text-muted-foreground hover:text-primary transition-colors"
            onClick={triggerRefresh}
            title="Refresh"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
          
          {healthOk ? (
            <div className="w-2 h-2 rounded-full bg-[#00e5a0] shadow-[0_0_8px_rgba(0,229,160,0.6)]" title="API Connected" />
          ) : (
            <ServerOff className="w-4 h-4 text-destructive" title="API Disconnected" />
          )}
          
          <SessionChip />
        </div>
      </div>
    </header>
  );
}
