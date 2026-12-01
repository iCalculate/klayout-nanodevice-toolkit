"""Size an enhancement nMOS load against the weakest pull-down path."""
import math


def load_dimensions(stage, driver_width, driver_length, ratio, width_ratio, dbu=None):
    """Keep drivers fixed; set load width by its independent fraction.

    The ratio is beta_D,eff / beta_L for equal material mobility and oxide.
    A NAND's series devices reduce the first-order effective W/L by their
    count. A NOR is sized for its weakest state, with only one branch on.
    This is geometric sizing, not a substitute for an analog process model.
    """
    series = len(stage.inputs) if stage.operation == "NAND" else 1
    effective = driver_width / driver_length / series
    width = driver_width * width_ratio
    length = width * ratio / effective
    if dbu is not None:
        width = math.ceil(width / dbu - 1e-9) * dbu
        length = math.ceil(width * ratio / effective / dbu - 1e-9) * dbu
    return dict(width=width, length=length, series_count=series,
                requested_width_ratio=width_ratio,actual_width_ratio=width/driver_width,
                requested_ratio=ratio, effective_ratio=effective / (width / length),
                single_driver_ratio=(driver_width / driver_length) / (width / length))
