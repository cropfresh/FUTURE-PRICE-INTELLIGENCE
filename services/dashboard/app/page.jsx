import { apiGet, errorMessage, formatINR, formatDate } from "@/lib/api";
import PricesClient from "@/components/PricesClient";

export const dynamic = "force-dynamic";

export default async function PricesPage() {
  let data = null;
  let error = null;
  try {
    data = await apiGet("/api/v1/prices/current?limit=100");
  } catch (e) {
    error = errorMessage(e);
  }

  const rows = data ? data.results : [];
  const commodities = [...new Set(rows.map((r) => r.commodity))].sort();
  const mandis = [...new Set(rows.map((r) => r.mandi))].sort();
  const defaultMandi = mandis[0] || "";
  const defaultCommodity = commodities[0] || "onion";

  return (
    <>
      <h1>Current mandi prices</h1>
      <p className="subtitle">
        {data && data.as_of ? (
          <>
            As reported on <strong>arrival date {formatDate(data.as_of)}</strong> (Agmarknet reported
            prices — not live or intraday values).
          </>
        ) : (
          "No reported prices yet."
        )}
      </p>

      {error && <p className="error">{error}</p>}

      <div className="card">
        <h2>Latest arrivals {data && data.as_of ? `— ${formatDate(data.as_of)}` : ""}</h2>
        {rows.length === 0 && !error && <p className="empty">No data ingested yet.</p>}
        {rows.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Commodity</th>
                <th>Mandi</th>
                <th>District</th>
                <th>Variety</th>
                <th className="num">Min (₹/q)</th>
                <th className="num">Modal (₹/q)</th>
                <th className="num">Max (₹/q)</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={`${r.commodity}-${r.mandi}-${r.variety}-${i}`}>
                  <td>{r.commodity}</td>
                  <td>{r.mandi}</td>
                  <td>{r.district}</td>
                  <td>{r.variety || "—"}</td>
                  <td className="num">{formatINR(r.min_price)}</td>
                  <td className="num spark">{formatINR(r.modal_price)}</td>
                  <td className="num">{formatINR(r.max_price)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <PricesClient
        commodities={commodities}
        mandis={mandis}
        defaultCommodity={defaultCommodity}
        defaultMandi={defaultMandi}
      />
    </>
  );
}
