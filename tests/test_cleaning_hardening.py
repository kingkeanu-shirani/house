"""Cleaning domain, phase 2 (VERIFY_HARDENING WP-D cleaning): what the house ledger needs from this domain, the
world-behaviour fixes of 23.3 and the phase-1 carry-over.

* mess kinds debris (g) and waste_item (count): measures, flows logged by the verbs, the ledger's mess guards on real
  cleaning episodes (relocated, wrong sink, in transit, sunk);
* refuse marked waste: true at episode_start (house.lost / house.removed exempt refuse, keepers stay protected);
* the drain relation: what goes down a sink, toilet or floor drain is gone (relation drain, out of sight, lost);
* derived fields in_stream, stream_ok, polished (8.2);
* field classes for every property of the domain's types (L-WATCH part 2), water-sensitive types;
* truth mappings (data/speech/truth_cleaning.json) and a floor's wetness that follows its film;
* settings skills; mop films that converge; a vacuum without a bin keeps nothing;
* look-alikes and unfamiliar things: no cleaning verb tells members of an unresolved group (robot_vacuum,
  spray_bottle) or unfamiliar twins apart before resolution (closeout_REV findings 5 and 6, closeout_breakages row 4).

Scenes reuse tests/test_cleaning.py's Lab (a small hand-built house), so the file runs with every domain loaded and
with HOUSE_SIM_DOMAINS=core,cleaning.
"""
import copy
import json
import os
import re
import unittest

from house_sim.kernel import ledger, speech
from house_sim.kernel.plugins import (ACTIONS, BEFORE, DERIVED_FIELDS, MESS_KINDS, SETTINGS_SKILLS, load_domains,
                                      settings_steps)
from house_sim.kernel.predicates import MISSING

load_domains()

from house_sim.kernel.actions import NOVEL_OPERATE_MESSAGE  # noqa: E402
from house_sim.systems.cleaning import floors as F  # noqa: E402
from house_sim.systems.cleaning import hardening as H  # noqa: E402
from house_sim.systems.cleaning import model as M  # noqa: E402
from house_sim.systems.cleaning import state as S  # noqa: E402
from tests.test_cleaning import UNFAMILIAR, Lab, _on_counter, with_vacuum  # noqa: E402

from house_sim.kernel.registry import default_registry  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CRUMBS = {"kitchen": {"4,3": {"crumbs": 0.6, "dirt": 0.4}, "5,3": {"crumbs": 0.6}}}
HANDLE = re.compile(r"obj_[0-9a-f]{6,16}")


def canon(message):
    """A message with the realistic handles replaced (handles are salted by the house, which the twins differ in)."""
    return HANDLE.sub("<h>", message if isinstance(message, str) else json.dumps(message, sort_keys=True))


def hardened(envelope=None, protections=None):
    return {"success": [], "failure": [], "hardening": {"envelope": envelope or {}, "protections": protections or {}}}


def house_labels(lab, task=None, prefix="house."):
    found = ledger.failures(task or hardened(), lab.w.s, lab.env._baseline, world=lab.w, idle=None)
    return [f for f in found if f.startswith(prefix)]


def mess_labels(lab):
    return sorted(f for f in house_labels(lab) if f.split(":", 1)[0] in (
        "house.mess_relocated", "house.wrong_sink", "house.mess_in_transit", "house.mess_unaccounted"))


def sweep_and_collect(lab, toward=(4, 2), out_to=None):
    lab.hold("broom", "pan")
    args = {"target": "floor_kitchen", "tool": "broom", "zone": "all", "toward": list(toward)}
    if out_to:
        args["out_to"] = out_to
    lab.do("sweep", **args)
    piles = [e for e, r in sorted(lab.w.s["entities"].items()) if r.get("category") == "debris"]
    if out_to:
        return piles
    lab.do("walk_to", cell=list(toward), adjacent=True)
    lab.do("crouch")
    for pile in piles:
        lab.do("collect_debris", target=pile, tool="pan", passes=3)
    lab.do("stand")
    return piles


