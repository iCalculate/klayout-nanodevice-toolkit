"""Registry, configuration compatibility and explicit regeneration for all tools."""
import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT,os.path.join(ROOT,"lymtoolkit","toolkit","nanodevice-toolkit")]
import pya
from PyQt5.QtWidgets import QApplication,QFileDialog
import nanodevice_toolkit as gui

APP = QApplication.instance() or QApplication([])


def test_all_function_declarations_and_coercion():
    assert len(gui.MOS_LOGIC_TOOLS) == 18
    assert len({t.key for t in gui.MOS_LOGIC_TOOLS}) == 18
    for tool in gui.MOS_LOGIC_TOOLS:
        assert tool.key in gui.DIRECT_PREVIEW_TOOL_KEYS
        assert os.path.isfile(tool.documentation_path)
        assert tool.preview_policy == "manual"
        declaration = pya.Library.library_by_name(tool.library_name).layout().pcell_declaration(tool.pcell_name)
        assert [p.name for p in declaration.get_parameters()] == [p.key for p in tool.params]
        values = [p.default for p in declaration.get_parameters()]
        coerced = declaration.coerce_parameters(pya.Layout(),values)
        indices = {p.name:i for i,p in enumerate(declaration.get_parameters())}
        assert coerced[indices["stack_base"]] == 11
        assert coerced[indices["pad_size"]] == coerced[indices["pad_height"]] == 16.
        assert ("resistor_length" in indices) == tool.key.startswith("nmos_")
        assert ("p_channel_width" in indices) == tool.key.startswith("cmos_")
        assert ("load_type" in indices) == tool.key.startswith("nmos_")
        if tool.key.startswith("nmos_"):
            assert coerced[indices["load_type"]] == "diode_nmos"
            assert coerced[indices["load_ratio"]] == 4.
            assert coerced[indices["load_width_ratio"]] == .5
            assert coerced[indices["load_overlay_margin"]] == 2.


def test_all_forms_wait_for_explicit_regeneration(monkeypatch):
    monkeypatch.setattr(gui,"discover_addons",lambda _:([],[]))
    calls = []
    for tool in gui.MOS_LOGIC_TOOLS:
        def render(scene,values,visible_layers=None,key=tool.key):
            calls.append((key,dict(values)))
            scene.addRect(0,0,10,10)
        monkeypatch.setattr(tool,"preview_renderer",render)
    dialog = gui.ToolkitDialog(gui.MOS_LOGIC_TOOLS)
    assert calls == []
    for index,tool in enumerate(gui.MOS_LOGIC_TOOLS):
        dialog.tool_select.setCurrentIndex(index)
        count = len(calls)
        dialog.controls["channel_width"].setValue(12.)
        dialog.layer_checks["gate"].setChecked(False)
        dialog.layer_checks["gate"].setChecked(True)
        APP.processEvents()
        assert len(calls) == count
        assert dialog._preview_dirty
        assert dialog.scroll.width() == 365
        dialog.preview_btn.click()
        assert calls[-1][0] == tool.key
        assert calls[-1][1]["channel_width"] == 12.
        assert len(calls) == count+1
        assert not dialog._preview_dirty
        assert not gui._tool_icon(tool.key).isNull()
    dialog.close()


def test_load_selection_switches_visible_parameters_without_generating(monkeypatch):
    monkeypatch.setattr(gui,"discover_addons",lambda _:([],[]))
    for tool in gui.MOS_LOGIC_TOOLS:
        monkeypatch.setattr(tool,"preview_renderer",lambda *a,**k:None)
    dialog = gui.ToolkitDialog(gui.MOS_LOGIC_TOOLS)
    for i,tool in enumerate(gui.MOS_LOGIC_TOOLS):
        if not tool.key.startswith("nmos_"):continue
        dialog.tool_select.setCurrentIndex(i)
        assert not dialog.controls["load_ratio"].isHidden()
        assert not dialog.controls["load_width_ratio"].isHidden()
        assert dialog.controls["load_width_ratio"].value() == .5
        assert dialog.controls["resistor_length"].isHidden()
        choice = dialog.controls["load_type"]
        choice.setCurrentIndex(choice.findData("resistor"))
        assert dialog.controls["load_ratio"].isHidden()
        assert dialog.controls["load_width_ratio"].isHidden()
        assert not dialog.controls["resistor_length"].isHidden()
        assert dialog._values()["load_type"] == "resistor"
        assert dialog._preview_dirty
    dialog.close()


def test_old_nand_config_opens_complementary_function(monkeypatch,tmp_path):
    monkeypatch.setattr(gui,"discover_addons",lambda _:([],[]))
    path = tmp_path/"old_nand.json"
    path.write_text(json.dumps(dict(version=2,tool_key="nmos_nand2",values=dict(channel_width=14.,spacing=2.5))),encoding="utf-8")
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *a,**k:(str(path),"JSON"))
    dialog = gui.ToolkitDialog(gui.MOS_LOGIC_TOOLS)
    dialog._import_config()
    assert dialog._current_tool().key == "nmos_and_nand"
    assert dialog.controls["channel_width"].value() == 14.
    assert dialog.controls["spacing"].value() == 2.5
    assert dialog._preview_dirty
    dialog.close()
