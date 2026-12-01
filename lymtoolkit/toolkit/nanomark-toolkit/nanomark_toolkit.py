import json
import os
import sys
from dataclasses import dataclass
import xml.etree.ElementTree as ET

import pya
from PyQt5.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QBrush, QDesktopServices, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGraphicsScene,
    QGraphicsView,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)


def _discover_root_dir():
    """Locate the repository root when this file is executed as a KLayout macro."""
    current = os.path.abspath(os.path.dirname(__file__))
    candidates = [
        current,
        os.path.abspath(os.path.join(current, "..")),
        os.path.abspath(os.path.join(current, "..", "..")),
        os.path.abspath(os.path.join(current, "..", "..", "..")),
    ]
    for candidate in candidates:
        if (
            os.path.exists(os.path.join(candidate, "config.py"))
            and os.path.isdir(os.path.join(candidate, "components"))
        ):
            return candidate
    return os.path.abspath(os.path.join(current, "..", "..", ".."))


ROOT_DIR = _discover_root_dir()
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from config import DEFAULT_DBU
from components.markarray import (
    build_custom_global_mark_grid_layout,
    build_cv_mark_array_layout,
    build_general_mark_array_layout,
    build_raith_ebl_global_mark_layout,
    build_text_pattern_array_layout,
    build_writefield_mark_layout,
)
from components.nano_pattern_array import build_nano_pattern_array_layout
from utils.mark_array_basis import annotation_reference_points, basis_from_points, fill_active_lattice


