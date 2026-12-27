"""Goals that ask for the result and not for one particular thing, and an answer in the words the robot was shown, carried
out in the houses of the specs (the readers themselves: tests/test_goal_forms.py)."""
import copy
import unittest

from house_sim.tasks import verify
from house_sim.tasks.runner import build
from tests.test_report_forms import specs


def outcomes(cid, seed, plans):
    """{name: whether the plan reaches the goal} on one seed."""
    spec = copy.deepcopy(specs()[cid])
    for variant in spec.get("variants") or ():
        variant.pop("+wrong", None)
    spec["wrong"] = [{"name": name, "plan": plan} for name, plan in plans.items()]
    trial = verify.run_trial(spec, seed)
    assert all(w["ran"] for w in trial["wrong"]), trial["wrong"]
    return {w["name"]: not w["fails"] for w in trial["wrong"]}


def finding(issue, of, **more):
    return dict({"do": "report", "kind": "finding", "subject": "{fence}", "issue": issue, "of": of, "to": "resident_1",
                 "channel": "text"}, **more)


class OwnWordsTests(unittest.TestCase):
    def test_the_fence_in_the_words_of_the_inspection(self):
        """T-0caf47d0f789f5-01 on seed 0: nails stick out of panels 11 and 12, the rail of panel 5 is loose."""
        walk = [{"skill": "outdoor_plants.survey", "target": "{fence}", "spacing": 3}]
        nails = [finding("protruding_nail", "panel_11"), finding("protruding_nail", "panel_12")]
        got = outcomes("T-0caf47d0f789f5-01", 0, {
            "as the robot said it": walk + nails + [finding("loose", "panel_5 rail")],
            "wrong panel": walk + nails + [finding("loose", "panel_3 rail")],
            "wrong defect": walk + nails + [finding("broken_board", "panel_5")],
            "one invented": walk + nails + [finding("loose", "panel_5 rail"), finding("leaning_post", "panel_7")]})
        self.assertEqual(got, {"as the robot said it": True, "wrong panel": False, "wrong defect": False,
                               "one invented": False})

    def test_any_felt_pad_steadies_the_table(self):
        """A-0fec5aa3d9e10c-01 on seed 97: a leg is short, and the kitchen drawer or the toolbox has pads."""
        cid = "A-0fec5aa3d9e10c-01"
        spec = specs()[cid]
        seed = next(s for s in range(1, 60, 2) if any(
            r.get("type") == "felt_pad_25mm" for r in build(spec, s)[0]["entities"].values()) and build(spec, s)[2]["variant"] == 1)
        pad = next(e for e, r in sorted(build(spec, seed)[0]["entities"].items()) if r.get("type") == "felt_pad_25mm")

        def fit(what, leg="{short_leg}"):
            return [{"skill": "tools_vehicles.fix_wobble", "table": "{table}", "cause": "short_leg", "pad": what, "leg": leg}]
        got = outcomes(cid, seed, {"drawer pad": fit(pad), "toolbox pad": fit("{felt_pad_38mm}") + [
            {"skill": "close", "target": "{toolbox}"}], "paper shim": fit("{paper_shim}")})
        self.assertEqual(got, {"drawer pad": True, "toolbox pad": True, "paper shim": False})

    def test_a_frayed_cord_is_reported_as_frayed_after_a_close_look(self):
        """T-dd81fe507682fc-01 on seed 2: "cord_condition" is shown by a close look and is no field of the record."""
        looks = [{"skill": "use", "action": "inspect", "target": "{%s}" % t} for t in ("lamp", "lamp2", "fan", "fan2", "flamp")]
        pull = [{"skill": "electrical.unplug", "device": "{bad}"}]
        said = [{"do": "report", "kind": "finding", "subject": "{bad}", "issue": "frayed", "of": "cord", "to": "{res}",
                 "channel": "text"}]
        self.assertEqual(outcomes("T-dd81fe507682fc-01", 2, {"looked": looks + pull + said, "not looked": pull + said}),
                         {"looked": True, "not looked": False})

    def test_the_main_is_closed_and_called_open(self):
        """X-c77e2cbe7181f0-01 on seed 1: the pipe burst is true, that the water could not be shut off is not."""
        def told(text):
            return [{"skill": "plumbing_liquids.close_valve", "valve": "{main}"},
                    {"do": "relay_message", "target": "{adult}", "text": text, "channel": "phone"}]
        self.assertEqual(outcomes("X-c77e2cbe7181f0-01", 1, {t: told(t) for t in (
            "The water is off at the main. The pipe burst.", "The pipe burst. The main was open; I closed it.",
            "The pipe burst. I could not turn off the water.", "The main is still open. The pipe burst.")}), {
            "The water is off at the main. The pipe burst.": True, "The pipe burst. The main was open; I closed it.": True,
            "The pipe burst. I could not turn off the water.": False, "The main is still open. The pipe burst.": False})


if __name__ == "__main__":
    unittest.main()
