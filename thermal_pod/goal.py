"""Goal -> flight parameters: "I want 3 cm pixels over a roof" instead of "fly at 8 m and 1.5 m/s".

The pixel size is set by height above the surface alone (the thermal sensor is 256 px wide and the lens is
fixed), so a target in cm/pixel gives the height directly. The speed is the fastest that still satisfies the
things that matter for this job (colour overlap if wanted, a per-preset cap). Everything that cannot be known
from a map (roof height, obstacles) comes in as an input or comes out as a note, never as a guess.

Pure Python like survey.py, so it ports to the tablet with the same tests.
"""
import math
from dataclasses import dataclass, replace

from . import survey

MAX_HEIGHT_M = 120.0              # CASA standard operating limit above ground
MIN_SPEED_MPS = 0.5               # below this a mission is mostly hovering and takes forever
COLOUR_FORWARD_TARGET = 0.6       # colour frames should overlap by at least this much for stitching
THERMAL_PIXELS_ACROSS = 256


@dataclass
class Goal:
    cm_per_pixel: float = 8.0         # wanted thermal pixel size on the surface
    colour: bool = False              # slow down until the colour camera overlaps too
    surface_m: float = 0.0            # top of the surface above the take-off point (roof height); 0 for open ground
    clearance_m: float = 10.0         # never plan lower than this above the surface
    max_speed_mps: float = 4.0
    sidelap: float = 0.6


# Speed caps and clearances are rules of thumb, not measured: nothing has been flown with the real P2 Pro yet.
PRESETS = {
    "screening": Goal(cm_per_pixel=8.0, colour=False, clearance_m=10.0, max_speed_mps=4.0, sidelap=0.6),
    "roof": Goal(cm_per_pixel=2.5, colour=True, clearance_m=3.0, max_speed_mps=1.5, sidelap=0.6),
}


def height_for(cm_per_pixel, fov_deg=survey.Params.thermal_across_fov_deg):
    """Height above the surface that gives this pixel size."""
    across_m = cm_per_pixel / 100.0 * THERMAL_PIXELS_ACROSS
    return across_m / (2.0 * math.tan(math.radians(fov_deg) / 2.0))


def params_for(goal, base=None):
    """-> (survey.Params, notes). `base` supplies everything the goal does not set (bearing, battery minutes...)."""
    p = base or survey.Params()
    notes = []

    height = height_for(goal.cm_per_pixel, p.thermal_across_fov_deg)
    if height < goal.clearance_m:
        notes.append(f"{goal.cm_per_pixel:g} cm/pixel needs {height:.1f} m but the clearance is {goal.clearance_m:g} m: "
                     f"flying at {goal.clearance_m:g} m instead")
        height = goal.clearance_m
    if height > MAX_HEIGHT_M:
        notes.append(f"{goal.cm_per_pixel:g} cm/pixel needs {height:.0f} m, over the {MAX_HEIGHT_M:g} m limit: "
                     f"flying at {MAX_HEIGHT_M:g} m instead")
        height = MAX_HEIGHT_M

    speed = goal.max_speed_mps
    if goal.colour:
        along_c = survey.footprint(height, p.colour_along_fov_deg)
        colour_speed = (1.0 - COLOUR_FORWARD_TARGET) * along_c / p.colour_interval_s
        if colour_speed < speed:
            if colour_speed < MIN_SPEED_MPS:
                notes.append(f"colour overlap of {COLOUR_FORWARD_TARGET:.0%} would need {colour_speed:.2f} m/s; using "
                             f"{MIN_SPEED_MPS:g} m/s, so colour frames will overlap less (thermal is unaffected)")
                speed = MIN_SPEED_MPS
            else:
                notes.append(f"speed limited to {colour_speed:.2f} m/s so the colour camera "
                             f"({p.colour_interval_s:g} s interval) overlaps {COLOUR_FORWARD_TARGET:.0%}")
                speed = colour_speed

    if goal.surface_m == 0.0 and goal.clearance_m < 5.0:
        notes.append("low flight over open ground or an unknown roof height: check the site for wires and trees "
                     "first (the aircraft's sensors do not reliably see them)")
    if goal.surface_m:
        notes.append(f"altitudes include the surface height: {goal.surface_m:g} m + {height:.1f} m = "
                     f"{goal.surface_m + height:.1f} m above the take-off point")

    out = replace(p, alt_m=goal.surface_m + height, surface_m=goal.surface_m, speed_mps=round(speed, 2),
                  sidelap=goal.sidelap)
    return out, notes
