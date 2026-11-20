"use client";

import { useEffect, useMemo, useState } from "react";
import { formatDate, formatINR } from "@/lib/api";
import StaleBadge from "@/components/StaleBadge";

const W = 720;
const H = 300;
const PAD = { top: 16, right: 16, bottom: 28, left: 56 };

function niceTicks(min, max, count = 4) {
  const span = max - min || 1;
  const step = Math.pow(10, Math.floor(Math.log10(span / count)));
  const err = (count * step) / span;
  if (err >= 7.5) step *= 10;
  else if (err >= 3.5) step *= 5;
  else if (err >= 1.5) step *= 2;
  const ticks = [];
  for (let v = Math.ceil(min / step) * step; v <= max; v += step) ticks.push(v);
  return ticks;
}

export default function ForecastClient({ commodities, mandis, defaultCommodity, defaultMandi }) {
  const [commodity, setCommodity] = useState(defaultCommodity);
  const [mandi, setMandi] = useState(defaultMandi);
  const [state, setState] = useState({
    loading: false,
    error: null,
    history: [],
    forecast: null,
  });

  useEffect(() => {
    let alive = true;
    async function load() {
      if (!commodity || !mandi) return;
      setState((s) => ({ ...s, loading: true, error: null }));
      try {
        const today = new Date().toISOString().slice(0, 10);
        const monthAgo = new Date(Date.now() - 30 * 86400000).toISOString().slice(0, 10);
        const hPath = `/api/v1/prices/history?${new URLSearchParams({
          commodity,
          mandi,
          from: monthAgo,
          to: today,
        })}`;
        const fPath = `/api/v1/forecasts?${new URLSearchParams({ commodity, mandi, days: "14" })}`;

        const [hRes, fRes] = await Promise.all([
          fetch(`/api/proxy?path=${encodeURIComponent(hPath)}`),
          fetch(`/api/proxy?path=${encodeURIComponent(fPath)}`),
        ]);
        const hBody = await hRes.json();
        const fBody = await fRes.json();
        if (!hRes.ok) throw new Error(hBody && hBody.error ? hBody.error.message : "History failed");
        if (!fRes.ok && fRes.status !== 404) {
          throw new Error(fBody && fBody.error ? fBody.error.message : "Forecast failed");
        }
        if (alive) {
          setState({
            loading: false,
            error: null,
            history: hBody.series || [],
            forecast: fRes.ok ? fBody : null,
          });
        }
      } catch (e) {
        if (alive) setState({ loading: false, error: e.message || "Service unavailable", history: [], forecast: null });
      }
    }
    load();
    return () => {
      alive = false;
    };
  }, [commodity, mandi]);

  const chart = useMemo(() => {
    const { history, forecast } = state;
    if (!forecast || forecast.forecasts.length === 0) return null;
    const fc = forecast.forecasts;
    const pts = [
      ...history.map((r) => ({ date: r.arrival_date, value: Number(r.modal_price) })),
      ...fc.map((r) => ({ date: r.forecast_for_date, value: Number(r.forecast_price) })),
    ];
    const values = [
      ...history.map((r) => Number(r.modal_price)),
      ...fc.flatMap((r) => [Number(r.ci_low), Number(r.ci_high)]),
    ];
    const dates = pts.map((p) => p.date).sort();
    const minD = new Date(`${dates[0]}T00:00:00`).getTime();
    const maxD = new Date(`${dates[dates.length - 1]}T00:00:00`).getTime();
    let minV = Math.min(...values);
    let maxV = Math.max(...values);
    const padV = (maxV - minV) * 0.08 || 10;
    minV -= padV;
    maxV += padV;
    const x = (date) =>
      PAD.left +
      ((new Date(`${date}T00:00:00`).getTime() - minD) / Math.max(maxD - minD, 1)) *
        (W - PAD.left - PAD.right);
    const y = (v) =>
      PAD.top + (1 - (v - minV) / Math.max(maxV - minV, 1)) * (H - PAD.top - PAD.bottom);
    const line = (arr) =>
      arr.map((p, i) => `${i === 0 ? "M" : "L"}${x(p.date).toFixed(1)},${y(Number(p.value)).toFixed(1)}`).join(" ");
    const band =
      `M${x(fc[0].forecast_for_date).toFixed(1)},${y(Number(fc[0].ci_high)).toFixed(1)} ` +
      fc.map((r) => `L${x(r.forecast_for_date).toFixed(1)},${y(Number(r.ci_high)).toFixed(1)}`).join(" ") +
      " " +
      fc
        .slice()
        .reverse()
        .map((r) => `L${x(r.forecast_for_date).toFixed(1)},${y(Number(r.ci_low)).toFixed(1)}`)
        .join(" ") +
      " Z";
    const lastHistory = history.length ? history[history.length - 1] : null;
    return {
      x, y, minV, maxV,
      actualPath: history.length ? line(history.map((r) => ({ date: r.arrival_date, value: r.modal_price }))) : null,
      forecastPath: line(
        (lastHistory
          ? [{ date: lastHistory.arrival_date, value: lastHistory.modal_price }, ...fc]
          : fc
        ).map((r) => ({ date: r.date || r.forecast_for_date, value: r.value || r.forecast_price })),
      ),
      bandPath: band,
      yTicks: niceTicks(minV, maxV),
      dates: fc.map((r) => r.forecast_for_date),
    };
  }, [state]);

  const fc = state.forecast ? state.forecast.forecasts : [];

  return (
    <div className="card">
      <h2>Forecast vs actual</h2>
      <div className="controls">
        <label>
          Commodity
          <input
            list="fc-commodity-list"
            value={commodity}
            onChange={(e) => setCommodity(e.target.value)}
          />
          <datalist id="fc-commodity-list">
            {commodities.map((c) => (
              <option key={c} value={c} />
            ))}
          </datalist>
        </label>
        <label>
          Mandi
          <input list="fc-mandi-list" value={mandi} onChange={(e) => setMandi(e.target.value)} />
          <datalist id="fc-mandi-list">
            {mandis.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </label>
      </div>

      {state.loading && <p className="empty">Loading…</p>}
      {state.error && <p className="error">{state.error}</p>}
      {!state.loading && !state.error && !state.forecast && (
        <p className="empty">No forecast exists for this commodity-mandi pair yet.</p>
      )}

      {state.forecast && (
        <>
          <p className="subtitle">
            {state.forecast.stale ? (
              <StaleBadge stale />
            ) : (
              <StaleBadge stale={false} />
            )}{" "}
            Generated {formatDate(state.forecast.generated_at)} · model{" "}
            {state.forecast.model} · shown accuracy{" "}
            {state.forecast.historical_accuracy != null
              ? `${(state.forecast.historical_accuracy * 100).toFixed(1)}% within tolerance`
              : "not yet measured"}
          </p>

          {chart && (
            <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Forecast chart with confidence band">
              {chart.yTicks.map((t) => (
                <g key={t}>
                  <line className="axis" x1={PAD.left} x2={W - PAD.right} y1={chart.y(t)} y2={chart.y(t)} />
                  <text x={PAD.left - 6} y={chart.y(t) + 3} textAnchor="end">
                    {Math.round(t).toLocaleString("en-IN")}
                  </text>
                </g>
              ))}
              <path className="band" d={chart.bandPath} />
              {chart.actualPath && <path className="actual" d={chart.actualPath} />}
              <path className="forecast" d={chart.forecastPath} />
              <text x={PAD.left} y={H - 8}>
                last 30 days reported → {chart.dates[0]} to {chart.dates[chart.dates.length - 1]} forecast
              </text>
            </svg>
          )}

          <table>
            <thead>
              <tr>
                <th>Forecast for date</th>
                <th className="num">Forecast (₹/q)</th>
                <th className="num">CI low</th>
                <th className="num">CI high</th>
                <th>Horizon</th>
              </tr>
            </thead>
            <tbody>
              {fc.map((r) => (
                <tr key={r.forecast_for_date}>
                  <td>{formatDate(r.forecast_for_date)}</td>
                  <td className="num spark">{formatINR(r.forecast_price)}</td>
                  <td className="num">{formatINR(r.ci_low)}</td>
                  <td className="num">{formatINR(r.ci_high)}</td>
                  <td>{r.horizon_days} d</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
