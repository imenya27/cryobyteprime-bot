import { Switch, Route, Router as WouterRouter } from "wouter";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ToastProvider } from "@/components/dashboard/toast-provider";
import NotFound from "@/pages/not-found";

// Pages
import Overview from "@/pages/overview";
import Startup from "@/pages/startup";
import Warehouse from "@/pages/warehouse";
import Signals from "@/pages/signals";
import Trades from "@/pages/trades";
import Activity from "@/pages/activity";
import Infra from "@/pages/infra";
import About from "@/pages/about";
import Login from "@/pages/login";
import Unauthorized from "@/pages/unauthorized";

function Router() {
  return (
    <Switch>
      <Route path="/" component={Overview} />
      <Route path="/startup" component={Startup} />
      <Route path="/warehouse" component={Warehouse} />
      <Route path="/signals" component={Signals} />
      <Route path="/trades" component={Trades} />
      <Route path="/activity" component={Activity} />
      <Route path="/infra" component={Infra} />
      <Route path="/about" component={About} />
      <Route path="/login" component={Login} />
      <Route path="/unauthorized" component={Unauthorized} />
      <Route component={NotFound} />
    </Switch>
  );
}

function App() {
  return (
    <TooltipProvider>
      <WouterRouter base={import.meta.env.BASE_URL.replace(/\/$/, "")}>
        <Router />
      </WouterRouter>
      <ToastProvider />
    </TooltipProvider>
  );
}

export default App;
