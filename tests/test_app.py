import datetime
import io
import struct
import sys
from pathlib import Path

import piexif
import pytest

from picorganizer import app


def _make_box(box_type: bytes, payload: bytes, extended_size: bool = False) -> bytes:
    if extended_size:
        return struct.pack(">I4sQ", 1, box_type, 16 + len(payload)) + payload
    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


def _make_mp4(creation_utc: datetime.datetime | None, version: int = 0, extended_mdat: bool = False) -> bytes:
    ftyp = _make_box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    mdat = _make_box(b"mdat", b"\x00" * 16, extended_size=extended_mdat)

    if creation_utc is None:
        seconds = 0
    else:
        seconds = int((creation_utc - app.MP4_EPOCH).total_seconds())

    if version == 0:
        mvhd_payload = struct.pack(">B3sII", 0, b"\x00\x00\x00", seconds, seconds) + b"\x00" * 88
    else:
        mvhd_payload = struct.pack(">B3sQQ", 1, b"\x00\x00\x00", seconds, seconds) + b"\x00" * 92

    mvhd = _make_box(b"mvhd", mvhd_payload)
    moov = _make_box(b"moov", mvhd)
    return ftyp + mdat + moov


def _make_jpeg_with_exif(exif_date: bytes | None) -> bytes:
    # Minimal 1x1 JPEG bytes (SOI + APP0 + EOI) sufficient for piexif.insert
    minimal_jpeg = (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        b"\xff\xdb\x00C\x00" + b"\x01" * 64 +
        b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00"
        b"\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
        b"\xff\xda\x00\x08\x01\x01\x00\x00?\x00\x7f\xff\xd9"
    )
    if exif_date is None:
        return minimal_jpeg

    exif_dict = {"0th": {}, "Exif": {piexif.ExifIFD.DateTimeOriginal: exif_date}, "GPS": {}, "1st": {}}
    exif_bytes = piexif.dump(exif_dict)
    out = io.BytesIO()
    piexif.insert(exif_bytes, minimal_jpeg, out)
    return out.getvalue()


def test_get_file_list_skips_hidden_and_dirs(tmp_path: Path):
    (tmp_path / ".temp-123.mp4").write_bytes(b"")
    (tmp_path / "subdir").mkdir()
    (tmp_path / "b.mp4").write_bytes(b"x")
    (tmp_path / "a.jpg").write_bytes(b"y")

    assert app.get_file_list(str(tmp_path)) == [
        str(tmp_path / "a.jpg"),
        str(tmp_path / "b.mp4"),
    ]


def test_move_jpg_and_jpeg(tmp_path: Path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()

    img1 = src / "photo.jpg"
    img1.write_bytes(_make_jpeg_with_exif(b"2026:10:02 14:53:26"))
    img2 = src / "photo2.jpeg"
    img2.write_bytes(_make_jpeg_with_exif(b"2025:03:09 08:00:00"))

    app.move_files(app.get_file_list(str(src)), str(dst))

    assert not img1.exists()
    assert not img2.exists()
    assert (dst / "2026" / "10" / "photo.jpg").is_file()
    assert (dst / "2025" / "03" / "photo2.jpeg").is_file()


def test_get_image_datetime_stops_on_first_match(tmp_path: Path, monkeypatch):
    img = tmp_path / "dup_tag.jpg"
    img.write_bytes(b"placeholder")

    monkeypatch.setattr(
        piexif,
        "load",
        lambda _: {
            "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2026:10:02 14:53:26\x00"},
            "0th": {piexif.ExifIFD.DateTimeOriginal: b"2020:01:01 00:00:00"},
            "GPS": {},
            "1st": {},
        },
    )
    assert app.get_image_datetime(str(img)) == datetime.datetime(2026, 10, 2, 14, 53, 26)


