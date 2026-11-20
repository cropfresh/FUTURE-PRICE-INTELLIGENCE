const API_URL = process.env.FPI_API_URL || "http://localhost:8000";

async function get(path, { revalidate = 60 } = {}) {
  const res = await fetch(`${API_URL}${path}`, {
    next: { revalidate },
    headers: { accept: "application/json" },
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const code = body && body.error ? body.error.code : res.status;
    const message = body && body.error ? body.error.message : `API ${res.status}`;
    throw Object.assign(new Error(message), { code, status: res.status });
  }
  return body;
}

export function errorMessage(err) {
  if (err && err.code === "NOT_FOUND") return "No data for this selection yet.";
  if (err && err.code) return `${err.code}: ${err.message}`;
  return "Service unavailable — the API did not respond.";
}

export function formatINR(value) {
  if (value === null || value === undefined || value === "") return "—";
  return `₹${Number(value).toLocaleString("en-IN")}`;
}

export function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(`${String(iso).slice(0, 10)}T00:00:00`);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

export { get as apiGet, API_URL };
