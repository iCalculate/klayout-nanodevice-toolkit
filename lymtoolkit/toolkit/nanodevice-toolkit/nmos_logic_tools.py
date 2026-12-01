"""GUI entries for nMOS logic with active or film loads."""
import os

import pya

from addon_api import ParameterSpec, ToolSpec
from components.nmos_logic import DEFAULT_LAYERS, NMOSLogic


def _draw_unit_map(scene,device,shape_to_paths,draw_path,dbu):
    """Explain the five schematic columns outside the fabrication geometry."""
    from PyQt5.QtGui import QColor,QPen,QBrush
    bounds = scene.itemsBoundingRect()
    size = max(3.,device.label_size)
    top = bounds.bottom()+2.2*size
    groups = [("1 INPUT","ID / IC"),("2 MASTER IN","MS / MR"),("3 MASTER HOLD","MQ / MB"),
              ("4 SLAVE IN","SS / SR"),("5 OUTPUT HOLD","SQ / SB")]
    column_origins = sorted({x for x,y in device.stage_centers})
    color = QColor("#ecece4")
    for index,(title,units) in enumerate(groups):
        if device.rotation == 0:
            center = column_origins[index]+device.contact_size+device.channel_length+device.x
        else:
            center = bounds.left()+(index+.5)*bounds.width()/5
        for row,text in enumerate((title,units)):
            region = pya.TextGenerator.default_generator().text(text,dbu,size)
            width = region.bbox().width()*dbu
            for polygon in region.each():
                for path in shape_to_paths(polygon,dbu):
                    path.translate(center-width/2,top+row*1.5*size)
                    draw_path(scene,path,QPen(color,0),QBrush(color))
    scene._nmos_unit_map = tuple(units for title,units in groups)


