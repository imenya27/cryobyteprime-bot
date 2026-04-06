import { Hexagon } from "lucide-react";
import { Link } from "wouter";

export default function Login() {
  return (
    <div className="min-h-screen bg-background flex">
      {/* Brand Panel */}
      <div className="hidden lg:flex flex-col justify-between w-1/2 bg-sidebar border-r border-sidebar-border p-12 relative overflow-hidden">
        <div className="absolute top-0 left-0 w-full h-full bg-[radial-gradient(ellipse_at_top_left,rgba(124,92,252,0.15),transparent_50%)] pointer-events-none" />
        
        <div className="relative z-10">
          <div className="flex items-center gap-3 mb-8">
            <Hexagon className="w-8 h-8 text-primary fill-primary/20" />
            <h1 className="text-2xl font-bold bg-gradient-to-r from-white to-primary bg-clip-text text-transparent">
              R75 Control
            </h1>
          </div>
          <div className="text-xs font-mono font-bold text-primary uppercase tracking-widest mb-4">
            Deriv V75 Strategy Ops
          </div>
          <h2 className="text-4xl font-bold tracking-tight mb-6">
            Mission Control for Algorithmic Trading.
          </h2>
          <p className="text-lg text-muted-foreground max-w-md">
            Monitor live execution, signal pipelines, and infrastructure health in real-time.
          </p>
        </div>

        <div className="relative z-10 text-sm text-muted-foreground">
          &copy; {new Date().getFullYear()} R75 Systems. Restricted Access.
        </div>
      </div>

      {/* Login Panel */}
      <div className="flex-1 flex flex-col justify-center px-8 sm:px-16 lg:px-24">
        <div className="w-full max-w-sm mx-auto space-y-8">
          <div className="lg:hidden flex items-center justify-center gap-3 mb-8">
            <Hexagon className="w-8 h-8 text-primary fill-primary/20" />
            <h1 className="text-2xl font-bold bg-gradient-to-r from-white to-primary bg-clip-text text-transparent">
              R75 Control
            </h1>
          </div>

          <div>
            <h2 className="text-2xl font-bold tracking-tight mb-2">Operator Login</h2>
            <p className="text-muted-foreground text-sm">Enter your credentials to access the control room.</p>
          </div>

          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); window.location.href = "/"; }}>
            <div className="space-y-2">
              <label className="text-sm font-medium">Username</label>
              <input 
                type="text" 
                className="w-full bg-input border border-border rounded-md px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none transition-all"
                placeholder="operator_id"
                defaultValue="admin"
              />
            </div>
            
            <div className="space-y-2">
              <div className="flex justify-between items-center">
                <label className="text-sm font-medium">Password</label>
                <a href="#" className="text-xs text-primary hover:underline">Forgot?</a>
              </div>
              <input 
                type="password" 
                className="w-full bg-input border border-border rounded-md px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none transition-all"
                placeholder="••••••••"
                defaultValue="password"
              />
            </div>

            <div className="flex items-center gap-2 pt-2">
              <input type="checkbox" id="remember" className="rounded border-border bg-input text-primary focus:ring-primary" />
              <label htmlFor="remember" className="text-sm text-muted-foreground select-none cursor-pointer">
                Remember device
              </label>
            </div>

            <button 
              type="submit"
              className="w-full bg-primary hover:bg-primary/90 text-primary-foreground font-medium py-2.5 rounded-md transition-colors mt-6"
            >
              Authenticate
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
