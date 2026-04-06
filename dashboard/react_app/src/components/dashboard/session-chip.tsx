import { LogOut, User, Settings } from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useSession } from "@/lib/use-session";

export function SessionChip() {
  const { session } = useSession();
  const initials = session?.user?.initials || "OP";
  const displayName = session?.user?.display_name || session?.user?.username || "Operator";
  const role = session?.user?.role || "Admin";
  const email = session?.user?.email || "session";

  return (
    <DropdownMenu>
      <DropdownMenuTrigger className="outline-none">
        <div className="flex items-center gap-2 hover:bg-muted/50 p-1 pr-2 rounded-full border border-border/50 transition-colors cursor-pointer">
          <div className="h-7 w-7 rounded-full bg-primary/20 text-primary flex items-center justify-center text-xs font-bold font-mono">
            {initials}
          </div>
          <div className="hidden md:flex flex-col items-start">
            <span className="text-xs font-medium leading-none">{displayName}</span>
            <span className="text-[10px] text-muted-foreground leading-none mt-0.5">{role}</span>
          </div>
        </div>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56 bg-card border-border/50">
        <DropdownMenuLabel>
          <div className="flex flex-col space-y-1">
            <p className="text-sm font-medium leading-none">{displayName}</p>
            <p className="text-xs text-muted-foreground font-mono">{email}</p>
          </div>
        </DropdownMenuLabel>
        <DropdownMenuSeparator className="bg-border/50" />
        <DropdownMenuItem className="cursor-pointer focus:bg-muted/50">
          <User className="mr-2 h-4 w-4 text-muted-foreground" />
          <span>Profile</span>
        </DropdownMenuItem>
        <DropdownMenuItem className="cursor-pointer focus:bg-muted/50">
          <Settings className="mr-2 h-4 w-4 text-muted-foreground" />
          <span>Settings</span>
        </DropdownMenuItem>
        <DropdownMenuSeparator className="bg-border/50" />
        <DropdownMenuItem
          className="cursor-pointer focus:bg-destructive/10 focus:text-destructive text-destructive"
          onClick={() => {
            window.location.href = "/logout";
          }}
        >
          <LogOut className="mr-2 h-4 w-4" />
          <span>Log out</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
