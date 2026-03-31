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
    Chart.defaults.plugins.legend.labels.boxWidth = 10;
    Chart.defaults.plugins.legend.labels.padding = 16;
    Chart.defaults.plugins.legend.labels.color = PALETTE.text;
    Chart.defaults.plugins.legend.position = 'bottom';

    window.__r75ChartDefaultsApplied = true;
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