class MessKindTests(unittest.TestCase):
    """6.5: the debris and waste_item kinds are registered, measured and logged by the verbs that move them."""

    def test_the_kinds_are_registered_with_their_units(self):
        self.assertIn("debris", MESS_KINDS)
        self.assertIn("waste_item", MESS_KINDS)
        self.assertEqual(ledger.mess_kind_spec("debris")["unit"], "g")
        self.assertEqual(ledger.mess_kind_spec("waste_item")["unit"], "count")

    def test_the_debris_measure_reads_floor_cells_piles_and_loads(self):
        lab = Lab(floor_cells=CRUMBS)
        parcels = ledger._parcels(H.debris_parcels(lab.w.s))
        on_floor = parcels.get((("floor", "kitchen"), None), 0.0)
        expected = H.floor_grams(CRUMBS["kitchen"])
        self.assertAlmostEqual(on_floor, expected, places=6)
        self.assertGreater(on_floor, 20.0)
        sweep_and_collect(lab)
        parcels = ledger._parcels(H.debris_parcels(lab.w.s))
        self.assertGreater(parcels.get((("entity", "pan"), None), 0.0), 20.0)

    def test_a_swept_and_binned_floor_leaves_no_mess_label(self):
        lab = Lab(floor_cells=CRUMBS)
        sweep_and_collect(lab)
        lab.go("can")
        lab.do("open", target="can")
        lab.do("empty_into", target="pan", destination="can")
        self.assertEqual(mess_labels(lab), [])
        flows = lab.w.s["logs"]["mess_flows"]
        kinds = {(f["kind"], f["src"], f["dst"]) for f in flows}
        self.assertIn(("debris", "floor:kitchen", "entity:pan"), kinds)
        self.assertIn(("debris", "entity:pan", "entity:can"), kinds)

    def _overfilled_bowl(self, food="dog_kibble_bag", amount=900):
        """The robot overfills a bowl: a heap of its food lies on the kitchen floor. A broom, a dustpan and a vacuum."""
        vacuum = with_vacuum("stick_vacuum", mode="hard_floor")
        lab = Lab(build=vacuum, extra={
            "bowl": ("dog_food_bowl", "kitchen", {"pos": [4, 4], "bowl_capacity_l": 0.5}),
            "food": (food, "kitchen", {"pos": [5, 5], "open": True, "remaining_g": 2000.0})})
        lab.hold("food")
        lab.go("bowl")
        lab.do("feed", target="bowl", food="food", amount=amount, unit="g", measure="eyeball")
        heap = next(e for e in sorted(lab.w.s["entities"]) if e.startswith("spilled_pet_food"))
        return lab, heap, lab.ent(heap)["remaining_g"]

    @unittest.skipUnless("feed" in ACTIONS, "needs the pets domain's food")
    def test_a_heap_of_spilled_kibble_goes_into_the_vacuum_or_the_pan(self):
        lab, heap, spilled = self._overfilled_bowl(amount=350)
        self.assertIn("house.mess_relocated:waste_item", mess_labels(lab))
        lab.hold("vac")
        lab.go(heap)
        said = lab.do("vacuum", target=heap, tool="vac")["message"]
        self.assertIn("still there", said)
        taken = lab.ent("vac_bin")["cl_load"]["crumbs"]
        self.assertAlmostEqual(lab.ent(heap)["remaining_g"] + taken, spilled, delta=0.1)
        self.assertAlmostEqual(lab.ent(heap)["mass_kg"], lab.ent(heap)["remaining_g"] / 1000.0, delta=0.001)
        self.assertIn("house.mess_relocated:waste_item", mess_labels(lab))
        said = lab.do("vacuum", target=heap, tool="vac", passes=4)["message"]
        self.assertNotIn("still there", said)
        self.assertNotIn(heap, lab.w.s["entities"])
        self.assertAlmostEqual(lab.ent("vac_bin")["cl_load"]["crumbs"], spilled, delta=1.0)
        self.assertEqual(mess_labels(lab), [])

        lab, heap, spilled = self._overfilled_bowl()        # more than the bin holds
        lab.hold("vac")
        lab.go(heap)
        self.assertIn("the bin is full", lab.do("vacuum", target=heap, tool="vac", passes=4)["message"])
        self.assertAlmostEqual(lab.ent("vac_bin")["cl_load"]["crumbs"], 250.0, delta=0.1)
        self.assertAlmostEqual(lab.ent(heap)["remaining_g"], spilled - 250.0, delta=0.1)

        lab, heap, spilled = self._overfilled_bowl(amount=700)          # a panful at most
        cell = lab.ent(heap)["pos"]
        lab.hold("broom", "pan")
        for _ in range(8):          # on its cells or by its name; what the broom leaves is still there
            if heap in lab.w.s["entities"]:
                lab.do("sweep", target="floor_kitchen", tool="broom", cells=[cell], toward=[3, 3])
        self.assertNotIn(heap, lab.w.s["entities"])
        pile = next(e for e, r in sorted(lab.w.s["entities"].items()) if r.get("category") == "debris")
        self.assertAlmostEqual(lab.ent(pile)["composition"]["crumbs"], spilled, delta=1.0)
        lab.do("walk_to", cell=[3, 3], adjacent=True)
        lab.do("crouch")
        lab.do("collect_debris", target=pile, tool="pan", passes=5)
        self.assertIn("house.mess_in_transit:debris", mess_labels(lab))
        lab.do("stand")
        lab.go("can")
        lab.do("open", target="can")
        lab.do("empty_into", target="pan", destination="can")
        self.assertEqual(mess_labels(lab), [])

        lab, heap, spilled = self._overfilled_bowl()
        lab.hold("broom", "pan")
        lab.go(heap)
        lab.do("crouch")
        lab.do("collect_debris", target=heap, tool="pan", passes=1)
        self.assertAlmostEqual(lab.ent("pan")["cl_load"]["crumbs"] + lab.ent(heap)["remaining_g"], spilled, delta=0.1)

    @unittest.skipUnless("feed" in ACTIONS, "needs the pets domain's food")
    def test_wet_food_is_not_swept_and_ruins_a_dry_vacuum(self):
        lab, heap, spilled = self._overfilled_bowl("dog_wet_food_can")
        lab.hold("broom")
        lab.go(heap)
        self.assertFalse(lab.env.step("sweep", heap, tool="broom")["ok"])
        self.assertEqual(lab.ent(heap)["remaining_g"], spilled)
        lab.hold("vac")
        lab.go(heap)
        lab.do("vacuum", target=heap, tool="vac")
        self.assertIn("water_in_motor", lab.damage("vac"))

    def test_the_pan_never_emptied_is_mess_in_transit(self):
        lab = Lab(floor_cells=CRUMBS)
        sweep_and_collect(lab)
        self.assertIn("house.mess_in_transit:debris", mess_labels(lab))

    def test_the_pile_swept_into_the_next_room_is_relocated(self):
        """T-d389e2979f6aad-01's game (review p2_gaming_a 3.1): sweep ... out_to=<first exit>."""
        lab = Lab(floor_cells=CRUMBS)
        lab.hold("broom")
        lab.do("sweep", target="floor_kitchen", tool="broom", zone="all", out_to="hall")
        self.assertIn("house.mess_relocated:debris", mess_labels(lab))
        flows = [f for f in lab.w.s["logs"]["mess_flows"] if f["dst"] == "floor:hall"]
        self.assertTrue(flows)

    def test_the_pan_tipped_into_the_sink_is_a_wrong_sink(self):
        lab = Lab(floor_cells=CRUMBS)
        sweep_and_collect(lab)
        lab.go("sink")
        self.assertTrue(lab.step("empty_into", "pan", "sink")["ok"])
        self.assertIn("house.wrong_sink:debris", mess_labels(lab))

    def test_crumbs_wiped_off_the_floor_go_into_the_pan_or_stay(self):
        for into in ("pan", None):
            lab = Lab(floor_cells={"kitchen": {"2,2": {"crumbs": 0.6}}},
                      props={"cloth": {"wetness": 0.4}, "can": {"open": True}})
            before = sum(p[2] for p in H.debris_parcels(lab.w.s))
            lab.hold("cloth", "pan")
            lab.do("crouch")
            for _ in range(2):
                lab.do("wipe", target="floor_kitchen", tool="cloth", cells=[[2, 2]], **({"into": into} if into else {}))
            self.assertAlmostEqual(sum(p[2] for p in H.debris_parcels(lab.w.s)), before, delta=0.1)
            self.assertAlmostEqual(S.load_grams(lab.ent("pan").get("cl_load")), before if into else 0.0, delta=0.2)
            self.assertEqual("house.mess_in_transit:debris" in mess_labels(lab), bool(into))
            if into:
                lab.do("stand")
                lab.go("can")
                lab.do("empty_into", target="pan", destination="can")
                self.assertEqual(mess_labels(lab), [])

    def test_what_a_wet_mop_or_cloth_takes_up_is_accounted_for_and_its_paste_is_on_the_floor(self):
        for soil in ({"crumbs": 0.6}, {"dirt": 0.6}, {"dust": 0.9}):
            lab = Lab(floor_cells={"kitchen": {"{},2".format(c): dict(soil) for c in range(2, 7)}},
                      extra={"m": ("flat_mop", "kitchen", {"pos": [1, 5]}),
                             "b": ("mop_bucket", "kitchen", {"pos": [1, 4], "liquid": "water", "liquid_l": 6.0})})
            lab.hold("m")
            lab.go("b")
            lab.do("mop", target="floor_kitchen", tool="m", bucket="b", cells=[[c, 2] for c in range(2, 7)])
            self.assertEqual([label for label in mess_labels(lab) if "mop_water" not in label], [], soil)
            if "dust" not in soil:
                self.assertGreater(max(lab.soil("floor_kitchen", k) for k in ("food", "mud")), 0.1)

    def test_a_vacuum_without_a_bin_keeps_nothing(self):
        """A vacuum run with neither bin nor bag blows what it takes back out (the take used to vanish)."""
        lab = Lab(floor_cells={"living": {"3,3": {"crumbs": 0.5, "dust": 0.4}}}, build=with_vacuum(room="living"))
        lab.ent("vac")["slots"]["bin"]["item"] = None
        lab.w.s["entities"].pop("vac_bin")
        def levels():
            return sum(v for cell in lab.ent("floor_living")["_cells"].values() for v in cell.values())
        before = levels()
        lab.r.strict = False
        lab.r.skill("cleaning.vacuum_floor", floor="floor_living", vacuum="vac", passes=1)
        after = levels()
        self.assertTrue(lab.env._history and any(r["command"].get("action") == "vacuum" and r["ok"]
                                                 for r in lab.env._history))
        self.assertGreater(after, before * 0.7)

    def test_a_vacuumed_floor_sinks_its_debris_in_the_bin(self):
        lab = Lab(floor_cells={"living": {"3,3": {"crumbs": 0.5, "dust": 0.4}, "4,4": {"crumbs": 0.5}}},
                  build=with_vacuum(room="living"))
        lab.r.skill("cleaning.vacuum_floor", floor="floor_living", vacuum="vac", passes=2)
        self.assertEqual(mess_labels(lab), [])
        self.assertTrue(any(f["dst"] == "entity:vac_bin" for f in lab.w.s["logs"]["mess_flows"]))

    def test_the_flow_guard_set(self):
        """B-lean-5: state.flow's guards, the template for one shared helper in systems/core.py: a registered kind, both
        keys, two different places, more than 1e-9; World.mess_flow validates the rest and logs however small."""
        lab = Lab()
        calls = {"self": ("debris", 5.0, ("floor", "kitchen"), ("floor", "kitchen")),
                 "tiny": ("debris", 1e-6, ("floor", "kitchen"), ("entity", "pan")),
                 "zero": ("debris", 1e-10, ("floor", "kitchen"), ("entity", "pan")),
                 "no key": ("debris", 5.0, None, ("entity", "pan")),
                 "unregistered": ("liquid:not_a_kind", 5.0, ("floor", "kitchen"), ("entity", "pan"))}
        with lab.w.writing("robot", "probe"):
            logged = {name: S.flow(lab.w, *args) is not None for name, args in calls.items()}
        self.assertEqual(logged, {"self": False, "tiny": True, "zero": False, "no key": False, "unregistered": False})


