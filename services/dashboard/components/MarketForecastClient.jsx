"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { formatINR, formatDate } from "@/lib/api";

const RADII = [25, 50, 75, 100];
const HORIZONS = [7, 14, 30];

const KN = {
  best: "ಹತ್ತಿರದ ಅತ್ಯುತ್ತಮ ಬೆಲೆ",
  nearby: "ಹತ್ತಿರದ ಮಾರುಕಟ್ಟೆಗಳು",
  forecast: "ಬೆಲೆಯ ಮುನ್ನೋಟ",
  useLocation: "ನನ್ನ ಸ್ಥಳವನ್ನು ಬಳಸಿ",
  distance: "ದೂರ",
  noData: "ದತ್ತಾಂಶವಿಲ್ಲ",
};

const SCOPE_LABEL = {
  "mandi-specific": "Mandi-specific forecast",
  "nearby-market-blended": "Nearby-market blended forecast",
  "district-level": "District-level forecast",
  no_data: "No forecast available",
};

function freshnessBadge(f) {
  const map = {
    fresh: { cls: "ok", label: "Updated" },
    recent: { cls: "stale", label: "A few days old" },
    stale: { cls: "stale", label: "Old data" },
    no_data: { cls: "", label: "No data" },
  };
  const v = map[f] || map.no_data;
  return <span className={`badge ${v.cls}`}>{v.label}</span>;
}

function useCascade() {
  const [states, setStates] = useState([]);
  const [districts, setDistricts] = useState([]);
  const [mandis, setMandis] = useState([]);
  const [state, setState] = useState("");
  const [district, setDistrict] = useState("");
  const [mandi, setMandi] = useState("");

  useEffect(() => {
    fetch("/api/proxy?path=%2Fapi%2Fv1%2Fgeo%2Fcascade")
      .then((r) => r.json())
      .then((b) => setStates((b.states || []).map((s) => s.state)))
      .catch(() => setStates([]));
  }, []);

  useEffect(() => {
    setDistricts([]);
    setMandis([]);
    setDistrict("");
    setMandi("");
    if (!state) return;
    fetch(`/api/proxy?path=${encodeURIComponent(`/api/v1/geo/cascade?state=${encodeURIComponent(state)}`)}`)
      .then((r) => r.json())
      .then((b) => setDistricts((b.districts || []).map((d) => d.district)))
      .catch(() => setDistricts([]));
  }, [state]);

  useEffect(() => {
    setMandis([]);
    setMandi("");
    if (!state || !district) return;
    fetch(`/api/proxy?path=${encodeURIComponent(`/api/v1/geo/cascade?state=${encodeURIComponent(state)}&district=${encodeURIComponent(district)}`)}`)
      .then((r) => r.json())
      .then((b) => setMandis(b.mandis || []))
      .catch(() => setMandis([]));
  }, [state, district]);

  return { states, districts, mandis, state, setState, district, setDistrict, mandi, setMandi };
}

function ForecastChart({ rows }) {
  if (!rows || rows.length === 0) return null;
  const W = 720;
  const H = 260;
  const pad = { t: 14, r: 14, b: 26, l: 52 };
  const pts = rows.map((r, i) => ({ ...r, i }));
  const ys = pts.flatMap((p) => [p.ci_low ?? p.price, p.ci_high ?? p.price, p.price]);
  const yMin = Math.min(...ys) * 0.97;
  const yMax = Math.max(...ys) * 1.03;
  const x = (i) => pad.l + (i * (W - pad.l - pad.r)) / Math.max(pts.length - 1, 1);
  const y = (v) => pad.t + (1 - (v - yMin) / (yMax - yMin || 1)) * (H - pad.t - pad.b);
  const line = pts.map((p) => `${x(p.i)},${y(p.price)}`).join(" ");
  const bandPts = pts.filter((p) => p.ci_low != null && p.ci_high != null);
  const band = bandPts.length > 1
    ? bandPts.map((p) => `${x(p.i)},${y(p.ci_high)}`).join(" ")
      + " " + bandPts.slice().reverse().map((p) => `${x(p.i)},${y(p.ci_low)}`).join(" ")
    : null;
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Forecast chart with confidence range">
      {band && <polygon className="band" points={band} />}
      <line className="axis" x1={pad.l} y1={H - pad.b} x2={W - pad.r} y2={H - pad.b} />
      <line className="axis" x1={pad.l} y1={pad.t} x2={pad.l} y2={H - pad.b} />
      <text x={4} y={y(yMax) + 4}>{Math.round(yMax)}</text>
      <text x={4} y={y(yMin)}>{Math.round(yMin)}</text>
      <polyline className="forecast" points={line} fill="none" />
      {pts.map((p) => (
        <circle key={p.date} cx={x(p.i)} cy={y(p.price)} r="2.4" fill="var(--accent)" />
      ))}
      <text x={pad.l} y={H - 8}>{formatDate(pts[0].date)}</text>
      <text x={W - pad.r - 60} y={H - 8}>{formatDate(pts[pts.length - 1].date)}</text>
    </svg>
  );
}

