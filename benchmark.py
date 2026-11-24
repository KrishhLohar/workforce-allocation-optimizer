"""Deterministic synthetic size and skill-edge density benchmark."""
import csv
from random import Random
from time import perf_counter
import sys

from optimizer import check, optimize
from planning import Scenario


def generate(people, slots, density, seed):
    random = Random(seed)
    teams = [f"s{i}" for i in range(8)]
    return {
        "asOf": "2026-11-23", "moveCost": 20,
        "skills": [{"id": skill, "name": skill, "minutesPerLevel": 10, "prerequisites": {}} for skill in teams],
        "people": [{
            "id": f"person{i}", "name": f"Person {i}", "allocation": 480, "availability": {}, "study": {},
            "skills": {skill: random.randint(60, 100) for skill in teams if random.random() < density},
        } for i in range(people)],
        "slots": [{
            "id": f"slot{i:03}", "name": f"Role {i}", "project": "Synthetic project",
            "start": f"2026-11-{23+i%4}", "end": "2026-12-04", "demand": random.choice((200, 300, 480)),
            "priority": 1+i%5, "required": True, "mandatory": {random.choice(teams): 60}, "preferred": {},
        } for i in range(slots)],
    }


def main():
    writer = csv.writer(sys.stdout)
    writer.writerow(("case", "run", "people", "slots", "target_density", "actual_density", "demand_minutes_per_day",
                     "status", "seconds", "coverage", "priority", "utility", "greedy_coverage", "greedy_utility",
                     "disruptions", "violations", "coverage_bound", "priority_bound", "utility_bound"))
    for size in [(12, 14), (24, 30), (48, 65)]:
        for density in (0.24, 0.65):
            scenario = Scenario.parse(generate(*size, density, 627))
            for run in (1, 2):
                measure(writer, "base", run, scenario, density, {})
    raw = generate(12, 14, 0.24, 627)
    baseline = optimize(Scenario.parse(raw), time_budget=3)["assignments"]
    raw["slots"].append({**raw["slots"][0], "id": "urgent", "priority": 5, "demand": 480})
    raw["people"][0]["availability"]["2026-11-27"] = 0
    for run in (1, 2):
        measure(writer, "urgent_replan", run, Scenario.parse(raw), 0.24, baseline)


def measure(writer, case, run, scenario, density, baseline):
    people, slots = len(scenario.people), len(scenario.slots)
    start = perf_counter()
    result = optimize(scenario, baseline, time_budget=3)
    elapsed = perf_counter() - start
    check(scenario, result["assignments"], {})
    check(scenario, result["greedy"]["assignments"], {})
    edges = sum(entry["state"] == "ready" for entries in result["candidates"].values() for entry in entries.values())
    demand = sum(slot.demand for slot in scenario.slots.values())
    score, greedy, bounds = result["scores"], result["greedy"]["scores"], result["bounds"]
    writer.writerow((case, run, people, slots, density, f"{edges / (people * slots):.3f}", demand,
                     result["status"], f"{elapsed:.3f}", score["requiredCovered"], score["requiredPriority"],
                     score["utility"], greedy["requiredCovered"], greedy["utility"], score["disruptions"], 0,
                     bounds.get("requiredCovered"), bounds.get("requiredPriority"), bounds.get("utility")))


if __name__ == "__main__":
    main()
