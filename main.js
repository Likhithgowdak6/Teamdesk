"use strict";

const app = document.querySelector("#app");
const modal = document.querySelector("#modal");
const toast = document.querySelector("#toast");
const state = { data: null, page: "dashboard", actor: sessionStorage.getItem("teamdesk-actor") || "1", demoStaff: [], conversations: [], messages: [], chatWith: null, from: "", to: "",
  updateTab: "work", allUpdates: false };
const paths = {
  dashboard: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  attendance: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  tasks: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="m8 12 3 3 5-6"/>',
  projects: '<path d="M3 7a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  review: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  up: '<path d="M12 19V5m-6 6 6-6 6 6"/>',
  down: '<path d="M12 5v14m-6-6 6 6 6-6"/>',
  reminders: '<path d="M18 8a6 6 0 0 0-12 0c0 7-2 7-2 9h16c0-2-2-2-2-9m-8 12a2 2 0 0 0 4 0"/>',
  chat: '<path d="M20 11.5a8 8 0 0 1-8 8 9 9 0 0 1-3.8-.9L4 20l1.4-4.2A8 8 0 1 1 20 11.5Z"/><path d="M8.5 12h.1m3.4 0h.1m3.4 0h.1"/>',
  team: '<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v2m1-15a3 3 0 0 1 0 6m5 9v-2a4 4 0 0 0-3-3.8"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="m9 3-.6 2.3-2 1.2L4 6l-2 3.5 1.8 1.7v2L2 15l2 3.5 2.4-.5 2 1.2.6 2.3h4l.6-2.3 2-1.2 2.4.5 2-3.5-1.8-1.7v-2L20 9.5 18 6l-2.4.5-2-1.2L13 3z"/>',
  reports: '<path d="M4 20h16M7 16v-4m5 4V6m5 10V9"/>',
  documents: '<path d="M6 3h8l4 4v14H6zM14 3v5h4m-9 5h6m-6 4h6"/>',
  billing: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18m-13 5h3"/>',
  ledger: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 3v18m3-13h4m-4 5h4m-4 4h4"/>',
  arrow: '<path d="M5 12h14m-5-5 5 5-5 5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18"/>',
  download: '<path d="M12 3v12m-4-4 4 4 4-4M4 17v3h16v-3"/>',
  back: '<path d="M19 12H5m6 6-6-6 6-6"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  send: '<path d="m3 4 18 8-18 8 3-8zM6 12h15"/>',
  pause: '<path d="M9 5v14m6-14v14"/>',
  more: '<path d="M5 12h.1M12 12h.1M19 12h.1" stroke-width="3"/>',
  visit: '<path d="M12 21s7-6 7-11a7 7 0 0 0-14 0c0 5 7 11 7 11z"/><circle cx="12" cy="10" r="2.6"/>',
  phone: '<path d="M6 3h3l2 5-2.5 1.5a12 12 0 0 0 6 6L16 13l5 2v3a3 3 0 0 1-3 3A15 15 0 0 1 3 6a3 3 0 0 1 3-3z"/>',
  alert: '<path d="M12 4 2.8 20h18.4zM12 10v4.5m0 2.8v.1"/>',
};
const pages = {
  dashboard: "Overview", attendance: "Attendance", tasks: "Tasks", projects: "Projects", reminders: "Reminders",
  chat: "WhatsApp", reports: "Reports", team: "Team directory", settings: "Settings",
  documents: "Documents", ledger: "Ledger",
  billing: "Billing",
};
const reviewLabels = { pending: "Awaiting review", changes: "Changes requested" };
const historyLabels = { submitted: "Sent for review", approved: "Approved", changes: "Changes requested",
  reassigned: "Reassigned", edited: "Details updated", checklist: "Checklist" };
const statuses = ["assigned", "started", "paused", "completed"];
const transitions = { assigned: ["started", "completed"], started: ["paused", "completed"], paused: ["started", "completed"], completed: [] };
const zone = { timeZone: "Asia/Kolkata" };
const dayFormat = new Intl.DateTimeFormat("en-IN", { weekday: "long", day: "numeric", month: "long", ...zone });
const shortDay = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", ...zone });
const timeFormat = new Intl.DateTimeFormat("en-IN", { hour: "numeric", minute: "2-digit", ...zone });

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
}
function icon(name) {
  return `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">${paths[name]}</svg>`;
}
function initials(name) {
  return name.trim().split(/\s+/).slice(0, 2).map(word => Array.from(word)[0]).join("").toUpperCase();
}
function avatar(member) {
  return `<span class="avatar tone-${member.id % 6}" aria-hidden="true">${esc(initials(member.name))}</span>`;
}
function plural(count, word) { return `${count} ${word}${count === 1 ? "" : "s"}`; }
function badge(status) {
  return `<span class="badge ${esc(status.toLowerCase().replaceAll(" ", "-"))}">${esc(status)}</span>`;
}
function manager() { return state.data.actor.role !== "employee"; }
function owner() { return state.data.actor.role === "owner"; }
function day(value, format = shortDay) { return format.format(new Date(`${value}T12:00:00+05:30`)); }
function time(value) { return value ? timeFormat.format(new Date(value)) : "—"; }
/** A time on its own for today, with its date otherwise. */
function moment(value) { return value.startsWith(state.data.today) ? time(value) : deadline(value); }
function deadline(value) { return value ? `${shortDay.format(new Date(value))}, ${time(value)}` : "No deadline"; }
function duration(minutes) { return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`; }

let toastTimer;
function notify(message) {
  clearTimeout(toastTimer);
  toast.textContent = message;
  toast.hidden = false;
  toastTimer = setTimeout(() => { toast.hidden = true; }, 4800);
}
async function api(path, data) {
  const options = { headers: { "X-Demo-Actor": state.actor } };
  if (data !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const output = await response.json();
  if (!response.ok) throw Object.assign(new Error(output.error || "Request failed."), { status: response.status });
  return output;
}
function rangeQuery() { return new URLSearchParams({ from: state.from, to: state.to }); }
async function reload() {
  state.data = await api(`/api/workspace?${rangeQuery()}`);
  state.from ||= state.data.today;
  state.to ||= state.data.today;
  if (state.data.demo && manager()) state.demoStaff = state.data.staff;
}
function brand() {
  return '<a href="#dashboard" class="brand"><img src="/favicon.svg" alt=""><span><b>Teamdesk</b></span></a>';
}
function button(label, action, symbol, style = "") {
  return `<button type="button" class="button ${style}" data-action="${action}">${symbol ? icon(symbol) : ""}${label}</button>`;
}
function link(label, page) { return `<a class="button quiet" href="#${page}">${label}${icon("arrow")}</a>`; }
function header(title, intro, actions = "") {
  return `<header class="page-heading"><div><h1>${title}</h1><p>${intro}</p></div><div class="actions">${actions}</div></header>`;
}
function personCell(member) {
  return `<div class="person">${avatar(member)}<span><b>${esc(member.name)}</b><small>${esc(member.job)}</small></span></div>`;
}
function panel(title, body, action = "", caption = "") {
  return `<section class="panel"><div class="panel-head"><div><h2>${title}</h2>${caption ? `<p>${caption}</p>` : ""}</div>${action}</div>${body}</section>`;
}
function empty(message) { return `<p class="empty">${message}</p>`; }
function table(headers, rows, message = "There are no records to show.") {
  if (!rows.length) return empty(message);
  const headings = headers.map(head => `<th scope="col">${head}</th>`).join("");
  const body = rows.map(row => `<tr>${row.map(cell => `<td>${cell}</td>`).join("")}</tr>`).join("");
  return `<div class="table-scroll"><table><thead><tr>${headings}</tr></thead><tbody>${body}</tbody></table></div>`;
}
function metric(label, value, symbol, color) {
  return `<article class="metric"><span class="metric-icon ${color}">${icon(symbol)}</span><div><small>${label}</small><strong>${value}</strong></div></article>`;
}
function indiaMinutes() {
  const now = new Date(Date.now() + 330 * 60000);
  return now.getUTCHours() * 60 + now.getUTCMinutes();
}
const skies = { dawn: "#fdf0ec", day: "#e9f0ff", dusk: "#f5e9f7", night: "#e5e5f9" };
function setSky() {
  const hour = indiaMinutes() / 60;
  const sky = hour < 5 || hour >= 19.5 ? "night" : hour < 8 ? "dawn" : hour < 16.5 ? "day" : "dusk";
  if (document.documentElement.dataset.sky === sky) return;
  document.documentElement.dataset.sky = sky;
  document.querySelector('meta[name="theme-color"]').content = skies[sky];
}
/** The sun's position across today's office hours. */
function dayArc(start, end) {
  const minutes = value => value.split(":").reduce((hours, part) => Number(hours) * 60 + Number(part));
  const progress = (indiaMinutes() - minutes(start)) / Math.max(1, minutes(end) - minutes(start));
  const done = Math.min(1, Math.max(0, progress));
  const x = (120 - 106 * Math.cos(Math.PI * done)).toFixed(1);
  const y = (72 - 58 * Math.sin(Math.PI * done)).toFixed(1);
  const label = progress < 0 ? "not started" : progress >= 1 ? "finished" : `${Math.round(done * 100)}% complete`;
  return `<svg class="day-arc ${progress < 0 || progress >= 1 ? "off" : ""}" viewBox="0 0 240 96" role="img"
    aria-label="Working hours ${esc(start)} to ${esc(end)} IST, ${label}"><path d="M14 72A106 58 0 0 1 226 72"/>
    ${done ? `<path class="passed" d="M14 72A106 58 0 0 1 ${x} ${y}"/>` : ""}<circle cx="${x}" cy="${y}" r="8"/>
    <text x="4" y="94">${esc(start)}</text><text x="236" y="94" text-anchor="end">${esc(end)}</text></svg>`;
}
function overview() {
  const { actor, today_records: todayRecords, tasks, reminders, staff, today, settings } = state.data;
  const checkedIn = todayRecords.filter(record => record.status === "working").length;
  const onBreak = todayRecords.filter(record => record.status === "on break").length;
  const completed = tasks.filter(task => task.status === "completed").length;
  const todayStatus = new Map(todayRecords.map(row => [row.staff, row]));
  const leave = new Map(state.data.today_leave.map(row => [row.staff, row.kind]));
  const people = staff.map(member => {
    const row = todayStatus.get(member.id);
    return [personCell(member), badge(row ? row.status : leave.get(member.id) || "Not checked in"), row ? time(row.clock_in) : "-", row ? duration(row.worked_minutes) : "-"];
  });
  const activeTasks = byUrgency(tasks.filter(task => task.status !== "completed")).slice(0, 4);
  const taskList = activeTasks.length ? taskRows(activeTasks) : empty("You’re all caught up on tasks.");
  const visitsToday = todaysVisits().filter(visit => visit.stage !== "cancelled");
  const finished = visitsToday.filter(visit => ["finished", "leaving", "back", "home"].includes(visit.stage)).length;
  const intro = visitsToday.length ? `${plural(visitsToday.length, "client visit")} today, ${finished} finished. Here’s how the day is going.`
    : "Here’s today’s attendance and what’s still on the task board.";
  const upcoming = reminders.filter(item => !item.done).slice(0, 3);
  const reminderList = upcoming.length ? `<ul class="list">${upcoming.map(item => `<li><span class="metric-icon amber">${icon("reminders")}</span>
    <div><b>${esc(item.title)}</b><small>${deadline(item.due)}</small></div></li>`).join("")}</ul>` : empty("No reminders are scheduled.");
  return `<section class="hero"><div><span class="date-chip">${icon("calendar")}${day(today, dayFormat)} · IST</span>
    <h1>Welcome, ${esc(actor.name.split(/\s+/)[0])}</h1><p>${intro}</p>
    <div class="actions">${manager() ? button("Plan a visit", "new-visit", "visit") + button("Assign a task", "new-task", "plus") : link("Open my tasks", "tasks")}</div></div>
    <div class="hero-summary"><span class="label">${manager() ? "Workspace attendance" : "My attendance"}</span>
    <strong>${todayRecords.length} of ${staff.length} checked in</strong>${dayArc(settings.start, settings.end)}</div></section>
    ${manager() ? `${attentionPanel()}<div class="dashboard-grid today">${visitsPanel()}${updatesPanel()}</div>`
      : state.data.visits.length ? `<div class="activity-section">${visitsPanel()}</div>` : ""}
    <section class="metrics" aria-label="Daily metrics">${metric("Working now", checkedIn, "attendance", "green")}${metric("On break", onBreak, "pause", "amber")}
    ${metric("Open tasks", tasks.length - completed, "tasks", "")}${metric("Completed tasks", completed, "reports", "blue")}</section>
    <div class="dashboard-grid">${panel(manager() ? "Team attendance" : "Today’s attendance", table(["Team member", "Status", "Check-in", "Worked"], people), link("Attendance", "attendance"))}
    <div class="stack">${manager() ? reviewQueue() : ""}${panel("Open tasks", taskList, link("Task board", "tasks"))}${manager() ? panel("Upcoming reminders", reminderList, link("View", "reminders")) : ""}</div></div>
    <div class="activity-section">${panel("Recent activity", table(["Team member", "Activity", "When"],
      state.data.activity.map(item => [esc(item.name), esc(item.detail), deadline(item.at)]), "No activity yet."))}</div>`;
}

function todaysVisits() { return state.data.visits.filter(visit => visit.due.slice(0, 10) <= state.data.today); }
const visitMarks = [["reached", "Reached"], ["working", "Started"], ["finished", "Finished"], ["leaving", "Left"], ["back", "Back"]];
/** When each part of a visit happened. After a break the first start stays; after more work the earlier finish goes. */
function visitTrack(visit) {
  const times = {};
  let last = "Back";
  for (const { step, at } of visit.steps) {
    if (step === "reassigned") for (const name of Object.keys(times)) delete times[name];
    else if (step === "home") [times.back, last] = [at, "Home"];
    else if (step === "working") { times.working ||= at; delete times.finished; }
    else times[step] = at;
  }
  if (!times.reached && !times.working) return "";
  return `<ol class="track">${visitMarks.map(([name, label]) => `<li class="${times[name] ? "done" : ""}"><b>${times[name] ? time(times[name]) : "–"}</b>
    <small>${name === "back" ? last : label}</small></li>`).join("")}</ol>`;
}
/** The server writes times as WhatsApp messages do; here they match the rest of the page. */
function visitDetail(visit) { return esc(visit.detail || "").replace(/(\d) (AM|PM)\b/g, (_, digit, half) => `${digit} ${half.toLowerCase()}`); }
function visitBadge(visit) { return `<span class="badge ${visit.tone}">${esc(visit.label)}</span>`; }
function visitRow(visit) {
  return `<li class="visit"><div class="visit-head"><div><button type="button" class="visit-open" data-action="task-details" data-id="${visit.id}">${esc(visit.title)}</button>
    <small>${manager() ? `${esc(visit.assignee)} · ` : ""}${moment(visit.due)}</small></div>${visitBadge(visit)}</div>
    ${visit.detail ? `<p class="visit-detail">${visitDetail(visit)}</p>` : ""}${visitTrack(visit)}</li>`;
}
function visitsPanel() {
  const today = todaysVisits(), later = state.data.visits.filter(visit => visit.open && !today.includes(visit));
  const none = manager() ? "No client visits today. Plan one and Teamdesk asks the person at that time whether they’ve reached." : "You have no client visits today.";
  const more = later.length ? `<h3 class="list-title">Coming up</h3><ul class="visit-list">${later.slice(0, 5).map(visitRow).join("")}</ul>
    ${later.length > 5 ? `<p class="empty">${later.length - 5} more on the <a href="#tasks">task board</a></p>` : ""}` : "";
  return panel(manager() ? "Client visits today" : "My client visits", (today.length ? `<ul class="visit-list">${today.map(visitRow).join("")}</ul>` : empty(none)) + more,
    manager() ? button("Plan a visit", "new-visit", "plus") : "");
}

function callLink(staff, style = "") {
  const member = state.data.staff.find(person => person.id === staff);
  return member?.phone ? `<a class="button ${style}" href="tel:+${esc(String(member.phone).replace(/\D/g, ""))}">${icon("phone")}Call</a>` : "";
}
/** Only what someone should act on: silence, delays, stopped work and problems people wrote about. */
function attentionPanel() {
  const urgent = ["bad", "warn"];
  const visits = todaysVisits().filter(visit => urgent.includes(visit.tone)).sort((a, b) => urgent.indexOf(a.tone) - urgent.indexOf(b.tone)).map(visit => `<li><span class="metric-icon ${visit.tone === "bad" ? "red" : "amber"}">${icon("visit")}</span>
    <div><b>${esc(visit.assignee)}: ${esc(visit.label.toLowerCase())}</b><small>${esc(visit.title)} · ${moment(visit.due)}${visit.detail ? ` · ${visitDetail(visit)}` : ""}</small></div>
    <span class="row-actions">${callLink(visit.staff)}<button type="button" class="button" data-action="task-details" data-id="${visit.id}">Open</button></span></li>`);
  const problems = state.data.updates.work.filter(update => update.problem).map(update => `<li><span class="metric-icon amber">${icon("alert")}</span>
    <div><b>${esc(update.summary || update.body)}</b><small>${esc(update.name)} · ${moment(update.at)}${update.title ? ` · ${esc(update.title)}` : ""}</small></div>
    <span class="row-actions">${callLink(update.staff)}<button type="button" class="button" data-action="update-handled" data-id="${update.id}">Handled</button></span></li>`);
  const rows = [...visits, ...problems];
  return rows.length ? `<div class="activity-section">${panel("Needs your attention", `<ul class="list">${rows.join("")}</ul>`, `<span class="count">${rows.length}</span>`)}</div>` : "";
}

const updateTabs = { work: ["Work updates", "No work updates yet. What your team writes about work on WhatsApp appears here."],
  waiting: ["Not sorted", "Nothing to sort. Messages that might be about work wait here until someone decides."],
  other: ["Personal", "No personal messages. Greetings and small talk stay here, out of the work updates."] };
function updateRow(update, tab) {
  const sort = (label, value) => `<button type="button" class="button" data-action="update-sort" data-id="${update.id}" data-sort="${value}">${label}</button>`;
  const actions = { work: update.source === "task" ? "" : sort("Not work", "chat"), waiting: sort("Work update", "work") + sort("Personal", "chat"), other: sort("Work update", "work") }[tab];
  return `<li class="update"><div><p>${esc(update.summary || update.body)}</p>
    <small>${esc(update.name)} · ${moment(update.at)}${update.task ? ` · <button type="button" class="text-link" data-action="task-details" data-id="${update.task}">${esc(update.title)}</button>` : ""}</small>
    ${update.summary ? `<details data-key="said-${update.id}"><summary>Their message</summary><p>${esc(update.body)}</p></details>` : ""}</div>
    ${actions ? `<span class="row-actions">${actions}</span>` : ""}</li>`;
}
function updatesPanel() {
  const { updates, ai } = state.data, tab = state.updateTab, rows = updates[tab];
  const tabs = Object.entries(updateTabs).map(([id, [label]]) => `<button type="button" data-action="update-tab" data-id="${id}" ${id === tab ? 'aria-current="true"' : ""}>${label}${
    id === "waiting" && updates.waiting.length ? ` <span class="count">${updates.waiting.length}</span>` : ""}</button>`).join("");
  const shown = state.allUpdates ? rows : rows.slice(0, 6);
  const more = rows.length > shown.length ? `<p class="more-line">${button(`Show ${rows.length - shown.length} more`, "all-updates", null, "quiet")}</p>` : "";
  const caption = !ai ? "" : ai.trouble ? `${esc(ai.trouble)} <a href="#settings/ai">Open AI settings</a>` : ai.saved ? `Sorted and shortened by ${esc(ai.provider)}.`
    : 'Your team sorts these with a tap. <a href="#settings/ai">Add an AI key</a> to sort and shorten them automatically.';
  return panel("Messages from your team", `<div class="segmented" role="group" aria-label="Show">${tabs}</div>
    ${rows.length ? `<ul class="updates">${shown.map(update => updateRow(update, tab)).join("")}</ul>${more}` : empty(updateTabs[tab][1])}`, "", caption);
}

function exportButton(name, label = "Export CSV") { return button(label, `download-${name}`, "download"); }

function rangeForm() {
  return `<form class="filter-bar" id="range-form"><label class="field">From<input class="control" name="from" type="date" required value="${esc(state.from)}"></label>
    <label class="field">To<input class="control" name="to" type="date" required value="${esc(state.to)}"></label>
    <button class="button" type="submit">Apply dates</button></form>`;
}

function attendancePage() {
  const { my_shift: shift, staff, attendance } = state.data;
  const shiftActions = {
    working: button("Start break", "start-break", "pause") + button("Check out", "check-out", "arrow"),
    "on break": button("End break", "end-break", "attendance", "primary") + button("Check out", "check-out", "arrow"),
  };
  const actions = shift ? shiftActions[shift.status] || "" : button("Check in", "check-in", "attendance", "primary");
  const rows = attendance.map(record => {
    const member = staff.find(item => item.id === record.staff) || { ...record, id: record.staff };
    return [day(record.day), personCell(member), badge(record.status), time(record.clock_in),
      time(record.clock_out) + (record.auto ? " · Auto" : ""), duration(record.worked_minutes)];
  });
  const register = table(["Date", "Team member", "Status", "Check-in", "Check-out", "Worked"], rows, "No shifts match the selected dates.");
  const actionsForManager = manager() ? button("Record leave", "record-leave", "calendar") : "";
  return header("Attendance", "Manage shifts and review recorded working hours.", actionsForManager + exportButton("attendance"))
    + `<div class="stack">${panel("My shift", `<div class="panel-body toolbar">${badge(shift?.status || "Not checked in")}${actions}</div>`)}
    ${panel("Attendance register", rangeForm() + register)}</div>`;
}

const filterNames = ["project", "assignee", "status", "priority", "due", "due_from", "due_to"];
/** The view and filters live in the address, so links and the Back button return to the same list. */
function taskView() {
  const params = new URLSearchParams(location.hash.split("/")[1] || "");
  const view = params.get("view");
  return { view: view === "list" || (view === "workload" && manager()) ? view : "board",
    filters: Object.fromEntries(filterNames.map(name => [name, params.get(name) || ""])) };
}
function taskLink(view, filters) {
  const params = new URLSearchParams({ view });
  for (const name of filterNames) if (filters[name]) params.set(name, filters[name]);
  return `#tasks/${params}`;
}