export default function MarketForecastClient({ commodities }) {
  const cascade = useCascade();
  const [commodity, setCommodity] = useState("");
  const [search, setSearch] = useState("");
  const [listOpen, setListOpen] = useState(false);
  const [radius, setRadius] = useState(100);
  const [days, setDays] = useState(7);
  const [geo, setGeo] = useState(null);
  const [geoError, setGeoError] = useState(null);
  const [rates, setRates] = useState(null);
  const [forecast, setForecast] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const boxRef = useRef(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = q
      ? commodities.filter((c) => c.commodity.toLowerCase().includes(q))
      : commodities;
    return list.slice(0, 60);
  }, [commodities, search]);

  // Resolved origin: browser geolocation wins; else the manual cascade
  // (selected mandi's coords, or the district centroid of its first mandi).
  const origin = useMemo(() => {
    if (geo) return geo;
    const pick = cascade.mandis.find((m) => m.mandi === cascade.mandi)
      || cascade.mandis[0];
    if (cascade.state && cascade.district && pick) {
      return { lat: pick.lat, lon: pick.lon,
        label: `${cascade.district}, ${cascade.state}` };
    }
    return null;
  }, [geo, cascade.state, cascade.district, cascade.mandi, cascade.mandis]);

  const ratesKey = commodity && origin
    ? `${commodity}|${origin.lat}|${origin.lon}|${radius}` : null;
  const fcKey = ratesKey ? `${ratesKey}|${days}` : null;

  useEffect(() => {
    if (!ratesKey) return;
    let alive = true;
    setLoading(true);
    setError(null);
    const [c, lat, lon, r] = ratesKey.split("|");
    const qs = new URLSearchParams({ commodity: c, lat, lon, radius_km: r });
    const fqs = new URLSearchParams({ ...Object.fromEntries(qs), days: String(days) });
    Promise.all([
      fetch(`/api/proxy?path=${encodeURIComponent(`/api/v1/market/rates-nearby?${qs}`)}`)
        .then(async (res) => {
          const b = await res.json().catch(() => null);
          if (!res.ok) throw new Error(b?.detail || `API ${res.status}`);
          return b;
        }),
      fetch(`/api/proxy?path=${encodeURIComponent(`/api/v1/market/forecast?${fqs}`)}`)
        .then(async (res) => {
          const b = await res.json().catch(() => null);
          if (!res.ok) throw new Error(b?.detail || `API ${res.status}`);
          return b;
        }),
    ]).then(([rt, fc]) => {
      if (!alive) return;
      setRates(rt);
      setForecast(fc);
    }).catch((e) => {
      if (alive) { setError(e.message); setRates(null); setForecast(null); }
    }).finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
    // refetch whenever any of commodity/origin/radius/horizon changes
  }, [ratesKey, days]);

  function useMyLocation() {
    setGeoError(null);
    if (!navigator.geolocation) {
      setGeoError("Geolocation is not available on this device or browser.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => setGeo({
        lat: Number(pos.coords.latitude.toFixed(5)),
        lon: Number(pos.coords.longitude.toFixed(5)),
        label: "Your location",
      }),
      (err) => setGeoError(
        err.code === err.PERMISSION_DENIED
          ? "Location permission was denied — pick your state, district and mandi below instead."
          : "Could not read your location — pick your state, district and mandi below instead."),
      { timeout: 8000, maximumAge: 600000 },
    );
  }

  useEffect(() => {
    function onClick(e) {
      if (boxRef.current && !boxRef.current.contains(e.target)) setListOpen(false);
    }
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, []);

  if (commodities.length === 0) {
    return <p className="empty">No commodities available yet — ingest mandi prices first.</p>;
  }

  const mandiRows = rates?.mandis || [];

  return (
    <div>
      <div className="card">
        <h2>1. What are you selling?</h2>
        <div ref={boxRef} className="search-box">
          <input
            type="text"
            role="combobox"
            aria-expanded={listOpen}
            aria-label="Search commodity"
            placeholder="Search crop — Ragi, Tomato, Maize…"
            value={listOpen ? search : (commodity || search)}
            onFocus={() => { setListOpen(true); setSearch(""); }}
            onChange={(e) => { setSearch(e.target.value); setListOpen(true); }}
          />
          {listOpen && (
            <ul className="search-list" role="listbox">
              {filtered.map((c) => (
                <li key={c.commodity}>
                  <button type="button" onClick={() => {
                    setCommodity(c.commodity);
                    setSearch("");
                    setListOpen(false);
                  }}>
                    {c.commodity}
                    <span className="search-meta">{c.markets} mandis · till {formatDate(c.as_of)}</span>
                  </button>
                </li>
              ))}
              {filtered.length === 0 && <li className="search-none">No crop matches “{search}”</li>}
            </ul>
          )}
          {commodity && <p className="picked">Selected: <strong>{commodity}</strong></p>}
        </div>
      </div>

      <div className="card">
        <h2>2. Where are you?</h2>
        <button type="button" className="geo-btn" onClick={useMyLocation}>
          📍 Use my location <span className="kn">{KN.useLocation}</span>
        </button>
        {geoError && <p className="warn-note">{geoError}</p>}
        {geo && <p className="picked">Using your location ({geo.lat}, {geo.lon})</p>}
        <div className="grid-3">
          <label className="field">
            <span>State</span>
            <select data-testid="state-select" value={cascade.state} onChange={(e) => cascade.setState(e.target.value)}>
              <option value="">— select —</option>
              {cascade.states.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label className="field">
            <span>District</span>
            <select data-testid="district-select" value={cascade.district} onChange={(e) => cascade.setDistrict(e.target.value)}
                    disabled={!cascade.state}>
              <option value="">— select —</option>
              {cascade.districts.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Your mandi (optional)</span>
            <select data-testid="mandi-select" value={cascade.mandi} onChange={(e) => cascade.setMandi(e.target.value)}
                    disabled={!cascade.district}>
              <option value="">— whole district —</option>
              {cascade.mandis.map((m) => <option key={m.mandi} value={m.mandi}>{m.mandi}</option>)}
            </select>
          </label>
        </div>
        {origin && !geo && (
          <p className="picked">Search point: {origin.label} ({Number(origin.lat).toFixed(2)}, {Number(origin.lon).toFixed(2)})</p>
        )}
      </div>

      <div className="card">
        <h2>3. How far will you travel to sell?</h2>
        <div className="chips" role="radiogroup" aria-label="Search radius">
          {RADII.map((r) => (
            <button key={r} type="button" role="radio" aria-checked={radius === r}
                    className={`chip ${radius === r ? "chip-on" : ""}`}
                    onClick={() => setRadius(r)}>
              {r} km
            </button>
          ))}
        </div>
        <h2 style={{ marginTop: 12 }}>Forecast horizon</h2>
        <div className="chips" role="radiogroup" aria-label="Forecast horizon">
          {HORIZONS.map((d) => (
            <button key={d} type="button" role="radio" aria-checked={days === d}
                    className={`chip ${days === d ? "chip-on" : ""}`}
                    onClick={() => setDays(d)}>
              {d} days
            </button>
          ))}
        </div>
      </div>

      {error && <p className="error">{error}</p>}
      {loading && <p className="empty">Loading rates near you…</p>}

      {rates && !loading && (
        <>
          {rates.warnings.map((w) => <p key={w} className="warn-note">{w}</p>)}

          <div className="card best-card" data-testid="best-price">
            <p className="best-label">Best nearby price · <span className="kn">{KN.best}</span></p>
            {rates.best ? (
              <>
                <p className="best-price">{formatINR(rates.best.modal_price)} <span className="per">/quintal</span></p>
                <p className="best-meta">
                  {rates.best.mandi} ({rates.best.district}) — {rates.best.distance_km} km ·
                  rate of {formatDate(rates.best.arrival_date)} · {freshnessBadge(rates.best.data_freshness)}
                </p>
              </>
            ) : (
              <p className="empty">
                No mandi within {radius} km has a price for {commodity} in the last 30 days.
                Nothing is shown rather than a made-up rate. <span className="kn">{KN.noData}</span>
              </p>
            )}
          </div>

          <div className="card">
            <h2>Nearby mandis ({rates.with_data_count} of {rates.mandis_total} with data) · <span className="kn">{KN.nearby}</span></h2>
            {mandiRows.length === 0 ? (
              <p className="empty">No mandis found within {radius} km — try a larger radius.</p>
            ) : (
              <ul className="mandi-list" data-testid="mandi-list">
                {mandiRows.map((m) => (
                  <li key={m.mandi} className="mandi-row" data-testid="mandi-row">
                    <div className="mandi-name">
                      <strong>{m.mandi}</strong>
                      <span className="mandi-district">{m.district}, {m.state}</span>
                    </div>
                    <div className="mandi-num num">
                      {m.price ? (
                        <>
                          <span className="price">{formatINR(m.price.modal_price)}</span>
                          <span className="date">of {formatDate(m.price.arrival_date)}</span>
                        </>
                      ) : (
                        <span className="date">No price data&nbsp;<span className="kn">{KN.noData}</span></span>
                      )}
                      <span className="dist">{m.distance_km} km <span className="kn">{KN.distance}</span></span>
                    </div>
                    <div className="mandi-side">
                      {m.price_change_7d_pct != null && (
                        <span className={`change ${m.price_change_7d_pct >= 0 ? "pos" : "neg"}`}>
                          {m.price_change_7d_pct >= 0 ? "▲" : "▼"} {Math.abs(m.price_change_7d_pct)}% / 7d
                        </span>
                      )}
                      {freshnessBadge(m.data_freshness)}
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {rates.mandis_total > mandiRows.length && (
              <p className="empty">Showing {mandiRows.length} of {rates.mandis_total} nearby mandis (nearest first).</p>
            )}
          </div>

          <div className="card" data-testid="forecast-card">
            <h2>Price forecast ({days} days) · <span className="kn">{KN.forecast}</span></h2>
            <div className="badge-row">
              {forecast?.scope && (
                <span className="badge">{SCOPE_LABEL[forecast.scope] || forecast.scope}</span>
              )}
              {forecast?.forecast?.confidence && (
                <span className={`badge ${forecast.forecast.confidence.label === "high" ? "ok" : forecast.forecast.confidence.label === "gated" ? "err" : "stale"}`}>
                  {forecast.forecast.confidence.label === "not yet measured"
                    ? "Confidence not yet measured (backtest pending)"
                    : `${forecast.forecast.confidence.label} confidence`}
                  {forecast.forecast.confidence.mape_pct != null
                    ? ` (~${forecast.forecast.confidence.mape_pct}% MAPE)` : ""}
                </span>
              )}
            </div>
            {forecast?.warnings?.map((w) => <p key={w} className="warn-note">{w}</p>)}
            {forecast?.status === "unsupported_horizon_for_crop" ? (
              <p className="empty" data-testid="forecast-refusal">{forecast.reason}</p>
            ) : forecast?.scope !== "no_data" && forecast?.forecast?.rows?.length > 0 ? (
              <ForecastChart rows={forecast.forecast.rows} />
            ) : (
              <p className="empty">
                No forecast is shown for {commodity} within {radius} km — the model only
                shows mandis whose held-out accuracy is good enough, and never invents prices.
              </p>
            )}
            {forecast?.source_mandis?.length > 0 && (
              <p className="src-note">
                Sources: {forecast.source_mandis.map((s) => `${s.mandi} (${s.distance_km ?? "district"} km)`).join(", ")}
              </p>
            )}
          </div>

          <p className="updated">
            Last updated: {rates.generated_at ? new Date(rates.generated_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—"} ·
            data as of {formatDate(rates.as_of)} · rates are not live
          </p>
        </>
      )}

      {!rates && !loading && !error && (
        <p className="empty">Pick a crop and your location to see today’s mandi rates and a forecast.</p>
      )}
    </div>
  );
}
