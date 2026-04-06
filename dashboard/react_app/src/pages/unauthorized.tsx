import { ShieldAlert } from "lucide-react";
import { Link } from "wouter";

export default function Unauthorized() {
  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-4 relative overflow-hidden">
      <div className="absolute inset-0 bg-[radial-gradient(ellipse_at_center,rgba(255,64,96,0.1),transparent_50%)] pointer-events-none" />
      
      <div className="max-w-md w-full bg-card border border-destructive/20 rounded-2xl p-8 text-center relative z-10 shadow-[0_0_50px_rgba(255,64,96,0.1)]">
        <div className="w-16 h-16 bg-destructive/10 rounded-full flex items-center justify-center mx-auto mb-6">
          <ShieldAlert className="w-8 h-8 text-destructive" />
        </div>
        
        <h1 className="text-2xl font-bold tracking-tight mb-2">Access Denied</h1>
        <p className="text-muted-foreground mb-8">
          You do not have the required permissions to access this operator interface. Your attempt has been logged.
        </p>
        
        <div className="bg-background/50 border border-border/50 rounded-lg p-4 mb-8 text-left">
          <div className="flex justify-between items-center text-sm font-mono mb-2">
            <span className="text-muted-foreground">ERROR CODE</span>
            <span className="text-destructive">403_FORBIDDEN</span>
          </div>
          <div className="flex justify-between items-center text-sm font-mono">
            <span className="text-muted-foreground">SESSION</span>
            <span>INVALID</span>
          </div>
        </div>

        <Link href="/login" className="inline-block w-full bg-secondary hover:bg-secondary/80 text-secondary-foreground font-medium py-2.5 rounded-md transition-colors border border-border/50 text-center">
          Return to Login
        </Link>
      </div>
    </div>
  );
}
