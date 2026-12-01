"""LabPDK nMOS logic with selectable active or film loads (dimensions in um).

Drivers use weak diode-connected nMOS loads by default. The original ungated
N-type meander remains an explicit choice, including the compact legacy DFF. Contact metal forms the leads and pads. Gate/contact coupling uses
the same bottom-dielectric openings as the WriteReadArray module.
"""
import math

import pya


DEFAULT_LAYERS = dict(channel=13, resistor=13, contact=15, gate=11,
                      metal1=15, metal2=11, via12=12, dielectric=12,
                      pads=41, labels=6, structure_region=6)


def logic_gates(kind):
    """Return (name, inputs, output) gates; a one-input gate is an inverter."""
    if kind == "inverter":
        return [("INV", ("IN",), "OUT")]
    if kind == "nand2":
        return [("NAND", ("PA", "PB"), "OUT")]
    if kind != "dff":
        raise ValueError("kind must be inverter, nand2 or dff")
    return [
        ("ID", ("D",), "DB"), ("IC", ("CLK",), "CLKB"),
        ("MS", ("D", "CLKB"), "MSB"),
        ("MR", ("DB", "CLKB"), "MRB"),
        ("MQ", ("MSB", "MB"), "M"),
        ("MB", ("MRB", "M"), "MB"),
        ("SS", ("M", "CLK"), "SSB"),
        ("SR", ("MB", "CLK"), "SRB"),
        ("SQ", ("SSB", "QB"), "Q"),
        ("SB", ("SRB", "Q"), "QB"),
    ]


def transistor_netlist(kind, load_type="diode_nmos"):
    """Return explicit MOS (name, drain, gate, source) and resistor endpoints."""
    if load_type not in ("diode_nmos", "resistor"):
        raise ValueError("Load type must be diode_nmos or resistor")
    mos, resistors = [], []
    for name, inputs, output in logic_gates(kind):
        if load_type == "resistor":resistors.append(("R_" + name, "VDD", output))
        else:mos.append((name+"_LOAD","VDD","VDD",output))
        for i, gate in enumerate(inputs):
            drain = output if i == 0 else name + "_STACK"
            source = "VSS" if i == len(inputs) - 1 else name + "_STACK"
            mos.append((name + "_M" + str(i), drain, gate, source))
    return mos, resistors


