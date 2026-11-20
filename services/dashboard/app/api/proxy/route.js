import { NextResponse } from "next/server";

const API_URL = process.env.FPI_API_URL || "http://localhost:8000";

export async function GET(request) {
  const path = request.nextUrl.searchParams.get("path") || "/";
  const url = `${API_URL}${path.startsWith("/") ? path : `/${path}`}`;
  try {
    const res = await fetch(url, { headers: { accept: "application/json" }, cache: "no-store" });
    const body = await res.text();
    return new NextResponse(body, {
      status: res.status,
      headers: { "content-type": res.headers.get("content-type") || "application/json" },
    });
  } catch {
    return NextResponse.json(
      { error: { code: "UPSTREAM_UNAVAILABLE", message: "FPI API is not reachable" } },
      { status: 503 },
    );
  }
}
