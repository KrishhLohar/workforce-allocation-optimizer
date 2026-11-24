from copy import deepcopy
from itertools import product
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from optimizer import PlanningConflict, check, optimize, scores
from planning import Scenario
from workspace import Workspace

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "acceptance.json"


class StaffingTest(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads(FIXTURE.read_text())

    def test_handbook_case_and_readiness(self):
        result = optimize(Scenario.parse(self.raw))
        self.assertEqual(result["status"], "optimal")
        self.assertEqual(result["assignments"], {"api": "ravi", "data": "asha"})
        self.assertEqual(result["scores"]["fit"], 175)
        self.assertEqual(result["greedy"]["scores"]["fit"], 95)
        self.assertEqual(result["greedy"]["scores"]["requiredCovered"], 1)
        ravi = result["candidates"]["data"]["ravi"]
        self.assertEqual(ravi["state"], "training_shortfall")
        self.assertEqual(ravi["training"]["shortMinutes"], 160)
        self.assertEqual([item["skill"] for item in ravi["training"]["tasks"]], ["sql", "data"])

    def test_prerequisite_cycle_and_shared_training_path(self):
        raw = self.raw
        raw["skills"].append({"id": "report", "name": "Reporting", "minutesPerLevel": 1,
                              "prerequisites": {"sql": 65}})
        raw["slots"][1]["mandatory"] = {"data": 60, "report": 10}
        path = optimize(Scenario.parse(raw))["candidates"]["data"]["ravi"]["training"]
        self.assertEqual([task["skill"] for task in path["tasks"]], ["sql", "data", "report"])
        self.assertEqual(path["minutes"], 210)
        self.assertEqual(path["readyOn"], "2026-11-25")
        raw["skills"][1]["prerequisites"] = {"report": 1}
        with self.assertRaisesRegex(ValueError, "cycle"):
            Scenario.parse(raw)

    def test_checked_overlapping_capacity_and_locks(self):
        scenario = Scenario.parse(self.raw)
        with self.assertRaisesRegex(PlanningConflict, "exceeds capacity"):
            check(scenario, {"api": "asha", "data": "asha"}, {})
        result = optimize(scenario, locks={"api": "asha"})
        self.assertEqual(result["assignments"], {"api": "asha"})
        self.assertEqual(result["uncovered"][0]["slot"], "data")
        self.raw["people"][0]["availability"]["2026-11-26"] = 0
        with self.assertRaisesRegex(PlanningConflict, "exceeds capacity"):
            optimize(Scenario.parse(self.raw), locks={"api": "asha"})

    def test_no_edges_equivalent_ties_and_repeated_input(self):
        for person in self.raw["people"]:
            person["skills"] = {}
        result = optimize(Scenario.parse(self.raw))
        self.assertEqual(result["assignments"], {})
        self.assertEqual({entry["slot"] for entry in result["uncovered"]}, {"api", "data"})
        self.assertEqual(result["status"], "optimal")
        for person in self.raw["people"]:
            person["skills"] = {"api": 90, "data": 90}
        scenario = Scenario.parse(self.raw)
        expected = optimize(scenario)["assignments"]
        self.assertEqual(expected, optimize(scenario)["assignments"])
        self.raw["people"].append(deepcopy(self.raw["people"][0]))
        with self.assertRaisesRegex(ValueError, "Repeated person"):
            Scenario.parse(self.raw)

    def test_against_exhaustive_search(self):
        random = Random(992)
        for example in range(20):
            raw = deepcopy(self.raw)
            for person in raw["people"]:
                person["skills"] = {skill: random.randint(70, 100) for skill in ("api", "data")}
            for slot in raw["slots"]:
                slot["demand"] = random.choice([160, 360, 480])
                slot["priority"] = random.randint(1, 5)
            raw["slots"].append({**raw["slots"][1], "id": "review", "priority": 4,
                                 "required": random.choice([True, False])})
            scenario = Scenario.parse(raw)
            previous = {"api": "ravi"}
            def objective(assignments):
                value = scores(scenario, assignments, previous)
                return value["requiredCovered"], value["requiredPriority"], value["utility"]
            feasible = []
            for selected in product([None, *scenario.people], repeat=len(scenario.slots)):
                trial = dict((slot, person) for slot, person in zip(scenario.slots, selected) if person)
                try:
                    check(scenario, trial, {})
                except PlanningConflict:
                    continue
                feasible.append(objective(trial))
            with self.subTest(example=example):
                result = optimize(scenario, previous)
                self.assertEqual(result["status"], "optimal")
                self.assertEqual(objective(result["assignments"]), max(feasible))

    def test_versioned_approval_discards_stale_proposals(self):
        with TemporaryDirectory() as directory:
            db = Workspace(Path(directory) / "test.sqlite", self.raw)
            first = db.propose(1, [], "planner")
            concurrent = db.propose(1, [], "planner")
            self.assertTrue(db.approve(first, "manager"))
            self.assertFalse(db.approve(first, "manager"))
            with self.assertRaisesRegex(PlanningConflict, "older"):
                db.approve(concurrent, "manager")
            self.raw["people"][0]["availability"]["2026-11-26"] = 0
            self.assertEqual(db.revise(1, self.raw, "planner"), 2)
            with self.assertRaisesRegex(PlanningConflict, "changed"):
                db.propose(1, [], "planner")
            second = db.propose(2, ["api"], "planner")
            replacement = db.get_plan(second)
            self.assertEqual(replacement["parent_plan"], first)
            self.assertEqual(replacement["result"]["assignments"], {"api": "ravi"})
            self.assertEqual(replacement["result"]["changes"][0]["slot"], "data")
            self.assertTrue(db.approve(second, "manager"))
            self.assertEqual(db.snapshot()["approved"], second)
            self.assertEqual(db.get_plan(second)["notices"], [{"person": "asha", "slots": ["data"]}])
            self.assertEqual(db.get_plan(first)["approved_by"], "manager")
