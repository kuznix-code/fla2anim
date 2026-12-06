"""AniCraft (.anicraft) exporter: native vector layers, one keyframe per unchanged run of a Flash layer.

AniCraft (https://github.com/storytold/anicraft) saves a project as a JSON envelope
``{"format", "version", "generator", "paths", "document"}``. Shapes refer to SVG path strings in the
shared ``paths`` table by index. Curves are flattened to polylines (as in the Synfig exporter).
Text and masks are not exported (a warning is issued); bitmaps are embedded as PNG.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

from .. import __version__
from ..flatten import Evaluator, Fill, Img, Masked, Stroke, Text
from . import Options

FORMAT_VERSION = 3  # envelope version written: named scene timelines (readable by AniCraft builds that know v3)
MIN_STROKE = 0.5  # same hairline floor as the raster writer


def _n(v):
    """Short, round-trippable number text for path data."""
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _color(rgba):
    r, g, b, a = rgba
    return {"r": r / 255.0, "g": g / 255.0, "b": b / 255.0, "a": a / 255.0}


def _loop_path(points, closed):
    cmds = [f"M{_n(points[0][0])} {_n(points[0][1])}"]
    cmds.extend(f"L{_n(x)} {_n(y)}" for x, y in points[1:])
    if closed:
        cmds.append("Z")
    return "".join(cmds)


class _Builder:
    """Collects the path table, bitmaps and the id counter shared by layers, elements and bitmaps."""

    def __init__(self):
        self.paths = {}  # path string -> index (insertion ordered)
        self.bitmaps = []  # AniCraft bitmap dicts
        self._bitmap_ids = {}  # Img.key -> bitmap id
        self.next_id = 1
        self.skipped = set()

    def new_id(self):
        i = self.next_id
        self.next_id += 1
        return i

    def path(self, text):
        return self.paths.setdefault(text, len(self.paths))

    def shape(self, path_text, fill, stroke, fill_rule="NonZero", transform=None, color=None):
        el = {
            "id": self.new_id(),
            "name": "",
            "transform": {"m": list(transform) if transform else [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]},
        }
        if color is not None:
            el["color"] = color
        el["kind"] = {"Shape": {"path": self.path(path_text), "fill": fill, "stroke": stroke,
                                "fill_rule": fill_rule}}
        return el

    def bitmap(self, op):
        """Library id for an image op (embedded once per library name)."""
        if op.key in self._bitmap_ids:
            return self._bitmap_ids[op.key]
        buf = io.BytesIO()
        op.image.save(buf, "PNG")
        bid = self.new_id()
        w, h = op.image.size
        self.bitmaps.append({"id": bid, "name": op.key, "width": w, "height": h,
                             "png": base64.b64encode(buf.getvalue()).decode("ascii")})
        self._bitmap_ids[op.key] = bid
        return bid

    def elements(self, ops):
        out = []
        for op in ops:
            if isinstance(op, Fill):
                loops = [l for l in op.loops if len(l) >= 3]
                if not loops:
                    continue
                path = "".join(_loop_path(l, True) for l in loops)
                # Flash holes are separate loops; the raster writer xors them, so even-odd matches.
                out.append(self.shape(path, {"Solid": _color(op.rgba)}, None, "EvenOdd"))
            elif isinstance(op, Stroke):
                if len(op.points) < 2:
                    continue
                closed = len(op.points) > 2 and op.points[0] == op.points[-1]
                pts = op.points[:-1] if closed else op.points
                stroke = {"color": _color(op.rgba), "width": max(op.width, MIN_STROKE)}
                out.append(self.shape(_loop_path(pts, closed), None, stroke))
            elif isinstance(op, Img):
                w, h = op.image.size
                color = None
                if op.alpha < 1.0:
                    color = {"alpha": op.alpha, "tint": {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0},
                             "tint_amount": 0.0}
                path = f"M0 0L{w} 0L{w} {h}L0 {h}Z"
                out.append(self.shape(path, {"Bitmap": {"bitmap": self.bitmap(op)}}, None,
                                      transform=op.matrix, color=color))
            elif isinstance(op, Masked):
                self.skipped.add("masks (masked artwork exported unmasked)")
                out.extend(self.elements(op.ops))
            elif isinstance(op, Text):
                self.skipped.add("text")
        return out


def _keyframes(b, runs):
    """Contiguous keyframes for one layer: gaps between runs become empty keyframes."""
    kfs, pos = [], 0
    for s, e, ops in runs:
        if s > pos:
            kfs.append({"start": pos, "duration": s - pos, "elements": [], "tween": None, "label": ""})
        kfs.append({"start": s, "duration": e - s, "elements": b.elements(ops), "tween": None, "label": ""})
        pos = e
    return kfs


def export_anicraft(doc, out, opts: Options, ev=None):
    ev = ev or Evaluator(doc)
    out = Path(out)
    if out.suffix.lower() != ".anicraft":
        out = out.with_suffix(".anicraft")
    out.parent.mkdir(parents=True, exist_ok=True)
    a, z = opts.frame_range(doc)
    n = z - a
    names = ev.slot_names()
    runs = [[] for _ in names]  # per slot: [start, end, ops]
    for g in range(a, z):
        layers = ev.render_layers(g)
        for i in range(len(names)):
            ops = layers[i][1] if i < len(layers) else ()
            cur = runs[i][-1] if runs[i] else None
            if ops and cur and cur[2] == ops and cur[1] == g - a:
                cur[1] = g - a + 1  # extend the contiguous run
            elif ops:
                runs[i].append([g - a, g - a + 1, ops])
        opts.tick(g - a + 1, n)

    b = _Builder()
    layers = []
    for name, rs in zip(names, runs):  # slots are bottom -> top; AniCraft lists the top layer first
        layer_id = b.new_id()
        kfs = _keyframes(b, rs)
        layers.append({"id": layer_id, "name": name, "kind": "Normal", "visible": True, "locked": False,
                       "outline": False, "keyframes": kfs})
    layers.reverse()
    for s in sorted(b.skipped):
        doc.warn(f"AniCraft export does not include {s}")

    bg = tuple(doc.bg) + (255,)
    document = {
        "stage": {"width": max(1, int(round(doc.width))), "height": max(1, int(round(doc.height))),
                  "fps": float(doc.fps), "background": _color(bg)},
        "scenes": [{"name": "Scene 1", "timeline": {"layers": layers}}],
        "library": [],
    }
    if b.bitmaps:
        document["bitmaps"] = b.bitmaps
    document["next_id"] = b.next_id
    envelope = {"format": "anicraft", "version": FORMAT_VERSION, "generator": f"fla2anim {__version__}",
                "paths": list(b.paths), "document": document}
    out.write_text(json.dumps(envelope, separators=(",", ":")), encoding="utf-8")
    return [out]
