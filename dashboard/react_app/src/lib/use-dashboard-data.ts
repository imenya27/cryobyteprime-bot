import { useCallback, useEffect, useState } from "react";
import { apiGet } from "./api";

type Overview = {
  pnl: number;
  balance: number;
  initialBalance: number;
  accountEnv: string;
  accountLogin: string;
  accountCurrency: string;
  winRate: number;
  openTrades: number;
  activeModels: number;
  signalsToday: number;
  systemStatus: "ok" | "warn" | "danger";
  warehouseHealth: number;
  lastSignal: string;
  lastSignalTime: string | null;
  recentSignals: Array<{
    id: string;
    model: string;
    symbol?: string;
    direction: string;
    status: string;
    time: string;
    price: number;
  }>;
  openPositions: Array<{
    id: string;
    model: string;
    direction: string;
    entry: number;
    current: number;
    pnl: number;
    duration: string;
  }>;
  pnlHistory: Array<{ time: string; value: number }>;
  sparklineData: Array<{ value: number }>;
};

type Startup = {
  status: "ready" | "not_ready";
  gapCount: number;
  framesReady: number;
  totalFrames: number;
  gapBreakdown: Array<{ name: string; gaps: number }>;
  startupEvents: Array<{ id: string; type: string; message: string; time: string }>;
};

type Warehouse = {
  health: number;
  totalCandles: number;
  oldestCandle: string;
  frames: Array<{ timeframe: string; count: number; status: string; lag: number }>;
};

type Signals = {
  total: number;
  confirmed: number;
  rejected: number;
  rate: number;
  modelPerformance: Array<{ model: string; signals: number; confirmed: number; winRate: number }>;
};

type Trades = {
  totalPnL: number;
  winRate: number;
  totalTrades: number;
  wins: number;
  losses: number;
  recentClosed: Array<{
    id: string;
    model: string;
    direction: string;
    entry: number;
    exit: number;
    pnl: number;
    status: "win" | "loss";
    time: string;
  }>;
};

type Infra = {
  redisStatus: "ok" | "down";
  postgresStatus: "ok" | "down";
  consumerOffsets: Array<{ topic: string; offset: number; lag: number }>;
  lastAudit: string | null;
  auditPassed: boolean;
};

type Activity = {
  metrics: {
    total: number;
    signals: number;
    trades: number;
    system: number;
  };
  recent: Array<{ id: string; time: string; type: string; message: string; status: string }>;
};

type DashboardState = {
  overview: Overview;
  startup: Startup;
  warehouse: Warehouse;
  signals: Signals;
  trades: Trades;
  infra: Infra;
  activity: Activity;
  isLoading: boolean;
};

const DEFAULT_OVERVIEW: Overview = {
  pnl: 0,
  balance: 0,
  initialBalance: 0,
  accountEnv: "",
  accountLogin: "",
  accountCurrency: "",
  winRate: 0,
  openTrades: 0,
  activeModels: 0,
  signalsToday: 0,
  systemStatus: "ok",
  warehouseHealth: 100,
  lastSignal: "-",
  lastSignalTime: null,
  recentSignals: [],
  openPositions: [],
  pnlHistory: [],
  sparklineData: [],
};

const DEFAULT_STARTUP: Startup = {
  status: "not_ready",
  gapCount: 0,
  framesReady: 0,
  totalFrames: 0,
  gapBreakdown: [],
  startupEvents: [],
};

const DEFAULT_WAREHOUSE: Warehouse = {
  health: 100,
  totalCandles: 0,
  oldestCandle: new Date(0).toISOString(),
  frames: [],
};

const DEFAULT_SIGNALS: Signals = {
  total: 0,
  confirmed: 0,
  rejected: 0,
  rate: 0,
  modelPerformance: [],
};

const DEFAULT_TRADES: Trades = {
  totalPnL: 0,
  winRate: 0,
  totalTrades: 0,
  wins: 0,
  losses: 0,
  recentClosed: [],
};

const DEFAULT_INFRA: Infra = {
  redisStatus: "down",
  postgresStatus: "down",
  consumerOffsets: [],
  lastAudit: null,
  auditPassed: false,
};

const DEFAULT_ACTIVITY: Activity = {
  metrics: { total: 0, signals: 0, trades: 0, system: 0 },
  recent: [],
};

function asNumber(value: unknown, fallback = 0): number {
  const num = Number(value);
  return Number.isFinite(num) ? num : fallback;
}

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" && value.length ? value : fallback;
}

function parseOffset(value: unknown): number {
  if (typeof value === "number") return value;
  if (typeof value === "string") {
    const parts = value.split("-");
    const base = Number(parts[0]);
    return Number.isFinite(base) ? base : 0;
  }
  return 0;
}

