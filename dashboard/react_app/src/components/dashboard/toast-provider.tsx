import { Toaster } from "sonner";

export function ToastProvider() {
  return (
    <Toaster 
      theme="dark"
      toastOptions={{
        classNames: {
          toast: "bg-card border-border shadow-lg",
          title: "text-foreground",
          description: "text-muted-foreground",
          success: "text-[#00e5a0] border-[#00e5a0]/20 bg-[#00e5a0]/5",
          error: "text-[#ff4060] border-[#ff4060]/20 bg-[#ff4060]/5",
          info: "text-primary border-primary/20 bg-primary/5",
          warning: "text-[#f5c842] border-[#f5c842]/20 bg-[#f5c842]/5",
        }
      }}
    />
  );
}
