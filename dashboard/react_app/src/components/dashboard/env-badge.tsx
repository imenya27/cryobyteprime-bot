import { cn } from "@/lib/utils";

interface EnvBadgeProps {
  env: 'LIVE' | 'DEMO' | 'STAGING';
  className?: string;
}

export function EnvBadge({ env, className }: EnvBadgeProps) {
  const styles = {
    LIVE: "bg-[#00e5a0]/10 text-[#00e5a0] border-[#00e5a0]/30 shadow-[0_0_10px_rgba(0,229,160,0.2)]",
    DEMO: "bg-[#f5c842]/10 text-[#f5c842] border-[#f5c842]/30 shadow-[0_0_10px_rgba(245,200,66,0.2)]",
    STAGING: "bg-[#38bdf8]/10 text-[#38bdf8] border-[#38bdf8]/30 shadow-[0_0_10px_rgba(56,189,248,0.2)]"
  };

  return (
    <div className={cn(
      "flex items-center px-2.5 py-1 rounded border text-[10px] font-bold tracking-wider relative",
      styles[env],
      className
    )}>
      {env === 'LIVE' && (
        <span className="absolute -left-1 -top-1 w-2 h-2 rounded-full bg-[#00e5a0] animate-ping" />
      )}
      {env}
    </div>
  );
}