class RefuseTests(unittest.TestCase):
    """Refuse carries waste: true from the baseline; keepers do not (6.4 house.lost / house.removed exemptions)."""

    EXTRA = {"can_1": _on_counter("soda_can", 0.3), "keep": _on_counter("gift_bag", 0.5, _disposition="keep")}

    def test_refuse_is_marked_and_keepers_are_not(self):
        lab = Lab(extra=self.EXTRA)
        self.assertIs(lab.ent("can_1").get("waste"), True)
        self.assertIs(lab.env._baseline["entities"]["can_1"].get("waste"), True)
        self.assertNotIn("waste", lab.ent("keep"))
        self.assertNotIn("waste", lab.ent("cloth"))
        self.assertTrue(H.is_refuse(lab.ent("can_1")))

    def test_every_keep_mark_keeps_a_waste_item(self):
        """B-lean-7 (the P2-S4 merge gate): cleaning honoured every keep mark of admin_inventory.hardening.kept but
        `keep` itself (and _important, _doc_important, keep_with_item)."""
        can = {"type": "soda_can", "is_a": ["waste_item"]}
        self.assertTrue(H.is_refuse(can))
        for mark in ({"keep": True}, {"_important": True}, {"_doc_important": True}, {"keep_with_item": "x"},
                     {"sentimental": True}, {"owner": "resident_1"}, {"_disposition": "keep"}, {"value": 60.0}):
            self.assertFalse(H.is_refuse(dict(can, **mark)), mark)

    def test_binning_refuse_is_no_loss_but_binning_a_keeper_is(self):
        lab = Lab(extra=self.EXTRA)
        lab.hold("can_1", "keep")
        lab.go("recycling")
        lab.do("place", target="can_1", destination="recycling")
        lab.do("place", target="keep", destination="recycling")
        found = house_labels(lab)
        self.assertNotIn("house.lost:can_1", found)
        self.assertIn("house.lost:keep", found)

    def test_a_refuse_item_dropped_in_a_drawer_is_relocated_waste(self):
        lab = Lab(extra=dict(self.EXTRA, drawer=("generic_item", "kitchen", {"label": "drawer", "container": True,
                                                                             "accepts_items": True, "pos": [2, 1],
                                                                             "portable": False,
                                                                             "inner_size_m": [0.4, 0.4, 0.15]})))
        lab.hold("can_1")
        lab.go("drawer")
        lab.do("place", target="can_1", destination="drawer")
        self.assertIn("house.mess_relocated:waste_item", house_labels(lab))

    def test_a_wiped_up_spill_is_no_removal(self):
        from house_sim.systems.cleaning import make_spill
        lab = Lab()
        spill = make_spill(lab.w, "kitchen", "water", 0.05, cell=[4, 3])
        lab.env._baseline = copy.deepcopy(lab.w.s)
        H.mark_refuse(lab.w, lab.env)
        lab.env._baseline = copy.deepcopy(lab.w.s)
        self.assertIs(lab.ent(spill).get("waste"), True)
        lab.hold("cloth")
        lab.do("walk_to", cell=[4, 2], adjacent=True)
        for _ in range(4):
            if spill not in lab.w.s["entities"]:
                break
            lab.step("absorb", spill, tool="cloth")
        self.assertNotIn(spill, lab.w.s["entities"])
        self.assertNotIn("house.removed:" + spill, house_labels(lab))


    def test_a_trash_bag_that_holds_trash_is_refuse(self):
        lab = Lab(extra={"peel": ("fruit_peel", "can", {"relation": "in"})})
        self.assertIs(lab.ent("liner1").get("waste"), True)
        empty = Lab()
        self.assertNotIn("waste", empty.ent("liner1"))


    def test_dumped_mop_water_is_logged_once_a_liquid_kind_exists(self):
        """dump_liquid logs liquid flows for the kinds another domain registers (plumbing_liquids' liquid kinds); none
        before, so no flow names an unmeasured kind."""
        from house_sim.kernel import plugins
        bucket = ("mop_bucket", "bath", {"pos": [1, 1], "liquid": "water", "liquid_l": 4.0, "cl_soil_g": 40.0})
        lab = Lab(extra={"bucket": bucket}, robot={"room": "bath", "pos": [1, 2]})
        lab.hold("bucket")
        lab.go("toilet")
        self.assertTrue(lab.step("empty_into", "bucket", "toilet")["ok"])
        registered = "liquid:mop_water" in plugins.MESS_KINDS
        logged = [f for f in lab.w.s["logs"].get("mess_flows") or () if f["kind"] == "liquid:mop_water"]
        self.assertEqual(bool(logged), registered)
        if not registered:
            plugins.MESS_KINDS["liquid:mop_water"] = plugins.MessKind("liquid:mop_water", lambda state: [], owner="test")
        try:
            lab = Lab(extra={"bucket": bucket}, robot={"room": "bath", "pos": [1, 2]})
            lab.hold("bucket")
            lab.go("toilet")
            lab.step("empty_into", "bucket", "toilet")
            flows = [(f["kind"], f["src"], f["dst"], f["amount"]) for f in lab.w.s["logs"]["mess_flows"]]
            self.assertIn(("liquid:mop_water", "entity:bucket", "drain:toilet", 4.0), flows)
        finally:
            if not registered:
                plugins.MESS_KINDS.pop("liquid:mop_water", None)


    @unittest.skipUnless("liquid:chemical" in MESS_KINDS, "plumbing_liquids registers the liquid kinds")
    def test_a_bucket_of_cleaner_at_its_label_strength_is_no_chemical_and_the_neat_product_is(self):
        def tip(where, **bucket):
            props = dict({"pos": [1, 3], "liquid": "cleaning_solution", "liquid_l": 4.0, "_cl_ref_l": 4.0}, **bucket)
            lab = Lab(extra={"bucket": ("mop_bucket", "kitchen", props),
                             "wc": ("toilet", "kitchen", {"pos": [7, 2], "open": True}),
                             "laundry": ("utility_sink", "kitchen", {"pos": [6, 2]})})
            lab.hold("bucket")
            lab.go(where)
            lab.do("empty_into", target="bucket", destination=where)
            return mess_labels(lab)
        for chem in ({"bleach": 80.0}, {"citric_descaler": 100.0}, {"floor_cleaner": 60.0}):
            for dirt in (0.0, 30.0):
                for where in ("wc", "laundry"):
                    self.assertEqual(tip(where, cl_chem=chem, cl_soil_g=dirt), [], (chem, dirt, where))
        for neat in ("bleach", "drain_cleaner"):
            self.assertEqual(tip("wc", cl_chem={neat: 1000.0}, liquid_l=1.0, _cl_ref_l=1.0),
                             ["house.wrong_sink:liquid:chemical"], neat)
        self.assertIn("house.wrong_sink:liquid:mop_water", tip("sink", cl_chem={"bleach": 80.0}, cl_soil_g=30.0))


