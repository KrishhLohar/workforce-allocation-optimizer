"""SQLite planning workspace with immutable revisions and compare-and-set approval."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3

from optimizer import PlanningConflict, check, optimize
from planning import Scenario

SCHEMA = """
CREATE TABLE IF NOT EXISTS scenarios (
  revision INTEGER PRIMARY KEY,
  snapshot TEXT NOT NULL CHECK (json_valid(snapshot)),
  actor TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY,
  scenario_revision INTEGER NOT NULL REFERENCES scenarios(revision),
  parent_plan INTEGER REFERENCES plans(id),
  locks TEXT NOT NULL CHECK (json_valid(locks)),
  result TEXT NOT NULL CHECK (json_valid(result)),
  actor TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
  plan_id INTEGER PRIMARY KEY REFERENCES plans(id),
  actor TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  scenario_revision INTEGER NOT NULL REFERENCES scenarios(revision),
  approved_plan INTEGER REFERENCES approvals(plan_id)
);
"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Workspace:
    def __init__(self, path, seed):
        Scenario.parse(seed)
        self.path = path
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
        with self.transaction(write=True) as db:
            if self.current(db) is None:
                db.execute("INSERT INTO scenarios VALUES (1,?,?,?)", (encode(seed), "demo seed", now()))
                db.execute("INSERT INTO workspace VALUES (1,1,NULL)")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def transaction(self, write=False):
        with closing(self.connect()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    @staticmethod
    def current(db):
        return db.execute("SELECT scenario_revision,approved_plan FROM workspace WHERE id=1").fetchone()

    @staticmethod
    def scenario(db, revision):
        row = db.execute("SELECT snapshot FROM scenarios WHERE revision=?", (revision,)).fetchone()
        return json.loads(row["snapshot"])

    @staticmethod
    def plan(db, plan_id):
        row = db.execute("""
            SELECT p.*,a.actor approved_by,a.created_at approved_at
            FROM plans p LEFT JOIN approvals a ON a.plan_id=p.id WHERE p.id=?
        """, (plan_id,)).fetchone()
        if row is None:
            return None
        return {**dict(row), "locks": json.loads(row["locks"]), "result": json.loads(row["result"])}

    def snapshot(self):
        with self.transaction() as db:
            current = self.current(db)
            revision, approved = current
            history = db.execute("""
                SELECT p.id,p.scenario_revision,p.parent_plan,p.actor,p.created_at,
                       json_extract(p.result,'$.status') status,a.actor approved_by,a.created_at approved_at
                FROM plans p LEFT JOIN approvals a ON a.plan_id=p.id ORDER BY p.id DESC LIMIT 50
            """).fetchall()
            return {"revision": revision, "approved": approved, "scenario": self.scenario(db, revision),
                    "plans": [dict(row) for row in history]}

    def get_plan(self, plan_id):
        with self.transaction() as db:
            plan = self.plan(db, plan_id)
            if plan is None:
                return None
            plan["scenario"] = self.scenario(db, plan["scenario_revision"])
            changes = plan["result"]["changes"] if plan["approved_at"] else []
            plan["notices"] = [
                {"person": person, "slots": sorted({change["slot"] for change in changes
                                                    if person in (change["before"], change["after"])})}
                for person in sorted({person for change in changes
                                      for person in (change["before"], change["after"]) if person})
            ]
            return plan

    def revise(self, expected, payload, actor):
        Scenario.parse(payload)
        snapshot = encode(payload)
        with self.transaction(write=True) as db:
            revision, _ = self.current(db)
            if revision != expected:
                raise PlanningConflict("Scenario changed. Reload it before saving your revision.")
            row = db.execute("SELECT snapshot FROM scenarios WHERE revision=?", (revision,)).fetchone()
            if json.loads(row["snapshot"]) == payload:
                return revision
            revision = db.execute(
                "INSERT INTO scenarios(snapshot,actor,created_at) VALUES (?,?,?)", (snapshot, actor, now())
            ).lastrowid
            db.execute("UPDATE workspace SET scenario_revision=? WHERE id=1", (revision,))
            return revision

    def propose(self, expected, lock_ids, actor):
        with self.transaction() as db:
            revision, parent = self.current(db)
            if revision != expected:
                raise PlanningConflict("Scenario changed. Reload it before generating a plan.")
            payload = self.scenario(db, revision)
            prior = self.plan(db, parent)
        previous = prior["result"]["assignments"] if prior else {}
        if set(lock_ids) - previous.keys():
            raise PlanningConflict("Locks must refer to assignments in the current approved plan.")
        locks = {code: previous[code] for code in lock_ids}
        result = optimize(Scenario.parse(payload), previous, locks)
        with self.transaction(write=True) as db:
            if tuple(self.current(db)) != (revision, parent):
                raise PlanningConflict("Scenario or approved baseline changed while planning. Generate a new plan.")
            return db.execute("""
                INSERT INTO plans(scenario_revision,parent_plan,locks,result,actor,created_at) VALUES (?,?,?,?,?,?)
            """, (revision, parent, encode(locks), encode(result), actor, now())).lastrowid

    def approve(self, plan_id, actor):
        with self.transaction(write=True) as db:
            revision, parent = self.current(db)
            candidate = self.plan(db, plan_id)
            if candidate is None:
                raise PlanningConflict("Plan does not exist.")
            if parent == plan_id:
                return False
            if candidate["approved_at"] or (candidate["scenario_revision"], candidate["parent_plan"]) != (revision, parent):
                raise PlanningConflict("Plan is based on an older scenario or approval. Generate a new plan.")
            check(Scenario.parse(self.scenario(db, revision)), candidate["result"]["assignments"], candidate["locks"])
            db.execute("INSERT INTO approvals VALUES (?,?,?)", (plan_id, actor, now()))
            db.execute("UPDATE workspace SET approved_plan=? WHERE id=1", (plan_id,))
            return True
