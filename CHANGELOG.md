# Changelog

## 0.1.2
- Gradient fills are now drawn as real gradients (linear and radial, per-stop alpha, pad / reflect / repeat spread,
  correct under symbol transforms) in PNG, SVG, Harmony, OpenToonz and Pencil2D output. Synfig, SWF and AniCraft
  still use the flat average colour.
- New option `--include-hidden`: also export layers that are hidden in Flash.
- Foundation for legacy (pre-CS5) `.fla` support: a pure-Python OLE/compound-file reader (`fla2anim.cfb`) and
  `fla2anim.legacy`. `--info` on a legacy file prints its container streams; `--extract-legacy DIR` writes
  them out. Legacy files still cannot be converted: the Flash data inside is not decoded and no version is
  identified yet (both need real sample files).
- New exporter `-t anicraft`: writes an [AniCraft](https://github.com/storytold/anicraft) `.anicraft` project
  (envelope version 3) with native vector shapes (fills with holes, strokes), embedded PNG bitmaps with alpha,
  one keyframe per unchanged run of a Flash layer, and the Flash stage colour as the document background.
  Curves are flattened to polylines; masks and text are not exported (a warning is printed).

## 0.1.1
Bug-fix release.

- Fix crash (raw `BadZipFile` traceback) on CS5+ `.fla` files whose zip central directory is damaged or
  truncated. Entries are now recovered from the local file headers, with a warning.
- Detect the input format by magic bytes before choosing a reader.
- Clearer error for legacy binary `.fla` (Flash 5 - CS4, including Flash 8): still unsupported, now says so.
- Unexpected errors now print a one-line message instead of a traceback; add `--debug` for the full traceback.

## 0.1.0
First release.

- Reads CS5+ `.fla` (zip/XFL) and uncompressed `.xfl` projects.
- Evaluates timelines: shapes (fills, strokes, curves, holes, shared edges), rectangle/oval primitives,
  groups, nested graphic/movie-clip/button symbols, classic motion tweens (with easing and rotation),
  mask layers, alpha/tint/brightness colour effects, PNG/JPEG library bitmaps, basic static text, multiple scenes.
- Exporters: `pencil2d` (.pclx), `synfig` (.sif), `swf` (version 3+, default 5), `opentoonz` (PNG sequence),
  `harmony` (PNG + SVG sequences), `png`, `svg`.
- Legacy binary `.fla` (Flash 5 - CS4) is detected and rejected with a clear message.
