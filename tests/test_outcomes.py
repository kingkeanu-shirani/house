"""The outcome seam (kernel/outcomes.py): without a provider nothing changes (tools/golden.py dump/diff proves it on
every golden run and authored spec); with one, what physically happened to a pick_up, approach or place reaches the
world through the kernel's own appliers. The house and targets are the room golden's seed-0 script
(tests/data/room_golden.json): book_9 in living_room_1, counter_1 in kitchen_1; the close seam (v3.4) shuts seed 0's
refrigerator_1."""
import unittest

from house_sim.generator import generate_house
from house_sim.kernel.engine import HouseEnv


def env_with(outcomes):
    """Seed 0's house with a provider answering outcomes[verb] (default success) and logging every call."""
    env = HouseEnv(generate_house(seed=0), None, 0, camera="room")
    env.calls = []

    def provider(ctx, verb, plan):
        env.calls.append(verb)
        return dict(outcomes.get(verb, {"status": "success"}))
    env.outcome_provider = provider
    return env


def fetch(env):
    assert env.step("approach", "book_9")["ok"]
    return env.step("pick_up", "book_9")


def to_counter(env):
    fetch(env)
    assert env.step("move", "kitchen_1")["ok"]
    return env.step("approach", "counter_1")


class OutcomeSeamTests(unittest.TestCase):
    def test_default_is_symbolic(self):
        self.assertIsNone(HouseEnv(generate_house(seed=0), None, 0, camera="room").outcome_provider)

    def test_success_everywhere_is_todays_world(self):
        from house_sim.kernel.predicates import digest
        plain = HouseEnv(generate_house(seed=0), None, 0, camera="room")
        seam = env_with({})
        for env in (plain, seam):
            for cmd in (("approach", "book_9"), ("pick_up", "book_9"), ("move", "kitchen_1"), ("approach", "counter_1"),
                        ("place", "book_9", "counter_1")):
                self.assertTrue(env.step(*cmd)["ok"], cmd)
        self.assertEqual(digest(plain.world.s), digest(seam.world.s))
        self.assertEqual(seam.calls, ["approach", "pick_up", "approach", "place"])

    def test_pick_up_slip_takes_nothing(self):
        env = env_with({"pick_up": {"status": "slip", "spos": [0.05, 0.02]}})
        where = env.world.s["entities"]["book_9"]["location"]
        result = fetch(env)
        self.assertTrue(result["ok"])
        self.assertIn("slipped", result["message"])
        self.assertEqual(env.world.held_items(), [])
        self.assertEqual(env.world.s["entities"]["book_9"]["location"], where)
        self.assertEqual(env.world.s["entities"]["book_9"]["spos"], [0.05, 0.02])     # where the slip left it

    def test_pick_up_drop_lands_on_the_floor(self):
        env = env_with({"pick_up": {"status": "drop", "height_m": 0.9}})
        self.assertTrue(fetch(env)["ok"])
        self.assertEqual(env.world.held_items(), [])
        self.assertIn(env.world.s["entities"]["book_9"]["location"], env.world.s["rooms"])
        self.assertEqual(env.world.s["stats"]["robot_drops"], 1)

    def test_a_carried_item_dropped_on_the_way(self):
        env = env_with({"approach": {"status": "drop", "height_m": 1.0}})   # the first approach carries nothing
        result = to_counter(env)
        self.assertTrue(result["ok"])
        self.assertIn("book_9 dropped", result["message"])
        self.assertEqual(env.world.held_items(), [])
        self.assertEqual(env.world.s["entities"]["book_9"]["location"], "kitchen_1")

    def test_place_drop_falls_off_the_destination(self):
        env = env_with({"place": {"status": "drop", "height_m": 0.9}})
        to_counter(env)
        result = env.step("place", "book_9", "counter_1")
        self.assertTrue(result["ok"])
        self.assertIn("fell", result["message"])
        self.assertEqual(env.world.s["entities"]["book_9"]["location"], "kitchen_1")

    def test_place_takes_the_measured_spot(self):
        env = env_with({"place": {"status": "success", "spos": [0.1, 0.05]}})
        to_counter(env)
        self.assertTrue(env.step("place", "book_9", "counter_1")["ok"])
        self.assertEqual(env.world.s["entities"]["book_9"]["spos"], [0.1, 0.05])

    def test_a_hard_landing_is_a_fall_onto_the_destination(self):
        soft = env_with({})
        hard = env_with({"place": {"status": "success", "height_m": 0.5}})
        for env in (soft, hard):
            to_counter(env)
            self.assertTrue(env.step("place", "book_9", "counter_1")["ok"])
            self.assertEqual(env.world.s["entities"]["book_9"]["location"], "counter_1")
        self.assertFalse(soft.world.s["stats"].get("phys_falls"))
        self.assertEqual(hard.world.s["stats"]["phys_falls"], 1)

    def test_a_struck_entity_is_a_collision(self):
        env = env_with({"place": {"status": "success", "hit": ["counter_1"]}})
        to_counter(env)
        result = env.step("place", "book_9", "counter_1")
        self.assertIn("Struck counter_1", result["message"])
        self.assertEqual(env.world.s["stats"]["collisions"], 1)
        self.assertIn("collisions", env.evaluate()["failures"])

    def test_a_malformed_outcome_is_never_a_success(self):
        for bad in ({"status": "teleported"}, {"status": "success", "height_m": -1.0},
                    {"status": "success", "height_m": float("nan")}, {"status": "success", "spos": [0.1]},
                    {"status": "success", "hit": [3]}, {"status": "slip"}):
            env = env_with({"approach": bad})
            with self.assertRaises(ValueError, msg=bad):
                env.step("approach", "book_9")



