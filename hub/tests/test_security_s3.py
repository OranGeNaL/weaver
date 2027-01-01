"""S3 smoke checks for Range/416 (opt-in: HUB_S3_TESTS=1 and S3_* env)."""

from __future__ import annotations

import pytest


@pytest.mark.s3
async def test_media_range_malformed_416_s3():
    from app.api import media

    for bad in ("bytes=10-5", "bytes=-0", "bytes=abc-def"):
        with pytest.raises(media.InvalidRange):
            media._parse_range(bad, 100)
