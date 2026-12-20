# =============================================================================
# SYNWAVE - python/synwave_analyzer/levels.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Root mean square and peak level."""
from __future__ import annotations

import math
from collections.abc import Sequence


def levels(samples: Sequence[float]) -> tuple[float, float] | None:
    """(rms, peak) of a block; None for an empty block, never zero."""
    if not samples:
        return None
    return math.sqrt(sum(s * s for s in samples) / len(samples)), max(abs(s) for s in samples)
