import pytest

from app.rtsp_url import mask_password, validate_rtsp_url


@pytest.mark.parametrize(
    ("url", "masked"),
    [
        ("rtsp://user:pass@cam.local:554/stream1", "rtsp://user:***@cam.local:554/stream1"),
        ("rtsp://user:p@ss@cam.local/s", "rtsp://user:***@cam.local/s"),  # '@' in the password
        ("rtsps://cam.local/s", "rtsps://cam.local/s"),  # no credentials
        ("rtsp://user@cam.local/s", "rtsp://user@cam.local/s"),  # user without password
    ],
)
def test_mask_password(url, masked):
    assert mask_password(url) == masked


@pytest.mark.parametrize(
    "url", ["rtsp://rtsp-sim:8554/cam01", " RTSP://10.0.0.5/live ", "rtsps://u:p@cam/s?ch=1"]
)
def test_validate_accepts(url):
    assert validate_rtsp_url(url) == url.strip()


@pytest.mark.parametrize(
    "url", ["http://cam/s", "rtsp:///s", "rtsp://cam:99999/s", "rtsp://cam/a b", "cam01"]
)
def test_validate_rejects(url):
    with pytest.raises(ValueError):
        validate_rtsp_url(url)