/** The server applies the same rules to an export, in filter_tasks(). */
function matches(task, filters) {
  const { project, assignee, status, priority, due } = filters;
  if (project && (project === "none" ? task.project !== null : String(task.project) !== project)) return false;
  if (assignee && task.staff !== (assignee === "me" ? state.data.actor.id : Number(assignee))) return false;
  if (status === "open" ? task.status === "completed" : status === "review" ? task.group !== "review" : status && task.status !== status) return false;
  if (priority && task.priority !== priority) return false;
  if (due === "today" || due === "overdue") return task.group === due;
  if (due === "none") return !task.due;
  if (due === "week" || due === "dates") {
    const [from, to] = due === "week" ? [state.data.today, daysLater(6)] : [filters.due_from, filters.due_to];
    const date = task.due?.slice(0, 10);
    return Boolean(date) && (!from || date >= from) && (!to || date <= to);
  }
  return true;
}
function daysLater(count) {
  return new Date(Date.parse(`${state.data.today}T00:00:00Z`) + count * 86400000).toISOString().slice(0, 10);
}
/** Open work first, soonest deadline at the top; finished tasks last, newest first. */
function byUrgency(tasks) {
  const rank = task => task.status === "completed" ? "z" : task.due || "y";
  return [...tasks].sort((a, b) => rank(a).localeCompare(rank(b)) || b.id - a.id);
}

function taskMarks(task) {
  return (task.stage ? '<span class="badge visit-tag">Visit</span>' : "") + (reviewLabels[task.review] ? badge(reviewLabels[task.review]) : "")
    + (task.group === "overdue" ? badge("Overdue") : "")
    + (task.items ? `<span class="badge progress">${task.items_done} of ${task.items} done</span>` : "");
}
function taskRows(tasks) {
  return `<ul class="task-list">${tasks.map(task => `<li><button type="button" class="task-row" data-action="task-details" data-id="${task.id}">
    <span><b>${esc(task.title)}</b><small>#${task.id} · ${esc(task.assignee)}${task.project_name ? ` · ${esc(task.project_name)}` : ""}</small></span>
    <span class="task-due">${deadline(task.due)}</span>
    <span class="task-marks">${taskMarks(task)}${task.priority === "normal" ? "" : badge(task.priority)}${badge(task.stage_label || task.status)}</span></button></li>`).join("")}</ul>`;
}
function taskBoard(tasks) {
  return `<div class="board">${statuses.map(status => {
    const lane = tasks.filter(item => item.status === status);
    const cards = lane.map(task => `<button type="button" class="task-card" data-action="task-details" data-id="${task.id}">
      <small>#${task.id} · ${esc(task.assignee)}</small><strong>${esc(task.title)}</strong>
      <span class="task-marks">${task.stage ? badge(task.stage_label) : badge(task.priority)}${taskMarks(task)}</span>
      <small class="task-meta">${deadline(task.due)}${task.project_name ? `<br>${esc(task.project_name)}` : ""}</small></button>`).join("");
    return `<section class="lane"><h2>${status}<span>${lane.length}</span></h2>${cards}</section>`;
  }).join("")}</div>`;
}

function options(choices, selected) {
  return choices.map(([value, label]) => `<option value="${esc(value ?? "")}" ${String(value ?? "") === String(selected ?? "") ? "selected" : ""}>${esc(label)}</option>`).join("");
}
function select(label, name, choices, selected, extra = "") {
  return `<label class="field">${label}<select class="control" name="${name}" ${extra}>${options(choices, selected)}</select></label>`;
}
function projectLabel(project) { return project.client ? `${project.name} · ${project.client}` : project.name; }