function formatDuration(startIso?: string | null, endIso?: string | null): string {
  if (!startIso) return "-";
  const start = new Date(startIso).getTime();
  const end = endIso ? new Date(endIso).getTime() : Date.now();
  if (!Number.isFinite(start)) return "-";
  const diffSec = Math.max(0, Math.round((end - start) / 1000));
  if (diffSec < 60) return `${diffSec}s`;
  if (diffSec < 3600) return `${Math.round(diffSec / 60)}m`;
  if (diffSec < 86400) return `${Math.round(diffSec / 3600)}h`;
  return `${Math.round(diffSec / 86400)}d`;
}

function timeframeSeconds(tf: string): number {
  switch (tf) {
    case "D":
      return 86400;
    case "H4":
      return 14400;
    case "H1":
      return 3600;
    case "M15":
      return 900;
    case "M5":
      return 300;
    case "M1":
      return 60;
    default:
      return 60;
  }
}

function adaptOverview(overview: any, signals: any, trades: any, activity: any): Overview {
  const summary = overview?.summary ?? {};
  const runtime = overview?.runtime ?? {};
  const deployment = overview?.deployment ?? {};
  const positionSummary = overview?.position_summary ?? {};
  const signalBreakdown = overview?.signal_breakdown ?? [];
  const latestSignal = overview?.latest_signal ?? null;
  const unresolved = asNumber(summary.unresolved_gaps, 0);

  const signalsTotal = signalBreakdown.reduce(
    (acc: number, row: any) => acc + asNumber(row.total_events, 0),
    0,
  );

  const recentSignals = (signals?.signals ?? [])
    .slice(0, 3)
    .map((row: any) => ({
      id: asString(row.signal_ref || row.signal_id || "signal"),
      model: asString(row.model_code, "unknown"),
      symbol: asString(row.symbol),
      direction: asString(row.direction, "N/A"),
      status: asString(row.latest_event_type || row.event_type, "unknown"),
      time: asString(row.latest_event_time || row.event_time, ""),
      price: asNumber(row.payload?.price ?? row.payload?.close ?? 0),
    }));

  const openPositions = (trades?.positions ?? [])
    .filter((row: any) => asString(row.status) === "ACTIVE")
    .slice(0, 3)
    .map((row: any) => ({
      id: asString(row.signal_id || row.contract_id || "position"),
      model: asString(row.model_code, "unknown"),
      direction: asString(row.direction || "N/A"),
      entry: asNumber(row.entry_price, 0),
      current: asNumber(row.exit_price ?? row.entry_price, 0),
      pnl: asNumber(row.pnl_cash, 0),
      duration: formatDuration(row.entry_time, row.exit_time),
    }));

  const dailyPnl = activity?.charts?.daily_pnl;
  const pnlHistory = dailyPnl?.labels && dailyPnl?.datasets?.[0]?.data
    ? dailyPnl.labels.map((label: string, idx: number) => ({
        time: label,
        value: asNumber(dailyPnl.datasets[0].data[idx], 0),
      }))
    : [];

  const sparklineData = pnlHistory.slice(-10).map((row) => ({ value: row.value }));

  const lastSignalTime =
    typeof latestSignal?.latest_event_time === "string"
      ? latestSignal.latest_event_time
      : null;

  return {
    pnl: asNumber(positionSummary.total_pnl, 0),
    balance: asNumber(runtime.balance, 0),
    initialBalance: asNumber(runtime.initial_balance, 0),
    accountEnv: asString(deployment.broker_environment || deployment.environment, ""),
    accountLogin: asString(deployment.login_id, ""),
    accountCurrency: asString(deployment.currency, ""),
    winRate: asNumber(positionSummary.win_rate, 0),
    openTrades: asNumber(runtime.open_trades_count, 0),
    activeModels: signalBreakdown.length,
    signalsToday: signalsTotal,
    systemStatus: unresolved > 0 ? "warn" : "ok",
    warehouseHealth: Math.max(0, 100 - unresolved * 5),
    lastSignal: asString(latestSignal?.model_code, "-"),
    lastSignalTime,
    recentSignals,
    openPositions,
    pnlHistory,
    sparklineData,
  };
}

