import ForecastClient from "@/components/ForecastClient";

export const dynamic = "force-dynamic";

// Re-uses the same commodity/mandi universe as the prices page via the API proxy;
// the client fetches fresh lists only through server-rendered data passed down.
export default async function ForecastPage() {
  return (
    <>
      <h1>Price forecast</h1>
      <p className="subtitle">
        7-day Holt-Winters forecast with 90% confidence interval. Forecast values are model
        estimates, not reported prices.
      </p>
      <ForecastClient
        commodities={["onion", "tomato", "potato"]}
        mandis={["Lasalgaon", "Pimpalgaon", "Kolar", "Agra"]}
        defaultCommodity="onion"
        defaultMandi="Lasalgaon"
      />
    </>
  );
}
