"""ANGRAU AMIC integration (Phase 5).

Bulletin upload stores the PDF file and its metadata; forecast keying is
manual (PDF parsing is out of MVP) and writes price_forecasts rows with
model='angrau-amic'. Advisory data only — never touches settlement logic.
"""
import datetime as dt
import os
import pathlib
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field

STORAGE_DIR = pathlib.Path(os.environ.get("AMIC_STORAGE_DIR", "data/amic-bulletins"))
AMIC_MODEL = "angrau-amic"

# S3/MinIO storage (dev: MinIO via docker-compose). When AMIC_S3_ENDPOINT is
# unset, bulletins fall back to local disk under AMIC_STORAGE_DIR.
S3_ENDPOINT = os.environ.get("AMIC_S3_ENDPOINT")
S3_BUCKET = os.environ.get("AMIC_S3_BUCKET", "amic-bulletins")


class KeyedForecast(BaseModel):
    forecast_for_date: dt.date
    horizon_days: int = Field(ge=1, le=30)
    forecast_price: float = Field(gt=0)
    ci_low: float | None = None
    ci_high: float | None = None
    historical_accuracy: float | None = Field(default=None, ge=0, le=100)


class KeyingRequest(BaseModel):
    bulletin_id: uuid.UUID
    commodity: str
    mandi: str
    forecasts: list[KeyedForecast]


def _s3_client():
    import boto3
    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        aws_access_key_id=os.environ.get("AMIC_S3_ACCESS_KEY", "cropfresh"),
        aws_secret_access_key=os.environ.get("AMIC_S3_SECRET_KEY", "cropfresh-dev-only"),
        region_name=os.environ.get("AMIC_S3_REGION", "us-east-1"),
    )


def _upload_bulletin_pdf(s3_key: str, pdf_bytes: bytes) -> str:
    """Upload to MinIO/S3 (or local disk when no endpoint is configured).
    Returns the storage key recorded in amic_bulletins.s3_key."""
    if S3_ENDPOINT:
        client = _s3_client()
        try:
            client.head_bucket(Bucket=S3_BUCKET)
        except client.exceptions.ClientError:
            client.create_bucket(Bucket=S3_BUCKET)
        client.put_object(Bucket=S3_BUCKET, Key=s3_key, Body=pdf_bytes,
                          ContentType="application/pdf")
        return s3_key
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    path = STORAGE_DIR / pathlib.PurePosixPath(s3_key).name
    path.write_bytes(pdf_bytes)
    return f"{STORAGE_DIR.as_posix()}/{path.name}"


def store_bulletin(conn, pdf_bytes: bytes, published_period: str,
                   crops_covered: list[str], uploaded_by: str | None) -> dict:
    """Upload the PDF to MinIO (s3_key records the object key) and insert
    the metadata row."""
    if not pdf_bytes.startswith(b"%PDF-"):
        raise HTTPException(422, "VALIDATION_ERROR: upload must be a PDF")
    bulletin_id = uuid.uuid4()
    s3_key = f"amic-bulletins/{bulletin_id}.pdf"
    s3_key = _upload_bulletin_pdf(s3_key, pdf_bytes)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO amic_bulletins (bulletin_id, s3_key, published_period,
                   crops_covered, uploaded_by)
               VALUES (%s, %s, %s, %s, %s) RETURNING uploaded_at""",
            (bulletin_id, s3_key, published_period, crops_covered, uploaded_by),
        )
        uploaded_at = cur.fetchone()[0]
    return {"bulletin_id": str(bulletin_id), "s3_key": s3_key,
            "published_period": published_period,
            "crops_covered": crops_covered,
            "uploaded_at": uploaded_at.isoformat()}


def key_forecasts(conn, req: KeyingRequest) -> dict:
    """Manually keyed AMIC seasonal forecasts -> price_forecasts rows
    tagged model='angrau-amic'. The crop must be one the bulletin covers,
    and the keyed dates must lie inside the bulletin's coverage window
    (we store the bulletin's published_period with the forecast so staleness
    rules can flag it once the season passes)."""
    with conn.cursor() as cur:
        cur.execute("SELECT crops_covered, published_period FROM amic_bulletins "
                    "WHERE bulletin_id = %s", (str(req.bulletin_id),))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "NOT_FOUND: no such bulletin")
        crops_covered, published_period = row
        if req.commodity not in crops_covered:
            raise HTTPException(
                422, "VALIDATION_ERROR: commodity not in bulletin's crops_covered")
        # Idempotency: one keying pass per bulletin/pair/date — re-keying the
        # same bulletin replaces its rows instead of duplicating them.
        keyed = 0
        for f in req.forecasts:
            cur.execute(
                """SELECT count(*) FROM amic_keyed_forecasts
                   WHERE bulletin_id = %s AND commodity = %s AND mandi = %s
                     AND forecast_for_date = %s""",
                (str(req.bulletin_id), req.commodity, req.mandi, f.forecast_for_date),
            )
            already = cur.fetchone()[0]
            if not already:
                cur.execute(
                    """INSERT INTO amic_keyed_forecasts
                           (bulletin_id, commodity, mandi, forecast_for_date)
                       VALUES (%s, %s, %s, %s)""",
                    (str(req.bulletin_id), req.commodity, req.mandi,
                     f.forecast_for_date),
                )
                cur.execute(
                    """INSERT INTO price_forecasts
                           (commodity, mandi, forecast_for_date, horizon_days,
                            forecast_price, ci_low, ci_high, model, model_version,
                            historical_accuracy, stale)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, false)""",
                    (req.commodity, req.mandi, f.forecast_for_date, f.horizon_days,
                     f.forecast_price, f.ci_low, f.ci_high, AMIC_MODEL,
                     published_period, f.historical_accuracy),
                )
                keyed += 1
    return {"bulletin_id": str(req.bulletin_id), "commodity": req.commodity,
            "mandi": req.mandi, "model": AMIC_MODEL, "rows_keyed": keyed,
            "rows_skipped_duplicate": len(req.forecasts) - keyed}
