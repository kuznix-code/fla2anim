"""Foundation for reading legacy (pre-CS5) binary Flash documents.

What exists today: the compound-file container is read (see ``cfb``), its streams are listed, and some
neutral evidence about each stream is collected. What does NOT exist yet: a decoder for the Flash data inside
the streams (shapes, timelines, library). That format is undocumented and has to be reverse-engineered from
real files saved by each Flash version, so ``version_hint`` is deliberately ``None`` until a signature has
been verified against a real sample. Nothing here guesses a version.

``describe`` and ``extract_streams`` exist to make collecting that reverse-engineering data easy:
``fla2anim old.fla --info`` prints the report, ``--extract-legacy DIR`` dumps every stream to disk.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .cfb import MAGIC, CfbError, CompoundFile

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_CLASS_TOKEN = re.compile(rb"C[A-Z][A-Za-z]{3,30}")  # MFC-style class names, e.g. CPicPage
_SAMPLE = 64 * 1024  # bytes of a stream scanned for evidence


@dataclass
class StreamInfo:
    path: str
    size: int
    head: bytes                      # first 16 bytes
    class_tokens: list[str] = field(default_factory=list)


@dataclass
class LegacyInfo:
    container_version: int | None
    streams: list[StreamInfo]
    version_hint: str | None = None  # stays None until verified against real files
    error: str | None = None         # set when the container could not be read


def is_legacy_file(path) -> bool:
    try:
        with Path(path).open("rb") as f:
            return f.read(8) == MAGIC
    except OSError:
        return False


def inspect(path) -> LegacyInfo:
    """Read the container and collect evidence. Never raises for damaged input; see ``LegacyInfo.error``."""
    try:
        cf = CompoundFile.open(path)
    except (CfbError, OSError) as e:
        return LegacyInfo(None, [], error=str(e))
    infos = []
    for e in cf.streams():
        try:
            data = cf.read_entry(e)
        except CfbError as err:
            return LegacyInfo(cf.major, infos, error=str(err))
        tokens = sorted({m.decode("ascii") for m in _CLASS_TOKEN.findall(data[:_SAMPLE])})[:12]
        infos.append(StreamInfo(e.path, e.size, data[:16], tokens))
    return LegacyInfo(cf.major, infos)


def describe(info: LegacyInfo) -> str:
    lines = ["legacy binary Flash document (compound file container)"]
    if info.error:
        lines.append(f"  container could not be fully read: {info.error}")
    if info.container_version:
        lines.append(f"  container version: {info.container_version}")
    lines.append(f"  flash version: {info.version_hint or 'not identified (no verified signature yet)'}")
    lines.append(f"  streams: {len(info.streams)}")
    for s in info.streams:
        extra = f"  classes: {', '.join(s.class_tokens)}" if s.class_tokens else ""
        lines.append(f"    {s.path}  {s.size} bytes  head={s.head.hex(' ')}{extra}")
    lines.append("  The contents of these streams cannot be converted yet. Please share this report "
                 "and the file when asking for support for this Flash version.")
    return "\n".join(lines)


def extract_streams(path, out_dir) -> list[Path]:
    """Write every stream of a legacy file to ``out_dir`` (sanitised names) for reverse engineering."""
    cf = CompoundFile.open(path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written, used = [], set()
    for e in cf.streams():
        name = _SAFE.sub("_", e.path).strip("._") or "stream"
        base, n = name, 1
        while name in used:
            n += 1
            name = f"{base}_{n}"
        used.add(name)
        p = out / (name + ".bin")
        p.write_bytes(cf.read_entry(e))
        written.append(p)
    return written
