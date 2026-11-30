"""Split the output of `ffmpeg -f image2pipe -c:v mjpeg` back into JPEG images."""

SOI = b"\xff\xd8"  # start of image
EOI = b"\xff\xd9"  # end of image


class MjpegSplitter:
    """Feed it pipe chunks, get back complete JPEG images.

    Searching for the end-of-image marker is safe for ffmpeg's MJPEG encoder: it writes no
    embedded thumbnails, and in the entropy-coded data every 0xFF byte is followed by 0x00
    (byte stuffing), so FF D9 only appears at the end of an image.
    """

    def __init__(self, max_image_bytes: int = 8 * 1024 * 1024) -> None:
        self._buf = bytearray()
        self._max_image_bytes = max_image_bytes

    def feed(self, chunk: bytes) -> list[bytes]:
        self._buf += chunk
        images = []
        while True:
            start = self._buf.find(SOI)
            if start < 0:
                # Drop the garbage, but keep a trailing 0xFF: it may start the next SOI marker.
                keep = 1 if self._buf.endswith(b"\xff") else 0
                del self._buf[: len(self._buf) - keep]
                return images
            end = self._buf.find(EOI, start + len(SOI))
            if end < 0:
                del self._buf[:start]
                if len(self._buf) > self._max_image_bytes:  # no end in sight: resynchronise
                    self._buf.clear()
                return images
            images.append(bytes(self._buf[start : end + len(EOI)]))
            del self._buf[: end + len(EOI)]
