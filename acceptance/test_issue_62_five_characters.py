from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app


@pytest.mark.medium
@pytest.mark.parametrize(
    ("frame_text", "inner_text", "outer_text"),
    [("あいうえお", "A", "B"), ("ABCDE", "🌻", "☀")],
)
def test_five_character_art_fits_within_the_existing_limits(
    frame_text, inner_text, outer_text
):
    with TestClient(app) as client:
        response = client.post(
            "/images",
            json={
                "frame_text": frame_text,
                "inner_text": inner_text,
                "outer_text": outer_text,
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    with Image.open(BytesIO(response.content)) as image:
        assert image.width <= 2048
        assert image.height <= 2048
        assert image.width * image.height <= 4_194_304
        assert image.width > 0 and image.height > 0


@pytest.mark.medium
def test_art_that_already_fits_keeps_its_original_dimensions():
    with TestClient(app) as client:
        response = client.post(
            "/images",
            json={"frame_text": "ABCD", "inner_text": "A", "outer_text": "B"},
        )

    assert response.status_code == 200
    with Image.open(BytesIO(response.content)) as image:
        assert image.size == (1600, 400)


@pytest.mark.medium
def test_extreme_requested_font_sizes_are_still_rejected():
    with TestClient(app) as client:
        response = client.post(
            "/images",
            json={
                "frame_text": "ABCDE",
                "inner_text": "A",
                "outer_text": "B",
                "frame_font_size": 128,
                "output_font_size": 64,
            },
        )

    assert response.status_code == 422
    assert "2048" in response.json()["detail"]
