"""Gradient fills and --include-hidden (0.1.2)."""
import zipfile

import pytest

from fla2anim import cli, xfl
from fla2anim.export.svg import ops_to_svg
from fla2anim.flatten import Evaluator, Fill
from fla2anim.raster import render_ops
from tests.fixtures import NS, frame, layer, rect_edges

A = 200 / 1638.4  # gradient-space (1638.4 px wide) -> 200 px wide shape


def _grad_fill(kind="LinearGradient", extra="", stops=None):
    stops = stops or [(0, "#FF0000", 1), (1, "#0000FF", 1)]
    entries = "".join(f'<GradientEntry ratio="{r}" color="{c}" alpha="{a}"/>' for r, c, a in stops)
    return (f'<FillStyle index="1"><{kind} {extra}><matrix><Matrix a="{A}" d="{A}" tx="100" ty="50"/></matrix>'
            f'{entries}</{kind}></FillStyle>')


def _make(tmp_path, fill_xml, layers_extra="", name="g.fla"):
    shape = (f'<DOMShape><fills>{fill_xml}</fills><edges>{rect_edges(0, 0, 200, 100)}</edges></DOMShape>')
    layers = layer("art", [frame(0, 1, shape)]) + layers_extra
    dom = (f'<DOMDocument {NS} width="200" height="100" frameRate="12"><timelines><DOMTimeline name="S">'
           f'<layers>{layers}</layers></DOMTimeline></timelines></DOMDocument>')
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("DOMDocument.xml", dom)
    return p


def px(im, x, y):
    return im.getpixel((x, y))


def test_linear_gradient_renders_left_to_right(tmp_path):
    doc = xfl.load(_make(tmp_path, _grad_fill()))
    ops = Evaluator(doc).frame_ops(0)
    assert isinstance(ops[0], Fill) and ops[0].grad and ops[0].grad[0] == "linear"
    im = render_ops(ops, 200, 100, 1.0, None)
    left, mid, right = px(im, 3, 50), px(im, 100, 50), px(im, 196, 50)
    assert left[0] > 230 and left[2] < 25
    assert right[2] > 230 and right[0] < 25
    assert 100 < mid[0] < 160 and 100 < mid[2] < 160


def test_radial_gradient_centre_to_edge(tmp_path):
    doc = xfl.load(_make(tmp_path, _grad_fill("RadialGradient")))
    im = render_ops(Evaluator(doc).frame_ops(0), 200, 100, 1.0, None)
    centre, edge = px(im, 100, 50), px(im, 3, 50)
    assert centre[0] > 240 and centre[2] < 15       # stop 0 at the centre
    assert edge[2] > edge[0]                         # tends toward stop 1 outward


def test_gradient_alpha_and_hard_stops(tmp_path):
    stops = [(0, "#00FF00", 0), (1, "#00FF00", 1)]
    doc = xfl.load(_make(tmp_path, _grad_fill(stops=stops)))
    im = render_ops(Evaluator(doc).frame_ops(0), 200, 100, 1.0, None)
    assert px(im, 3, 50)[3] < 30 and px(im, 196, 50)[3] > 225


def test_repeat_spread_wraps(tmp_path):
    fill = (f'<FillStyle index="1"><LinearGradient spreadMethod="repeat"><matrix><Matrix a="{A / 4}" d="{A}" '
            f'tx="25" ty="50"/></matrix><GradientEntry ratio="0" color="#000000"/>'
            f'<GradientEntry ratio="1" color="#FFFFFF"/></LinearGradient></FillStyle>')
    doc = xfl.load(_make(tmp_path, fill))
    im = render_ops(Evaluator(doc).frame_ops(0), 200, 100, 1.0, None)
    assert px(im, 5, 50)[0] < 60 and px(im, 45, 50)[0] > 200   # dark -> light across one period
    assert px(im, 55, 50)[0] < 60                                # then it starts over


def test_gradient_follows_instance_transform(tmp_path):
    """A gradient inside a scaled symbol must scale with it (matrix is composed with the instance)."""
    p = tmp_path / "sym.fla"
    shape = f'<DOMShape><fills>{_grad_fill()}</fills><edges>{rect_edges(0, 0, 200, 100)}</edges></DOMShape>'
    sym = (f'<DOMSymbolItem {NS} name="S" symbolType="graphic"><timeline><DOMTimeline name="S"><layers>'
           + layer("l", [frame(0, 1, shape)]) + '</layers></DOMTimeline></timeline></DOMSymbolItem>')
    inst = ('<DOMSymbolInstance libraryItemName="S" symbolType="graphic"><matrix>'
            '<Matrix a="0.5" d="0.5" tx="50" ty="25"/></matrix></DOMSymbolInstance>')
    dom = (f'<DOMDocument {NS} width="200" height="100" frameRate="12"><symbols><Include href="S.xml"/></symbols>'
           f'<timelines><DOMTimeline name="S"><layers>{layer("a", [frame(0, 1, inst)])}</layers>'
           '</DOMTimeline></timelines></DOMDocument>')
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("DOMDocument.xml", dom)
        z.writestr("LIBRARY/S.xml", sym)
    im = render_ops(Evaluator(xfl.load(p)).frame_ops(0), 200, 100, 1.0, None)
    assert px(im, 53, 50)[0] > 230 and px(im, 147, 50)[2] > 230   # shape now spans x = 50..150
    assert px(im, 20, 50)[3] == 0


def test_svg_contains_real_gradient(tmp_path):
    doc = xfl.load(_make(tmp_path, _grad_fill()))
    svg = ops_to_svg(Evaluator(doc).frame_ops(0), 200, 100)
    assert "<linearGradient" in svg and 'fill="url(#g1)"' in svg and "stop-color" in svg


def test_solid_fills_unchanged(tmp_path):
    doc = xfl.load(_make(tmp_path, '<FillStyle index="1"><SolidColor color="#FF0000"/></FillStyle>'))
    (op,) = Evaluator(doc).frame_ops(0)
    assert op.grad is None and op.rgba == (255, 0, 0, 255)


HIDDEN = layer("secret", [frame(0, 1, '<DOMShape><fills><FillStyle index="1"><SolidColor color="#00FF00"/>'
                                      f'</FillStyle></fills><edges>{rect_edges(0, 0, 50, 50)}</edges></DOMShape>')],
               'visible="false"')


def test_hidden_layers_skipped_by_default_and_included_on_request(tmp_path):
    p = _make(tmp_path, '<FillStyle index="1"><SolidColor color="#FF0000"/></FillStyle>', HIDDEN)
    doc = xfl.load(p)
    assert len(Evaluator(doc).frame_ops(0)) == 1
    ev = Evaluator(doc, include_hidden=True)
    assert len(ev.frame_ops(0)) == 2
    assert [n for n, _ in ev.render_layers(0)] == ["secret", "art"]
    assert "secret" in ev.slot_names()


def test_cli_include_hidden(tmp_path):
    p = _make(tmp_path, '<FillStyle index="1"><SolidColor color="#FF0000"/></FillStyle>', HIDDEN)
    a, b = tmp_path / "a", tmp_path / "b"
    assert cli.main([str(p), "-t", "svg", "-o", str(a), "-q"]) == 0
    assert cli.main([str(p), "-t", "svg", "-o", str(b), "-q", "--include-hidden"]) == 0
    sa = next(a.glob("*.svg")).read_text()
    sb = next(b.glob("*.svg")).read_text()
    assert "rgb(0,255,0)" not in sa and "rgb(0,255,0)" in sb