def _discover_layer_map_path():
    candidates = [
        os.path.join(ROOT_DIR, "lymtoolkit", "PDK", "layers", "layer_map.lyp"),
        os.path.join(ROOT_DIR, "lymtoolkit", "pdk", "layers", "layer_map.lyp"),
        os.path.join(ROOT_DIR, "pdk", "layers", "layer_map.lyp"),
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return candidates[0]


LAYER_MAP_PATH = _discover_layer_map_path()


def _current_layout_view():
    current = pya.LayoutView.current
    return current() if callable(current) else current


@dataclass
class ParameterSpec:
    """UI/control metadata for one NanoMark toolkit parameter."""

    key: str
    label: str
    group: str
    default: object
    kind: str = "float"
    minimum: float = -1e6
    maximum: float = 1e6
    decimals: int = 3
    choices: list = None
    suffix: str = ""
    tooltip: str = ""


@dataclass
class ToolSpec:
    """Bundle a mark generator, its UI parameters, and preview layer mapping."""

    key: str
    title: str
    params: list
    preview_layers: list
    generator: callable
    layer_mapping: dict


def _nice_length(value):
    if value <= 0:
        return 1.0
    decade = 1.0
    while value > decade * 10.0:
        decade *= 10.0
    while value < decade:
        decade /= 10.0
    for factor in (1.0, 2.0, 5.0, 10.0):
        candidate = decade * factor
        if candidate >= value:
            return candidate
    return decade * 10.0


def _format_length(value_um):
    if value_um >= 1000.0:
        return f"{value_um / 1000.0:.2f} mm"
    if value_um >= 100.0:
        return f"{value_um:.0f} um"
    if value_um >= 10.0:
        return f"{value_um:.1f} um"
    return f"{value_um:.2f} um"


def _load_layer_styles():
    """Read KLayout layer colors so the Qt preview matches the layer map."""
    styles = {}
    if not os.path.exists(LAYER_MAP_PATH):
        return styles
    try:
        root = ET.parse(LAYER_MAP_PATH).getroot()
    except Exception:
        return styles

    for props in root.findall(".//properties"):
        source = (props.findtext("source") or "").strip()
        if "/" not in source:
            continue
        try:
            layer_id = int(source.split("/", 1)[0])
        except ValueError:
            continue
        styles[layer_id] = {
            "name": (props.findtext("name") or f"{layer_id}/0").strip(),
            "frame": QColor((props.findtext("frame-color") or "#dddddd").strip()),
            "fill": QColor((props.findtext("fill-color") or "#dddddd").strip()),
        }
    return styles


LAYER_STYLES = _load_layer_styles()
FALLBACK_LAYER_COLORS = {
    "chip": QColor("#9aa5b1"),
    "mechanical": QColor("#6c7a89"),
    "active": QColor("#4ea8de"),
    "mark": QColor("#f7b32b"),
    "mark_frame": QColor("#90be6d"),
    "caliper": QColor("#f94144"),
    "auto_align": QColor("#43aa8b"),
    "manual_align": QColor("#577590"),
}


def _preview_style(layer_tuple, fallback_key=None):
    style = LAYER_STYLES.get(int(layer_tuple[0]))
    if style:
        fill = QColor(style["fill"])
        fill.setAlpha(88)
        return QPen(style["frame"], 0), QBrush(fill)
    color = FALLBACK_LAYER_COLORS.get(fallback_key or "", QColor("#d9d9d9"))
    fill = QColor(color)
    fill.setAlpha(88)
    return QPen(color, 0), QBrush(fill)


def _append_points_to_path(path, points, dbu):
    # Qt preview coordinates are in micrometers with the Y axis flipped, while
    # KLayout polygon points are integer database units.
    first = points[0]
    path.moveTo(first.x * dbu, -first.y * dbu)
    for point in points[1:]:
        path.lineTo(point.x * dbu, -point.y * dbu)
    path.closeSubpath()


def _polygon_to_paths(polygon, dbu):
    path = QPainterPath()
    hull = [point for point in polygon.each_point_hull()]
    if not hull:
        return []
    _append_points_to_path(path, hull, dbu)
    for hole_index in range(polygon.holes()):
        hole = [point for point in polygon.each_point_hole(hole_index)]
        if hole:
            _append_points_to_path(path, hole, dbu)
    return [path]


def _shape_to_paths(shape, dbu):
    """Convert KLayout shapes from a generated layout into Qt preview paths."""
    if shape.is_box():
        box = shape.box
        path = QPainterPath()
        path.addRect(
            box.left * dbu,
            -box.top * dbu,
            (box.right - box.left) * dbu,
            (box.top - box.bottom) * dbu,
        )
        return [path]
    if shape.is_polygon():
        return _polygon_to_paths(shape.polygon, dbu)
    if shape.is_path():
        return _polygon_to_paths(shape.path.polygon(), dbu)
    if shape.is_text():
        text = shape.text
        text_path = QPainterPath()
        font = QFont("Segoe UI", 8)
        text_path.addText(0.0, 0.0, font, text.string)
        bounds = text_path.boundingRect()
        x = text.trans.disp.x * dbu
        y = -text.trans.disp.y * dbu
        return [text_path.translated(x - bounds.left(), y - bounds.bottom())]
    box = shape.bbox()
    if box is None:
        return []
    path = QPainterPath()
    path.addRect(
        box.left * dbu,
        -box.top * dbu,
        (box.right - box.left) * dbu,
        (box.top - box.bottom) * dbu,
    )
    return [path]


def _shape_copy_to_target(shape, shape_collection):
    if shape.is_box():
        shape_collection.insert(shape.box)
    elif shape.is_polygon():
        shape_collection.insert(shape.polygon)
    elif shape.is_path():
        shape_collection.insert(shape.path)
    elif shape.is_text():
        shape_collection.insert(shape.text)


def _serialize_values(values):
    serialized = {}
    for key, value in values.items():
        if isinstance(value, tuple):
            serialized[key] = list(value)
        else:
            serialized[key] = value
    return serialized


def _draw_layout_preview(scene, layout, top_cell, visible_layer_keys, tool_spec):
    dbu = layout.dbu
    hierarchical = not top_cell.is_leaf()
    for preview_key, _label in tool_spec.preview_layers:
        if not visible_layer_keys.get(preview_key, True):
            continue
        param_key = tool_spec.layer_mapping.get(preview_key)
        if not param_key:
            continue
        layer_tuple = tool_spec._current_values[param_key]
        layer_index = layout.find_layer(int(layer_tuple[0]), int(layer_tuple[1]))
        if layer_index is None or layer_index < 0:
            continue
        pen, brush = _preview_style(layer_tuple, preview_key)
        if hierarchical:
            # Expand hierarchy only for display. The actual layout and final
            # insertion retain CellInstArray references.
            region = pya.Region(top_cell.begin_shapes_rec(layer_index))
            for polygon in region.each():
                for path in _polygon_to_paths(polygon, dbu):
                    scene.addPath(path, pen, brush)
            continue
        for shape in top_cell.shapes(layer_index).each():
            for path in _shape_to_paths(shape, dbu):
                scene.addPath(path, pen, brush)


def _insert_layout_into_active_cell(target_layout, target_cell, source_layout, source_top):
    """Copy generated preview layout geometry into the user's active cell."""
    if not source_top.is_leaf():
        # Full cell/layer mappings preserve child cells and CellInstArray
        # repetition rather than flattening every array element into polygons.
        cell_mapping = pya.CellMapping()
        cell_mapping.for_single_cell_full(target_cell, source_top)
        layer_mapping = pya.LayerMapping()
        layer_mapping.create_full(target_layout, source_layout)
        target_layout.copy_tree_shapes(source_layout, cell_mapping, layer_mapping)
        return
    for layer_index in source_layout.layer_indices():
        info = source_layout.get_info(layer_index)
        dest_layer = target_layout.layer(int(info.layer), int(info.datatype))
        dest_shapes = target_cell.shapes(dest_layer)
        for shape in source_top.shapes(layer_index).each():
            _shape_copy_to_target(shape, dest_shapes)


def _mark_array_values(values):
    return {
        "sample_width": values["sample_width"],
        "sample_height": values["sample_height"],
        "active_width": values["active_width"],
        "active_height": values["active_height"],
        "mark_width": values["mark_width"],
        "mark_size": values["mark_size"],
        "mark_pitch_x": values["mark_pitch_x"],
        "mark_pitch_y": values["mark_pitch_y"],
        "mark_type": values["mark_type"],
        "label_interval": values["label_interval"],
        "boundary_line_width": values["boundary_line_width"],
        "layer_mechanical": values["layer_mechanical"],
        "layer_active": values["layer_active"],
        "layer_mark": values["layer_mark"],
        "label_offset": (values["label_offset_x"], values["label_offset_y"]),
        "label_size": values["label_size"],
        "user_name": values["user_name"],
        "info_text_size": values["info_text_size"],
        "info_text_offset": (values["info_text_offset_x"], values["info_text_offset_y"]),
        "name": values["name"],
    }


def _writefield_values(values):
    frame_width = values["frame_width"]
    if frame_width <= 0.0:
        frame_width = None
    return {
        "sample_width": values["sample_width"],
        "sample_height": values["sample_height"],
        "active_width": values["active_width"],
        "active_height": values["active_height"],
        "writefield_size": values["writefield_size"],
        "mark_main_size": values["mark_main_size"],
        "mark_main_width": values["mark_main_width"],
        "mark_small_size": values["mark_small_size"],
        "mark_small_width": values["mark_small_width"],
        "mark_small_dist": values["mark_small_dist"],
        "l_marker_length": values["l_marker_length"],
        "l_marker_width": values["l_marker_width"],
        "boundary_line_width": values["boundary_line_width"],
        "mark_offset_from_corner": (values["mark_offset_x"], values["mark_offset_y"]),
        "global_mark_offset": values["global_mark_offset"],
        "global_mark_main_size": values["global_mark_main_size"],
        "global_mark_main_width": values["global_mark_main_width"],
        "global_mark_small_size": values["global_mark_small_size"],
        "global_mark_small_width": values["global_mark_small_width"],
        "global_mark_small_dist": values["global_mark_small_dist"],
        "label_size": values["label_size"],
        "label_offset": (values["label_offset_x"], values["label_offset_y"]),
        "enable_caliper": values["enable_caliper"],
        "caliper_width": values["caliper_width"],
        "caliper_top_right_pitch": values["caliper_top_right_pitch"],
        "caliper_top_right_num_side": values["caliper_top_right_num_side"],
        "caliper_top_right_tick_length": values["caliper_top_right_tick_length"],
        "caliper_top_right_center_length": values["caliper_top_right_center_length"],
        "caliper_bottom_left_pitch": values["caliper_bottom_left_pitch"],
        "caliper_bottom_left_num_side": values["caliper_bottom_left_num_side"],
        "caliper_bottom_left_tick_length": values["caliper_bottom_left_tick_length"],
        "caliper_bottom_left_center_length": values["caliper_bottom_left_center_length"],
        "layer_mechanical": values["layer_mechanical"],
        "layer_active": values["layer_active"],
        "layer_mark": values["layer_mark"],
        "layer_mark_frame": values["layer_mark_frame"],
        "layer_caliper": values["layer_caliper"],
        "layer_auto_align": values["layer_auto_align"],
        "layer_manual_align": values["layer_manual_align"],
        "auto_align_length": values["auto_align_length"],
        "auto_align_width": values["auto_align_width"],
        "auto_align_offset": values["auto_align_offset"],
        "manual_align_size": values["manual_align_size"],
        "frame_width": frame_width,
        "user_name": values["user_name"],
        "info_text_size": values["info_text_size"],
        "info_text_offset": (values["info_text_offset_x"], values["info_text_offset_y"]),
        "info_text_line_width": values["info_text_line_width"],
        "enable_alignment_layers": values["enable_alignment_layers"],
    }


def _generate_mark_array(values):
    return build_general_mark_array_layout(**_mark_array_values(values))


def _cv_mark_array_values(values):
    return {
        "array_mode": values.get("array_mode", "pitch"),
        "origin": (values.get("origin_x", 0.0), values.get("origin_y", 0.0)),
        "col_vector": (values.get("col_vec_x", 500.0), values.get("col_vec_y", 0.0)),
        "row_vector": (values.get("row_vec_x", 0.0), values.get("row_vec_y", 500.0)),
        "col_count": values.get("col_count", 16),
        "row_count": values.get("row_count", 16),
        "include_guides": values.get("include_guides", True),
        "include_info": values.get("include_info", True),
        "basis_extent": values.get("basis_extent", "counts"),
        "active_center": (values.get("active_center_x", 0.0), values.get("active_center_y", 0.0)),
        "numbering_corner": values.get("numbering_corner", "top_left"),
        "reference_col_intervals": values.get("reference_col_intervals", 1),
        "reference_row_intervals": values.get("reference_row_intervals", 1),
        "sample_width": values["sample_width"],
        "sample_height": values["sample_height"],
        "active_width": values["active_width"],
        "active_height": values["active_height"],
        "mark_width": values["mark_width"],
        "mark_fine_width": values["mark_fine_width"],
        "mark_fine_ratio": values["mark_fine_ratio"],
        "mark_size": values["mark_size"],
        "mark_pitch_x": values["mark_pitch_x"],
        "mark_pitch_y": values["mark_pitch_y"],
        "mark_type": values["mark_type"],
        "boundary_line_width": values["boundary_line_width"],
        "cv_size": values["cv_size"],
        "cv_module_border": values["cv_module_border"],
        "quad_gap": values["quad_gap"],
        "text_size": values["text_size"],
        "index_base": values["index_base"],
        "cv_family": values["cv_family"],
        "cv_depth": values["cv_depth"],
        "aruco_id_mode": values["aruco_id_mode"],
        "layer_mechanical": values["layer_mechanical"],
        "layer_active": values["layer_active"],
        "layer_mark": values["layer_mark"],
        "user_name": values["user_name"],
        "info_text_size": values["info_text_size"],
        "info_text_offset": (values["info_text_offset_x"], values["info_text_offset_y"]),
        "name": values["name"],
    }


def _generate_cv_mark_array(values):
    return build_cv_mark_array_layout(**_cv_mark_array_values(values))


def _cv_active_records(values):
    return fill_active_lattice((values["origin_x"], values["origin_y"]),
        (values["col_vec_x"], values["col_vec_y"]), (values["row_vec_x"], values["row_vec_y"]),
        (values["active_center_x"], values["active_center_y"]), values["active_width"], values["active_height"],
        values["numbering_corner"], (values["reference_col_intervals"], values["reference_row_intervals"]))


def _generate_writefield_array(values):
    return build_writefield_mark_layout(**_writefield_values(values))


def _custom_global_grid_values(values):
    return {
        "chip_width": values["chip_width"],
        "chip_height": values["chip_height"],
        "active_width": values["active_width"],
        "active_height": values["active_height"],
        "center_x": values["center_x"],
        "center_y": values["center_y"],
        "span_x": values["span_x"],
        "span_y": values["span_y"],
        "enabled_positions": values["enabled_positions"],
        "guide_line_width": values["guide_line_width"],
        "mark_style": values["mark_style"],
        "mark_size": values["mark_size"],
        "mark_width": values["mark_width"],
        "mark_rotation": values["mark_rotation"],
        "polygon_sides": values["polygon_sides"],
        "chamfer_ratio": values["chamfer_ratio"],
        "main_reference_slot": values["main_reference_slot"],
        "ebl_main_size": values["ebl_main_size"],
        "ebl_main_width": values["ebl_main_width"],
        "ebl_small_size": values["ebl_small_size"],
        "ebl_small_width": values["ebl_small_width"],
        "ebl_small_dist": values["ebl_small_dist"],
        "ebl_enable_frame": values["ebl_enable_frame"],
        "ebl_enable_alignment_layers": values["ebl_enable_alignment_layers"],
        "ebl_auto_align_length": values["ebl_auto_align_length"],
        "ebl_auto_align_width": values["ebl_auto_align_width"],
        "ebl_auto_align_offset": values["ebl_auto_align_offset"],
        "ebl_manual_align_size": values["ebl_manual_align_size"],
        "enable_coord_text": values["enable_coord_text"],
        "coord_text_size": values["coord_text_size"],
        "enable_label": values["enable_label"],
        "label_pattern": values["label_pattern"],
        "label_size": values["label_size"],
        "label_offset": (values["label_offset_x"], values["label_offset_y"]),
        "label_anchor": values["label_anchor"],
        "layer_chip": values["layer_chip"],
        "layer_active": values["layer_active"],
        "layer_mechanical": values["layer_mechanical"],
        "layer_mark": values["layer_mark"],
        "layer_mark_frame": values["layer_mark_frame"],
        "layer_auto_align": values["layer_auto_align"],
        "layer_manual_align": values["layer_manual_align"],
        "name": values["name"],
    }


def _generate_custom_global_grid(values):
    return build_custom_global_mark_grid_layout(**_custom_global_grid_values(values))


def _raith_ebl_global_mark_values(values):
    return {
        "chip_width": values["chip_width"],
        "chip_height": values["chip_height"],
        "active_width": values["active_width"],
        "active_height": values["active_height"],
        "center_x": values["center_x"],
        "center_y": values["center_y"],
        "span_x": values["span_x"],
        "span_y": values["span_y"],
        "enabled_positions": values["enabled_positions"],
        "guide_line_width": values["guide_line_width"],
        "main_size": values["main_size"],
        "main_width": values["main_width"],
        "fine_width": values["fine_width"],
        "small_square_size": values["small_square_size"],
        "satellite_near_offset": values["satellite_near_offset"],
        "manual_box_size": values["manual_box_size"],
        "enable_corner_text": values["enable_corner_text"],
        "coord_text_size": values["coord_text_size"],
        "label_text_size": values["label_text_size"],
        "text_offset": values["text_offset"],
        "layer_chip": values["layer_chip"],
        "layer_active": values["layer_active"],
        "layer_mechanical": values["layer_mechanical"],
        "layer_mark": values["layer_mark"],
        "layer_mark2": values["layer_mark2"],
        "layer_manual_align": values["layer_manual_align"],
        "name": values["name"],
    }


def _generate_raith_ebl_global_mark(values):
    return build_raith_ebl_global_mark_layout(**_raith_ebl_global_mark_values(values))


def _text_pattern_array_values(values):
    return {
        "origin_x": values["origin_x"],
        "origin_y": values["origin_y"],
        "array_mode": values["array_mode"],
        "count_1d": values["count_1d"],
        "step_1d_x": values["step_1d_x"],
        "step_1d_y": values["step_1d_y"],
        "row_count": values["row_count"],
        "col_count": values["col_count"],
        "row_vec_x": values["row_vec_x"],
        "row_vec_y": values["row_vec_y"],
        "col_vec_x": values["col_vec_x"],
        "col_vec_y": values["col_vec_y"],
        "text_content": values["text_content"],
        "text_size": values["text_size"],
        "text_anchor": values["text_anchor"],
        "text_justify": values["text_justify"],
        "layer_text": values["layer_text"],
        "name": values["name"],
    }


def _generate_text_pattern_array(values):
    return build_text_pattern_array_layout(**_text_pattern_array_values(values))


def _nano_pattern_array_values(values):
    keys = (
        "center_x", "center_y", "feature_sizes", "edge_gaps", "layout_mode",
        "quadrant_tl", "quadrant_tr", "quadrant_bl", "quadrant_br",
        "pattern_family", "dot_shapes", "dot_lattice", "line_orientation",
        "block_width", "block_height", "block_gap", "array_columns",
        "pattern_padding", "label_band_height", "label_clearance",
        "label_size", "label_mode", "enable_block_marks", "mark_size",
        "mark_width", "threshold_m1", "threshold_m2", "threshold_m3",
        "threshold_m4", "layer_m1", "layer_m2", "layer_m3", "layer_m4",
        "layer_m5", "layer_labels", "layer_marks", "name",
    )
    return {key: values[key] for key in keys}


def _generate_nano_pattern_array(values):
    return build_nano_pattern_array_layout(**_nano_pattern_array_values(values))


class PreviewView(QGraphicsView):
    """Shared NanoMark preview canvas with pan/zoom and scale bar support."""

    def __init__(self):
        scene = QGraphicsScene()
        super().__init__(scene)
        self.setRenderHint(QPainter.Antialiasing, True)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setMinimumSize(520, 380)
        self.setStyleSheet("background: #111;")
        self._bounds = QRectF(-100.0, -100.0, 200.0, 200.0)
        self._has_fitted_once = False
        self._last_tool_key = None

    def wheelEvent(self, event):
        factor = 1.18 if event.angleDelta().y() > 0 else 1.0 / 1.18
        self.scale(factor, factor)

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, QColor("#111111"))
        step = self._grid_step()
        minor_pen = QPen(QColor(255, 255, 255, 18), 0)
        major_pen = QPen(QColor(255, 255, 255, 38), 0)
        axis_pen = QPen(QColor(210, 210, 210, 110), 0)
        left = int(rect.left() // step) - 1
        right = int(rect.right() // step) + 1
        top = int(rect.top() // step) - 1
        bottom = int(rect.bottom() // step) + 1
        for ix in range(left, right + 1):
            painter.setPen(major_pen if ix % 5 == 0 else minor_pen)
            x = ix * step
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        for iy in range(top, bottom + 1):
            painter.setPen(major_pen if iy % 5 == 0 else minor_pen)
            y = iy * step
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        painter.setPen(axis_pen)
        painter.drawLine(QPointF(0.0, rect.top()), QPointF(0.0, rect.bottom()))
        painter.drawLine(QPointF(rect.left(), 0.0), QPointF(rect.right(), 0.0))

    def drawForeground(self, painter, rect):
        del rect
        self._draw_scale_bar(painter)

    def _grid_step(self):
        scale = abs(self.transform().m11()) or 1.0
        target = 28.0 / scale
        decade = 1.0
        while target > decade * 10.0:
            decade *= 10.0
        while target < decade:
            decade /= 10.0
        for factor in (1.0, 2.0, 5.0, 10.0):
            step = decade * factor
            if step >= target:
                return step
        return decade * 10.0

    def _draw_scale_bar(self, painter):
        viewport_rect = self.viewport().rect()
        margin = 18
        max_px = 120.0
        scale = abs(self.transform().m11()) or 1.0
        bar_um = _nice_length((max_px / scale) * 0.65)
        bar_px = bar_um * scale
        if bar_px < 24.0:
            return
        x1 = viewport_rect.left() + margin
        x2 = x1 + bar_px
        y = viewport_rect.bottom() - margin
        painter.resetTransform()
        painter.setPen(QPen(QColor("#f2f2f2"), 1.0))
        painter.drawLine(int(x1), int(y), int(x2), int(y))
        painter.drawLine(int(x1), int(y - 5), int(x1), int(y + 5))
        painter.drawLine(int(x2), int(y - 5), int(x2), int(y + 5))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(
            QRectF(x1, y - 18, bar_px + 8.0, 14.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            _format_length(bar_um),
        )

    def draw_mark_preview(self, tool_spec, values, visible_layers, preserve_view=True):
        # Generators return a temporary KLayout layout. Rendering that layout
        # keeps preview behavior close to the final insertion path.
        scene = self.scene()
        saved_transform = self.transform()
        saved_center = self.mapToScene(self.viewport().rect().center())
        tool_changed = tool_spec.key != self._last_tool_key
        scene.clear()
        self.last_error = None
        try:
            layout, top_cell = tool_spec.generator(values)
            tool_spec._current_values = values
            _draw_layout_preview(scene, layout, top_cell, visible_layers, tool_spec)
            if tool_spec.key == "cv_mark_array" and values.get("array_mode") == "basis" and values.get("basis_extent") == "active":
                rect = QRectF(values["active_center_x"] - values["active_width"]/2,
                    -values["active_center_y"] - values["active_height"]/2,
                    values["active_width"], values["active_height"])
                scene.addRect(rect, QPen(QColor("#4ea8de"), 0, Qt.DashLine), QBrush(Qt.NoBrush))
        except Exception as exc:
            self.last_error = str(exc)
            self._draw_preview_error(scene, str(exc))
        bounds = scene.itemsBoundingRect()
        if bounds.isNull():
            bounds = QRectF(-50.0, -50.0, 100.0, 100.0)
        self._bounds = bounds.adjusted(-20.0, -20.0, 20.0, 20.0)
        scene.setSceneRect(self._bounds)
        if preserve_view and self._has_fitted_once and not tool_changed:
            self.setTransform(saved_transform)
            self.centerOn(saved_center)
            self._last_tool_key = tool_spec.key
            return
        self.resetTransform()
        self.fitInView(self._bounds, Qt.KeepAspectRatio)
        self._has_fitted_once = True
        self._last_tool_key = tool_spec.key

    def _draw_preview_error(self, scene, message):
        title = scene.addText("Preview unavailable")
        title.setDefaultTextColor(QColor("#ff8c69"))
        title.setPos(-70.0, -10.0)
        detail = scene.addText(message[:260])
        detail.setDefaultTextColor(QColor("#d9d9d9"))
        detail.setPos(-120.0, 18.0)


class Grid9Selector(QWidget):
    valueChanged = pyqtSignal()

    SLOT_KEYS = (
        ("tl", "NW", 0, 0),
        ("tc", "N", 0, 1),
        ("tr", "NE", 0, 2),
        ("cl", "W", 1, 0),
        ("cc", "C", 1, 1),
        ("cr", "E", 1, 2),
        ("bl", "SW", 2, 0),
        ("bc", "S", 2, 1),
        ("br", "SE", 2, 2),
    )

    def __init__(self, default_value=None, parent=None):
        super().__init__(parent)
        self._boxes = {}
        layout = QGridLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(4)
        layout.setVerticalSpacing(4)
        for key, label, row, col in self.SLOT_KEYS:
            box = QCheckBox(label)
            box.toggled.connect(self.valueChanged.emit)
            layout.addWidget(box, row, col)
            self._boxes[key] = box
        self.setLayout(layout)
        self.setValue(default_value or {})

    def value(self):
        return {key: box.isChecked() for key, box in self._boxes.items()}

    def setValue(self, values):
        values = dict(values or {})
        for key, box in self._boxes.items():
            box.setChecked(bool(values.get(key, False)))


def _mark_tool_icon(tool_key, side=64):
    """Draw one square, 64 px mark-tool thumbnail from its default topology."""
    side = max(int(side), 16)
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    scale = side / 64.0
    painter.scale(scale, scale)

    mark = QColor("#d83b62")
    guide = QColor("#1479b8")
    active = QColor("#159b83")
    overlay = QColor("#8e5bb7")
    frame = QColor("#4e5d6c")

    def rect(x, y, width, height, color, radius=0.8):
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawRoundedRect(QRectF(x, y, width, height), radius, radius)

    def stroke(x1, y1, x2, y2, color=mark, width=2.0):
        painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def cross(cx, cy, size, width, color=mark):
        rect(cx - width / 2.0, cy - size / 2.0, width, size, color)
        rect(cx - size / 2.0, cy - width / 2.0, size, width, color)

    def outline(x, y, width, height, color=frame, pen_width=1.5):
        painter.setPen(QPen(color, pen_width))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(x, y, width, height), 1.5, 1.5)

    if tool_key == "writefield_mark":
        # One writefield with corner registration marks and central composite.
        outline(7, 7, 50, 50, guide, 1.8)
        for x, y, sx, sy in ((11, 11, 1, 1), (53, 11, -1, 1), (11, 53, 1, -1), (53, 53, -1, -1)):
            stroke(x, y, x + sx * 7, y, frame, 2.2)
            stroke(x, y, x, y + sy * 7, frame, 2.2)
        cross(32, 32, 20, 3.0, mark)
        for x, y in ((21, 21), (43, 21), (21, 43), (43, 43)):
            cross(x, y, 6, 1.4, overlay)
    elif tool_key == "custom_global_mark":
        # Default 3 x 3 enabled-slot grid inside chip/active boundaries.
        outline(5, 5, 54, 54, frame, 1.4)
        outline(10, 10, 44, 44, active, 1.2)
        for row, y in enumerate((17, 32, 47)):
            for col, x in enumerate((17, 32, 47)):
                cross(x, y, 7 if (row, col) != (0, 0) else 11, 1.6, mark)
        outline(10.5, 10.5, 13, 13, overlay, 1.1)
    elif tool_key == "raith_ebl_global_mark":
        # Large main cross with the four fine satellite squares used by Raith.
        cross(32, 32, 38, 3.2, mark)
        cross(32, 32, 16, 1.3, active)
        for x, y in ((18, 18), (46, 18), (18, 46), (46, 46)):
            rect(x - 3, y - 3, 6, 6, overlay, 0.8)
            outline(x - 5, y - 5, 10, 10, guide, 1.0)
    elif tool_key == "text_pattern_array":
        # Four vector A glyphs convey the default two-dimensional text array.
        for ox, oy in ((9, 8), (35, 8), (9, 34), (35, 34)):
            stroke(ox, oy + 18, ox + 8, oy, guide, 2.2)
            stroke(ox + 8, oy, ox + 16, oy + 18, guide, 2.2)
            stroke(ox + 4, oy + 11, ox + 12, oy + 11, active, 1.7)
    elif tool_key == "nano_pattern_array":
        # Dot lattices and parallel-line gratings distributed across metals.
        for x, y in ((12, 12), (20, 12), (12, 20), (20, 20)):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(mark))
            painter.drawEllipse(QPointF(x, y), 2.2, 2.2)
        for y, color in ((36, guide), (42, active), (48, overlay), (54, mark)):
            rect(33, y, 24, 2.5, color, 0.4)
    elif tool_key == "mark_array":
        # Default general cross array within sample and active boundaries.
        outline(5, 5, 54, 54, frame, 1.3)
        outline(10, 10, 44, 44, active, 1.1)
        for y in (17, 32, 47):
            for x in (17, 32, 47):
                cross(x, y, 8, 1.8, mark)
    elif tool_key == "cv_mark_array":
        # Four compact ArUco-like codes plus the default bonecross references.
        patterns = (
            (1, 0, 1, 1), (1, 1, 0, 1), (0, 1, 1, 1), (1, 0, 0, 1),
        )
        for index, (ox, oy) in enumerate(((7, 7), (35, 7), (7, 35), (35, 35))):
            outline(ox, oy, 22, 22, frame, 1.4)
            bits = patterns[index]
            for bit, (dx, dy) in zip(bits, ((4, 4), (12, 4), (4, 12), (12, 12))):
                if bit:
                    rect(ox + dx, oy + dy, 6, 6, mark, 0.4)
            cross(ox + 11, oy + 11, 8, 1.2, overlay)
    else:
        outline(8, 8, 48, 48, frame, 1.5)
        cross(32, 32, 26, 3.0, mark)

    painter.end()
    return QIcon(pixmap)


class MarkFunctionPicker(QPushButton):
    """Compact closed selector with a light six-column 64 px icon menu."""

    currentIndexChanged = pyqtSignal(int)

    def __init__(self, parent=None, columns=6):
        super().__init__(parent)
        self._items = []
        self._buttons = []
        self._current_index = -1
        self._columns = columns
        self.setFixedHeight(26)
        self.setStyleSheet(
            "QPushButton { text-align: left; padding: 2px 28px 2px 7px; }"
            "QPushButton::menu-indicator { subcontrol-position: right center; right: 10px; }"
        )

        self._menu = QMenu(self)
        self._menu.setStyleSheet(
            "QMenu { background: #f7f8fa; border: 1px solid #b8c0c8; padding: 6px; }"
            "QToolButton#functionCard { color: #20262d; background: transparent; "
            "border: 1px solid transparent; border-radius: 6px; padding: 5px; font-size: 8pt; }"
            "QToolButton#functionCard:hover { background: #eaf3fb; border-color: #9bc7eb; }"
            "QToolButton#functionCard:checked { background: #dceefd; border: 1px solid #4b9ddd; }"
        )
        self._menu_host = QWidget(self._menu)
        self._menu_host.setObjectName("functionPickerHost")
        self._menu_host.setStyleSheet("#functionPickerHost { background: #f7f8fa; }")
        self._grid = QGridLayout(self._menu_host)
        self._grid.setContentsMargins(2, 2, 2, 2)
        self._grid.setHorizontalSpacing(5)
        self._grid.setVerticalSpacing(5)
        action = QWidgetAction(self._menu)
        action.setDefaultWidget(self._menu_host)
        self._menu.addAction(action)
        self.setMenu(self._menu)

    def addItem(self, title, data):
        index = len(self._items)
        icon = _mark_tool_icon(data)
        self._items.append((title, data, icon))
        button = QToolButton(self._menu_host)
        button.setObjectName("functionCard")
        button.setText(title)
        button.setToolTip(title)
        button.setIcon(icon)
        button.setIconSize(QSize(64, 64))
        button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        button.setCheckable(True)
        button.setFixedSize(146, 104)
        button.clicked.connect(lambda _checked=False, idx=index: self._select_from_menu(idx))
        self._grid.addWidget(button, index // self._columns, index % self._columns)
        self._buttons.append(button)
        if self._current_index < 0:
            self.setCurrentIndex(0)

    def _select_from_menu(self, index):
        self.setCurrentIndex(index)
        self._menu.close()

    def currentData(self):
        if self._current_index < 0:
            return None
        return self._items[self._current_index][1]

    def findData(self, data):
        for index, (_title, item_data, _icon) in enumerate(self._items):
            if item_data == data:
                return index
        return -1

    def setCurrentIndex(self, index):
        if index < 0 or index >= len(self._items):
            return
        changed = index != self._current_index
        self._current_index = index
        title, _data, _icon = self._items[index]
        self.setText(title)
        self.setIcon(QIcon())
        for button_index, button in enumerate(self._buttons):
            button.setChecked(button_index == index)
        if changed:
            self.currentIndexChanged.emit(index)


class NanoMarkDialog(QDialog):
    def __init__(self, tool_specs, parent=None):
        super().__init__(parent)
        self.tool_specs = {spec.key: spec for spec in tool_specs}
        self.controls = {}
        self.layer_checks = {}

        self.setWindowTitle("NanoMark Toolkit")
        self.setMinimumSize(1000, 700)

        self.tool_select = MarkFunctionPicker(columns=6)
        for spec in tool_specs:
            self.tool_select.addItem(spec.title, spec.key)
        self.tool_select.currentIndexChanged.connect(self._rebuild_form)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFixedWidth(320)
        self.form_host = QWidget()
        self.form_layout = QVBoxLayout()
        self.form_host.setLayout(self.form_layout)
        self.scroll.setWidget(self.form_host)

        self.preview = PreviewView()
        self.preview_label = QLabel("Generated preview")
        self.layer_row = QHBoxLayout()
        self.layer_row.setContentsMargins(0, 0, 0, 0)
        self.layer_row.setSpacing(10)
        self.status_label = QLabel("Ready")
        self.status_label.setWordWrap(True)

        self.preview_btn = QPushButton("Preview")
        self.preview_btn.clicked.connect(self._refit_preview)
        self.insert_btn = QPushButton("Insert")
        self.insert_btn.clicked.connect(self._insert_tool)
        self.import_btn = QPushButton("Import Config")
        self.import_btn.clicked.connect(self._import_config)
        self.export_btn = QPushButton("Export Config")
        self.export_btn.clicked.connect(self._export_config)
        self.manual_btn = QPushButton("CV Recognition Manual")
        self.manual_btn.clicked.connect(self._open_cv_manual)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        for button in (self.preview_btn, self.insert_btn, self.import_btn, self.export_btn, self.close_btn):
            button.setAutoDefault(False)
            button.setDefault(False)

        self._build_ui()
        self._rebuild_form()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if isinstance(watched, (QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox)):
                watched.clearFocus()
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def _build_ui(self):
        main = QVBoxLayout()

        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("Function"))
        top_row.addWidget(self.tool_select, 1)
        main.addLayout(top_row)

        split = QHBoxLayout()
        split.addWidget(self.scroll, 0)

        right = QVBoxLayout()
        right.addWidget(self.preview_label)
        layer_container = QHBoxLayout()
        layer_container.addWidget(QLabel("Layers"))
        layer_container.addLayout(self.layer_row, 1)
        right.addLayout(layer_container)
        right.addWidget(self.preview, 1)
        right.addWidget(self.status_label)
        split.addLayout(right, 1)
        main.addLayout(split, 1)

        btns = QHBoxLayout()
        btns.addWidget(self.import_btn)
        btns.addWidget(self.export_btn)
        btns.addWidget(self.manual_btn)
        btns.addStretch(1)
        btns.addWidget(self.preview_btn)
        btns.addWidget(self.insert_btn)
        btns.addWidget(self.close_btn)
        main.addLayout(btns)
        self.setLayout(main)

    def _current_tool(self):
        return self.tool_specs[self.tool_select.currentData()]

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            child_layout = item.layout()
            if widget is not None:
                widget.deleteLater()
            elif child_layout is not None:
                self._clear_layout(child_layout)

    def _rebuild_form(self):
        self.controls = {}
        self._clear_layout(self.form_layout)
        self.preview._has_fitted_once = False
        tool = self._current_tool()

        self.manual_btn.setVisible(tool.key == "cv_mark_array")
        self.scroll.setFixedWidth(420 if tool.key == "cv_mark_array" else 320)
        if tool.key == "cv_mark_array":
            self._build_cv_reference_panel()

        groups = {}
        for param in tool.params:
            groups.setdefault(param.group, []).append(param)

        for group_name, params in groups.items():
            box = QGroupBox(group_name)
            form = QFormLayout()
            for param in params:
                control = self._make_control(param)
                self.controls[param.key] = control
                form.addRow(param.label, control)
            box.setLayout(form)
            self.form_layout.addWidget(box)

        self.form_layout.addStretch(1)
        self._update_layer_controls(tool)
        QTimer.singleShot(0, self._refresh_preview)

    def _open_cv_manual(self):
        path = os.path.join(os.path.dirname(__file__), "manuals", "cv_mark_recognition.html")
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.status_label.setText(f"Open manual: {path}")

    def _build_cv_reference_panel(self):
        box = QGroupBox("GDS References / Three-Point Basis")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        hint = QLabel("O, A and B are mark centres. Load references, assign the three points, then Apply. Set the active area centre and X/Y size to fill it with marks.")
        hint.setWordWrap(True)
        form.addRow(hint)
        selected = QPushButton("Load Selected")
        selected.clicked.connect(lambda: self._load_cv_references(False))
        all_rulers = QPushButton("Load All Rulers")
        all_rulers.clicked.connect(lambda: self._load_cv_references(True))
        form.addRow(selected)
        form.addRow(all_rulers)
        self.reference_combos = [QComboBox() for _ in range(3)]
        for label, combo in zip(("O: Origin", "A: Column reference", "B: Row reference"), self.reference_combos):
            combo.setMinimumContentsLength(10)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            form.addRow(label, combo)
        apply_btn = QPushButton("Apply O / A / B")
        apply_btn.clicked.connect(self._apply_cv_references)
        form.addRow(apply_btn)
        self.coverage_label = QLabel("Set the active area to contain all three reference mark centres.")
        self.coverage_label.setWordWrap(True)
        form.addRow(self.coverage_label)
        box.setLayout(form)
        self.form_layout.addWidget(box)
        self._reference_target = None

    def _load_cv_references(self, all_rulers=False):
        try:
            view = _current_layout_view()
            if view is None:
                raise ValueError("Open a GDS layout first.")
            cv = view.active_cellview()
            if cv is None or cv.cell is None:
                raise ValueError("Open an active cell first.")
            inverse = cv.context_dtrans().inverted()
            annotations = list(view.each_annotation() if all_rulers else view.each_annotation_selected())
            candidates = []
            def add(label, xy, transform=inverse):
                point = transform * pya.DPoint(*xy)
                xy = (float(point.x), float(point.y))
                if not any(abs(xy[0] - p[0]) < 1e-8 and abs(xy[1] - p[1]) < 1e-8 for _, p in candidates):
                    candidates.append((label, xy))
            for index, annotation in enumerate(annotations):
                for label, xy in annotation_reference_points(annotation, pya.Annotation.OutlineBox):
                    add(f"Ruler {index + 1} {label}", xy)
            if not all_rulers:
                for index, obj in enumerate(view.each_object_selected()):
                    if obj.cv_index != view.active_cellview_index:
                        continue
                    if not obj.is_cell_inst() and obj.shape.is_box():
                        bounds = obj.shape.dbbox()
                        for label, point in (("BL", bounds.p1), ("BR", pya.DPoint(bounds.right, bounds.bottom)),
                                             ("TL", pya.DPoint(bounds.left, bounds.top)), ("TR", bounds.p2)):
                            # Object paths already map into the active cell, unlike view annotations.
                            add(f"Box {index + 1} {label}", (point.x, point.y), obj.dtrans())
            if len(candidates) < 3:
                raise ValueError("Need at least 3 distinct points: select three ruler crosses, one box, or a multi-ruler with three vertices.")
            for role, combo in enumerate(self.reference_combos):
                combo.clear()
                for label, xy in candidates:
                    combo.addItem(f"{label}: ({xy[0]:g}, {xy[1]:g})", xy)
                combo.setCurrentIndex(role)
            self._reference_target = (view, cv.layout(), cv.cell.cell_index(), cv.context_dtrans().to_s())
            self.status_label.setText(f"Loaded {len(candidates)} points. Assign O / A / B and Apply; OA/OB intervals default to 1.")
        except Exception as exc:
            self.status_label.setText(f"Reference load failed: {exc}")

    def _apply_cv_references(self):
        try:
            view = _current_layout_view()
            if view is None or self._reference_target is None:
                raise ValueError("Load references from the active view first.")
            cv = view.active_cellview()
            if (view, cv.layout(), cv.cell.cell_index(), cv.context_dtrans().to_s()) != self._reference_target:
                raise ValueError("Active view/cell context changed. Reload references.")
            points = [combo.currentData() for combo in self.reference_combos]
            if any(p is None for p in points):
                raise ValueError("Choose O, A and B first.")
            origin, column, row = basis_from_points(*points,
                self.controls["reference_col_intervals"].value(), self.controls["reference_row_intervals"].value())
            updates = dict(zip(("origin_x", "origin_y", "col_vec_x", "col_vec_y", "row_vec_x", "row_vec_y"), (*origin, *column, *row)))
            updates["array_mode"] = "basis"
            updates["basis_extent"] = "active"
            params = {p.key: p for p in self._current_tool().params}
            for key, value in updates.items():
                control = self.controls[key]
                if isinstance(value, (int, float)) and not control.minimum() <= value <= control.maximum():
                    raise ValueError(f"{key} exceeds the supported coordinate range.")
            for key, value in updates.items():
                self.controls[key].blockSignals(True)
                self._set_control_value(params[key], value)
                self.controls[key].blockSignals(False)
            self._refresh_preview()
            if not self.preview.last_error:
                self.status_label.setText("Reference marks applied. Adjust Active Area Center / Width / Height, then Insert.")
        except Exception as exc:
            self.status_label.setText(f"Reference apply failed: {exc}")

    def _make_control(self, param):
        if param.kind == "string":
            control = QLineEdit()
            control.setText(str(param.default))
            control.textChanged.connect(self._refresh_preview)
            control.installEventFilter(self)
            if param.tooltip:
                control.setToolTip(param.tooltip)
            return control

        if param.kind == "choice":
            control = QComboBox()
            for title, value in param.choices:
                control.addItem(title, value)
            default_index = 0
            for index, (_title, value) in enumerate(param.choices):
                if value == param.default:
                    default_index = index
                    break
            control.setCurrentIndex(default_index)
            control.currentIndexChanged.connect(self._refresh_preview)
            control.installEventFilter(self)
            if param.tooltip:
                control.setToolTip(param.tooltip)
            return control

        if param.kind == "bool":
            control = QCheckBox()
            control.setChecked(bool(param.default))
            control.toggled.connect(self._refresh_preview)
            if param.tooltip:
                control.setToolTip(param.tooltip)
            return control

        if param.kind == "grid9":
            control = Grid9Selector(param.default)
            control.valueChanged.connect(self._refresh_preview)
            if param.tooltip:
                control.setToolTip(param.tooltip)
            return control

        if param.kind == "layer_choice":
            control = QComboBox()
            for title, value in self._available_layers(param.default):
                control.addItem(title, value)
            default_index = 0
            for idx in range(control.count()):
                if control.itemData(idx) == param.default:
                    default_index = idx
                    break
            control.setCurrentIndex(default_index)
            control.currentIndexChanged.connect(self._refresh_preview)
            control.installEventFilter(self)
            if param.tooltip:
                control.setToolTip(param.tooltip)
            return control

        if param.kind == "int":
            control = QSpinBox()
            control.setRange(int(param.minimum), int(param.maximum))
            control.setValue(int(param.default))
            control.setKeyboardTracking(False)
            control.valueChanged.connect(self._refresh_preview)
            control.installEventFilter(self)
            if param.tooltip:
                control.setToolTip(param.tooltip)
            return control

        control = QDoubleSpinBox()
        control.setDecimals(param.decimals)
        control.setRange(param.minimum, param.maximum)
        control.setValue(float(param.default))
        control.setKeyboardTracking(False)
        if param.suffix:
            control.setSuffix(param.suffix)
        control.valueChanged.connect(self._refresh_preview)
        control.installEventFilter(self)
        if param.tooltip:
            control.setToolTip(param.tooltip)
        return control

    def _available_layers(self, default_value):
        layers = []
        seen = set()
        lv = _current_layout_view()
        if lv is not None:
            cv = lv.active_cellview()
            if cv is not None and cv.layout() is not None:
                layout = cv.layout()
                try:
                    infos = list(layout.layer_infos())
                except Exception:
                    infos = []
                for info in infos:
                    if info is None:
                        continue
                    value = (int(info.layer), int(info.datatype))
                    if value in seen:
                        continue
                    seen.add(value)
                    label = f"{info.layer}/{info.datatype}"
                    if getattr(info, "name", ""):
                        label += f" {info.name}"
                    layers.append((label, value))
        if default_value not in seen:
            layers.insert(0, (f"{default_value[0]}/{default_value[1]}", default_value))
        return layers

    def _values(self):
        values = {}
        for param in self._current_tool().params:
            control = self.controls[param.key]
            if param.kind == "string":
                values[param.key] = control.text()
            elif param.kind in ("choice", "layer_choice"):
                values[param.key] = control.currentData()
            elif param.kind == "bool":
                values[param.key] = control.isChecked()
            elif param.kind == "grid9":
                values[param.key] = control.value()
            else:
                values[param.key] = control.value()
        return values

    def _set_param_enabled(self, key, enabled):
        control = self.controls.get(key)
        if control is None:
            return
        control.setEnabled(bool(enabled))
        parent = control.parentWidget()
        if parent is not None and isinstance(parent.layout(), QFormLayout):
            label = parent.layout().labelForField(control)
            if label is not None:
                label.setEnabled(bool(enabled))

    def _apply_dynamic_param_states(self):
        tool = self._current_tool()
        for param in tool.params:
            self._set_param_enabled(param.key, True)

        if tool.key != "custom_global_mark":
            if tool.key == "nano_pattern_array":
                values = self._values()
                quadrant_mode = str(values.get("layout_mode", "quadrants")).lower() == "quadrants"
                for key in ("quadrant_tl", "quadrant_tr", "quadrant_bl", "quadrant_br"):
                    self._set_param_enabled(key, quadrant_mode)
                for key in ("pattern_family", "dot_shapes", "dot_lattice", "line_orientation", "array_columns"):
                    self._set_param_enabled(key, not quadrant_mode)
                family = str(values.get("pattern_family", "both")).lower()
                dot_shapes = str(values.get("dot_shapes", "all")).lower()
                if not quadrant_mode:
                    self._set_param_enabled("dot_shapes", family in ("both", "dots"))
                    self._set_param_enabled("dot_lattice", family in ("both", "dots") and dot_shapes in ("all", "circle"))
                    self._set_param_enabled("line_orientation", family in ("both", "lines"))
                label_mode = str(values.get("label_mode", "same_metal")).lower()
                for key in ("label_size", "label_band_height", "label_clearance"):
                    self._set_param_enabled(key, label_mode != "off")
                self._set_param_enabled("layer_labels", label_mode == "dedicated")
                marks_enabled = bool(values.get("enable_block_marks", True))
                for key in ("mark_size", "mark_width", "layer_marks"):
                    self._set_param_enabled(key, marks_enabled)
                return
            if tool.key == "raith_ebl_global_mark":
                values = self._values()
                show_corner_text = bool(values.get("enable_corner_text", True))
                for key in ("coord_text_size", "label_text_size", "text_offset"):
                    self._set_param_enabled(key, show_corner_text)
            if tool.key == "cv_mark_array":
                values = self._values()
                basis_mode = values.get("array_mode", "pitch") == "basis"
                fill_active = basis_mode and values.get("basis_extent", "active") == "active"
                for key in ("basis_extent", "origin_x", "origin_y", "col_vec_x", "col_vec_y", "row_vec_x", "row_vec_y", "reference_col_intervals", "reference_row_intervals"):
                    self._set_param_enabled(key, basis_mode)
                for key in ("active_center_x", "active_center_y", "numbering_corner"):
                    self._set_param_enabled(key, fill_active)
                for key in ("col_count", "row_count"):
                    self._set_param_enabled(key, basis_mode and not fill_active)
                for key in ("mark_pitch_x", "mark_pitch_y"):
                    self._set_param_enabled(key, not basis_mode)
                is_bonecross = str(values.get("mark_type", "bonecross")).lower() == "bonecross"
                for key in ("mark_fine_width", "mark_fine_ratio"):
                    self._set_param_enabled(key, is_bonecross)
            if tool.key == "text_pattern_array":
                values = self._values()
                array_mode = str(values.get("array_mode", "2d")).lower()
                is_1d = array_mode == "1d"
                for key in ("count_1d", "step_1d_x", "step_1d_y"):
                    self._set_param_enabled(key, is_1d)
                for key in ("row_count", "col_count", "row_vec_x", "row_vec_y", "col_vec_x", "col_vec_y"):
                    self._set_param_enabled(key, not is_1d)
            return

        values = self._values()
        style = str(values.get("mark_style", "ebl_composite")).lower()
        is_ebl = style == "ebl_composite"
        is_regular_polygon = style == "regular_polygon"
        is_chamfered_octagon = style == "chamfered_octagon"
        show_coord_text = bool(values.get("enable_coord_text", True))
        show_label = bool(values.get("enable_label", True))
        enable_frame = bool(values.get("ebl_enable_frame", True))
        enable_align_layers = bool(values.get("ebl_enable_alignment_layers", True))

        simple_param_keys = [
            "mark_size",
            "mark_width",
            "mark_rotation",
            "polygon_sides",
            "chamfer_ratio",
        ]
        ebl_param_keys = [
            "main_reference_slot",
            "ebl_main_size",
            "ebl_main_width",
            "ebl_small_size",
            "ebl_small_width",
            "ebl_small_dist",
            "ebl_enable_frame",
            "ebl_enable_alignment_layers",
            "ebl_auto_align_length",
            "ebl_auto_align_width",
            "ebl_auto_align_offset",
            "ebl_manual_align_size",
        ]

        for key in simple_param_keys:
            self._set_param_enabled(key, not is_ebl)
        for key in ebl_param_keys:
            self._set_param_enabled(key, is_ebl)

        self._set_param_enabled("polygon_sides", (not is_ebl) and is_regular_polygon)
        self._set_param_enabled("chamfer_ratio", (not is_ebl) and is_chamfered_octagon)

        self._set_param_enabled("coord_text_size", show_coord_text)
        for key in ("label_pattern", "label_size", "label_offset_x", "label_offset_y", "label_anchor"):
            self._set_param_enabled(key, show_label)

        self._set_param_enabled("layer_mark_frame", is_ebl and enable_frame)
        self._set_param_enabled("layer_auto_align", is_ebl and enable_align_layers)
        self._set_param_enabled("layer_manual_align", is_ebl and enable_align_layers)
        for key in ("ebl_auto_align_length", "ebl_auto_align_width", "ebl_auto_align_offset", "ebl_manual_align_size"):
            self._set_param_enabled(key, is_ebl and enable_align_layers)

    def _set_control_value(self, param, value):
        control = self.controls.get(param.key)
        if control is None or value is None:
            return
        if param.kind == "string":
            control.setText(str(value))
            return
        if param.kind in ("choice", "layer_choice"):
            for idx in range(control.count()):
                if control.itemData(idx) == value:
                    control.setCurrentIndex(idx)
                    return
            return
        if param.kind == "bool":
            control.setChecked(bool(value))
            return
        if param.kind == "grid9":
            control.setValue(value)
            return
        if param.kind == "int":
            control.setValue(int(value))
            return
        control.setValue(float(value))

    def _layer_visibility(self):
        return {key: checkbox.isChecked() for key, checkbox in self.layer_checks.items()}

    def _update_layer_controls(self, tool):
        while self.layer_row.count():
            item = self.layer_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.layer_checks = {}
        for key, label in tool.preview_layers:
            checkbox = QCheckBox(label)
            checkbox.setChecked(True)
            checkbox.toggled.connect(self._refresh_preview)
            self.layer_row.addWidget(checkbox)
            self.layer_checks[key] = checkbox
        self.layer_row.addStretch(1)

    def _config_payload(self):
        tool = self._current_tool()
        values = self._values()
        payload = {
            "format": "nanomark-toolkit-config",
            "version": 1,
            "tool_key": tool.key,
            "tool_title": tool.title,
            "values": _serialize_values(values),
        }
        if tool.key == "cv_mark_array" and values.get("array_mode") == "basis" and values.get("basis_extent") == "active":
            from utils.cv_mark_utils import CVMarkUtils
            records = _cv_active_records(values)
            nx, ny = max(r[0] for r in records)+1, max(r[1] for r in records)+1
            encoding = CVMarkUtils.resolve_encoding(required_count=max(nx, ny), family=values["cv_family"], depth=values["cv_depth"])
            capacity = CVMarkUtils.capacity(encoding)
            if values["aruco_id_mode"] != "modulo" and max(nx, ny) > capacity:
                raise ValueError("Selected dictionary cannot contain all array row/column IDs.")
            payload["cv_grid"] = {"version": 1, "dictionary": CVMarkUtils.encoding_spec(encoding)["opencv_name"],
                "columns": nx, "rows": ny, "numbering_corner": values["numbering_corner"],
                "marks": [{"column_id": i % capacity, "row_id": j % capacity, "center_um": [x, y]} for i, j, x, y in records]}
        return payload

    def _deserialize_values(self, tool, values):
        deserialized = {}
        params_by_key = {param.key: param for param in tool.params}
        if tool.key == "cv_mark_array":
            # A legacy pitch config must also reset an already-open basis form.
            deserialized["array_mode"] = values.get("array_mode", "pitch")
            deserialized["include_guides"] = values.get("include_guides", True)
            deserialized["include_info"] = values.get("include_info", True)
            deserialized["basis_extent"] = values.get("basis_extent", "counts")
            for key in ("active_center_x", "active_center_y", "numbering_corner", "reference_col_intervals", "reference_row_intervals"):
                deserialized[key] = values.get(key, params_by_key[key].default)
        for key, value in values.items():
            param = params_by_key.get(key)
            if param is None:
                continue
            if param.kind == "layer_choice" and isinstance(value, (list, tuple)) and len(value) == 2:
                deserialized[key] = (int(value[0]), int(value[1]))
            else:
                deserialized[key] = value
        if tool.key == "cv_mark_array" and "cv_encoding" in values:
            try:
                from utils.cv_mark_utils import CVMarkUtils

                family, depth = CVMarkUtils.split_encoding(values["cv_encoding"])
                if "cv_family" in params_by_key:
                    deserialized.setdefault("cv_family", family)
                if "cv_depth" in params_by_key:
                    deserialized.setdefault("cv_depth", depth if family != "aruco_original" else "auto")
            except Exception:
                pass
        return deserialized

    def _export_config(self):
        tool = self._current_tool()
        default_name = f"{tool.key}_config.json"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export NanoMark Config",
            default_name,
            "JSON Files (*.json);;All Files (*)",
        )
        if not file_path:
            return
        try:
            payload = self._config_payload()
            with open(file_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))
            return
        self.status_label.setText(f"Config exported: {file_path}")

    def _import_config(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import NanoMark Config",
            "",
            "JSON Files (*.json);;All Files (*)",
        )
        if not file_path:
            return
        try:
            with open(file_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except Exception as exc:
            QMessageBox.critical(self, "Import Failed", str(exc))
            return

        tool_key = payload.get("tool_key")
        if tool_key not in self.tool_specs:
            QMessageBox.critical(self, "Import Failed", f"Unsupported tool_key: {tool_key}")
            return

        tool_index = self.tool_select.findData(tool_key)
        if tool_index < 0:
            QMessageBox.critical(self, "Import Failed", f"Tool not found in GUI: {tool_key}")
            return

        self.tool_select.setCurrentIndex(tool_index)
        tool = self._current_tool()
        values = self._deserialize_values(tool, payload.get("values", {}))
        for param in tool.params:
            if param.key in values:
                self._set_control_value(param, values[param.key])
        self.status_label.setText(f"Config imported: {file_path}")
        self._refresh_preview()

    def _refresh_preview(self):
        tool = self._current_tool()
        try:
            self._apply_dynamic_param_states()
            if tool.key == "nano_pattern_array":
                # Full-resolution sweeps can contain >100k polygons. Avoid
                # rebuilding on every keystroke; Preview remains explicit.
                self.preview.scene().clear()
                hint = self.preview.scene().addText("Parameters ready - click Preview to generate")
                hint.setDefaultTextColor(QColor("#d9d9d9"))
                hint.setPos(-135.0, -10.0)
                self.status_label.setText("Parameters changed - click Preview")
                return
            self.preview.draw_mark_preview(tool, self._values(), self._layer_visibility(), preserve_view=True)
            if self.preview.last_error:
                raise ValueError(self.preview.last_error)
            self._update_cv_coverage()
            self.status_label.setText("Preview updated")
        except Exception as exc:
            self.status_label.setText(f"Preview failed: {exc}")

    def _refit_preview(self):
        tool = self._current_tool()
        try:
            self.preview.draw_mark_preview(tool, self._values(), self._layer_visibility(), preserve_view=False)
            if self.preview.last_error:
                raise ValueError(self.preview.last_error)
            self._update_cv_coverage()
            self.status_label.setText("Preview refit")
        except Exception as exc:
            self.status_label.setText(f"Preview failed: {exc}")

    def _update_cv_coverage(self):
        if self._current_tool().key != "cv_mark_array":
            return
        values = self._values()
        if values.get("array_mode") != "basis" or values.get("basis_extent") != "active":
            self.coverage_label.setText("Select Three-point basis and Fill Active Area to fill around the reference marks.")
            return
        records = _cv_active_records(values)
        nx, ny = max(r[0] for r in records)+1, max(r[1] for r in records)+1
        for key, count in (("col_count", nx), ("row_count", ny)):
            self.controls[key].blockSignals(True)
            self.controls[key].setValue(count)
            self.controls[key].blockSignals(False)
        self.coverage_label.setText(f"{len(records)} marks; {ny} rows; up to {nx} columns. O, A and B are included. Mark centres on the area boundary are included.")

    def _insert_tool(self):
        lv = _current_layout_view()
        if lv is None:
            QMessageBox.warning(self, "No View", "Open a layout first.")
            return
        cv = lv.active_cellview()
        if cv is None or cv.layout() is None or cv.cell is None:
            QMessageBox.warning(self, "No Active Cell", "Open or create a layout cell first.")
            return

        tool = self._current_tool()
        try:
            source_layout, source_top = tool.generator(self._values())
            _insert_layout_into_active_cell(cv.layout(), cv.cell, source_layout, source_top)
            lv.add_missing_layers()
            lv.zoom_fit()
            self.status_label.setText(f"{tool.title} inserted into active cell")
        except Exception as exc:
            QMessageBox.critical(self, "Insert Failed", str(exc))


CUSTOM_GLOBAL_MARK_TOOL = ToolSpec(
    key="custom_global_mark",
    title="Custom Global Mark Grid",
    generator=_generate_custom_global_grid,
    preview_layers=[
        ("chip", "Chip"),
        ("active", "Active"),
        ("mechanical", "Guide"),
        ("mark", "Mark / Text"),
        ("mark_frame", "Frame"),
        ("auto_align", "Auto Align"),
        ("manual_align", "Manual Align"),
    ],
    layer_mapping={
        "chip": "layer_chip",
        "active": "layer_active",
        "mechanical": "layer_mechanical",
        "mark": "layer_mark",
        "mark_frame": "layer_mark_frame",
        "auto_align": "layer_auto_align",
        "manual_align": "layer_manual_align",
    },
    params=[
        ParameterSpec("chip_width", "Chip Width", "Layout", 10000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("chip_height", "Chip Height", "Layout", 10000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("active_width", "Active Width", "Layout", 8000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("active_height", "Active Height", "Layout", 8000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("center_x", "Center X", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("center_y", "Center Y", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("span_x", "Half Span X", "Layout", 2000.0, minimum=0.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("span_y", "Half Span Y", "Layout", 2000.0, minimum=0.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("guide_line_width", "Guide Line Width", "Layout", 5.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec(
            "enabled_positions",
            "Enabled Slots",
            "Positions",
            {"tl": True, "tc": True, "tr": True, "cl": True, "cc": True, "cr": True, "bl": True, "bc": True, "br": True},
            kind="grid9",
            tooltip="Enable the 3x3 positions that should place marks.",
        ),
        ParameterSpec(
            "mark_style",
            "Mark Style",
            "Style",
            "ebl_composite",
            kind="choice",
            choices=[
                ("EBL Composite", "ebl_composite"),
                ("Cross", "cross"),
                ("Bonecross", "bonecross"),
                ("Chessboard", "chessboard"),
                ("Square", "square"),
                ("Circle", "circle"),
                ("Diamond", "diamond"),
                ("Triangle", "triangle"),
                ("L Shape", "l_shape"),
                ("T Shape", "t_shape"),
                ("Regular Polygon", "regular_polygon"),
                ("Chamfered Octagon", "chamfered_octagon"),
            ],
        ),
        ParameterSpec("mark_size", "Simple Mark Size", "Style", 120.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_width", "Simple Mark Width", "Style", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec(
            "mark_rotation",
            "Simple Rotation",
            "Style",
            0,
            kind="choice",
            choices=[("0 deg", 0), ("90 deg", 90), ("180 deg", 180), ("270 deg", 270)],
        ),
        ParameterSpec("polygon_sides", "Polygon Sides", "Style", 6, kind="int", minimum=3, maximum=16),
        ParameterSpec("chamfer_ratio", "Chamfer Ratio", "Style", 0.25, minimum=0.01, maximum=0.49),
        ParameterSpec(
            "main_reference_slot",
            "EBL Main Slot",
            "EBL Style",
            "tl",
            kind="choice",
            choices=[
                ("NW", "tl"),
                ("N", "tc"),
                ("NE", "tr"),
                ("W", "cl"),
                ("C", "cc"),
                ("E", "cr"),
                ("SW", "bl"),
                ("S", "bc"),
                ("SE", "br"),
            ],
        ),
        ParameterSpec("ebl_main_size", "EBL Main Size", "EBL Style", 400.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("ebl_main_width", "EBL Main Width", "EBL Style", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("ebl_small_size", "EBL Small Size", "EBL Style", 50.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("ebl_small_width", "EBL Small Width", "EBL Style", 4.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("ebl_small_dist", "EBL Small Distance", "EBL Style", 175.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("ebl_enable_frame", "Enable EBL Frame", "EBL Style", True, kind="bool"),
        ParameterSpec("ebl_enable_alignment_layers", "Enable Align Layers", "EBL Style", True, kind="bool"),
        ParameterSpec("ebl_auto_align_length", "L61 Path Length", "Alignment", 50.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("ebl_auto_align_width", "L61 Path Width", "Alignment", 5.0, minimum=0.001, maximum=10000.0, suffix=" um"),
        ParameterSpec("ebl_auto_align_offset", "L61 Path Offset", "Alignment", 0.0, minimum=0.0, maximum=10000.0, suffix=" um", tooltip="Set 0 to center L61 paths on the wide parts of the main mark."),
        ParameterSpec("ebl_manual_align_size", "L63 Box Size", "Alignment", 0.0, minimum=0.0, maximum=10000.0, suffix=" um", tooltip="Set 0 to match the EBL main mark size."),
        ParameterSpec("enable_coord_text", "Show XY Text", "Text", True, kind="bool"),
        ParameterSpec("coord_text_size", "XY Text Size", "Text", 16.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("enable_label", "Show Label", "Label", True, kind="bool"),
        ParameterSpec("label_pattern", "Label Pattern", "Label", "{slot}", kind="string", tooltip="Use placeholders like {slot}, {slot_key}, {row}, {col}, {row_index}, {col_index}, {x:.0f}, {y:.0f}."),
        ParameterSpec("label_size", "Label Size", "Label", 24.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_offset_x", "Label Offset X", "Label", 80.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("label_offset_y", "Label Offset Y", "Label", 80.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec(
            "label_anchor",
            "Label Anchor",
            "Label",
            "left_bottom",
            kind="choice",
            choices=[
                ("Left Bottom", "left_bottom"),
                ("Left Top", "left_top"),
                ("Center", "center"),
                ("Right Bottom", "right_bottom"),
                ("Right Top", "right_top"),
            ],
        ),
        ParameterSpec("name", "Cell Name", "Output", "custom_global_mark_grid", kind="string"),
        ParameterSpec("layer_chip", "Chip Layer", "Layers", (1, 0), kind="layer_choice"),
        ParameterSpec("layer_active", "Active Layer", "Layers", (2, 0), kind="layer_choice"),
        ParameterSpec("layer_mechanical", "Guide Layer", "Layers", (6, 0), kind="layer_choice"),
        ParameterSpec("layer_mark", "Mark Layer", "Layers", (3, 0), kind="layer_choice"),
        ParameterSpec("layer_mark_frame", "Frame Layer", "Layers", (4, 0), kind="layer_choice"),
        ParameterSpec("layer_auto_align", "Auto Align Layer", "Layers", (61, 0), kind="layer_choice"),
        ParameterSpec("layer_manual_align", "Manual Align Layer", "Layers", (63, 0), kind="layer_choice"),
    ],
)


RAITH_EBL_GLOBAL_MARK_TOOL = ToolSpec(
    key="raith_ebl_global_mark",
    title="Raith EBL Global Mark",
    generator=_generate_raith_ebl_global_mark,
    preview_layers=[
        ("chip", "Sample"),
        ("active", "Active"),
        ("mechanical", "Layout Guide"),
        ("mark", "Mark1 / Text / Small Mark"),
        ("mark2", "Mark2 Overlay"),
        ("manual_align", "L63 Manual Align"),
    ],
    layer_mapping={
        "chip": "layer_chip",
        "active": "layer_active",
        "mechanical": "layer_mechanical",
        "mark": "layer_mark",
        "mark2": "layer_mark2",
        "manual_align": "layer_manual_align",
    },
    params=[
        ParameterSpec("chip_width", "Sample Width", "Layout", 10000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("chip_height", "Sample Height", "Layout", 10000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("active_width", "Active Width", "Layout", 8000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("active_height", "Active Height", "Layout", 8000.0, minimum=1.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("center_x", "Center X", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("center_y", "Center Y", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("span_x", "Layout Half Span X", "Layout", 2000.0, minimum=0.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("span_y", "Layout Half Span Y", "Layout", 2000.0, minimum=0.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("guide_line_width", "Guide Line Width", "Layout", 5.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec(
            "enabled_positions",
            "Enabled Slots",
            "Positions",
            {"tl": True, "tc": True, "tr": True, "cl": True, "cc": False, "cr": True, "bl": True, "bc": True, "br": True},
            kind="grid9",
            tooltip="Corner and side marks are enabled by default; the center C mark is disabled.",
        ),
        ParameterSpec("main_size", "Large Mark Size", "Mark", 400.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("main_width", "Large Line Width", "Mark", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("fine_width", "Fine Line Width", "Mark", 4.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("small_square_size", "Small Square Size", "Satellite", 20.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("satellite_near_offset", "Near Offset", "Satellite", 60.0, minimum=0.0, maximum=10000.0, suffix=" um"),
        ParameterSpec("manual_box_size", "L63 Box Size", "Satellite", 100.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("enable_corner_text", "Show Corner UV / Name", "Text", True, kind="bool"),
        ParameterSpec("coord_text_size", "UV Text Size", "Text", 16.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_text_size", "Name Text Size", "Text", 24.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("text_offset", "Text Edge Offset", "Text", 30.0, minimum=0.0, maximum=10000.0, suffix=" um", tooltip="Clearance from the large-mark centerlines to the nearest text edge."),
        ParameterSpec("name", "Cell Name", "Output", "raith_ebl_global_mark", kind="string"),
        ParameterSpec("layer_chip", "Sample Layer", "Layers", (1, 0), kind="layer_choice"),
        ParameterSpec("layer_active", "Active Layer", "Layers", (2, 0), kind="layer_choice"),
        ParameterSpec("layer_mechanical", "Layout Guide Layer", "Layers", (6, 0), kind="layer_choice"),
        ParameterSpec("layer_mark", "Mark1 Layer", "Layers", (3, 0), kind="layer_choice"),
        ParameterSpec("layer_mark2", "Mark2 Overlay Layer", "Layers", (4, 0), kind="layer_choice"),
        ParameterSpec("layer_manual_align", "L63 Manual Layer", "Layers", (63, 0), kind="layer_choice"),
    ],
)


TEXT_PATTERN_ARRAY_TOOL = ToolSpec(
    key="text_pattern_array",
    title="Text Pattern Array",
    generator=_generate_text_pattern_array,
    preview_layers=[
        ("mark", "Text"),
    ],
    layer_mapping={
        "mark": "layer_text",
    },
    params=[
        ParameterSpec("origin_x", "Origin X", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("origin_y", "Origin Y", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec(
            "array_mode",
            "Array Mode",
            "Array",
            "2d",
            kind="choice",
            choices=[("2D", "2d"), ("1D", "1d")],
        ),
        ParameterSpec("count_1d", "1D Count", "1D Array", 8, kind="int", minimum=1, maximum=10000),
        ParameterSpec("step_1d_x", "1D Step X", "1D Array", 200.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("step_1d_y", "1D Step Y", "1D Array", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("row_count", "Row Count", "2D Array", 5, kind="int", minimum=1, maximum=10000),
        ParameterSpec("col_count", "Col Count", "2D Array", 5, kind="int", minimum=1, maximum=10000),
        ParameterSpec("row_vec_x", "Row Vec X", "2D Array", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("row_vec_y", "Row Vec Y", "2D Array", 200.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("col_vec_x", "Col Vec X", "2D Array", 200.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("col_vec_y", "Col Vec Y", "2D Array", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("text_content", "Text Template", "Text", "WWL{i}{j}", kind="string", tooltip="Fixed text is allowed. Use {i} / {i-1} / {i+2} for numeric increment and {j} / {j-1} / {j+2} for alphabet increment."),
        ParameterSpec("text_size", "Text Size", "Text", 80.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec(
            "text_anchor",
            "Text Anchor",
            "Text",
            "center",
            kind="choice",
            choices=[
                ("Center", "center"),
                ("Left Bottom", "left_bottom"),
                ("Left Top", "left_top"),
                ("Right Bottom", "right_bottom"),
                ("Right Top", "right_top"),
            ],
        ),
        ParameterSpec(
            "text_justify",
            "Text Justify",
            "Text",
            "center",
            kind="choice",
            choices=[("Center", "center"), ("Left", "left"), ("Right", "right")],
        ),
        ParameterSpec("name", "Cell Name", "Output", "text_pattern_array", kind="string"),
        ParameterSpec("layer_text", "Text Layer", "Layers", (3, 0), kind="layer_choice"),
    ],
)


NANO_PATTERN_ARRAY_TOOL = ToolSpec(
    key="nano_pattern_array",
    title="Nano Metal Shape / Line Arrays",
    generator=_generate_nano_pattern_array,
    preview_layers=[
        ("metal1", "Metal 1"), ("metal2", "Metal 2"),
        ("metal3", "Metal 3"), ("metal4", "Metal 4"),
        ("metal5", "Metal 5"), ("labels", "Dedicated Labels"),
        ("marks", "Block Marks"),
    ],
    layer_mapping={
        "metal1": "layer_m1", "metal2": "layer_m2", "metal3": "layer_m3",
        "metal4": "layer_m4", "metal5": "layer_m5",
        "labels": "layer_labels", "marks": "layer_marks",
    },
    params=[
        ParameterSpec("center_x", "Array Center X", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("center_y", "Array Center Y", "Layout", 0.0, minimum=-1000000.0, maximum=1000000.0, suffix=" um"),
        ParameterSpec("block_width", "Block Pitch X", "Layout", 437.5, minimum=20.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("block_height", "Block Pitch Y", "Layout", 437.5, minimum=20.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("block_gap", "Clear Gap Between Blocks", "Layout", 50.0, minimum=0.0, maximum=10000.0, suffix=" um"),
        ParameterSpec("array_columns", "Blocks per Row", "Layout", 16, kind="int", minimum=1, maximum=1000),
        ParameterSpec("feature_sizes", "Feature Sizes CSV", "Sweep", "2,3,5,8,12,20,30,50", kind="string", tooltip="Circle diameter, square side, hexagon flat-to-flat, diamond/cross span, or line width in um."),
        ParameterSpec("edge_gaps", "Edge Gaps CSV", "Sweep", "2,3,5,8,12,20,30,50", kind="string", tooltip="Edge-to-edge dot gap or clear line spacing in um."),
        ParameterSpec("layout_mode", "Distribution Mode", "Quadrants", "quadrants", kind="choice", choices=[("Four Configurable Quadrants", "quadrants"), ("Automatic Sweep Grid", "sweep_grid")]),
        ParameterSpec("quadrant_tl", "Top Left", "Quadrants", "circle_orthogonal", kind="choice", choices=[("Circle - Orthogonal", "circle_orthogonal"), ("Circle - Hexagonal", "circle_hexagonal"), ("Square - Orthogonal", "square_orthogonal"), ("Regular Hexagon - Hexagonal", "hexagon_hexagonal"), ("Horizontal Lines", "line_horizontal"), ("Vertical Lines", "line_vertical"), ("Diamond - Orthogonal", "diamond_orthogonal"), ("Cross - Orthogonal", "cross_orthogonal")]),
        ParameterSpec("quadrant_tr", "Top Right", "Quadrants", "square_orthogonal", kind="choice", choices=[("Circle - Orthogonal", "circle_orthogonal"), ("Circle - Hexagonal", "circle_hexagonal"), ("Square - Orthogonal", "square_orthogonal"), ("Regular Hexagon - Hexagonal", "hexagon_hexagonal"), ("Horizontal Lines", "line_horizontal"), ("Vertical Lines", "line_vertical"), ("Diamond - Orthogonal", "diamond_orthogonal"), ("Cross - Orthogonal", "cross_orthogonal")]),
        ParameterSpec("quadrant_bl", "Bottom Left", "Quadrants", "circle_hexagonal", kind="choice", choices=[("Circle - Orthogonal", "circle_orthogonal"), ("Circle - Hexagonal", "circle_hexagonal"), ("Square - Orthogonal", "square_orthogonal"), ("Regular Hexagon - Hexagonal", "hexagon_hexagonal"), ("Horizontal Lines", "line_horizontal"), ("Vertical Lines", "line_vertical"), ("Diamond - Orthogonal", "diamond_orthogonal"), ("Cross - Orthogonal", "cross_orthogonal")]),
        ParameterSpec("quadrant_br", "Bottom Right", "Quadrants", "hexagon_hexagonal", kind="choice", choices=[("Circle - Orthogonal", "circle_orthogonal"), ("Circle - Hexagonal", "circle_hexagonal"), ("Square - Orthogonal", "square_orthogonal"), ("Regular Hexagon - Hexagonal", "hexagon_hexagonal"), ("Horizontal Lines", "line_horizontal"), ("Vertical Lines", "line_vertical"), ("Diamond - Orthogonal", "diamond_orthogonal"), ("Cross - Orthogonal", "cross_orthogonal")]),
        ParameterSpec("pattern_family", "Pattern Family", "Patterns", "dots", kind="choice", choices=[("Shape Arrays", "dots"), ("Lines", "lines"), ("Shape Arrays + Lines", "both")]),
        ParameterSpec("dot_shapes", "Shape Geometry", "Patterns", "all", kind="choice", choices=[("Circle + Square + Hexagon", "all"), ("Circle", "circle"), ("Square", "square"), ("Regular Hexagon", "hexagon")]),
        ParameterSpec("dot_lattice", "Circle Lattice", "Patterns", "both", kind="choice", choices=[("Orthogonal + Hex", "both"), ("Orthogonal", "orthogonal"), ("Hexagonal", "hexagonal")]),
        ParameterSpec("line_orientation", "Line Orientation", "Patterns", "both", kind="choice", choices=[("Horizontal + Vertical", "both"), ("Horizontal", "horizontal"), ("Vertical", "vertical")]),
        ParameterSpec("pattern_padding", "Pattern Edge Padding", "Clearance", 12.0, minimum=0.0, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_band_height", "Reserved Label Band", "Clearance", 52.0, minimum=1.0, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_clearance", "Label-to-Pattern Gap", "Clearance", 8.0, minimum=0.0, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_size", "Preferred Label Size", "Labels", 17.0, minimum=0.1, maximum=1000.0, suffix=" um", tooltip="Automatically reduced if needed to fit inside the reserved label band."),
        ParameterSpec("label_mode", "Label Layer Mode", "Labels", "dedicated", kind="choice", choices=[("Selected Label Layer", "dedicated"), ("Same Metal as Pattern", "same_metal"), ("Off", "off")]),
        ParameterSpec("enable_block_marks", "Shared Corner Marks", "Marks", True, kind="bool"),
        ParameterSpec("mark_size", "Cross Mark Size", "Marks", 40.0, minimum=0.1, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_width", "Cross Mark Width", "Marks", 5.0, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("threshold_m1", "M1 Max Size", "Metal Thresholds", 2.0, minimum=0.001, maximum=10000.0, suffix=" um"),
        ParameterSpec("threshold_m2", "M2 Max Size", "Metal Thresholds", 3.0, minimum=0.001, maximum=10000.0, suffix=" um"),
        ParameterSpec("threshold_m3", "M3 Max Size", "Metal Thresholds", 5.0, minimum=0.001, maximum=10000.0, suffix=" um"),
        ParameterSpec("threshold_m4", "M4 Max Size", "Metal Thresholds", 10.0, minimum=0.001, maximum=10000.0, suffix=" um"),
        ParameterSpec("layer_m1", "Metal 1 Layer", "Metal Layers", (31, 0), kind="layer_choice"),
        ParameterSpec("layer_m2", "Metal 2 Layer", "Metal Layers", (33, 0), kind="layer_choice"),
        ParameterSpec("layer_m3", "Metal 3 Layer", "Metal Layers", (35, 0), kind="layer_choice"),
        ParameterSpec("layer_m4", "Metal 4 Layer", "Metal Layers", (37, 0), kind="layer_choice"),
        ParameterSpec("layer_m5", "Metal 5 Layer", "Metal Layers", (39, 0), kind="layer_choice"),
        ParameterSpec("layer_labels", "Label Layer", "Other Layers", (3, 0), kind="layer_choice", tooltip="Defaults to the same 3/0 layer as shared marks; it remains independently selectable."),
        ParameterSpec("layer_marks", "Shared Mark Layer", "Other Layers", (3, 0), kind="layer_choice"),
        ParameterSpec("name", "Cell Name", "Output", "nano_metal_pattern_array", kind="string"),
    ],
)


MARK_ARRAY_TOOL = ToolSpec(
    key="mark_array",
    title="General Mark Array",
    generator=_generate_mark_array,
    preview_layers=[
        ("mechanical", "Mechanical"),
        ("active", "Active"),
        ("mark", "Mark / Label"),
    ],
    layer_mapping={
        "mechanical": "layer_mechanical",
        "active": "layer_active",
        "mark": "layer_mark",
    },
    params=[
        ParameterSpec("sample_width", "Sample Width", "Layout", 10000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("sample_height", "Sample Height", "Layout", 10000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("active_width", "Active Width", "Layout", 8000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("active_height", "Active Height", "Layout", 8000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("boundary_line_width", "Boundary Line Width", "Layout", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_type", "Mark Type", "Mark", "cross", kind="choice", choices=[("cross", "cross"), ("bonecross", "bonecross"), ("chessboard", "chessboard")]),
        ParameterSpec("mark_size", "Mark Size", "Mark", 52.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_width", "Mark Width", "Mark", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_pitch_x", "Pitch X", "Array", 500.0, minimum=0.01, maximum=100000.0, suffix=" um"),
        ParameterSpec("mark_pitch_y", "Pitch Y", "Array", 504.0, minimum=0.01, maximum=100000.0, suffix=" um"),
        ParameterSpec("label_interval", "Label Interval", "Array", 4, kind="int", minimum=1, maximum=1000),
        ParameterSpec("label_size", "Label Size", "Label", 40.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_offset_x", "Label Offset X", "Label", 50.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("label_offset_y", "Label Offset Y", "Label", 20.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("user_name", "User Name", "Info", "GEMsLab UserName", kind="string"),
        ParameterSpec("info_text_size", "Info Text Size", "Info", 60.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("info_text_offset_x", "Info Offset X", "Info", 20.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("info_text_offset_y", "Info Offset Y", "Info", 250.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("name", "Cell Name", "Output", "mark_array_sample", kind="string"),
        ParameterSpec("layer_mechanical", "Mechanical Layer", "Layers", (1, 0), kind="layer_choice"),
        ParameterSpec("layer_active", "Active Layer", "Layers", (2, 0), kind="layer_choice"),
        ParameterSpec("layer_mark", "Mark Layer", "Layers", (3, 0), kind="layer_choice"),
    ],
)


CV_MARK_ARRAY_TOOL = ToolSpec(
    key="cv_mark_array",
    title="CV-MarkArray",
    generator=_generate_cv_mark_array,
    preview_layers=[
        ("mechanical", "Mechanical"),
        ("active", "Active"),
        ("mark", "Mark / CV / Text"),
    ],
    layer_mapping={
        "mechanical": "layer_mechanical",
        "active": "layer_active",
        "mark": "layer_mark",
    },
    params=[
        ParameterSpec("array_mode", "Array Mode", "Placement", "pitch", kind="choice", choices=[("Pitch / centred", "pitch"), ("Three-point basis", "basis")]),
        ParameterSpec("basis_extent", "Basis Coverage", "Placement", "active", kind="choice", choices=[("Fill Active Area", "active"), ("Fixed Counts (Legacy)", "counts")]),
        ParameterSpec("active_center_x", "Active Center X", "Active Area", 0.0, decimals=6, suffix=" um"),
        ParameterSpec("active_center_y", "Active Center Y", "Active Area", 0.0, decimals=6, suffix=" um"),
        ParameterSpec("active_width", "Active Width (X)", "Active Area", 8000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("active_height", "Active Height (Y)", "Active Area", 8000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("numbering_corner", "Numbering Corner", "Active Area", "top_left", kind="choice", choices=[("Top Left", "top_left"), ("Top Right", "top_right"), ("Bottom Left", "bottom_left"), ("Bottom Right", "bottom_right")], tooltip="Number the actual generated rows and marks from this corner. Display Index Base defaults to 1."),
        ParameterSpec("reference_col_intervals", "OA Reference Intervals", "Array Basis", 1, kind="int", minimum=1, maximum=100000),
        ParameterSpec("reference_row_intervals", "OB Reference Intervals", "Array Basis", 1, kind="int", minimum=1, maximum=100000),
        ParameterSpec("origin_x", "Origin X", "Array Basis", 0.0, decimals=6, suffix=" um"),
        ParameterSpec("origin_y", "Origin Y", "Array Basis", 0.0, decimals=6, suffix=" um"),
        ParameterSpec("col_vec_x", "Column Vector X", "Array Basis", 500.0, decimals=9, suffix=" um"),
        ParameterSpec("col_vec_y", "Column Vector Y", "Array Basis", 0.0, decimals=9, suffix=" um"),
        ParameterSpec("row_vec_x", "Row Vector X", "Array Basis", 0.0, decimals=9, suffix=" um"),
        ParameterSpec("row_vec_y", "Row Vector Y", "Array Basis", 500.0, decimals=9, suffix=" um"),
        ParameterSpec("col_count", "Columns", "Array Basis", 16, kind="int", minimum=1, maximum=10000),
        ParameterSpec("row_count", "Rows", "Array Basis", 16, kind="int", minimum=1, maximum=10000),
        ParameterSpec("include_guides", "Include Boundary Guides", "Layout", True, kind="bool", tooltip="Axis-aligned sample/active boundaries centred on the array. Disable for insertion into an existing GDS."),
        ParameterSpec("include_info", "Include Info Text", "Layout", True, kind="bool", tooltip="Sample and dictionary summary text outside the active frame. Disable to insert marks only."),
        ParameterSpec("sample_width", "Sample Width", "Layout", 10000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("sample_height", "Sample Height", "Layout", 10000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("boundary_line_width", "Boundary Line Width", "Layout", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_type", "Mark Type", "Mark", "bonecross", kind="choice", choices=[("cross", "cross"), ("bonecross", "bonecross"), ("chessboard", "chessboard")]),
        ParameterSpec("mark_size", "Mark Size", "Mark", 80.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_width", "Mark Wide Width", "Mark", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_fine_width", "Mark Fine Width", "Mark", 6.0, minimum=0.001, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_fine_ratio", "Fine Length Ratio", "Mark", 0.20, minimum=0.01, maximum=0.95, decimals=3, tooltip="Fraction of Mark Size occupied by the thin center split-bonecross section."),
        ParameterSpec("mark_pitch_x", "Pitch X", "Array", 500.0, minimum=0.01, maximum=100000.0, suffix=" um"),
        ParameterSpec("mark_pitch_y", "Pitch Y", "Array", 500.0, minimum=0.01, maximum=100000.0, suffix=" um"),
        ParameterSpec("cv_size", "CV Mark Size", "CV Mark", 24.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec(
            "cv_family",
            "CV Family",
            "CV Mark",
            "aruco4x4",
            kind="choice",
            choices=[
                ("DICT_4X4", "aruco4x4"),
                ("DICT_5X5", "aruco5x5"),
                ("DICT_6X6", "aruco6x6"),
                ("DICT_ARUCO_ORIGINAL", "aruco_original"),
            ],
            tooltip="OpenCV ArUco dictionary family used for CV markers.",
        ),
        ParameterSpec(
            "cv_depth",
            "Dictionary Depth",
            "CV Mark",
            "auto",
            kind="choice",
            choices=[
                ("Auto", "auto"),
                ("50", "50"),
                ("100", "100"),
                ("250", "250"),
                ("1000", "1000"),
            ],
            tooltip="Auto selects the smallest dictionary depth in the selected family that can contain the row/column count. Original ignores depth.",
        ),
        ParameterSpec("cv_module_border", "CV Border Bits", "CV Mark", 1, kind="int", minimum=1, maximum=4, tooltip="Dark module border around the encoded payload."),
        ParameterSpec("quad_gap", "Quadrant Gap", "CV Mark", 15.0, minimum=0.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("text_size", "Text Size", "Text", 24.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("index_base", "Display Index Base", "Text", 1, kind="int", minimum=0, maximum=100000),
        ParameterSpec(
            "aruco_id_mode",
            "ID Wrap Mode",
            "CV Mark",
            "strict",
            kind="choice",
            choices=[("Strict", "strict"), ("Modulo Capacity", "modulo")],
            tooltip="Strict raises an error when a forced encoding cannot contain the row or column index.",
        ),
        ParameterSpec("user_name", "User Name", "Info", "GEMsLab UserName", kind="string"),
        ParameterSpec("info_text_size", "Info Text Size", "Info", 60.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("info_text_offset_x", "Info Offset X", "Info", 20.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("info_text_offset_y", "Info Offset Y", "Info", 250.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("name", "Cell Name", "Output", "cv_mark_array_sample", kind="string"),
        ParameterSpec("layer_mechanical", "Mechanical Layer", "Layers", (1, 0), kind="layer_choice"),
        ParameterSpec("layer_active", "Active Layer", "Layers", (2, 0), kind="layer_choice"),
        ParameterSpec("layer_mark", "Mark / CV / Text Layer", "Layers", (3, 0), kind="layer_choice"),
    ],
)


WRITEFIELD_TOOL = ToolSpec(
    key="writefield_mark",
    title="EBL Writefield Mark",
    generator=_generate_writefield_array,
    preview_layers=[
        ("mechanical", "Mechanical"),
        ("active", "Active"),
        ("mark", "Mark"),
        ("mark_frame", "Frame"),
        ("caliper", "Caliper"),
        ("auto_align", "Auto Align"),
        ("manual_align", "Manual Align"),
    ],
    layer_mapping={
        "mechanical": "layer_mechanical",
        "active": "layer_active",
        "mark": "layer_mark",
        "mark_frame": "layer_mark_frame",
        "caliper": "layer_caliper",
        "auto_align": "layer_auto_align",
        "manual_align": "layer_manual_align",
    },
    params=[
        ParameterSpec("sample_width", "Sample Width", "Layout", 10000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("sample_height", "Sample Height", "Layout", 10000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("active_width", "Active Width", "Layout", 7000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("active_height", "Active Height", "Layout", 7000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("writefield_size", "Writefield Size", "Layout", 1000.0, minimum=1.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("mark_main_size", "Main Mark Size", "Center Mark", 80.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_main_width", "Main Mark Width", "Center Mark", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_small_size", "Small Mark Size", "Center Mark", 15.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_small_width", "Small Mark Width", "Center Mark", 2.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_small_dist", "Small Mark Distance", "Center Mark", 50.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("l_marker_length", "L Marker Length", "Center Mark", 100.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("l_marker_width", "L Marker Width", "Center Mark", 5.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("frame_width", "Frame Width", "Center Mark", 0.0, minimum=0.0, maximum=10000.0, suffix=" um", tooltip="Set 0 to use automatic frame width."),
        ParameterSpec("boundary_line_width", "Boundary Line Width", "Boundary", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("mark_offset_x", "Corner Offset X", "Boundary", 100.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("mark_offset_y", "Corner Offset Y", "Boundary", 100.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("global_mark_offset", "Global Mark Offset", "Global Mark", 200.0, minimum=0.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("global_mark_main_size", "Global Main Size", "Global Mark", 400.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("global_mark_main_width", "Global Main Width", "Global Mark", 10.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("global_mark_small_size", "Global Small Size", "Global Mark", 50.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("global_mark_small_width", "Global Small Width", "Global Mark", 4.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("global_mark_small_dist", "Global Small Distance", "Global Mark", 175.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_size", "Field Label Size", "Labels", 15.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("label_offset_x", "Field Label Offset X", "Labels", -70.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("label_offset_y", "Field Label Offset Y", "Labels", -75.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("user_name", "User Name", "Info", "GEMsLab UserName", kind="string"),
        ParameterSpec("info_text_size", "Info Text Size", "Info", 50.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("info_text_offset_x", "Info Offset X", "Info", -100.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("info_text_offset_y", "Info Offset Y", "Info", -95.0, minimum=-100000.0, maximum=100000.0, suffix=" um"),
        ParameterSpec("info_text_line_width", "Info Text Line Width", "Info", 0.0, minimum=-1000.0, maximum=1000.0, suffix=" um"),
        ParameterSpec("enable_caliper", "Enable Caliper", "Caliper", True, kind="bool"),
        ParameterSpec("caliper_width", "Caliper Width", "Caliper", 2.0, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("caliper_top_right_pitch", "Top/Right Pitch", "Top/Right Caliper", 5.0, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("caliper_top_right_num_side", "Top/Right Tick Count", "Top/Right Caliper", 10, kind="int", minimum=0, maximum=1000),
        ParameterSpec("caliper_top_right_tick_length", "Top/Right Tick Length", "Top/Right Caliper", 10.0, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("caliper_top_right_center_length", "Top/Right Center Length", "Top/Right Caliper", 20.0, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("caliper_bottom_left_pitch", "Bottom/Left Pitch", "Bottom/Left Caliper", 5.1, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("caliper_bottom_left_num_side", "Bottom/Left Tick Count", "Bottom/Left Caliper", 10, kind="int", minimum=0, maximum=1000),
        ParameterSpec("caliper_bottom_left_tick_length", "Bottom/Left Tick Length", "Bottom/Left Caliper", 10.0, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("caliper_bottom_left_center_length", "Bottom/Left Center Length", "Bottom/Left Caliper", 20.0, minimum=0.01, maximum=1000.0, suffix=" um"),
        ParameterSpec("enable_alignment_layers", "Enable Alignment Layers", "Alignment", True, kind="bool"),
        ParameterSpec("auto_align_length", "L61 Path Length", "Alignment", 50.0, minimum=0.01, maximum=10000.0, suffix=" um"),
        ParameterSpec("auto_align_width", "L61 Path Width", "Alignment", 5.0, minimum=0.001, maximum=10000.0, suffix=" um"),
        ParameterSpec("auto_align_offset", "L61 Path Offset", "Alignment", 0.0, minimum=0.0, maximum=10000.0, suffix=" um", tooltip="Set 0 to center L61 paths on the wide parts of the main mark."),
        ParameterSpec("manual_align_size", "L63 Box Size", "Alignment", 0.0, minimum=0.0, maximum=10000.0, suffix=" um", tooltip="Set 0 to match the main mark size."),
        ParameterSpec("layer_mechanical", "Mechanical Layer", "Layers", (1, 0), kind="layer_choice"),
        ParameterSpec("layer_active", "Active Layer", "Layers", (2, 0), kind="layer_choice"),
        ParameterSpec("layer_mark", "Mark Layer", "Layers", (3, 0), kind="layer_choice"),
        ParameterSpec("layer_mark_frame", "Frame Layer", "Layers", (4, 0), kind="layer_choice"),
        ParameterSpec("layer_caliper", "Caliper Layer", "Layers", (5, 0), kind="layer_choice"),
        ParameterSpec("layer_auto_align", "Auto Align Layer", "Layers", (61, 0), kind="layer_choice"),
        ParameterSpec("layer_manual_align", "Manual Align Layer", "Layers", (63, 0), kind="layer_choice"),
    ],
)


_dialog_ref = None


def launch_nanomark_dialog():
    # Keep a module-level reference so the Qt dialog remains alive after launch.
    global _dialog_ref
    if _dialog_ref is None:
        _dialog_ref = NanoMarkDialog([WRITEFIELD_TOOL, CUSTOM_GLOBAL_MARK_TOOL, RAITH_EBL_GLOBAL_MARK_TOOL, NANO_PATTERN_ARRAY_TOOL, TEXT_PATTERN_ARRAY_TOOL, MARK_ARRAY_TOOL, CV_MARK_ARRAY_TOOL])
    _dialog_ref.show()
    _dialog_ref.raise_()
    _dialog_ref.activateWindow()
