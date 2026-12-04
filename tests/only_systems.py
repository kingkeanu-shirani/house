"""Run the engine with only some of its systems: the twin of a multi-day test in the slow set (docs/CONVENTIONS.md "The
slow set") waits with only its domain's own model running, at that model's period. plugins.SYSTEMS is process-wide and
the engine iterates the same list object, so it is cut in place and always put back in place, even when the body raises
(tests/test_outdoor_plants.py OnlySystemsTests). outdoor_plants' weather keeps "is cleaning.drying registered" once per
process; it is answered from the whole list before the cut, so a cut never leaves its own answer to later tests."""
import contextlib
import fnmatch
import sys

from house_sim.kernel import plugins


@contextlib.contextmanager
def only_systems(*patterns):
    """Inside the block only the systems whose name matches one of the fnmatch patterns run ("outdoor_plants.compost",
    "outdoor_plants.*")."""
    saved = list(plugins.SYSTEMS)
    weather = sys.modules.get("house_sim.systems.outdoor_plants.weather")
    if weather is not None:
        weather.generic_drying_present()
    plugins.SYSTEMS[:] = [s for s in saved if any(fnmatch.fnmatchcase(s[1], p) for p in patterns)]
    try:
        yield
    finally:
        plugins.SYSTEMS[:] = saved
