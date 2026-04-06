import { cn } from "@/lib/utils";
import { ReactNode } from "react";
import { Sparkline } from "./sparkline";

interface MetricCardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  icon?: ReactNode;
  trend?: "up" | "down" | "neutral";
  trendValue?: string;
  sparklineData?: { value: number }[];
  className?: string;
  valueClassName?: string;
  progress?: number;
}

export function MetricCard({
  title,
  value,
  subtitle,
  icon,
  trend,
  trendValue,
  sparklineData,
  className,
  valueClassName,
  progress
}: MetricCardProps) {
  return (
    <div className={cn("bg-card border border-border/50 rounded-xl p-4 relative overflow-hidden group", className)}>
      <div className="flex justify-between items-start mb-2">
        <h3 className="text-sm font-medium text-muted-foreground">{title}</h3>
        {icon && <div className="text-muted-foreground">{icon}</div>}
      </div>
      
      <div className="flex items-end justify-between">
        <div>
          <div className={cn("text-2xl font-mono font-bold tracking-tight text-foreground", valueClassName)}>
            {value}
          </div>
          {(subtitle || trendValue) && (
            <div className="flex items-center mt-1 gap-2 text-xs">
              {trendValue && (
                <span className={cn(
                  trend === "up" ? "text-[#00e5a0]" : 
                  trend === "down" ? "text-[#ff4060]" : "text-muted-foreground"
                )}>
                  {trend === "up" && "↑"}
                  {trend === "down" && "↓"}
                  {trendValue}
                </span>
              )}
              {subtitle && <span className="text-muted-foreground">{subtitle}</span>}
            </div>
          )}
        </div>
        
        {sparklineData && (
          <div className="ml-4">
            <Sparkline 
              data={sparklineData} 
              color={trend === "up" ? "accent" : trend === "down" ? "destructive" : "primary"} 
            />
          </div>
        )}
      </div>

      {progress !== undefined && (
        <div className="absolute bottom-0 left-0 right-0 h-1 bg-muted/30">
          <div 
            className={cn(
              "h-full transition-all duration-1000",
              progress > 80 ? "bg-[#00e5a0]" : progress > 50 ? "bg-[#f5c842]" : "bg-[#ff4060]"
            )}
            style={{ width: `${progress}%` }}
          />
        </div>
      )}
    </div>
  );
}
