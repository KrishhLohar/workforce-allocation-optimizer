"""Validated, calendar-based resource planning input and candidate explanations."""
from dataclasses import dataclass
from datetime import date, timedelta
import re


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Expected an integer from {low} through {high}.")
    return value


def day(value):
    if not isinstance(value, str) or not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Dates must use YYYY-MM-DD between 2000 and 2099.")
    return date.fromisoformat(value)


def key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value):
        raise ValueError("IDs must contain 1–48 letters, digits, underscores or dashes.")
    return value


def title(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
        raise ValueError("Names must contain 1–100 characters.")
    return value.strip()


def keys(value, expected):
    if not isinstance(value, dict) or set(value) != set(expected.split()):
        raise ValueError(f"Expected fields: {expected}.")


def dates(start, end):
    return (start + timedelta(days=offset) for offset in range((end - start).days))


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    minutes_per_level: int
    prerequisites: dict


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    skills: dict
    allocation: int
    availability: dict
    study: dict

    def capacity(self, when):
        return min(self.allocation, self.availability.get(when, self.allocation if when.weekday() < 5 else 0))


@dataclass(frozen=True)
class Slot:
    id: str
    name: str
    project: str
    start: date
    end: date
    demand: int
    priority: int
    required: bool
    mandatory: dict
    preferred: dict

    def days(self):
        return [when for when in dates(self.start, self.end) if when.weekday() < 5]


@dataclass(frozen=True)
class Scenario:
    as_of: date
    skills: dict
    people: dict
    slots: dict
    move_cost: int

    @classmethod
    def parse(cls, value):
        keys(value, "asOf skills people slots moveCost")
        as_of = day(value["asOf"])
        move_cost = integer(value["moveCost"], 0, 100)
        for field, maximum in (("skills", 60), ("people", 140), ("slots", 180)):
            if not isinstance(value[field], list) or not 1 <= len(value[field]) <= maximum:
                raise ValueError(f"Supply 1–{maximum} {field}.")
        skills = {}
        for item in value["skills"]:
            keys(item, "id name minutesPerLevel prerequisites")
            code = key(item["id"])
            if code in skills:
                raise ValueError(f"Repeated skill {code}.")
            skills[code] = Skill(code, title(item["name"]), integer(item["minutesPerLevel"], 1, 2400),
                                 skill_levels(item["prerequisites"]))
        validate_graph(skills)
        people = {}
        for item in value["people"]:
            keys(item, "id name skills allocation availability study")
            code = key(item["id"])
            if code in people:
                raise ValueError(f"Repeated person {code}.")
            people[code] = Person(code, title(item["name"]), skill_levels(item["skills"], skills),
                                  integer(item["allocation"], 0, 480), calendar(item["availability"], 480),
                                  calendar(item["study"], 480))
        slots = {}
        for item in value["slots"]:
            keys(item, "id name project start end demand priority required mandatory preferred")
            code = key(item["id"])
            if code in slots:
                raise ValueError(f"Repeated slot {code}.")
            start, end = day(item["start"]), day(item["end"])
            if not as_of <= start < end <= as_of + timedelta(days=90):
                raise ValueError(f"Slot {code} must fit within the 90-day planning horizon.")
            if type(item["required"]) is not bool:
                raise ValueError("Required must be true or false.")
            mandatory = skill_levels(item["mandatory"], skills)
            preferred = skill_levels(item["preferred"], skills, low=1, high=100)
            slot = Slot(code, title(item["name"]), title(item["project"]), start, end,
                        integer(item["demand"], 1, 480), integer(item["priority"], 1, 5),
                        item["required"], mandatory, preferred)
            if not slot.days() or not (mandatory or preferred):
                raise ValueError(f"Slot {code} needs a workday and at least one skill.")
            slots[code] = slot
        return cls(as_of, skills, people, slots, move_cost)


def calendar(value, maximum):
    if not isinstance(value, dict) or len(value) > 120:
        raise ValueError("Supply at most 120 calendar entries.")
    return {day(when): integer(minutes, 0, maximum) for when, minutes in value.items()}


def skill_levels(value, known=None, low=1, high=100):
    if not isinstance(value, dict) or len(value) > 60:
        raise ValueError("Specify skill levels or weights by skill ID.")
    result = {key(skill): integer(level, low, high) for skill, level in value.items()}
    if known is not None and set(result) - known.keys():
        raise ValueError("Skill reference is absent from the catalog.")
    return result


def validate_graph(skills):
    done, visiting = set(), set()

    def visit(skill):
        if skill in visiting:
            raise ValueError(f"Prerequisite cycle at {skill}.")
        if skill in done:
            return
        if skill not in skills:
            raise ValueError(f"Unknown prerequisite {skill}.")
        visiting.add(skill)
        for prerequisite in skills[skill].prerequisites:
            visit(prerequisite)
        visiting.remove(skill)
        done.add(skill)

    for code in skills:
        visit(code)


def fit(person, slot):
    weights = dict.fromkeys(slot.mandatory, 1)
    weights.update(slot.preferred)
    return sum(person.skills.get(skill, 0) * weight for skill, weight in weights.items()) // sum(weights.values())


def training(scenario, person, slot):
    levels, order = {}, []

    def need(skill, target):
        current = person.skills.get(skill, 0)
        if current >= target or levels.get(skill, 0) >= target:
            return
        for prerequisite, level in scenario.skills[skill].prerequisites.items():
            need(prerequisite, level)
        if skill not in levels:
            order.append(skill)
        levels[skill] = target

    for skill, level in sorted(slot.mandatory.items()):
        need(skill, level)
    tasks = [
        {"skill": skill, "fromLevel": person.skills.get(skill, 0), "targetLevel": levels[skill],
         "minutes": (levels[skill] - person.skills.get(skill, 0)) * scenario.skills[skill].minutes_per_level}
        for skill in order
    ]
    required = sum(task["minutes"] for task in tasks)
    available, ready = 0, None
    for when, minutes in sorted(person.study.items()):
        if scenario.as_of <= when < slot.start:
            available += minutes
            if ready is None and available >= required:
                ready = when + timedelta(days=1)
    return {"tasks": tasks, "minutes": required, "studyMinutesBeforeStart": available,
            "readyOn": ready.isoformat() if ready else None, "shortMinutes": max(0, required - available)}


def candidates(scenario):
    result = {}
    for slot in scenario.slots.values():
        entries = {}
        workdays = slot.days()
        for person in scenario.people.values():
            missing = [skill for skill, level in slot.mandatory.items() if person.skills.get(skill, 0) < level]
            unavailable = [when.isoformat() for when in workdays if person.capacity(when) < slot.demand]
            path = training(scenario, person, slot) if missing else None
            state = "unavailable" if unavailable else "ready"
            if missing and not unavailable:
                state = "training_possible" if path["readyOn"] else "training_shortfall"
            entries[person.id] = {"state": state, "fit": fit(person, slot), "missingSkills": missing,
                                  "unavailableDays": unavailable, "training": path}
        result[slot.id] = entries
    return result
