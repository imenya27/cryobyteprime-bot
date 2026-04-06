import { Link, useLocation } from "wouter";
import { cn } from "@/lib/utils";
import { 
  Activity, 
  BarChart3, 
  Box, 
  Database, 
  LayoutDashboard, 
  Radio, 
  Server, 
  Settings, 
  Zap,
  Hexagon,
  Clock,
  ShieldAlert,
  HelpCircle,
  Bell
} from "lucide-react";
import { useEffect, useState } from "react";

interface NavItemProps {
  href: string;
  icon: React.ElementType;
  label: string;
  badge?: string;
  isActive: boolean;
  onClick?: () => void;
}

function NavItem({ href, icon: Icon, label, badge, isActive, onClick }: NavItemProps) {
  return (
    <Link
      href={href}
      onClick={onClick}
      className={cn(
        "flex items-center justify-between px-3 py-2 rounded-md text-sm transition-all relative group",
        isActive 
          ? "bg-primary/10 text-primary font-medium" 
          : "text-muted-foreground hover:bg-muted/30 hover:text-foreground"
      )}
    >
      {isActive && (
        <div className="absolute left-0 top-0 bottom-0 w-1 bg-primary rounded-r-md" />
      )}
      <div className="flex items-center gap-3">
        <Icon className={cn("w-4 h-4", isActive ? "text-primary" : "text-muted-foreground group-hover:text-foreground")} />
        <span>{label}</span>
      </div>
      {badge && (
        <span className="text-[9px] uppercase tracking-wider font-bold bg-muted/50 px-1.5 py-0.5 rounded text-muted-foreground">
          {badge}
        </span>
      )}
    </Link>
  );
}

interface SidebarProps {
  mobileOpen: boolean;
  setMobileOpen: (open: boolean) => void;
}

export function Sidebar({ mobileOpen, setMobileOpen }: SidebarProps) {
  const [location] = useLocation();
  const handleRefresh = () => {
    window.dispatchEvent(new CustomEvent("dashboard:refresh"));
  };

  const navGroups = [
    {
      title: "Operations",
      items: [
        { href: "/", icon: LayoutDashboard, label: "Overview" },
        { href: "/startup", icon: Zap, label: "Startup & Gaps" },
        { href: "/warehouse", icon: Database, label: "Warehouse" },
        { href: "/signals", icon: Radio, label: "Signals" },
        { href: "/trades", icon: BarChart3, label: "Trades" },
        { href: "/activity", icon: Activity, label: "Activity" },
        { href: "/infra", icon: Server, label: "Infrastructure" },
      ]
    },
    {
      title: "Coming Soon",
      items: [
        { href: "#", icon: Box, label: "Account", badge: "Soon" },
        { href: "#", icon: Settings, label: "Subscriptions", badge: "Soon" },
        { href: "#", icon: ShieldAlert, label: "AI Insights", badge: "Soon" },
        { href: "#", icon: Bell, label: "Alerts", badge: "Soon" },
      ]
    }
  ];

  return (
    <>
      {/* Mobile backdrop */}
      {mobileOpen && (
        <div 
          className="fixed inset-0 bg-background/80 backdrop-blur-sm z-40 md:hidden"
          onClick={() => setMobileOpen(false)}
        />
      )}

      <aside className={cn(
        "fixed top-0 bottom-0 left-0 z-50 w-64 bg-sidebar border-r border-sidebar-border transition-transform duration-300 flex flex-col",
        mobileOpen ? "translate-x-0" : "-translate-x-full md:translate-x-0"
      )}>
        {/* Left glow strip */}
        <div className="absolute left-0 top-0 bottom-0 w-[2px] bg-gradient-to-b from-primary via-accent to-primary opacity-50" />
        
        {/* Brand block */}
        <div className="p-6 border-b border-sidebar-border/50">
          <div className="text-[10px] font-mono font-bold text-primary/80 uppercase tracking-widest mb-2">
            Deriv V75 Strategy
          </div>
          <Link href="/" className="flex items-center gap-3">
            <Hexagon className="w-6 h-6 text-primary fill-primary/20" />
            <div>
              <h1 className="text-lg font-bold bg-gradient-to-r from-white to-primary bg-clip-text text-transparent">
                R75 Control
              </h1>
            </div>
          </Link>
        </div>

        {/* Nav */}
        <div className="flex-1 overflow-y-auto py-6 px-4 space-y-8">
          {navGroups.map((group, i) => (
            <div key={i}>
              <h4 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider mb-3 px-2">
                {group.title}
              </h4>
              <div className="space-y-1">
                {group.items.map((item) => (
                  <NavItem 
                    key={item.href}
                    href={item.href}
                    icon={item.icon}
                    label={item.label}
                    badge={item.badge}
                    isActive={location === item.href}
                    onClick={() => setMobileOpen(false)}
                  />
                ))}
              </div>
            </div>
          ))}

          <div>
            <div className="space-y-1">
              <NavItem 
                href="/about"
                icon={HelpCircle}
                label="About / Reference"
                isActive={location === "/about"}
                onClick={() => setMobileOpen(false)}
              />
            </div>
          </div>
        </div>

        {/* Footer meta */}
        <div className="p-4 border-t border-sidebar-border/50 bg-sidebar/50 backdrop-blur-md">
          <div className="grid grid-cols-2 gap-2 text-[10px] font-mono text-muted-foreground mb-4">
            <div className="bg-card p-1.5 rounded border border-border/50 text-center">
              <span className="block opacity-50 mb-0.5">STRATEGY</span>
              <span className="text-foreground">R75-PRO</span>
            </div>
            <div className="bg-card p-1.5 rounded border border-border/50 text-center">
              <span className="block opacity-50 mb-0.5">SYMBOL</span>
              <span className="text-foreground">V75</span>
            </div>
          </div>
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <div className="flex items-center gap-1.5">
              <Clock className="w-3 h-3" />
              <span>UTC {new Date().toISOString().substring(11, 16)}</span>
            </div>
            <button
              className="hover:text-foreground transition-colors font-medium"
              onClick={handleRefresh}
            >
              Refresh
            </button>
          </div>
        </div>
      </aside>
    </>
  );
}
