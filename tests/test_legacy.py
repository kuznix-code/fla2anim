"""Compound-file reader and legacy-container foundation (no real legacy .fla needed: containers are built here)."""
import struct

import pytest

from fla2anim import cli, legacy, xfl
from fla2anim.cfb import MAGIC, CfbError, CompoundFile
from fla2anim.model import UnsupportedFormatError

FREE, END, FATSECT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
NONE = 0xFFFFFFFF
BIG = bytes((i * 7) % 251 for i in range(5000))          # >= 4096: regular sectors
SMALL = b"CPicPage" + bytes(range(92))                    # < 4096: mini stream


def _dirent(name, kind, left=NONE, right=NONE, child=NONE, start=0, size=0):
    raw = name.encode("utf-16-le")
    e = raw.ljust(64, b"\0") + struct.pack("<H", len(raw) + 2 if name else 0)
    e += bytes([kind, 1]) + struct.pack("<III", left, right, child) + b"\0" * 16 + b"\0" * 4
    e += b"\0" * 16 + struct.pack("<IQ", start, size)
    return e


def build_cfb(big=BIG, small=SMALL):
    n_big = -(-len(big) // 512)
    fat = [FATSECT, END, END, END] + [i + 1 for i in range(4, 4 + n_big - 1)] + [END]
    fat += [FREE] * (128 - len(fat))
    mini_secs = -(-len(small) // 64)
    minifat = [i + 1 for i in range(mini_secs - 1)] + [END]
    minifat += [FREE] * (128 - len(minifat))
    ministream = small.ljust(512, b"\0")
    dirents = [
        _dirent("Root Entry", 5, child=1, start=3, size=len(small.ljust(mini_secs * 64, b"\0"))),
        _dirent("Contents", 2, right=2, start=4, size=len(big)),
        _dirent("Dir", 1, child=3),
        _dirent("Small", 2, start=0, size=len(small)),
    ]
    dirsec = b"".join(dirents).ljust(512, b"\0")
    hdr = MAGIC + b"\0" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
    hdr += struct.pack("<IIIIIIIII", 0, 1, 1, 0, 4096, 2, 1, END, 0)
    hdr += struct.pack("<I", 0) + struct.pack("<108I", *([FREE] * 108))
    assert len(hdr) == 512, len(hdr)
    return (hdr + struct.pack("<128I", *fat) + dirsec + struct.pack("<128I", *minifat) + ministream
            + big.ljust(n_big * 512, b"\0"))


def test_reads_regular_and_mini_streams():
    cf = CompoundFile(build_cfb())
    assert {e.path for e in cf.streams()} == {"Contents", "Dir/Small"}
    assert cf.read("Contents") == BIG
    assert cf.read("Dir/Small") == SMALL


def test_truncated_container_raises_cfb_error():
    with pytest.raises(CfbError):
        CompoundFile(build_cfb()[:1024])


def test_not_a_container():
    with pytest.raises(CfbError):
        CompoundFile(b"PK\x03\x04" + b"\0" * 600)


def test_inspect_reports_streams_without_claiming_a_version(tmp_path):
    p = tmp_path / "old.fla"
    p.write_bytes(build_cfb())
    info = legacy.inspect(p)
    assert info.error is None and info.version_hint is None
    small = next(s for s in info.streams if s.path == "Dir/Small")
    assert "CPicPage" in small.class_tokens
    assert "not identified" in legacy.describe(info)


def test_inspect_survives_garbage_after_magic(tmp_path):
    p = tmp_path / "junk.fla"
    p.write_bytes(MAGIC + b"\0" * 100)
    info = legacy.inspect(p)
    assert info.error and not info.streams
    with pytest.raises(UnsupportedFormatError, match="legacy binary"):
        xfl.load(p)


def test_extract_streams(tmp_path):
    p = tmp_path / "old.fla"
    p.write_bytes(build_cfb())
    files = legacy.extract_streams(p, tmp_path / "out")
    assert sorted(f.name for f in files) == ["Contents.bin", "Dir_Small.bin"]
    assert (tmp_path / "out" / "Contents.bin").read_bytes() == BIG


def test_cli_info_and_extract_on_legacy(tmp_path, capsys):
    p = tmp_path / "old.fla"
    p.write_bytes(build_cfb())
    assert cli.main([str(p), "--info"]) == 0
    assert "Contents" in capsys.readouterr().out
    assert cli.main([str(p), "--extract-legacy", str(tmp_path / "d")]) == 0
    assert (tmp_path / "d" / "Contents.bin").exists()


def test_cli_convert_legacy_still_rejected(tmp_path, capsys):
    p = tmp_path / "old.fla"
    p.write_bytes(build_cfb())
    assert cli.main([str(p), "-t", "svg"]) == 1
    assert "legacy binary" in capsys.readouterr().err
