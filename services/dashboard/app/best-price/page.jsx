import { apiGet, errorMessage } from "@/lib/api";
import BestPriceClient from "@/components/BestPriceClient";

export const dynamic = "force-dynamic";

export default async function BestPricePage() {
  let commodities = [];
  let error = null;
  try {
    const data = await apiGet("/api/v1/commodities");
    commodities = (data.commodities || []).map((c) => c.commodity);
  } catch (e) {
    error = errorMessage(e);
  }

  return (
    <>
      <h1>Best price recommendation</h1>
      <p className="subtitle">
        Compares every reported market for a commodity — spot mandi prices, 7-day forecast,
        NCDEX futures and the government MSP floor — and ranks where you get the best price.
      </p>
      {error && <p className="error">{error}</p>}
      <BestPriceClient commodities={commodities} />
    </>
  );
}
