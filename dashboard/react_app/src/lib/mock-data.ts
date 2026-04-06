export const mockOverview = {
  pnl: 450.75,
  balance: 10450.75,
  winRate: 62.5,
  openTrades: 3,
  activeModels: 4,
  signalsToday: 128,
  systemStatus: 'ok' as const,
  warehouseHealth: 99.8,
  lastSignal: 'MACD_CROSS_H1',
  lastSignalTime: new Date(Date.now() - 1000 * 60 * 5).toISOString(),
  recentSignals: [
    { id: 'SIG-1029', model: 'MACD_CROSS_H1', symbol: 'V75', direction: 'LONG', status: 'confirmed', time: new Date(Date.now() - 1000 * 60 * 5).toISOString(), price: 451230.50 },
    { id: 'SIG-1028', model: 'RSI_OB_M15', symbol: 'V75', direction: 'SHORT', status: 'rejected', time: new Date(Date.now() - 1000 * 60 * 45).toISOString(), price: 452100.25 },
    { id: 'SIG-1027', model: 'BB_SQUEEZE_M1', symbol: 'V75', direction: 'LONG', status: 'confirmed', time: new Date(Date.now() - 1000 * 60 * 120).toISOString(), price: 449800.00 },
  ],
  openPositions: [
    { id: 'POS-402', model: 'MACD_CROSS_H1', direction: 'LONG', entry: 451230.50, current: 451800.00, pnl: 45.20, duration: '5m' },
    { id: 'POS-401', model: 'BB_SQUEEZE_M1', direction: 'LONG', entry: 449800.00, current: 450100.00, pnl: 12.50, duration: '2h' },
  ],
  pnlHistory: Array.from({ length: 24 }).map((_, i) => ({ time: `${i}:00`, value: 10000 + Math.random() * 500 - 250 })),
  sparklineData: Array.from({ length: 10 }).map((_, i) => ({ value: Math.random() * 100 }))
};

export const mockStartup = {
  status: 'ready' as const,
  gapCount: 2,
  framesReady: 5,
  totalFrames: 5,
  startupEvents: [
    { id: 'EV-1', type: 'info', message: 'Initialized Redis connection', time: new Date(Date.now() - 1000 * 120).toISOString() },
    { id: 'EV-2', type: 'warn', message: 'Detected 2 missing candles in H1', time: new Date(Date.now() - 1000 * 115).toISOString() },
    { id: 'EV-3', type: 'ok', message: 'Gaps healed successfully', time: new Date(Date.now() - 1000 * 100).toISOString() },
    { id: 'EV-4', type: 'ok', message: 'All frames ready', time: new Date(Date.now() - 1000 * 90).toISOString() },
  ]
};

export const mockWarehouse = {
  health: 99.8,
  totalCandles: 1450200,
  oldestCandle: new Date(Date.now() - 1000 * 60 * 60 * 24 * 365).toISOString(),
  frames: [
    { timeframe: 'M1', count: 525600, status: 'ok', lag: 2 },
    { timeframe: 'M5', count: 105120, status: 'ok', lag: 1 },
    { timeframe: 'M15', count: 35040, status: 'ok', lag: 3 },
    { timeframe: 'H1', count: 8760, status: 'warn', lag: 65 },
    { timeframe: 'H4', count: 2190, status: 'ok', lag: 5 },
  ]
};

export const mockSignals = {
  total: 1250,
  confirmed: 350,
  rejected: 900,
  rate: 28.0,
  modelPerformance: [
    { model: 'MACD_CROSS_H1', signals: 450, confirmed: 150, winRate: 65.5 },
    { model: 'RSI_OB_M15', signals: 600, confirmed: 100, winRate: 52.0 },
    { model: 'BB_SQUEEZE_M1', signals: 200, confirmed: 100, winRate: 58.5 },
  ]
};

export const mockTrades = {
  totalPnL: 450.75,
  winRate: 62.5,
  totalTrades: 350,
  wins: 219,
  losses: 131,
  recentClosed: [
    { id: 'TRD-905', model: 'MACD_CROSS_H1', direction: 'LONG', entry: 450000, exit: 451000, pnl: 55.20, status: 'win', time: new Date(Date.now() - 1000 * 60 * 60).toISOString() },
    { id: 'TRD-904', model: 'RSI_OB_M15', direction: 'SHORT', entry: 452000, exit: 452500, pnl: -25.50, status: 'loss', time: new Date(Date.now() - 1000 * 60 * 120).toISOString() },
    { id: 'TRD-903', model: 'BB_SQUEEZE_M1', direction: 'LONG', entry: 448000, exit: 449500, pnl: 85.00, status: 'win', time: new Date(Date.now() - 1000 * 60 * 180).toISOString() },
  ]
};

export const mockInfra = {
  redisStatus: 'ok' as const,
  postgresStatus: 'ok' as const,
  consumerOffsets: [
    { topic: 'signals', offset: 15420, lag: 0 },
    { type: 'trades', offset: 8905, lag: 2 },
    { type: 'candles', offset: 1450200, lag: 0 },
  ],
  lastAudit: new Date(Date.now() - 1000 * 60 * 60 * 12).toISOString(),
  auditPassed: true
};
