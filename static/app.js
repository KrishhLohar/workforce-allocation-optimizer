"use strict";

const get = (id) => document.getElementById(id);
let state;
let shown;
let lockedPlan;
const selectedLocks = new Set();

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function action(label, callback) {
  const button = element("button", label, "row-link");
  button.type = "button";
  button.addEventListener("click", callback);
  return button;
}

async function api(path, data) {
  const response = await fetch(path, data === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)
  });
  const value = await response.json();
  if (!response.ok) throw Object.assign(new Error(value.error), {http: response.status});
  return value;
}

function status(id, text = "", error = false) {
  const item = get(id);
  item.textContent = text;
  item.classList.toggle("error", error);
}

async function run(button, callback, statusId = "message") {
  button.disabled = true;
  status(statusId);
  try {
    await callback();
  } catch (error) {
    if (error.http === 401 && statusId !== "login-message") {
      showLogin();
      status("login-message", error.message, true);
    } else {
      status(statusId, error.message, true);
    }
  } finally {
    button.disabled = false;
  }
}

function showLogin() {
  state = undefined;
  shown = undefined;
  lockedPlan = undefined;
  selectedLocks.clear();
  get("signin").hidden = false;
  get("workspace").hidden = true;
  get("identity").hidden = true;
  for (const dialog of [get("details"), get("editor")]) if (dialog.open) dialog.close();
}

function personName(scenario, id) {
  return scenario.people.find((person) => person.id === id)?.name || id || "Unassigned";
}

function renderHistory() {
  const entries = state.plans.map((plan) => {
    const row = element("div", undefined, "history-item");
    row.append(action(`Plan #${plan.id}`, (event) => run(event.currentTarget, () => refresh(plan.id))));
    const label = plan.id === state.approved ? "Current approval" : plan.approved_at ? "Approved" : "Proposal";
    row.append(element("span", label, "pill"));
    return row;
  });
  get("history").replaceChildren(...(entries.length ? entries : [element("p", "No plans generated yet.")]));
}

function renderLocks(approved) {
  if (lockedPlan !== approved?.id) {
    selectedLocks.clear();
    lockedPlan = approved?.id;
  }
  const rows = Object.entries(approved?.result.assignments || {}).map(([code, person]) => {
    const role = approved.scenario.slots.find((slot) => slot.id === code);
    const label = element("label", undefined, "lock");
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.checked = selectedLocks.has(code);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selectedLocks.add(code);
      else selectedLocks.delete(code);
    });
    label.append(checkbox, element("span", `${role.name} · ${personName(approved.scenario, person)}`));
    return label;
  });
  get("locks").replaceChildren(...(rows.length ? rows : [element("p", "Approve a plan to make assignments lockable.")]));
}

function renderCandidates(slot) {
  const detail = get("details");
  const scenario = shown.scenario;
  const assigned = shown.result.assignments[slot.id];
  const candidates = shown.result.candidates[slot.id];
  get("detail-title").textContent = `${slot.name} · Candidate review`;
  const skillName = (code) => scenario.skills.find((skill) => skill.id === code).name;
  const readiness = {ready: "Ready", unavailable: "Unavailable", training_possible: "Training possible", training_shortfall: "Training shortfall"};
  const intro = element("p", `${slot.project} · priority ${slot.priority} · ${slot.demand} minutes per workday · ${slot.required ? "Required" : "Optional"}`);
  const rows = Object.entries(candidates).sort(([, a], [, b]) => b.fit - a.fit).map(([id, candidate]) => {
    const row = element("article", undefined, "candidate");
    const header = element("div", undefined, "section-head");
    header.append(element("h3", personName(scenario, id)), element("span",
      id === assigned ? "Assigned" : readiness[candidate.state], `pill ${candidate.state === "ready" ? "" : "warning"}`));
    row.append(header, element("p", `Fit score ${candidate.fit}/100`));
    if (candidate.unavailableDays.length) {
      row.append(element("p", `Insufficient availability on ${candidate.unavailableDays.join(", ")}.`));
    }
    if (candidate.training) {
      const path = candidate.training;
      row.append(element("p", `Mandatory gaps · ${candidate.missingSkills.map(skillName).join(", ")}`));
      const list = element("ul");
      for (const task of path.tasks) list.append(element("li", `${skillName(task.skill)} · level ${task.fromLevel} to ${task.targetLevel} · ${task.minutes} min`));
      row.append(list, element("p", path.readyOn ? `Estimated ready ${path.readyOn} with the study calendar.` :
        `${path.shortMinutes} additional study minutes needed before the slot starts.`));
    }
    return row;
  });
  const gap = shown.result.uncovered.find((entry) => entry.slot === slot.id);
  get("detail-content").replaceChildren(intro, ...(gap ? [element("p", gap.reason)] : []), ...rows);
  detail.showModal();
}

