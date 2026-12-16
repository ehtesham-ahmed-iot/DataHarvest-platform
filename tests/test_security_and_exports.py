import pytest

from app.api.routes import _csv_safe
from app.core.rate_limit import LoginRateLimiter
from app.core.ssrf import SSRFError, mask_proxy_url, validate_public_url


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1:8000/admin",
        "http://localhost:5432",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http://user:pass@example.com/",
    ],
)
def test_ssrf_blocks_unsafe_urls(blocked_url: str):
    with pytest.raises(SSRFError):
        validate_public_url(blocked_url)


def test_mask_proxy_url_hides_credentials():
    masked = mask_proxy_url("http://alice:supersecret@proxy.example.com:8080")
    assert "alice" not in masked
    assert "supersecret" not in masked
    assert "proxy.example.com:8080" in masked


def test_login_rate_limiter_blocks_after_threshold():
    rl = LoginRateLimiter(max_attempts=3, window_seconds=60)
    for _ in range(3):
        allowed, _ = rl.check_and_record("203.0.113.10")
        assert allowed is True
    allowed, retry_after = rl.check_and_record("203.0.113.10")
    assert allowed is False
    assert retry_after >= 1


def test_csv_formula_injection_protection():
    assert _csv_safe("=CMD('calc')") == "'=CMD('calc')"
    assert _csv_safe("+1+1") == "'+1+1"
    assert _csv_safe("-2+3") == "'-2+3"
    assert _csv_safe("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert _csv_safe("Normal Title") == "Normal Title"
