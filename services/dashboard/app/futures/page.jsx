import { apiGet, errorMessage, formatINR, formatDate } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function FuturesPage({ searchParams }) {
  const commodity = (searchParams && searchParams.commodity) || "GUARSEED";

  let data = null;
  let error = null;
  try {
    data = await apiGet(`/api/v1/futures?commodity=${encodeURIComponent(commodity)}`);
  } catch (e) {
    error = errorMessage(e);
  }

  const contracts = data ? data.contracts : [];

  return (
    <>
      <h1>NCDEX futures strip</h1>
      <p className="subtitle">
        Exchange-reported closing prices for the contract strip. {data ? `Trade date ${formatDate(data.trade_date)}.` : ""}
      </p>

      <div className="card">
        <h2>{data ? `${data.commodity} · ${data.exchange}` : "Futures"}</h2>
        {error && <p className="error">{error}</p>}
        {!error && contracts.length === 0 && <p className="empty">No futures data for this commodity.</p>}
        {contracts.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Contract expiry</th>
                <th className="num">Price (₹/q)</th>
              </tr>
            </thead>
            <tbody>
              {contracts.map((c) => (
                <tr key={c.contract_expiry}>
                  <td>{formatDate(c.contract_expiry)}</td>
                  <td className="num spark">{formatINR(c.price)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
