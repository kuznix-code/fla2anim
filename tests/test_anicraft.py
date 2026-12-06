"""AniCraft (.anicraft) exporter, added in 0.1.2."""
import base64
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
from fixtures import NS, frame, layer, make_fla  # noqa: E402

from fla2anim import __version__, cli, xfl  # noqa: E402
from fla2anim.export import Options  # noqa: E402
from fla2anim.export.anicraft import export_anicraft  # noqa: E402


@pytest.fixture()
def fla(tmp_path):
    return make_fla(tmp_path / "t.fla")


@pytest.fixture()
def doc(fla):
    return xfl.load(fla)


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _walk_elements(env):
    for scene in env["document"]["scenes"]:
        for lay in scene["timeline"]["layers"]:
            for kf in lay["keyframes"]:
                for el in kf["elements"]:
                    yield lay, kf, el


def test_version_is_0_1_2():
    assert __version__ == "0.1.2"
    assert 'version = "0.1.2"' in (Path(__file__).parent.parent / "pyproject.toml").read_text()


def test_envelope_and_stage(doc, tmp_path):
    (out,) = export_anicraft(doc, tmp_path / "a.anicraft", Options())
    env = _load(out)
    assert list(env)[:4] == ["format", "version", "generator", "paths"]  # paths precede the document
    assert env["format"] == "anicraft" and env["version"] == 3
    assert env["generator"] == f"fla2anim {__version__}"
    stage = env["document"]["stage"]
    assert (stage["width"], stage["height"], stage["fps"]) == (200, 100, 12.0)
    assert stage["background"] == {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
    assert len(env["document"]["scenes"]) == 1


def test_extension_is_forced(doc, tmp_path):
    (out,) = export_anicraft(doc, tmp_path / "noext", Options())
    assert out.suffix == ".anicraft" and out.exists()


def test_layers_keyframes_and_ids(doc, tmp_path):
    (out,) = export_anicraft(doc, tmp_path / "a.anicraft", Options())
    env = _load(out)
    layers = env["document"]["scenes"][0]["timeline"]["layers"]
    # AniCraft lists the top layer first, so the Flash bottom layer ("bg") is last
    assert layers[-1]["name"] == "bg"
    ids = [l["id"] for l in layers]
    n_paths = len(env["paths"])
    for lay in layers:
        pos = 0
        for kf in lay["keyframes"]:  # contiguous, sorted, no overlap
            assert kf["start"] == pos and kf["duration"] >= 1
            pos = kf["start"] + kf["duration"]
        assert pos <= 10
    for _, _, el in _walk_elements(env):
        ids.append(el["id"])
        shape = el["kind"]["Shape"]
        assert 0 <= shape["path"] < n_paths
        assert len(el["transform"]["m"]) == 6
    assert len(ids) == len(set(ids)) and max(ids) < env["document"]["next_id"]


def test_unchanged_runs_are_one_keyframe(doc, tmp_path):
    (out,) = export_anicraft(doc, tmp_path / "a.anicraft", Options())
    env = _load(out)
    bg = [l for l in env["document"]["scenes"][0]["timeline"]["layers"] if l["name"] == "bg"][0]
    assert len(bg["keyframes"]) == 1 and bg["keyframes"][0]["duration"] == 10


def test_paths_are_absolute_svg_and_shared(doc, tmp_path):
    (out,) = export_anicraft(doc, tmp_path / "a.anicraft", Options())
    env = _load(out)
    assert len(set(env["paths"])) == len(env["paths"])
    for p in env["paths"]:
        assert p[0] == "M" and set(p) <= set("MLZ0123456789.- ")
    # the 200x100 background rectangle, in Flash pixel coordinates
    assert any("L200 0" in p and "L200 100" in p for p in env["paths"])


def test_fill_and_stroke_shapes(doc, tmp_path):
    (out,) = export_anicraft(doc, tmp_path / "a.anicraft", Options())
    env = _load(out)
    shapes = [el["kind"]["Shape"] for _, _, el in _walk_elements(env)]
    fills = [s for s in shapes if s["fill"]]
    strokes = [s for s in shapes if s["stroke"]]
    assert fills and strokes
    assert all(s["fill_rule"] == "EvenOdd" and s["stroke"] is None for s in fills)
    assert all(s["fill"] is None and s["stroke"]["width"] >= 0.5 for s in strokes)
    red = [s for s in fills if s["fill"]["Solid"] == {"r": 1.0, "g": 0.0, "b": 0.0, "a": 1.0}]
    assert red  # the ball


def test_holes_are_separate_subpaths(tmp_path):
    from fixtures import rect_edges, shape
    outer = rect_edges(0, 0, 100, 100)
    hole = "".join(
        e.replace('fillStyle1="1"', 'fillStyle0="1"')
        for e in rect_edges(30, 30, 40, 40).replace("/>", "/>\n").splitlines())
    xml = shape("#FF0000", outer + hole)
    d = _doc_from(tmp_path, layer("a", [frame(0, 1, xml)]))
    (out,) = export_anicraft(d, tmp_path / "h.anicraft", Options())
    env = _load(out)
    (el,) = [e for _, _, e in _walk_elements(env)]
    path = env["paths"][el["kind"]["Shape"]["path"]]
    assert path.count("M") == 2 and path.count("Z") == 2


def _doc_from(tmp_path, layers_xml, extra_doc=""):
    xml = (f'<DOMDocument {NS} width="200" height="100" frameRate="12">{extra_doc}'
           f'<timelines><DOMTimeline name="Scene 1"><layers>{layers_xml}</layers></DOMTimeline></timelines></DOMDocument>')
    p = tmp_path / "c.fla"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("DOMDocument.xml", xml)
    return xfl.load(p)


def test_gaps_become_empty_keyframes(tmp_path):
    from fixtures import rect_edges, shape
    sq = shape("#00FF00", rect_edges(0, 0, 10, 10))
    d = _doc_from(tmp_path, layer("a", [frame(0, 2, ""), frame(2, 2, sq), frame(4, 2, ""), frame(6, 2, sq)]))
    (out,) = export_anicraft(d, tmp_path / "g.anicraft", Options())
    lay = _load(out)["document"]["scenes"][0]["timeline"]["layers"][0]
    spans = [(k["start"], k["duration"], len(k["elements"])) for k in lay["keyframes"]]
    assert spans == [(0, 2, 0), (2, 2, 1), (4, 2, 0), (6, 2, 1)]


def test_bitmap_is_embedded_once_as_png(tmp_path):
    buf = io.BytesIO()
    Image.new("RGBA", (10, 8), (0, 255, 0, 255)).save(buf, "PNG")
    inst = ('<DOMBitmapInstance libraryItemName="g.png"><matrix><Matrix a="2" d="2" tx="30" ty="20"/>'
            "</matrix></DOMBitmapInstance>")
    xml = (f'<DOMDocument {NS} width="100" height="100" frameRate="12"><media><DOMBitmapItem name="g.png" '
           'href="g.png"/></media><timelines><DOMTimeline name="S"><layers>'
           + layer("a", [frame(0, 1, inst), frame(1, 1, inst)])  # same image on two keyframes
           + "</layers></DOMTimeline></timelines></DOMDocument>")
    p = tmp_path / "b.fla"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("DOMDocument.xml", xml)
        z.writestr("LIBRARY/g.png", buf.getvalue())
    d = xfl.load(p)
    (out,) = export_anicraft(d, tmp_path / "b.anicraft", Options())
    env = _load(out)
    (bm,) = env["document"]["bitmaps"]
    assert (bm["width"], bm["height"], bm["name"]) == (10, 8, "g.png")
    png = Image.open(io.BytesIO(base64.b64decode(bm["png"])))
    assert png.size == (10, 8) and png.getpixel((0, 0)) == (0, 255, 0, 255)
    els = [e for _, _, e in _walk_elements(env)]
    assert els and all(e["kind"]["Shape"]["fill"] == {"Bitmap": {"bitmap": bm["id"]}} for e in els)
    assert els[0]["transform"]["m"] == [2.0, 0.0, 0.0, 2.0, 30.0, 20.0]
    assert env["paths"][els[0]["kind"]["Shape"]["path"]] == "M0 0L10 0L10 8L0 8Z"


def test_masks_and_text_warn_not_crash(tmp_path):
    from fixtures import rect_edges, shape
    text = ('<DOMStaticText><matrix><Matrix tx="5" ty="5"/></matrix><textRuns><DOMTextRun>'
            "<characters>hi</characters><textAttrs><DOMTextAttrs size=\"12\" fillColor=\"#000000\"/>"
            "</textAttrs></DOMTextRun></textRuns></DOMStaticText>")
    layers = (layer("t", [frame(0, 1, text)])
              + layer("masked", [frame(0, 1, shape("#00AA00", rect_edges(0, 0, 50, 50)))], 'parentLayerIndex="2"')
              + layer("mask", [frame(0, 1, shape("#000000", rect_edges(10, 10, 20, 20)))], 'layerType="mask"'))
    d = _doc_from(tmp_path, layers)
    (out,) = export_anicraft(d, tmp_path / "m.anicraft", Options())
    assert out.exists()
    assert any("AniCraft export does not include masks" in w for w in d.warnings)
    assert any("AniCraft export does not include text" in w for w in d.warnings)


def test_frame_range(doc, tmp_path):
    (out,) = export_anicraft(doc, tmp_path / "r.anicraft", Options(frames=(2, 5)))
    env = _load(out)
    for lay in env["document"]["scenes"][0]["timeline"]["layers"]:
        assert sum(k["duration"] for k in lay["keyframes"]) <= 3


def test_cli_target(fla, tmp_path, capsys):
    assert "anicraft" in _targets(capsys)
    out = tmp_path / "o.anicraft"
    assert cli.main([str(fla), "-t", "anicraft", "-o", str(out), "-q"]) == 0
    assert _load(out)["format"] == "anicraft"
    default = tmp_path / "t.anicraft"  # default output name next to the input
    assert cli.main([str(fla), "-t", "anicraft", "-q"]) == 0 and default.exists()


def _targets(capsys):
    assert cli.main(["--list-targets"]) == 0
    return capsys.readouterr().out