function taskFilters(filters) {
  const named = new Map();
  for (const task of state.data.tasks) if (task.project) named.set(task.project, projectLabel({ name: task.project_name, client: task.client }));
  for (const project of state.data.projects) named.set(project.id, projectLabel(project) + (project.archived ? " (archived)" : ""));
  const people = [["", "Anyone"], ["me", "Me"], ...state.data.staff.filter(member => member.id !== state.data.actor.id).map(member => [member.id, member.name])];
  const dates = filters.due === "dates" ? `<label class="field">From<input class="control" type="date" name="due_from" value="${esc(filters.due_from)}"></label>
    <label class="field">To<input class="control" type="date" name="due_to" value="${esc(filters.due_to)}"></label>` : "";
  const active = filterNames.filter(name => filters[name]).length;
  return `<details class="filters" ${wide.matches || active ? "open" : ""}><summary>Filters${active ? ` · ${active} on` : ""}</summary><form id="task-filters">
    ${select("Project", "project", [["", "All projects"], ["none", "No project"], ...named], filters.project)}
    ${manager() ? select("Assigned to", "assignee", people, filters.assignee) : ""}
    ${select("Status", "status", [["", "Any status"], ["open", "Open"], ...statuses.map(status => [status, status[0].toUpperCase() + status.slice(1)]), ["review", "Awaiting review"]], filters.status)}
    ${select("Priority", "priority", [["", "Any priority"], ["high", "High"], ["normal", "Normal"], ["low", "Low"]], filters.priority)}
    ${select("Deadline", "due", [["", "Any deadline"], ["overdue", "Overdue"], ["today", "Due today"], ["week", "Next 7 days"], ["none", "No deadline"], ["dates", "Choose dates"]], filters.due)}
    ${dates}</form></details>`;
}

function quickFilters(view, filters) {
  const quick = [["My work", { assignee: "me", status: "open" }], ["Due today", { due: "today" }], ["Overdue", { due: "overdue" }], ["Awaiting review", { status: "review" }]];
  return quick.map(([label, wanted]) => {
    const on = Object.entries(wanted).every(([name, value]) => filters[name] === value);
    const applied = { ...filters, ...wanted };
    const cleared = { ...filters, ...Object.fromEntries(Object.keys(wanted).map(name => [name, ""])) };
    const count = state.data.tasks.filter(task => matches(task, applied)).length;
    return `<a class="chip" href="${esc(taskLink(view, on ? cleared : applied))}" ${on ? 'aria-current="true"' : ""}>${label}<span>${count}</span></a>`;
  }).join("");
}

