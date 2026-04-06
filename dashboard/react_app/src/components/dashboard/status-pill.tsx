import { cn } from "@/lib/utils";

export type StatusType = 'ok' | 'warn' | 'danger' | 'info' | 'muted' | 'violet';

interface StatusPillProps {
  status: StatusType;
  children: React.ReactNode;
  className?: string;
}

export function StatusPill({ status, children, className }: StatusPillProps) {
  const statusStyles = {
    ok: "bg-[#00e5a0]/10 text-[#00e5a0] border-[#00e5a0]/20",
    warn: "bg-[#f5c842]/10 text-[#f5c842] border-[#f5c842]/20",
    danger: "bg-[#ff4060]/10 text-[#ff4060] border-[#ff4060]/20",
    info: "bg-[#38bdf8]/10 text-[#38bdf8] border-[#38bdf8]/20",
    muted: "bg-muted text-muted-foreground border-border",
    violet: "bg-primary/10 text-primary border-primary/20",
  };

  return (
    <span className={cn("inline-flex items-center px-2 py-0.5 rounded text-xs font-medium border", statusStyles[status], className)}>
      {children}
    </span>
  );
}
