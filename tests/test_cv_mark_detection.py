"""Decode rasterised generated GDS, preserving repeated row/column IDs."""

import importlib.util
from pathlib import Path
import sys

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
if not hasattr(cv2, "aruco"):
    pytest.skip("OpenCV aruco unavailable", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from components.markarray import build_cv_mark_array_layout

spec = importlib.util.spec_from_file_location("detect_cv_marks", ROOT / "examples" / "detect_cv_marks.py")
detect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(detect)


def render_marks(fill_active=False):
    layout, cell = build_cv_mark_array_layout(array_mode="basis", origin=(0, 0),
        col_vector=(500, 50), row_vector=(-40, 500), col_count=2, row_count=2, include_guides=False,
        basis_extent="active" if fill_active else "counts", active_center=(250, 250),
        active_width=1000, active_height=1000)
    image = np.full((2430, 2280), 255, dtype=np.uint8)
    def pixels(points):
        return np.array([[round((p.x * layout.dbu + 130) * 3), round((680 - p.y * layout.dbu) * 3)] for p in points], dtype=np.int32)
    for shape in cell.shapes(layout.layer(3, 0)).each():
        poly = shape.polygon
        cv2.fillPoly(image, [pixels(poly.each_point_hull())], 0)
        for hole in range(poly.holes()):
            cv2.fillPoly(image, [pixels(poly.each_point_hole(hole))], 255)
    return image


@pytest.mark.parametrize("rotation", [None, cv2.ROTATE_90_CLOCKWISE])
def test_actual_gds_detects_four_unique_pairs_despite_repeated_ids(rotation):
    image = render_marks()
    if rotation is not None:
        image = cv2.rotate(image, rotation)
    pairs, count = detect.detect_pairs(image, "DICT_4X4_50")
    assert count == 8
    assert {(p["column_id"], p["row_id"]) for p in pairs} == {(0, 0), (0, 1), (1, 0), (1, 1)}
    for pair in pairs:
        i, j = pair["column_id"], pair["row_id"]
        x, y = 3 * (500*i - 40*j + 130), 3 * (680 - 50*i - 500*j)
        if rotation is not None:
            x, y = 2429 - y, x
        assert pair["center_px"] == pytest.approx((x, y), abs=1.0)


def test_external_config_resolution_matches_generator():
    values = dict(array_mode="basis", col_count=51, row_count=2, origin_x=100, origin_y=200,
                  col_vec_x=500, col_vec_y=50, row_vec_x=-40, row_vec_y=600,
                  cv_family="aruco5x5", cv_depth="auto")
    assert detect.grid_contract(values) == (51, 2, (100, 200), (500, 50), (-40, 600), "DICT_5X5_100")
    values["cv_depth"] = "50"
    with pytest.raises(ValueError, match="Wrapped IDs"):
        detect.grid_contract(values)


def test_active_area_export_maps_row_local_ids_to_exact_design_positions():
    from utils.mark_array_basis import fill_active_lattice
    records = fill_active_lattice((100, 200), (200, 40), (-30, 250), (200, 300), 1200, 1200)
    payload = {"values": {"array_mode": "basis", "basis_extent": "active"},
               "cv_grid": {"dictionary": "DICT_4X4_50", "marks": [
                   {"column_id": i, "row_id": j, "center_um": [x, y]} for i, j, x, y in records]}}
    dictionary, positions = detect.exported_grid(payload)
    assert dictionary == "DICT_4X4_50"
    assert set(map(tuple, positions.values())) == {(x, y) for _, _, x, y in records}
    assert positions[(0, 0)] == list(records[0][2:])
    payload["cv_grid"]["marks"].append(dict(payload["cv_grid"]["marks"][0]))
    with pytest.raises(ValueError, match="Wrapped IDs"):
        detect.exported_grid(payload)


def test_generated_active_area_codes_start_at_top_left_in_the_image():
    from utils.mark_array_basis import fill_active_lattice
    image = render_marks(fill_active=True)
    pairs, count = detect.detect_pairs(image, "DICT_4X4_50")
    assert count == 8
    assert len(pairs) == 4
    records = fill_active_lattice((0, 0), (500, 50), (-40, 500), (250, 250), 1000, 1000)
    locations = {(i, j): (x, y) for i, j, x, y in records}
    for pair in pairs:
        x, y = locations[(pair["column_id"], pair["row_id"])]
        assert pair["center_px"] == pytest.approx(((x+130)*3, (680-y)*3), abs=1)
    assert locations[(0, 0)] == (-40, 500)
