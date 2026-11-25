"""D: turn a target hairstyle (a keep length per strand) into a short sequence of cut operations."""

from .fit import Options, Proposal, fit_plan
from .forward import keep_lengths, selection_mask
from .sample import StrandSample, from_state
from .target import LengthTarget, load_target

__all__ = ["Options", "Proposal", "fit_plan", "keep_lengths", "selection_mask", "StrandSample", "from_state",
           "LengthTarget", "load_target"]