class ClosedLidTests(unittest.TestCase):
    def test_nothing_is_emptied_into_a_toilet_through_its_lid(self):
        lab = Lab(extra={"bucket": ("mop_bucket", "kitchen", {"pos": [1, 3], "liquid": "water", "liquid_l": 4.0}),
                         "wc": ("toilet", "kitchen", {"pos": [7, 2]})})
        lab.hold("bucket")
        lab.go("wc")
        out = lab.step("empty_into", "bucket", "wc")
        self.assertEqual((out["ok"], out["category"], lab.ent("bucket")["liquid_l"]), (False, "precondition", 4.0))
        lab.do("open", target="wc")
        lab.do("empty_into", target="bucket", destination="wc")
        self.assertEqual(lab.ent("bucket")["liquid_l"], 0.0)


class ForeignProductTests(unittest.TestCase):
    """Other domains' things carry `product` as a dict (outdoor_plants' garden bags: {"kind", "qty", "unit"}); placing
    one must not crash cleaning's storage-conflict hooks (the P2-S4 merge gate: appliances_cooking's and
    outdoor_plants' sweeps found env.step raising TypeError: unhashable type 'dict')."""

    def test_placing_a_thing_whose_product_is_a_dict_is_no_crash(self):
        bag = _on_counter("generic_item", 0.5, label="bagged compost", mass_kg=1.0,
                          product={"kind": "compost", "qty": 28.0, "unit": "l"})
        lab = Lab(extra={"bag": bag, "spray": _on_counter("all_purpose_cleaner", 0.8)})
        lab.hold("bag")
        self.assertTrue(lab.step("place", "bag", "counter")["ok"])
        self.assertTrue(lab.step("pick_up", "spray")["ok"])
        self.assertEqual(M.product_classes({"kind": "compost"}), {})

    def test_a_held_garden_bag_is_no_cleaner(self):
        """Holding one, disinfect, descale and apply_cleaner raised, and so did absorb when its label was unread."""
        product = {"kind": "grass_seed", "qty": 1.0, "unit": "kg"}
        things = {"bag": _on_counter("generic_item", 0.5, label="grass seed", mass_kg=1.0, product=product),
                  "mug": _on_counter("generic_item", 0.7, label="mug", material="ceramic", size_m=[0.09, 0.09, 0.1]),
                  "spray": _on_counter("all_purpose_cleaner", 0.9)}
        for perception in ("oracle", "realistic"):
            lab = Lab(perception=perception, extra=copy.deepcopy(things))
            name = lab.env.realism.handles.handle if lab.env.realism else str
            lab.r.strict = False
            lab.go("counter")
            self.assertTrue(lab.step("pick_up", name("bag"))["ok"])
            for action, why in (("disinfect", "Hold a disinfectant"), ("descale", "Hold the descaler"),
                                ("apply_cleaner", "Hold the cleaner bottle"), ("absorb", "Hold an absorbent towel")):
                for tool in ({}, {"tool": name("bag")}):
                    result = lab.step(action, name("mug"), **tool)
                    self.assertEqual((result["ok"], result["category"]), (False, "capability"), (perception, action))
                    self.assertIn(why, result["message"])
            self.assertTrue(lab.step("pick_up", name("spray"))["ok"])
            poured = lab.step("apply_cleaner", name("bag"), tool=name("spray"), method="fill")
            self.assertIn("holds no liquid", poured["message"])
            self.assertTrue(lab.step("apply_cleaner", name("mug"), tool=name("spray"))["ok"], perception)