def test_move_mp4_and_mov_v0_and_v1(tmp_path: Path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()

    ts_v0 = datetime.datetime(2026, 10, 5, 10, 37, 1, tzinfo=datetime.timezone.utc)
    expected_v0 = ts_v0.astimezone()
    mp4 = src / "clip.mp4"
    mp4.write_bytes(_make_mp4(ts_v0, version=0))

    ts_v1 = datetime.datetime(2024, 7, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)
    expected_v1 = ts_v1.astimezone()
    mov = src / "clip.mov"
    mov.write_bytes(_make_mp4(ts_v1, version=1, extended_mdat=True))

    app.move_files(app.get_file_list(str(src)), str(dst))

    assert not mp4.exists()
    assert not mov.exists()
    assert (dst / str(expected_v0.year) / expected_v0.strftime("%m") / "clip.mp4").is_file()
    assert (dst / str(expected_v1.year) / expected_v1.strftime("%m") / "clip.mov").is_file()


def test_skips_corrupt_empty_and_no_metadata_files(tmp_path: Path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()

    (src / "empty.mp4").write_bytes(b"")
    (src / "zero_time.mp4").write_bytes(_make_mp4(None))
    (src / "bad.jpg").write_bytes(b"not a jpeg")
    (src / "no_exif.jpg").write_bytes(_make_jpeg_with_exif(None))
    (src / "notes.txt").write_text("ignore me")

    app.move_files(app.get_file_list(str(src)), str(dst))

    assert len(list(src.iterdir())) == 5
    assert list(dst.iterdir()) == []


def test_does_not_overwrite_existing_destination_file(tmp_path: Path, capsys):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    existing_dir = dst / "2026" / "10"
    existing_dir.mkdir(parents=True)
    (existing_dir / "dup.jpg").write_bytes(b"original-content")

    src_file = src / "dup.jpg"
    src_file.write_bytes(_make_jpeg_with_exif(b"2026:10:02 14:53:26"))

    app.move_files([str(src_file)], str(dst))

    assert src_file.is_file()
    assert (existing_dir / "dup.jpg").read_bytes() == b"original-content"
    assert "already exists" in capsys.readouterr().out


def test_ensure_destination_folder_logs_actual_directory_names(tmp_path: Path, capsys):
    dt = datetime.datetime(2026, 10, 2, 14, 53, 26)
    result = app.ensure_destination_folder(str(tmp_path), dt)
    out = capsys.readouterr().out

    year_dir = str(tmp_path / "2026")
    month_dir = str(tmp_path / "2026" / "10")
    assert result == month_dir
    assert f"Successfully created the directory {year_dir}" in out
    assert f"Successfully created the directory {month_dir}" in out


def test_main_validates_args_and_origin(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["app.py"])
    with pytest.raises(SystemExit) as exc:
        app.main()
    assert exc.value.code == 1

    monkeypatch.setattr(sys, "argv", ["app.py", str(tmp_path / "missing"), str(tmp_path / "dst")])
    with pytest.raises(SystemExit) as exc:
        app.main()
    assert exc.value.code == 1


def test_main_end_to_end_moves_image_and_video(tmp_path: Path, monkeypatch):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()

    (src / "img.jpg").write_bytes(_make_jpeg_with_exif(b"2026:10:02 14:53:26"))
    ts_utc = datetime.datetime(2026, 10, 5, 10, 37, 1, tzinfo=datetime.timezone.utc)
    expected_vid = ts_utc.astimezone()
    (src / "vid.mp4").write_bytes(_make_mp4(ts_utc, version=0))

    monkeypatch.setattr(sys, "argv", ["app.py", str(src), str(dst)])
    app.main()

    assert (dst / "2026" / "10" / "img.jpg").is_file()
    assert (dst / str(expected_vid.year) / expected_vid.strftime("%m") / "vid.mp4").is_file()


def test_error_messages_include_oserror_details(tmp_path: Path, monkeypatch, capsys):
    def fail_makedirs(*args, **kwargs):
        raise FileExistsError(17, "File exists")

    monkeypatch.setattr(app.os, "makedirs", fail_makedirs)
    result = app.ensure_destination_folder(str(tmp_path), datetime.datetime(2026, 10, 2, 14, 53, 26))
    assert result is None
    assert "File exists" in capsys.readouterr().out

    monkeypatch.undo()
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    img = src / "photo.jpg"
    img.write_bytes(_make_jpeg_with_exif(b"2026:10:02 14:53:26"))

    def fail_move(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(app.shutil, "move", fail_move)
    app.move_files([str(img)], str(dst))
    assert "Permission denied" in capsys.readouterr().out
