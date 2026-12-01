"""Reference selection semantics and physical lattice placement."""

import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.markarray import MarkArrayBuilder
from utils.mark_array_basis import annotation_reference_points, basis_from_points, fill_active_lattice, lattice_point


def test_three_references_can_span_multiple_intervals():
    origin, column, row = basis_from_points((100, 200), (1100, 400), (-50, 1700), 2, 3)
    assert origin == (100, 200)
    assert column == (500, 100)
    assert row == (-50, 500)


@pytest.mark.parametrize("a,b", [((0, 0), (1, 0)), ((1, 2), (2, 4)), ((float("nan"), 1), (1, 3))])
def test_invalid_reference_geometry_is_rejected(a, b):
    with pytest.raises(ValueError):
        basis_from_points((0, 0), a, b)


def test_multi_ruler_keeps_middle_vertex_and_box_provides_three_basis_corners():
    points = [SimpleNamespace(x=x, y=y) for x, y in ((100, 200), (600, 250), (150, 800))]
    ruler = SimpleNamespace(points=points, outline=0)
    assert [xy for _, xy in annotation_reference_points(ruler, 1)] == [(100, 200), (600, 250), (150, 800)]
    ruler.outline, ruler.points = 1, [points[2], points[0]]
    assert annotation_reference_points(ruler, 1)[:3] == [("BL", (100, 200)), ("BR", (150, 200)), ("TL", (100, 800))]


def test_basis_positions_ids_and_dimensions_reach_geometry(monkeypatch):
    builder = MarkArrayBuilder()
    marks, codes = [], []
    original_main = builder._cv_main_mark_shapes
    original_cv = builder._cv_marker_shapes
    def main(x, y, *args):
        marks.append((x, y))
        return original_main(x, y, *args)
    def code(marker_id, encoding, x, y, size, **kwargs):
        codes.append((marker_id, encoding, x, y, size, kwargs["anchor"]))
        return original_cv(marker_id, encoding, x, y, size, **kwargs)
    monkeypatch.setattr(builder, "_cv_main_mark_shapes", main)
    monkeypatch.setattr(builder, "_cv_marker_shapes", code)
    layout, cell = builder.build_cv_mark_array(
        array_mode="basis", origin=(100, 200), col_vector=(500, 50), row_vector=(-40, 600),
        col_count=3, row_count=2, include_guides=False,
    )
    assert marks == [(100, 200), (60, 800), (600, 250), (560, 850), (1100, 300), (1060, 900)]
    assert [c[0] for c in codes] == [0, 0, 0, 1, 1, 0, 1, 1, 2, 0, 2, 1]
    assert codes[0][2:] == (115, 215, 24.0, "left_bottom")
    assert codes[1][2:] == (85, 185, 24.0, "right_top")
    assert layout.find_layer(1, 0) is None
    assert not cell.shapes(layout.layer(3, 0)).is_empty()


def test_basis_count_controls_dictionary_capacity():
    with pytest.raises(ValueError, match="cannot contain"):
        MarkArrayBuilder().build_cv_mark_array(array_mode="basis", col_count=51, row_count=1, cv_depth="50")


def test_active_area_fills_in_both_directions_and_keeps_three_reference_marks():
    records = fill_active_lattice((100, 200), (500, 0), (0, 500), (100, 200), 2000, 2000)
    assert len(records) == 25
    assert records[0] == (0, 0, -900, 1200)
    assert records[-1] == (4, 4, 1100, -800)
    assert {(100, 200), (600, 200), (100, 700)} <= {(x, y) for _, _, x, y in records}


@pytest.mark.parametrize("corner,first,last", [
    ("top_left", (-500, 500), (1000, -500)),
    ("top_right", (1000, 500), (-500, -500)),
    ("bottom_left", (-500, -500), (1000, 500)),
    ("bottom_right", (1000, -500), (-500, 500)),
])
def test_numbering_starts_at_selected_generated_corner(corner, first, last):
    records = fill_active_lattice((0, 0), (500, 0), (0, 500), (250, 0), 1500, 1000, corner)
    assert records[0] == (0, 0, *first)
    assert records[-1] == (3, 2, *last)


def test_skew_fill_matches_all_lattice_points_inside_area_and_has_unique_ids():
    origin, column, row = (100, 200), (200, 40), (-30, 250)
    records = fill_active_lattice(origin, column, row, (200, 300), 1200, 1200)
    expected = {lattice_point(origin, column, row, i, j) for i in range(-10, 11) for j in range(-10, 11)
                if -400 <= lattice_point(origin, column, row, i, j)[0] <= 800
                and -300 <= lattice_point(origin, column, row, i, j)[1] <= 900}
    assert {(x, y) for _, _, x, y in records} == expected
    assert len({(i, j) for i, j, _, _ in records}) == len(records)
    assert records[0][:2] == (0, 0)
    assert records[0][3] == max(y for i, j, x, y in records if j == 0) - (sum(j == 0 for i, j, x, y in records)-1)*40


def test_active_area_excluding_a_reference_is_rejected():
    with pytest.raises(ValueError, match="contain all three"):
        fill_active_lattice((0, 0), (500, 0), (0, 500), (0, 0), 800, 800)


def test_active_area_reference_intervals_are_preserved():
    records = fill_active_lattice((0, 0), (250, 0), (0, 250), (250, 250), 1000, 1000,
                                  reference_intervals=(3, 2))
    assert {(0, 0), (750, 0), (0, 500)} <= {(x, y) for _, _, x, y in records}
    with pytest.raises(ValueError, match="contain all three"):
        fill_active_lattice((0, 0), (250, 0), (0, 250), (0, 0), 1000, 1000,
                            reference_intervals=(3, 2))


def test_active_generator_encodes_top_left_and_centres_guide_at_requested_position(monkeypatch):
    builder = MarkArrayBuilder()
    locations, codes = [], []
    monkeypatch.setattr(builder, "_cv_main_mark_shapes", lambda x, y, *args: locations.append((x, y)) or [])
    monkeypatch.setattr(builder, "_cv_marker_shapes", lambda marker_id, *args, **kwargs: codes.append(marker_id) or [])
    layout, cell = builder.build_cv_mark_array(array_mode="basis", basis_extent="active",
        origin=(100, 200), col_vector=(500, 0), row_vector=(0, 500), active_center=(200, 300),
        active_width=1600, active_height=1600, include_info=False)
    assert locations[0] == (-400, 700)
    assert codes[:2] == [0, 0]
    assert {(100, 200), (600, 200), (100, 700)} <= set(locations)
    box = cell.bbox_per_layer(layout.layer(2, 0)).to_dtype(layout.dbu)
    assert (box.center().x, box.center().y) == pytest.approx((200, 300))
