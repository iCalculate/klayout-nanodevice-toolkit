"""KLayout batch smoke test for NanoMark nano metal pattern arrays."""

import importlib.util
import os
import sys

import pya


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

toolkit_path = os.path.join(
    ROOT, "lymtoolkit", "toolkit", "nanomark-toolkit", "nanomark_toolkit.py"
)
spec = importlib.util.spec_from_file_location("nanomark_nano_pattern_smoke", toolkit_path)
toolkit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(toolkit)

if toolkit.NANO_PATTERN_ARRAY_TOOL.key != "nano_pattern_array":
    raise RuntimeError("Nano pattern tool is not registered with the expected key")

values = {param.key: param.default for param in toolkit.NANO_PATTERN_ARRAY_TOOL.params}
values.update({
    "layout_mode": "sweep_grid",
    "feature_sizes": "2,3,5,8,12",
    "edge_gaps": "2",
    "pattern_family": "lines",
    "line_orientation": "horizontal",
    "block_width": 120.0,
    "block_height": 120.0,
    "block_gap": 30.0,
    "array_columns": 4,
    "label_band_height": 24.0,
    "label_clearance": 5.0,
    "pattern_padding": 5.0,
    "label_mode": "dedicated",
    "enable_block_marks": False,
})
layout, cell = toolkit.NANO_PATTERN_ARRAY_TOOL.generator(values)
for layer_number in (31, 33, 35, 37, 39):
    if pya.Region(cell.begin_shapes_rec(layout.layer(layer_number, 0))).is_empty():
        raise RuntimeError("Expected routed geometry on layer {}/0".format(layer_number))
if cell.shapes(layout.layer(3, 0)).is_empty():
    raise RuntimeError("Expected polygon labels on the default mark layer 3/0")
for layer_index in layout.layer_indices():
    for shape in cell.shapes(layer_index).each():
        if shape.is_text():
            raise RuntimeError("Nano pattern output contains a GDS TEXT object")

if cell.is_leaf() or not list(cell.each_inst()):
    raise RuntimeError("Nano pattern generator flattened the array hierarchy")

target_layout = pya.Layout()
target_layout.dbu = 0.001
target = target_layout.create_cell("TARGET")
toolkit._insert_layout_into_active_cell(target_layout, target, layout, cell)
if target.is_leaf() or not list(target.each_inst()):
    raise RuntimeError("NanoMark insertion did not preserve CellInstArray hierarchy")

print("NanoMark nano metal pattern smoke test passed")