function adaptStartup(startup: any): Startup {
  const summary = startup?.summary ?? {};
  const gaps = startup?.gaps ?? [];
  const handoff = startup?.handoff ?? [];
  const gapMap = new Map<string, number>();
  gaps.forEach((gap: any) => {
    const tf = asString(gap.timeframe, "M1");
    gapMap.set(tf, (gapMap.get(tf) ?? 0) + 1);
  });
  const gapBreakdown = Array.from(gapMap.entries()).map(([name, count]) => ({
    name,
    gaps: count,
  }));

  const events = [
    ...gaps.map((gap: any, idx: number) => ({
      id: `gap-${idx}`,
      type: gap.gap_status === "unresolved_data_gap" ? "warn" : "ok",
      message: `${gap.timeframe} gap ${gap.gap_status.replaceAll("_", " ")} (${asNumber(gap.gap_seconds, 0)}s)`,
      time: asString(gap.updated_at ?? gap.detected_at ?? ""),
    })),
    ...handoff.slice(0, 10).map((row: any, idx: number) => ({
      id: `handoff-${idx}`,
      type: row.handoff_ready ? "ok" : "info",
      message: `${row.timeframe} handoff ${row.handoff_ready ? "READY" : "waiting"}`,
      time: asString(row.updated_at ?? row.snapshot_time ?? ""),
    })),
  ].slice(0, 12);

  return {
    status: asNumber(summary.unresolved_gaps, 0) === 0 ? "ready" : "not_ready",
    gapCount: asNumber(summary.unresolved_gaps, 0),
    framesReady: asNumber(summary.required_ready, 0),
    totalFrames: asNumber(summary.required_total, 0),
    gapBreakdown,
    startupEvents: events,
  };
}

function adaptWarehouse(warehouse: any): Warehouse {
  const summary = warehouse?.summary ?? {};
  const readiness = warehouse?.readiness ?? [];
  const oldest = readiness.reduce((acc: string | null, row: any) => {
    const value = row.earliest_open_time;
    if (!value) return acc;
    if (!acc) return value;
    return new Date(value) < new Date(acc) ? value : acc;
  }, null);

  return {
    health: Math.max(0, 100 - asNumber(summary.unresolved_gaps, 0) * 5),
    totalCandles: asNumber(summary.total_rows, 0),
    oldestCandle: oldest || new Date(0).toISOString(),
    frames: readiness.map((row: any) => {
      const tf = asString(row.timeframe, "M1");
      const age = asNumber(row.latest_age_seconds, 0);
      const lag = Math.max(0, Math.round(age / timeframeSeconds(tf)));
      return {
        timeframe: tf,
        count: asNumber(row.row_count, 0),
        status: lag > 0 ? "warn" : "ok",
        lag,
      };
    }),
  };
}

function adaptSignals(signals: any): Signals {
  const eventMix = signals?.signal_event_mix ?? [];
  const signalRows = signals?.signals ?? [];
  const total = eventMix.reduce((acc: number, row: any) => acc + asNumber(row.total, 0), 0);
  const confirmed = eventMix.reduce(
    (acc: number, row: any) => acc + (row.event_type === "confirmed" ? asNumber(row.total, 0) : 0),
    0,
  );
  const rejected = eventMix.reduce(
    (acc: number, row: any) => acc + (row.event_type === "rejected" ? asNumber(row.total, 0) : 0),
    0,
  );

  const modelMap = new Map<string, { total: number; confirmed: number }>();
  signalRows.forEach((row: any) => {
    const model = asString(row.model_code, "unknown");
    const entry = modelMap.get(model) ?? { total: 0, confirmed: 0 };
    entry.total += 1;
    if (row.latest_event_type === "confirmed") entry.confirmed += 1;
    modelMap.set(model, entry);
  });

  return {
    total,
    confirmed,
    rejected,
    rate: total > 0 ? Math.round((confirmed / total) * 1000) / 10 : 0,
    modelPerformance: Array.from(modelMap.entries()).map(([model, data]) => ({
      model,
      signals: data.total,
      confirmed: data.confirmed,
      winRate: data.total > 0 ? Math.round((data.confirmed / data.total) * 1000) / 10 : 0,
    })),
  };
}

function adaptTrades(trades: any): Trades {
  const summary = trades?.summary ?? {};
  const positions = trades?.positions ?? [];
  const wins = asNumber(summary.winning_positions, 0);
  const losses = asNumber(summary.losing_positions, 0);
  const settled = asNumber(summary.settled_positions, 0);

  const recentClosed = positions
    .filter((row: any) => asString(row.status) !== "ACTIVE")
    .slice(0, 20)
    .map((row: any) => ({
      id: asString(row.signal_id || row.contract_id || "trade"),
      model: asString(row.model_code, "unknown"),
      direction: asString(row.direction, "N/A"),
      entry: asNumber(row.entry_price, 0),
      exit: asNumber(row.exit_price, 0),
      pnl: asNumber(row.pnl_cash, 0),
      status: asNumber(row.pnl_cash, 0) >= 0 ? "win" : "loss",
      time: asString(row.exit_time || row.entry_time, ""),
    }));

  return {
    totalPnL: asNumber(summary.total_pnl, 0),
    winRate: asNumber(summary.win_rate, 0),
    totalTrades: settled,
    wins,
    losses,
    recentClosed,
  };
}