function tasksPage() {
  const { view, filters } = taskView();
  const views = [["board", "Board"], ["list", "List"], ...(manager() ? [["workload", "Workload"]] : [])];
  const tabs = `<nav class="segmented" aria-label="Task views">${views.map(([id, label]) =>
    `<a href="${esc(taskLink(id, filters))}" ${id === view ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav>`;
  const heading = header("Tasks", "Open a task to update progress and see its history.",
    button("Export CSV", "export-tasks", "download") + (manager() ? button("Assign task", "new-task", "plus", "primary") : ""));
  if (view === "workload") return `${heading}<div class="task-tools">${tabs}</div>${workload()}`;
  const tasks = state.data.tasks.filter(task => matches(task, filters));
  const filtered = filterNames.some(name => filters[name]);
  const summary = filtered ? `<p class="result-line">Showing ${tasks.length} of ${plural(state.data.tasks.length, "task")}. <a href="${esc(taskLink(view, {}))}">Clear filters</a></p>` : "";
  const list = tasks.length ? taskRows(byUrgency(tasks)) : empty(filtered ? "No tasks match these filters." : "No tasks yet.");
  return `${heading}<div class="task-tools">${tabs}<div class="chips">${quickFilters(view, filters)}</div></div>
    ${taskFilters(filters)}${summary}${view === "list" ? `<section class="panel">${list}</section>` : taskBoard(tasks)}`;
}

function workload() {
  const columns = [["Open", { status: "open" }], ["Due today", { due: "today" }], ["Overdue", { due: "overdue" }], ["Awaiting review", { status: "review" }]];
  const people = state.data.staff.map(member => ({ member, counts: columns.map(([, filters]) =>
    state.data.tasks.filter(task => matches(task, { ...filters, assignee: String(member.id) })).length) }))
    .sort((a, b) => b.counts[2] - a.counts[2] || b.counts[0] - a.counts[0]);
  const rows = people.map(({ member, counts }) => [personCell(member), ...counts.map((count, index) => {
    const [label, filters] = columns[index];
    return count ? `<a class="count-link ${label === "Overdue" ? "late" : ""}" href="${esc(taskLink("list", { ...filters, assignee: member.id }))}"
      aria-label="${esc(`${label} for ${member.name}: ${count}. Show these tasks`)}">${count}</a>` : '<span class="none">0</span>';
  })]);
  const meanings = [["Open", "Every task that isn’t completed, including the ones in the other columns."],
    ["Due today", "The deadline is still ahead, later today (IST)."], ["Overdue", "The deadline has passed and the work hasn’t been sent for review."],
    ["Awaiting review", "The work is done and the reviewer hasn’t decided yet."]];
  return panel("Workload by person", table(["Team member", ...columns.map(([label]) => label)], rows)
    + `<dl class="meanings">${meanings.map(([label, meaning]) => `<div><dt>${label}</dt><dd>${meaning}</dd></div>`).join("")}</dl>`,
    "", "Select a number to see those tasks.");
}

function reviewQueue() {
  const waiting = state.data.tasks.filter(task => task.group === "review" && task.reviewer === state.data.actor.id);
  const rows = waiting.map(task => `<li><span class="metric-icon amber">${icon("review")}</span><div><b>${esc(task.title)}</b>
    <small>#${task.id} · from ${esc(task.assignee)}${task.items ? ` · ${task.items_done} of ${task.items} checklist items done` : ""}</small></div>
    <button type="button" class="button" data-action="task-details" data-id="${task.id}">Review</button></li>`).join("");
  return panel("Waiting for your review", rows ? `<ul class="list">${rows}</ul>` : empty("Nothing is waiting for you. Tasks you’re set to review appear here once they’re done."),
    waiting.length ? `<span class="count">${waiting.length}</span>` : "");
}

function projectsPage() {
  const { projects, templates } = state.data;
  const active = projects.filter(project => !project.archived), archived = projects.filter(project => project.archived);
  const row = project => `<li><span class="metric-icon">${icon("projects")}</span><div><b>${esc(project.name)}</b>
    <small>${project.client ? `${esc(project.client)} · ` : ""}${project.open} open of ${plural(project.tasks, "task")}</small></div>
    <span class="row-actions"><a class="button" href="${esc(taskLink("list", { project: project.id }))}" aria-label="Show tasks in ${esc(project.name)}">Tasks</a>
    ${project.archived ? `<button type="button" class="button" data-action="project-restore" data-id="${project.id}">Restore</button>`
      : `<button type="button" class="button" data-action="project-edit" data-id="${project.id}">Edit</button>
        <button type="button" class="button" data-action="project-archive" data-id="${project.id}">Archive</button>`}</span></li>`;
  const templateRow = item => `<li><span class="metric-icon blue">${icon("documents")}</span><div><b>${esc(item.name)}</b>
    <small>${esc(item.priority)} priority${item.checklist.length ? ` · ${plural(item.checklist.length, "checklist item")}` : ""}</small></div>
    <span class="row-actions"><button type="button" class="button" data-action="template-use" data-id="${item.id}">Use</button>
    <button type="button" class="button" data-action="template-edit" data-id="${item.id}">Edit</button>
    <button type="button" class="button" data-action="template-delete" data-id="${item.id}">Delete</button></span></li>`;
  return header("Projects", "Group work by project or client, and keep tasks you assign often as templates.",
    button("New template", "template-new", "plus") + button("New project", "project-new", "plus", "primary"))
    + `<div class="stack">${panel("Active projects", active.length ? `<ul class="list">${active.map(row).join("")}</ul>`
      : empty("No active projects. Tasks work without one, so add a project when you want to group them."))}
    ${archived.length ? `<details class="panel guide"><summary>Archived projects · ${archived.length}</summary><ul class="list">${archived.map(row).join("")}</ul></details>` : ""}
    ${panel("Task templates", templates.length ? `<ul class="list">${templates.map(templateRow).join("")}</ul>`
      : empty("No templates yet. Create one here, or open a task and choose Save as template."))}</div>`;
}

function remindersPage() {
  const { now, reminders } = state.data;
  const lines = reminders.map(item => `<li><span class="metric-icon amber">${icon("reminders")}</span><div>
    <b>${esc(item.title)}</b><small>${deadline(item.due)} IST</small></div>${badge(item.done ? "Completed" : item.due <= now ? "Due" : "Scheduled")}
    ${item.done ? "" : `<button type="button" class="button" data-action="reminder-done" data-id="${item.id}">Mark done</button>`}</li>`).join("");
  return header("Reminders", "Schedule personal follow-ups.", button("New reminder", "new-reminder", "plus", "primary"))
    + panel("My reminders", lines ? `<ul class="list">${lines}</ul>` : empty("You haven’t scheduled a reminder yet."));
}

function chatMessages() {
  return state.data.chats.map(entry => {
    const doc = entry.side === "bot" && owner() ? entry.body.match(/^Document #([0-9]+) ready:/) : null;
    const action = doc ? `<button type="button" class="button" data-action="download-document" data-id="${doc[1]}">Download PDF</button>` : "";
    return `<article class="bubble ${entry.side === "user" ? "user" : ""}">${esc(entry.body)}${action}<time datetime="${esc(entry.at)}">${deadline(entry.at)}</time></article>`;
  }).join("")
    || '<article class="bubble">Hi! Send “help” for attendance, tasks, and reporting commands.</article>';
}

function commandList() {
  const name = state.data.staff.find(item => item.role === "employee")?.name || state.data.actor.name;
  const task = state.data.tasks.find(item => item.staff === state.data.actor.id && item.status === "assigned");
  const commands = ["In", "Start break", "Back from break", "Out", "My tasks", "My agenda", "My attendance this week"];
  if (task) commands.push(`Task ${task.id} started`);
  if (manager()) commands.push(`Ask ${name} to review the handoff by 5 tomorrow`, "Team attendance this month",
    "Team agenda", "Daily summary", "Remind me to call the client at 10 tomorrow");
  if (owner()) commands.push("My documents", "Record received INR 2500 from Acme", "Ledger this month");
  return commands.map(command => `<button class="button" type="button" data-action="prefill" data-text="${esc(command)}">${esc(command)}</button>`).join("");
}

function phoneField(label) {
  return `<label class="field">${label}<span class="phone-input"><span class="phone-prefix">+91</span><input class="control"
    type="tel" name="phone" autocomplete="tel-national" inputmode="numeric" maxlength="14" placeholder="10-digit mobile number"
    aria-label="${label}, 10 digits after +91" required></span></label>`;
}

function formatPhone(value) {
  const digits = String(value).replace(/\D/g, "");
  return digits.length === 12 && digits.startsWith("91") ? `+91 ${digits.slice(2, 7)} ${digits.slice(7)}` : `+${digits}`;
}

function providerName(provider) {
  return provider === "openwa" ? "OpenWA" : "Meta Cloud API";
}

function chatPage() { return manager() && !location.hash.endsWith("/me") ? inboxPage() : ownChatPage(); }

function ownChatPage() {
  const { demo, whatsapp, actor } = state.data;
  const provider = providerName(state.data.whatsapp_provider);
  const mode = demo ? "Local chat simulator" : whatsapp ? `${provider} configured` : `${provider} setup required`;
  return header("WhatsApp", demo ? "Try the same text commands your team can use on WhatsApp." : "Your messages with Teamdesk.",
    manager() ? link("Team inbox", "chat") : "")
    + `<div class="split chat-layout"><section class="panel chat-panel"><header class="chat-top">${avatar(actor)}
    <div><h2>${esc(actor.name)}</h2><small>${mode}</small></div></header>
    <div class="messages" id="messages" role="log" aria-label="Conversation" data-latest="${state.data.chats.at(-1)?.id || 0}">${chatMessages()}</div>
    ${demo ? `<form class="chat-form" id="chat-form"><input class="control" name="message" aria-label="Message" placeholder="Send a message…" maxlength="1200" required>
    <button class="button primary" type="submit">${icon("send")} Send</button></form>` : ""}</section>
    ${demo ? panel("Try a command", `<div class="panel-body commands">${commandList()}</div>`) : panel("What you can send", liveGuide())}</div>`;
}

function inboxPage() {
  const intro = "Chat with your team. Messages from anyone outside the Team directory aren’t shown.";
  const heading = header("WhatsApp", intro, state.data.demo ? link("Try commands", "chat/me") : state.data.ai ? link(state.data.ai.saved ? "AI assistant" : "Add an AI key", "settings/ai") : "");
  if (!state.conversations.length) {
    return heading + panel("Team inbox", empty("Add a team member to start a conversation."),
      button("Add team member", "new-member", "plus", "primary"));
  }
  const opened = state.chatWith && location.hash.includes("/");
  return heading + `<section class="panel inbox ${opened ? "opened" : ""}">
    <nav class="conversations" id="conversations" aria-label="Conversations">${conversationList()}</nav>
    <div class="thread">${thread()}</div></section>
    <details class="panel guide"><summary>Commands your team can send</summary>${liveGuide()}</details>`;
}

function indiaDate() { return new Date(Date.now() + 330 * 60000).toISOString().slice(0, 10); }

function conversationList() {
  return state.conversations.map(row => {
    const when = !row.at ? "" : row.at.startsWith(indiaDate()) ? time(row.at) : shortDay.format(new Date(row.at));
    const preview = row.body ? `${row.side === "bot" ? "Sent: " : ""}${esc(row.body)}` : "No messages yet";
    return `<a class="conversation ${row.unread ? "unread" : ""}" href="#chat/${row.id}" data-staff="${row.id}"
      ${row.id === state.chatWith ? 'aria-current="true"' : ""}>${avatar(row)}<span><b>${esc(row.name)}</b><small>${preview}</small></span>
      <span class="when"><small>${when}</small>${row.unread ? `<span class="count">${row.unread}<span class="sr-only"> unread</span></span>` : ""}</span></a>`;
  }).join("");
}

function thread() {
  const member = state.conversations.find(row => row.id === state.chatWith);
  if (!member) return '<p class="thread-empty">Choose a team member to read and reply to their messages.</p>';
  const first = esc(member.name.split(/\s+/)[0]);
  const composer = state.data.whatsapp || state.data.demo
    ? `<form class="chat-form" id="message-form"><textarea class="control" name="message" rows="1" aria-label="Message to ${esc(member.name)}"
      placeholder="Message ${first}" maxlength="1200" required></textarea>
      <button class="button primary" type="submit">${icon("send")} Send</button></form>`
    : `<p class="help chat-form">${owner() ? 'Connect WhatsApp in <a href="#settings">Settings</a> to send messages.' : "Ask the workspace owner to connect WhatsApp."}</p>`;
  return `<header class="chat-top"><a class="button icon-only back" href="#chat" aria-label="Back to conversations">${icon("back")}</a>${avatar(member)}
    <div><h2>${esc(member.name)}</h2><small>${esc(formatPhone(member.phone))} · ${esc(member.job)}</small></div>
    <button type="button" class="button" data-action="new-task" data-id="${member.id}">Assign task</button></header>
    <div class="messages" id="messages" role="log" aria-label="Conversation with ${esc(member.name)}">${threadMessages()}</div>${composer}`;
}

const deliveryLabels = { pending: "Sending…", sending: "Sending…", accepted: "Sent", failed: "Not delivered",
  blocked: "Not delivered", uncertain: "Delivery not confirmed" };
function threadMessages() {
  const today = indiaDate();
  let shown = "";
  return state.messages.map(entry => {
    const date = entry.at.slice(0, 10);
    const divider = date === shown ? "" : `<p class="day-mark">${date === today ? "Today" : day(date)}</p>`;
    shown = date;
    const sent = entry.side === "bot";
    const label = sent ? `<small>${entry.sender ? esc(entry.sender) : "Automatic message"}</small>` : "";
    const status = sent && (deliveryLabels[entry.status] || (entry.channel === "notice" && !state.data.demo ? "Not sent to WhatsApp" : ""));
    const problem = status && !["Sent", "Sending…"].includes(status);
    const answers = entry.answers.length ? `<span class="answers" role="group" aria-label="Answers they can tap">${
      entry.answers.map(answer => `<span>${esc(answer)}</span>`).join("")}</span>` : "";
    return `${divider}<article class="bubble ${sent ? entry.sender ? "user" : "user auto" : ""}">${label}${esc(entry.body)}${answers}<time
      class="${problem ? "problem" : ""}" datetime="${esc(entry.at)}">${time(entry.at)}${status ? ` · ${status}` : ""}</time></article>`;
  }).join("") || `<p class="thread-empty">No messages yet. Send the first one below.</p>`;
}

function liveGuide() {
  const groups = [
    ["Attendance", ["In", "Out", "Break", "End break"]],
    ["Tasks", ["My agenda", "My tasks", "Task 12 start", "Task 12 pause", "Task 12 done", "Done", "Task 12", "Task 12 checklist", "Task 12 check 1", "Task 12 update"]],
    ["Client visits", ["My visits", "Visit 14", "Visit 14 on the way", "Visit 14 late 30", "Visit 14 reached", "Visit 14 start", "Visit 14 finished", "Visit 14 leaving", "Visit 14 back"]],
    ["Reminders", ["Remind me to call the client at 10 tomorrow", "Reminder 3 done", "Reminder 3 in 1 hour"]],
    ["Managers", ["Ask Rahul to send the stock report by 5 tomorrow", "Ask Rahul to visit Lakeview Hall at 9 pm today", "Team visits", "Reassign task 12 to Rahul", "Approve task 12",
      "Request changes on task 12: Attach the revised file", "Team agenda", "Team tasks", "Task report this week", "Daily summary", "Team attendance this month"]],
    ["Anyone", ["Menu", "Stop updates", "Start updates"]],
  ];
  const list = groups.map(([title, commands]) => `<div><b>${title}</b><p class="command-chips">${commands.map(command =>
    `<code>${esc(command)}</code>`).join(" ")}</p></div>`).join("");
  return `<div class="panel-body form-grid"><p class="help">Each person sends these as normal WhatsApp messages to the company's linked
    number, from the phone number saved for them in the Team directory. Teamdesk replies in the same chat. Messages sent from the linked
    phone itself, or from numbers not in the Team directory, are ignored.</p>
    <p class="help">Most messages come with answers to tap, such as Start or Done, so nobody has to type these. Anyone can send “menu” to
    see what they can do.</p>${list}</div>`;
}

function reportsPage() {
  const totals = state.data.attendance_totals;
  const rows = totals.map(person => [esc(person.name), person.present, person.half_day, person.short_leave,
    person.leave, person.absent, duration(person.worked_minutes), duration(person.average_minutes)]);
  const shifts = totals.reduce((count, person) => count + person.shifts, 0);
  const minutes = totals.reduce((total, person) => total + person.worked_minutes, 0);
  return header("Reports", "Review attendance totals by date and export workspace records.",
    exportButton("attendance-summary", "Attendance summary CSV") + exportButton("tasks", "Tasks CSV"))
    + panel("Attendance totals", rangeForm() + table(["Team member", "Present", "Half days", "Short leaves",
      "Leave", "Absent", "Worked", "Avg. per shift"], rows), "", `${shifts} recorded shifts · ${duration(minutes)} worked`);
}

function teamPage() {
  const rows = state.data.staff.map(member => [personCell(member), badge(member.role), esc(formatPhone(member.phone))]);
  const invite = state.config?.saas && owner() ? button("Invite to dashboard", "invite-member", "team") : "";
  const plan = state.data.plan;
  const caption = plan ? `${plan.name} plan · ${state.data.staff.length} of ${plan.seats} seats · ${plan.active ? "Renews or expires" : "Expired"} ${shortDay.format(new Date(plan.expires * 1000))}` : "";
  return header("Team directory", "Register team members by their WhatsApp number.", invite + button("Add team member", "new-member", "plus", "primary"))
    + panel("People", table(["Name", "Access", "WhatsApp number"], rows), "", esc(caption));
}

function documentsPage() {
  const rows = state.data.documents.map(doc => [esc(doc.title), deadline(doc.uploaded), `${Math.ceil(doc.size / 1024)} KB`,
    `<button class="button" type="button" data-action="download-document" data-id="${doc.id}">${icon("download")} Download</button>`]);
  return header("Documents", "Store PDFs and retrieve them through WhatsApp by name or number.", button("Upload PDF", "upload-document", "plus", "primary"))
    + panel("Saved documents", table(["Name", "Added", "Size", "Download"], rows, "No documents have been uploaded."));
}

function ledgerPage() {
  const ledger = state.data.ledger;
  const amount = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
  const rows = ledger.map(entry => [day(entry.day), badge(entry.direction), esc(entry.description), amount.format(entry.paise / 100)]);
  const received = ledger.filter(entry => entry.direction === "received").reduce((total, entry) => total + entry.paise, 0);
  const paid = ledger.filter(entry => entry.direction === "paid").reduce((total, entry) => total + entry.paise, 0);
  return header("Ledger", "Review confirmed payments and receipts recorded through WhatsApp.", exportButton("ledger"))
    + panel("Transactions", rangeForm() + table(["Date", "Direction", "Description", "Amount"], rows, "No entries in this date range."),
      "", `Received ${amount.format(received / 100)} · Paid ${amount.format(paid / 100)}`);
}
function billingPage() {
  const { plan, billing } = state.data;
  const date = shortDay.format(new Date(plan.expires * 1000));
  const label = plan.active ? "Access through" : "Expired";
  const status = `<div class="panel-body form-grid"><p>${badge(plan.name)} ${esc(label)} · ${date}</p>
    <p class="help">${plan.seats} team seats</p>
    ${billing.portal ? button("Manage subscription", "billing-portal", "billing") : ""}</div>`;
  const choices = billing.subscribed ? "" : billing.plans.map(name =>
    `<button class="button primary" type="button" data-action="billing-checkout" data-plan="${esc(name)}">
      View ${esc(name)} pricing and subscribe</button>`).join("");
  return header("Billing", "Review your plan and manage your subscription.")
    + panel("Current plan", status)
    + (choices ? `<div class="activity-section">${panel("Paid plans", `<div class="panel-body form-grid">${choices}</div>`)}</div>` : "");
}

function settingsPage() {
  const { settings, demo, whatsapp } = state.data;
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const checks = days.map((day, index) => `<label><input type="checkbox" name="weekly_off" value="${index}" ${settings.weekly_off.includes(index) ? "checked" : ""}>${day}</label>`).join("");
  const form = `<div class="panel-body"><form id="settings-form" class="form-grid">
    <label class="field">Workspace name<input class="control" name="organization" value="${esc(settings.organization)}" maxlength="70" required></label>
    <div class="two-fields"><label class="field">Start time (IST)<input class="control" type="time" name="start" value="${esc(settings.start)}" required></label>
    <label class="field">End time (IST)<input class="control" type="time" name="end" value="${esc(settings.end)}" required></label></div>
    <fieldset><legend>Weekly days off</legend><div class="checks">${checks}</div></fieldset>
    <label class="field">Holidays <small>One YYYY-MM-DD date per line</small><textarea class="control" name="holidays" rows="4">${esc(settings.holidays.join("\n"))}</textarea></label>
    <div class="checks"><label><input type="checkbox" name="auto_checkout" ${settings.auto_checkout ? "checked" : ""}>Automatically close shifts at the end time</label></div>
    <div class="checks"><label><input type="checkbox" name="daily_followups" ${settings.daily_followups ? "checked" : ""}>Prompt staff about open tasks without a daily update</label></div>
    <div class="checks"><label><input type="checkbox" name="daily_summary" ${settings.daily_summary ? "checked" : ""}>Send the owner a daily team summary at shift end</label></div>
    <p class="error" hidden></p><div><button type="submit" class="button primary">Save schedule</button></div></form></div>`;
  const provider = providerName(state.data.whatsapp_provider);
  const connection = whatsapp ? `${provider} is configured. Check delivery attempts on the WhatsApp page.`
    : demo ? "This workspace uses the local WhatsApp simulator." : `Set up ${provider} on the server to receive employee messages.`;
  const available = state.data.whatsapp_onboarding;
  const providerControl = available ? `<div class="form-grid"><div class="row-actions">
    ${available.meta ? button("Connect Meta Cloud", "provider-meta", "settings") : ""}
    ${available.openwa ? button("Connect OpenWA", "provider-openwa", "settings") : ""}</div>
    <div id="provider-status" class="form-grid" aria-live="polite"></div>
    ${!available.meta && !available.openwa ? '<p class="help">WhatsApp onboarding is not configured on this server.</p>' : ""}</div>` : "";
  return header("Settings", "Configure working hours, WhatsApp messages, and holidays.")
    + `<div class="split">${panel("Work schedule", form)}<div class="stack">
    ${panel("WhatsApp connection", `<div class="panel-body form-grid"><p class="help">${connection}</p>${providerControl}</div>`)}
    ${aiPanel()}${panel("Optional WhatsApp notices", noticesForm())}</div></div>`;
}

function aiPanel() {
  const { ai } = state.data;
  if (!ai) return "";
  const form = `<form id="ai-form" class="form-grid"><label class="field">API key<input class="control" type="password" name="key" autocomplete="off"
      spellcheck="false" maxlength="600" placeholder="Paste the whole key" required></label>
    ${select("Provider", "provider", [["", "Detect it from the key"], ...ai.providers.map(item => [item.id, item.name])], "")}
    <p class="error" role="alert" hidden></p><div><button type="submit" class="button primary">Check and save key</button></div></form>`;
  const use = `<ul class="plain-list"><li>Puts work updates on your dashboard in one short line, and keeps greetings and personal chat out</li>
    <li>Understands tasks and visits you ask for in your own words</li><li>Reads voice notes, if the provider can</li></ul>`;
  const shared = `<p class="help">What people write in their own words, and the titles of their open tasks, go to the company whose key you add. It charges you for use.
    Teamdesk sends at most 1,000 requests a day and never shows the key again.</p>`;
  const body = ai.saved ? `<p class="status-line"><span class="dot ${ai.trouble ? "" : "green"}"></span>${esc(ai.provider)} · key ending ${esc(ai.ending)}</p>
    ${ai.trouble ? `<p class="notice" role="alert">${esc(ai.trouble)}</p>` : ""}
    <p class="help">Model: ${esc(ai.model)}. ${ai.voice ? "It also reads voice notes." : "This provider can’t read voice notes. OpenAI, Grok, Groq, Gemini and Mistral can."}</p>${use}
    <details class="more"><summary>Use a different key</summary>${form}</details><div>${button("Remove key", "ai-remove", "close")}</div>${shared}`
    : `<p class="help">Paste a key from ChatGPT, Claude, Grok, Gemini or another provider in the list. With a key, Teamdesk:</p>${use}${form}${shared}`;
  return `<div id="ai">${panel("AI assistant", `<div class="panel-body form-grid">${body}</div>`)}</div>`;
}

function noticesForm() {
  const { settings, staff } = state.data;
  const managers = staff.filter(member => member.role !== "employee");
  const people = staff.map(member => `<label><input type="checkbox" name="recipients" value="${member.id}" ${member.alerts === "on" ? "checked" : ""}
    ${member.alerts === "off" ? "disabled" : ""}>${esc(member.name)}${member.alerts === "off" ? " (turned off by them)" : ""}</label>`).join("");
  return `<div class="panel-body"><form id="notices-form" class="form-grid">
    <p class="help">All of these are off until you turn them on, and only go to the people ticked below.</p>
    <div class="checks"><label><input type="checkbox" name="morning_agenda" ${settings.morning_agenda ? "checked" : ""}>Send each person a morning agenda on working days</label></div>
    <label class="field">Agenda time (IST)<input class="control" type="time" name="agenda_time" value="${esc(settings.agenda_time)}" required></label>
    ${select("Reminder before a deadline", "remind_before", [[0, "Off"], [15, "15 minutes before"], [30, "30 minutes before"], [60, "1 hour before"], [120, "2 hours before"], [1440, "1 day before"]], settings.remind_before)}
    ${select("Alert a manager when a task stays overdue", "escalate_after", [[0, "Off"], [1, "After 1 hour"], [4, "After 4 hours"], [24, "After 1 day"], [48, "After 2 days"]], settings.escalate_after)}
    ${select("If the task has no reviewer, alert", "escalate_to", [["", "Choose a manager"], ...managers.map(member => [member.id, member.name])], settings.escalate_to)}
    <p class="help">Overdue alerts are sent once per missed deadline, during working hours.</p>
    <fieldset><legend>People who agreed to these messages</legend><div class="checks">${people}</div></fieldset>
    <p class="help">Tick someone only after they agree. Anyone can send “Stop updates” on WhatsApp to stop all automatic messages.</p>
    <p class="error" hidden></p><div><button type="submit" class="button primary">Save notices</button></div></form></div>`;
}


const views = { dashboard: overview, attendance: attendancePage, tasks: tasksPage, projects: projectsPage, reminders: remindersPage,
  chat: chatPage, reports: reportsPage, team: teamPage, settings: settingsPage, documents: documentsPage, ledger: ledgerPage,
  billing: billingPage };

function pagesForActor() {
  return Object.keys(pages).filter(page => {
    if (page === "billing") return owner() && Boolean(state.data.billing);
    if (["settings", "documents", "ledger"].includes(page)) return owner();
    if (["reminders", "team", "projects"].includes(page)) return manager();
    return true;
  });
}

function scrollChat() {
  const chat = document.querySelector("#messages");
  if (chat) chat.scrollTop = chat.scrollHeight;
}
function unreadBadge() {
  const unread = state.data.unread;
  return `<span class="count" data-unread ${unread ? "" : "hidden"}>${unread}</span>`;
}
function render() {
  const data = state.data;
  const allowed = pagesForActor();
  const route = location.hash.slice(1).split("/")[0];
  state.page = allowed.includes(route) ? route : "dashboard";
  document.title = `${pages[state.page]} · Teamdesk`;
  const nav = allowed.map(id => `${id === "team" ? '<div class="nav-label secondary">Administration</div>' : ""}
    <a href="#${id}" ${state.page === id ? 'aria-current="page"' : ""}>${icon(id)}${pages[id]}${id === "chat" ? unreadBadge() : ""}</a>`).join("");
  const choices = state.demoStaff.map(member => `<option value="${member.id}" ${String(member.id) === state.actor ? "selected" : ""}>
    ${esc(member.name)} · ${esc(member.role)}</option>`).join("");
  const switcher = data.demo ? `<select class="control" id="actor-switch" aria-label="Switch demo account">${choices}</select>`
    : button("Sign out", "sign-out", "arrow");
  const connection = data.demo ? "Local simulator"
    : `${providerName(data.whatsapp_provider)} ${data.whatsapp ? "configured" : "setup required"}`;
  const tabs = ["dashboard", "attendance", "tasks", "chat"].map(id => `<a href="#${id}"
    ${state.page === id ? 'aria-current="page"' : ""}>${icon(id)}${id === "dashboard" ? "Home" : pages[id]}${id === "chat" ? unreadBadge() : ""}</a>`).join("");
  const elsewhere = !["dashboard", "attendance", "tasks", "chat"].includes(state.page);
  const filter = document.activeElement?.closest("#task-filters") && document.activeElement.name;
  app.innerHTML = `<div class="shell"><aside class="sidebar" id="sidebar">${brand()}
    <div class="workspace-mark"><span class="workspace-icon">${esc(initials(data.settings.organization))}</span><div>
    <b>${esc(data.settings.organization)}</b><small>${data.demo ? "Demo workspace" : "Workspace"}</small></div></div>
    <nav class="nav" aria-label="Workspace"><div class="nav-label">Workspace</div>${nav}</nav>
    <div class="side-foot"><span class="connection"><span class="dot ${data.whatsapp || data.demo ? "green" : ""}"></span>${connection}</span></div></aside>
    <main class="main"><header class="topbar"><a href="#dashboard" class="brand topbar-brand"><img src="/favicon.svg" alt=""><b>Teamdesk</b></a>
    <div class="breadcrumb"><span>Workspace /</span><b>${pages[state.page]}</b></div><div class="top-actions">${switcher}
    <div class="profile">${avatar(data.actor)}<div><b>${esc(data.actor.name)}</b><small>${esc(data.actor.role)}</small></div></div>
    </div></header><div class="content">${views[state.page]()}</div></main>
    <nav class="tabbar" aria-label="Main">${tabs}<button class="mobile-menu ${elsewhere ? "current" : ""}" type="button"
      data-action="toggle-menu" aria-controls="sidebar" aria-expanded="false">${icon("more")}More</button></nav></div>`;
  if (filter) document.querySelector(`#task-filters [name="${filter}"]`)?.focus();
  scrollChat();
}

function loginPage() {
  state.data = null;
  const mode = state.authMode || "login";
  const googleCreate = mode === "google-create";
  const creating = mode === "signup" || googleCreate;
  const label = creating ? "Create a workspace" : mode === "accept" ? "Accept an invitation" : "Sign in";
  const workspace = state.config?.saas && mode !== "accept"
    ? '<label class="field">Workspace ID<input class="control" name="slug" maxlength="48" required></label>' : "";
  const email = workspace && !googleCreate
    ? '<label class="field">Email<input class="control" name="email" type="email" autocomplete="username" required></label>' : "";
  const signup = creating ? `<label class="field">Company name<input class="control" name="company" maxlength="70" required></label>
    <label class="field">Your name<input class="control" name="name" maxlength="60" autocomplete="name" required></label>
    ${phoneField("Your WhatsApp number")}` : "";
  const invite = mode === "accept" ? '<label class="field">Invite code<input class="control" name="invite" required></label>' : "";
  const password = googleCreate ? "" : `<label class="field">Password<input class="control" name="password" type="password"
    autocomplete="${mode === "login" ? "current-password" : "new-password"}" required></label>`;
  const google = state.config?.google_signin && (mode === "login" || mode === "signup")
    ? '<a class="button google-signin" href="/connect/google"><img src="/google-g.png" width="20" height="20" alt="">Continue with Google</a>' : "";
  const googleError = mode === "login" && location.hash === "#google-error";
  const others = state.config?.saas ? `<div class="row-actions">
    ${mode !== "login" ? button("Sign in", "auth-login", null, "quiet") : ""}
    ${!creating && state.config.signup ? button("Create a workspace", "auth-signup", null, "quiet") : ""}
    ${mode !== "accept" && !googleCreate ? button("Accept an invitation", "auth-accept", null, "quiet") : ""}</div>` : "";
  app.innerHTML = `<main class="login"><section class="panel">${brand()}<h1>${label}</h1>
    ${googleError ? '<p class="error" role="alert">Google sign-in did not finish. Select Continue with Google to try again.</p>' : ""}
    ${google}<form id="login-form" class="form-grid">${workspace}${email}${signup}${invite}${password}
    <p class="error" role="alert" hidden></p><button class="button primary" type="submit">${label}</button></form>${others}
    <p class="legal-links"><a href="/privacy">Privacy policy</a></p></section></main>`;
}

const wide = window.matchMedia("(min-width: 801px)");
async function loadInbox() {
  const hash = location.hash;
  const [page, id] = hash.slice(1).split("/");
  let conversations = state.conversations, messages = [], chosen = null;
  if (page === "chat" && id !== "me" && manager()) {
    conversations = await api("/api/conversations");
    chosen = conversations.find(row => id ? String(row.id) === id : wide.matches);
    if (chosen) {
      messages = await api("/api/conversation", { staff: chosen.id });
      chosen.unread = 0;
    }
    if (location.hash !== hash || !state.data) return false;
    state.data.unread = totalUnread(conversations);
  }
  Object.assign(state, { conversations, messages, chatWith: chosen?.id ?? null });
  return true;
}
function totalUnread(conversations) { return conversations.reduce((total, row) => total + row.unread, 0); }

async function navigate() {
  if (!state.data || !await loadInbox()) return;
  const previous = state.page;
  render();
  if (state.page === "settings") void updateProviderStatus();
  if (state.page !== "tasks" || previous !== "tasks") window.scrollTo(0, 0);
  if (location.hash === "#settings/ai") document.querySelector("#ai")?.scrollIntoView();
}

function openDialog(title, body) {
  modal.innerHTML = `<header class="panel-head"><h2 id="dialog-title">${title}</h2>
    <button class="button icon-only" type="button" data-action="close-dialog" aria-label="Close">${icon("close")}</button></header>
    <div class="panel-body">${body}</div>`;
  if (!modal.open) modal.showModal();
}
function formDialog(title, id, fields, label) {
  openDialog(title, `<form id="${id}" class="form-grid"><p class="dialog-error" hidden></p>${fields}
    <div class="dialog-actions">${button("Cancel", "close-dialog")}<button class="button primary" type="submit">${label}</button></div></form>`);
}
function itemRow(item = {}) {
  const control = (action, symbol, label) => `<button type="button" class="button icon-only" data-action="${action}" aria-label="${label}">${icon(symbol)}</button>`;
  return `<li class="item-row" ${item.id ? `data-item="${item.id}"` : ""}><input class="control" aria-label="Checklist item" maxlength="200" value="${esc(item.title)}">
    ${control("item-up", "up", "Move up")}${control("item-down", "down", "Move down")}${control("item-remove", "close", "Remove item")}</li>`;
}
function checklistEditor(items = []) {
  return `<fieldset class="items"><legend>Checklist</legend><ol class="item-rows">${items.map(itemRow).join("")}</ol>
    ${button("Add item", "item-add", "plus")}</fieldset>`;
}
function readItems(form) {
  return [...form.querySelectorAll(".item-row")].map(row => ({ id: row.dataset.item ? Number(row.dataset.item) : null, title: row.querySelector("input").value.trim() }))
    .filter(item => item.title);
}
function instructionsField(value) {
  return `<label class="field">Instructions<textarea class="control" name="description" rows="3" maxlength="2000">${esc(value)}</textarea></label>`;
}
function priorityField(value = "normal") {
  return select("Priority", "priority", [["normal", "Normal"], ["high", "High"], ["low", "Low"]], value);
}
/** Fields shared by assigning and editing. A task that is already in an archived project can stay in it. */
function sharedTaskFields(task = {}) {
  const projects = state.data.projects.filter(project => !project.archived || project.id === task.project).map(project => [project.id, projectLabel(project)]);
  const reviewers = state.data.staff.filter(member => member.role !== "employee" && member.id !== task.staff).map(member => [member.id, member.name]);
  return { project: select("Project", "project", [["", "No project"], ...projects], task.project),
    due: `<label class="field">Due (IST)<input class="control" name="due" type="datetime-local" value="${esc(task.due?.slice(0, 16))}"></label>`,
    reviewer: select("Review before it’s complete", "reviewer", [["", "No review needed"], ...reviewers.map(([id, name]) => [id, `Reviewed by ${name}`])], task.reviewer) };
}
function taskForm(assignee, template) {
  const people = [["", "Choose a team member"], ...state.data.staff.map(member => [member.id, member.name])];
  const fields = sharedTaskFields();
  const templates = state.data.templates.length ? select("Start from a template", "template", [["", "Blank task"], ...state.data.templates.map(item => [item.id, item.name])], template?.id, 'id="template-choice"') : "";
  formDialog("Assign a task", "task-form", `<input type="hidden" name="request" value="${requestId()}">${templates}
    <label class="field">Task name<input class="control" name="title" maxlength="150" value="${esc(template?.title)}" autofocus required></label>
    ${select("Assign to", "staff", people, assignee || "", "required")}
    <div class="two-fields">${fields.due}${priorityField(template?.priority)}</div>
    <div class="two-fields">${fields.project}${select("Repeat", "repeat", [["", "Never"], ["daily", "Daily"], ["weekly", "Weekly"], ["monthly", "Monthly"]], "")}</div>
    <details class="more" ${template ? "open" : ""}><summary>Instructions, checklist and review</summary><div class="form-grid">
    ${instructionsField(template?.description)}${checklistEditor(template?.checklist.map(title => ({ title })))}${fields.reviewer}</div></details>`, "Assign task");
}
function visitForm(assignee) {
  const people = [["", "Choose a team member"], ...state.data.staff.map(member => [member.id, member.name])];
  const fields = sharedTaskFields();
  const clients = [...new Set(state.data.projects.map(project => project.client).filter(Boolean))];
  formDialog("Plan a client visit", "visit-form", `<input type="hidden" name="request" value="${requestId()}">
    <label class="field">Client or place<input class="control" name="title" maxlength="150" list="visit-clients" autofocus required></label>
    <datalist id="visit-clients">${clients.map(client => `<option value="${esc(client)}"></option>`).join("")}</datalist>
    ${select("Who is going", "staff", people, assignee || "", "required")}
    <label class="field">When they should reach (IST)<input class="control" name="due" type="datetime-local" min="${esc(state.data.now.slice(0, 16))}" required></label>
    ${placeField()}
    <label class="field">What to do there (optional)<textarea class="control" name="description" rows="2" maxlength="2000"></textarea></label>
    <details class="more"><summary>Repeat, project and review</summary><div class="form-grid">
    <div class="two-fields">${select("Repeat", "repeat", [["", "Never"], ["daily", "Daily"], ["weekly", "Weekly"], ["monthly", "Monthly"]], "")}${fields.project}</div>${fields.reviewer}</div></details>
    <p class="help">They get this on WhatsApp now. At that time Teamdesk asks whether they’ve reached, and asks again if there’s no answer.</p>`, "Plan visit");
}
function placeField(value) {
  return `<label class="field">Address or map link (optional)<input class="control" name="place" maxlength="500" value="${esc(value)}"></label>`;
}
/** Sent with a new task, so tapping twice or retrying on a poor connection can't create it twice. */
function requestId() { return Array.from(crypto.getRandomValues(new Uint32Array(4)), part => part.toString(36)).join("-"); }

function editTaskForm(task) {
  const fields = sharedTaskFields(task);
  const repeats = task.repeating ? '<p class="help">Future repeats copy these details. Their schedule stays the same.</p>' : "";
  formDialog(`Edit ${task.stage ? "visit" : "task"} #${task.id}`, "task-edit-form", `<input type="hidden" name="id" value="${task.id}">
    <input type="hidden" name="known" value="${esc(JSON.stringify(task.checklist.map(item => item.id)))}">
    <label class="field">${task.stage ? "Client or place" : "Task name"}<input class="control" name="title" maxlength="150" value="${esc(task.title)}" required></label>
    <div class="two-fields">${task.stage ? fields.due.replace("Due (IST)", "When they should reach (IST)") : fields.due}${priorityField(task.priority)}</div>${task.stage ? placeField(task.place) : ""}${fields.project}
    ${instructionsField(task.description)}${checklistEditor(task.checklist)}${fields.reviewer}${repeats}`, "Save changes");
}
function reassignForm(task) {
  const people = state.data.staff.filter(member => member.id !== task.staff && member.id !== task.reviewer).map(member => [member.id, member.name]);
  const notes = [`${esc(task.assignee)}’s recorded time and updates stay on the task.`, task.status === "started" ? "The timer stops until the new person starts." : "",
    task.repeating ? "Future repeats go to the new person too." : ""];
  formDialog(task.stage ? `Give visit #${task.id} to someone else` : `Reassign task #${task.id}`, "reassign-form", `<input type="hidden" name="id" value="${task.id}"><input type="hidden" name="from" value="${task.staff}">
    <p class="help">${esc(task.title)}</p>${select("Give it to", "staff", [["", "Choose a team member"], ...people], "", "required")}
    <p class="help">${notes.filter(Boolean).join(" ")}</p>`, "Reassign");
}
function changesForm(task) {
  formDialog("Request changes", "changes-form", `<input type="hidden" name="id" value="${task.id}"><input type="hidden" name="submission" value="${task.submission}">
    <p class="help">${esc(task.title)} goes back to ${esc(task.assignee)} with your note.</p>
    <label class="field">What needs to change<textarea class="control" name="note" rows="3" maxlength="500" autofocus required></textarea></label>`, "Request changes");
}
function projectForm(project = {}) {
  const clients = [...new Set(state.data.projects.map(item => item.client).filter(Boolean))];
  formDialog(project.id ? "Edit project" : "New project", "project-form", `<input type="hidden" name="id" value="${project.id ?? ""}">
    <label class="field">Project name<input class="control" name="name" maxlength="80" value="${esc(project.name)}" autofocus required></label>
    <label class="field">Client (optional)<input class="control" name="client" maxlength="80" value="${esc(project.client)}" list="clients"></label>
    <datalist id="clients">${clients.map(client => `<option value="${esc(client)}"></option>`).join("")}</datalist>`, project.id ? "Save project" : "Create project");
}
function archiveDialog(project) {
  const repeating = project.repeating ? ` Its ${plural(project.repeating, "repeating task")} will carry on, without a project.` : "";
  openDialog(`Archive ${esc(project.name)}?`, `<div class="form-grid"><p class="help">Its ${plural(project.tasks, "task")} and their history stay where they are.
    New tasks can’t be added to it.${repeating} You can restore it at any time.</p><div class="dialog-actions">${button("Cancel", "close-dialog")}
    <button type="button" class="button primary" data-action="project-archive-now" data-id="${project.id}">Archive project</button></div></div>`);
}
function templateForm(template = {}) {
  formDialog(template.id ? "Edit template" : "New template", "template-form", `<input type="hidden" name="id" value="${template.id ?? ""}">
    <label class="field">Template name<input class="control" name="name" maxlength="80" value="${esc(template.name)}" autofocus required></label>
    <label class="field">Task name<input class="control" name="title" maxlength="150" value="${esc(template.title)}" required></label>
    ${instructionsField(template.description)}${priorityField(template.priority)}${checklistEditor((template.checklist || []).map(title => ({ title })))}`, "Save template");
}
function deleteTemplateDialog(template) {
  openDialog(`Delete ${esc(template.name)}?`, `<div class="form-grid"><p class="help">Tasks already made from this template don’t change.</p>
    <div class="dialog-actions">${button("Cancel", "close-dialog")}<button type="button" class="button primary" data-action="template-delete-now"
      data-id="${template.id}">Delete template</button></div></div>`);
}
function leaveForm() {
  const people = state.data.staff.map(member => `<option value="${member.id}">${esc(member.name)}</option>`).join("");
  formDialog("Record attendance classification", "leave-form", `<label class="field">Team member<select class="control" name="staff" required>${people}</select></label>
    <label class="field">Date<input class="control" type="date" name="day" value="${esc(state.data.today)}" required></label>
    <label class="field">Classification<select class="control" name="kind"><option value="leave">Leave</option>
    <option value="half day">Half day</option><option value="short leave">Short leave</option>
    <option value="clear">Clear classification</option></select></label>`, "Save");
}
function documentForm() {
  formDialog("Upload PDF", "document-form", `<label class="field">Document name<input class="control" name="title"
    placeholder="GST certificate" maxlength="100" required></label>
    <label class="field">PDF up to 4 MB<input class="control" type="file" name="file" accept="application/pdf,.pdf" required></label>`, "Save PDF");
}
function reminderForm() {
  formDialog("New reminder", "reminder-form", `<label class="field">Remind me to<input class="control" name="title" maxlength="150" autofocus required></label>
    <label class="field">When (IST)<input class="control" name="due" type="datetime-local" required></label>`, "Set reminder");
}
function teamForm() {
  formDialog("Add a team member", "staff-form", `<label class="field">Full name<input class="control" name="name" maxlength="60" autofocus required></label>
    ${phoneField("WhatsApp number")}
    <label class="field">Job title<input class="control" name="job" maxlength="60"></label>
    <label class="field">Access<select class="control" name="role"><option value="employee">Employee</option>${owner()
      ? '<option value="manager">Manager</option>' : ""}</select></label>`, "Add team member");
}
function inviteForm() {
  const people = state.data.staff.filter(person => person.role !== "owner").map(person =>
    `<option value="${person.id}">${esc(person.name)}</option>`).join("");
  formDialog("Invite to the dashboard", "invite-form", `<label class="field">Team member<select class="control" name="staff" required>
    <option value="">Select a registered team member</option>${people}</select></label>
    <label class="field">Email<input class="control" name="email" type="email" maxlength="254" required></label>`, "Create invite");
}

function liveStatus(live) {
  if (live.status === "unreachable") return '<p class="notice">Teamdesk cannot reach the OpenWA gateway right now. It will retry automatically.</p>';
  if (live.status !== "ready") {
    return `<p class="status-line"><span class="dot"></span>WhatsApp is not connected (${esc(live.status.replaceAll("_", " "))}). Click Connect OpenWA and scan the code to link the company phone.</p>`;
  }
  const number = live.phone ? ` · ${esc(formatPhone(live.phone))}` : "";
  const clash = live.phone && state.data.staff.find(person => String(person.phone).replace(/\D/g, "") === live.phone);
  const warning = clash ? `<p class="notice">This number is also registered to ${esc(clash.name)} in the Team directory.
    WhatsApp treats messages sent from the linked phone as the company's own, so Teamdesk ignores them and ${esc(clash.name)}
    cannot send commands. Link a separate company number, or give ${esc(clash.name)} a different number.</p>` : "";
  return `<p class="status-line"><span class="dot green"></span>WhatsApp connected${number}</p>
    <p class="help">Team members message this number from their registered phones. See the WhatsApp page for the commands.</p>${warning}`;
}

async function updateProviderStatus() {
  const panel = document.querySelector("#provider-status");
  if (!panel || document.hidden) return;
  let result;
  try { result = await api("/api/whatsapp/connect/status"); } catch { return; }
  if (!panel.isConnected) return;
  if (result.connected !== state.data.whatsapp || result.provider !== state.data.whatsapp_provider) {
    await refresh();
    return;
  }
  const current = JSON.stringify([result.status, result.qr_version, result.numbers, result.live]);
  if (panel.dataset.state === current) return;
  panel.dataset.state = current;
  if (result.numbers.length) {
    panel.innerHTML = `<form id="provider-number" class="form-grid"><label class="field">Choose your Meta WhatsApp number
      <select name="id" class="control" required>${result.numbers.map(row =>
        `<option value="${esc(row.id)}">${esc(row.label)}</option>`).join("")}</select></label>
      <p class="error" hidden></p><div><button class="button primary" type="submit">Connect this number</button></div></form>`;
  } else if (result.status === "qr_ready") {
    panel.innerHTML = `<p class="help">In WhatsApp, open Linked devices and scan this code.</p>
      <img width="200" height="200" alt="Scan this WhatsApp pairing code"
           src="/api/whatsapp/connect/qr?version=${esc(result.qr_version || "initial")}">`;
  } else if (!result.status && result.live) {
    panel.innerHTML = liveStatus(result.live);
  } else {
    const statuses = {starting:"Starting OpenWA…", initializing:"Starting OpenWA…", authenticating:"Pairing your phone…",
      failed:"Pairing failed. Click Connect OpenWA to retry.", disconnected:"OpenWA disconnected. Click Connect OpenWA to reconnect.",
      action_required:"OpenWA needs attention. Click Connect OpenWA to retry."};
    panel.textContent = statuses[result.status] || "";
  }
}
const taskButton = (label, action, task, extra = "", style = "") =>
  `<button type="button" class="button ${style}" data-action="${action}" data-id="${task.id}" ${extra}>${label}</button>`;

function reviewSection(task) {
  if (task.review === "changes") {
    const request = task.history.filter(event => event.kind === "changes").pop();
    return `<p class="notice"><b>${esc(request.name)} asked for changes:</b> ${esc(request.note)}</p>`;
  }
  if (task.review !== "pending") return "";
  if (task.reviewer !== state.data.actor.id) return `<p class="notice">Waiting for ${esc(task.reviewer_name)} to review this.</p>`;
  return `<div class="notice review-box"><b>${esc(task.assignee)}’s work is ready for you to review.</b><div class="row-actions">
    ${taskButton("Approve", "review-approve", task, `data-submission="${task.submission}"`, "primary")}${taskButton("Request changes", "review-changes", task)}</div></div>`;
}
function checklistSection(task) {
  if (!task.items) return "";
  const mine = task.staff === state.data.actor.id && task.status !== "completed";
  const rows = task.checklist.map(item => `<li><label><input type="checkbox" data-check="${item.id}" data-id="${task.id}" ${item.done ? "checked" : ""} ${mine ? "" : "disabled"}>
    <span>${esc(item.title)}${item.changed_by ? `<small>${item.done ? "Ticked" : "Unticked"} by ${esc(item.changed_by)}, ${deadline(item.changed_at)}</small>` : ""}</span></label></li>`).join("");
  return `<section><h3>Checklist · ${task.items_done} of ${task.items} done</h3><progress max="${task.items}" value="${task.items_done}" aria-label="Checklist progress"></progress>
    <ol class="checklist">${rows}</ol></section>`;
}
function placeLink(place) {
  return /^https:\/\/\S+$/.test(place) ? `<a href="${esc(place)}" target="_blank" rel="noopener noreferrer">Open map</a>` : esc(place);
}
function visitDialog(task) {
  const { visit } = task, mine = visit.staff === state.data.actor.id;
  const steps = visit.steps.map(item => `<li class="${item.step === "update" ? "minor" : ""}"><b>${esc(item.label)}</b>
    <small>${deadline(item.at)}${item.by ? ` · recorded by ${esc(item.by)}` : ""}</small>${item.note ? `<p class="help">${esc(item.note)}</p>` : ""}</li>`).join("");
  const facts = [["Who", esc(visit.assignee)], ["Planned for", deadline(visit.due)], ["Now", visitBadge(visit) + (visit.detail ? ` <span class="fact-note">${visitDetail(visit)}</span>` : "")],
    task.worked_minutes && ["Time worked", duration(task.worked_minutes)], visit.place && ["Address", placeLink(visit.place)],
    task.project && ["Project", esc(projectLabel({ name: task.project_name, client: task.client }))], task.reviewer && ["Reviewer", esc(task.reviewer_name)],
    task.repeating && ["Repeats", `${esc(task.repeat)}, next ${deadline(task.next_due)}`]].filter(Boolean);
  const record = visit.next.length ? `<details class="more" ${mine ? "open" : ""}><summary>${mine ? "Record what happened" : `Record a step for ${esc(visit.assignee.split(/\s+/)[0])}`}</summary>
    <form id="visit-step" class="form-grid"><input type="hidden" name="id" value="${task.id}">
    ${select("Step", "step", visit.next.map(item => [item.step, item.label]), "")}
    <label class="field">When (IST) <small>Leave empty for right now</small><input class="control" name="time" type="datetime-local" max="${esc(state.data.now.slice(0, 16))}"></label>
    <label class="field">Reason or note (optional)<input class="control" name="note" maxlength="500"></label>
    <p class="dialog-error" hidden></p><div><button type="submit" class="button primary">Save step</button></div></form></details>` : "";
  const note = visit.open ? `<form id="task-note" class="form-grid"><input type="hidden" name="id" value="${task.id}">
    <label class="field">Add an update<textarea class="control" name="note" rows="2" required maxlength="500"></textarea></label>
    <p class="dialog-error" hidden></p><div><button type="submit" class="button">Save update</button></div></form>` : "";
  const editable = visit.open && task.status !== "completed" && task.review !== "pending";
  const tools = manager() ? (editable ? taskButton("Edit", "task-edit", task) + taskButton("Give to someone else", "task-reassign", task) : "")
    + (visit.cancellable ? taskButton("Cancel visit", "visit-cancel", task) : "") + (task.repeating ? taskButton("Stop repeating", "stop-repeat", task) : "") : "";
  openDialog(esc(visit.title), `<div class="form-grid"><div class="visit-line"><p class="help">Visit #${task.id}</p>${manager() && !mine && visit.open ? callLink(visit.staff) : ""}</div>${reviewSection(task)}
    <dl class="facts">${facts.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join("")}</dl>
    ${task.description ? `<p class="instructions">${esc(task.description)}</p>` : ""}${checklistSection(task)}
    <section><h3 class="dialog-heading">What happened</h3>${steps ? `<ol class="history">${steps}</ol>` : `<p class="help">Nothing yet. Each step they tap on WhatsApp appears here with its time.</p>`}</section>
    ${record}${note}${tools ? `<div class="task-manage">${tools}</div>` : ""}</div>`);
  return task;
}
function cancelVisitDialog(task) {
  openDialog(`Cancel ${esc(task.title)}?`, `<div class="form-grid"><p class="help">${esc(task.assignee)} gets a WhatsApp message that they don’t need to go.${task.repeating ? " Later repeats of this visit stay planned." : ""}</p>
    <div class="dialog-actions">${button("Keep visit", "close-dialog")}${taskButton("Cancel visit", "visit-cancel-now", task, "", "primary")}</div></div>`);
}
async function taskDetails(id) {
  const task = await api(`/api/task?id=${id}`);
  if (task.visit) return visitDialog(task);
  const open = task.status !== "completed", pending = task.review === "pending";
  const history = task.history.map(event => `<li>${badge(historyLabels[event.kind] || (event.note ? "Progress update" : event.status))}
    <small>${esc(event.name)} · ${deadline(event.at)}</small>${event.note ? `<p class="help">${esc(event.note)}</p>` : ""}</li>`).join("");
  const labels = { started: "Start task", paused: "Pause task", completed: task.reviewer ? "Send for review" : "Mark complete" };
  const actions = pending ? "" : transitions[task.status].map(status =>
    taskButton(labels[status], "task-status", task, `data-status="${status}"`, status === "completed" ? "primary" : "")).join("");
  const tools = manager() ? (open ? taskButton("Edit", "task-edit", task) : "") + (open && !pending ? taskButton("Reassign", "task-reassign", task) : "")
    + taskButton("Save as template", "task-template", task) + (task.repeating ? taskButton("Stop repeating", "stop-repeat", task) : "") : "";
  const note = open ? `<form id="task-note" class="form-grid">
    <input type="hidden" name="id" value="${id}"><label class="field">Progress update<textarea class="control" name="note" rows="2" required maxlength="500"></textarea></label>
    <p class="dialog-error" hidden></p><div><button type="submit" class="button">Save update</button></div></form>` : "";
  const facts = [["Assigned to", esc(task.assignee)], ["Deadline", deadline(task.due)], ["Status", badge(task.status) + (task.priority === "normal" ? "" : badge(task.priority))],
    ["Active time", duration(task.worked_minutes)],
    task.project && ["Project", esc(projectLabel({ name: task.project_name, client: task.client }))], task.reviewer && ["Reviewer", esc(task.reviewer_name)],
    task.repeating && ["Repeats", `${esc(task.repeat)}, next ${deadline(task.next_due)}`]].filter(Boolean);
  openDialog(esc(task.title), `<div class="form-grid"><p class="help">Task #${id}</p>${reviewSection(task)}
    <dl class="facts">${facts.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join("")}</dl>
    ${task.description ? `<p class="instructions">${esc(task.description)}</p>` : ""}${checklistSection(task)}
    ${actions ? `<div class="dialog-actions">${actions}</div>` : ""}${note}
    <details class="more" ${task.history.length < 7 ? "open" : ""}><summary>Status history · ${task.history.length}</summary><ol class="history">${history}</ol></details>
    ${tools ? `<div class="task-manage">${tools}</div>` : ""}</div>`);
  return task;
}
async function tickItem(box) {
  const { id, check } = box.dataset;
  box.disabled = true;
  try {
    await api("/api/task-check", { id: Number(id), item: Number(check), done: box.checked });
  } catch (error) {
    notify(error.message);
  }
  const { scrollTop } = modal;
  await refresh();
  if (!modal.open) return;
  await taskDetails(Number(id));
  modal.scrollTop = scrollTop;
  modal.querySelector(`[data-check="${check}"]`)?.focus({ preventScroll: true });
}
async function refresh() { await reload(); render(); }

async function downloadFile(path, name) {
  const response = await fetch(path, { headers: { "X-Demo-Actor": state.actor } });
  if (!response.ok) throw new Error("Couldn’t export the report.");
  // The Android app saves files itself; its web engine can't download a blob.
  if (navigator.userAgent.includes("TeamdeskApp/")) return location.assign(path);
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function readDocument(file) {
  if (!file?.size || file.size > 4 * 1024 * 1024) throw new Error("Choose a PDF up to 4 MB.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Couldn't read the PDF."));
    reader.readAsDataURL(file);
  });
}


