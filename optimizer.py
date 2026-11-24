"""Coverage-first CP-SAT, greedy baseline and independent feasibility checks."""
from collections import defaultdict
from time import monotonic

from ortools.sat.python import cp_model

from planning import candidates, fit


class PlanningConflict(ValueError):
    pass


def check(scenario, assignments, locks):
    if any(assignments.get(slot) != person for slot, person in locks.items()):
        raise PlanningConflict("The plan changes a locked assignment.")
    loads = defaultdict(int)
    for slot_id, person_id in assignments.items():
        if slot_id not in scenario.slots or person_id not in scenario.people:
            raise PlanningConflict("An assignment references a missing slot or person.")
        slot = scenario.slots[slot_id]
        person = scenario.people[person_id]
        for skill, minimum in slot.mandatory.items():
            if person.skills.get(skill, 0) < minimum:
                raise PlanningConflict(f"{person_id} lacks required skill {skill} for {slot_id}.")
        for when in slot.days():
            loads[person_id, when] += slot.demand
            if loads[person_id, when] > person.capacity(when):
                raise PlanningConflict(f"{person_id} exceeds capacity on {when.isoformat()}.")


def scores(scenario, assignments, previous):
    required = [scenario.slots[code] for code in assignments if scenario.slots[code].required]
    fit_total = sum(fit(scenario.people[person], scenario.slots[code]) for code, person in assignments.items())
    moves = sum(assignments.get(code) != person for code, person in previous.items())
    return {"requiredCovered": len(required), "requiredPriority": sum(slot.priority for slot in required),
            "fit": fit_total, "disruptions": moves, "utility": fit_total - scenario.move_cost * moves}


def greedy(scenario, catalog, locks):
    assignments = dict(locks)
    for code, slot in sorted(scenario.slots.items(), key=lambda entry: (not entry[1].required, -entry[1].priority, entry[0])):
        if code in assignments:
            continue
        ranked = sorted(catalog[code], key=lambda person: (-catalog[code][person]["fit"], person))
        for person in ranked:
            if catalog[code][person]["state"] != "ready":
                continue
            trial = {**assignments, code: person}
            try:
                check(scenario, trial, locks)
            except PlanningConflict:
                continue
            assignments = trial
            break
    return assignments


def optimize(scenario, previous=None, locks=None, time_budget=8):
    previous = previous or {}
    locks = locks or {}
    check(scenario, locks, locks)
    catalog = candidates(scenario)
    model = cp_model.CpModel()
    variables, slot_vars, person_day_vars = {}, defaultdict(list), defaultdict(list)
    for code, slot in sorted(scenario.slots.items()):
        days = slot.days()
        for person, candidate in sorted(catalog[code].items()):
            if candidate["state"] != "ready":
                continue
            variable = model.new_bool_var(f"{code}:{person}")
            variables[code, person] = variable
            slot_vars[code].append(variable)
            for when in days:
                person_day_vars[person, when].append(slot.demand * variable)
    for options in slot_vars.values():
        model.add_at_most_one(options)
    for (person, when), allocations in person_day_vars.items():
        model.add(sum(allocations) <= scenario.people[person].capacity(when))
    for slot, person in locks.items():
        model.add(variables[slot, person] == 1)
    required = [(code, var) for (code, _), var in variables.items() if scenario.slots[code].required]
    objectives = [
        ("requiredCovered", sum(var for _, var in required)),
        ("requiredPriority", sum(scenario.slots[code].priority * var for code, var in required)),
        ("utility", sum((catalog[code][person]["fit"] + scenario.move_cost * (previous.get(code) == person)) * var
                        for (code, person), var in variables.items())),
    ]
    baseline = greedy(scenario, catalog, locks)
    assignments = baseline
    proved = []
    bounds = {}
    deadline = monotonic() + time_budget
    for name, objective in objectives:
        if isinstance(objective, int):
            bounds[name] = scores(scenario, assignments, previous)[name]
            proved.append(name)
            continue
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        model.maximize(objective)
        model.clear_hints()
        for (code, person), variable in variables.items():
            model.add_hint(variable, int(assignments.get(code) == person))
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = remaining
        solver.parameters.num_workers = 1
        status = solver.solve(model)
        if status in (cp_model.MODEL_INVALID, cp_model.INFEASIBLE):
            raise RuntimeError(f"Solver could not satisfy the validated model: {solver.status_name(status)}")
        if status == cp_model.UNKNOWN:
            break
        offset = scenario.move_cost * len(previous) if name == "utility" else 0
        bounds[name] = round(solver.best_objective_bound) - offset
        solution = {code: person for (code, person), var in variables.items() if solver.value(var)}
        current_scores = scores(scenario, assignments, previous)
        solution_scores = scores(scenario, solution, previous)
        ranking = ("requiredCovered", "requiredPriority", "utility")
        if tuple(solution_scores[key] for key in ranking) >= tuple(current_scores[key] for key in ranking):
            assignments = solution
        if status != cp_model.OPTIMAL:
            break
        proved.append(name)
        model.add(objective == solver.value(objective))
    check(scenario, assignments, locks)
    changes = []
    for code in sorted(scenario.slots.keys() | previous.keys()):
        before, after = previous.get(code), assignments.get(code)
        if before == after:
            continue
        if code not in scenario.slots:
            reason = "Slot removed from the scenario."
        elif before is None:
            reason = "Eligible candidate selected within calendar capacity and the objective."
        elif catalog[code].get(before, {}).get("state") != "ready":
            reason = "Previous assignee is no longer individually eligible."
        else:
            reason = "The coverage, priority and utility objective selected a different allocation."
        changes.append({"slot": code, "before": before, "after": after, "reason": reason})
    uncovered = []
    for code, slot in scenario.slots.items():
        if code in assignments:
            continue
        individually_ready = any(entry["state"] == "ready" for entry in catalog[code].values())
        reason = ("Ready candidates were not selected under calendar capacity and the objective."
                  if individually_ready else "No candidate meets both mandatory skills and calendar capacity.")
        uncovered.append({"slot": slot.id, "reason": reason})
    return {"status": "optimal" if len(proved) == len(objectives) else "feasible", "proved": proved, "bounds": bounds,
            "assignments": assignments, "scores": scores(scenario, assignments, previous),
            "greedy": {"assignments": baseline, "scores": scores(scenario, baseline, previous)},
            "changes": changes, "uncovered": uncovered, "candidates": catalog}
