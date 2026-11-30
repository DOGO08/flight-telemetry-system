/* Chart helpers shared by the dashboard, flight detail and comparison pages. */
(function () {
  const PALETTE = ['#1f77b4', '#d62728', '#2ca02c', '#ff7f0e', '#9467bd', '#8c564b', '#e377c2', '#17becf', '#bcbd22', '#7f7f7f'];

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
                const unit = ctx.dataset.unit ? ' ' + ctx.dataset.unit : '';
                return ctx.dataset.label + ': ' + Number(ctx.parsed.y).toLocaleString(undefined, { maximumFractionDigits: 4 }) + unit;
              }
            }
          },
        },
        scales: {
          x: timeAxis
            ? { type: 'time', time: { tooltipFormat: 'HH:mm:ss', displayFormats: { second: 'HH:mm:ss', minute: 'HH:mm', hour: 'HH:mm' } }, title: { display: !!xTitle, text: xTitle } }
            : { type: 'linear', title: { display: !!xTitle, text: xTitle } },
          y: { title: { display: !!yTitle, text: yTitle } },
        },
        elements: { point: { radius: 0 }, line: { borderWidth: 1.5, tension: 0 } },
      };
    },

    /** Turn API series into Chart.js datasets. Multiple y-axes are used when units differ. */
    datasetsFromSeries(series, timeAxis) {
      const units = [...new Set(series.map(s => s.unit || ''))];
      return series.map((s, i) => ({
        label: s.unit ? `${s.label} (${s.unit})` : s.label,
        unit: s.unit,
        data: timeAxis ? s.data.map(p => ({ x: new Date(p.x).getTime(), y: p.y })) : s.data,
        borderColor: FT.color(i),
        backgroundColor: FT.color(i),
        yAxisID: units.length > 1 && units.length <= 2 ? (units.indexOf(s.unit || '') === 0 ? 'y' : 'y1') : 'y',
      }));
    },

    /** Add a second y-axis when datasets reference it. */
    applyAxes(options, datasets) {
      if (datasets.some(d => d.yAxisID === 'y1')) {
        options.scales.y1 = { position: 'right', grid: { drawOnChartArea: false } };
      } else {
        delete options.scales.y1;
      }
      return options;
    },
  };
})();
