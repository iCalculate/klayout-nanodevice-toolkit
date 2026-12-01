# -*- coding: utf-8 -*-

import os
import sys

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from components.nano_pattern_array import NanoPatternArrayBuilder, build_nano_pattern_array_layout


def test_feature_sizes_route_across_five_metal_layers():
    builder = NanoPatternArrayBuilder()
    layout, cell = builder.build(
        layout_mode="sweep_grid",
        feature_sizes="2,4,6,8,10",
        edge_gaps="2",
        pattern_family="lines",
        line_orientation="horizontal",
        threshold_m1=3,
        threshold_m2=5,
        threshold_m3=7,
        threshold_m4=9,
        block_width=100,
        block_height=100,
        label_band_height=20,
        label_clearance=5,
        pattern_padding=5,
        label_mode="off",
        enable_block_marks=False,
    )
    assert [record["metal_layer"] for record in builder.block_records] == [
        (31, 0), (33, 0), (35, 0), (37, 0), (39, 0)
    ]
    for layer in (31, 33, 35, 37, 39):
        import klayout.db as db
        assert not db.Region(cell.begin_shapes_rec(layout.find_layer(layer, 0))).is_empty()


def test_dot_and_line_modes_are_both_generated():
    builder = NanoPatternArrayBuilder()
    builder.build(
        layout_mode="sweep_grid",
        feature_sizes="5",
        edge_gaps="5",
        pattern_family="both",
        dot_lattice="both",
        line_orientation="both",
        block_width=120,
        block_height=120,
        label_band_height=25,
        pattern_padding=5,
        label_clearance=5,
        label_mode="off",
        enable_block_marks=False,
    )
    assert {(record["kind"], record["arrangement"]) for record in builder.block_records} == {
        ("circle", "orthogonal"), ("circle", "hexagonal"),
        ("square", "orthogonal"), ("hexagon", "hexagonal"),
        ("line", "horizontal"), ("line", "vertical"),
    }


def test_square_and_hexagon_use_only_the_requested_lattices():
    builder = NanoPatternArrayBuilder()
    builder.build(
        layout_mode="sweep_grid",
        feature_sizes="5",
        edge_gaps="5",
        pattern_family="dots",
        dot_shapes="all",
        dot_lattice="both",
        block_width=120,
        block_height=120,
        label_band_height=25,
        pattern_padding=5,
        label_clearance=5,
        label_mode="off",
        enable_block_marks=False,
    )
    variants = [(record["kind"], record["arrangement"]) for record in builder.block_records]
    assert variants.count(("square", "orthogonal")) == 1
    assert ("square", "hexagonal") not in variants
    assert variants.count(("hexagon", "hexagonal")) == 1
    assert ("hexagon", "orthogonal") not in variants


def test_dedicated_labels_do_not_overlap_pattern_geometry():
    layout, cell = build_nano_pattern_array_layout(
        layout_mode="sweep_grid",
        feature_sizes="2",
        edge_gaps="2",
        pattern_family="dots",
        dot_lattice="orthogonal",
        block_width=180,
        block_height=160,
        block_gap=30,
        array_columns=1,
        label_band_height=35,
        label_clearance=10,
        pattern_padding=8,
        label_size=30,
        label_mode="dedicated",
        enable_block_marks=False,
        layer_m1=(31, 0),
        layer_labels=(10, 0),
    )
    import klayout.db as db
    patterns = db.Region(cell.begin_shapes_rec(layout.find_layer(31, 0)))
    labels = db.Region(cell.shapes(layout.find_layer(10, 0)))
    assert not labels.is_empty()
    assert (patterns & labels).is_empty()


def test_thresholds_must_be_strictly_increasing():
    with pytest.raises(ValueError, match="strictly increasing"):
        build_nano_pattern_array_layout(
            layout_mode="sweep_grid",
            feature_sizes="2", edge_gaps="2",
            threshold_m1=5, threshold_m2=5, threshold_m3=10, threshold_m4=20,
        )


