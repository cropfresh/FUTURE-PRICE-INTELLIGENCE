import { apiGet, errorMessage, formatDate } from "@/lib/api";

export default async function AccuracySummaryPanel() {
  let data = null;
  let error = null;
  try {
    data = await apiGet("/api/v1/accuracy/summary");
  } catch (e) {
    error = errorMessage(e);
  }

  if (error) {
    return (
      <div className="card">
        <h2>Overall accuracy</h2>
        <p className="error">{error}</p>
      </div>
    );
  }

  const live = data.live || {};
  const served = data.served || {};
  const total = (served.validated || 0) + (served.not_recommended || 0) + (served.untested || 0);

  return (
    <div className="card">
      <h2>Overall accuracy (all commodities, live)</h2>
      {!live.evaluated_forecasts && (
        <p className="empty">
          No evaluated forecasts yet. Live accuracy appears once forecast evaluations exist (the
          daily job scores past forecasts against reported prices).
        </p>
      )}
      {live.evaluated_forecasts > 0 && (
        <table>
          <tbody>
            <tr>
              <th>Live MAPE (all horizons)</th>
              <td className="num spark">{live.live_mape}%</td>
            </tr>
            <tr>
              <th>Median absolute error</th>
              <td className="num">{live.median_ape_pct}%</td>
            </tr>
            <tr>
              <th>Bias (+ = forecasts too high)</th>
              <td className="num">{live.bias_pct}%</td>
            </tr>
            <tr>
              <th>Direction correct (up/down)</th>
              <td className="num">{live.directional_accuracy_pct}%</td>
            </tr>
          </tbody>
        </table>
      )}
      <p style={{ marginTop: 12, color: "var(--muted)" }}>
        Latest batch: {served.validated ?? 0} validated, {served.not_recommended ?? 0} not
        recommended, {served.untested ?? 0} untested (of {total} forecasts). Data fresh to{" "}
        <strong>{formatDate(data.data_freshness)}</strong>; last successful ingestion{" "}
        <strong>{formatDate(data.last_successful_ingestion)}</strong>.
      </p>
      {data.disclaimer && <p className="subtitle">{data.disclaimer}</p>}
    </div>
  );
}
