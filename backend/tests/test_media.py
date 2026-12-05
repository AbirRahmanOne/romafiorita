from app.config import settings
from app.integrations import r2

KEY = "uploads/abc.webp"
STORED = f"https://roma-fiorita.s3.us-east-1.amazonaws.com/{KEY}"


def _configure(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(settings, "s3_bucket", "roma-fiorita")
    monkeypatch.setattr(settings, "aws_region", "us-east-1")
    monkeypatch.setattr(settings, "aws_access_key_id", "AKIATEST")
    monkeypatch.setattr(settings, "aws_secret_access_key", "secret")
    r2._s3_signer.cache_clear()


def test_signed_url_is_stable_and_round_trips(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    _configure(monkeypatch)
    signed = r2.signed_media_url(STORED)
    assert "Signature=" in signed and KEY in signed
    assert r2.signed_media_url(STORED) == signed  # stable within the 6h window
    assert r2.canonical_media_url(signed) == STORED  # signature never stored
    assert r2.canonical_media_url(STORED) == STORED
    r2._s3_signer.cache_clear()


def test_foreign_and_unconfigured_urls_untouched(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    other = "https://images.unsplash.com/photo-1?w=400"
    _configure(monkeypatch)
    assert r2.signed_media_url(other) == other
    assert r2.canonical_media_url(other) == other
    monkeypatch.setattr(settings, "s3_bucket", "")
    assert r2.signed_media_url(STORED) == STORED  # mock mode: no signing
    r2._s3_signer.cache_clear()
