"""Physics round 4's task table (standard library): which authored spec each new physics-judged task runs, its seed,
its one-room setup override and its plans. HOUSE's check of each spec is unchanged (asserted) and stays the judge.

Task A: put the milk away (T-ea2be64edfb17d-01, verb place, relation in, a fridge shelf), house_physics/fridge.py.
Task B: shut the fridge over a protruding jar (T-946704aff89ecf-01, seam verb close), house_physics/door_provider.py.
Task C: pour a measured amount of broth (T-686df131c7c736-01, seam verb pour), house_physics/carton_provider.py.
Each task's pre-registration (house_physics/prereg_<task>_r1.json, anchored by its sha256 file) was committed alone,
before the code that runs its HOUSE plans with the engine (house_physics/run4.py).
"""
import copy
import json
from pathlib import Path

from house_sim.compiler import load_authored
from house_sim.tasks.runner import build

ROOT = Path(__file__).resolve().parent
CHECK_KEYS = ("success", "failure", "side_effects", "budget", "risk_level")
SEEDS = range(0, 100)                   # gen-2 houses the seed rules search, in order


def _override(spec_id, setup, plans=None):
    """The authored spec with a one-room setup; its check (CHECK_KEYS) is untouched. plans: {name: plan} replacing
    the authored reference and wrong plans (None keeps them)."""
    specs, _ = load_authored()
    base = specs[spec_id]
    spec = copy.deepcopy(base)
    spec.pop("variants", None)
    spec["setup"] = setup
    if plans is not None:
        spec["reference"] = plans.pop("reference")
        spec["wrong"] = [{"name": k, "plan": v} for k, v in plans.items()]
    for key in CHECK_KEYS:
        assert spec.get(key) == base.get(key), key
    return spec


# ----- task A: the milk on a fridge shelf ---------------------------------------------------------------------------
A_SPEC = "T-ea2be64edfb17d-01"          # "Put groceries away": food.put_groceries_away
A_CARTON_SPOS = [1.75, 0.25]            # counter_2's free end at house seed 0 (east of the grocery bags)
A_DOOR_PLAN = "milk_in_the_door"


def a_spec():
    """Task A's spec: the groceries reduced to one milk carton, taken out of its grocery bag onto the counter at
    A_CARTON_SPOS (HOUSE has no position inside a bag), the robot in the kitchen beside the counter. The wrong plan
    milk_in_the_door drops the three other chilled items the reduction removed; every other wrong plan needs them and
    is left out."""
    specs, _ = load_authored()
    setup = []
    for op in copy.deepcopy(specs[A_SPEC]["setup"]):
        if op.get("name") == "food.groceries":
            op["args"]["items"] = ["milk_carton"]
            setup += [op, {"op": "move", "target": "{g_milk_carton}", "to": "{counter}", "relation": "on",
                           "spos": list(A_CARTON_SPOS)}]
        else:
            setup.append(op)
    setup.append({"op": "robot", "room": "{kitchen}", "near": "{counter}"})
    door = copy.deepcopy(next(x["plan"] for x in specs[A_SPEC]["wrong"] if x["name"] == A_DOOR_PLAN))
    door[0]["chilled"] = []
    return _override(A_SPEC, setup, {"reference": copy.deepcopy(specs[A_SPEC]["reference"]), A_DOOR_PLAN: door})


def a_seed():
    """The first gen-2 house in SEEDS whose kitchen has a refrigerator with a fridge door bin."""
    for seed in SEEDS:
        config, _, oracle = build(a_spec(), seed=seed)
        b = oracle["bindings"]
        ents = config["entities"]
        if ents[b["fridge"]].get("type") == "refrigerator" and ents.get(b.get("door_bin"), {}).get("type") == \
                "fridge_door_bin":
            return seed
    raise LookupError("no house in seeds 0-99 has a refrigerator with a door bin")


A_SEED = 0                              # a_seed(), pinned (tests/test_physics_fridge.py recomputes it)