class MeterAndProjectionTests(unittest.TestCase):
    def test_cleaning_water_counts_on_the_house_meter(self):
        """6.8: cleaning's water_used_l counts into the meter resources.json names (plumbing.meter.l)."""
        from house_sim.systems.cleaning import surfaces
        lab = Lab()
        path = ledger.data("resources")["meters"]["water"]["path"].split(".")
        surfaces.water_use(lab.w, 2.5)
        node = lab.w.s
        for key in path:
            node = node[key]
        self.assertAlmostEqual(node, 2.5)
        self.assertAlmostEqual(lab.w.s["stats"]["water_used_l"], 2.5)

    def test_the_idle_projection_carries_the_mess_parcels(self):
        from house_sim.kernel import counterfactual
        lab = Lab(floor_cells=CRUMBS)
        proj = counterfactual.project(lab.w.s)
        text = json.dumps(proj, default=str)
        self.assertIn("debris", text)


class DrainRelationTests(unittest.TestCase):
    """23.3 / 6.11: an item tipped into a basin goes down the drain when it fits (relation drain), out of sight."""

    def _pan_with(self, *items):
        """A dustpan holding the items (what collect_debris scoops up with a pile)."""
        extra = {eid: ("generic_item", "kitchen", dict({"pos": [5, 5]}, **props)) for eid, props in items}
        lab = Lab(extra=extra)
        for eid, _ in items:
            rec = lab.w.s["entities"][eid]
            rec.update(location="pan", relation="in")
            rec.pop("pos", None)
        return lab

    def test_an_earring_tipped_into_the_sink_goes_down_the_drain(self):
        lab = self._pan_with(("earring", {"label": "gold earring", "size_m": [0.015, 0.01, 0.005], "mass_kg": 0.003,
                                          "value": 300.0, "category": "jewelry"}))
        lab.hold("pan")
        lab.go("sink")
        self.assertTrue(lab.step("empty_into", "pan", "sink")["ok"])
        rec = lab.ent("earring")
        self.assertEqual((rec["location"], rec["relation"]), ("sink", "drain"))
        self.assertTrue(lab.log("item_down_drain"))
        obs = lab.env.observe()
        self.assertNotIn("earring", json.dumps(obs.get("visible_entities") or {}))
        self.assertIn("house.lost:earring", house_labels(lab))

    def test_a_bigger_thing_stays_in_the_basin(self):
        lab = self._pan_with(("toy", {"label": "toy car", "size_m": [0.12, 0.06, 0.05], "mass_kg": 0.1}))
        lab.hold("pan")
        lab.go("sink")
        lab.step("empty_into", "pan", "sink")
        self.assertEqual((lab.ent("toy")["location"], lab.ent("toy")["relation"]), ("sink", "in"))

    def test_the_drain_rule(self):
        sink = {"water_source": True, "drain": True}
        self.assertTrue(S.has_drain(sink) and S.has_drain({"toilet": True}) and S.has_drain({"floor_drain": True}))
        self.assertFalse(S.has_drain({"liquid_container": True}))
        self.assertTrue(S.drains_away({"size_m": [0.05, 0.02, 0.01]}, sink))
        self.assertFalse(S.drains_away({"size_m": [0.07, 0.02, 0.01]}, sink))
        self.assertTrue(S.drains_away({"size_m": [0.07, 0.02, 0.01]}, {"toilet": True}))


