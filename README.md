# Skill-Based Project Staffing and Optimization

Staffing Studio plans assignments across overlapping workdays, then gives a resource manager a versioned review and approval workflow. The included staff and project records are synthetic.

## Run and review the sample

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python server.py --demo
```

[Open Staffing Studio](http://127.0.0.1:8309/). In demo mode, sign in as `planner` with `planner-demo-09` or `manager` with `manager-demo-09`. The planner can edit inputs and generate proposals. The manager can also approve a proposal.

1. Generate a plan for the default scenario. Required coverage is 2 of 2. Ravi fills API Engineering and Asha fills Data Engineering, yielding a total fit of 175. The greedy baseline assigns Asha to API, leaving Data open with a fit of 95.
2. Open Data Engineer to review candidate readiness. Ravi needs SQL and Data Engineering training and has a 160-minute study shortfall before the slot starts.
3. As manager, approve the plan. Lock the API Engineer assignment, edit the scenario and add an absence for Asha on November 26, 2026. Save the revision and generate a new plan. Ravi stays in the locked API role and Data becomes uncovered, with the prior assignment and reason shown in the change review.
4. Select either version in Plan history. Approve a current proposal to adopt it as the next baseline. Each approval records its actor and timestamp and displays simulated notifications for people with changed assignments.

## Allocation and records

A scenario contains a skill catalog and prerequisite graph, people with proficiency and calendars, and slots with fixed per-workday demand. Workdays are Monday to Friday. Start dates are inclusive and end dates exclusive. Daily capacity is the lesser of the person's allocation cap and their override for that date. Training estimates use the explicit study calendar, and training-ready candidates remain advisory until a planner records their attained skill levels in a new revision.

CP-SAT assigns one person at most to each slot. It enforces minimum mandatory skills, daily capacity and approved assignment locks. Three optimization stages first maximize required coverage, then the sum of priorities for covered required slots, then utility. Utility is role-fit score minus the cost of changes to baseline assignments. Role fit is the integer weighted mean of mandatory and preferred skill levels. The solver retains the strongest feasible incumbent it has and records which stages it proved optimal. The greedy baseline processes required and urgent roles first by fit, with the same hard constraints. An independent checker verifies calendar loads, skills and locks.

SQLite stores scenario revisions, proposal snapshots, baseline references and approvals. Persists compare the intended revision and previous approval in a write transaction. This prevents a competing approval or revision from silently replacing the baseline. A lock whose assignment becomes infeasible returns a clear conflict for a manager to resolve.

## Verify and operate

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python benchmark.py
```

The [test record](verification/tests.txt) covers the handbook example, exhaustive comparison on 20 small scenarios, readiness, locked and overlapping assignments, stale approvals, and HTTP roles. The [benchmark](verification/benchmark.csv) varies size, work demand and eligible-edge density. It repeats each seeded case twice, including a scarce-capacity replan with an urgent slot and an absence. The recorded runs used an Apple M2, Python 3.12.13, and OR-Tools 9.14.6206 with one solver worker and a three-second budget per solve after model preparation. The CSV records coverage, priority, utility, disruptions, validation, status and objective bounds. Solve times and proof status depend on machine load and the scenario. The [browser record](verification/browser.md) describes the live walkthrough.

Run under a private unprivileged account with a persistent writable `--db` path. Without `--demo`, set distinct `STAFF_PLANNER_PASSWORD` and `STAFF_MANAGER_PASSWORD` values of at least 16 characters before launch. Use a secret source outside the repository. Restarting ends active sessions while plans and revisions persist. Bind to loopback as shipped, check `/health`, and back up consistently using SQLite backup. A network deployment requires HTTPS and a supported network-facing application server with per-user identity, authorization and operational monitoring.
