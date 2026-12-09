/**
 * TVMcpUI — Renderizador compartido de widgets MCP-UI interactivos
 * para el Asistente IA (vista completa y chat flotante).
 */
(function (global) {
  'use strict';

  var chartJsPromise = null;
  var stylesInjected = false;

  function injectStyles() {
    if (stylesInjected) return;
    stylesInjected = true;
    var css = [
      '.tv-mcp-card {',
      '  margin: 8px 0 10px;',
      '  padding: 12px 14px;',
      '  border-radius: 14px;',
      '  background: var(--tv-surface);',
      '  border: 1px solid var(--tv-border);',
      '  color: var(--tv-text);',
      '}',
      '.tv-mcp-head {',
      '  display: flex;',
      '  align-items: center;',
      '  justify-content: space-between;',
      '  gap: 8px;',
      '  flex-wrap: wrap;',
      '  margin-bottom: 10px;',
      '}',
      '.tv-mcp-title {',
      '  font-size: 0.85rem;',
      '  font-weight: 700;',
      '  display: flex;',
      '  align-items: center;',
      '  gap: 6px;',
      '}',
      '.tv-mcp-badge {',
      '  font-size: 0.68rem;',
      '  font-weight: 600;',
      '  padding: 2px 8px;',
      '  border-radius: 999px;',
      '  background: var(--tv-emerald-dark);',
      '  color: var(--tv-emerald);',
      '  border: 1px solid rgba(101, 183, 65, 0.35);',
      '}',
      '.tv-mcp-toggle {',
      '  display: inline-flex;',
      '  border: 1px solid var(--tv-border);',
      '  border-radius: 8px;',
      '  overflow: hidden;',
      '  background: var(--tv-surface-subtle);',
      '}',
      '.tv-mcp-toggle button {',
      '  border: none;',
      '  background: transparent;',
      '  color: var(--tv-text-muted);',
      '  font-size: 0.7rem;',
      '  font-weight: 600;',
      '  padding: 3px 9px;',
      '  cursor: pointer;',
      '}',
      '.tv-mcp-toggle button.active {',
      '  background: var(--tv-primary);',
      '  color: #ffffff;',
      '}',
      '.tv-mcp-kpis {',
      '  display: grid;',
      '  grid-template-columns: repeat(auto-fit, minmax(105px, 1fr));',
      '  gap: 8px;',
      '  margin-bottom: 10px;',
      '}',
      '.tv-mcp-kpi {',
      '  padding: 7px 9px;',
      '  border-radius: 10px;',
      '  background: var(--tv-surface-subtle);',
      '  border: 1px solid var(--tv-border);',
      '}',
      '.tv-mcp-kpi-label {',
      '  font-size: 0.67rem;',
      '  font-weight: 600;',
      '  color: var(--tv-text-muted);',
      '  text-transform: uppercase;',
      '}',
      '.tv-mcp-kpi-val {',
      '  font-size: 0.88rem;',
      '  font-weight: 700;',
      '  color: var(--tv-text);',
      '  font-variant-numeric: tabular-nums;',
      '}',
      '.tv-mcp-chart-wrap {',
      '  position: relative;',
      '  height: 205px;',
      '  width: 100%;',
      '  margin-bottom: 10px;',
      '}',
      '.tv-mcp-conv {',
      '  display: flex;',
      '  align-items: center;',
      '  gap: 6px;',
      '  flex-wrap: wrap;',
      '  padding-top: 8px;',
      '  border-top: 1px solid var(--tv-border);',
      '  font-size: 0.76rem;',
      '}',
      '.tv-mcp-conv input, .tv-mcp-conv select {',
      '  background: var(--tv-surface-subtle);',
      '  color: var(--tv-text);',
      '  border: 1px solid var(--tv-border);',
      '  border-radius: 8px;',
      '  padding: 4px 8px;',
      '  font-size: 0.76rem;',
      '}',
      '.tv-mcp-conv input { width: 92px; }',
      '.tv-mcp-conv-res {',
      '  margin-left: auto;',
      '  font-weight: 700;',
      '  color: var(--tv-emerald);',
      '  font-variant-numeric: tabular-nums;',
      '}',
    ].join('\n');
    var style = document.createElement('style');
    style.textContent = css;
    document.head.appendChild(style);
  }

  function ensureChartJs() {
    if (global.Chart) return Promise.resolve(true);
    if (chartJsPromise) return chartJsPromise;
    chartJsPromise = new Promise(function (resolve) {
      var s = document.createElement('script');
      s.src = 'https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js';
      s.onload = function () { resolve(Boolean(global.Chart)); };
      s.onerror = function () { resolve(false); };
      document.head.appendChild(s);
    });
    return chartJsPromise;
  }

  function fmtBs(n) {
    var num = Number(n) || 0;
    return 'Bs. ' + num.toLocaleString('es-VE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function cssVar(name, fallback) {
    var val = getComputedStyle(document.documentElement).getPropertyValue(name);
    return (val && val.trim()) || fallback;
  }

  function renderBcvChartCard(container, w) {
    injectStyles();
    var rates = w.rates || {};
    var chartData = w.chart || { labels: [], values: [] };
    var hist = w.history || { labels: [], values: [] };
    var hasHist = Array.isArray(hist.values) && hist.values.length >= 2;
    var daysLabel = w.days || (hist.values ? hist.values.length : 15);
    var defaultMode = (w.default_mode && (w.default_mode !== 'line' || hasHist))
      ? w.default_mode
      : (hasHist ? 'line' : 'bar');

    var card = document.createElement('div');
    card.className = 'tv-mcp-card';

    var varTxt = rates.variacion_15d_pct
      ? ((rates.variacion_15d_pct >= 0 ? '+' : '') + rates.variacion_15d_pct + '% (' + daysLabel + 'd)')
      : (rates.brecha_eur_usd_pct ? ('+' + rates.brecha_eur_usd_pct + '% EUR/USD') : '');

    card.innerHTML =
      '<div class="tv-mcp-head">' +
        '<div class="tv-mcp-title">' +
          '<i class="bi bi-graph-up-arrow" style="color: var(--tv-emerald);"></i>' +
          '<span>' + (w.title || 'Tasas Oficiales BCV') + '</span>' +
          '<span class="tv-mcp-badge">' + (w.fecha || 'BCV') + '</span>' +
        '</div>' +
        '<div class="tv-mcp-toggle">' +
          (hasHist ? '<button type="button" class="' + (defaultMode === 'line' ? 'active' : '') + '" data-chart-type="line">Histórico ' + daysLabel + 'd</button>' : '') +
          '<button type="button" class="' + (defaultMode === 'bar' ? 'active' : '') + '" data-chart-type="bar">Divisas</button>' +
          '<button type="button" class="' + (defaultMode === 'doughnut' ? 'active' : '') + '" data-chart-type="doughnut">Dona</button>' +
        '</div>' +
      '</div>' +
      '<div class="tv-mcp-kpis">' +
        '<div class="tv-mcp-kpi"><div class="tv-mcp-kpi-label">USD (1 $)</div><div class="tv-mcp-kpi-val">' + fmtBs(rates.usd) + '</div></div>' +
        '<div class="tv-mcp-kpi"><div class="tv-mcp-kpi-label">EUR (1 €)</div><div class="tv-mcp-kpi-val">' + fmtBs(rates.eur) + '</div></div>' +
        '<div class="tv-mcp-kpi"><div class="tv-mcp-kpi-label">1.000 COP</div><div class="tv-mcp-kpi-val">' + fmtBs(rates.cop_1000) + '</div></div>' +
        (varTxt ? '<div class="tv-mcp-kpi"><div class="tv-mcp-kpi-label">Variación</div><div class="tv-mcp-kpi-val">' + varTxt + '</div></div>' : '') +
      '</div>' +
      '<div class="tv-mcp-chart-wrap"><canvas></canvas></div>' +
      '<div class="tv-mcp-conv">' +
        '<span style="color: var(--tv-text-muted); font-weight: 600;">Conversor:</span>' +
        '<input type="number" step="any" min="0" value="100" aria-label="Monto">' +
        '<select aria-label="Moneda">' +
          '<option value="usd">USD</option>' +
          '<option value="eur">EUR</option>' +
          '<option value="cop">COP</option>' +
        '</select>' +
        '<span class="tv-mcp-conv-res">= ' + fmtBs((rates.usd || 0) * 100) + '</span>' +
      '</div>';

    container.appendChild(card);

    var amtInput = card.querySelector('.tv-mcp-conv input');
    var curSelect = card.querySelector('.tv-mcp-conv select');
    var resSpan = card.querySelector('.tv-mcp-conv-res');
    function updateConv() {
      var amt = parseFloat(amtInput.value) || 0;
      var cur = curSelect.value;
      var rate = cur === 'usd' ? (rates.usd || 0) : (cur === 'eur' ? (rates.eur || 0) : (rates.cop || 0));
      resSpan.textContent = '= ' + fmtBs(amt * rate);
    }
    amtInput.addEventListener('input', updateConv);
    curSelect.addEventListener('change', updateConv);

    var canvas = card.querySelector('canvas');
    var chartInstance = null;

    function drawChart(kind) {
      ensureChartJs().then(function (ok) {
        if (!ok) {
          card.querySelector('.tv-mcp-chart-wrap').innerHTML =
            '<div class="small text-muted p-2">No se pudo cargar la librería gráfica en este momento.</div>';
          return;
        }
        if (chartInstance) chartInstance.destroy();
        var textColor = cssVar('--tv-text', '#0C0B4E');
        var mutedColor = cssVar('--tv-text-muted', '#646782');
        var borderColor = cssVar('--tv-border', '#E4E6F1');
        var palette = ['#4A4EC4', '#65B741', '#F6A623'];

        var labels = kind === 'line' ? hist.labels : (chartData.labels || []);
        var values = kind === 'line' ? hist.values : (chartData.values || []);

        var dataset = kind === 'line'
          ? {
              label: 'USD Oficial BCV (Bs.)',
              data: values,
              borderColor: '#65B741',
              backgroundColor: 'rgba(101, 183, 65, 0.16)',
              borderWidth: 2.5,
              pointRadius: 3,
              pointHoverRadius: 5,
              fill: true,
              tension: 0.28,
            }
          : {
              label: 'Equivalente en Bs.',
              data: values,
              backgroundColor: kind === 'bar'
                ? ['rgba(74, 78, 196, 0.85)', 'rgba(101, 183, 65, 0.85)', 'rgba(246, 166, 35, 0.85)']
                : palette,
              borderColor: palette,
              borderWidth: 1.5,
              borderRadius: kind === 'bar' ? 8 : 0,
            };

        chartInstance = new global.Chart(canvas.getContext('2d'), {
          type: kind,
          data: { labels: labels, datasets: [dataset] },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: {
                display: kind === 'doughnut',
                position: 'bottom',
                labels: { color: textColor, font: { size: 11 } },
              },
              tooltip: {
                callbacks: {
                  label: function (ctx) {
                    var val = kind === 'doughnut' ? ctx.parsed : ctx.parsed.y;
                    return ' ' + fmtBs(val);
                  },
                },
              },
            },
            scales: kind === 'doughnut' ? {} : {
              x: { ticks: { color: textColor, font: { size: 10, weight: '600' }, maxRotation: 0 }, grid: { display: false } },
              y: {
                beginAtZero: kind === 'bar',
                ticks: { color: mutedColor, font: { size: 10 }, callback: function (v) { return 'Bs. ' + v; } },
                grid: { color: borderColor },
              },
            },
          },
        });
      });
    }

    drawChart(defaultMode);

    card.querySelectorAll('.tv-mcp-toggle button').forEach(function (btn) {
      btn.addEventListener('click', function () {
        card.querySelectorAll('.tv-mcp-toggle button').forEach(function (b) { b.classList.remove('active'); });
        btn.classList.add('active');
        drawChart(btn.getAttribute('data-chart-type') || 'bar');
      });
    });
  }

  function renderWidgets(container, widgets) {
    if (!container || !Array.isArray(widgets) || !widgets.length) return;
    widgets.forEach(function (w) {
      if (w && w.type === 'bcv_rates_chart') {
        renderBcvChartCard(container, w);
      }
    });
  }

  global.TVMcpUI = { renderWidgets: renderWidgets };
})(window);
