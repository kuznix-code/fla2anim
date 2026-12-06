"""Minimal pure-Python reader for OLE2 / Compound File Binary (CFB) containers.

Legacy Flash documents (MX 2004 - CS4, and possibly older) are stored inside this container. The container
itself is documented (MS-CFB); only the Flash data inside the streams is not. This module reads the container
and nothing else. It is read-only and defensive: damaged input raises ``CfbError`` rather than looping or
allocating without bound.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

FREESECT = 0xFFFFFFFF
ENDOFCHAIN = 0xFFFFFFFE
FATSECT = 0xFFFFFFFD
DIFSECT = 0xFFFFFFFC
MAXREGSECT = 0xFFFFFFFA
NOSTREAM = 0xFFFFFFFF

TYPE_STORAGE, TYPE_STREAM, TYPE_ROOT = 1, 2, 5


class CfbError(ValueError):
    """The data is not a readable compound file."""


@dataclass
class Entry:
    name: str
    path: str          # "/"-joined path below the root, e.g. "Storage/Stream"
    kind: int          # TYPE_STORAGE / TYPE_STREAM / TYPE_ROOT
    start: int
    size: int


class CompoundFile:
    def __init__(self, data: bytes):
        self.data = data
        self._parse_header()
        self._load_fat()
        self._load_directory()
        self._load_ministream()

    @classmethod
    def open(cls, path) -> "CompoundFile":
        return cls(Path(path).read_bytes())

    # -- header / allocation tables -------------------------------------------------------------
    def _parse_header(self):
        d = self.data
        if len(d) < 512 or d[:8] != MAGIC:
            raise CfbError("not a compound file (bad signature or truncated header)")
        major = struct.unpack_from("<H", d, 26)[0]
        if struct.unpack_from("<H", d, 28)[0] != 0xFFFE:
            raise CfbError("unsupported byte order in compound file header")
        sshift, mshift = struct.unpack_from("<HH", d, 30)
        if major not in (3, 4) or sshift not in (9, 12) or mshift != 6:
            raise CfbError(f"unsupported compound file layout (version {major}, sector shift {sshift})")
        self.major = major
        self.sector_size = 1 << sshift
        self.mini_size = 1 << mshift
        (self._n_fat, self._dir_start, _tx, self._mini_cutoff, self._minifat_start, self._n_minifat,
         self._difat_start, self._n_difat) = struct.unpack_from("<IIIIIIII", d, 44)
        self._header_difat = list(struct.unpack_from("<109I", d, 76))

    def _sector(self, n: int) -> bytes:
        off = (n + 1) * self.sector_size
        if n > MAXREGSECT or off + self.sector_size > len(self.data):
            raise CfbError(f"sector {n} is outside the file (truncated or damaged)")
        return self.data[off:off + self.sector_size]

    def _load_fat(self):
        per = self.sector_size // 4
        fat_sectors = [s for s in self._header_difat if s <= MAXREGSECT]
        nxt, seen = self._difat_start, set()
        for _ in range(self._n_difat):
            if nxt > MAXREGSECT or nxt in seen:
                break
            seen.add(nxt)
            ints = struct.unpack(f"<{per}I", self._sector(nxt))
            fat_sectors += [s for s in ints[:-1] if s <= MAXREGSECT]
            nxt = ints[-1]
        fat = []
        for s in fat_sectors[:self._n_fat] if self._n_fat else fat_sectors:
            fat += struct.unpack(f"<{per}I", self._sector(s))
        if not fat:
            raise CfbError("compound file has no allocation table")
        self.fat = fat

    def _chain(self, start: int, table) -> list[int]:
        out, n = [], start
        limit = len(table) + 1
        while n <= MAXREGSECT:
            if len(out) > limit:
                raise CfbError("sector chain loops (damaged file)")
            out.append(n)
            if n >= len(table):
                raise CfbError("sector chain leaves the allocation table (damaged file)")
            n = table[n]
        return out

    def _read_chain(self, start: int) -> bytes:
        return b"".join(self._sector(s) for s in self._chain(start, self.fat))

    # -- directory ------------------------------------------------------------------------------
    def _load_directory(self):
        raw = self._read_chain(self._dir_start)
        nodes = []
        for i in range(len(raw) // 128):
            e = raw[i * 128:(i + 1) * 128]
            nlen = struct.unpack_from("<H", e, 64)[0]
            kind = e[66]
            name = e[:max(0, min(nlen, 64) - 2)].decode("utf-16-le", "replace")
            left, right, child = struct.unpack_from("<III", e, 68)
            start = struct.unpack_from("<I", e, 116)[0]
            size = struct.unpack_from("<Q", e, 120)[0]
            if self.major == 3:
                size &= 0xFFFFFFFF
            nodes.append((name, kind, left, right, child, start, size))
        if not nodes or nodes[0][1] != TYPE_ROOT:
            raise CfbError("compound file has no root entry")
        self._root = nodes[0]
        self.entries: list[Entry] = []
        seen = {0}

        def walk(idx, prefix):
            stack = [idx]  # in-order over the sibling tree
            order = []
            while stack:
                i = stack.pop()
                if i == NOSTREAM or i >= len(nodes) or i in seen:
                    continue
                seen.add(i)
                order.append(i)
                stack += [nodes[i][2], nodes[i][3]]
            for i in sorted(order):
                name, kind, _l, _r, child, start, size = nodes[i]
                path = f"{prefix}{name}"
                self.entries.append(Entry(name, path, kind, start, size))
                if kind == TYPE_STORAGE:
                    walk(child, path + "/")

        walk(nodes[0][4], "")

    def _load_ministream(self):
        _n, _k, _l, _r, _c, start, size = self._root
        self._ministream = self._read_chain(start)[:size] if start <= MAXREGSECT else b""
        self._minifat = []
        if self._n_minifat and self._minifat_start <= MAXREGSECT:
            raw = self._read_chain(self._minifat_start)
            self._minifat = list(struct.unpack(f"<{len(raw) // 4}I", raw[:len(raw) // 4 * 4]))

    # -- public api -----------------------------------------------------------------------------
    def streams(self) -> list[Entry]:
        return [e for e in self.entries if e.kind == TYPE_STREAM]

    def read(self, path: str) -> bytes:
        for e in self.entries:
            if e.kind == TYPE_STREAM and e.path == path:
                return self.read_entry(e)
        raise KeyError(path)

    def read_entry(self, e: Entry) -> bytes:
        if e.size == 0:
            return b""
        if e.size < self._mini_cutoff:
            out = b"".join(
                self._ministream[s * self.mini_size:(s + 1) * self.mini_size]
                for s in self._chain(e.start, self._minifat))
        else:
            out = self._read_chain(e.start)
        if len(out) < e.size:
            raise CfbError(f"stream {e.path!r} is shorter than its recorded size (damaged file)")
        return out[:e.size]