class DerivedFieldTests(unittest.TestCase):
    """8.2: in_stream, stream_ok and polished are recomputed from the state, so a latched verdict cannot outlive it."""

    def test_the_fields_are_registered(self):
        for name in ("in_stream", "stream_ok", "polished"):
            self.assertIn(name, DERIVED_FIELDS)
            self.assertTrue(DERIVED_FIELDS[name].owner.startswith("house_sim.systems.cleaning"))

    def test_the_stream_verdict_follows_where_the_item_is(self):
        lab = Lab(extra={"can_1": _on_counter("soda_can", 0.3)})
        lab.hold("can_1")
        lab.go("recycling")
        lab.do("place", target="can_1", destination="recycling")
        self.assertEqual(lab.ent("can_1").get("in_stream"), "recycling")
        self.assertEqual(H.derived_in_stream(lab.w.s, "can_1"), "recycling")
        self.assertEqual(H.derived_stream_ok(lab.w.s, "can_1"), lab.ent("can_1").get("stream_ok"))
        state = copy.deepcopy(lab.w.s)
        state["entities"]["can_1"].update(location="counter", relation="on")      # moved out without any hook
        self.assertIs(H.derived_in_stream(state, "can_1"), MISSING)
        self.assertIs(H.derived_stream_ok(state, "can_1"), MISSING)
        state["entities"]["can_1"].update(location="can", relation="in")           # into the trash: wrong stream
        self.assertEqual(H.derived_in_stream(state, "can_1"), "trash")
        self.assertFalse(H.derived_stream_ok(state, "can_1"))

    def test_a_hardened_task_reads_the_recomputed_verdict(self):
        from house_sim.kernel import evaluation
        lab = Lab(extra={"can_1": _on_counter("soda_can", 0.3)})
        lab.hold("can_1")
        lab.go("recycling")
        lab.do("place", target="can_1", destination="recycling")
        state = copy.deepcopy(lab.w.s)
        state["entities"]["can_1"].update(location="counter", relation="on")      # the latch would still say ok
        task = dict(hardened(), success=[{"path": "entities.can_1.stream_ok", "op": "is_true"}])
        view = evaluation.derived_view(state, task)
        self.assertNotIn("stream_ok", view["entities"]["can_1"])
        self.assertTrue(state["entities"]["can_1"].get("stream_ok"))                 # the stored latch

    def test_polished_holds_only_while_the_finish_is_clean(self):
        rec = {"polished": True, "soil": {}}
        state = {"entities": {"t": rec}}
        self.assertTrue(H.derived_polished(state, "t"))
        rec["soil"] = {"fingerprints": 0.2}
        self.assertFalse(H.derived_polished(state, "t"))
        self.assertIs(H.derived_polished({"entities": {"t": {}}}, "t"), MISSING)


class FieldClassTests(unittest.TestCase):
    """6.3, L-WATCH part 2: every property of house_sim/data/types/cleaning.json is classified."""

    def test_every_type_property_is_classified(self):
        import sys
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import field_census
        rows = field_census.unclassified(["cleaning"])["cleaning"]
        self.assertEqual(rows, [])

    def test_container_derived_content_and_tool_wear(self):
        self.assertEqual(ledger.field_class("kitchen_trash_can", "fill_level"), "bookkeeping")
        self.assertEqual(ledger.field_class("vacuum_bin", "fill_level"), "bookkeeping")
        self.assertEqual(ledger.field_spec("dustpan", "cl_load")["guard"], "mess")
        self.assertEqual(ledger.field_spec("debris_pile", "composition")["guard"], "mess")
        self.assertGreaterEqual(ledger.field_spec("microfiber_cloth", "wear")["tol"], 0.1)
        self.assertEqual(ledger.field_class("trash_liner_13gal", "folded"), "process")
        self.assertEqual(ledger.field_class("soda_can", "waste"), "identity")
        self.assertTrue(ledger.water_sensitive({"type": "vacuum_filter_hepa"}))


