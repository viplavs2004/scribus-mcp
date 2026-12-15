"""Tests for place_vector. Validation tests need no Scribus; the live class is gated by
SCRIBUS_MCP_LIVE=1 (headless backend: one Scribus spawn per call, so each test builds its
document and places the SVG(s) inside a single script via the same library the tool uses)."""

from __future__ import annotations

import asyncio
import os

import pytest

from scribus_mcp.testing import unwrap
from scribus_mcp.tools.vector_import import PLACE_VECTOR_LIB, check_svg_path

LIVE = os.environ.get("SCRIBUS_MCP_LIVE") == "1"

TWO_SHAPES = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='80mm' height='40mm' viewBox='0 0 80 40'>"
    "<rect x='0' y='0' width='50' height='40' fill='#cc0000'/>"
    "<circle cx='65' cy='20' r='15' fill='#0044aa'/></svg>"
)
ONE_PATH = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='60mm' height='30mm' viewBox='0 0 60 30'>"
    "<path d='M0 30 L30 0 L60 30 Z' fill='#008800'/></svg>"
)


# --- validation (offline) ----------------------------------------------------------------
def test_check_svg_path_rules(tmp_path):
    svg = tmp_path / "a.svg"
    svg.write_text(ONE_PATH, encoding="utf-8")
    assert check_svg_path(str(svg)) is None
    assert "not found" in check_svg_path(str(tmp_path / "missing.svg"))
    txt = tmp_path / "a.txt"
    txt.write_text("x", encoding="utf-8")
    assert "not an SVG" in check_svg_path(str(txt))
    assert check_svg_path("") is not None


def _call_offline(tool, **kw):
    from scribus_mcp.server import build_server

    return unwrap(asyncio.run(build_server().call_tool(tool, kw)))


def test_place_vector_is_registered():
    from scribus_mcp.server import build_server

    names = {t.name for t in asyncio.run(build_server().list_tools())}
    assert "place_vector" in names


def test_missing_file_returns_error(tmp_path):
    r = _call_offline("place_vector", path=str(tmp_path / "nope.svg"),
                      x_mm=10, y_mm=10, width_mm=50)
    assert r["ok"] is False and "not found" in r["error"]


def test_non_svg_file_returns_error(tmp_path):
    f = tmp_path / "logo.png"
    f.write_bytes(b"\x89PNG")
    r = _call_offline("place_vector", path=str(f), x_mm=10, y_mm=10, width_mm=50)
    assert r["ok"] is False and "not an SVG" in r["error"]


def test_library_compiles():
    compile(PLACE_VECTOR_LIB, "<place_vector_lib>", "exec")


