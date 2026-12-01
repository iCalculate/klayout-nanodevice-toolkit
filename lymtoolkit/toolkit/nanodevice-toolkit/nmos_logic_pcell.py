"""Editable NanoDevice nMOS logic PCells, sharing parameters with the GUI."""
import os
import sys

import pya

for relative in ("../../..", ".."):
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), relative))
    if os.path.isfile(os.path.join(root, "config.py")) and root not in sys.path:
        sys.path.insert(0, root)

from components.nmos_logic import NMOSLogic
from nmos_logic_tools import logic_parameters


class NMOSLogicPCell(pya.PCellDeclarationHelper):
    def __init__(self, kind):
        super().__init__()
        self.logic_kind = kind
        self.specs = logic_parameters(kind)
        for spec in self.specs:
            type_id = {"string": self.TypeString, "int": self.TypeInt,
                       "bool": self.TypeBoolean, "choice": self.TypeInt}.get(spec.kind, self.TypeDouble)
            if isinstance(spec.default, bool):
                type_id = self.TypeBoolean
            elif isinstance(spec.default, str):
                type_id = self.TypeString
            options = dict(default=spec.default)
            if spec.choices:
                options["choices"] = [[label, value] for label, value in spec.choices]
            self.param(spec.key, type_id, spec.label, **options)

    def _device(self):
        params = {spec.key: getattr(self, spec.key) for spec in self.specs if spec.key != "cell_name"}
        return NMOSLogic(kind=self.logic_kind, **params)

    def coerce_parameters_impl(self):
        device = self._device()
        if self.logic_kind == "dff" and device.uniform_pad_frame:
            self.pad_size = self.pad_height
            self.side_pad_height = 0.

    def display_text_impl(self):
        return "{} (W={:g}, L={:g})".format(self.cell_name, self.channel_width, self.channel_length)

    def produce_impl(self):
        self._device().create_cell(self.layout, target_cell=self.cell)


class NMOSInverterPCell(NMOSLogicPCell):
    def __init__(self):
        super().__init__("inverter")


class NMOSDFlipFlopPCell(NMOSLogicPCell):
    def __init__(self):
        super().__init__("dff")


class NMOSNAND2PCell(NMOSLogicPCell):
    def __init__(self):
        super().__init__("nand2")


_standalone_library = None


def ensure_logic_pcells():
    """Add logic to the existing library; support repository GUI development too."""
    global _standalone_library
    library = pya.Library.library_by_name("NanoDeviceToolkitLib")
    if library is None:
        library = pya.Library()
        library.description = "NanoDevice Toolkit Library"
        library.register("NanoDeviceToolkitLib")
        _standalone_library = library
    for name, declaration in (("NMOSInverterPCell", NMOSInverterPCell),
                              ("NMOSNAND2PCell", NMOSNAND2PCell),
                              ("NMOSDFlipFlopPCell", NMOSDFlipFlopPCell)):
        if library.layout().pcell_declaration(name) is None:
            library.layout().register_pcell(name, declaration())
    return library
