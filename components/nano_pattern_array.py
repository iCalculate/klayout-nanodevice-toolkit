# -*- coding: utf-8 -*-
"""Metal-routed nano shape and line metrology arrays for NanoMark.

Feature size controls the metal bucket: circle diameter, square side length,
regular-hexagon flat-to-flat distance, or line width. Labels occupy a reserved
band outside the pattern fill area and automatically scale to fit their block.
"""

import math
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    import pya
except ImportError:
    import klayout.db as pya

from config import DEFAULT_DBU, DEFAULT_UNIT_SCALE
from utils.text_utils import TextUtils


def _parse_positive_values(values, name):
    if isinstance(values, str):
        raw = [part.strip() for part in values.replace(";", ",").split(",")]
        parsed = [float(part) for part in raw if part]
    else:
        parsed = [float(value) for value in values]
    if not parsed or any(value <= 0.0 for value in parsed):
        raise ValueError(f"{name} must contain positive comma-separated values.")
    return parsed


class NanoPatternArrayBuilder:
    """Build labelled dot/line sweep blocks assigned across five metal layers."""

    def __init__(self, layout=None):
        self.layout = layout or pya.Layout()
        self.layout.dbu = DEFAULT_DBU
        TextUtils.set_unit_scale(DEFAULT_UNIT_SCALE)
        self.block_records = []
        self._primitive_cells = {}

    @staticmethod
    def _iu(value_um):
        return int(round(float(value_um) * DEFAULT_UNIT_SCALE))

    def _layer(self, layer_spec):
        return self.layout.layer(int(layer_spec[0]), int(layer_spec[1]))

    def _insert(self, cell, layer_spec, shape_or_shapes):
        shapes = shape_or_shapes if isinstance(shape_or_shapes, (list, tuple)) else [shape_or_shapes]
        target = cell.shapes(self._layer(layer_spec))
        for shape in shapes:
            if shape is not None:
                target.insert(shape)

    def _box(self, left, bottom, right, top):
        return pya.Box(self._iu(left), self._iu(bottom), self._iu(right), self._iu(top))

    @staticmethod
    def _name_token(value):
        return (f"{float(value):.6f}".rstrip("0").rstrip(".").replace("-", "N").replace(".", "P"))

    def _primitive_cell(self, shape, size, layer, span=None):
        key = (str(shape), float(size), tuple(layer), None if span is None else float(span))
        if key in self._primitive_cells:
            return self._primitive_cells[key]
        suffix = "" if span is None else "_L" + self._name_token(span)
        name = "NPA_{}_S{}_M{}D{}{}".format(
            str(shape).upper(), self._name_token(size), int(layer[0]), int(layer[1]), suffix
        )
        primitive = self.layout.create_cell(name)
        if shape == "square":
            geometry = self._square(0.0, 0.0, size)
        elif shape == "hexagon":
            geometry = self._regular_hexagon(0.0, 0.0, size)
        elif shape == "diamond":
            geometry = self._diamond(0.0, 0.0, size)
        elif shape == "cross":
            geometry = self._feature_cross(0.0, 0.0, size)
        elif shape == "line_horizontal":
            geometry = self._box(-float(span) / 2.0, -float(size) / 2.0,
                                 float(span) / 2.0, float(size) / 2.0)
        elif shape == "line_vertical":
            geometry = self._box(-float(size) / 2.0, -float(span) / 2.0,
                                 float(size) / 2.0, float(span) / 2.0)
        else:
            geometry = self._circle(0.0, 0.0, size)
        self._insert(primitive, layer, geometry)
        self._primitive_cells[key] = primitive
        return primitive

    def _circle(self, x, y, diameter, points=32):
        radius = float(diameter) / 2.0
        return pya.Polygon([
            pya.Point(
                self._iu(x + radius * math.cos(2.0 * math.pi * index / points)),
                self._iu(y + radius * math.sin(2.0 * math.pi * index / points)),
            )
            for index in range(points)
        ])

    def _square(self, x, y, side):
        half = float(side) / 2.0
        return self._box(x - half, y - half, x + half, y + half)

    def _regular_hexagon(self, x, y, flat_to_flat):
        # Vertices start at 30 degrees, aligning flat normals with the six
        # nearest-neighbour directions of the triangular lattice.
        radius = float(flat_to_flat) / math.sqrt(3.0)
        return pya.Polygon([
            pya.Point(
                self._iu(x + radius * math.cos(math.radians(30.0 + 60.0 * index))),
                self._iu(y + radius * math.sin(math.radians(30.0 + 60.0 * index))),
            )
            for index in range(6)
        ])

    def _diamond(self, x, y, tip_to_tip):
        half = float(tip_to_tip) / 2.0
        return pya.Polygon([
            pya.Point(self._iu(x), self._iu(y + half)),
            pya.Point(self._iu(x + half), self._iu(y)),
            pya.Point(self._iu(x), self._iu(y - half)),
            pya.Point(self._iu(x - half), self._iu(y)),
        ])

    def _feature_cross(self, x, y, size):
        return self._cross(x, y, size, max(float(size) / 3.0, self.layout.dbu))

    def _cross(self, x, y, length, width):
        half_l = float(length) / 2.0
        half_w = float(width) / 2.0
        region = pya.Region(self._box(x - half_l, y - half_w, x + half_l, y + half_w))
        region.insert(self._box(x - half_w, y - half_l, x + half_w, y + half_l))
        return list(region.merged().each())

    @staticmethod
    def _metal_for_size(size, thresholds, metal_layers):
        for threshold, layer in zip(thresholds, metal_layers[:-1]):
            if float(size) <= float(threshold):
                return layer
        return metal_layers[-1]

    @staticmethod
    def _bbox_for_shapes(shapes):
        bbox = None
        for shape in shapes:
            other = shape.bbox()
            bbox = other if bbox is None else bbox + other
        return bbox

    def _fitted_label(self, text, center_x, center_y, requested_size, max_width, max_height):
        font_size = max(float(requested_size), self.layout.dbu)
        for _attempt in range(2):
            shapes = TextUtils.create_text_deplof(
                str(text), center_x, center_y, font_size, anchor="center", justify="center"
            )
            bbox = self._bbox_for_shapes(shapes)
            if bbox is None:
                return []
            width = bbox.width() * self.layout.dbu
            height = bbox.height() * self.layout.dbu
            scale = min(
                1.0,
                float(max_width) / max(width, self.layout.dbu),
                float(max_height) / max(height, self.layout.dbu),
            )
            if scale >= 0.999:
                return shapes
            font_size *= max(scale * 0.98, 0.05)
        return shapes

    def _dot_array(self, cell, layer, bounds, size, gap, lattice, shape="circle"):
        left, bottom, right, top = bounds
        pitch = float(size) + float(gap)
        half_x = float(size) / 2.0
        half_y = float(size) / 2.0
        if shape == "hexagon":
            half_y = float(size) / math.sqrt(3.0)
        x0, x1 = left + half_x, right - half_x
        y0, y1 = bottom + half_y, top - half_y
        if x1 < x0 or y1 < y0:
            return 0
        pitch_y = pitch if lattice == "orthogonal" else pitch * math.sqrt(3.0) / 2.0
        rows = int(math.floor((y1 - y0) / pitch_y)) + 1
        start_y = (bottom + top - (rows - 1) * pitch_y) / 2.0
        columns_even = int(math.floor((x1 - x0) / pitch)) + 1
        columns_odd = max(columns_even - 1, 1) if lattice == "hexagonal" else columns_even
        primitive = self._primitive_cell(shape, size, layer)
        start_even = (left + right - (columns_even - 1) * pitch) / 2.0
        if lattice != "hexagonal":
            cell.insert(pya.CellInstArray(
                primitive.cell_index(), pya.Trans(self._iu(start_even), self._iu(start_y)),
                pya.Vector(self._iu(pitch), 0), pya.Vector(0, self._iu(pitch_y)),
                columns_even, rows,
            ))
            return columns_even * rows

        even_rows = (rows + 1) // 2
        odd_rows = rows // 2
        if even_rows:
            cell.insert(pya.CellInstArray(
                primitive.cell_index(), pya.Trans(self._iu(start_even), self._iu(start_y)),
                pya.Vector(self._iu(pitch), 0), pya.Vector(0, self._iu(2.0 * pitch_y)),
                columns_even, even_rows,
            ))
        if odd_rows:
            start_odd = (left + right - (columns_odd - 1) * pitch) / 2.0
            cell.insert(pya.CellInstArray(
                primitive.cell_index(), pya.Trans(self._iu(start_odd), self._iu(start_y + pitch_y)),
                pya.Vector(self._iu(pitch), 0), pya.Vector(0, self._iu(2.0 * pitch_y)),
                columns_odd, odd_rows,
            ))
        return columns_even * even_rows + columns_odd * odd_rows

    def _line_array(self, cell, layer, bounds, width, gap, orientation):
        left, bottom, right, top = bounds
        pitch = float(width) + float(gap)
        half = float(width) / 2.0
        count = 0
        if orientation == "horizontal":
            total = int(math.floor((top - bottom - float(width)) / pitch)) + 1
            if total <= 0:
                return 0
            start = (bottom + top - (total - 1) * pitch) / 2.0
            primitive = self._primitive_cell("line_horizontal", width, layer, span=right - left)
            cell.insert(pya.CellInstArray(
                primitive.cell_index(), pya.Trans(self._iu((left + right) / 2.0), self._iu(start)),
                pya.Vector(0, self._iu(pitch)), pya.Vector(0, 0), total, 1,
            ))
            count = total
        else:
            total = int(math.floor((right - left - float(width)) / pitch)) + 1
            if total <= 0:
                return 0
            start = (left + right - (total - 1) * pitch) / 2.0
            primitive = self._primitive_cell("line_vertical", width, layer, span=top - bottom)
            cell.insert(pya.CellInstArray(
                primitive.cell_index(), pya.Trans(self._iu(start), self._iu((bottom + top) / 2.0)),
                pya.Vector(self._iu(pitch), 0), pya.Vector(0, 0), total, 1,
            ))
            count = total
        return count

    @staticmethod
    def _structure_variant(value):
        mapping = {
            "circle_orthogonal": ("circle", "orthogonal"),
            "circle_hexagonal": ("circle", "hexagonal"),
            "square_orthogonal": ("square", "orthogonal"),
            "hexagon_hexagonal": ("hexagon", "hexagonal"),
            "line_horizontal": ("line", "horizontal"),
            "line_vertical": ("line", "vertical"),
            "diamond_orthogonal": ("diamond", "orthogonal"),
            "cross_orthogonal": ("cross", "orthogonal"),
        }
        key = str(value).lower()
        if key not in mapping:
            raise ValueError(f"Unsupported quadrant structure: {value}")
        return mapping[key]

    def build(
        self,
        center_x=0.0,
        center_y=0.0,
        feature_sizes="2,3,5,8,12,20,30,50",
        edge_gaps="2,3,5,8,12,20,30,50",
        layout_mode="quadrants",
        quadrant_tl="circle_orthogonal",
        quadrant_tr="square_orthogonal",
        quadrant_bl="circle_hexagonal",
        quadrant_br="hexagon_hexagonal",
        pattern_family="dots",
        dot_shapes="all",
        dot_lattice="both",
        line_orientation="both",
        block_width=437.5,
        block_height=437.5,
        block_gap=50.0,
        array_columns=16,
        pattern_padding=12.0,
        label_band_height=52.0,
        label_clearance=8.0,
        label_size=17.0,
        label_mode="dedicated",
        enable_block_marks=True,
        mark_size=40.0,
        mark_width=5.0,
        threshold_m1=2.0,
        threshold_m2=3.0,
        threshold_m3=5.0,
        threshold_m4=10.0,
        layer_m1=(31, 0),
        layer_m2=(33, 0),
        layer_m3=(35, 0),
        layer_m4=(37, 0),
        layer_m5=(39, 0),
        layer_labels=(3, 0),
        layer_marks=(3, 0),
        name="nano_metal_pattern_array",
    ):
        sizes = _parse_positive_values(feature_sizes, "Feature sizes")
        gaps = _parse_positive_values(edge_gaps, "Edge gaps")
        thresholds = [float(threshold_m1), float(threshold_m2), float(threshold_m3), float(threshold_m4)]
        if thresholds != sorted(thresholds) or len(set(thresholds)) != 4:
            raise ValueError("Metal thresholds must be strictly increasing: M1 < M2 < M3 < M4.")
        metal_layers = [layer_m1, layer_m2, layer_m3, layer_m4, layer_m5]
        if float(block_width) <= 0 or float(block_height) <= 0 or float(block_gap) < 0:
            raise ValueError("Block dimensions must be positive and block gap cannot be negative.")
        if float(block_gap) >= min(float(block_width), float(block_height)):
            raise ValueError("Block gap must be smaller than both block pitches.")
        physical_height = float(block_height) - float(block_gap)
        if float(label_band_height) + float(label_clearance) + 2.0 * float(pattern_padding) >= physical_height:
            raise ValueError("Label band, clearance, and pattern padding leave no pattern area.")

        placed_jobs = []
        if str(layout_mode).lower() == "quadrants":
            size_count = len(sizes)
            gap_count = len(gaps)
            quadrant_specs = (
                (quadrant_tl, 0, gap_count), (quadrant_tr, size_count, gap_count),
                (quadrant_bl, 0, 0), (quadrant_br, size_count, 0),
            )
            for selection, col_offset, row_offset in quadrant_specs:
                kind, arrangement = self._structure_variant(selection)
                for gap_index, gap in enumerate(gaps):
                    for size_index, size in enumerate(sizes):
                        placed_jobs.append((kind, arrangement, size, gap, row_offset + gap_index, col_offset + size_index))
            columns = 2 * size_count
            rows = 2 * gap_count
        else:
            variants = []
            family = str(pattern_family).lower()
            if family in ("both", "dots"):
                shape_mode = str(dot_shapes).lower()
                if shape_mode in ("all", "circle"):
                    lattices = ("orthogonal", "hexagonal") if dot_lattice == "both" else (str(dot_lattice),)
                    variants.extend(("circle", lattice) for lattice in lattices)
                if shape_mode in ("all", "square"):
                    variants.append(("square", "orthogonal"))
                if shape_mode in ("all", "hexagon"):
                    variants.append(("hexagon", "hexagonal"))
            if family in ("both", "lines"):
                orientations = ("horizontal", "vertical") if line_orientation == "both" else (str(line_orientation),)
                variants.extend(("line", orientation) for orientation in orientations)
            if not variants:
                raise ValueError("Select dots, lines, or both.")
            jobs = [(kind, arrangement, size, gap) for kind, arrangement in variants for gap in gaps for size in sizes]
            columns = max(int(array_columns), 1)
            rows = int(math.ceil(len(jobs) / float(columns)))
            for index, (kind, arrangement, size, gap) in enumerate(jobs):
                display_row, col = divmod(index, columns)
                placed_jobs.append((kind, arrangement, size, gap, rows - 1 - display_row, col))
        # block_width/block_height are logical grid pitches.  Each physical
        # test block is inset by half the gap, so neighbouring blocks share a
        # single mark at the logical vertex and the default 16 x 16 grid stays
        # exactly 7 mm x 7 mm.
        pitch_x = float(block_width)
        pitch_y = float(block_height)
        total_width = columns * pitch_x
        total_height = rows * pitch_y
        origin_x = float(center_x) - total_width / 2.0
        origin_y = float(center_y) - total_height / 2.0
        cell = self.layout.create_cell(str(name))
        mark_points = set()

        for kind, arrangement, size, gap, row, col in placed_jobs:
            logical_left = origin_x + col * pitch_x
            logical_bottom = origin_y + row * pitch_y
            logical_right = logical_left + pitch_x
            logical_top = logical_bottom + pitch_y
            left = logical_left + float(block_gap) / 2.0
            bottom = logical_bottom + float(block_gap) / 2.0
            right = logical_right - float(block_gap) / 2.0
            top = logical_top - float(block_gap) / 2.0
            metal = self._metal_for_size(size, thresholds, metal_layers)
            metal_number = metal_layers.index(metal) + 1
            pattern_bounds = (
                left + float(pattern_padding),
                bottom + float(label_band_height) + float(label_clearance) + float(pattern_padding),
                right - float(pattern_padding),
                top - float(pattern_padding),
            )
            if kind != "line":
                count = self._dot_array(
                    cell, metal, pattern_bounds, size, gap, arrangement, shape=kind
                )
                if kind == "circle":
                    code = "CO" if arrangement == "orthogonal" else "CH"
                elif kind == "square":
                    code = "SQ"
                elif kind == "diamond":
                    code = "DM"
                elif kind == "cross":
                    code = "CR"
                else:
                    code = "H6"
            else:
                count = self._line_array(cell, metal, pattern_bounds, size, gap, arrangement)
                code = "LH" if arrangement == "horizontal" else "LV"

            label = f"{code} S{size:g} G{gap:g} M{metal_number}"
            label_y = bottom + float(label_band_height) / 2.0
            label_shapes = self._fitted_label(
                label,
                (left + right) / 2.0,
                label_y,
                label_size,
                float(block_width) - 2.0 * float(pattern_padding),
                float(label_band_height) - 2.0 * float(pattern_padding),
            )
            if str(label_mode).lower() != "off":
                label_layer = metal if str(label_mode).lower() == "same_metal" else layer_labels
                self._insert(cell, label_layer, label_shapes)
            label_bbox = self._bbox_for_shapes(label_shapes)

            for point in (
                (logical_left, logical_bottom), (logical_left, logical_top),
                (logical_right, logical_bottom), (logical_right, logical_top),
            ):
                mark_points.add((round(point[0], 9), round(point[1], 9)))
            self.block_records.append({
                "kind": kind,
                "arrangement": arrangement,
                "size": size,
                "gap": gap,
                "metal_layer": tuple(metal),
                "bounds": (left, bottom, right, top),
                "logical_bounds": (logical_left, logical_bottom, logical_right, logical_top),
                "pattern_bounds": pattern_bounds,
                "label_band": (left, bottom, right, bottom + float(label_band_height)),
                "label_bbox": None if label_bbox is None else (
                    label_bbox.left * self.layout.dbu,
                    label_bbox.bottom * self.layout.dbu,
                    label_bbox.right * self.layout.dbu,
                    label_bbox.top * self.layout.dbu,
                ),
                "feature_count": count,
            })

        if enable_block_marks:
            for x, y in sorted(mark_points):
                self._insert(cell, layer_marks, self._cross(x, y, mark_size, mark_width))
        return self.layout, cell


def build_nano_pattern_array_layout(**kwargs):
    return NanoPatternArrayBuilder().build(**kwargs)
