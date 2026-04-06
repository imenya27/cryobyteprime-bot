/* R75 Control Room v2 - dashboard.js */
(function () {
  'use strict';

  const STORAGE_KEY = 'r75-auto-refresh-v2';
  const REFRESH_TARGET_ID = 'page-content';
  const refreshSecondsRaw = parseInt(
    document.body.dataset.refreshSeconds || '30',
    10
  );
  const refreshSeconds = Number.isFinite(refreshSecondsRaw) && refreshSecondsRaw > 0
    ? refreshSecondsRaw
    : 30;

  let countdown = refreshSeconds;
  let refreshEnabled = localStorage.getItem(STORAGE_KEY) !== 'off';
  let refreshInFlight = false;

  const ageTickerHandles = [];
  const chartRegistry = new Map();

  const PALETTE = {
    violet: '#7c5cfc', violetDim: 'rgba(124,92,252,0.18)',
    mint:   '#00e5a0', mintDim:   'rgba(0,229,160,0.18)',
    gold:   '#f5c842', goldDim:   'rgba(245,200,66,0.16)',
    rose:   '#ff4060', roseDim:   'rgba(255,64,96,0.16)',
    sky:    '#38bdf8', skyDim:    'rgba(56,189,248,0.16)',
    text:   '#eef2fc', muted:     '#5a6882',
    grid:   'rgba(124,92,252,0.07)',
    border: 'rgba(124,92,252,0.12)',
  };

  const CHART_DEFAULTS = {
    color: PALETTE.text,
    font: { family: "'JetBrains Mono', monospace", size: 11 },
  };

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  function showToast(message, level = 'info') {
    const container = document.getElementById('toast-container');
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = `toast ${level}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(8px)';
      setTimeout(() => toast.remove(), 300);
    }, 3200);
  }

  function updateKillSwitchButton(btn, enabled) {
    if (!btn) return;
    btn.dataset.killSwitch = enabled ? 'on' : 'off';
    btn.textContent = `Kill switch: ${enabled ? 'ON' : 'OFF'}`;
  }

  function updatePauseButton(btn, enabled) {
    if (!btn) return;
    btn.dataset.pause = enabled ? 'on' : 'off';
    btn.textContent = `Pause: ${enabled ? 'ON' : 'OFF'}`;
  }

  function updateExecutionModeButtons(mode) {
    document.querySelectorAll('.mode-switch').forEach((wrap) => {
      wrap.dataset.executionMode = mode;
      wrap.querySelectorAll('.mode-pill').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.mode === mode);
      });
      const strong = wrap.querySelector('.mode-status strong');
      if (strong) {
        strong.textContent = mode;
      }
    });
  }

  function renderStakeLimits(payload) {
    const grid = document.querySelector('[data-stake-limits-grid]');
    if (!grid) return;
    grid.innerHTML = '';
    const limits = payload && payload.limits ? payload.limits : {};
    const entries = Object.entries(limits);
    if (!entries.length) {
      const empty = document.createElement('div');
      empty.className = 'stake-limit-item muted';
      empty.textContent = 'No stake limits available.';
      grid.appendChild(empty);
      return;
    }
    entries.forEach(([contractType, values]) => {
      const item = document.createElement('div');
      item.className = 'stake-limit-item';
      const min = values && values.min !== null && values.min !== undefined
        ? Number(values.min).toFixed(2)
        : '—';
      const max = values && values.max !== null && values.max !== undefined
        ? Number(values.max).toFixed(2)
        : '—';
      item.innerHTML = `<strong>${contractType}</strong><span>min ${min}</span><span>max ${max}</span>`;
      grid.appendChild(item);
    });
  }

  function initAdminActions(scope) {
    const buttons = Array.from(scope.querySelectorAll('[data-admin-action]'));
    if (!buttons.length) return;
    buttons.forEach((btn) => {
      if (btn.dataset.adminBound === '1') return;
      btn.dataset.adminBound = '1';
      btn.addEventListener('click', async (event) => {
        event.preventDefault();
        const action = btn.dataset.adminAction;
        if (!action) return;

        const confirmMessage = btn.dataset.confirm;
        if (confirmMessage && !window.confirm(confirmMessage)) {
          return;
        }

        let payload = {};
        if (action === 'kill_switch') {
          const isOn = btn.dataset.killSwitch === 'on';
          payload = { enabled: !isOn };
        }
        if (action === 'pause') {
          const isPaused = btn.dataset.pause === 'on';
          payload = { enabled: !isPaused };
        }
        if (action === 'execution_mode') {
          const mode = btn.dataset.mode;
          if (!mode) {
            showToast('Select an execution mode.', 'error');
            return;
          }
          payload = { mode };
        }
        if (action === 'stake_limits') {
          payload = {};
        }
        if (action === 'refresh_candles') {
          const selectId = btn.dataset.timeframeSelect;
          const selectEl = selectId ? document.getElementById(selectId) : null;
          const timeframe = selectEl ? selectEl.value : null;
          if (!timeframe) {
            showToast('Select a timeframe first.', 'error');
            return;
          }
          payload = { timeframe };
        }

        const originalText = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Working...';
        try {
          const result = await postAdminAction(action, payload);
          if (action === 'kill_switch' && typeof result.enabled === 'boolean') {
            updateKillSwitchButton(btn, result.enabled);
          } else if (action === 'pause' && typeof result.enabled === 'boolean') {
            updatePauseButton(btn, result.enabled);
          } else if (action === 'execution_mode' && result.mode) {
            updateExecutionModeButtons(result.mode);
          } else if (action === 'stake_limits') {
            renderStakeLimits(result);
          } else {
            btn.textContent = originalText;
          }
          showToast(result.message || 'Action queued.', 'success');
        } catch (err) {
          btn.textContent = originalText;
        } finally {
          btn.disabled = false;
        }
      });
    });
  }

  async function postAdminAction(action, payload) {
    const response = await fetch(`/api/admin/${action}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': getCsrfToken(),
      },
      body: JSON.stringify(payload || {}),
      credentials: 'same-origin',
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail || data.message || `Request failed (${response.status})`;
      showToast(detail, 'error');
      throw new Error(detail);
    }
    return data;
  }

  function getToggleButtons() {
    return Array.from(document.querySelectorAll(
      '#auto-refresh-toggle, #auto-refresh-toggle-top'
    ));
  }

  function updateCountdownChip() {
    const countdownEl = document.getElementById('refresh-countdown');
    if (countdownEl) {
      countdownEl.textContent = String(countdown);
    }
  }

  function updateToggleButtons() {
    const toggleButtons = getToggleButtons();
    toggleButtons.forEach((toggleBtn) => {
      toggleBtn.textContent = refreshEnabled ? 'Auto: ON' : 'Auto: OFF';
      toggleBtn.style.color = refreshEnabled
        ? 'var(--mint)' : 'var(--muted-light)';
      toggleBtn.style.borderColor = refreshEnabled
        ? 'rgba(0,229,160,0.2)' : '';
    });
  }

  function setRefreshingVisual(active) {
    const target = document.getElementById(REFRESH_TARGET_ID);
    if (!target) return;
    target.classList.toggle('silent-refreshing', active);
  }

  function clearAgeTickers() {
    while (ageTickerHandles.length) {
      const handle = ageTickerHandles.pop();
      clearInterval(handle);
    }
  }

  function initAgeTickers(scope) {
    clearAgeTickers();
    scope.querySelectorAll('[data-age-seconds]').forEach((el) => {
      let age = parseInt(el.dataset.ageSeconds, 10) || 0;
      const dot = el.previousElementSibling;
      const handle = setInterval(() => {
        age += 1;
        const m = Math.floor(age / 60);
        const s = age % 60;
        el.textContent = m > 0
          ? `${m}m ${s}s ago`
          : `${s}s ago`;
        if (dot && dot.classList.contains('freshness-dot')) {
          dot.classList.toggle('stale', age > 120);
          dot.classList.toggle('warn', age > 30 && age <= 120);
        }
      }, 1000);
      ageTickerHandles.push(handle);
    });
  }

  function initChartDefaults() {
    if (!window.Chart) return;
    if (window.__r75ChartDefaultsApplied) return;

    Chart.defaults.color = CHART_DEFAULTS.color;
    Chart.defaults.font = CHART_DEFAULTS.font;
    Chart.defaults.plugins.legend.labels.boxWidth = 9;
    Chart.defaults.plugins.legend.labels.padding = 18;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.legend.labels.color = PALETTE.text;
    Chart.defaults.plugins.legend.position = 'bottom';

    window.__r75ChartDefaultsApplied = true;
  }

  function toggleChartEmptyState(canvas, hasData) {
    const card = canvas.closest('.chart-card');
    if (!card) return;
    let emptyEl = card.querySelector('.chart-empty');
    if (hasData) {
      if (emptyEl) emptyEl.remove();
      return;
    }
    if (!emptyEl) {
      emptyEl = document.createElement('div');
      emptyEl.className = 'chart-empty';
      emptyEl.textContent = 'No data yet';
      card.appendChild(emptyEl);
    }
  }

  function destroyCharts(scope) {
    if (!window.Chart) return;
    scope.querySelectorAll('canvas[id]').forEach((canvas) => {
      const chartByRegistry = chartRegistry.get(canvas.id);
      const chartByCanvas = Chart.getChart(canvas);
      const chart = chartByRegistry || chartByCanvas;
      if (chart) {
        chart.destroy();
      }
      chartRegistry.delete(canvas.id);
    });
  }

  function initCharts(scope) {
    if (!window.Chart) return;
    initChartDefaults();

    const sharedScales = {
      x: {
        grid: { color: PALETTE.grid, drawBorder: false },
        ticks: { color: PALETTE.muted, maxRotation: 0 },
        border: { display: false },
      },
      y: {
        grid: { color: PALETTE.grid, drawBorder: false },
        ticks: { color: PALETTE.muted },
        border: { display: false },
      },
    };

    scope.querySelectorAll('script[type="application/json"][data-chart-for]').forEach((scriptTag) => {
      const canvasId = scriptTag.dataset.chartFor;
      const canvas = document.getElementById(canvasId);
      if (!canvas) return;

      let config;
      try {
        config = JSON.parse(scriptTag.textContent);
      } catch {
        return;
      }

      if (!config.data) {
        config.data = {
          labels: config.labels || [],
          datasets: config.datasets || [],
        };
      } else {
        config.data.labels = config.data.labels || config.labels || [];
        config.data.datasets = config.data.datasets || config.datasets || [];
      }

      const hasLabels = (config.data.labels || []).length > 0;
      const hasDatasets = (config.data.datasets || []).length > 0;
      const hasPoints = (config.data.datasets || []).some((ds) => (ds.data || []).length > 0);
      toggleChartEmptyState(canvas, hasLabels && hasDatasets && hasPoints);

      const existing = chartRegistry.get(canvasId) || Chart.getChart(canvas);
      if (existing) {
        existing.destroy();
      }

      const type = config.type || 'line';

      if (type === 'line') {
        (config.data.datasets || []).forEach((ds, i) => {
          const colors = [PALETTE.violet, PALETTE.mint, PALETTE.sky, PALETTE.gold, PALETTE.rose];
          const fills = [PALETTE.violetDim, PALETTE.mintDim, PALETTE.skyDim, PALETTE.goldDim, PALETTE.roseDim];
          ds.borderColor = ds.borderColor || colors[i % colors.length];
          ds.backgroundColor = ds.backgroundColor || fills[i % fills.length];
          ds.pointRadius = ds.pointRadius ?? 0;
          ds.pointHoverRadius = ds.pointHoverRadius ?? 4;
          ds.borderWidth = ds.borderWidth ?? 2;
          ds.tension = ds.tension ?? 0.4;
          ds.fill = ds.fill ?? true;
        });
        config.options = config.options || {};
        config.options.scales = config.options.scales || sharedScales;
      }

      if (type === 'bar') {
        (config.data.datasets || []).forEach((ds, i) => {
          const colors = [PALETTE.violet, PALETTE.mint, PALETTE.sky, PALETTE.gold, PALETTE.rose];
          ds.backgroundColor = ds.backgroundColor || colors[i % colors.length] + 'cc';
          ds.borderColor = ds.borderColor || colors[i % colors.length];
          ds.borderWidth = ds.borderWidth ?? 1;
          ds.borderRadius = ds.borderRadius ?? 4;
        });
        config.options = config.options || {};
        config.options.scales = config.options.scales || sharedScales;
      }

      if (type === 'doughnut' || type === 'pie') {
        const colors = [PALETTE.violet, PALETTE.mint, PALETTE.sky, PALETTE.gold, PALETTE.rose];
        if (config.data.datasets?.[0]) {
          config.data.datasets[0].backgroundColor =
            config.data.datasets[0].backgroundColor || colors;
          config.data.datasets[0].borderColor = 'rgba(5,5,12,0.7)';
          config.data.datasets[0].borderWidth = 2;
          config.data.datasets[0].hoverOffset = 6;
        }
      }

      config.options = config.options || {};
      config.options.responsive = true;
      config.options.maintainAspectRatio = false;
      config.options.animation = config.options.animation || {
        duration: 700,
        easing: 'easeOutQuart',
      };
      config.options.plugins = config.options.plugins || {};
      config.options.plugins.tooltip = config.options.plugins.tooltip || {
        backgroundColor: 'rgba(8,6,18,0.94)',
        borderColor: PALETTE.border,
        borderWidth: 1,
        titleColor: PALETTE.text,
        bodyColor: PALETTE.muted,
        padding: 10,
        cornerRadius: 8,
      };

      const chart = new Chart(canvas, config);
      chartRegistry.set(canvasId, chart);
    });
  }

  function initChartSwitchers(scope) {
    const switchers = Array.from(scope.querySelectorAll('[data-chart-switcher]'));
    if (!switchers.length) return;

    switchers.forEach((select) => {
      if (select.dataset.switcherBound === '1') return;
      select.dataset.switcherBound = '1';

      const group = select.dataset.chartSwitcher;
      if (!group) return;

      const panels = Array.from(
        scope.querySelectorAll(`[data-chart-group="${group}"] [data-chart-key]`)
      );
      if (!panels.length) return;

      const activate = (key) => {
        panels.forEach((panel) => {
          const isActive = panel.dataset.chartKey === key;
          panel.classList.toggle('is-active', isActive);
          if (isActive) {
            panel.querySelectorAll('canvas').forEach((canvas) => {
              const chart = chartRegistry.get(canvas.id) || (window.Chart && Chart.getChart(canvas));
              if (chart) {
                chart.resize();
                chart.update();
              }
            });
          }
        });
      };

      const defaultKey = select.value || panels[0].dataset.chartKey;
      select.value = defaultKey;
      activate(defaultKey);

      select.addEventListener('change', () => activate(select.value));
    });
  }

  function initSidebarToggle() {
    const toggle = document.getElementById('sidebar-toggle');
    const overlay = document.getElementById('sidebar-overlay');
    if (!toggle) return;

    const STORAGE_SIDEBAR = 'r75-sidebar-collapsed';
    const applyState = (collapsed, forceOpen) => {
      document.body.classList.toggle('sidebar-collapsed', collapsed);
      document.body.classList.toggle('sidebar-open', !!forceOpen);
      localStorage.setItem(STORAGE_SIDEBAR, collapsed ? 'on' : 'off');
    };

    const stored = localStorage.getItem(STORAGE_SIDEBAR);
    if (stored === 'on' || (stored !== 'off' && window.innerWidth < 1100)) {
      applyState(true, false);
    }

    toggle.addEventListener('click', (e) => {
      e.preventDefault();
      const collapsed = document.body.classList.contains('sidebar-collapsed');
      if (collapsed) {
        applyState(false, true);
      } else {
        applyState(true, false);
      }
    });

    if (overlay) {
      overlay.addEventListener('click', () => {
        applyState(true, false);
      });
    }

    window.addEventListener('resize', () => {
      if (window.innerWidth > 1100) {
        document.body.classList.remove('sidebar-open');
      }
    });
  }

  function formatCurrency(value) {
    if (value === null || value === undefined) return '—';
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return '—';
    return numeric.toFixed(2);
  }

  async function refreshContractProposals(scope) {
    const rows = Array.from(scope.querySelectorAll('[data-contract-id]'));
    const contractIds = rows.map((row) => row.dataset.contractId).filter(Boolean);
    if (!contractIds.length) {
      showToast('No open contracts to sync.', 'info');
      return;
    }
    const result = await postAdminAction('contract_proposals', { contract_ids: contractIds });
    const contracts = result.contracts || {};
    rows.forEach((row) => {
      const contractId = row.dataset.contractId;
      const target = row.querySelector('[data-contract-status]');
      if (!target) return;
      const payload = contracts[contractId];
      if (!payload) {
        target.textContent = '—';
        return;
      }
      if (payload.error) {
        target.textContent = 'Error';
        target.dataset.status = 'error';
        return;
      }
      const status = payload.status || payload.status_code || 'open';
      const profit = payload.profit ?? payload.pnl ?? payload.sell_price;
      const statusText = `${status.toString().toUpperCase()} · ${formatCurrency(profit)}`;
      target.textContent = statusText;
      target.dataset.status = Number(profit) >= 0 ? 'ok' : 'danger';
    });
    showToast('Deriv contracts synced.', 'success');
  }

  function initContractMonitor(scope) {
    const btn = scope.querySelector('[data-contract-refresh]');
    if (!btn) return;
    if (btn.dataset.bound === '1') return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', async (event) => {
      event.preventDefault();
      btn.disabled = true;
      const original = btn.textContent;
      btn.textContent = 'Syncing...';
      try {
        await refreshContractProposals(scope);
      } catch (err) {
        showToast('Unable to sync contracts.', 'error');
      } finally {
        btn.disabled = false;
        btn.textContent = original;
      }
    });
  }

  async function silentRefresh() {
    if (refreshInFlight) return false;

    const target = document.getElementById(REFRESH_TARGET_ID);
    if (!target) {
      window.location.reload();
      return false;
    }

    refreshInFlight = true;
    setRefreshingVisual(true);

    try {
      const response = await fetch(window.location.href, {
        method: 'GET',
        cache: 'no-store',
        credentials: 'same-origin',
        headers: {
          'X-Requested-With': 'XMLHttpRequest',
          Accept: 'text/html',
        },
      });
      if (!response.ok) {
        throw new Error(`Refresh failed with HTTP ${response.status}`);
      }

      const html = await response.text();
      const doc = new DOMParser().parseFromString(html, 'text/html');
      const nextTarget = doc.getElementById(REFRESH_TARGET_ID);
      if (!nextTarget) {
        throw new Error('Refresh response is missing #page-content');
      }

      destroyCharts(target);
      target.innerHTML = nextTarget.innerHTML;
      initAgeTickers(target);
      initCharts(target);
      initChartSwitchers(target);
      initAdminActions(target);
      initContractMonitor(target);
      return true;
    } catch (err) {
      console.warn('Silent refresh failed, keeping current content.', err);
      return false;
    } finally {
      setRefreshingVisual(false);
      refreshInFlight = false;
    }
  }

  document.addEventListener('click', (e) => {
    const toggleBtn = e.target.closest('#auto-refresh-toggle, #auto-refresh-toggle-top');
    if (!toggleBtn) return;
    e.preventDefault();
    refreshEnabled = !refreshEnabled;
    localStorage.setItem(STORAGE_KEY, refreshEnabled ? 'on' : 'off');
    countdown = refreshSeconds;
    updateToggleButtons();
    updateCountdownChip();
  });

  document.addEventListener('keydown', (e) => {
    const activeEl = document.activeElement;
    const isTyping = activeEl &&
      (activeEl.tagName === 'INPUT' ||
       activeEl.tagName === 'TEXTAREA' ||
       activeEl.isContentEditable);
    if (isTyping) return;
    if (e.key.toLowerCase() === 'r' && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      countdown = refreshSeconds;
      updateCountdownChip();
      void silentRefresh();
    }
  });

  const refreshTick = setInterval(async () => {
    if (!refreshEnabled) {
      countdown = refreshSeconds;
      updateCountdownChip();
      return;
    }
    if (refreshInFlight) return;

    countdown -= 1;
    if (countdown < 0) countdown = 0;
    updateCountdownChip();

    if (countdown <= 0) {
      countdown = refreshSeconds;
      updateCountdownChip();
      await silentRefresh();
    }
  }, 1000);

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      countdown = Math.min(countdown, 5);
      updateCountdownChip();
    }
  });

  updateToggleButtons();
  updateCountdownChip();

  const initialTarget = document.getElementById(REFRESH_TARGET_ID) || document;
  initAgeTickers(initialTarget);
  initCharts(initialTarget);
  initChartSwitchers(initialTarget);
  initAdminActions(initialTarget);
  initContractMonitor(initialTarget);
  initSidebarToggle();

  const initialMode = document.querySelector('.mode-switch')?.dataset.executionMode;
  if (initialMode) {
    updateExecutionModeButtons(initialMode);
  }

  const sessionChip = document.getElementById('session-chip');
  const accountDrop = document.getElementById('account-dropdown');
  if (sessionChip && accountDrop) {
    sessionChip.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = accountDrop.style.display !== 'none';
      accountDrop.style.display = open ? 'none' : 'block';
      sessionChip.classList.toggle('open', !open);
    });
    document.addEventListener('click', () => {
      accountDrop.style.display = 'none';
      sessionChip.classList.remove('open');
    });
  }

  window.addEventListener('beforeunload', () => {
    clearInterval(refreshTick);
    clearAgeTickers();
  });
})();