function renderPlan(plan) {
  const headings = plan ? [
    ["Required coverage", `${plan.result.scores.requiredCovered} / ${plan.scenario.slots.filter((slot) => slot.required).length}`, "Filled required roles"],
    ["Total fit", plan.result.scores.fit, `Greedy fit ${plan.result.greedy.scores.fit} · ${plan.result.greedy.scores.requiredCovered} required filled`],
    ["Uncovered roles", plan.result.uncovered.length, "Includes optional roles"],
    ["Disruptions", plan.result.scores.disruptions, `Move cost ${plan.scenario.moveCost} · net utility ${plan.result.scores.utility}`]
  ] : [
    ["Required roles", state.scenario.slots.filter((slot) => slot.required).length, "In current scenario"],
    ["People", state.scenario.people.length, "In planning roster"],
    ["Plans", state.plans.length, "Recent proposals and approvals"],
    ["Scenario revision", state.revision, `Planning date ${state.scenario.asOf}`]
  ];
  get("metrics").replaceChildren(...headings.map(([label, value, description]) => {
    const box = element("article", undefined, "metric");
    box.append(element("h2", label), element("b", value), element("p", description));
    return box;
  }));
  get("plan-summary").textContent = plan ?
    `Plan #${plan.id} · revision ${plan.scenario_revision} · ${plan.result.status === "optimal" ? "Optimal" : "Feasible within solve limit"}${plan.approved_by ? ` · approved by ${plan.approved_by}` : ""}` :
    "Generate a plan to review allocations and candidate readiness.";
  get("approve").hidden = !plan || state.role !== "manager" || plan.approved_at ||
    plan.scenario_revision !== state.revision || plan.parent_plan !== state.approved;
  const scenario = plan?.scenario || state.scenario;
  get("assignments").replaceChildren(...scenario.slots.map((slot) => {
    const row = element("tr");
    const role = element("td");
    role.append(plan ? action(slot.name, () => renderCandidates(slot)) : element("strong", slot.name),
      element("small", `${slot.project} · P${slot.priority}`));
    const id = plan?.result.assignments[slot.id];
    const assignee = element("td");
    assignee.append(id ? element("span", personName(scenario, id)) :
      element("span", plan ? "Uncovered" : "Pending solve", `pill ${plan ? "warning" : ""}`));
    if (plan?.locks[slot.id]) assignee.append(element("small", "Locked assignment"));
    row.append(role, element("td", `${slot.start} → ${slot.end}`), assignee,
      element("td", id ? String(plan.result.candidates[slot.id][id].fit) : "—"));
    return row;
  }));
  const changes = plan?.result.changes || [];
  const baseline = state.plans.find((entry) => entry.id === plan?.parent_plan);
  get("changes").replaceChildren(...(changes.length ? changes.map((change) => {
    const box = element("div", undefined, "change");
    const slot = scenario.slots.find((slot) => slot.id === change.slot);
    box.append(element("h3", slot?.name || change.slot),
      element("p", `${personName(scenario, change.before)} → ${personName(scenario, change.after)}`),
      element("p", change.reason));
    return box;
  }) : [element("p", baseline ? "No assignment changes." : "Changes appear after generating a plan.")]));
  get("notices").hidden = !plan?.notices.length;
  get("notice-list").replaceChildren(...(plan?.notices || []).map(({person, slots}) =>
    element("p", `${personName(scenario, person)} · ${slots.map((id) => scenario.slots.find((slot) => slot.id === id)?.name || id).join(", ")}`)
  ));
}

async function refresh(planId) {
  state = await api("/api/workspace");
  const id = planId ?? state.approved ?? state.plans[0]?.id;
  shown = id ? await api(`/api/plans/${id}`) : undefined;
  const approved = state.approved ? (id === state.approved ? shown : await api(`/api/plans/${state.approved}`)) : undefined;
  get("signin").hidden = true;
  get("workspace").hidden = false;
  get("identity").hidden = false;
  get("user").textContent = `${state.user} · ${state.role}`;
  get("baseline").textContent = `Scenario revision ${state.revision} · ${approved ? `Approved baseline #${approved.id}` : "Awaiting first approval"}`;
  renderPlan(shown);
  renderHistory();
  renderLocks(approved);
}

get("login").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  run(form.querySelector("button"), async () => {
    await api("/api/login", Object.fromEntries(new FormData(form)));
    form.reset();
    await refresh();
  }, "login-message");
});

get("signout").addEventListener("click", (event) => run(event.currentTarget, async () => {
  await api("/api/logout", {});
  showLogin();
}));

get("solve").addEventListener("click", (event) => run(event.currentTarget, async () => {
  status("message", "Solving staffing constraints…");
  const {id} = await api("/api/plans", {revision: state.revision, locks: [...selectedLocks]});
  await refresh(id);
  status("message", `Plan #${id} is ready for review.`);
}));

get("approve").addEventListener("click", (event) => run(event.currentTarget, async () => {
  const id = shown.id;
  await api(`/api/plans/${id}/approve`, {});
  await refresh(id);
  status("message", `Plan #${id} is the approved baseline.`);
}));

const scenarioText = get("revision").elements.scenario;
get("edit").addEventListener("click", () => {
  status("edit-message");
  scenarioText.value = JSON.stringify(state.scenario, null, 2);
  const form = get("availability");
  form.elements.person.replaceChildren(...state.scenario.people.map((person) => new Option(person.name, person.id)));
  form.elements.date.value = "";
  form.elements.date.min = state.scenario.asOf;
  get("editor").showModal();
});

get("availability").addEventListener("submit", (event) => {
  event.preventDefault();
  const {person, date} = Object.fromEntries(new FormData(event.currentTarget));
  try {
    const scenario = JSON.parse(scenarioText.value);
    const record = scenario.people.find((candidate) => candidate.id === person);
    record.availability[date] = 0;
    scenarioText.value = JSON.stringify(scenario, null, 2);
    status("edit-message", `Added an absence for ${record.name} on ${date}. Save to publish the revision.`);
  } catch {
    status("edit-message", "Use valid scenario JSON before adding an absence.", true);
  }
});

get("revision").addEventListener("submit", (event) => {
  event.preventDefault();
  run(event.currentTarget.querySelector("button"), async () => {
    const result = await api("/api/scenario", {revision: state.revision, scenario: JSON.parse(scenarioText.value)});
    get("editor").close();
    await refresh();
    status("message", `Scenario revision ${result.revision} saved.`);
  }, "edit-message");
});

refresh().catch((error) => {
  showLogin();
  if (error.http !== 401) status("login-message", error.message, true);
});
