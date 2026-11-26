import { apiGet, errorMessage, formatDate } from "@/lib/api";
import CommoditySelect from "@/components/CommoditySelect";
import AccuracySummaryPanel from "@/components/AccuracySummaryPanel";

export const dynamic = "force-dynamic";

export default async function AccuracyPage({ searchParams }) {
  const params = (await searchParams) || {};

  let commodities = [];
  let listError = null;
  try {
    const list = await apiGet("/api/v1/commodities");
    commodities = (list.commodities || []).map((c) => c.commodity);
  } catch (e) {
    listError = errorMessage(e);
  }

  const commodity = params.commodity || commodities[0] || "";

  let data = null;
  let error = listError;
  try {
    if (commodity) {
      data = await apiGet(`/api/v1/forecasts/accuracy?commodity=${encodeURIComponent(commodity)}`);
    }
  } catch (e) {
    error = errorMessage(e);
  }

  const mape = data ? data.mape_last_30d : null;
  const perMandi = data ? data.per_mandi : [];

  return (
    <>
      <h1>Model accuracy</h1>
      <p className="subtitle">
        Measured MAPE (mean absolute percentage error) of past forecasts vs actual reported prices,
        last 30 days.
      </p>

      <AccuracySummaryPanel />

      {commodities.length > 0 && <CommoditySelect commodities={commodities} value={commodity} />}

      <div className="card">
        <h2>{(commodity || "—").toUpperCase()} — all mandis</h2>
        {error && <p className="error">{error}</p>}
        {!error && mape === null && (
          <p className="empty">
            Not enough evaluated forecasts yet. Accuracy appears once forecast evaluations exist for
            this commodity.
          </p>
        )}
        {mape !== null && (
          <p style={{ fontSize: 28, fontWeight: 700, margin: "8px 0" }}>
            {((mape * 100)).toFixed(1)}% <span style={{ fontSize: 14, fontWeight: 400, color: "var(--muted)" }}>MAPE (30 d)</span>
          </p>
        )}
      </div>

      <div className="card">
        <h2>Per mandi</h2>
        {perMandi.length === 0 && !error && <p className="empty">No per-mandi evaluations yet.</p>}
        {perMandi.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Mandi</th>
                <th className="num">MAPE</th>
              </tr>
            </thead>
            <tbody>
              {perMandi.map((r) => (
                <tr key={r.mandi}>
                  <td>{r.mandi}</td>
                  <td className="num spark">{(r.mape * 100).toFixed(1)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
