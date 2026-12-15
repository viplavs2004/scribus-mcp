"""Place an SVG (e.g. a logo exported from Inkscape) as native, editable Scribus objects.

Scribus's own SVG importer (``placeSVG``) turns the file into polygons / polylines / groups, so
the result stays vector, recolourable and resizable. This tool wraps it with the bookkeeping a
caller needs: find what the import created, group it, scale it proportionally to a target
width, and put its top-left corner exactly where asked.
"""

from __future__ import annotations

from pathlib import Path

from scribus_mcp.tools._common import Mode, ServerCtx, get_backend

# Runs inside Scribus. Kept as a standalone library string (like decor._PLACE_LIB) so it can be
# unit-tested by exec'ing it in a headless script right after ``newDocument``.
PLACE_VECTOR_LIB = r'''
def _pv_place(_path, _x, _y, _w, _name):
    import scribus as __s
    # Scribus's Scripter reads/writes coordinates in the document's *current* unit; force mm so
    # the ``_mm`` parameters mean what they say, and restore the unit afterwards.
    try:
        _old_unit = __s.getUnit()
        __s.setUnit(__s.UNIT_MILLIMETERS)
    except Exception:
        _old_unit = None
    try:
        try:
            __s.deselectAll()
        except Exception:
            pass
        _before = set(__s.getAllObjects())
        __s.placeSVG(_path, _x, _y)
        _new = [n for n in __s.getAllObjects() if n not in _before]
        if not _new:
            raise RuntimeError('SVG import created no objects (empty or unsupported SVG?)')
        _count = len(_new)
        if _count > 1:
            __s.groupObjects(_new)
            _after = set(__s.getAllObjects())
            _made = sorted(_after - _before - set(_new))
            if not _made:
                raise RuntimeError('could not find the group created for the imported objects')
            _obj = _made[-1]
        else:
            _obj = _new[0]
        _is_group = _count > 1 or __s.getObjectType(_obj) == 'Group'
        _cw, _ch = __s.getSize(_obj)
        if _cw <= 0 or _ch <= 0:
            raise RuntimeError('imported SVG has zero size')
        _factor = _w / _cw
        if abs(_factor - 1.0) > 1e-6:
            if _is_group:
                __s.scaleGroup(_factor, _obj)
            else:
                __s.sizeObject(_w, _ch * _factor, _obj)
        __s.moveObjectAbs(_x, _y, _obj)
        # Re-check after scaling: some objects shift when resized, so correct once if needed.
        _px, _py = __s.getPosition(_obj)
        if abs(_px - _x) > 0.01 or abs(_py - _y) > 0.01:
            __s.moveObjectAbs(_x, _y, _obj)
        try:
            __s.setTextFlowMode(_obj, 0)  # a logo must not push body text around
        except Exception:
            pass
        if _name:
            _taken = set(__s.getAllObjects())
            _final = _name
            _i = 2
            while _final in _taken:
                _final = '%s_%d' % (_name, _i)
                _i += 1
            __s.setItemName(_final, _obj)
            _obj = _final
        try:
            __s.deselectAll()
        except Exception:
            pass
        _fx, _fy = __s.getPosition(_obj)
        _fw, _fh = __s.getSize(_obj)
        return {'name': _obj, 'x_mm': _fx, 'y_mm': _fy, 'width_mm': _fw, 'height_mm': _fh,
                'object_count': _count}
    finally:
        if _old_unit is not None:
            try:
                __s.setUnit(_old_unit)
            except Exception:
                pass
'''


def check_svg_path(path: str) -> str | None:
    """Return an error message if ``path`` is not an existing ``.svg`` file, else None."""
    if not path or not str(path).strip():
        return "path is empty"
    p = Path(path)
    if p.suffix.lower() != ".svg":
        return f"not an SVG file (expected a .svg extension): {path}"
    if not p.is_file():
        return f"file not found: {path}"
    return None


def register(mcp, ctx: ServerCtx) -> None:
    @mcp.tool()
    async def place_vector(
        path: str,
        x_mm: float,
        y_mm: float,
        width_mm: float,
        name: str = "",
        mode: Mode = "auto",
    ) -> dict:
        """Place an SVG file (e.g. a logo from Inkscape's export_for_scribus) on the current page
        as native, editable Scribus objects (vector, not a picture).

        ``path`` is the absolute path of the .svg; ``(x_mm, y_mm)`` is the top-left corner on
        the current page; the result is scaled proportionally to ``width_mm`` (height follows).
        Multiple shapes are grouped into one object (groups are fine here). Text flow is turned
        off so the logo does not push text around. ``name`` renames the object (a numeric suffix
        is added if the name is taken). Returns ``{ok, name, x_mm, y_mm, width_mm, height_mm,
        object_count}``. Needs an open document. Look at the result with render_preview.
        """
        err = check_svg_path(path)
        if err:
            return {"ok": False, "error": err}
        if width_mm <= 0:
            return {"ok": False, "error": "width_mm must be greater than 0"}
        body = (
            PLACE_VECTOR_LIB
            + f"\n_value = _pv_place({str(Path(path))!r}, {float(x_mm)!r}, {float(y_mm)!r}, "
            f"{float(width_mm)!r}, {name!r} or None)\n"
        )
        backend = await get_backend(ctx, mode)
        res = await backend.script(body, result_expr="_value")
        if not res.ok:
            return {"ok": False, "error": res.error or "place_vector failed"}
        value = res.value or {}
        return {"ok": True, **value}
