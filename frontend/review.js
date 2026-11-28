const status = document.querySelector("#status");
const sources = document.querySelector("#sources");
const changes = document.querySelector("#changes");
const history = document.querySelector("#history");
const check = document.querySelector("#check");
const publish = document.querySelector("#publish-imports");
const stage = document.querySelector("#stage-imports");
const importsCount = document.querySelector("#imports-count");
const importsPreview = document.querySelector("#imports-preview");
const importsList = document.querySelector("#imports-list");
let batch;
const login = document.querySelector("#login-form");
const loginStatus = document.querySelector("#login-status");
const loginButton = login.querySelector("button");
const signIn = document.querySelector("#sign-in");
const signOut = document.querySelector("#sign-out");
const dashboard = document.querySelector("#dashboard");

function node(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

async function get(path, method = "GET", body) {
  const response = await fetch(path, {method, body: body ? JSON.stringify(body) : undefined, headers: body ? {"Content-Type":"application/json"} : undefined, credentials: "same-origin", cache: "no-store"});
  const data = await response.json();
  if (response.status === 401 && path !== "/api/admin/session") {
    showLogin("Your session ended. Sign in again.");
  }
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed.");
  return data;
}

async function refresh() {
  const data = await get("/api/admin/monitoring");
  sources.replaceChildren(...data.sources.map(item => node("li", item.slug + " · " + new Date(item.checked_at).toLocaleString() + " · " + (item.error || "checked"))));
  history.replaceChildren(...data.history.filter(item => item.status !== "pending").map(item => node("li", item.slug + " · " + item.status + " · " + item.review_note)));
  changes.replaceChildren(...data.pending.map(item => {
    const details = document.createElement("details");
    const pre = document.createElement("pre");
    pre.style.cssText = "overflow:auto; max-height:24rem; white-space:pre-wrap";
    const form = document.createElement("form");
    const note = document.createElement("input");
    note.required = true;
    note.maxLength = 600;
    note.setAttribute("aria-label", "Review note");
    note.placeholder = "What changed? Use a public summary if confirming.";
    const confirm = node("button", "Confirm and publish note");
    confirm.value = "confirmed";
    const dismiss = node("button", "Dismiss");
    dismiss.value = "dismissed";
    for (const button of [confirm, dismiss]) button.className = "button";
    form.append(note, confirm, dismiss);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      try {
        await get("/api/admin/changes/" + item.id, "POST", {decision:event.submitter.value,note:note.value});
        await refresh();
      } catch (error) { status.textContent = error.message; }
    });
    details.append(node("summary", item.slug + " · Change " + item.id), pre, form);
    details.addEventListener("toggle", async () => {
      if (!details.open || pre.textContent) return;
      try { pre.textContent = (await get("/api/admin/changes/" + item.id)).diff; }
      catch (error) { status.textContent = error.message; }
    });
    return details;
  }));
  if (!data.pending.length) changes.append(node("p", "No pending changes."));
}

async function refreshImports() {
  publish.disabled = true;
  batch = await get("/api/admin/imports");
  importsCount.textContent = batch.count + " ready to publish. " + batch.already_live.length +
    " already live. " + batch.blocked.length + " need editing.";
  importsList.replaceChildren(...batch.schemes.map(item => {
    const link = node("a", item.title);
    link.href = item.official_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const entry = document.createElement("li");
    entry.append(link);
    return entry;
  }), ...batch.blocked.map(item => node("li", item.slug + " · Needs editing")));
  importsPreview.hidden = !importsList.childElementCount;
  publish.disabled = !batch.count;
}

publish.addEventListener("click", async () => {
  if (!batch?.count) return;
  publish.disabled = true;
  try {
    const result = await get("/api/admin/imports/publish", "POST", {batch: batch.batch});
    status.textContent = "Published " + result.published + " verified schemes.";
    await refreshImports();
  } catch (error) {
    status.textContent = error.message;
    await refreshImports().catch(() => {});
  }
});

stage.addEventListener("click", async () => {
  stage.disabled = true;
  publish.disabled = true;
  try {
    const result = await get("/api/admin/imports/stage", "POST");
    status.textContent = "Loaded " + result.staged + " new or changed records. " + result.unchanged + " already matched.";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    await refreshImports().catch(error => { importsCount.textContent = error.message; });
    stage.disabled = false;
  }
});

check.addEventListener("click", async () => {
  check.disabled = true;
  status.textContent = "Checking official sources…";
  try {
    await get("/api/admin/monitoring/run", "POST");
    await refresh();
    status.textContent = "Source check finished.";
  } catch (error) { status.textContent = error.message; }
  finally { check.disabled = false; }
});
function showLogin(message = "") {
  dashboard.hidden = true;
  signIn.hidden = false;
  loginStatus.textContent = message;
  loginButton.disabled = false;
}

function showDashboard() {
  login.reset();
  loginStatus.textContent = "";
  status.textContent = "";
  signIn.hidden = true;
  dashboard.hidden = false;
  refresh().catch(error => { status.textContent = error.message; });
  refreshImports().catch(error => { importsCount.textContent = error.message; });
}

login.addEventListener("submit", async event => {
  event.preventDefault();
  loginButton.disabled = true;
  loginStatus.textContent = "Signing in…";
  const { username, password } = Object.fromEntries(new FormData(login));
  try {
    await get("/api/admin/session", "POST", {username, password});
    showDashboard();
  } catch (error) {
    loginStatus.textContent = error.message;
    login.elements.password.select();
  } finally {
    loginButton.disabled = false;
  }
});

signOut.addEventListener("click", async () => {
  try {
    await get("/api/admin/session", "DELETE");
    showLogin();
  } catch (error) {
    status.textContent = error.message;
  }
});

get("/api/admin/session").then(session => {
  if (session.signed_in) showDashboard();
  else if (session.configured) showLogin();
  else loginStatus.textContent = "Admin credentials are not configured. Run the local admin setup script and restart the app.";
}).catch(error => { loginStatus.textContent = error.message; });
