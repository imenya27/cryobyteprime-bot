import { cn } from "@/lib/utils";
import { useEffect, useState } from "react";

interface FreshnessDotProps {
  lastUpdate: string; // ISO string
  className?: string;
  showText?: boolean;
}

export function FreshnessDot({ lastUpdate, className, showText = false }: FreshnessDotProps) {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const updateElapsed = () => {
      const updateTime = new Date(lastUpdate).getTime();
      setElapsed(Math.floor((Date.now() - updateTime) / 1000));
    };

    updateElapsed();
    const interval = setInterval(updateElapsed, 1000);
    return () => clearInterval(interval);
  }, [lastUpdate]);

  let status: 'fresh' | 'warn' | 'stale' = 'fresh';
  if (elapsed > 120) status = 'stale';
  else if (elapsed > 30) status = 'warn';

  const dotColor = {
    fresh: "bg-[#00e5a0]",
    warn: "bg-[#f5c842]",
    stale: "bg-[#ff4060]"
  };

  const formatElapsed = (seconds: number) => {
    if (seconds < 60) return `${seconds}s`;
    const mins = Math.floor(seconds / 60);
    return `${mins}m ${seconds % 60}s`;
  };

  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div className={cn("w-2 h-2 rounded-full", dotColor[status])} />
      {showText && <span className="text-xs text-muted-foreground font-mono">{formatElapsed(elapsed)} ago</span>}
    </div>
  );
}
