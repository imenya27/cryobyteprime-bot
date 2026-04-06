import { cn } from "@/lib/utils";
import { ReactNode } from "react";
import { Button } from "@/components/ui/button";

interface AdminActionsProps {
  title: string;
  description: string;
  primaryAction?: {
    label: string;
    onClick: () => void;
    variant?: "default" | "destructive" | "outline" | "secondary";
    icon?: ReactNode;
  };
  secondaryAction?: {
    label: string;
    onClick: () => void;
    icon?: ReactNode;
  };
  className?: string;
}

export function AdminActions({
  title,
  description,
  primaryAction,
  secondaryAction,
  className
}: AdminActionsProps) {
  return (
    <div className={cn("bg-card border border-border/50 rounded-xl p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4", className)}>
      <div>
        <h3 className="font-semibold text-sm">{title}</h3>
        <p className="text-xs text-muted-foreground mt-1">{description}</p>
      </div>
      
      <div className="flex items-center gap-2">
        {secondaryAction && (
          <Button 
            variant="outline" 
            size="sm" 
            onClick={secondaryAction.onClick}
            className="border-border/50 hover:bg-muted/50 text-xs h-8"
          >
            {secondaryAction.icon && <span className="mr-2">{secondaryAction.icon}</span>}
            {secondaryAction.label}
          </Button>
        )}
        {primaryAction && (
          <Button 
            variant={primaryAction.variant || "default"} 
            size="sm" 
            onClick={primaryAction.onClick}
            className="text-xs h-8 font-medium"
          >
            {primaryAction.icon && <span className="mr-2">{primaryAction.icon}</span>}
            {primaryAction.label}
          </Button>
        )}
      </div>
    </div>
  );
}
