"""Answers kept between two questions are never stale: after every change that can move an answer, the kept one equals the
one worked out with nothing kept."""
import copy
import unittest
from unittest import mock

from house_sim import audit
from house_sim.eval import run
from house_sim.kernel import dialogue, goal_forms, speech


class NameTests(unittest.TestCase):
    """dialogue.phrase, goal_forms._names and its index, speech._Names: kept under every field they read."""

    CACHES = (dialogue._phrase, goal_forms._names_from, goal_forms._index_from, speech._name_index)

    STATE = {
        "rooms": {"hall": {"label": "hallway", "type": "hallway"}, "attic": {"label": "attic", "type": "attic"}},
        "people": {"ann": {"label": "Ann Lee"}}, "pets": {"dog_1": {"label": "Biscuit", "species": "dog"}},
        "entities": {
            "lamp_1": {"type": "lamp", "label": "reading lamp", "category": "lighting", "is_a": ["portable_object"],
                       "color": "red", "material": "steel", "location": "hall"},
            "stairs_1": {"type": "stairs", "label": "stairs to loft", "category": "stairs"},
            "cell_1": {"type": "battery", "label": "battery", "slot": "left bay", "relation": "in"},
            "bike_1": {"type": "bike", "label": "bike"}}}

    def ask(self, state):
        names = speech._Names(state, None)
        return ({e: goal_forms._names(state, e) for table in goal_forms._TABLES for e in state[table]},
                goal_forms._name_index(state), names.exact, names.heads, names.kin, names.ids,
                [names.lookup(w.split()) for w in ("lamp", "red lamp", "blue lamp", "sofa", "loft", "dog", "cat")])

    def right(self, state):
        kept = copy.deepcopy(self.ask(state))
        for cache in self.CACHES:
            cache.cache_clear()
        self.assertEqual(kept, self.ask(state))
        return kept

    def test_every_change_of_a_name_is_seen(self):
        state = copy.deepcopy(self.STATE)
        things, before = state["entities"], self.right(state)
        for change in (
                lambda: things["lamp_1"].update(label="desk lamp"), lambda: things["lamp_1"].update(color="blue"),
                lambda: things["lamp_1"].update(material="oak"), lambda: things["lamp_1"].update(type="lantern"),
                lambda: things["lamp_1"].update(is_a=["light_fixture"]), lambda: things["lamp_1"]["is_a"].append("toy"),
                lambda: things["lamp_1"].update(category="aquarium"), lambda: things["bike_1"].update(wheels={"front": 1}),
                lambda: things["bike_1"].update(faucet={"open": False}), lambda: things["cell_1"].update(relation="part"),
                lambda: things["cell_1"].update(slot="right bay"), lambda: state["rooms"]["attic"].update(label="loft"),
                lambda: state["rooms"]["attic"].update(type="study"), lambda: state["people"]["ann"].update(label="Bo"),
                lambda: state["pets"]["dog_1"].update(species="cat"), lambda: things.update(sofa_1={"label": "couch"}),
                lambda: things.pop("bike_1"), lambda: state["pets"].clear()):
            change()
            after = self.right(state)
            self.assertNotEqual(before, after)
            before = after

    def test_two_houses_with_the_same_ids_keep_their_own_names(self):
        one, two = copy.deepcopy(self.STATE), copy.deepcopy(self.STATE)
        two["entities"]["lamp_1"]["label"] = "sofa"
        answers = [copy.deepcopy(self.ask(house)) for house in (one, two, one, two)]
        self.assertEqual(answers[:2], answers[2:])
        self.assertNotEqual(answers[0], answers[1])
        self.assertEqual(answers[1], self.right(two))

    def test_a_phrase_with_other_words_or_stops_is_another_phrase(self):
        self.assertEqual([dialogue.phrase(t, stop=s) for t in ("the couch", None, "") for s in (True, False)],
                         ["sofa", "the_sofa", "", "", "", ""])
        self.assertEqual([dialogue.phrase(x) for x in (1, True, 1.0)], ["1", "true", "1_0"])
        bare = dict(dialogue.vocabulary(), synonyms={})
        self.assertEqual(dialogue.phrase("the couch", vocab=bare), "couch")


class CodeVersionTests(unittest.TestCase):
    """run.versions: the files are read once a process and stand for the code it runs."""

    def test_they_are_the_fingerprints_and_the_second_episode_reads_no_file(self):
        now = {"code_fingerprint": audit.fingerprint(), "harness_fingerprint": audit.harness_fingerprint()}
        self.assertEqual(run.versions(), now)
        with mock.patch.object(audit, "fingerprint", side_effect=AssertionError("read again")):
            self.assertEqual(run.versions(), now)


if __name__ == "__main__":
    unittest.main()