const shiftActions = { "check-in": "check in", "check-out": "check out", "start-break": "start break", "end-break": "end break" };
const number = value => value ? Number(value) : null;
/** Turns a form's text into what the API expects, for forms with more than plain fields. */
const formValues = {
  "task-form": (values, form) => ({ ...values, template: undefined, project: number(values.project), reviewer: number(values.reviewer), checklist: readItems(form).map(item => item.title) }),
  "visit-form": values => ({ ...values, visit: true, project: number(values.project), reviewer: number(values.reviewer) }),
  "task-edit-form": (values, form) => ({ ...values, id: Number(values.id), known: JSON.parse(values.known), project: number(values.project), reviewer: number(values.reviewer), checklist: readItems(form) }),
  "reassign-form": values => ({ ...values, id: Number(values.id), from: Number(values.from) }),
  "changes-form": values => ({ ...values, id: Number(values.id), submission: Number(values.submission), decision: "changes" }),
  "project-form": values => ({ ...values, id: number(values.id) }),
  "template-form": (values, form) => ({ ...values, id: number(values.id), checklist: readItems(form).map(item => item.title) }),
  "notices-form": (values, form) => ({ ...values, morning_agenda: form.elements.morning_agenda.checked, remind_before: Number(values.remind_before),
    escalate_after: Number(values.escalate_after), escalate_to: number(values.escalate_to), recipients: new FormData(form).getAll("recipients").map(Number) }),
};
const formActions = {
  "visit-form": ["/api/tasks", "Visit planned."],
  "task-form": ["/api/tasks", "Task assigned."], "task-edit-form": ["/api/task-edit", "Changes saved."],
  "reassign-form": ["/api/task-reassign", "Task reassigned."], "changes-form": ["/api/task-review", "Changes requested."],
  "project-form": ["/api/projects", "Project saved."], "template-form": ["/api/templates", "Template saved."],
  "notices-form": ["/api/notices", "Notices saved."], "reminder-form": ["/api/reminders", "Reminder scheduled."],
  "staff-form": ["/api/staff", "Team member added."],
  "leave-form": ["/api/attendance-leave", "Attendance classification saved."],
};