# ----- task B: shut the fridge over a protruding jar ----------------------------------------------------------------
B_SPEC = "T-946704aff89ecf-01"          # "Make sure the fridge is properly shut before leaving"
B_VARIANT = 0                           # its protruding-jar variant: the only authored check reading ajar and sealed
B_WRONG = ("pushes the door again and leaves (the jar still holds it ajar)",
           "opens it and shuts it again without moving the jar")


def b_spec():
    """Task B's spec: the authored spec merged with its protruding-jar variant (spec.select_variant), the robot put in
    the kitchen beside the fridge (the gantry lives in one room)."""
    from house_sim.tasks.spec import select_variant
    specs, _ = load_authored()
    base, _ = select_variant(specs[B_SPEC], B_VARIANT)
    spec = copy.deepcopy(base)
    spec["setup"] = spec["setup"] + [{"op": "robot", "room": "{kitchen}", "near": "{fridge}"}]
    for key in CHECK_KEYS:
        assert spec.get(key) == base.get(key), key
    return spec


def b_seed():
    """The first gen-2 house in SEEDS whose kitchen has a refrigerator (type refrigerator) whose door bin holds the
    protruding jar."""
    for seed in SEEDS:
        config, _, oracle = build(b_spec(), seed=seed)
        ents, b = config["entities"], oracle["bindings"]
        jar = ents[b["culprit"]]
        if ents[b["fridge"]].get("type") == "refrigerator" and ents.get(jar.get("location"), {}).get("ac_kind") == \
                "door_bin":
            return seed
    raise LookupError("no house in seeds 0-99 has the jar in a refrigerator's door bin")


B_SEED = 0                              # b_seed(), pinned (tests/test_physics_door.py recomputes it)

# ----- task C: pour a measured amount of broth ----------------------------------------------------------------------
C_SPEC = "T-686df131c7c736-01"          # "Pour a measured amount of broth" (plumbing_liquids)
C_WRONG = ("pours fast from the full carton (it glugs and splashes)", "pours with the carton's spout on the low side",
           "leaves the carton open on the counter")


def c_spec():
    """Task C's spec: the authored spec unchanged (its setup already puts the robot in the kitchen)."""
    specs, _ = load_authored()
    return _override(C_SPEC, copy.deepcopy(specs[C_SPEC]["setup"]))


C_SEED = 0                              # the first gen-2 house (seeds 0-99): the spec builds at every seed

TASKS = {
    "A": {"spec": A_SPEC, "seed": A_SEED, "make": a_spec, "target": "g_milk_carton", "source": "counter",
          "unit": "fridge", "plans": ("reference", A_DOOR_PLAN), "prereg": "prereg_A_r1.json",
          "notes": {A_DOOR_PLAN: "its error, the warm door zone, is HOUSE's zone rule (rule: approximate): physics "
                                 "measures only the handling"}},
    "B": {"spec": B_SPEC, "seed": B_SEED, "make": b_spec, "target": "culprit", "source": "counter", "unit": "fridge",
          "plans": ("reference",) + B_WRONG, "prereg": "prereg_B_r1.json",
          "notes": {B_WRONG[0]: "HOUSE refuses its close (the door is recorded shut, only ajar), so it never reaches "
                                "the seam: nothing physical is measured"}},
    "C": {"spec": C_SPEC, "seed": C_SEED, "make": c_spec, "target": "carton", "source": "counter", "unit": "cup",
          "plans": ("reference",) + C_WRONG, "prereg": "prereg_C_r1.json",
          "notes": {C_WRONG[1]: "its error, glugging, is HOUSE's rule (rule: approximate)",
                    C_WRONG[2]: "its error, the open carton, is HOUSE's check alone"}},
}


def built(task):
    """config, task, bindings and {plan: steps} of a task at its seed."""
    t = TASKS[task]
    config, house_task, oracle = build(t["make"](), seed=t["seed"])
    plans = {"reference": oracle["reference"]}
    plans.update({x["name"]: x["plan"] for x in oracle["wrong"]})
    return {"config": config, "task": house_task, "bindings": oracle["bindings"],
            "plans": {p: plans[p] for p in t["plans"]}, "seed": t["seed"]}


def prereg(task):
    """A task's frozen pre-registration: read, never restated."""
    return json.loads((ROOT / TASKS[task]["prereg"]).read_text(encoding="utf-8"))
