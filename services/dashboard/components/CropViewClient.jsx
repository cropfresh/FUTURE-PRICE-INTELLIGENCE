"use client";

import { useEffect, useMemo, useState } from "react";
import { formatINR, formatDate } from "@/lib/api";

const HORIZON_CHOICES = [3, 7, 10, 14, 30];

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

function ConfidenceBadge({ confidence }) {
  if (!confidence) return null;
  const cls = { high: "ok", medium: "", low: "", gated: "neg" }[confidence.label] || "";
  return (
    <span className={`badge ${cls}`}>
      {confidence.label}{confidence.mape_pct !== null ? ` (~${confidence.mape_pct}% MAPE)` : ""}
    </span>
  );
}

function ForecastTable({ forecast }) {
  if (!forecast.shown || forecast.rows.length === 0) {
    return <p className="empty">{forecast.hidden_reason || "No forecast stored for this mandi."}</p>;
  }
  return (
    <table>
      <thead>
        <tr>
          <th>Date</th>
          <th className="num">Forecast (₹/q)</th>
          <th className="num">90% CI</th>
          <th>Confidence</th>
        </tr>
      </thead>
      <tbody>
        {forecast.rows.map((r) => (
          <tr key={r.date}>
            <td>{formatDate(r.date)}</td>
            <td className="num spark">{formatINR(r.price)}</td>
            <td className="num">{formatINR(r.ci_low)} – {formatINR(r.ci_high)}</td>
            <td><ConfidenceBadge confidence={forecast.confidence} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function CropViewClient({ commodities }) {
  const cascade = useCascade();
  const [commodity, setCommodity] = useState(commodities[0] || "");
  const [days, setDays] = useState(7);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);

  const originMode = Boolean(cascade.mandi);
  const filterMode = Boolean(cascade.state);

  const query = useMemo(() => {
    const p = new URLSearchParams();
    p.set("commodity", commodity);
    p.set("days", String(days));
    if (originMode) p.set("mandi", cascade.mandi);
    else if (filterMode) p.set("state", cascade.state);
    return p.toString();
  }, [commodity, days, originMode, filterMode, cascade.mandi, cascade.state]);

  useEffect(() => {
    if (!commodity || (!originMode && !filterMode)) return;
    let alive = true;
    setLoading(true);
    setError(null);
    fetch(`/api/proxy?path=${encodeURIComponent(`/api/v1/crop-view?${query}`)}`)
      .then(async (res) => {
        const body = await res.json().catch(() => null);
        if (!res.ok) throw new Error(body?.detail || body?.error?.message || `API ${res.status}`);
        return body;
      })
      .then((body) => { if (alive) setData(body); })
      .catch((e) => { if (alive) { setError(e.message); setData(null); } })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [query, originMode, filterMode, commodity]);

  if (commodities.length === 0) {
    return <p className="empty">No commodities available yet — ingest mandi prices first.</p>;
  }

  return (
    <div>
      <div className="grid-2">
        <label className="field">
          <span>Commodity</span>
          <select value={commodity} onChange={(e) => setCommodity(e.target.value)}>
            {commodities.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <label className="field">
          <span>Forecast horizon (days)</span>
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {HORIZON_CHOICES.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </label>
      </div>

      <div className="card">
        <h2>Where are you selling from?</h2>
        <p className="subtitle">
          Pick a mandi to see net price after transport, or just a state to compare mandi rates.
        </p>
        <div className="grid-3">
          <label className="field">
            <span>State</span>
            <select value={cascade.state} onChange={(e) => cascade.setState(e.target.value)}>
              <option value="">— select —</option>
              {cascade.states.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label className="field">
            <span>District</span>
            <select value={cascade.district} onChange={(e) => cascade.setDistrict(e.target.value)}
                    disabled={!cascade.state}>
              <option value="">— select —</option>
              {cascade.districts.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Your mandi (enables net price)</span>
            <select value={cascade.mandi} onChange={(e) => cascade.setMandi(e.target.value)}
                    disabled={!cascade.district}>
              <option value="">— whole district —</option>
              {cascade.mandis.map((m) => <option key={m.mandi} value={m.mandi}>{m.mandi}</option>)}
            </select>
          </label>
        </div>
      </div>

      {loading && <p className="empty">Loading crop view…</p>}
      {error && <p className="error">{error}</p>}

      {data && (
        <>
          <p className="subtitle">
            Rates as reported on{" "}
            <strong>{formatDate(data.data_currency?.latest_arrival || data.as_of)}</strong>{" "}
            for this selection — never live values.
            {data.data_currency?.commodity_latest_arrival &&
             data.data_currency.commodity_latest_arrival !== data.data_currency.latest_arrival && (
              <> Freshest {data.commodity} market elsewhere:{" "}
                {formatDate(data.data_currency.commodity_latest_arrival)}.</>
            )}
            {data.origin && <> Net price = mandi price minus ₹1/km transport estimate.</>}
          </p>
          {data.data_currency?.stale && (
            <p className="error">
              {data.data_currency.latest_arrival
                ? `This selection's freshest ${data.commodity} arrival is ${formatDate(data.data_currency.latest_arrival)} (${data.data_currency.days_behind} days old) — treat as reference only.`
                : `No ${data.commodity} arrivals found for this selection — treat the market as unreported, not empty.`}
            </p>
          )}
          {data.gated.length > 0 && (
            <p className="empty">
              {data.gated.length} mandi(s) hidden: forecast accuracy below the 12% gate
              (e.g. {data.gated[0].mandi}).
            </p>
          )}

          <div className="card">
            <h2>{originMode ? "Nearby mandis — ranked by net price" : `Mandis in ${cascade.state}`}</h2>
            {data.nearby.length === 0 ? (
              <p className="empty">
                {data.notice || "No reportable mandis for this selection."}
              </p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Mandi</th>
                    {originMode && <th className="num">Distance</th>}
                    <th className="num">Modal (₹/q)</th>
                    {originMode && <th className="num">Net (₹/q)</th>}
                    <th className="num">Arrived</th>
                    <th>Forecast</th>
                  </tr>
                </thead>
                <tbody>
                  {data.nearby.map((e) => (
                    <tr key={e.mandi} className={e.rank === 1 ? "best-row" : ""}>
                      <td>{e.rank === 1 ? "★ 1" : e.rank}</td>
                      <td>{e.mandi}<br /><span className="badge">{e.district || e.state}</span></td>
                      {originMode && <td className="num">{e.distance_km ?? "—"}{e.distance_km != null ? " km" : ""}</td>}
                      <td className="num spark">{formatINR(e.rate.modal_price)}</td>
                      {originMode && <td className="num">{formatINR(e.net_price)}</td>}
                      <td className="num">
                        {formatDate(e.rate.arrival_date)}
                        {e.rate.stale && <span className="badge neg"> stale</span>}
                      </td>
                      <td><ConfidenceBadge confidence={e.forecast.confidence} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          {data.nearby.length > 0 && (
            <div className="card">
              <h2>{days}-day forecast — {data.nearby[0].mandi}</h2>
              <ForecastTable forecast={data.nearby[0].forecast} />
            </div>
          )}
        </>
      )}
    </div>
  );
}
