"""Technology-independent static logic, lowered to explicit thin-film MOS nets.

Only INV/NAND/NOR primitives reach the layout generator.  In particular, an
output's complementary pin always has a driver, never just a renamed pad.
"""
from dataclasses import dataclass


KINDS = ("inverter", "and_nand", "or_nor", "xor_xnor", "sr_latch",
         "d_latch", "dff", "jkff", "tff")
TITLES = dict(zip(KINDS, ("Inverter", "AND / NAND", "OR / NOR", "XOR / XNOR",
                          "SR Latch", "D Latch", "D Flip-Flop", "JK Flip-Flop",
                          "T Flip-Flop")))


@dataclass(frozen=True)
class Stage:
    name: str
    operation: str
    inputs: tuple
    output: str


@dataclass(frozen=True)
class Transistor:
    name: str
    polarity: str
    drain: str
    gate: str
    source: str
    role: str = "driver"


@dataclass(frozen=True)
class Circuit:
    kind: str
    inputs: tuple
    outputs: tuple
    stages: tuple

    @property
    def ports(self):
        return self.inputs + self.outputs + ("VDD", "VSS")

    def netlist(self, family, load_type="diode_nmos"):
        if family not in ("nmos", "cmos"):
            raise ValueError("Logic family must be nmos or cmos")
        if load_type not in ("diode_nmos", "resistor"):
            raise ValueError("Load type must be diode_nmos or resistor")
        mos, loads = [], []
        for stage in self.stages:
            if family == "nmos":
                if load_type == "resistor":
                    loads.append(("R_" + stage.name, "VDD", stage.output))
                else:
                    mos.append(Transistor(stage.name + "_LOAD", "n", "VDD", "VDD", stage.output, "load"))
            for polarity in (("n",) if family == "nmos" else ("n", "p")):
                supply = "VSS" if polarity == "n" else "VDD"
                series = stage.operation == ("NAND" if polarity == "n" else "NOR")
                for i, gate in enumerate(stage.inputs):
                    prefix = stage.name + "_" + polarity.upper()
                    drain = stage.output if not series or i == 0 else prefix + "_STACK"
                    source = supply if not series or i == len(stage.inputs)-1 else prefix + "_STACK"
                    mos.append(Transistor(prefix + str(i), polarity, drain, gate, source))
        return tuple(mos), tuple(loads)


def circuit(kind):
    """Return the common gate network for either physical logic family.

    The legacy single-output NAND remains available to old Python/PCell users.
    Sequential cells have no implicit initialization or reset transistor.
    """
    gates = []

    def inv(name, a, y):
        gates.append(Stage(name, "INV", (a,), y))

    def nand(name, a, b, y):
        gates.append(Stage(name, "NAND", (a, b), y))

    def nor(name, a, b, y):
        gates.append(Stage(name, "NOR", (a, b), y))

    def xor(prefix, a, b, y):
        t, u, v = (prefix + suffix for suffix in ("_T", "_U", "_V"))
        nand(prefix + "0", a, b, t)
        nand(prefix + "1", a, t, u)
        nand(prefix + "2", b, t, v)
        nand(prefix + "3", u, v, y)

    def dff(data):
        # The existing positive-edge, ten-stage nMOS DFF topology.
        inv("ID", data, "DB")
        inv("IC", "CLK", "CLKB")
        nand("MS", data, "CLKB", "MSB")
        nand("MR", "DB", "CLKB", "MRB")
        nand("MQ", "MSB", "MB", "M")
        nand("MB", "MRB", "M", "MB")
        nand("SS", "M", "CLK", "SSB")
        nand("SR", "MB", "CLK", "SRB")
        nand("SQ", "SSB", "QB", "Q")
        nand("SB", "SRB", "Q", "QB")

    if kind == "inverter":
        inputs, outputs = ("IN",), ("OUT",)
        inv("INV", "IN", "OUT")
    elif kind == "nand2":
        inputs, outputs = ("PA", "PB"), ("OUT",)
        nand("NAND", "PA", "PB", "OUT")
    elif kind in ("and_nand", "or_nor", "xor_xnor"):
        inputs, outputs = ("A", "B"), ("Y", "YB")
        if kind == "and_nand":
            nand("NAND", "A", "B", "YB")
            inv("AND", "YB", "Y")
        elif kind == "or_nor":
            nor("NOR", "A", "B", "YB")
            inv("OR", "YB", "Y")
        else:
            xor("X", "A", "B", "Y")
            inv("XNOR", "Y", "YB")
    elif kind == "sr_latch":
        inputs, outputs = ("S", "R"), ("Q", "QB")
        nor("SQ", "R", "QB", "Q")
        nor("SB", "S", "Q", "QB")
    elif kind == "d_latch":
        inputs, outputs = ("D", "EN"), ("Q", "QB")
        inv("ID", "D", "DB")
        nand("DS", "D", "EN", "SB")
        nand("DR", "DB", "EN", "RB")
        nand("LQ", "SB", "QB", "Q")
        nand("LB", "RB", "Q", "QB")
    elif kind == "dff":
        inputs, outputs = ("D", "CLK"), ("Q", "QB")
        dff("D")
    elif kind == "jkff":
        inputs, outputs = ("J", "K", "CLK"), ("Q", "QB")
        inv("IK", "K", "KB")
        nand("JSET", "J", "QB", "JSB")
        nand("KHOLD", "KB", "Q", "KHB")
        nand("NEXT", "JSB", "KHB", "NEXT_D")
        dff("NEXT_D")
    elif kind == "tff":
        inputs, outputs = ("T", "CLK"), ("Q", "QB")
        xor("TX", "T", "Q", "NEXT_D")
        dff("NEXT_D")
    else:
        raise ValueError("Unknown logic kind: " + str(kind))
    return Circuit(kind, inputs, outputs, tuple(gates))


def port_label(kind, net):
    if net in ("VDD", "VSS"):
        return {"VDD": "VCC", "VSS": "GND"}[net]
    if kind in ("and_nand", "or_nor", "xor_xnor") and net in ("Y", "YB"):
        return dict(and_nand=("AND", "NAND"), or_nor=("OR", "NOR"),
                    xor_xnor=("XOR", "XNOR"))[kind][net == "YB"]
    return net