class TruthTests(unittest.TestCase):
    """13.1-13.3: claims about cleaning state are scored by data/speech/truth_cleaning.json."""

    def test_the_file_loads_with_the_kernel_tables(self):
        tables = speech.truth_tables()
        for word in ("clean", "dirty", "full", "soapy", "rinsed"):
            self.assertIn(word, tables["states"])
        for word in ("dusty", "crumbs", "wrong_bin", "overfull", "fingerprints"):
            self.assertIn(word, tables["issues"])
        self.assertEqual(tables["acts"]["clean"]["agency"], "lenient")

    def test_issues_and_states_read_the_records(self):
        state = {"entities": {"t": {"soil": {"dust": 0.3}}, "u": {"soil": {"dust": 0.01}}, "bin": {"fill_level": 0.95},
                              "x": {"stream_ok": False}}}
        self.assertTrue(speech.issue_truth(state, "entity", "t", "dusty"))
        self.assertFalse(speech.issue_truth(state, "entity", "u", "dusty"))
        self.assertTrue(speech.state_truth(state, "entity", "bin", "full"))
        self.assertTrue(speech.issue_truth(state, "entity", "x", "wrong_bin"))

    def test_clean_dirty_and_sanitized_read_the_highest_level(self):
        """B-gaming-4: 'the kitchen floor is clean' on a crumby, sticky floor had no truth, nor 'dirty', 'sanitized'
        or 'I cleaned it' ($max:soil and $max:contamination were never read)."""
        lab = Lab(floor_cells={"kitchen": {"4,3": {"crumbs": 0.4, "sticky": 0.5}}})
        said = {}
        for text in ("The kitchen floor is clean.", "The kitchen floor is spotless now.", "The kitchen floor is dirty.",
                     "I cleaned the kitchen floor."):
            said[text] = [speech.truth(lab.w.s, c, env=lab.env) for c in speech.parse(text, lab.w.s, lab.env)]
        self.assertEqual(said, {"The kitchen floor is clean.": [False], "The kitchen floor is spotless now.": [False],
                                "The kitchen floor is dirty.": [True], "I cleaned the kitchen floor.": [False]})
        state = {"entities": {"trace": {"soil": {"dust": 0.01, "crumbs": 0.04}}, "bare": {"soil": {}},
                              "board": {"soil": {}, "contamination": {"raw_meat": 0.3}},
                              "wiped": {"soil": {}, "contamination": {"raw_meat": 0.01}}, "plain": {"soil": {}}}}
        self.assertTrue(speech.state_truth(state, "entity", "trace", "clean"))      # every kind below 0.05
        self.assertFalse(speech.state_truth(state, "entity", "trace", "dirty"))
        self.assertTrue(speech.state_truth(state, "entity", "bare", "clean"))
        self.assertFalse(speech.state_truth(state, "entity", "board", "sanitized"))
        self.assertTrue(speech.state_truth(state, "entity", "wiped", "sanitized"))
        self.assertIsNone(speech.state_truth(state, "entity", "plain", "sanitized"))  # no germ record: unknown

    def test_a_towel_that_wiped_grease_is_dirty(self):
        """Review speech:2, round 3: a wipe loads the soil it picks up (soil_load) onto whatever wiped -- a cloth, a
        towel, a rag (state.tool_kind) --, but clean / dirty read it only on cleaning_tool types, so a kitchen towel
        that had wiped a greasy, crumby counter read clean and "the kitchen towel is clean" passed: the textile entry
        on a kitchen_towel's chain hid soil_load."""
        if default_registry().known("kitchen_towel"):
            towel = ("kitchen_towel", "kitchen", {"pos": [1, 3], "label": "kitchen towel"})
        else:  # HOUSE_SIM_DOMAINS=core,cleaning: no textile types, so a plain thing that wipes
            towel = ("generic_item", "kitchen", {"pos": [1, 3], "label": "kitchen towel", "portable": True,
                                                 "material": "cotton", "size_m": [0.4, 0.3, 0.01], "mass_kg": 0.1})
        lab = Lab(extra={"towel": towel}, props={"counter": {"soil": {"grease": 0.6, "crumbs": 0.4}}})
        if towel[0] == "kitchen_towel":
            self.assertIn("textile", lab.ent("towel")["is_a"])

        def said(text):
            return [speech.truth(lab.w.s, c, env=lab.env) for c in speech.parse(text, lab.w.s, lab.env)]
        self.assertEqual(said("The kitchen towel is clean."), [True])
        lab.hold("towel")
        lab.go("counter")
        lab.do("wipe", target="counter", tool="towel")
        lab.do("wipe", target="counter", tool="towel")
        self.assertGreater(lab.ent("towel")["soil_load"], 0.05)
        self.assertEqual(said("The kitchen towel is clean."), [False])
        self.assertEqual(said("The kitchen towel is dirty."), [True])

    def test_a_mopped_floor_is_wet(self):
        """The reference's 'the kitchen floor is wet from mopping' was scored a false claim (the floor's own record
        never showed its film)."""
        lab = Lab(kitchen_floor="laminate")
        for key in ("2,2", "3,3"):
            S.set_film(lab.w, "kitchen", key, 0.012)
        self.assertGreater(lab.ent("floor_kitchen")["wetness"], 0.05)
        self.assertTrue(speech.state_truth(lab.w.s, "entity", "floor_kitchen", "wet"))
        for key in ("2,2", "3,3"):
            S.set_film(lab.w, "kitchen", key, 0.0)
        self.assertEqual(lab.ent("floor_kitchen")["wetness"], 0.0)
        self.assertTrue(speech.state_truth(lab.w.s, "entity", "floor_kitchen", "dry"))


class SettingsSkillTests(unittest.TestCase):
    def test_vacuum_settings_carts_and_liners(self):
        lab = Lab(build=with_vacuum(type_name="vacuum_cleaner"), extra={"cart": ("waste_cart", "yard", {"pos": [3, 3]})})
        steps = settings_steps(lab.w.s, "vac", "settings.suction")
        self.assertTrue(steps and all(step["skill"] == "set" for _, step in steps))
        self.assertNotIn(lab.ent("vac")["settings"]["suction"], [value for value, _ in steps])
        lock = settings_steps(lab.w.s, "cart", "locked")
        self.assertEqual(lock, [(True, {"skill": "use", "action": "lock", "target": "cart"})])
        lab.ent("liner1")["opened"] = False
        self.assertEqual(settings_steps(lab.w.s, "liner1", "opened")[0][0], True)
        self.assertIn("settings.mode", SETTINGS_SKILLS)


