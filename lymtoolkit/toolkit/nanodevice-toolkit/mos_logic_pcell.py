"""Shared PCell declarations for independent nMOS and CMOS functions."""
import pya

from components.mos_logic import MOSLogic
from mos_logic_tools import LOGIC_FUNCTIONS, mos_parameters, pcell_name


class MOSLogicPCell(pya.PCellDeclarationHelper):
    def __init__(self,family,kind):
        super().__init__()
        self.family,self.logic_kind = family,kind
        self.specs = mos_parameters(family,kind)
        for spec in self.specs:
            type_id = {"string":self.TypeString,"int":self.TypeInt,"bool":self.TypeBoolean,
                       "choice":self.TypeInt}.get(spec.kind,self.TypeDouble)
            if isinstance(spec.default,bool):
                type_id = self.TypeBoolean
            elif isinstance(spec.default,str):
                type_id = self.TypeString
            options = dict(default=spec.default)
            if spec.choices:
                options["choices"] = [[label,value] for label,value in spec.choices]
            self.param(spec.key,type_id,spec.label,**options)

    def _device(self):
        params = {s.key:getattr(self,s.key) for s in self.specs if s.key != "cell_name"}
        return MOSLogic(family=self.family,kind=self.logic_kind,**params)

    def coerce_parameters_impl(self):
        device = self._device()
        if device.uniform_pad_frame:
            self.pad_size = self.pad_height
            self.side_pad_height = 0.

    def display_text_impl(self):
        return "{} (W={:g}, L={:g})".format(self.cell_name,self.channel_width,self.channel_length)

    def produce_impl(self):
        self._device().create_cell(self.layout,target_cell=self.cell)


_standalone_library = None
_declaration_types = {}


def register_mos_logic_pcells(library):
    for family,kind in LOGIC_FUNCTIONS:
        name = pcell_name(family,kind)
        # The inverter retains its public name while gaining the common frame
        # parameters. The DFF also uses the common orientation-aware generator.
        declaration = library.layout().pcell_declaration(name)
        if declaration is None or (name in ("NMOSInverterPCell","NMOSDFlipFlopPCell") and not isinstance(declaration,MOSLogicPCell)):
            # KLayout stores parameter-index descriptors on type(self).
            # Families with different parameter lists require separate types.
            declaration_type = _declaration_types.setdefault(name,type(name,(MOSLogicPCell,),{}))
            library.layout().register_pcell(name,declaration_type(family,kind))


def ensure_mos_logic_pcells():
    global _standalone_library
    from nmos_logic_pcell import ensure_logic_pcells
    library = ensure_logic_pcells()
    register_mos_logic_pcells(library)
    _standalone_library = library
    return library
