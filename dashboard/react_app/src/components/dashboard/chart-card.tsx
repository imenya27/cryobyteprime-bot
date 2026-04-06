import { cn } from "@/lib/utils";
import { ReactNode } from "react";

interface ChartCardProps {
  title: string;
  subtitle?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  isEmpty?: boolean;
}

export function ChartCard({
  title,
  subtitle,
  action,
  children,
  className,
  isEmpty = false
}: ChartCardProps) {
  return (
    <div className={cn("bg-card border border-border/50 rounded-xl p-5 flex flex-col h-full", className)}>
      <div className="flex items-center justify-between mb-4">
        <div>
          <h3 className="font-semibold tracking-tight">{title}</h3>
          {subtitle && <p className="text-xs text-muted-foreground mt-0.5">{subtitle}</p>}
        </div>
        {action && <div>{action}</div>}
      </div>
      
      <div className="flex-1 relative min-h-[250px]">
        {isEmpty ? (
          <div className="absolute inset-0 flex items-center justify-center border border-dashed border-border/50 rounded-lg">
            <span className="text-sm text-muted-foreground">No data available</span>
          </div>
        ) : (
          children
        )}
      </div>
    </div>
  );
}
