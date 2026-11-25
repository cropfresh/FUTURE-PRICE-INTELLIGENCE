import { apiGet, errorMessage } from "@/lib/api";
import CropViewClient from "@/components/CropViewClient";

export const dynamic = "force-dynamic";

export default async function CropViewPage() {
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
      <h1>Crop view — prices and forecast near you</h1>
      <p className="subtitle">
        Pick your mandi to compare nearby markets on net price after transport, with
        forecast confidence from real backtests. Forecasts past 14 days are labelled
        &ldquo;not yet measured&rdquo; — we show the basis, never a made-up number.
      </p>
      {error && <p className="error">{error}</p>}
      <CropViewClient commodities={commodities} />
    </>
  );
}
