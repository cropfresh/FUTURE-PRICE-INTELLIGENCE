import { apiGet, errorMessage } from "@/lib/api";
import ForecastClient from "@/components/ForecastClient";

export const dynamic = "force-dynamic";

export default async function ForecastPage() {
  let commodities = [];
  let mandis = [];
  let error = null;
  try {
    const list = await apiGet("/api/v1/commodities");
    commodities = (list.commodities || []).map((c) => c.commodity);
    const current = await apiGet("/api/v1/prices/current?limit=500");
    mandis = [...new Set((current.results || []).map((r) => r.mandi))].sort();
  } catch (e) {
    error = errorMessage(e);
  }

  const defaultCommodity = commodities[0] || "";
  const defaultMandi = mandis[0] || "";

  return (
    <>
      <h1>Price forecast</h1>
      <p className="subtitle">
        7-day Holt-Winters forecast with 90% confidence interval. Forecast values are model
        estimates, not reported prices.
      </p>
      {error && <p className="error">{error}</p>}
      {!error && (commodities.length === 0 || mandis.length === 0) && (
        <p className="empty">No commodities or mandis available yet.</p>
      )}
      {commodities.length > 0 && mandis.length > 0 && (
        <ForecastClient
          commodities={commodities}
          mandis={mandis}
          defaultCommodity={defaultCommodity}
          defaultMandi={defaultMandi}
        />
      )}
    </>
  );
}
