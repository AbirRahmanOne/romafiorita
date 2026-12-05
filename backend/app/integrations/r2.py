"""Image upload signing seam (AWS S3; mock when no bucket is configured).

Returns a signed PUT URL (direct browser upload) + the eventual public URL. Keys
are server-generated so clients can't choose paths. The default ``MockUploadSigner``
returns deterministic fake URLs; ``S3UploadSigner`` is used when ``S3_BUCKET`` is set.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol
from urllib.parse import urlsplit

from app.config import settings

# Allowed image types + their file extensions.
ALLOWED_MIME = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
_PUBLIC_BASE = "https://cdn.romafiorita.com"


@dataclass(frozen=True)
class SignedUpload:
    upload_url: str
    public_url: str
    key: str


def new_key(content_type: str) -> str:
    ext = ALLOWED_MIME[content_type]
    return f"uploads/{uuid.uuid4().hex}.{ext}"


class UploadSigner(Protocol):
    def sign_put(self, key: str, content_type: str) -> SignedUpload: ...


class MockUploadSigner:
    def sign_put(self, key: str, content_type: str) -> SignedUpload:
        return SignedUpload(
            upload_url=f"{_PUBLIC_BASE}/{key}?mock-signature",
            public_url=f"{_PUBLIC_BASE}/{key}",
            key=key,
        )


class S3UploadSigner:
    def __init__(self) -> None:
        import boto3  # lazy: only needed when S3 is configured

        s = settings
        self._bucket = s.s3_bucket
        self._base = (
            s.s3_public_base.rstrip("/")
            or f"https://{s.s3_bucket}.s3.{s.aws_region}.amazonaws.com"
        )
        self._client = boto3.client(
            "s3",
            region_name=s.aws_region,
            aws_access_key_id=s.aws_access_key_id or None,
            aws_secret_access_key=s.aws_secret_access_key or None,
            # Regional endpoint so the presigned URL works from the browser (no 307).
            endpoint_url=f"https://s3.{s.aws_region}.amazonaws.com",
        )

    def sign_put(self, key: str, content_type: str) -> SignedUpload:
        url = self._client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self._bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=300,
        )
        return SignedUpload(upload_url=url, public_url=f"{self._base}/{key}", key=key)

    def sign_get(self, key: str) -> str:
        # Expiry is rounded to a 6h window (valid 24-30h) so the URL — and therefore
        # the catalog ETag / Next.js image cache — stays stable within the window.
        now = int(time.time())
        expires_at = (now // _WINDOW + 1) * _WINDOW + _MIN_VALID
        return str(
            self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=expires_at - now,
            )
        )


_WINDOW = 6 * 3600
_MIN_VALID = 24 * 3600


@lru_cache(maxsize=1)
def _s3_signer() -> S3UploadSigner:
    return S3UploadSigner()


def get_upload_signer() -> UploadSigner:
    return _s3_signer() if settings.s3_bucket else MockUploadSigner()


def _media_key(url: str) -> str | None:
    """Object key of one of *our* S3 uploads (any URL style), else None."""
    if not settings.s3_bucket:
        return None
    parts = urlsplit(url)
    ours = "amazonaws.com" in parts.netloc or (
        bool(settings.s3_public_base) and url.startswith(settings.s3_public_base)
    )
    _, sep, rest = parts.path.partition("/uploads/")
    return f"uploads/{rest}" if ours and sep else None


def signed_media_url(url: str) -> str:
    """Read URL for a stored image: signed for our private bucket, others as-is."""
    key = _media_key(url)
    return _s3_signer().sign_get(key) if key else url


def canonical_media_url(url: str) -> str:
    """Strip signatures before storing, so signed URLs never reach the database."""
    key = _media_key(url)
    return f"{_s3_signer()._base}/{key}" if key else url
