"use client";

import { useEffect, useState } from "react";
import { formatINR, formatDate } from "@/lib/api";

function EvidenceBadges({ evidence }) {
  if (!evidence) return null;
  return (
    <div className="badge-row">
      <span className="badge">{evidence.markets_compared} markets compared</span>
      {evidence.has_forecast && <span className="badge ok">7-day forecast</span>}
      {evidence.has_futures && <span className="badge ok">NCDEX futures</span>}
      {evidence.has_msp && <span className="badge ok">MSP floor</span>}
    </div>
  );
}

export default function BestPriceClient({ commodities }) {
  const [commodity, setCommodity] = useState(commodities[0] || "");
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!commodity) return;
    let alive = true;
    setLoading(true);
    setError(null);
    fetch(`/api/proxy?path=${encodeURIComponent(`/api/v1/best-price?commodity=${encodeURIComponent(commodity)}&limit=15`)}`)
      .then(async (res) => {
        const body = await res.json().catch(() => null);
        if (!res.ok) throw new Error(body?.error?.message || `API ${res.status}`);
        return body;
      })
      .then((body) => { if (alive) setData(body); })
      .catch((e) => { if (alive) { setError(e.message); setData(null); } })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [commodity]);

  if (commodities.length === 0) {
    return <p className="empty">No commodities available yet — ingest mandi prices first.</p>;
  }

  return (
    <div>
      <label className="field">
        <span>Commodity</span>
        <select value={commodity} onChange={(e) => setCommodity(e.target.value)}>
          {commodities.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
      </label>

      {loading && <p className="empty">Comparing markets…</p>}
      {error && <p className="error">{error}</p>}

      {data && (
        <>
          <EvidenceBadges evidence={data.evidence} />
          <p className="subtitle">
            As reported on <strong>arrival date {formatDate(data.as_of)}</strong> — {data.price_unit}.
            {" "}{data.note}
          </p>

          {data.msp && (
            <div className="card">
              <h2>MSP reference ({data.msp.marketing_year})</h2>
              <p>
                Government MSP for {data.msp.applies_to}: <strong>{formatINR(data.msp.msp_inr_qtl)}/q</strong>.
                Markets paying below MSP are marked so you can avoid selling under the floor.
              </p>
            </div>
          )}

          {data.futures && (
            <div className="card">
              <h2>NCDEX futures reference</h2>
              <p>
                {data.futures.contract} contract expiring {formatDate(data.futures.contract_expiry ?? data.futures.expiry)}:
                <strong> {formatINR(data.futures.price)}/q</strong> (trade date {formatDate(data.futures.trade_date)}).
                Futures are quoted for a standard grade at the exchange delivery centre — use as a reference, not a mandi quote.
              </p>
            </div>
          )}

          <div className="card">
            <h2>Where to sell — ranked by reported modal price</h2>
            {data.recommendations.length === 0 ? (
              <p className="empty">No markets reported for this commodity on {formatDate(data.as_of)}.</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Mandi</th>
                    <th>District</th>
                    <th className="num">Modal (₹/q)</th>
                    <th className="num">vs best</th>
                    <th className="num">vs MSP</th>
                    <th className="num">30-day avg</th>
                  </tr>
                </thead>
                <tbody>
                  {data.recommendations.map((r, i) => (
                    <tr key={`${r.mandi}-${r.variety}-${i}`} className={i === 0 ? "best-row" : ""}>
                      <td>{i === 0 ? "★ 1" : i + 1}</td>
                      <td>{r.mandi}</td>
                      <td>{r.district || "—"}</td>
                      <td className="num spark">{formatINR(r.modal_price)}</td>
                      <td className="num">{r.vs_best_pct === 0 ? "best" : `${r.vs_best_pct?.toFixed(1)}%`}</td>
                      <td className={`num ${r.vs_msp_pct !== null && r.vs_msp_pct < 0 ? "neg" : "pos"}`}>
                        {r.vs_msp_pct === null ? "—" : `${r.vs_msp_pct > 0 ? "+" : ""}${r.vs_msp_pct.toFixed(1)}%`}
                      </td>
                      <td className="num">{formatINR(r.avg_30d)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          {data.recommendations.some((r) => r.forecast_7d) && (
            <div className="card">
              <h2>7-day outlook for top markets</h2>
              <table>
                <thead>
                  <tr>
                    <th>Mandi</th>
                    <th className="num">Forecast (₹/q)</th>
                    <th className="num">90% CI</th>
                    <th>Model</th>
                  </tr>
                </thead>
                <tbody>
                  {data.recommendations.filter((r) => r.forecast_7d).map((r) => (
                    <tr key={r.mandi}>
                      <td>{r.mandi}</td>
                      <td className="num spark">{formatINR(r.forecast_7d.forecast_price)}</td>
                      <td className="num">{formatINR(r.forecast_7d.ci_low)} – {formatINR(r.forecast_7d.ci_high)}</td>
                      <td>{r.forecast_7d.model}{r.forecast_7d.stale ? " (stale)" : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