function closeMenu(restoreFocus = false) {
  const shell = document.querySelector(".shell.menu-open");
  if (!shell) return;
  shell.classList.remove("menu-open");
  const toggle = shell.querySelector(".mobile-menu");
  toggle.setAttribute("aria-expanded", "false");
  if (restoreFocus) toggle.focus();
}

const taskDialogs = { "visit-cancel": cancelVisitDialog, "task-edit": editTaskForm, "task-reassign": reassignForm, "review-changes": changesForm,
  "task-template": task => templateForm({ name: task.title.slice(0, 80), title: task.title, description: task.description, priority: task.priority,
    checklist: task.checklist.map(item => item.title) }) };
const findProject = id => state.data.projects.find(project => project.id === id);
const findTemplate = id => state.data.templates.find(template => template.id === id);
const listDialogs = { "project-new": () => projectForm(), "project-edit": id => projectForm(findProject(id)), "project-archive": id => archiveDialog(findProject(id)),
  "template-new": () => templateForm(), "template-edit": id => templateForm(findTemplate(id)), "template-use": id => taskForm(null, findTemplate(id)),
  "template-delete": id => deleteTemplateDialog(findTemplate(id)) };

function editItems(field, action) {
  const row = field.closest(".item-row");
  if (action === "item-up") row.previousElementSibling?.before(row);
  else if (action === "item-down") row.nextElementSibling?.after(row);
  else if (action === "item-remove") row.remove();
  else return addItem(field.closest(".items").querySelector(".item-rows"));
  if (action !== "item-remove") field.focus();
}
function addItem(list, after = list.lastElementChild) {
  if (after) after.insertAdjacentHTML("afterend", itemRow());
  else list.innerHTML = itemRow();
  (after ? after.nextElementSibling : list.firstElementChild).querySelector("input").focus();
}

