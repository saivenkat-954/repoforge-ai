import io
from click.testing import BytesIOCopy


def test_bytesiocopy_tracks_bytes_copied():
    target = io.BytesIO()
    stream = BytesIOCopy(target)
    assert stream.bytes_copied == 0
    assert stream.write(b"hello") == 5
    assert stream.write(b" world") == 6
    assert stream.bytes_copied == 11
    assert target.getvalue() == b"hello world"


def test_bytesiocopy_reset_copied_count():
    stream = BytesIOCopy(io.BytesIO())
    stream.write(b"abc")
    assert stream.reset_copied_count() == 3
    assert stream.bytes_copied == 0
