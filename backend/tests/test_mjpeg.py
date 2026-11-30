from app.streaming.mjpeg import MjpegSplitter

A = b"\xff\xd8" + b"image-a" + b"\xff\xd9"
B = b"\xff\xd8" + b"image-b \xff\x00 stuffed" + b"\xff\xd9"  # FF 00: JPEG byte stuffing


def test_several_images_in_one_chunk():
    assert MjpegSplitter().feed(A + B) == [A, B]


def test_images_cut_at_every_possible_position():
    data = A + B
    for cut in range(1, len(data)):  # includes cuts inside the FF D8 and FF D9 markers
        splitter = MjpegSplitter()
        assert splitter.feed(data[:cut]) + splitter.feed(data[cut:]) == [A, B], cut


def test_garbage_is_dropped_but_a_trailing_ff_is_kept():
    splitter = MjpegSplitter()
    assert splitter.feed(b"junk \xff") == []
    assert splitter.feed(A[1:]) == [A]  # that 0xFF was the first half of the SOI marker


def test_an_image_without_end_is_dropped_and_the_stream_resynchronises():
    splitter = MjpegSplitter(max_image_bytes=100)
    assert splitter.feed(b"\xff\xd8" + b"x" * 200) == []
    assert splitter.feed(A) == [A]
