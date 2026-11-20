"use client";

import { useEffect, useState } from "react";

function toISO(d) {
  return d.toISOString().slice(0, 10);
}

export default function PricesClient({ commodities, mandis, defaultCommodity, defaultMandi }) {
  const today = toISO(new Date());
  const monthAgo = toISO(new Date(Date.now() - 30 * 86400000));

  const [commodity, setCommodity] = useState(defaultCommodity);
  const [mandi, setMandi] = useState(defaultMandi);
  const [from, setFrom] = useState(monthAgo);
  const [to, setTo] = useState(today);
  const [state, setState] = useState({ loading: false, error: null, series: [] });

  useEffect(() => {
    let alive = true;
    async function load() {
      if (!commodity || !mandi || !from || !to) return;
      setState((s) => ({ ...s, loading: true, error: null }));
      try {
        const params = new URLSearchParams({ commodity, mandi, from, to });
        const path = `/api/v1/prices/history?${params.toString()}`;
        const res = await fetch(`/api/proxy?path=${encodeURIComponent(path)}`);
        const body = await res.json();
        if (!res.ok) {
          throw new Error(body && body.error ? body.error.message : "Request failed");
        }
        if (alive) setState({ loading: false, error: null, series: body.series || [] });
      } catch (e) {
        if (alive) setState({ loading: false, error: e.message || "Service unavailable", series: [] });
      }
    }
    load();
    return () => {
      alive = false;
    };
  }, [commodity, mandi, from, to]);

  const series = state.series;

  return (
    <div className="card">
      <h2>Historical modal price</h2>
      <div className="controls">
        <label>
          Commodity
          <input
            list="commodity-list"
            value={commodity}
            onChange={(e) => setCommodity(e.target.value)}
            placeholder="onion"
          />
          <datalist id="commodity-list">
            {commodities.map((c) => (
              <option key={c} value={c} />
            ))}
          </datalist>
        </label>
        <label>
          Mandi
          <input
            list="mandi-list"
            value={mandi}
            onChange={(e) => setMandi(e.target.value)}
            placeholder="mandi"
          />
          <datalist id="mandi-list">
            {mandis.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </label>
        <label>
          From
          <input type="date" value={from} max={today} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label>
          To
          <input type="date" value={to} max={today} onChange={(e) => setTo(e.target.value)} />
        </label>
      </div>
      {state.loading && <p className="empty">Loading…</p>}
      {state.error && <p className="error">{state.error}</p>}
      {!state.loading && !state.error && series.length === 0 && (
        <p className="empty">No reported prices for this selection in the chosen range.</p>
      )}
      {series.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Arrival date</th>
              <th className="num">Min (₹/q)</th>
              <th className="num">Modal (₹/q)</th>
              <th className="num">Max (₹/q)</th>
            </tr>
          </thead>
          <tbody>
            {series
              .slice()
              .reverse()
              .map((r) => (
                <tr key={r.arrival_date}>
                  <td>{r.arrival_date}</td>
                  <td className="num">{r.min_price ?? "—"}</td>
                  <td className="num spark">{r.modal_price ?? "—"}</td>
                  <td className="num">{r.max_price ?? "—"}</td>
                </tr>
              ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
