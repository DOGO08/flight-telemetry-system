/* Chart helpers shared by the dashboard, flight detail and comparison pages. */
(function () {
  const PALETTE = ['#1f77b4', '#d62728', '#2ca02c', '#ff7f0e', '#9467bd', '#8c564b', '#e377c2', '#17becf', '#bcbd22', '#7f7f7f'];
  const AXES = ['y', 'y1', 'y2'];

  window.FT = {
    palette: PALETTE,
    color(i) { return PALETTE[i % PALETTE.length]; },

    /** Fetch JSON with same-origin credentials. */
    async getJSON(url) {
      const r = await fetch(url, { credentials: 'same-origin' });
      if (!r.ok) throw new Error('Request failed: ' + r.status);
      return r.json();
    },

    /** Base options for a time-series line chart. */
    lineOptions({ timeAxis = true, xTitle = '', yTitle = '' } = {}) {
      return {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        parsing: false,
        normalized: true,
        interaction: { mode: 'nearest', axis: 'x', intersect: false },
        plugins: {
          legend: { position: 'top' },
          decimation: { enabled: true, algorithm: 'lttb', samples: 1000 },
          tooltip: {
            callbacks: {
              label(ctx) {
                // Normalised series keep the real value in `raw` so tooltips always show true units.
                const v = ctx.raw && ctx.raw.raw !== undefined ? ctx.raw.raw : ctx.parsed.y;
                const unit = ctx.dataset.unit ? ' ' + ctx.dataset.unit : '';
                return ctx.dataset.label + ': ' + Number(v).toLocaleString(undefined, { maximumFractionDigits: 4 }) + unit;
              }
            }
          },
        },
        scales: {
          x: timeAxis
            ? { type: 'time', time: { tooltipFormat: 'HH:mm:ss', displayFormats: { second: 'HH:mm:ss', minute: 'HH:mm', hour: 'HH:mm' } }, title: { display: !!xTitle, text: xTitle } }
            : { type: 'linear', title: { display: !!xTitle, text: xTitle } },
          y: { position: 'left', title: { display: !!yTitle, text: yTitle } },
        },
        elements: { point: { radius: 0 }, line: { borderWidth: 1.5, tension: 0 } },
      };
    },

    /**
     * Turn API series into Chart.js datasets.
     * - Default: one y-axis per distinct unit (up to 3; further units share the last axis).
     * - normalize: every series is scaled to 0..1 on a single axis so signals with very different
     *   magnitudes (e.g. 93 000 Pa vs 15 °C) stay readable. Tooltips still show real values.
     */
    datasetsFromSeries(series, timeAxis, { normalize = false } = {}) {
      const units = [];
      series.forEach(s => { const u = s.unit || ''; if (!units.includes(u)) units.push(u); });
      return series.map((s, i) => {
        const u = s.unit || '';
        let pts = s.data.map(p => ({ x: timeAxis ? new Date(p.x).getTime() : p.x, y: p.y }));
        if (normalize) {
          let lo = Infinity, hi = -Infinity;
          pts.forEach(p => { if (p.y < lo) lo = p.y; if (p.y > hi) hi = p.y; });
          const range = hi - lo || 1;
          pts = pts.map(p => ({ x: p.x, y: (p.y - lo) / range, raw: p.y }));
        }
        return {
          label: u ? `${s.label} (${u})` : s.label,
          unit: u,
          axisUnit: u,
          data: pts,
          borderColor: FT.color(i),
          backgroundColor: FT.color(i),
          yAxisID: normalize ? 'y' : AXES[Math.min(units.indexOf(u), AXES.length - 1)],
        };
      });
    },

    /** Configure the y-axes that the datasets actually use and label each with its unit(s). */
    applyAxes(options, datasets, normalize = false) {
      delete options.scales.y1;
      delete options.scales.y2;
      if (normalize) {
        options.scales.y.title = { display: true, text: 'Normalized (0 = series min, 1 = series max)' };
        return options;
      }
      const byAxis = {};
      datasets.forEach(d => { (byAxis[d.yAxisID] = byAxis[d.yAxisID] || new Set()).add(d.axisUnit); });
      AXES.forEach(id => {
        if (!byAxis[id]) return;
        if (!options.scales[id]) options.scales[id] = { position: 'right', grid: { drawOnChartArea: false } };
        options.scales[id].title = { display: true, text: [...byAxis[id]].map(u => u || 'value').join(' / ') };
      });
      return options;
    },
  };
})();