def test_small_blocks_share_one_corner_mark_and_keep_label_clear():
    builder = NanoPatternArrayBuilder()
    layout, cell = builder.build(
        layout_mode="sweep_grid",
        feature_sizes="2,4",
        edge_gaps="2",
        pattern_family="lines",
        line_orientation="horizontal",
        block_width=120,
        block_height=120,
        block_gap=40,
        array_columns=2,
        label_band_height=22,
        label_clearance=6,
        pattern_padding=5,
        label_size=40,
        label_mode="dedicated",
        layer_labels=(6, 0),
        layer_marks=(3, 0),
    )
    mark_layer = layout.find_layer(3, 0)
    assert cell.shapes(mark_layer).size() == 6  # 2 adjacent blocks: 3 x 2 shared vertices
    for record in builder.block_records:
        assert record["label_bbox"][3] < record["pattern_bounds"][1]


def test_default_quadrants_include_four_requested_structure_rules():
    builder = NanoPatternArrayBuilder()
    layout, cell = builder.build(
        feature_sizes="10,11,12,13,14,15,16,17",
        edge_gaps="10,11,12,13,14,15,16,17",
        block_width=100,
        block_height=100,
        block_gap=20,
        pattern_padding=3,
        label_band_height=16,
        label_clearance=3,
        label_size=8,
        label_mode="dedicated",
    )
    variants = {(record["kind"], record["arrangement"]) for record in builder.block_records}
    assert variants == {
        ("circle", "orthogonal"), ("square", "orthogonal"),
        ("circle", "hexagonal"), ("hexagon", "hexagonal"),
    }
    assert len(builder.block_records) == 256
    assert cell.shapes(layout.find_layer(3, 0)).size() > 289
    note_layer = layout.find_layer(6, 0)
    assert note_layer is None or cell.shapes(note_layer).is_empty()


def test_requested_default_thresholds_and_label_mark_layer():
    builder = NanoPatternArrayBuilder()
    layout, cell = builder.build(
        feature_sizes="2,3,5,8,12,20,30,50",
        edge_gaps="50",
        block_width=120,
        block_height=120,
        block_gap=30,
        pattern_padding=4,
        label_band_height=20,
        label_clearance=4,
        label_size=8,
        quadrant_tl="line_horizontal",
        quadrant_tr="line_horizontal",
        quadrant_bl="line_horizontal",
        quadrant_br="line_horizontal",
    )
    first_quadrant = builder.block_records[:8]
    assert [record["metal_layer"] for record in first_quadrant] == [
        (31, 0), (33, 0), (35, 0), (37, 0),
        (39, 0), (39, 0), (39, 0), (39, 0),
    ]
    assert not cell.shapes(layout.find_layer(3, 0)).is_empty()


def test_local_pattern_is_horizontally_centered_after_whole_period_fit():
    builder = NanoPatternArrayBuilder()
    layout, cell = builder.build(
        layout_mode="sweep_grid",
        feature_sizes="30",
        edge_gaps="17",
        pattern_family="dots",
        dot_shapes="circle",
        dot_lattice="orthogonal",
        block_width=220,
        block_height=180,
        block_gap=30,
        array_columns=1,
        pattern_padding=10,
        label_band_height=30,
        label_clearance=8,
        label_mode="off",
        enable_block_marks=False,
    )
    import klayout.db as db
    record = builder.block_records[0]
    geometry = db.Region(cell.begin_shapes_rec(layout.find_layer(39, 0)))
    bbox = geometry.bbox()
    geometry_center_x = bbox.center().x * layout.dbu
    expected_center_x = (record["pattern_bounds"][0] + record["pattern_bounds"][2]) / 2.0
    assert geometry_center_x == pytest.approx(expected_center_x, abs=layout.dbu)


def test_dense_arrays_use_cell_array_instances_instead_of_flat_polygons():
    builder = NanoPatternArrayBuilder()
    layout, cell = builder.build(
        layout_mode="sweep_grid",
        feature_sizes="2",
        edge_gaps="2",
        pattern_family="dots",
        dot_shapes="circle",
        dot_lattice="hexagonal",
        block_width=437.5,
        block_height=437.5,
        block_gap=50,
        pattern_padding=12,
        label_band_height=52,
        label_clearance=8,
        label_mode="off",
        enable_block_marks=False,
    )
    instances = list(cell.each_inst())
    assert len(instances) == 2  # even and odd hexagonal rows
    assert builder.block_records[0]["feature_count"] > 5000
    assert cell.shapes(layout.find_layer(31, 0)).is_empty()
    primitive_cells = [candidate for candidate in layout.each_cell() if candidate != cell]
    assert len(primitive_cells) == 1
    assert primitive_cells[0].shapes(layout.find_layer(31, 0)).size() == 1
