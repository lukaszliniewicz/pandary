from __future__ import annotations

import io

import pytest
from PIL import Image


@pytest.fixture
def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (2, 3), (10, 20, 30)).save(buffer, format="PNG")
    return buffer.getvalue()