function adaptInfra(persistence: any, integrity: any): Infra {
  const redisStatus = persistence?.redis?.status === "ok" ? "ok" : "down";
  const postgresStatus = persistence?.status === "ok" ? "ok" : "down";
  const offsets = persistence?.offsets ?? [];
  return {
    redisStatus,
    postgresStatus,
    consumerOffsets: offsets.map((row: any) => ({
      topic: asString(row.stream_name || row.consumer_name, "stream"),
      offset: parseOffset(row.last_stream_id),
      lag: 0,
    })),
    lastAudit: integrity?.generated_at ?? null,
    auditPassed: integrity?.status === "ok",
  };
}

function adaptActivity(activity: any): Activity {
  const eventMix = activity?.event_mix ?? [];
  const total = eventMix.reduce((acc: number, row: any) => acc + asNumber(row.total, 0), 0);
  const signals = eventMix.reduce(
    (acc: number, row: any) => acc + (String(row.activity_type).includes("signal") ? asNumber(row.total, 0) : 0),
    0,
  );
  const trades = eventMix.reduce(
    (acc: number, row: any) => acc + (String(row.activity_type).includes("trade") ? asNumber(row.total, 0) : 0),
    0,
  );

  const recent = (activity?.timeline ?? []).slice(0, 20).map((row: any, idx: number) => ({
    id: asString(row.reference_id || row.signal_id || `activity-${idx}`),
    time: asString(row.activity_time, ""),
    type: asString(row.activity_type, "event").toUpperCase(),
    message: `${row.source_kind} ${row.activity_type} ${row.model_code ?? ""} ${row.detail ?? ""}`.trim(),
    status: row.source_kind === "trade" ? "info" : row.activity_type === "confirmed" ? "ok" : "warn",
  }));

  return {
    metrics: {
      total,
      signals,
      trades,
      system: Math.max(0, total - signals - trades),
    },
    recent,
  };
}

export function useDashboardData(): DashboardState {
  const [state, setState] = useState<DashboardState>({
    overview: DEFAULT_OVERVIEW,
    startup: DEFAULT_STARTUP,
    warehouse: DEFAULT_WAREHOUSE,
    signals: DEFAULT_SIGNALS,
    trades: DEFAULT_TRADES,
    infra: DEFAULT_INFRA,
    activity: DEFAULT_ACTIVITY,
    isLoading: true,
  });

  const load = useCallback(async () => {
    setState((prev) => ({ ...prev, isLoading: true }));
    try {
      const results = await Promise.allSettled([
        apiGet<any>("/api/overview"),
        apiGet<any>("/api/startup"),
        apiGet<any>("/api/candles"),
        apiGet<any>("/api/signals"),
        apiGet<any>("/api/trades"),
        apiGet<any>("/api/persistence"),
        apiGet<any>("/api/integrity"),
        apiGet<any>("/api/activity"),
      ]);

      const getValue = <T,>(res: PromiseSettledResult<T>, fallback: T): T =>
        res.status === "fulfilled" ? res.value : fallback;

      const overview = getValue(results[0], {});
      const startup = getValue(results[1], {});
      const warehouse = getValue(results[2], {});
      const signals = getValue(results[3], {});
      const trades = getValue(results[4], {});
      const persistence = getValue(results[5], {});
      const integrity = getValue(results[6], {});
      const activity = getValue(results[7], {});

      results.forEach((res, idx) => {
        if (res.status === "rejected") {
          console.error("Dashboard endpoint failed", idx, res.reason);
        }
      });

      setState({
        overview: adaptOverview(overview, signals, trades, activity),
        startup: adaptStartup(startup),
        warehouse: adaptWarehouse(warehouse),
        signals: adaptSignals(signals),
        trades: adaptTrades(trades),
        infra: adaptInfra(persistence, integrity),
        activity: adaptActivity(activity),
        isLoading: false,
      });
    } catch (err) {
      console.error("Failed to load dashboard data", err);
      setState((prev) => ({ ...prev, isLoading: false }));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    const handler = () => load();
    window.addEventListener("dashboard:refresh", handler);
    return () => {
      window.removeEventListener("dashboard:refresh", handler);
    };
  }, [load]);

  return state;
}

