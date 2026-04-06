import { cn } from "@/lib/utils";
import { ReactNode } from "react";

interface HeroCardProps {
  eyebrow?: string;
  title: string;
  lede?: string;
  children?: ReactNode;
  variant?: "default" | "accent" | "secondary";
  className?: string;
  action?: ReactNode;
}

export function HeroCard({
  eyebrow,
  title,
  lede,
  children,
  variant = "default",
  className,
  action
}: HeroCardProps) {
  return (
    <div className={cn(
      "bg-card border border-border/50 rounded-xl p-6 relative overflow-hidden",
      variant === "accent" && "border-l-4 border-l-primary",
      variant === "secondary" && "bg-secondary/20",
      className
    )}>
      {variant === "accent" && (
        <div className="absolute top-0 right-0 w-64 h-64 bg-primary/5 rounded-full blur-3xl -translate-y-1/2 translate-x-1/4 pointer-events-none" />
      )}
      
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4 mb-6 relative z-10">
        <div>
          {eyebrow && <div className="text-xs font-semibold text-primary uppercase tracking-wider mb-1">{eyebrow}</div>}
          <h2 className="text-xl font-bold tracking-tight text-foreground">{title}</h2>
          {lede && <p className="text-sm text-muted-foreground mt-1">{lede}</p>}
        </div>
        {action && <div>{action}</div>}
      </div>
      
      <div className="relative z-10">
        {children}
      </div>
    </div>
  );
}