def shut(outcomes, fridge="refrigerator_1"):
    """Seed 0's fridge opened and closed with a provider answering outcomes (v3.4 close seam)."""
    env = env_with(outcomes)
    assert env.step("move", "kitchen_1")["ok"]
    assert env.step("approach", fridge)["ok"]
    assert env.step("open", fridge)["ok"]
    return env, env.step("close", fridge)


class CloseSeamTests(unittest.TestCase):
    def fridge(self, env):
        rec = env.world.s["entities"]["refrigerator_1"]
        return rec.get("open"), rec.get("ajar"), rec.get("sealed")

    def test_success_seals(self):
        env, result = shut({})
        self.assertTrue(result["ok"])
        self.assertEqual(self.fridge(env), (False, False, True))
        self.assertIn("close", env.calls)

    def test_ajar_shuts_without_a_seal(self):
        env, result = shut({"close": {"status": "ajar", "angle_deg": 1.2}})
        self.assertTrue(result["ok"])
        self.assertEqual(self.fridge(env), (False, True, False))

    def test_open_swings_back(self):
        env, result = shut({"close": {"status": "open", "angle_deg": 12.0}})
        self.assertIn("It swung back open", result["message"])
        self.assertTrue(self.fridge(env)[0])

    def test_none_leaves_the_rule(self):
        env, _ = shut({})
        env2 = env_with({})
        env2.outcome_provider = lambda ctx, verb, plan: None if verb == "close" else {"status": "success"}
        for cmd in (("move", "kitchen_1"), ("approach", "refrigerator_1"), ("open", "refrigerator_1"),
                    ("close", "refrigerator_1")):
            self.assertTrue(env2.step(*cmd)["ok"])
        plain = HouseEnv(generate_house(seed=0), None, 0, camera="room")
        for cmd in (("move", "kitchen_1"), ("approach", "refrigerator_1"), ("open", "refrigerator_1"),
                    ("close", "refrigerator_1")):
            self.assertTrue(plain.step(*cmd)["ok"])
        from house_sim.kernel.predicates import digest
        self.assertEqual(digest(plain.world.s), digest(env2.world.s))

    def test_a_struck_door_is_a_collision(self):
        env, result = shut({"close": {"status": "success", "hit": ["refrigerator_1"]}})
        self.assertIn("Struck refrigerator_1", result["message"])
        self.assertEqual(env.world.s["stats"]["collisions"], 1)

    def test_a_malformed_close_is_never_a_success(self):
        for bad in ({"status": "slip"}, {"status": "success", "angle_deg": -1.0},
                    {"status": "ajar", "angle_deg": float("inf")}):
            with self.assertRaises(ValueError, msg=bad):
                shut({"close": bad})



POUR_SPEC = "T-686df131c7c736-01"       # "Pour a measured amount of broth" (plumbing_liquids)


def pour_run(answer, plan="reference", seed=0):
    """The pour spec's plan at a seed with a provider answering pour (None: no provider); (env, bindings)."""
    from house_sim.compiler import load_authored
    from house_sim.tasks.runner import build, capture_run, make_env
    config, task, oracle = build(load_authored()[0][POUR_SPEC], seed=seed)
    env = make_env(config, task, seed)
    if answer is not None:
        env.outcome_provider = lambda ctx, verb, p: (answer(p) if verb == "pour" else None)
    steps = oracle["reference"] if plan == "reference" else next(x["plan"] for x in oracle["wrong"] if x["name"] == plan)
    env.pour_exc = capture_run(env, steps, oracle["bindings"])[2]
    return env, oracle["bindings"]


class PourSeamTests(unittest.TestCase):
    def test_none_is_the_rule(self):
        from house_sim.kernel.predicates import digest
        plain, _ = pour_run(None)
        leave, _ = pour_run(lambda p: None)
        self.assertIsNone(plain.pour_exc)
        self.assertEqual(digest(plain.world.s), digest(leave.world.s))

    def test_the_measured_amount_is_delivered(self):
        env, b = pour_run(lambda p: {"status": "success", "delivered_l": round(p["want_l"] + 0.003, 6),
                                     "spilled_l": 0.0})
        self.assertAlmostEqual(env.world.s["entities"][b["cup"]]["liquid_l"], b["amount_l"] + 0.003, places=4)
        self.assertTrue(env.evaluate()["success"], env.pour_exc)
        env, b = pour_run(lambda p: {"status": "success", "delivered_l": p["want_l"] + 0.02, "spilled_l": 0.0})
        self.assertFalse(env.evaluate()["success"])                  # 20 ml over HOUSE's 12 ml band

    def test_a_measured_miss_is_a_spill(self):
        env, b = pour_run(lambda p: {"status": "success", "delivered_l": p["want_l"], "spilled_l": 0.004})
        spills = [e for e, r in env.world.s["entities"].items() if r.get("category") == "spill"]
        self.assertTrue(spills)
        self.assertFalse(env.evaluate()["success"])

    def test_a_malformed_pour_is_never_a_success(self):
        for bad in ({"status": "success", "delivered_l": 0.2}, {"status": "success", "delivered_l": -0.1, "spilled_l": 0},
                    {"status": "slip", "delivered_l": 0.2, "spilled_l": 0.0}):
            env, _ = pour_run(lambda p, bad=bad: dict(bad))
            self.assertIsInstance(env.pour_exc, ValueError, bad)      # the plan stops: no verdict is a success


if __name__ == "__main__":
    unittest.main()