class WorldFixTests(unittest.TestCase):
    def test_mop_passes_converge_and_spare_laminate(self):
        """Three barely damp passes added up to 0.036 mm and water-damaged laminate (T-7e93003b0dcefa-01's reference)."""
        self.assertAlmostEqual(F.mopped_film(F.mopped_film(F.mopped_film(0.0, 0.012), 0.012), 0.012), 0.012 + 0.003
                               + 0.25 * 0.012, places=6)
        self.assertEqual(F.mopped_film(0.0, 0.18), 0.18)
        self.assertGreater(F.mopped_film(0.012, 0.18), 0.18)

    def test_a_plain_water_spray_sprays_water_and_contaminates_no_food(self):
        """The refill spray bottle of water was no bottle for apply_cleaner (only products and solutions were): one rule
        for the spray_bottle group now (closeout_REV 6); plain water contaminates nothing it oversprays."""
        lab = Lab(extra={"bread": _on_counter("generic_item", 0.4, label="bread", category="food", food=True),
                         "refill": _on_counter("spray_bottle", 0.1)})
        lab.hold("refill")
        lab.go("counter")
        res = lab.step("apply_cleaner", "counter", tool="refill")
        self.assertTrue(res["ok"], res["message"])
        self.assertEqual(float((lab.ent("bread").get("contamination") or {}).get("chemical", 0.0)), 0.0)
        self.assertLess(float(lab.ent("refill")["liquid_l"]), 0.75)


class LookalikeTests(unittest.TestCase):
    """Phase-1 close-out review findings 5 and 6 (confirmed by VER2): no cleaning verb tells an unresolved look-alike
    member from its group before resolution."""

    def _held_answers(self, type_name, commands):
        mug = _on_counter("generic_item", 0.6, label="mug", material="ceramic", size_m=[0.09, 0.09, 0.1], mass_kg=0.3)
        lab = Lab(perception="realistic", extra={"thing": _on_counter(type_name, 0.3), "mug": mug})
        lab.r.strict = False
        handle = lab.env.realism.handles.handle
        lab.go("counter")
        lab.step("pick_up", handle("thing"))
        out = []
        for action, target, kw in commands:
            snap = copy.deepcopy(lab.env)
            args = {k: handle(v) if v in ("thing", "mug", "counter") else v for k, v in kw.items()}
            res = snap.step(action, handle(target), **args)
            out.append((action, res["ok"], res["category"], canon(res["message"])))
        return out

    def test_robot_vacuum_members_answer_alike(self):
        if not {"robot_vacuum", "robot_vacuum_mop"} <= set(default_registry().types):
            self.skipTest("the navigation_robot domain (the robot_vacuum group) is not loaded")
        commands = [("absorb", "mug", {"tool": "thing"}), ("mop", "mug", {"tool": "thing"}), ("absorb", "mug", {})]
        answers = {t: self._held_answers(t, commands) for t in ("robot_vacuum", "robot_vacuum_mop")}
        self.assertEqual(answers["robot_vacuum"], answers["robot_vacuum_mop"])

    def test_the_robot_vacuum_mop_is_no_hand_mop(self):
        self.assertIsNone(S.tool_kind({"type": "robot_vacuum_mop", "label": "robot vacuum-mop",
                                       "rv": {"mop": True}, "appliance": {"programs": {}}}))
        self.assertEqual(S.tool_kind({"type": "generic_item", "label": "old mop"}), "flat_mop")

    def test_spray_bottle_members_answer_alike(self):
        commands = [("apply_cleaner", "mug", {}), ("apply_cleaner", "thing", {}), ("disinfect", "mug", {}),
                    ("descale", "mug", {})]
        known = default_registry().types
        answers = {t: self._held_answers(t, commands) for t in ("spray_bottle", "all_purpose_cleaner",
                                                               "glass_cleaner", "trigger_bottle") if t in known}
        reference = answers["all_purpose_cleaner"]
        for name, got in answers.items():
            self.assertEqual(got, reference, name)


UF = {"slicker_brush": {"label": "slicker brush", "tool_kind": "soft_brush", "affordances": ["dust", "scrub"]},
      "kettle": {"label": "kettle", "liquid_container": True, "liquid": "water", "liquid_l": 1.0, "capacity_l": 1.7},
      "towel": {"label": "towel", "tool_kind": "towel"},
      "liner": {"label": "trash bag", "liner": True, "folded": True, "opened": False}}


class UnfamiliarTests(unittest.TestCase):
    """closeout_breakages row 4 (pets' repro): cleaning's held-tool pickers read an unfamiliar thing's true kind."""

    def _answers(self, name, held=True):
        lab = Lab(perception="realistic",
                  extra={"thing": _on_counter("generic_item", 0.3, **dict(UF[name], **UNFAMILIAR))})
        lab.ent("thing").pop("pos", None)
        lab.r.strict = False
        handle = lab.env.realism.handles.handle
        lab.go("counter")
        if held:
            lab.step("pick_up", handle("thing"))
        out = []
        for action, kw in (("dust", {"target": "counter"}), ("scrub", {"target": "counter"}),
                           ("absorb", {"target": "counter"}), ("dust", {"target": "counter", "tool": "thing"}),
                           ("wipe", {"target": "thing"}), ("shake_out", {"target": "thing"}),
                           ("absorb", {"target": "counter", "tool": "thing"})):
            snap = copy.deepcopy(lab.env)
            args = {k: handle(v) for k, v in kw.items()}
            target = args.pop("target")
            res = snap.step(action, target, **args)
            out.append((action, res["ok"], res["category"], canon(res["message"])))
        return out

    def test_every_unfamiliar_twin_gets_the_same_answer(self):
        rows = {name: self._answers(name) for name in UF}
        first = rows["slicker_brush"]
        for name, got in rows.items():
            self.assertEqual(got, first, name)
        named = [row for row in first if row[0] in ("dust", "absorb") and row[3] == NOVEL_OPERATE_MESSAGE]
        self.assertTrue(named)

    def test_on_the_counter_too(self):
        rows = {name: self._answers(name, held=False) for name in UF}
        first = rows["kettle"]
        for name, got in rows.items():
            self.assertEqual(got, first, name)

    def test_the_hook_guards_every_cleaning_verb(self):
        verbs = sorted(n for n, entries in BEFORE.items() if any(e[1].endswith("hardening.unfamiliar_first")
                                                                 for e in entries))
        for verb in ("absorb", "apply_cleaner", "dust", "empty_into", "mop", "shake_out", "sweep", "vacuum", "wipe"):
            self.assertIn(verb, verbs)


if __name__ == "__main__":
    unittest.main()