# --- live (headless Scribus) -------------------------------------------------------------
@pytest.mark.skipif(not LIVE, reason="set SCRIBUS_MCP_LIVE=1 for live Scribus tests")
class TestLivePlaceVector:
    @pytest.fixture(scope="class")
    def backend(self):
        from scribus_mcp.backends import HeadlessBackend
        from scribus_mcp.config import Config

        return HeadlessBackend(Config.from_env())

    def _run(self, backend, calls: str, unit: str = "UNIT_MILLIMETERS"):
        body = (
            "import scribus as _s\n"
            f"_s.newDocument(_s.PAPER_A4, (10, 10, 10, 10), _s.PORTRAIT, 1, _s.{unit},"
            " _s.NOFACINGPAGES, _s.FIRSTPAGERIGHT, 1)\n"
            + PLACE_VECTOR_LIB
            + calls
        )
        res = asyncio.run(backend.script(body, result_expr="_value"))
        assert res.ok, res.error
        return res.value

    def test_grouped_svg_lands_at_position_and_width(self, backend, tmp_path):
        f = tmp_path / "two.svg"
        f.write_text(TWO_SHAPES, encoding="utf-8")
        v = self._run(
            backend,
            f"_value = _pv_place({str(f)!r}, 25.0, 40.0, 50.0, 'logo')\n"
            "_value['type'] = _s.getObjectType('logo')\n",
        )
        # Scribus's importer groups multi-shape SVGs itself: one top-level Group object.
        assert v["type"] == "Group"
        assert v["object_count"] >= 1
        assert v["name"] == "logo"
        assert v["x_mm"] == pytest.approx(25.0, abs=0.05)
        assert v["y_mm"] == pytest.approx(40.0, abs=0.05)
        assert v["width_mm"] == pytest.approx(50.0, abs=0.1)
        assert v["height_mm"] == pytest.approx(25.0, abs=0.2)  # 80x40 aspect kept

    def test_single_path_svg(self, backend, tmp_path):
        f = tmp_path / "one.svg"
        f.write_text(ONE_PATH, encoding="utf-8")
        v = self._run(backend, f"_value = _pv_place({str(f)!r}, 15.0, 20.0, 30.0, None)\n")
        assert v["object_count"] == 1
        assert not v["name"].startswith("Group")
        assert v["x_mm"] == pytest.approx(15.0, abs=0.05)
        assert v["y_mm"] == pytest.approx(20.0, abs=0.05)
        assert v["width_mm"] == pytest.approx(30.0, abs=0.1)
        assert v["height_mm"] == pytest.approx(15.0, abs=0.2)  # 60x30 aspect kept

    def test_same_file_twice_gives_distinct_objects(self, backend, tmp_path):
        f = tmp_path / "two.svg"
        f.write_text(TWO_SHAPES, encoding="utf-8")
        v = self._run(
            backend,
            f"_a = _pv_place({str(f)!r}, 10.0, 10.0, 40.0, None)\n"
            f"_b = _pv_place({str(f)!r}, 10.0, 80.0, 40.0, None)\n"
            f"_c = _pv_place({str(f)!r}, 10.0, 150.0, 40.0, 'dup')\n"
            f"_d = _pv_place({str(f)!r}, 10.0, 200.0, 40.0, 'dup')\n"
            "_value = {'names': [_a['name'], _b['name'], _c['name'], _d['name']],"
            " 'total': len(_s.getAllObjects())}\n",
        )
        assert len(set(v["names"])) == 4
        assert v["names"][2] == "dup" and v["names"][3] != "dup"
        assert v["total"] >= 4

    def test_non_mm_document_unit_still_gives_mm(self, backend, tmp_path):
        f = tmp_path / "two.svg"
        f.write_text(TWO_SHAPES, encoding="utf-8")
        v = self._run(
            backend,
            f"_value = _pv_place({str(f)!r}, 25.0, 40.0, 50.0, None)\n"
            "_value['unit_after'] = _s.getUnit()\n",
            unit="UNIT_POINTS",
        )
        assert v["width_mm"] == pytest.approx(50.0, abs=0.1)
        assert v["x_mm"] == pytest.approx(25.0, abs=0.05)
        assert v["unit_after"] == 0  # points restored

    def test_unitless_px_svg_is_read_at_72_dpi_but_final_width_is_exact(self, backend, tmp_path):
        """placeSVG treats unitless px as 1/72 in (Inkscape uses 96/in), so a 377.953 px SVG
        imports 133.3 mm wide, not 100. place_vector rescales, so the final width is exact."""
        f = tmp_path / "px.svg"
        f.write_text(
            "<svg xmlns='http://www.w3.org/2000/svg' width='377.953' height='188.976' "
            "viewBox='0 0 377.953 188.976'><rect width='377.953' height='188.976' fill='#123456'/>"
            "</svg>",
            encoding="utf-8",
        )
        v = self._run(
            backend,
            f"_b = set(_s.getAllObjects()); _s.placeSVG({str(f)!r}, 0.0, 0.0)\n"
            "_n = [x for x in _s.getAllObjects() if x not in _b][0]\n"
            "_native = _s.getSize(_n)[0]\n"
            "_s.deleteObject(_n)\n"
            f"_value = _pv_place({str(f)!r}, 10.0, 10.0, 100.0, None)\n"
            "_value['native_w_mm'] = _native\n",
        )
        assert v["native_w_mm"] == pytest.approx(133.33, abs=0.2)
        assert v["width_mm"] == pytest.approx(100.0, abs=0.1)
        assert v["height_mm"] == pytest.approx(50.0, abs=0.2)