/** Save a change, then show the result: the updated task if one is open, otherwise the page behind the dialog. */
async function change(path, data, message, task) {
  try {
    await api(path, data);
    notify(message);
  } catch (error) {
    if (error.status !== 409) throw error;
    notify(error.message);
  }
  if (!task) modal.close();
  await refresh();
  if (task) await taskDetails(task);
}

document.addEventListener("click", async event => {
  const field = event.target.closest("[data-action]");
  if (!field) {
    if (event.target.closest(".main, .sidebar a, .tabbar a")) closeMenu();
    return;
  }
  const { action, text, id, status } = field.dataset;
  try {
    if (action === "toggle-menu") {
      const open = app.querySelector(".shell").classList.toggle("menu-open");
      field.setAttribute("aria-expanded", String(open));
    } else if (action === "new-task") taskForm(Number(id));
    else if (action === "new-visit") visitForm(Number(id));
    else if (action === "update-tab" || action === "all-updates") {
      if (id) Object.assign(state, { updateTab: id, allUpdates: false });
      else state.allUpdates = true;
      paintOverview();
    }
    else if (action === "update-sort" || action === "update-handled") {
      field.disabled = true;
      const result = await api(`/api/${action}`, { id: Number(id), sort: field.dataset.sort });
      await reload();
      paintOverview();
      notify(result.reply || "Marked as handled.");
    }
    else if (action === "visit-cancel-now") await change("/api/visit-cancel", { id: Number(id) }, "Visit cancelled.");
    else if (action === "ai-remove") {
      openDialog("Remove the AI key?", `<div class="form-grid"><p class="help">Your team goes back to sorting their own messages with a tap, and voice notes stop being read. You can add a key again at any time.</p>
        <div class="dialog-actions">${button("Keep key", "close-dialog")}${button("Remove key", "ai-remove-now", null, "primary")}</div></div>`);
    }
    else if (action === "ai-remove-now") {
      field.disabled = true;
      state.data.ai = await api("/api/ai-key", { remove: true });
      modal.close();
      render();
      notify("AI key removed.");
    }
    else if (action.startsWith("auth-")) {
      if (location.hash.startsWith("#google-")) history.replaceState(null, "", "/");
      state.authMode = action.slice(5);
      loginPage();
    }
    else if (action === "new-reminder") reminderForm();
    else if (action === "new-member") teamForm();
    else if (action === "invite-member") inviteForm();
    else if (action === "billing-checkout" || action === "billing-portal") {
      field.disabled = true;
      const endpoint = action === "billing-checkout" ? "/api/billing/checkout" : "/api/billing/portal";
      const result = await api(endpoint, { plan: field.dataset.plan });
      location.assign(result.url);
    }
    else if (action === "provider-openwa" || action === "provider-meta") {
      field.disabled = true;
      try {
        const result = await api(`/api/whatsapp/connect/${action.slice(9)}`, {});
        if (result.url) location.assign(result.url);
        else await updateProviderStatus();
      } finally { field.disabled = false; }
    }
    else if (action === "record-leave") leaveForm();
    else if (action === "upload-document") documentForm();
    else if (action === "close-dialog") modal.close();
    else if (action === "task-details") await taskDetails(Number(id));
    else if (action === "export-tasks") {
      const { filters } = taskView();
      await downloadFile(`/api/tasks.csv?${new URLSearchParams(Object.entries(filters).filter(([, value]) => value))}`, "teamdesk-tasks.csv");
    }
    else if (taskDialogs[action]) taskDialogs[action](await api(`/api/task?id=${Number(id)}`));
    else if (listDialogs[action]) listDialogs[action](Number(id));
    else if (action.startsWith("item-")) editItems(field, action);
    else if (action === "review-approve") {
      field.disabled = true;
      await change("/api/task-review", { id: Number(id), decision: "approve", submission: Number(field.dataset.submission) }, "Task approved.", Number(id));
    }
    else if (action === "project-archive-now" || action === "project-restore") {
      field.disabled = true;
      const archived = action === "project-archive-now";
      await change("/api/project-archive", { id: Number(id), archived }, archived ? "Project archived." : "Project restored.");
    }
    else if (action === "template-delete-now") await change("/api/template-delete", { id: Number(id) }, "Template deleted.");
    else if (action === "prefill") {
      const input = document.querySelector("#chat-form input");
      input.value = text;
      input.focus();
    } else if (action === "download-document") await downloadFile(`/api/document?id=${Number(id)}`, `teamdesk-document-${Number(id)}.pdf`);
    else if (action.startsWith("download-")) {
      const name = action.slice(9);
      await downloadFile(`/api/${name}.csv?${rangeQuery()}`, `teamdesk-${name}.csv`);
    }
    else if (action === "sign-out") {
      await api("/api/logout", {});
      loginPage();
    } else if (shiftActions[action]) {
      field.disabled = true;
      const result = await api("/api/attendance", { action: shiftActions[action] });
      await refresh();
      notify(result.reply);
    } else if (action === "task-status") {
      field.disabled = true;
      const result = await api("/api/task-status", { id: Number(id), status });
      await refresh();
      const task = await taskDetails(Number(id));
      notify(result.review ? `Sent to ${task.reviewer_name} for review.` : "Task updated.");
    } else if (action === "stop-repeat") {
      await api("/api/task-repeat-stop", { id: Number(id) });
      await refresh();
      await taskDetails(Number(id));
      notify("Recurring schedule stopped.");
    } else if (action === "reminder-done") {
      field.disabled = true;
      await api("/api/reminder-done", { id: Number(id) });
      await refresh();
      notify("Reminder completed.");
    }
  } catch (error) {
    notify(error.message);
  } finally {
    field.disabled = false;
  }
});

