import { apiGet, errorMessage } from "@/lib/api";
import MarketForecastClient from "@/components/MarketForecastClient";

export const dynamic = "force-dynamic";

export const metadata = {
  title: "Mandi rates near you — CropFresh",
};

export default async function ForecastPage() {
  let commodities = [];
  let error = null;
  try {
    const body = await apiGet("/api/v1/commodities");
    commodities = body.commodities || [];
  } catch (e) {
    error = errorMessage(e);
  }
  return (
    <div>
      <h1>Mandi rates near you</h1>
      <p className="subtitle">
        Today’s rates at mandis around you and a short-range price forecast.
        Rates always show their date — they are never presented as live.
      </p>
      {error && <p className="error">{error}</p>}
      <MarketForecastClient commodities={commodities} />
    </div>
  );
}