def _draw_layer_legend(scene, device, shape_to_paths, draw_path, palette, dbu):
    """Vector legend in the preview only; no labels are added to process masks."""
    from PyQt5.QtCore import QRectF
    from PyQt5.QtGui import QColor,QPen,QBrush,QPainterPath
    bounds = scene.itemsBoundingRect()
    size = max(3.5,device.label_size*1.25)
    line_height = 1.8*size
    top = bounds.bottom()+3*size
    left = bounds.left()
    columns = 2 if bounds.width() >= 160. else 1
    column_width = max(bounds.width()/columns,95.)
    layers = device.layers
    entries = [
        ("channel", f"{layers['channel']}/0  N-type channel"),
        ("resistor", f"{layers['resistor']}/0  Ungated resistor (same N-type film)"),
        ("contact", f"{layers['contact']}/0  Contacts, routing, power, pads"),
        ("gate", f"{layers['gate']}/0  Gates / gate routing"),
        ("via12", f"{layers['via12']}/0  Dielectric contact openings"),
        ("structure_region", "6/0  Core boundary (annotation only)" if device.export_annotations else "Core boundary - preview only / no mask"),
        ("labels", "6/0  Text labels (annotation only)" if device.export_annotations else "Text labels - preview only / no mask"),
    ]
    if getattr(device,"load_type","resistor") == "diode_nmos":
        entries = [(role,text) for role,text in entries if role != "resistor"]
        entries[0] = ("channel", f"13/0  N-type drivers + G=D load transistors (ratio {device.load_ratio:g})")
    if device.show_pad_markers:
        entries.append(("pads", "41/0  Optional pad marker"))
    if not device.show_core_outline:
        entries = [(role,text) for role,text in entries if role != "structure_region"]
    def vector_text(text,x,y):
        region = pya.TextGenerator.default_generator().text(text,dbu,size)
        color = QColor("#ecece4")
        for polygon in region.each():
            for path in shape_to_paths(polygon,dbu):
                path.translate(x,y)
                draw_path(scene,path,QPen(color,0),QBrush(color))
    for index,(role,text) in enumerate(entries):
        col,row = index % columns,index // columns
        x,y = left+col*column_width,top+row*line_height
        swatch = QPainterPath()
        swatch.addRect(QRectF(x,y,size,size))
        color = QColor(palette[role])
        draw_path(scene,swatch,QPen(color,0),QBrush(color))
        vector_text(text,x+1.7*size,y+.85*size)
    foot_y = top+((len(entries)+columns-1)//columns)*line_height+size
    vector_text("Same layer ID = same physical mask. Legend is preview only.",left,foot_y)
    scene._nmos_layer_legend = tuple(text for role,text in entries)


def logic_parameters(kind):
    params = [ParameterSpec("cell_name", "Cell Name", "Cell", "Placement",
                            {"inverter": "NMOS_INV", "nand2": "NMOS_NAND2", "dff": "NMOS_DFF"}[kind], kind="string")]
    defaults = dict(x=0., y=0., channel_length=4., channel_width=10.,
                    contact_size=6., gate_overhang=5., resistor_length=80.,
                    resistor_width=2., wire_width=2., via_size=1., enclosure=.5,
                    spacing=2., pad_size=16., stage_gap=0. if kind == "dff" else 4., routing_pitch=0.,
                    pad_gap=4., pad_height=16. if kind == "dff" else 10., resistor_gap=2., label_size=3.,
                    contact_overhang=.5, contact_offset_y=0.,
                    core_width=0., core_height=0., core_margin=8., core_margin_x=4. if kind == 'dff' else 0., side_pad_height=0., pad_label_size=0.)
    for key, value in defaults.items():
        group = ("Placement" if key in ("x", "y") else
                 "Core Region / Pad Frame" if key in ("core_width", "core_height", "core_margin", "core_margin_x", "side_pad_height", "pad_label_size") else
                 "Transistor / Contacts" if key in ("channel_length", "channel_width", "contact_size", "gate_overhang", "contact_overhang", "contact_offset_y") else
                 "Load Resistor" if key.startswith("resistor_") else
                 "Structure / Routing")
        label = "Minimum Stage Gap" if key == "stage_gap" else key.replace("_", " ").title()
        if key == 'spacing':label='Wire Gap'
        if key == 'core_margin_x':label='Horizontal Core Margin'
        if kind == "dff" and key == "pad_height":
            label = "Common Pad Thickness"
        if kind == "dff" and key == "pad_gap":
            label = "Uniform Pad Gap"
        tooltip = ("0 = automatic" if key in ("routing_pitch", "core_width", "core_height", "side_pad_height", "pad_label_size") else
                   "Minimum requested spacing; an automatic core expands only if routing requires it." if key in ("stage_gap", "core_margin") else "")
        if kind == "dff" and key == "stage_gap":
            tooltip = '0 follows Wire Gap (default). A positive value requests additional clearance around subunits; actual routing still reserves only the tracks it needs.'
        if key == 'spacing':
            tooltip='Minimum edge-to-edge gap for contact and gate routing. Controls routing tracks, access clearance and minimum cell pitch; native channel and resistor gaps use their own dimensions.'
        if key == 'core_margin_x':
            tooltip='Minimum horizontal routing margin. 0 uses Vertical Routing Margin in both directions; the compact DFF preset uses 4 um horizontally and 8 um of vertical working space.'
        if kind=='dff' and key=='core_margin':
            label='Vertical Routing Margin'
            tooltip='Working room for routing. With automatic core height and a uniform pad frame, unused top/bottom space is trimmed after routing; Uniform Pad Gap sets the final frame clearance.'
        params.append(ParameterSpec(key, label, key, group,
                                    value, minimum=-100000. if key in ("x", "y", "contact_offset_y") else
                                    0. if key in ("routing_pitch", "stage_gap", "contact_overhang", "core_width", "core_height", "core_margin_x", "side_pad_height", "pad_label_size") else .01,
                                    maximum=100000., suffix=" um",
                                    tooltip=tooltip))
        if kind == "dff" and key in ("pad_size","side_pad_height"):
            params[-1].visible_if = {"uniform_pad_frame": False}
    if kind == "dff":
        params.append(ParameterSpec("uniform_pad_frame", "Uniform Pad Frame", "UP", "Core Region / Pad Frame", True,
                                    kind="choice",choices=[("On: linked thickness and equal gaps",True),("Off: independent pad sizes",False)]))
        params.append(ParameterSpec("show_unit_map", "Show Schematic Unit Map", "Map", "Core Region / Pad Frame", True,
                                    kind="choice",choices=[("On",True),("Off",False)]))
    params.extend([
        ParameterSpec("power_tap_count", "Power Taps per Supply", "Nt", "Structure / Routing", 0,
                      kind="int", minimum=0, maximum=20, tooltip="0 = one VCC and one GND feed per device column; 1 = single feed."),
        ParameterSpec("show_layer_legend", "Show Color / Layer Legend", "Legend", "Core Region / Pad Frame", True,
                      kind="choice", choices=[("On", True), ("Off", False)]),
        ParameterSpec("export_annotations", "Export Guides / Labels on Note 6/0", "Notes", "Process Layers", False,
                      kind="choice", choices=[("Off: process masks only", False), ("On: add annotation layer", True)]),
        ParameterSpec("core_columns", "Core Columns", "Nc", "Core Region / Pad Frame", 5,
                      kind="int", minimum=1, maximum=10),
        ParameterSpec("show_core_outline", "Show Core Boundary", "Core", "Core Region / Pad Frame", False,
                      kind="choice", choices=[("On", True), ("Off", False)]),
        ParameterSpec("resistor_folds", "Resistor Folds", "Rf", "Load Resistor", 2,
                      kind="int", minimum=1, maximum=32),
        ParameterSpec("rotation", "Rotation", "Rot", "Placement", 0, kind="choice",
                      choices=[("0°", 0), ("90°", 90), ("180°", 180), ("270°", 270)]),
        ParameterSpec("show_pads", "Probe Pads", "Pads", "Structure / Routing", True, kind="choice", choices=[("Off: module pins", False), ("On: probe pads", True)]),
        ParameterSpec("show_pad_markers", "Duplicate Pad Marker 41/0", "PM", "Process Layers", False,
                      kind="choice", choices=[("Off: base metal only", False), ("On", True)]),
        ParameterSpec("show_labels", "Labels", "Txt", "Structure / Routing", True, kind="choice", choices=[("On", True), ("Off", False)]),
    ])
    params.append(ParameterSpec("stack_base", "LabPDK 11-19 Layer Group", "Stack", "Process Layers", 11,
                                kind="choice", choices=[("Gate11 / Diel12 / N13 / Contact15", 11)],read_only=True))
    # Append new keys to preserve parameter positions in saved legacy PCells.
    params.extend([
        ParameterSpec("load_type","Load Type","Load","nMOS Load","diode_nmos",kind="choice",
                      choices=[("Enhancement nMOS: G=D=VCC (default)","diode_nmos"),
                               ("Ungated channel meander resistor","resistor")]),
        ParameterSpec("load_ratio","Effective Drive / Load Ratio","Bd/Bl","nMOS Load",4.,
                      minimum=1.,maximum=1000.,visible_if={"load_type":"diode_nmos"},
                      tooltip="beta_D,eff / beta_L, assuming the same N material. Drivers keep their W/L. Load width is fixed by its separate width fraction; only load length is derived from this ratio. NAND stacks are compensated; NOR assumes one branch on. Default 4."),
        ParameterSpec("load_width_ratio","Load Width / Driver Width","Wl/Wd","nMOS Load",.5,
                      minimum=.001,maximum=10.,visible_if={"load_type":"diode_nmos"},
                      tooltip="Independent load-width fraction. Default 0.5 gives Wload = Wdriver / 2. Lload is derived to meet the effective drive/load ratio. Values too narrow for wires/openings are rejected rather than silently changing this fraction."),
        ParameterSpec("load_overlay_margin","Load Opening Overlay Margin","Overlay","nMOS Load",2.,
                      minimum=0.,maximum=100.,suffix=" um",visible_if={"load_type":"diode_nmos"},
                      tooltip="G extends directly into D. The opening stays clear of semiconductor and enclosed by both D contact and gate for this overlay error, plus the normal enclosure. Default 2 um."),
    ])
    for spec in params:
        if spec.key.startswith("resistor_"):
            spec.visible_if = {"load_type":"resistor"}
    return params


def make_logic_tools(shape_to_paths, draw_path):
    from nmos_logic_pcell import ensure_logic_pcells
    ensure_logic_pcells()
    tools = []
    for kind, title in (("inverter", "nMOS Inverter"), ("nand2", "nMOS NAND - 2 FET"), ("dff", "nMOS D Flip-Flop")):
        def validate(values, kind=kind):
            params = dict(values)
            params.pop("cell_name", None)
            try:
                device = NMOSLogic(kind=kind, **params)
                if kind == "dff":
                    validation_layout = pya.Layout()
                    device.create_cell(validation_layout)
            except (ValueError, TypeError) as exc:
                return {"errors": [str(exc)]}
            return {}

        tool = ToolSpec(key="nmos_"+kind, title=title, library_name="NanoDeviceToolkitLib",
                        pcell_name={"inverter": "NMOSInverterPCell", "nand2": "NMOSNAND2PCell", "dff": "NMOSDFlipFlopPCell"}[kind],
                        preview_renderer=None, params=logic_parameters(kind),
                        preview_layers=[(key, {"metal1": "Contact routing (15/0)", "metal2": "Gate routing (11/0)",
                                               "gate": "Native gates (11/0)", "via12": "Dielectric openings (12/0)"}.get(
                                                   key, key.replace("_", " ").title())) for key in DEFAULT_LAYERS],
                        layer_ids={key: [value] for key, value in DEFAULT_LAYERS.items()},
                        validator=validate,
                        preview_policy="manual",
                        documentation_path=os.path.join(os.path.dirname(__file__), "manuals", "nmos_logic.html"))
        def render(scene, values, visible_layers=None, tool=tool, kind=kind):
            from PyQt5.QtGui import QColor, QPen, QBrush
            params = dict(values)
            params.pop("cell_name", None)
            device = NMOSLogic(kind=kind, **params)
            layout = pya.Layout()
            layout.dbu = .001
            device.create_cell(layout)
            tool.layer_ids = {key: [value] for key, value in device.layers.items()}
            # Semantic preview follows the sketch. Channel and ungated load
            # share the same LabPDK material mask in the exported layout.
            palette = dict(channel="#159ce5", resistor="#29c76f", contact="#f3bc42",
                           gate="#b397f6", metal1="#f3bc42", metal2="#b397f6",
                           via12="#e89bff", pads="#f3bc42", labels="#e8e8d8", structure_region="#29d36b")
            if kind == "dff":
                palette["resistor"] = "#32b7ce"
                palette["gate"] = palette["metal2"] = "#b397f6"
            transform = pya.ICplxTrans(1., device.rotation, False,
                                      round(device.x/layout.dbu), round(device.y/layout.dbu))
            for key in ("structure_region", "channel", "gate", "contact", "metal2", "metal1", "resistor", "pads", "via12", "labels"):
                if key in ("metal1","metal2","pads"):
                    continue
                group = ("contact","metal1","pads") if key == "contact" else ("gate","metal2") if key == "gate" else (key,)
                if not any((visible_layers or {}).get(role,True) for role in group):
                    continue
                color = QColor(palette[key])
                fill = QColor(color)
                fill.setAlpha(200 if key == "contact" else 175 if key == "channel" else 235)
                preview_region = pya.Region()
                for role in group:
                    if (visible_layers or {}).get(role,True):
                        preview_region += device.preview_regions[role]
                preview_region = preview_region.merged()
                for polygon in preview_region.each():
                    for path in shape_to_paths(polygon.transformed(transform), layout.dbu):
                        draw_path(scene, path, QPen(color, 0), QBrush(fill))
            if kind == "dff" and device.core_columns == 5 and device.show_unit_map:
                _draw_unit_map(scene,device,shape_to_paths,draw_path,layout.dbu)
            if device.show_layer_legend:
                _draw_layer_legend(scene,device,shape_to_paths,draw_path,palette,layout.dbu)
        tool.preview_renderer = render
        tools.append(tool)
    return tools
