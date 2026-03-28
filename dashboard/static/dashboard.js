(function () {
  const storageKey = "r75-dashboard-auto-refresh";
  const body = document.body;
  const refreshSeconds = Number(body.dataset.refreshSeconds || 30);
  const toggle = document.getElementById("auto-refresh-toggle");
  const countdownNode = document.getElementById("refresh-countdown");
  let enabled = localStorage.getItem(storageKey) !== "off";
  let remaining = refreshSeconds;
  const monoFamily = "IBM Plex Mono";

  function isCircularChart(type) {
    return type === "doughnut" || type === "pie" || type === "polarArea";
  }

  function syncToggle() {
    if (!toggle) return;
    toggle.textContent = enabled ? "Auto refresh on" : "Auto refresh off";
  }

  if (toggle) {
    syncToggle();
    toggle.addEventListener("click", function () {
      enabled = !enabled;
      localStorage.setItem(storageKey, enabled ? "on" : "off");
      remaining = refreshSeconds;
      syncToggle();
      if (countdownNode) countdownNode.textContent = String(remaining);
    });
  }

  window.setInterval(function () {
    if (!enabled) return;
    remaining -= 1;
    if (remaining <= 0) {
      window.location.reload();
      return;
    }
    if (countdownNode) countdownNode.textContent = String(remaining);
  }, 1000);

  document.querySelectorAll("script[data-chart-for]").forEach(function (node) {
    const canvasId = node.getAttribute("data-chart-for");
    const canvas = document.getElementById(canvasId);
    if (!canvas || !window.Chart) return;
    try {
      const payload = JSON.parse(node.textContent || "{}");
      const ctx = canvas.getContext("2d");
      const chartType = payload.type || "bar";
      const options = {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: "index",
          intersect: false,
        },
        plugins: {
          legend: {
            labels: {
              color: "#f5f7fb",
              font: { family: monoFamily },
              usePointStyle: true,
              padding: 16,
            },
          },
          tooltip: {
            backgroundColor: "rgba(5, 13, 24, 0.95)",
            borderColor: "rgba(77, 214, 194, 0.2)",
            borderWidth: 1,
            titleColor: "#f5f7fb",
            bodyColor: "#dce8f7",
            padding: 12,
            titleFont: { family: monoFamily },
            bodyFont: { family: monoFamily },
          },
        },
      };

      if (isCircularChart(chartType)) {
        options.cutout = chartType === "doughnut" ? "62%" : undefined;
      } else {
        options.scales = {
          x: {
            ticks: { color: "#9eb0c8", font: { family: monoFamily } },
            grid: { color: "rgba(255,255,255,0.06)" },
          },
          y: {
            beginAtZero: true,
            ticks: { color: "#9eb0c8", font: { family: monoFamily } },
            grid: { color: "rgba(255,255,255,0.06)" },
          },
        };
      }

      if (payload.options && typeof payload.options === "object") {
        Object.assign(options, payload.options);
        if (payload.options.plugins) {
          options.plugins = Object.assign({}, options.plugins, payload.options.plugins);
        }
        if (payload.options.scales) {
          options.scales = Object.assign({}, options.scales || {}, payload.options.scales);
        }
      }

      new Chart(ctx, {
        type: chartType,
        data: {
          labels: payload.labels || [],
          datasets: payload.datasets || [],
        },
        options: options,
      });
    } catch (error) {
      console.error("Could not render chart", canvasId, error);
    }
  });
})();