class NMOSLogic:
    def __init__(self, kind="inverter", x=0., y=0., channel_length=4.,
                 channel_width=10., contact_size=8., gate_overhang=12.,
                 resistor_length=80., resistor_width=2., wire_width=2.,
                 via_size=1., enclosure=.5, spacing=3., pad_size=20.,
                 stage_gap=12., routing_pitch=0., pad_gap=3., label_size=3.,
                 resistor_folds=2, resistor_gap=2., pad_height=12.,
                 contact_overhang=.5, contact_offset_y=0.,
                 stack_base=11,
                 core_columns=5, core_width=0., core_height=0., core_margin=15.,
                 side_pad_height=0., pad_label_size=0., show_core_outline=False,
                 power_tap_count=0, show_layer_legend=True, export_annotations=False,
                 uniform_pad_frame=True, show_unit_map=True, wire_gap=None, core_margin_x=0.,
                 show_pads=None, show_pad_markers=False, show_labels=True, rotation=0,
                 load_type="diode_nmos", load_ratio=4., load_width_ratio=.5, load_overlay_margin=2.,
                 **layer_values):
        self.kind = kind
        self.stage_gap_auto=float(stage_gap)==0.
        # `spacing` remains the serialized PCell/config key. Code callers may
        # also use the user-facing name without duplicating independent gaps.
        if wire_gap is not None:
            spacing=wire_gap
        if load_type not in ("diode_nmos", "resistor"):
            raise ValueError("Load type must be diode_nmos or resistor")
        self.load_type = load_type
        self.load_ratio = float(load_ratio)
        if not math.isfinite(self.load_ratio) or self.load_ratio < 1.:
            raise ValueError("Drive/load ratio must be finite and at least 1")
        self.load_width_ratio = float(load_width_ratio)
        if not math.isfinite(self.load_width_ratio) or self.load_width_ratio <= 0.:
            raise ValueError("Load width ratio must be finite and positive")
        self.load_overlay_margin = float(load_overlay_margin)
        if not math.isfinite(self.load_overlay_margin) or self.load_overlay_margin < 0.:
            raise ValueError("Load opening overlay margin must be finite and nonnegative")
        self.mos, self.resistors = transistor_netlist(kind, load_type)
        self.layers = dict(DEFAULT_LAYERS)
        self.stack_base = int(stack_base)
        if self.stack_base != 11:
            raise ValueError("This module uses the LabPDK 11-19 layer group; Stack Base must be 11")
        for role in ("channel", "resistor", "contact", "gate", "metal1", "metal2", "via12", "dielectric"):
            self.layers[role] += self.stack_base-11
        self.show_pads = True if show_pads is None else bool(show_pads)
        self.uniform_pad_frame = bool(uniform_pad_frame)
        self.show_unit_map = bool(show_unit_map)
        self.show_pad_markers = bool(show_pad_markers)
        self.core_columns = int(core_columns)
        if self.core_columns != core_columns or not 1 <= self.core_columns <= 10:
            raise ValueError("Core columns must be an integer between 1 and 10")
        self.show_core_outline = bool(show_core_outline)
        self.show_layer_legend = bool(show_layer_legend)
        self.export_annotations = bool(export_annotations)
        self.power_tap_count = int(power_tap_count)
        if self.power_tap_count != power_tap_count or not 0 <= self.power_tap_count <= 20:
            raise ValueError("Power tap count must be an integer from 0 (one per column) to 20")
        self.resistor_folds = int(resistor_folds)
        if self.resistor_folds != resistor_folds or not 1 <= self.resistor_folds <= 32:
            raise ValueError("Resistor folds must be an integer between 1 and 32")
        self.show_labels = bool(show_labels)
        self.rotation = int(rotation)
        if self.rotation not in (0, 90, 180, 270):
            raise ValueError("Rotation must be 0, 90, 180 or 270 degrees")
        for key, value in layer_values.items():
            if not key.endswith("_layer") or key[:-6] not in self.layers:
                raise TypeError("Unknown parameter: " + key)
            self.layers[key[:-6]] = int(value)
        for key, value in locals().copy().items():
            if key in ("x", "y", "channel_length", "channel_width", "contact_size",
                       "gate_overhang", "resistor_length", "resistor_width",
                       "wire_width", "via_size", "enclosure", "spacing", "pad_size",
                       "stage_gap", "routing_pitch", "pad_gap", "label_size",
                       "resistor_gap", "pad_height", "contact_overhang", "contact_offset_y",
                       "core_width", "core_height", "core_margin", "core_margin_x", "side_pad_height", "pad_label_size"):
                value = float(value)
                if not math.isfinite(value):
                    raise ValueError(key + " must be finite")
                if key not in ("x", "y", "contact_offset_y", "routing_pitch", "contact_overhang",
                               "core_width", "core_height", "core_margin_x", "stage_gap", "side_pad_height", "pad_label_size") and value <= 0:
                    raise ValueError(key + " must be positive")
                if key == "routing_pitch" and value < 0:
                    raise ValueError("Routing pitch must be nonnegative; zero selects automatic")
                setattr(self, key, value)
        if self.stage_gap<0:raise ValueError('Stage gap must be nonnegative; 0 follows Wire Gap')
        if self.stage_gap==0:self.stage_gap=self.spacing
        if self.kind == "dff" and self.uniform_pad_frame:
            self.pad_size = self.pad_height
            self.side_pad_height = 0.
        if min(self.core_width, self.core_height, self.core_margin_x, self.side_pad_height, self.pad_label_size) < 0:
            raise ValueError("Core sizes and side pad height must be nonnegative; 0 selects automatic")
        if self.contact_overhang < 0 or abs(self.contact_offset_y) >= self.channel_width+self.contact_overhang-self.enclosure:
            raise ValueError("Contact overhang must be nonnegative and contact must overlap the channel")
        landing = self.via_size + 2 * self.enclosure
        if self.load_type == "diode_nmos":
            if self.channel_width*self.load_width_ratio < max(self.wire_width,landing)-1e-9:
                raise ValueError("Load width ratio gives a channel too narrow for wires/openings; increase Load Width / Driver Width")
            if self.channel_length*self.load_width_ratio*self.load_ratio < self.wire_width-1e-9:
                raise ValueError("Load ratio and width fraction give too short a gate for the wire; increase either ratio")
        if min(self.contact_size, self.wire_width,
               self.pad_size, self.channel_width) < landing:
            raise ValueError("Contacts, wires, resistor, channel and pads must enclose vias")
        if self.contact_size < self.wire_width or self.channel_width < self.wire_width:
            raise ValueError("Contact size and channel width must be at least wire width")
        if self.load_type == "resistor" and (self.resistor_width < landing or
                self.resistor_width > self.channel_width or self.resistor_width > self.contact_size):
            raise ValueError("Resistor width must fit its end contacts")
        legs = 2*self.resistor_folds
        self.resistor_leg_height = (self.resistor_length-(legs-1)*(self.resistor_width+self.resistor_gap))/legs
        if self.load_type == "resistor" and self.resistor_leg_height < self.resistor_width+self.resistor_gap:
            raise ValueError("Increase resistor length or reduce folds/gap for the meander")
        if self.channel_length + self.contact_size < self.wire_width + self.spacing:
            raise ValueError("Gate landings require more separation")
        if self.routing_pitch and self.routing_pitch < self.wire_width + self.spacing:
            raise ValueError("Routing pitch must be at least wire width plus spacing")
        if self.pad_height < landing or self.pad_gap < self.spacing:
            raise ValueError("Pad height must enclose contacts; pad gap must meet spacing")
        expected = {key: value+(self.stack_base-11 if key not in ("pads", "labels", "structure_region") else 0)
                    for key, value in DEFAULT_LAYERS.items()}
        if self.layers != expected:
            raise ValueError("Use the LabPDK 11-19 group instead of remapping process layers")
        if any(v < 0 or v > 65535 for v in self.layers.values()):
            raise ValueError("Layer numbers must be between 0 and 65535")

    @property
    def wire_gap(self):
        return self.spacing

    @property
    def ports(self):
        if self.kind == "inverter":
            return ("IN", "OUT", "VDD", "VSS")
        if self.kind == "nand2":
            return ("PA", "PB", "OUT", "VDD", "VSS")
        return ("D", "CLK", "Q", "QB", "VDD", "VSS")

    def create_cell(self, layout, name="NMOSLogic", target_cell=None):
        if self.kind != "dff" or self.load_type != "resistor":
            # Preserve the original Python/PCell parameter contract while the
            # standalone gates adopt the same four-sided frame as the DFF.
            import inspect
            from components.mos_logic import MOSLogic
            params = {key: getattr(self, key) for key in inspect.signature(NMOSLogic.__init__).parameters
                      if key not in ("self", "kind", "layer_values") and hasattr(self, key)}
            params["stage_gap"] = 0. if self.stage_gap_auto else self.stage_gap
            device = MOSLogic(family="nmos", kind=self.kind, **params)
            cell = device.create_cell(layout, name, target_cell)
            self.__dict__.update(device.__dict__)
            return cell
        from components.nmos_sketch_layout import create_sketch_layout
        gap, margin, margin_x = self.stage_gap, self.core_margin, self.core_margin_x
        working_cell = target_cell if target_cell is not None else layout.create_cell(name)
        self._compact_input_column=True
        try:
            # Start by finding room for the return tracks vertically. A
            # second compact profile changes lane/pad alignment when a
            # fractional wire gap leaves an otherwise unroutable escape.
            profiles=2 if self.stage_gap_auto and self.kind == 'dff' else 1
            attempts=6 if profiles==2 else 4
            margin_attempt=horizontal_margin_attempt=0
            for retry in range(attempts*profiles):
                profile,attempt=divmod(retry,attempts)
                if attempt==0:
                    margin_attempt=horizontal_margin_attempt=0
                    self._compact_input_column=True
                self._last_route_attempt=retry==attempts*profiles-1
                self.stage_gap = gap+attempt*(self.wire_width+self.spacing)
                self.core_margin = margin+margin_attempt*(self.wire_width+self.spacing)
                if margin_x:self.core_margin_x=margin_x+horizontal_margin_attempt*(self.wire_width+self.spacing)
                try:
                    return create_sketch_layout(self, layout, name, working_cell)
                except ValueError as exc:
                    working_cell.clear()
                    automatic = self.kind == "dff" and not self.core_width and not self.core_height
                    if not automatic or "No local route" not in str(exc) or retry == attempts*profiles-1:
                        raise
                    if 'stacked tracks' not in str(exc):
                        # Try an extra vertical routing lane before widening
                        # the compact five-column frame. Electrode keepouts
                        # may require a lower return track, not extra width.
                        if profile==0 or attempt>=2:margin_attempt+=1
                        if not self.stage_gap_auto or attempt>=2:horizontal_margin_attempt+=1
                        if attempt>=(2 if self.stage_gap_auto else 1):self._compact_input_column=False
        finally:
            self.stage_gap, self.core_margin, self.core_margin_x = gap, margin, margin_x
            self.__dict__.pop('_compact_input_column',None)
            self.__dict__.pop('_last_route_attempt',None)