document.addEventListener("submit", async event => {
  const form = event.target;
  const formId = form.getAttribute("id");  // form.id would be the hidden "id" field in forms that have one.
  if (!formId) return;
  event.preventDefault();
  const fields = new FormData(form);
  const values = Object.fromEntries(fields);
  const submit = form.querySelector('[type="submit"]');
  const errorElement = form.querySelector(".dialog-error, .error");
  if (errorElement) errorElement.hidden = true;
  submit.disabled = true;
  try {
    if (formId === "login-form") {
      await api(`/api/${state.authMode || "login"}`, values);
      if (location.hash.startsWith("#google-")) history.replaceState(null, "", "/");
      state.authMode = "login";
      await reload();
      await navigate();
    } else if (formId === "range-form") {
      if (values.from > values.to) throw new Error("The end date must follow the start date.");
      const previous = [state.from, state.to];
      [state.from, state.to] = [values.from, values.to];
      try { await refresh(); } catch (error) { [state.from, state.to] = previous; throw error; }
    } else if (formId === "chat-form") {
      await api("/api/chat", values);
      if (form.isConnected) {
        const data = await api(`/api/workspace?${rangeQuery()}`);
        if (form.isConnected) {
          updateChatLog(document.querySelector("#messages"), data);
          form.reset();
          form.elements.message.focus();
        }
      }
    } else if (formId === "message-form") {
      const staff = state.chatWith;
      const messages = await api("/api/messages", { staff, message: values.message });
      if (state.chatWith === staff) {
        state.messages = messages;
        form.reset();
        paintInbox(true);
        if (wide.matches) form.elements.message.focus();
      }
      await updateInbox();
    } else if (formId === "settings-form") {
      values.weekly_off = fields.getAll("weekly_off").map(Number);
      values.holidays = values.holidays.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
      values.auto_checkout = fields.has("auto_checkout");
      values.daily_summary = fields.has("daily_summary");
      values.daily_followups = fields.has("daily_followups");
      await api("/api/settings", values);
      await refresh();
      notify("Work schedule saved.");
    } else if (formId === "ai-form") {
      const label = submit.textContent;
      submit.textContent = "Checking the key…";
      try { state.data.ai = await api("/api/ai-key", values); } finally { submit.textContent = label; }
      render();
      void updateProviderStatus();
      document.querySelector("#ai")?.scrollIntoView({ block: "nearest" });
      notify(`${state.data.ai.provider} is connected.`);
    } else if (formId === "visit-step") {
      await api("/api/visit-step", { ...values, id: Number(values.id) });
      await refresh();
      await taskDetails(Number(values.id));
      notify("Step saved.");
    } else if (formId === "task-note") {
      await api("/api/task-note", { id: Number(values.id), note: values.note });
      await taskDetails(Number(values.id));
      notify("Progress update saved.");
    } else if (formId === "invite-form") {
      const result = await api("/api/invite", { email: values.email, staff: Number(values.staff) });
      openDialog("Invitation created", `<div class="form-grid"><p class="help">Share this one-time code privately with the team member. It expires in 24 hours.</p>
        <input class="control" aria-label="Invite code" readonly value="${esc(result.invite)}"></div>`);
    } else if (formId === "provider-number") {
      await api("/api/whatsapp/connect/number", values);
      await refresh();
      notify("WhatsApp configuration saved.");
    } else if (formId === "document-form") {
      await api("/api/documents", { title: values.title, content: await readDocument(values.file) });
      modal.close();
      await refresh();
      notify("PDF saved.");
    } else {
      const [endpoint, message] = formActions[formId];
      if (values.staff) values.staff = Number(values.staff);
      await api(endpoint, formValues[formId] ? formValues[formId](values, form) : values);
      modal.close();
      await refresh();
      notify(message);
    }
  } catch (error) {
    if (errorElement) {
      errorElement.textContent = error.message;
      errorElement.hidden = false;
    } else notify(error.message);
  } finally {
    submit.disabled = false;
  }
});

document.addEventListener("change", event => {
  const { target } = event;
  if (target.id === "actor-switch") void switchActor(target);
  else if (target.closest("#task-filters")) location.hash = taskLink(taskView().view, Object.fromEntries(new FormData(target.form)));
  else if (target.dataset.check) void tickItem(target).catch(error => notify(error.message));
  else if (target.id === "template-choice") {
    const { staff, due, project, repeat } = target.form.elements;
    const kept = { due: due.value, project: project.value, repeat: repeat.value };
    taskForm(Number(staff.value), findTemplate(Number(target.value)));
    for (const [name, value] of Object.entries(kept)) document.querySelector("#task-form").elements[name].value = value;
  }
});

async function switchActor(choice) {
  const previous = state.actor;
  state.actor = choice.value;
  choice.disabled = true;
  try {
    await reload();
    sessionStorage.setItem("teamdesk-actor", state.actor);
    await navigate();
  } catch (error) {
    state.actor = previous;
    choice.value = previous;
    notify(error.message);
  } finally {
    choice.disabled = false;
  }
}

document.addEventListener("keydown", event => {
  if (event.key === "Escape") closeMenu(true);
  if (event.key === "Enter" && !event.isComposing && event.target.closest(".item-row input")) {
    event.preventDefault();
    const row = event.target.closest(".item-row");
    addItem(row.parentElement, row);
  }
  // Enter sends with a keyboard; on a phone it stays a new line, as in WhatsApp.
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && wide.matches && event.target.closest("#message-form textarea")) {
    event.preventDefault();
    const form = event.target.form;
    if (!form.querySelector('[type="submit"]').disabled) form.requestSubmit();
  }
});
window.addEventListener("hashchange", () => changePage().catch(error => {
  if (error.status === 401) loginPage();
  else notify(error.message);
}));

async function changePage() {
  await navigate();
  // Show the page at once, then bring in anything the team changed over WhatsApp. Pages with a form keep what was typed.
  const hash = location.hash;
  if (!state.data || ["chat", "settings"].includes(state.page)) return;
  await reload();
  if (location.hash === hash && !modal.open) render();
}

const painted = new WeakMap();
function paintInbox(sent = false) {
  state.data.unread = totalUnread(state.conversations);
  for (const badge of document.querySelectorAll("[data-unread]")) {
    badge.textContent = state.data.unread;
    badge.hidden = !state.data.unread;
  }
  const list = document.querySelector("#conversations");
  if (!list) return;
  const rows = conversationList();
  if (painted.get(list) !== rows) {
    const focused = document.activeElement?.dataset?.staff;
    list.innerHTML = rows;
    painted.set(list, rows);
    if (focused) list.querySelector(`[data-staff="${focused}"]`)?.focus();
  }
  const messages = document.querySelector("#messages");
  if (!messages) return;
  const current = threadMessages();
  if (painted.get(messages) === current) return;
  const atEnd = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 60;
  messages.innerHTML = current;
  painted.set(messages, current);
  if (atEnd || sent) scrollChat();
}

async function updateInbox() {
  const staff = state.chatWith;
  const conversations = await api("/api/conversations");
  const current = conversations.find(row => row.id === staff);
  const waiting = state.messages.some(entry => ["pending", "sending"].includes(entry.status));
  if (current && (waiting || (current.last ?? 0) !== (state.messages.at(-1)?.id ?? 0))) {
    const messages = await api("/api/conversation", { staff });
    if (state.chatWith !== staff) return;
    current.unread = 0;
    state.messages = messages;
  }
  if (!state.data || state.chatWith !== staff) return;
  state.conversations = conversations;
  paintInbox();
}

/** Redraw the overview when something changed, keeping the reader's place in it. */
function paintOverview() {
  const content = document.querySelector(".content"), html = overview();
  if (state.page !== "dashboard" || !content || painted.get(content) === html) return;
  const opened = [...content.querySelectorAll("details[open][data-key]")].map(item => item.dataset.key);
  const { action, id } = content.contains(document.activeElement) ? document.activeElement.dataset : {};
  content.innerHTML = html;
  painted.set(content, html);
  for (const key of opened) content.querySelector(`[data-key="${key}"]`)?.setAttribute("open", "");
  if (action) content.querySelector(`[data-action="${action}"]${id ? `[data-id="${id}"]` : ""}`)?.focus({ preventScroll: true });
}
let checkedAt = 0;
async function updateOverview() {
  if (state.page !== "dashboard" || Date.now() - checkedAt < 20000) return;
  checkedAt = Date.now();
  const actor = state.data.actor.id, data = await api(`/api/workspace?${rangeQuery()}`);
  if (state.page !== "dashboard" || modal.open || state.data?.actor.id !== actor || data.actor.id !== actor) return;
  state.data = data;
  paintOverview();
}

async function updateChat() {
  if (state.page === "settings") void updateProviderStatus();
  if (document.hidden || !state.data || modal.open) return;
  try {
    if (manager()) await updateInbox();
    await updateOverview();
    const messages = document.querySelector("#messages");
    if (!messages?.dataset.latest) return;
    const data = await api(`/api/workspace?${rangeQuery()}`);
    if (!messages.isConnected || data.actor.id !== state.data.actor.id) return;
    const latest = data.chats.at(-1)?.id || 0;
    const visible = Number(messages.dataset.latest || 0);
    if (latest > visible) updateChatLog(messages, data);
  } catch (error) {
    if (error.status === 401) loginPage();
  }
}

function updateChatLog(messages, data) {
  state.data = data;
  messages.dataset.latest = data.chats.at(-1)?.id || 0;
  messages.innerHTML = chatMessages();
  scrollChat();
}

async function start() {
  setSky();
  try {
    const config = await api("/api/config");
    state.config = config;
    if (config.google_signin && location.hash === "#google-create") {
      state.authMode = "google-create";
      return loginPage();
    }
    if (config.google_signin && location.hash === "#google-error") return loginPage();
    if (config.demo) {
      const selected = state.actor;
      state.actor = "1";
      const workspace = await api("/api/workspace");
      state.demoStaff = workspace.staff;
      state.actor = state.demoStaff.some(member => String(member.id) === selected) ? selected : "1";
    }
    await reload();
    await navigate();
  } catch (error) {
    if (error.status === 401) loginPage();
    else app.innerHTML = `<p class="boot">${esc(error.message)} Reload to try again.</p>`;
  }
}

start();
document.addEventListener("visibilitychange", () => {
  checkedAt = 0;
  if (!document.hidden && state.data) void updateChat();
});
window.setInterval(() => { setSky(); if (state.data) void updateChat(); }, 5000);

