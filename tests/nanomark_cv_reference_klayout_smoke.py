"""Run with klayout_app.exe -z -nc -rx -r tests/nanomark_cv_reference_klayout_smoke.py."""

import importlib.util
import os
import sys

import pya
from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFont, QFontDatabase

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
path = os.path.join(ROOT, "lymtoolkit", "toolkit", "nanomark-toolkit", "nanomark_toolkit.py")
spec = importlib.util.spec_from_file_location("nanomark_cv_reference_smoke", path)
gui = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gui
spec.loader.exec_module(gui)

app = QApplication.instance() or QApplication([])
QFontDatabase.addApplicationFont("C:/Windows/Fonts/arial.ttf")
QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
app.setFont(QFont("Arial", 10))
view = pya.LayoutView()
cv_index = view.create_layout(True)
cv = view.cellview(cv_index)
top = cv.layout().create_cell("TOP")
cv.cell = top
view.active_cellview_index = cv_index
gui._current_layout_view = lambda: view
dialog = gui.NanoMarkDialog([gui.CV_MARK_ARRAY_TOOL])
dialog.controls["active_center_x"].setValue(600)
dialog.controls["active_center_y"].setValue(500)
dialog.controls["active_width"].setValue(2400)
dialog.controls["active_height"].setValue(1800)

def check_loaded(expected):
    dialog._load_cv_references(True)
    assert dialog.reference_combos[0].count() == expected, dialog.status_label.text()
    dialog._apply_cv_references()
    assert dialog._values()["array_mode"] == "basis", dialog.status_label.text()

for xy in ((100, 200), (600, 250), (150, 800)):
    annotation = pya.Annotation()
    annotation.points = [pya.DPoint(*xy)]
    view.insert_annotation(annotation)
check_loaded(3)
values = dialog._values()
assert (values["origin_x"], values["origin_y"]) == (100, 200)
assert (values["col_vec_x"], values["col_vec_y"]) == (500, 50)
assert (values["row_vec_x"], values["row_vec_y"]) == (50, 600)

view.clear_annotations()
annotation = pya.Annotation()
annotation.outline = pya.Annotation.OutlineBox
annotation.p1, annotation.p2 = pya.DPoint(100, 200), pya.DPoint(1100, 800)
view.insert_annotation(annotation)
check_loaded(4)

# A selected physical GDS box goes through ObjectInstPath, not annotation APIs.
view.clear_annotations()
shape = top.shapes(cv.layout().layer(10, 0)).insert(pya.DBox(100, 200, 1100, 800).to_itype(cv.layout().dbu))
obj = pya.ObjectInstPath()
obj.top, obj.cv_index, obj.shape = top.cell_index(), cv_index, shape
view.object_selection = [obj]
dialog._load_cv_references(False)
assert dialog.reference_combos[0].count() == 4, dialog.status_label.text()
dialog._apply_cv_references()
assert dialog._values()["col_vec_x"] == 1000, dialog.status_label.text()
view.clear_object_selection()

# Annotation coordinates belong to the context cell; generation uses the child.
child = cv.layout().create_cell("CHILD")
instance = top.insert(pya.DCellInstArray(child.cell_index(), pya.DCplxTrans(2, 90, False, 300, 400)))
cv.context_path = [pya.InstElement(instance)]
assert cv.cell.cell_index() == child.cell_index()
transform = cv.context_dtrans()
for xy in ((100, 200), (600, 250), (150, 800)):
    annotation = pya.Annotation()
    annotation.points = [transform * pya.DPoint(*xy)]
    view.insert_annotation(annotation)
check_loaded(3)
assert dialog._values()["origin_x"] == 100, dialog.status_label.text()
assert dialog._values()["origin_y"] == 200, dialog.status_label.text()
assert dialog._values()["col_vec_x"] == 500, dialog.status_label.text()
cv.cell = top

view.clear_annotations()
annotation = pya.Annotation()
annotation.points = [pya.DPoint(100, 200), pya.DPoint(600, 250), pya.DPoint(150, 800)]
view.insert_annotation(annotation)
check_loaded(3)
dialog.controls["col_count"].setValue(3)
dialog.controls["row_count"].setValue(2)
dialog.controls["include_guides"].setChecked(False)
dialog.controls["include_info"].setChecked(False)
assert not dialog.controls["col_count"].isEnabled()
assert not dialog.controls["row_count"].isEnabled()
payload = dialog._config_payload()
assert payload["cv_grid"]["numbering_corner"] == "top_left"
assert payload["cv_grid"]["marks"][0]["column_id"] == 0
assert payload["cv_grid"]["marks"][0]["row_id"] == 0
locations = {tuple(mark["center_um"]) for mark in payload["cv_grid"]["marks"]}
assert {(100, 200), (600, 250), (150, 800)} <= locations
assert len(locations) > 6  # The active area, rather than fixed counts, controls coverage.
# Moving the active area changes coverage without changing the reference grid.
saved_values = dialog._values()
dialog.controls["active_center_x"].setValue(1000)
shifted = dialog._config_payload()
assert shifted["cv_grid"]["marks"] != payload["cv_grid"]["marks"]
assert {(100, 200), (600, 250), (150, 800)} <= {tuple(m["center_um"]) for m in shifted["cv_grid"]["marks"]}
dialog.controls["active_center_x"].setValue(saved_values["active_center_x"])
# New config fields round-trip; old basis configs retain their previous count mode.
decoded = dialog._deserialize_values(gui.CV_MARK_ARRAY_TOOL, payload["values"])
assert decoded["basis_extent"] == "active"
assert decoded["numbering_corner"] == "top_left"
assert dialog._deserialize_values(gui.CV_MARK_ARRAY_TOOL, {"array_mode": "basis"})["basis_extent"] == "counts"
dialog._insert_tool()
assert "inserted" in dialog.status_label.text(), dialog.status_label.text()
assert not top.is_empty()
dialog.resize(1250, 900)
dialog.show()
app.processEvents()
dialog._refit_preview()
assert not any("Preview unavailable" in item.toPlainText() for item in dialog.preview.scene().items() if hasattr(item, "toPlainText"))
dialog.grab().save(os.path.join(ROOT, "output", "nanomark_cv_basis_preview.png"))
assert dialog._deserialize_values(gui.CV_MARK_ARRAY_TOOL, {"mark_pitch_x": 300})["array_mode"] == "pitch"
dialog.close()
print("NanoMark CV reference smoke test passed: crosses, box, multi-ruler, generation and insertion")
