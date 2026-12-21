const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const html = fs.readFileSync(path.join(__dirname, "../app/static/index.html"), "utf8");
const script = html.split("<script>")[1].split("</script>")[0].replace(/initApp\(\);\s*$/, "");
const elements = {};
const timers = new Map();
let nextTimer = 1;
const setTimer = fn => { const id = nextTimer++; timers.set(id, fn); return id; };
const clearTimer = id => timers.delete(id);
const element = id => elements[id] ||= {
  value: "",
  textContent: "",
  dataset: {},
  classList: {
    hidden: false,
    add(name) { if (name === "hidden") this.hidden = true; },
    remove(name) { if (name === "hidden") this.hidden = false; },
    toggle(name, force) {
      if (name === "hidden") this.hidden = force === undefined ? !this.hidden : force;
    },
  },
};
const context = vm.createContext({
  AbortController,
  TextEncoder,
  TextDecoder,
  URLSearchParams,
  setTimeout: setTimer,
  clearTimeout: clearTimer,
  document: { getElementById: element, querySelectorAll: () => [] },
  window: { addEventListener() {}, setTimeout: setTimer },
});
vm.runInContext(script, context);
const realApiJson = context.apiJson;
const realSyncHostsFromWizard = context.syncHostsFromWizard;
const realRenderDetectedHostInputs = context.renderDetectedHostInputs;
const realRenderLintFindings = context.renderLintFindings;
const realCheckServicesHealth = context.checkServicesHealth;

test("autosave serializes overlapping edits and saves the latest playbook and chat", async () => {
  vm.runInContext(`
    sessions = []; draftSession = { id: "autosave", name: "test.yml", category: "Custom", path: "test.yml", yaml: "old", chat: [] };
    activeId = "autosave"; rightTab = "yaml";
  `, context);
  const pending = [];
  context.apiJson = (_url, options) => new Promise(resolve => pending.push({ body: JSON.parse(options.body), resolve }));
  element("yamlEditor").value = "first";
  context.onYamlEdit();
  const timer = vm.runInContext('sessionSaveStates.get("autosave").timer', context);
  assert.ok(timers.has(timer));
  timers.get(timer)();
  await Promise.resolve();
  assert.equal(pending[0].body.yaml, "first");
  element("yamlEditor").value = "latest";
  context.onYamlEdit();
  vm.runInContext('draftSession.chat.push({ role: "user", text: "hello" }); markSessionChanged(draftSession);', context);
  const saving = context.flushActiveSession();
  pending[0].resolve({ saved: true });
  await new Promise(setImmediate);
  assert.equal(pending.length, 2);
  assert.equal(pending[1].body.yaml, "latest");
  assert.equal(pending[1].body.chat[0].text, "hello");
  pending[1].resolve({ saved: true });
  assert.equal(await saving, true);
  assert.equal(vm.runInContext('sessions[0].yaml', context), "latest");
  assert.equal(vm.runInContext('draftSession', context), null);
  assert.match(element("sessionSaveStatus").textContent, /automatically/);
  context.apiJson = realApiJson;
});

test("failed autosave remains visible and blocks losing an unsaved draft until retry", async () => {
  vm.runInContext(`
    sessions = []; draftSession = { id: "autosave-failure", name: "draft.yml", category: "Custom", path: "draft.yml", yaml: "changed", chat: [] };
    activeId = "autosave-failure";
  `, context);
  const originalToast = context.toast;
  context.toast = () => {};
  context.apiJson = async () => { throw new Error("Offline"); };
  context.markSessionChanged(vm.runInContext("draftSession", context));
  assert.equal(await context.flushActiveSession(), false);
  assert.match(element("sessionSaveStatus").textContent, /failed.*Offline/i);
  await context.closeActivePlaybook();
  assert.equal(vm.runInContext("activeId", context), "autosave-failure");
  context.apiJson = async () => ({ saved: true });
  assert.equal(await context.flushActiveSession(), true);
  assert.equal(vm.runInContext('sessions[0].yaml', context), "changed");
  context.toast = originalToast;
  context.apiJson = realApiJson;
});

test("deleting a playbook waits for an in-flight autosave", async () => {
  vm.runInContext(`
    sessions = [{ id: "delete-saving", name: "test.yml", category: "Custom", path: "test.yml", yaml: "changed", chat: [] }];
    draftSession = null; activeId = "delete-saving"; pendingDeleteId = "delete-saving";
  `, context);
  const originalToast = context.toast;
  const originalSwitch = context.switchView;
  context.toast = () => {};
  context.switchView = async () => true;
  const calls = [];
  let finishSave;
  context.apiJson = async (_url, options) => {
    calls.push(options.method);
    if (options.method === "POST") return new Promise(resolve => { finishSave = resolve; });
    return { deleted: true };
  };
  context.markSessionChanged(vm.runInContext("sessions[0]", context));
  const saving = context.flushActiveSession();
  await Promise.resolve();
  const deleting = context.confirmDelete(false);
  assert.deepEqual(calls, ["POST"]);
  finishSave({ saved: true });
  await saving;
  await deleting;
  assert.deepEqual(calls, ["POST", "DELETE"]);
  assert.equal(vm.runInContext("sessions.length", context), 0);
  context.toast = originalToast;
  context.switchView = originalSwitch;
  context.apiJson = realApiJson;
});

test("sign out waits for pending session saves and stops on failure", async () => {
  vm.runInContext(`
    sessionSaveStates.clear();
    sessions = [{ id: "signout", name: "test.yml", category: "Custom", path: "test.yml", yaml: "old", chat: [] }];
    sessionSaveState(sessions[0]);
    sessions = [{ id: "signout", name: "test.yml", category: "Custom", path: "test.yml", yaml: "changed", chat: [] }];
    draftSession = null; activeId = "signout"; currentView = "studio";
  `, context);
  const originalToast = context.toast;
  context.toast = () => {};
  let destination = "";
  context.window.location = { assign: url => { destination = url; } };
  const calls = [];
  context.apiJson = async (url) => {
    calls.push(url);
    if (url === "/api/sessions") throw new Error("Offline");
    return {};
  };
  context.markSessionChanged(vm.runInContext("sessions[0]", context));
  await context.signOut();
  assert.deepEqual(calls, ["/api/sessions"]);
  assert.equal(destination, "");
  let savedYaml;
  context.apiJson = async (url, options) => {
    calls.push(url);
    if (url === "/api/sessions") savedYaml = JSON.parse(options.body).yaml;
    return {};
  };
  await context.signOut();
  assert.deepEqual(calls, ["/api/sessions", "/api/sessions", "/api/auth/logout"]);
  assert.equal(destination, "/login");
  assert.equal(savedYaml, "changed");
  context.toast = originalToast;
  context.apiJson = realApiJson;
});

test("sidebar tag action adds and edits local tags without overwriting YAML", async () => {
  vm.runInContext(`sessions = [{ id: "one", name: "one.yml", category: "Custom", path: "one.yml", tags: [], yaml: "unsaved YAML" }];`, context);
  element("searchBox").value = "";
  element("tagFilter").value = "";
  context.renderSessions();
  assert.match(element("sessionList").innerHTML, /editListedPlaybook\(0\)/);
  assert.match(element("sessionList").innerHTML, /openTagManager\(0\)/);
  context.openTagManager(0);
  assert.match(element("tagManagerList").innerHTML, /data-tag-id="one"/);
  const originalQuery = context.document.querySelectorAll;
  const originalToast = context.toast;
  context.toast = () => {};
  const input = { dataset: { tagId: "one" }, value: "linux, updates, linux" };
  const calls = [];
  context.document.querySelectorAll = () => [input];
  context.apiJson = async (url, opts) => {
    calls.push({ url, opts });
    return { tags: JSON.parse(opts.body).tags };
  };
  try {
    await context.saveTags();
    assert.equal(calls[0].url, "/api/sessions/one/tags");
    assert.equal(calls[0].opts.method, "PATCH");
    assert.deepEqual(JSON.parse(calls[0].opts.body), { tags: ["linux", "updates"] });
    assert.equal(vm.runInContext("sessions[0].yaml", context), "unsaved YAML");
    assert.match(element("sessionList").innerHTML, /linux, updates/);
    input.value = "updates";
    await context.saveTags();
    assert.deepEqual(JSON.parse(calls[1].opts.body), { tags: ["updates"] });
    element("tagFilter").value = "updates";
    context.renderSessions();
    assert.match(element("sessionList").innerHTML, /one.yml/);
  } finally {
    context.document.querySelectorAll = originalQuery;
    context.apiJson = realApiJson;
    context.toast = originalToast;
    element("tagFilter").value = "";
  }
});

test("remote delete requires another confirmation and sends the reviewed target", async () => {
  vm.runInContext(`
    sessions = [{ id: "one", name: "one.yml", category: "Custom", path: "playbooks/one.yml", git_pushed: true }];
    activeId = null; cachedSettingsMeta = { git_repo_url: "https://git.test/team/repo", git_branch: "main" };
  `, context);
  let approved = false;
  let request;
  const originalConfirm = context.confirmAction;
  const originalToast = context.toast;
  context.toast = () => {};
  context.confirmAction = async message => {
    assert.match(message, /playbooks\/one.yml/);
    assert.match(message, /https:\/\/git.test\/team\/repo/);
    return approved;
  };
  context.apiJson = async (url, opts) => { request = { url, opts }; return { deleted: true, git_deleted: true }; };
  try {
    context.openDeleteModal("one");
    await context.confirmDelete(true);
    assert.equal(request, undefined);
    assert.equal(vm.runInContext("sessions.length", context), 1);
    approved = true;
    await context.confirmDelete(true);
    assert.equal(request.opts.method, "DELETE");
    const params = new URLSearchParams(request.url.split("?")[1]);
    assert.equal(params.get("expected_path"), "playbooks/one.yml");
    assert.equal(params.get("expected_repo"), "https://git.test/team/repo");
    assert.equal(params.get("expected_branch"), "main");
    assert.equal(vm.runInContext("sessions.length", context), 0);
  } finally {
    context.apiJson = realApiJson;
    context.confirmAction = originalConfirm;
    context.toast = originalToast;
  }
});

test("sidebar edit opens the selected playbook in the YAML editor", async () => {
  vm.runInContext('sessions = [{ id: "one", name: "one.yml" }]', context);
  const originalSelect = context.selectSession;
  const originalTab = context.setRightTab;
  let selected, tab, focused = false;
  context.selectSession = async id => { selected = id; return true; };
  context.setRightTab = value => { tab = value; };
  element("yamlEditor").focus = () => { focused = true; };
  try {
    await context.editListedPlaybook(0);
    assert.equal(selected, "one");
    assert.equal(tab, "yaml");
    assert.equal(focused, true);
    context.selectSession = async () => false;
    tab = null;
    await context.editListedPlaybook(0);
    assert.equal(tab, null);
  } finally {
    context.selectSession = originalSelect;
    context.setRightTab = originalTab;
  }
});

test("failed remote deletion leaves the playbook in the list", async () => {
  vm.runInContext(`
    sessions = [{ id: "one", name: "one.yml", category: "Custom", path: "one.yml", git_pushed: true }];
    activeId = null; cachedSettingsMeta = { git_repo_url: "https://git.test/team/repo", git_branch: "main" };
  `, context);
  const originalConfirm = context.confirmAction;
  const originalToast = context.toast;
  let message = "";
  context.confirmAction = async () => true;
  context.toast = value => { message = value; };
  context.apiJson = async () => { throw new Error("Git deletion failed"); };
  try {
    context.openDeleteModal("one");
    await context.confirmDelete(true);
    assert.equal(vm.runInContext("sessions.length", context), 1);
    assert.match(message, /Git deletion failed/);
  } finally {
    context.apiJson = realApiJson;
    context.confirmAction = originalConfirm;
    context.toast = originalToast;
  }
});

test("centered confirmation resolves only on confirm and blocks overlapping prompts", async () => {
  const dialog = element("confirmDialog");
  let onClose;
  dialog.addEventListener = (_type, callback) => { onClose = callback; };
  dialog.showModal = () => { dialog.open = true; };
  const pending = context.confirmAction("<b>Save changes?</b>");
  assert.equal(element("confirmDialogMessage").textContent, "<b>Save changes?</b>");
  assert.equal(await context.confirmAction("Another question"), false);
  dialog.returnValue = "confirm";
  dialog.open = false;
  onClose();
  assert.equal(await pending, true);
  const cancelled = context.confirmAction("Discard changes?");
  dialog.open = false;
  onClose();
  assert.equal(await cancelled, false);
});

test("review displays the explanation and proposed YAML as text before approval", async () => {
  const dialog = element("confirmDialog");
  let onClose;
  dialog.addEventListener = (_type, callback) => { onClose = callback; };
  dialog.showModal = () => { dialog.open = true; };
  const pending = context.confirmAction("Review", { explanation: "<b>Changed</b>", yaml: "<script>unsafe</script>" });
  assert.equal(element("confirmReviewExplanation").textContent, "<b>Changed</b>");
  assert.equal(element("confirmReviewYamlText").value, "<script>unsafe</script>");
  assert.equal(element("confirmReview").classList.hidden, false);
  assert.equal(element("confirmDialogAccept").textContent, "Apply changes");
  dialog.open = false;
  dialog.returnValue = "cancel";
  onClose();
  assert.equal(await pending, false);
});

test("declining the centered unsaved-settings confirmation preserves edits", async () => {
  const originalConfirm = context.confirmAction;
  const originalLoad = context.loadSettingsToUi;
  let restores = 0;
  context.confirmAction = async () => false;
  context.loadSettingsToUi = () => { restores++; };
  vm.runInContext('currentView = "settings"; settingsDirty = true;', context);
  try {
    assert.equal(await context.confirmLeaveSettings(), false);
    assert.equal(restores, 0);
    context.confirmAction = async () => true;
    assert.equal(await context.confirmLeaveSettings(), true);
    assert.equal(restores, 1);
  } finally {
    vm.runInContext('currentView = "blank"; settingsDirty = false;', context);
    context.confirmAction = originalConfirm;
    context.loadSettingsToUi = originalLoad;
  }
});

test("Git test identifies GitHub repository access without claiming write access", async () => {
  const originalToast = context.toast;
  const originalHealth = context.checkServicesHealth;
  const messages = [];
  context.toast = message => messages.push(message);
  context.checkServicesHealth = () => {};
  context.apiJson = async () => ({ provider: "GitHub", user: "tester", repository: "team/repo" });
  try {
    await context.testGiteaConnection();
    assert.match(messages[0], /GitHub team\/repo readable as tester/);
    assert.match(messages[0], /Write access not tested/);
    context.apiJson = async () => { throw new Error("repository unavailable"); };
    await context.testGiteaConnection();
    assert.match(messages[1], /Git test failed: repository unavailable/);
  } finally {
    context.toast = originalToast;
    context.checkServicesHealth = originalHealth;
    context.apiJson = realApiJson;
  }
});

test("wizard draft restoration keeps unsaved fields without persisting credentials in wizard state", () => {
  const first = [
    { id: "wizRepoUrl", type: "text", value: "https://git.example.test/team/repo.git" },
    { id: "wizGitToken", type: "password", value: "secret-token" },
  ];
  const section = { dataset: { renderedChoice: "existing-git" }, querySelectorAll: () => first };
  const drafts = {};
  context.rememberWizardSection(section, drafts);
  const rebuilt = [
    { id: "wizRepoUrl", type: "text", value: "" },
    { id: "wizGitToken", type: "password", value: "" },
  ];
  section.querySelectorAll = () => rebuilt;
  context.restoreWizardSection(section, drafts, "existing-git");
  assert.equal(rebuilt[0].value, first[0].value);
  assert.equal(rebuilt[1].value, first[1].value);
  assert.equal(context.collectWizardState().wizGitToken, undefined);
  assert.equal(context.collectWizardState().wizSemToken, undefined);
});

test("Docker deployment sends and remembers each service's host folder", async () => {
  const payloads = [];
  context.TextDecoder = TextDecoder;
  context.fetch = async (_url, options) => {
    const payload = JSON.parse(options.body);
    payloads.push(payload);
    const bytes = new TextEncoder().encode(JSON.stringify({
      type: "done", result: { success: true, url: "http://host:3000", dir: payload.storage_path },
    }) + "\n");
    let sent = false;
    return { ok: true, body: { getReader: () => ({ read: async () => sent ? { done: true } : (sent = true, { done: false, value: bytes }) }) } };
  };
  vm.runInContext(`
    toast = () => {};
    loadSettingsToUi = () => {};
    checkServicesHealth = () => {};
    apiJson = async () => ({});
  `, context);
  element("wizSemTarget").value = "sem-host";
  element("wizGitTarget").value = "git-host";
  element("wizSemStoragePath").value = "/srv/sem stack";
  element("wizGitStoragePath").value = "/srv/git stack";
  element("wizSemWebPort").value = "";
  element("wizGitWebPort").value = "";
  assert.equal(await context.executeStackDeploy("semaphore", "docker"), true);
  assert.equal(element("deployStreamBadge").textContent, "Deployed · Manual Setup Required");
  assert.equal(await context.executeStackDeploy("gitea", "docker"), true);
  assert.equal(payloads[0].storage_path, "/srv/sem stack");
  assert.equal(payloads[1].storage_path, "/srv/git stack");
  assert.equal(payloads[0].web_port, 10000);
  assert.equal(payloads[1].web_port, 10001);
  assert.equal(context.collectWizardState().wizSemStoragePath, "/srv/sem stack");
  assert.equal(context.collectWizardState().wizGitStoragePath, "/srv/git stack");
  assert.equal(context.stackDeployed("semaphore", "docker", "sem-host"), true);
  element("wizSemStoragePath").value = "/srv/other";
  assert.equal(context.stackDeployed("semaphore", "docker", "sem-host"), false);
  element("wizGitWebPort").value = "4321";
  assert.equal(await context.executeStackDeploy("gitea", "lxc"), true);
  assert.equal(payloads[2].web_port, 4321);
  assert.equal("storage_path" in payloads[2], false);
  context.apiJson = realApiJson;
});

test("retrying both deployments skips the service already deployed", async () => {
  const originalDeploy = context.executeStackDeploy;
  const calls = [];
  element("wizSemTarget").value = "sem-host";
  element("wizSemStoragePath").value = "/srv/sem stack";
  element("wizGitTarget").value = "pending-host";
  context.executeStackDeploy = async app => { calls.push(app); return true; };
  await context.executeBothDeploys("docker", "docker");
  assert.deepEqual(calls, ["gitea"]);
  context.executeStackDeploy = originalDeploy;
});

test("Docker volume fallback requires consent and incomplete setup is not marked deployed", async () => {
  const payloads = [];
  let approve = false;
  const originalConfirm = context.confirmAction;
  context.confirmAction = async () => approve;
  context.toast = () => {};
  context.loadSettingsToUi = () => {};
  context.checkServicesHealth = () => {};
  context.apiJson = async () => ({});
  context.fetch = async (_url, options) => {
    const payload = JSON.parse(options.body);
    payloads.push(payload);
    const result = payload.docker_named_volume
      ? { success: true, auto_configured: true, url: "http://host:3000" }
      : { success: false, offer_named_volume: true, logs: ["[FAIL] Storage check failed"] };
    const bytes = new TextEncoder().encode(JSON.stringify({ type: "done", result }) + "\n");
    let sent = false;
    return { ok: true, body: { getReader: () => ({ read: async () => sent ? { done: true } : (sent = true, { done: false, value: bytes }) }) } };
  };
  element("wizSemTarget").value = "fallback-host";
  element("wizMode").value = "do-it-all";
  assert.equal(await context.executeStackDeploy("semaphore", "docker"), false);
  assert.equal(payloads.length, 1);
  assert.equal(element("deployStreamBadge").textContent, "Checks / Deploy Failed ✗");
  approve = true;
  assert.equal(await context.executeStackDeploy("semaphore", "docker"), true);
  assert.equal(payloads.length, 3);
  assert.equal(payloads[2].docker_named_volume, true);
  assert.equal(element("deployStreamBadge").textContent, "All Checks Passed ✓");
  context.confirmAction = originalConfirm;
  context.apiJson = realApiJson;
});

test("existing Compose retry requires review and reuses the reviewed token", async () => {
  const payloads = [];
  let approve = false;
  let prompt = "";
  const originalConfirm = context.confirmAction;
  context.confirmAction = async message => { prompt = message; return approve; };
  context.toast = () => {};
  context.loadSettingsToUi = () => {};
  context.checkServicesHealth = () => {};
  context.apiJson = async () => ({});
  context.fetch = async (_url, options) => {
    const payload = JSON.parse(options.body);
    payloads.push(payload);
    const result = payload.docker_retry_token
      ? { success: true, auto_configured: true, url: "http://host:3000" }
      : { success: false, offer_existing_retry: true, docker_retry_token: "review-token",
          retry_details: { path: "/srv/semaphore/compose.yml", port: 3000, storage: "bind mount" } };
    const bytes = new TextEncoder().encode(JSON.stringify({ type: "done", result }) + "\n");
    let sent = false;
    return { ok: true, body: { getReader: () => ({ read: async () => sent ? { done: true } : (sent = true, { done: false, value: bytes }) }) } };
  };
  element("wizSemTarget").value = "legacy-host";
  element("wizSemWebPort").value = "3000";
  assert.equal(await context.executeStackDeploy("semaphore", "docker"), false);
  assert.equal(payloads.length, 1);
  assert.match(prompt, /port: 3000/);
  assert.match(prompt, /file will be used unchanged/i);
  approve = true;
  assert.equal(await context.executeStackDeploy("semaphore", "docker"), true);
  assert.equal(payloads.length, 3);
  assert.equal(payloads[2].docker_retry_token, "review-token");
  context.confirmAction = originalConfirm;
  context.apiJson = realApiJson;
});

test("replacing a Compose deployment requires separate consent and warns about empty storage", async () => {
  const payloads = [];
  const prompts = [];
  let approveReplacement = false;
  const originalConfirm = context.confirmAction;
  context.confirmAction = async message => {
    prompts.push(message);
    return message.startsWith("Create a separate replacement") ? approveReplacement : true;
  };
  context.toast = () => {};
  context.loadSettingsToUi = () => {};
  context.checkServicesHealth = () => {};
  context.apiJson = async () => ({});
  context.fetch = async (_url, options) => {
    const payload = JSON.parse(options.body);
    payloads.push(payload);
    const result = payload.docker_replace_existing
      ? { success: true, auto_configured: true, url: "http://host:10000" }
      : payload.docker_retry_token
        ? { success: false, offer_replacement: true, docker_retry_token: "review-token",
            replacement_details: { original_path: "/srv/semaphore/compose.yaml", path: "/srv/semaphore/compose.playbook-studio.yaml",
              port: 10000, reuse_volume: false } }
        : { success: false, offer_existing_retry: true, docker_retry_token: "review-token",
            retry_details: { path: "/srv/semaphore/compose.yaml", port: 3000, storage: "bind mount" } };
    const bytes = new TextEncoder().encode(JSON.stringify({ type: "done", result }) + "\n");
    let sent = false;
    return { ok: true, body: { getReader: () => ({ read: async () => sent ? { done: true } : (sent = true, { done: false, value: bytes }) }) } };
  };
  element("wizSemTarget").value = "replace-host";
  element("wizSemWebPort").value = "10000";
  assert.equal(await context.executeStackDeploy("semaphore", "docker"), false);
  assert.equal(payloads.length, 2);
  assert.match(prompts[1], /existing data is not copied/);
  assert.match(prompts[1], /compose\.playbook-studio\.yaml/);
  approveReplacement = true;
  assert.equal(await context.executeStackDeploy("semaphore", "docker"), true);
  assert.equal(payloads.length, 5);
  assert.equal(payloads[4].docker_replace_existing, true);
  assert.equal(payloads[4].docker_named_volume, true);
  assert.equal(payloads[4].docker_retry_token, "review-token");
  context.confirmAction = originalConfirm;
  context.apiJson = realApiJson;
});

test("wizard shows deployment paths only for Docker and TrueNAS", () => {
  for (const id of ["wizSemDetails", "wizGitDetails", "wizExistingPlaybooks"]) {
    element(id).querySelectorAll = () => [];
  }
  element("wizAnsibleCard").style = {};
  context.syncHostsFromWizard = () => {};
  element("wizSemChoice").value = "deploy-docker";
  element("wizGitChoice").value = "deploy-gitea-truenas";
  context.renderWizardOutputs();
  assert.match(element("wizSemDetails").innerHTML, /id="wizSemStoragePath"/);
  assert.match(element("wizGitDetails").innerHTML, /id="wizGitStoragePath"/);
  assert.match(element("wizSemDetails").innerHTML, /id="wizSemWebPort" value="10000"/);
  assert.match(element("wizGitDetails").innerHTML, /id="wizGitWebPort" value="10001"/);
  element("wizSemChoice").value = "deploy-lxc";
  element("wizGitChoice").value = "deploy-gitea-lxc";
  context.renderWizardOutputs();
  assert.doesNotMatch(element("wizSemDetails").innerHTML, /id="wizSemStoragePath"/);
  assert.doesNotMatch(element("wizGitDetails").innerHTML, /id="wizGitStoragePath"/);
  assert.match(element("wizSemDetails").innerHTML, /id="wizSemWebPort" value="10000"/);
  assert.match(element("wizGitDetails").innerHTML, /id="wizGitWebPort" value="10001"/);
  context.syncHostsFromWizard = realSyncHostsFromWizard;
});

test("wizard keeps Git independent when Semaphore is skipped", () => {
  for (const id of ["wizSemDetails", "wizGitDetails", "wizExistingPlaybooks"]) {
    element(id).querySelectorAll = () => [];
  }
  element("wizAnsibleCard").style = {};
  element("wizSemChoice").value = "skip";
  element("wizGitChoice").value = "existing-git";
  element("wizRepoExists").value = "yes";
  element("wizRepoUrl").value = "https://git.example.test/team/playbooks.git";
  context.renderWizardOutputs();
  assert.notEqual(element("wizGitChoice").disabled, true);
  assert.match(element("wizGitDetails").innerHTML, /wizRepoExists/);
  assert.equal(element("wizardTestSemaphore").classList.hidden, true);
  assert.equal(element("wizardTestGit").classList.hidden, false);
  assert.equal(element("setGitRepoUrl").value, "https://git.example.test/team/playbooks.git");
  assert.match(element("wizardHandoffGuide").textContent, /push.*Git/i);
  element("wizGitChoice").value = "skip";
  context.renderWizardOutputs();
  assert.equal(element("wizardTestSemaphore").classList.hidden, true);
  assert.equal(element("wizardTestGit").classList.hidden, true);
  assert.match(element("wizardHandoffGuide").textContent, /download/);
});

test("wizard shows connection tests only beside existing-service choices", () => {
  for (const id of ["wizSemDetails", "wizGitDetails", "wizExistingPlaybooks"]) {
    element(id).querySelectorAll = () => [];
  }
  element("wizAnsibleCard").style = {};
  element("wizSemChoice").value = "deploy-docker";
  element("wizGitChoice").value = "deploy-gitea-docker";
  context.renderWizardOutputs();
  assert.equal(element("wizardTestSemaphore").classList.hidden, true);
  assert.equal(element("wizardTestGit").classList.hidden, true);
  element("wizSemChoice").value = "existing";
  element("wizGitChoice").value = "existing-git";
  context.renderWizardOutputs();
  assert.equal(element("wizardTestSemaphore").classList.hidden, false);
  assert.equal(element("wizardTestGit").classList.hidden, false);
});

test("Semaphore health labels a successful ping as reachability rather than installation", async () => {
  for (const id of ["topSemHealth", "topSemHealthVal", "topGitHealth", "topGitHealthVal"]) {
    element(id).style = {};
  }
  const savedCheck = context.checkServicesHealth;
  const savedUpdates = context.checkServicesUpdates;
  context.checkServicesHealth = realCheckServicesHealth;
  context.checkServicesUpdates = () => {};
  context.apiJson = async () => ({
    semaphore: { status: "ok", url: "http://host", http_code: 200 },
    gitea: { status: "unconfigured" },
  });
  await context.checkServicesHealth();
  assert.equal(element("topSemHealthVal").textContent, "Reachable");
  assert.match(element("topSemHealth").title, /installation and authentication not verified/);
  context.checkServicesHealth = savedCheck;
  context.checkServicesUpdates = savedUpdates;
  context.apiJson = realApiJson;
});

test("wizard saves Git configuration even when Semaphore is skipped", async () => {
  const originalLoad = context.loadSettingsToUi;
  const originalHealth = context.checkServicesHealth;
  context.loadSettingsToUi = () => {};
  context.checkServicesHealth = () => {};
  vm.runInContext('currentView = "wizard"; cachedSettingsMeta = {};', context);
  element("wizSemChoice").value = "skip";
  element("wizGitChoice").value = "existing-git";
  element("wizRepoExists").value = "no";
  element("wizGiteaUrl").value = "https://git.example.test";
  element("setAiResponseTimeout").value = "120";
  let payload;
  context.apiJson = async (_url, options) => {
    if (options?.method === "POST") payload = JSON.parse(options.body);
    return {};
  };
  try {
    assert.equal(await context.persistSettings(true), true);
    assert.equal(payload.gitea_url, "https://git.example.test");
    assert.equal(payload.git_repo_url, "");
  } finally {
    vm.runInContext('currentView = "blank";', context);
    context.loadSettingsToUi = originalLoad;
    context.checkServicesHealth = originalHealth;
    context.apiJson = realApiJson;
  }
});

test("SSH probes check each Docker folder and keep LXC authentication-only", async () => {
  const payloads = [];
  let folder = { status: "writable", message: "Folder writable" };
  context.apiJson = async (_url, options) => {
    payloads.push(JSON.parse(options.body));
    return { port_open: true, auth_ok: true, folder };
  };
  try {
    for (const [type, prefix, choice, badge, help] of [
      ["sem", "Sem", "deploy-docker", "semSshProbeBadge", "semSshHelpBox"],
      ["git", "Git", "deploy-gitea-docker", "gitSshProbeBadge", "gitSshHelpBox"],
    ]) {
      element(`wiz${prefix}Choice`).value = choice;
      element(`wiz${prefix}StoragePath`).value = `/srv/${type} folder`;
      folder = { status: "writable", message: "Folder writable" };
      await context.testTargetSsh(type);
      assert.equal(payloads.at(-1).storage_path, `/srv/${type} folder`);
      assert.match(element(badge).textContent, /SSH OK.*Folder Writable/);
      assert.match(element(help).textContent, /SSH user, not the service container/);
      folder = { status: "parent_writable", message: "Folder does not exist; parent is writable" };
      await context.testTargetSsh(type);
      assert.match(element(badge).className, /b-warn/);
      assert.match(element(help).textContent, /does not exist/);
      folder = { status: "not_writable", message: "Permission denied" };
      await context.testTargetSsh(type);
      assert.match(element(badge).className, /b-err/);
      assert.match(element(help).textContent, /Permission denied/);
      context.clearTargetSshProbe(type);
      assert.equal(element(badge).classList.hidden, true);
    }
    element("wizSemChoice").value = "deploy-lxc";
    await context.testTargetSsh("sem");
    assert.equal("storage_path" in payloads.at(-1), false);
    assert.equal(element("semSshProbeBadge").textContent, "SSH Connected (Auth OK)");
    element("wizGitChoice").value = "deploy-gitea-lxc";
    await context.testTargetSsh("git");
    assert.equal("storage_path" in payloads.at(-1), false);
    assert.equal(element("gitSshProbeBadge").textContent, "SSH Connected (Auth OK)");
    element("wizGitChoice").value = "deploy-gitea-docker";
    element("wizGitStoragePath").value = "";
    folder = { status: "writable", message: "Folder writable" };
    await context.testTargetSsh("git");
    assert.equal(payloads.at(-1).storage_path, "/opt/gitea");
  } finally {
    context.apiJson = realApiJson;
  }
});

test("SSH probe ignores results for edited connection details", async () => {
  let finish;
  context.apiJson = () => new Promise(resolve => { finish = resolve; });
  try {
    element("wizSemChoice").value = "deploy-docker";
    const pending = context.testTargetSsh("sem");
    context.clearTargetSshProbe("sem");
    finish({ auth_ok: true, folder: { status: "writable", message: "Folder writable" } });
    await pending;
    assert.equal(element("semSshProbeBadge").classList.hidden, true);
  } finally {
    context.apiJson = realApiJson;
  }
});

test("TrueNAS discovery keeps credentials out of wizard state and deployment is blocked", async () => {
  let discovery;
  let deployment;
  context.apiJson = async (url, options) => {
    if (url === "/api/truenas/storage") {
      discovery = JSON.parse(options.body);
      return { candidates: [{ path: "/mnt/fast/apps", media: "SSD", status: "ONLINE" }] };
    }
    return {};
  };
  element("wizSemTrueNASUrl").value = "https://nas.test";
  element("wizSemTrueNASUser").value = "api-user";
  element("wizSemTrueNASKey").value = "secret";
  await context.discoverTrueNASStorage("semaphore");
  assert.equal(discovery.api_key, "secret");
  assert.equal(element("wizSemTrueNASKey").value, "");
  assert.match(element("wizSemTrueNASDatasets").innerHTML, /\/mnt\/fast\/apps \(SSD, ONLINE\)/);
  assert.equal(context.collectWizardState().wizSemTrueNASKey, undefined);
  element("wizSemTarget").value = "nas.test";
  element("wizSemStoragePath").value = "/mnt/fast/apps";
  element("wizSemTrueNASKey").value = "secret";
  context.TextDecoder = TextDecoder;
  context.fetch = async (_url, options) => {
    deployment = JSON.parse(options.body);
    const bytes = new TextEncoder().encode(JSON.stringify({
      type: "done", result: { success: true, url: "http://nas.test:3000", dir: deployment.storage_path },
    }) + "\n");
    let sent = false;
    return { ok: true, body: { getReader: () => ({ read: async () => sent ? { done: true } : (sent = true, { done: false, value: bytes }) }) } };
  };
  assert.equal(await context.executeStackDeploy("semaphore", "truenas"), false);
  assert.equal(deployment, undefined);
  assert.equal(element("wizSemTrueNASKey").value, "secret");
  context.apiJson = realApiJson;
});

test("TrueNAS installation choices stay disabled for restored settings and scanned hosts", () => {
  assert.match(html, /<option value="deploy-truenas" disabled>[^<]*\(coming soon\)<\/option>/);
  assert.match(html, /<option value="deploy-gitea-truenas" disabled>[^<]*\(coming soon\)<\/option>/);
  element("wizMode").value = "do-it-all";
  context.applyWizardStateToUi({ wizSemChoice: "deploy-truenas", wizGitChoice: "deploy-gitea-truenas" });
  assert.match(element("wizSemDetails").innerHTML, /coming soon/i);
  assert.match(element("wizGitDetails").innerHTML, /coming soon/i);
  assert.match(element("wizPreview").textContent, /Semaphore \(TrueNAS\): coming soon/);
  assert.match(element("wizPreview").textContent, /Gitea \(TrueNAS\): coming soon/);
  assert.doesNotMatch(element("deployActionArea").innerHTML, /executeStackDeploy|executeBothDeploys/);
  assert.match(element("wizNextStepArea").innerHTML, /disabled/);

  element("wizSemChoice").value = "deploy-docker";
  element("wizGitChoice").value = "existing-git";
  context.pickScannedHost("sem", "nas.test", false, true, false);
  context.pickScannedHost("git", "nas.test", false, true, false);
  assert.equal(element("wizSemChoice").value, "deploy-docker");
  assert.equal(element("wizGitChoice").value, "existing-git");
});

test("Studio update indicator distinguishes updates, development builds, and failures", async () => {
  context.apiJson = async () => ({ current_version: "v0.1.0", latest_version: "v0.2.0", update_available: true });
  await context.checkStudioUpdates();
  assert.equal(element("studioVersion").textContent, "v0.1.0");
  assert.equal(element("studioUpdateBadge").classList.hidden, false);
  assert.match(element("studioUpdateStatus").textContent, /Update available: v0.2.0/);

  context.apiJson = async () => ({ current_version: "development", latest_version: "v0.2.0", update_available: null });
  await context.checkStudioUpdates();
  assert.equal(element("studioUpdateBadge").classList.hidden, true);
  assert.match(element("studioUpdateStatus").textContent, /no comparable release version/);

  context.apiJson = async () => { throw new Error("offline"); };
  await context.checkStudioUpdates();
  assert.match(element("studioUpdateStatus").textContent, /unavailable: offline/);
  context.apiJson = realApiJson;
});

test("filename and path edits stay synchronized without losing the directory", () => {
  vm.runInContext(`
    draftSession = { id: "one", name: "old.yml", path: "playbooks/nested/old.yml", idea: "", detected_hosts: [], target: "all" };
    activeId = "one";
    renderDetectedHostInputs = () => {};
  `, context);

  context.updatePlaybookLocation("name", "initial-setup.yml");
  assert.equal(element("step1Path").value, "playbooks/nested/initial-setup.yml");
  assert.equal(element("activePathLabel").textContent, "playbooks/nested/initial-setup.yml");

  element("step1Path").value = "new-folder/renamed.yaml";
  context.updatePlaybookLocation("path", element("step1Path").value);
  assert.equal(element("step1Filename").value, "renamed.yaml");
  context.onIdeaInput("a different description");
  assert.equal(element("step1Path").value, "new-folder/renamed.yaml");
  assert.equal(vm.runInContext("draftSession.path", context), "new-folder/renamed.yaml");

  context.updatePlaybookLocation("path", "new-folder/");
  assert.equal(element("step1Filename").value, "");
  context.updatePlaybookLocation("name", "final.yml");
  assert.equal(element("step1Path").value, "new-folder/final.yml");
});

test("Semaphore handoff follows the selected mode and CLI-only setting", () => {
  vm.runInContext(`
    draftSession = { id: "handoff", path: "demo.yml", target: "all", yaml: "test", specifics: {}, detected_hosts: [] };
    activeId = "handoff";
    activeStep = 4;
    cachedSettingsMeta = { wizard_state: { wizSemChoice: "existing" } };
  `, context);
  element("sideMode").value = "do-it-all";
  context.renderStep();
  assert.match(element("stepContent").innerHTML, /Configure in Semaphore/);
  element("sideMode").value = "tell-me";
  context.renderStep();
  assert.doesNotMatch(element("stepContent").innerHTML, /Configure in Semaphore/);
  assert.match(element("stepContent").innerHTML, /register the repository/);
  element("sideMode").value = "hold-hands";
  vm.runInContext('cachedSettingsMeta.wizard_state.wizSemChoice = "skip"', context);
  context.renderStep();
  assert.doesNotMatch(element("stepContent").innerHTML, /Configure in Semaphore/);
  assert.match(element("stepContent").innerHTML, /Push .* to Git/);
  assert.match(element("stepContent").innerHTML, /ansible-playbook/);
  vm.runInContext('cachedSettingsMeta.wizard_state = { wizSemChoice: "existing", wizGitChoice: "skip" }', context);
  context.renderStep();
  assert.doesNotMatch(element("stepContent").innerHTML, /Push .* to Git|Configure in Semaphore/);
  assert.match(element("stepContent").innerHTML, /Git setup is skipped/);
  element("wizSemChoice").value = "skip";
  element("wizGitChoice").value = "deploy-gitea-docker";
  element("wizMode").value = "do-it-all";
  context.renderPreviewOnly();
  assert.match(element("deployActionArea").innerHTML, /Gitea/);
});

test("scanned hosts are added only when selected and are not duplicated", () => {
  vm.runInContext(`
    draftSession = { id: "scan", detected_hosts: [] };
    activeId = "scan";
    scannedHostSuggestions = [{ ip: "192.0.2.1", role: "Linux / SSH Host" }];
    rightTab = "yaml";
    toast = () => {};
  `, context);
  assert.equal(vm.runInContext("draftSession.detected_hosts.length", context), 0);
  context.addScannedHost(0);
  context.addScannedHost(0);
  assert.equal(vm.runInContext("draftSession.detected_hosts.length", context), 1);
  assert.equal(vm.runInContext("draftSession.detected_hosts[0].ip", context), "192.0.2.1");
});

test("completed setup can scan from the builder and select saved SSH hosts", async () => {
  context.renderDetectedHostInputs = realRenderDetectedHostInputs;
  vm.runInContext(`
    draftSession = { id: "scan-builder", detected_hosts: [] };
    activeId = "scan-builder";
    onboardingCompleted = true;
    cachedSettingsMeta = { wizard_state: { scanCidrs: "192.0.2.0/30" } };
    scannedHostsOpen = false;
    hostScanCidrs = null;
    hostScanLoading = false;
    networkScanInProgress = false;
    scannedHostSuggestions = [];
    rightTab = "yaml";
  `, context);
  const calls = [];
  let finishScan;
  context.apiJson = async (url, opts = {}) => {
    calls.push({ url, body: opts.body && JSON.parse(opts.body) });
    if (url === "/api/network/scan") return new Promise(resolve => { finishScan = resolve; });
    return { hosts: calls.length === 1 ? [] : [{ ip: "192.0.2.1", role: "Linux / SSH Host", ports: [22] }, { ip: "192.0.2.2", role: "Web", ports: [80] }] };
  };
  await context.loadScannedHosts();
  assert.equal(vm.runInContext("hostScanCidrs", context), "192.0.2.0/30");
  assert.match(element("detectedHostsBox").innerHTML, /No saved SSH hosts/);
  assert.equal(calls.length, 1);
  const pending = context.scanHostsFromBuilder();
  assert.equal(calls[1].url, "/api/network/scan");
  assert.equal(calls[1].body.cidrs, "192.0.2.0/30");
  assert.match(element("detectedHostsBox").innerHTML, /Scanning networks/);
  finishScan({ scanned: 2, hosts: [] });
  await pending;
  assert.equal(calls[2].url, "/api/network/hosts");
  assert.match(element("detectedHostsBox").innerHTML, /1 SSH host\(s\) saved/);
  assert.doesNotMatch(element("detectedHostsBox").innerHTML, /192.0.2.2/);
  assert.equal(vm.runInContext("draftSession.detected_hosts.length", context), 0);
  context.addScannedHost(0);
  assert.equal(vm.runInContext("draftSession.detected_hosts[0].ip", context), "192.0.2.1");
});

test("builder scan reports invalid input and scan failures without replacing suggestions", async () => {
  vm.runInContext(`
    hostScanCidrs = " ";
    hostScanLoading = false;
    networkScanInProgress = false;
  `, context);
  let calls = 0;
  context.apiJson = async () => { calls++; throw new Error("Invalid CIDR"); };
  await context.scanHostsFromBuilder();
  assert.equal(calls, 0);
  assert.match(element("detectedHostsBox").innerHTML, /Enter at least one subnet/);
  vm.runInContext('hostScanCidrs = "invalid";', context);
  await context.scanHostsFromBuilder();
  assert.equal(calls, 1);
  assert.match(element("detectedHostsBox").innerHTML, /Scan failed or could not be confirmed.*Invalid CIDR/);
  assert.match(element("detectedHostsBox").innerHTML, /192.0.2.1/);
});

test("settings can scan, show all saved hosts, and edit or remove a host", async () => {
  vm.runInContext(`
    networkScanInProgress = false;
    hostScanLoading = false;
    networkHostUpdateInProgress = false;
    cachedSettingsMeta = { wizard_state: { scanCidrs: "192.0.2.0/30" } };
  `, context);
  element("settingsScanCidrs").value = "192.0.2.0/30";
  element("closeNetworkHostsBtn").focus = () => {};
  element("manageHostsBtn").focus = () => {};
  let hosts = [
    { ip: "192.0.2.1", role: "SSH", ports: [22], name: "", notes: "" },
    { ip: "192.0.2.2", role: "Web", ports: [80], name: "", notes: "" },
  ];
  context.apiJson = async (url, opts = {}) => {
    if (url === "/api/network/scan") return { hosts, scanned: 2 };
    if (url === "/api/network/hosts") return { hosts: hosts.map(host => ({ ...host })), cidrs: "192.0.2.0/30" };
    if (opts.method === "PUT") {
      hosts[1] = { ...hosts[1], ...JSON.parse(opts.body) };
      return { host: hosts[1] };
    }
    if (opts.method === "DELETE") {
      hosts = hosts.filter(host => host.ip !== "192.0.2.2");
      return { ok: true };
    }
    throw new Error("Unexpected request");
  };
  await context.scanHostsFromSettings();
  assert.match(element("settingsHostCount").textContent, /2 saved host/);
  assert.match(element("settingsScanStatus").textContent, /found 2 host/);
  await context.openNetworkHosts();
  assert.match(element("networkHostsList").innerHTML, /192.0.2.2/);
  await context.editNetworkHost(1);
  element("networkHostName").value = "NAS";
  element("networkHostNotes").value = "Storage";
  await context.saveNetworkHost(1);
  assert.match(element("networkHostsList").innerHTML, /NAS/);
  assert.match(element("networkHostsList").innerHTML, /Storage/);
  context.confirmAction = async () => true;
  await context.deleteNetworkHost(1);
  assert.match(element("settingsHostCount").textContent, /1 saved host/);
  assert.doesNotMatch(element("networkHostsList").innerHTML, /NAS/);
  await context.closeNetworkHosts();
});

test("settings reports failed scans and preserves unsaved host edits on save failure", async () => {
  vm.runInContext(`
    networkScanInProgress = false; hostScanLoading = false; networkHostUpdateInProgress = false;
    savedNetworkHosts = [{ ip: "192.0.2.8", role: "SSH", ports: [22], name: "", notes: "" }];
    editingNetworkHost = null;
  `, context);
  context.apiJson = async () => { throw new Error("Offline"); };
  element("settingsScanCidrs").value = "192.0.2.0/30";
  await context.scanHostsFromSettings();
  assert.match(element("settingsScanStatus").textContent, /Offline/);
  assert.equal(element("settingsScanBtn").disabled, false);
  await context.editNetworkHost(0);
  element("networkHostName").value = "Unsaved";
  element("networkHostNotes").value = "Notes";
  await context.saveNetworkHost(0);
  assert.match(element("networkHostsStatus").textContent, /Could not save host: Offline/);
  assert.equal(element("networkHostName").value, "Unsaved");
  assert.equal(vm.runInContext("savedNetworkHosts[0].name", context), "");
  vm.runInContext("editingNetworkHost = null", context);
});

test("host removal stops if the saved list changes while confirmation is open", async () => {
  vm.runInContext(`
    networkHostUpdateInProgress = false;
    savedNetworkHosts = [{ ip: "192.0.2.1", name: "", notes: "" }];
    editingNetworkHost = null;
  `, context);
  let resolveConfirm;
  let signalReady;
  const ready = new Promise(resolve => { signalReady = resolve; });
  context.confirmAction = () => new Promise(resolve => { resolveConfirm = resolve; signalReady(); });
  let requested = false;
  context.apiJson = async () => { requested = true; };
  const pending = context.deleteNetworkHost(0);
  await ready;
  vm.runInContext('savedNetworkHosts = [{ ip: "192.0.2.2", name: "", notes: "" }]', context);
  resolveConfirm(true);
  await pending;
  assert.equal(requested, false);
  assert.equal(vm.runInContext("savedNetworkHosts[0].ip", context), "192.0.2.2");
});

test("an older host-list response cannot overwrite a saved edit", async () => {
  vm.runInContext(`
    networkHostUpdateInProgress = false;
    savedNetworkHosts = [{ ip: "192.0.2.8", role: "SSH", ports: [22], name: "", notes: "" }];
    editingNetworkHost = 0;
  `, context);
  let resolveList;
  context.apiJson = (url, opts = {}) => {
    if (url === "/api/network/hosts") return new Promise(resolve => { resolveList = resolve; });
    if (opts.method === "PUT") return Promise.resolve({ host: { ip: "192.0.2.8", role: "SSH", ports: [22], name: "Saved", notes: "" } });
  };
  element("networkHostName").value = "Saved";
  element("networkHostNotes").value = "";
  const pending = context.refreshNetworkHosts();
  await context.saveNetworkHost(0);
  resolveList({ hosts: [{ ip: "192.0.2.8", role: "SSH", ports: [22], name: "", notes: "" }] });
  await assert.rejects(pending, /changed while loading/);
  assert.equal(vm.runInContext("savedNetworkHosts[0].name", context), "Saved");
});

test("Semaphore setup requires review and invalidates approval after edits", async () => {
  vm.runInContext(`
    draftSession = { id: "setup", path: "playbooks/demo.yml", yaml: "pushed", target: "all", detected_hosts: [] };
    activeId = "setup";
    semaphoreSetupApproval = null;
  `, context);
  element("semProject").value = "1";
  element("semInventory").value = "30";
  element("semExtraVars").value = '{"NTP_SERVER":"ntp.test"}';
  element("semEnvironment").value = '{"ANSIBLE_FORKS":"15"}';
  const calls = [];
  context.apiJson = async (url, opts) => {
    calls.push({ url, body: JSON.parse(opts.body) });
    return url.endsWith("preview") ? { project: "Home", changes: ["Reuse inventory"], approval: "signed" }
      : { completed: ["task template configured"] };
  };
  await context.applySemaphoreSetup();
  assert.equal(calls.length, 0);
  await context.previewSemaphoreSetup();
  assert.match(element("semSetupReview").textContent, /Reuse inventory/);
  assert.equal(element("semaphoreApply").disabled, false);
  context.invalidateSemaphoreReview();
  await context.applySemaphoreSetup();
  assert.equal(calls.length, 1);
  await context.previewSemaphoreSetup();
  await context.applySemaphoreSetup();
  assert.equal(calls[2].body.approval, "signed");
  assert.equal(calls[2].body.inventory_id, 30);
});

test("selecting a discovered AI service does not carry an unsaved key to it", () => {
  vm.runInContext(`
    renderPreviewOnly = () => {};
    toast = () => {};
  `, context);
  element("setAiFlavor").value = "Google Gemini";
  element("setAiUrl").value = "https://old.example/v1";
  element("setAiKey").value = "unsaved-key";
  context.setDiscoveredAi("http://new.example:3000/api");
  assert.equal(element("setAiKey").value, "");
});

test("generation displays a persistent error for missing YAML and updates the preview on success", async () => {
  vm.runInContext(`
    draftSession = { id: "two", yaml: "starter", idea: "test", target: "all", path: "test.yml", specifics: {}, chat: [] };
    activeId = "two";
    toast = () => {};
    renderRightPane = () => { document.getElementById("yamlEditor").value = activeSession().yaml; };
    renderChat = () => {};
    setStep = n => { activeStep = n; };
    saveCurrentSession = async () => true;
    confirmAction = async () => true;
    apiJson = async () => ({});
  `, context);
  await context.generatePlaybookAi();
  assert.equal(vm.runInContext("draftSession.yaml", context), "starter");
  assert.match(element("generationError").textContent, /did not contain playbook YAML/);
  assert.equal(element("generationError").classList.hidden, false);

  vm.runInContext('apiJson = async () => ({ yaml: "- hosts: all\\n  tasks: []\\n", summary: "Done" });', context);
  await context.generatePlaybookAi();
  assert.equal(element("yamlEditor").value, "- hosts: all\n  tasks: []\n");
  assert.equal(vm.runInContext("activeStep", context), 3);
  assert.equal(element("generationError").classList.hidden, true);
});

test("generation sends existing YAML for review and never replaces it after cancellation or edits", async () => {
  vm.runInContext(`
    draftSession = { id: "generation-review", yaml: "existing variables", idea: "test", target: "all", path: "test.yml", specifics: {}, chat: [] };
    activeId = "generation-review";
  `, context);
  let body, reviewed;
  context.apiJson = async (_url, opts) => {
    body = JSON.parse(opts.body);
    return { yaml: "proposed YAML", summary: "Changed a task" };
  };
  context.confirmAction = async (_message, review) => { reviewed = review; return false; };
  await context.generatePlaybookAi();
  assert.equal(body.current_yaml, "existing variables");
  assert.equal(reviewed.explanation, "Changed a task");
  assert.equal(reviewed.yaml, "proposed YAML");
  assert.equal(vm.runInContext("draftSession.yaml", context), "existing variables");

  context.confirmAction = async () => {
    vm.runInContext('draftSession.yaml = "manual edit";', context);
    return true;
  };
  await context.generatePlaybookAi();
  assert.equal(vm.runInContext("draftSession.yaml", context), "manual edit");
});

test("generation does not overwrite edits made while the AI is working", async () => {
  vm.runInContext(`
    draftSession = { id: "generation-race", yaml: "original", idea: "test", target: "all", path: "test.yml", specifics: {}, chat: [] };
    activeId = "generation-race";
  `, context);
  let resolve;
  context.apiJson = () => new Promise(done => { resolve = done; });
  let reviewed = false;
  context.confirmAction = async () => { reviewed = true; return true; };
  const pending = context.generatePlaybookAi();
  vm.runInContext('draftSession.yaml = "manual edit";', context);
  resolve({ yaml: "AI result" });
  await pending;
  assert.equal(vm.runInContext("draftSession.yaml", context), "manual edit");
  assert.equal(reviewed, false);
});

test("style example selection previews safely and enforces UTF-8 limits", async () => {
  const dialog = element("styleExamplesDialog");
  let onClose;
  let checked = [];
  dialog.addEventListener = (_type, callback) => { onClose = callback; };
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; onClose(); };
  dialog.querySelectorAll = () => checked.map(index => ({ dataset: { exampleIndex: String(index) } }));
  const candidates = [
    { name: "<unsafe>", path: "one.yml", yaml: "é".repeat(8193) },
    ...Array.from({ length: 3 }, (_, i) => ({ name: `two${i}`, path: `${i}.yml`, yaml: "x".repeat(11000) })),
  ];
  const pending = context.chooseStyleExamples(candidates);
  assert.match(element("styleExamplesList").innerHTML, /&lt;unsafe&gt;/);
  assert.doesNotMatch(element("styleExamplesList").innerHTML, /ééé/);
  let preview = { textContent: "" };
  context.previewStyleExample({ open: true, querySelector: () => preview }, 0);
  assert.equal(preview.textContent, candidates[0].yaml);
  checked = [0];
  element("styleExamplesContinue").onclick();
  assert.match(element("styleExamplesError").textContent, /16 KiB/);
  checked = [1, 2, 3];
  element("styleExamplesContinue").onclick();
  assert.match(element("styleExamplesError").textContent, /32 KiB/);
  checked = [0, 1, 2, 3];
  element("styleExamplesContinue").onclick();
  assert.match(element("styleExamplesError").textContent, /3 examples/);
  checked = [1];
  element("styleExamplesContinue").onclick();
  assert.deepEqual(Array.from(await pending), [candidates[1].yaml]);

  const cancelled = context.chooseStyleExamples(candidates);
  element("styleExamplesCancel").onclick();
  assert.equal(await cancelled, null);
});

test("generation and both refinements select examples separately for each request", async () => {
  vm.runInContext(`
    sessions = [
      { id: "import-one", name: "one.yml", path: "one.yml", yaml: "style one" },
      { id: "local", name: "local.yml", path: "local.yml", yaml: "not imported" },
      { id: "import-active", name: "active.yml", path: "active.yml", yaml: "original" }
    ];
    draftSession = { id: "import-active", yaml: "original", idea: "test", target: "all", path: "active.yml", specifics: {}, chat: [] };
    activeId = "import-active";
    renderRightPane = () => {};
    renderChat = () => {};
    setStep = () => {};
    saveCurrentSession = async () => true;
    toast = () => {};
  `, context);
  const originalChoose = context.chooseStyleExamples;
  const requests = [];
  const selections = [["style one"], [], ["style one"], null];
  context.chooseStyleExamples = async candidates => {
    assert.deepEqual(Array.from(candidates, item => item.name), ["one.yml"]);
    return selections.shift();
  };
  context.confirmAction = async () => true;
  context.apiJson = async (url, opts) => {
    requests.push({ url, body: JSON.parse(opts.body) });
    return { yaml: "proposed", reply: "Done", summary: "Done", lint: [], resolved_rules: [], rules_verified: true };
  };
  try {
    await context.generatePlaybookAi();
    assert.deepEqual(requests[0].body.style_examples, ["style one"]);
    element("chatInput").value = "Refine";
    await context.sendChat();
    assert.deepEqual(requests[1].body.style_examples, []);
    await context.refineLintFindings();
    assert.deepEqual(requests[2].body.style_examples, ["style one"]);
    element("chatInput").value = "Keep this request";
    await context.sendChat();
    assert.equal(requests.length, 3);
    assert.equal(element("chatInput").value, "Keep this request");
  } finally {
    context.chooseStyleExamples = originalChoose;
    vm.runInContext("sessions = []", context);
  }
});

test("editing the playbook while selecting examples prevents the request", async () => {
  const originalChoose = context.chooseStyleExamples;
  const calls = [];
  context.apiJson = async url => { calls.push(url); return {}; };
  try {
    for (const action of ["generatePlaybookAi", "sendChat", "refineLintFindings"]) {
      vm.runInContext(`
        sessions = [{ id: "import-style", name: "style.yml", path: "style.yml", yaml: "style" }];
        draftSession = { id: "active", yaml: "original", idea: "test", target: "all", path: "active.yml", specifics: {}, chat: [] };
        activeId = "active"; toast = () => {}; renderChat = () => {};
      `, context);
      element("chatInput").value = "Refine";
      let finish;
      context.chooseStyleExamples = () => new Promise(resolve => { finish = resolve; });
      const pending = context[action]();
      vm.runInContext('draftSession.yaml = "manual edit"', context);
      finish(["style"]);
      await pending;
      assert.equal(vm.runInContext("draftSession.yaml", context), "manual edit");
    }
    assert.deepEqual(calls, []);
  } finally {
    context.chooseStyleExamples = originalChoose;
    vm.runInContext("sessions = []", context);
  }
});

test("the stop button cancels an active generation", async () => {
  vm.runInContext(`
    draftSession = { id: "three", yaml: "starter", idea: "test", target: "all", path: "test.yml", specifics: {}, chat: [] };
    activeId = "three";
  `, context);
  context.apiJson = (_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener("abort", () => {
      const error = new Error("aborted");
      error.name = "AbortError";
      reject(error);
    });
  });
  const generation = context.generatePlaybookAi();
  context.stopGeneration();
  await generation;
  assert.equal(element("generationError").textContent, "AI generation stopped.");
  assert.equal(vm.runInContext("draftSession.yaml", context), "starter");
});

test("malformed AI response is collapsed, rendered as text, and cleared on retry", async () => {
  vm.runInContext(`
    draftSession = { id: "four", yaml: "starter", idea: "test", target: "all", path: "test.yml", specifics: {}, chat: [] };
    activeId = "four";
  `, context);
  context.apiJson = realApiJson;
  context.fetch = async () => ({
    ok: false,
    status: 502,
    json: async () => ({ detail: { message: "Invalid JSON", ai_response: '<img src=x onerror="bad()">' } }),
  });
  await context.generatePlaybookAi();
  assert.match(element("generationError").textContent, /Invalid JSON/);
  assert.equal(element("generationResponseBox").classList.hidden, false);
  assert.equal(element("generationResponseBox").open, false);
  assert.equal(element("generationResponse").textContent, '<img src=x onerror="bad()">');

  context.fetch = async () => ({ ok: false, status: 504, json: async () => ({ detail: "Timed out" }) });
  await context.generatePlaybookAi();
  assert.equal(element("generationResponseBox").classList.hidden, true);
  assert.equal(element("generationResponse").textContent, "");
  assert.match(element("generationError").textContent, /Timed out/);
});

test("lint refinement asks before saving resolved rules", async () => {
  vm.runInContext(`
    draftSession = { id: "lint", yaml: "old", chat: [] };
    activeId = "lint";
    renderRightPane = () => {};
    renderChat = () => {};
    saveCurrentSession = async () => true;
    toast = () => {};
  `, context);
  const calls = [];
  context.apiJson = async (url, opts) => {
    calls.push({ url, body: opts?.body ? JSON.parse(opts.body) : null });
    if (url === "/api/ai/refine-lint") return { yaml: "new", reply: "Fixed", lint: [{ level: "ok", message: "Passed" }], rules_verified: true, resolved_rules: ["custom:injected-facts"] };
    return { rules: ["custom:injected-facts"] };
  };
  let answers = [true, false];
  context.confirmAction = async () => answers.shift();
  await context.refineLintFindings();
  assert.equal(vm.runInContext("draftSession.yaml", context), "new");
  assert.equal(element("lintRefineProgress").classList.hidden, true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.yaml, "old");
  assert.match(element("lintRefineStatus").textContent, /approval was declined/);

  vm.runInContext('draftSession.yaml = "old";', context);
  answers = [true, true];
  await context.refineLintFindings();
  assert.equal(calls[2].url, "/api/ai/lint-lessons");
  assert.deepEqual(calls[2].body.rules, ["custom:injected-facts"]);
  assert.match(element("lintRefineStatus").textContent, /Approved rules remembered/);
});

test("lint refinement does not overwrite edits made while AI is working", async () => {
  vm.runInContext(`
    draftSession = { id: "editing", yaml: "original", chat: [] };
    activeId = "editing";
  `, context);
  let resolve;
  const calls = [];
  context.apiJson = url => {
    calls.push(url);
    return new Promise(r => { resolve = r; });
  };
  const pending = context.refineLintFindings();
  vm.runInContext('draftSession.yaml = "user edit";', context);
  resolve({ yaml: "AI result", reply: "Fixed", rules_verified: true, resolved_rules: ["custom:injected-facts"] });
  await pending;
  assert.equal(vm.runInContext("draftSession.yaml", context), "user edit");
  assert.equal(element("lintRefineProgress").classList.hidden, true);
  assert.deepEqual(calls, ["/api/ai/refine-lint"]);
});

test("lint refinement does not overwrite edits made while confirmation is open", async () => {
  vm.runInContext('draftSession = { id: "confirm-race", yaml: "original", chat: [] }; activeId = "confirm-race";', context);
  context.apiJson = async () => ({ yaml: "AI result", reply: "Fixed", lint: [], resolved_rules: [] });
  let confirm;
  let signalReady;
  const ready = new Promise(resolve => { signalReady = resolve; });
  context.confirmAction = () => new Promise(resolve => { confirm = resolve; signalReady(); });
  const pending = context.refineLintFindings();
  await ready;
  vm.runInContext('draftSession.yaml = "user edit";', context);
  confirm(true);
  await pending;
  assert.equal(vm.runInContext("draftSession.yaml", context), "user edit");
  assert.match(element("lintRefineStatus").textContent, /not applied/);
});

test("manual refinement sends compatible prior chat roles without duplicating the request", async () => {
  vm.runInContext(`
    draftSession = { id: "chat", yaml: "old", chat: [{ role: "ai", text: "Earlier reply" }] };
    activeId = "chat";
  `, context);
  element("chatInput").value = "Fix it";
  let body;
  context.apiJson = async (_url, opts) => {
    body = JSON.parse(opts.body);
    return { yaml: "updated", reply: "Done" };
  };
  context.confirmAction = async (_message, review) => {
    assert.equal(review.explanation, "Done");
    assert.equal(review.yaml, "updated");
    assert.equal(vm.runInContext("draftSession.yaml", context), "old");
    return true;
  };
  await context.sendChat();
  assert.deepEqual(body.history, [{ role: "assistant", content: "Earlier reply" }]);
  assert.equal(body.message, "Fix it");
  assert.equal(vm.runInContext("draftSession.yaml", context), "updated");
});

test("manual refinement does not overwrite edits made during review", async () => {
  vm.runInContext('draftSession = { id: "chat-race", yaml: "original", chat: [] }; activeId = "chat-race";', context);
  element("chatInput").value = "Refine";
  context.apiJson = async () => ({ yaml: "AI result", reply: "Changed a task" });
  context.confirmAction = async () => {
    vm.runInContext('draftSession.yaml = "manual edit";', context);
    return true;
  };
  await context.sendChat();
  assert.equal(vm.runInContext("draftSession.yaml", context), "manual edit");
});

test("font size changes the root scale and is saved", async () => {
  const oldRoot = context.document.documentElement;
  context.document.documentElement = { style: {} };
  vm.runInContext("cachedSettingsMeta = {}", context);
  element("setFontScale").value = "130";
  let body;
  context.apiJson = async (_url, opts) => { body = JSON.parse(opts.body); return { saved: true }; };
  try {
    await context.applyFontScale(true);
    assert.equal(context.document.documentElement.style.fontSize, "17.55px");
    assert.deepEqual(body, { font_scale: 130 });
  } finally {
    context.document.documentElement = oldRoot;
  }
});

test("older lint responses do not replace findings for the current YAML", async () => {
  vm.runInContext(`
    draftSession = { id: "lint-race", yaml: "old", chat: [] };
    activeId = "lint-race";
  `, context);
  const pending = [];
  const rendered = [];
  context.renderLintFindings = findings => rendered.push(findings[0].message);
  context.apiJson = () => new Promise(resolve => pending.push(resolve));
  const first = context.lintYamlServer("old");
  assert.equal(element("lintChecking").classList.hidden, false);
  vm.runInContext('draftSession.yaml = "new";', context);
  const second = context.lintYamlServer("new");
  pending[0]({ findings: [{ message: "old findings" }] });
  await first;
  assert.equal(element("lintChecking").classList.hidden, false);
  pending[1]({ findings: [{ message: "new findings" }] });
  await second;
  assert.equal(element("lintChecking").classList.hidden, true);
  assert.deepEqual(rendered, ["new findings"]);
  const third = context.lintYamlServer("new");
  vm.runInContext('draftSession.yaml = "newer";', context);
  const fourth = context.lintYamlServer("newer");
  pending[3]({ findings: [{ message: "newer findings" }] });
  await fourth;
  pending[2]({ findings: [{ message: "stale findings" }] });
  await third;
  assert.equal(element("lintChecking").classList.hidden, true);
  assert.deepEqual(rendered, ["new findings", "newer findings"]);
  context.renderLintFindings = realRenderLintFindings;
});

test("lint checking indicator stops when the request fails", async () => {
  vm.runInContext('draftSession = { id: "lint-error", yaml: "playbook" }; activeId = "lint-error";', context);
  context.apiJson = async () => { throw new Error("Offline"); };
  await context.lintYamlServer("playbook");
  assert.equal(element("lintChecking").classList.hidden, true);
  assert.match(element("lintPanel").innerHTML, /linter offline/i);
});

test("lint findings select only current, valid playbook lines", () => {
  vm.runInContext(`
    draftSession = { id: "locations", yaml: "first\\nsecond line\\nthird", chat: [] };
    activeId = "locations";
    rightTab = "yaml";
    scrollEditorToLine = () => {};
  `, context);
  const editor = element("yamlEditor");
  editor.value = "first\nsecond line\nthird";
  let selected = null;
  editor.focus = () => { editor.focused = true; };
  editor.setSelectionRange = (start, end) => { selected = [start, end]; };
  context.renderLintFindings([
    { level: "warn", message: "Bad option", line: 2 },
    { level: "warn", message: "Other file" },
    { level: "warn", message: "Invalid location", line: 99 },
  ]);
  assert.match(element("lintPanel").innerHTML, /onclick="goToLintLine\(2\)">Line 2: Bad option/);
  assert.equal((element("lintPanel").innerHTML.match(/class="lint-link"/g) || []).length, 1);
  context.goToLintLine(2);
  assert.equal(editor.focused, true);
  assert.deepEqual(selected, [6, 17]);
  selected = null;
  vm.runInContext('draftSession.yaml = "changed\\nsecond line\\nthird";', context);
  context.goToLintLine(2);
  assert.equal(selected, null);
  vm.runInContext('draftSession = { id: "other", yaml: "first\\nsecond line\\nthird", chat: [] }; activeId = "other";', context);
  context.goToLintLine(2);
  assert.equal(selected, null);
});

test("lint navigation uses the textarea's normalized line endings", () => {
  vm.runInContext(`
    draftSession = { id: "crlf", yaml: "first\\r\\nsecond\\r\\nthird", chat: [] };
    activeId = "crlf";
    rightTab = "yaml";
  `, context);
  const editor = element("yamlEditor");
  editor.value = "first\nsecond\nthird";
  let selected;
  editor.focus = () => {};
  editor.setSelectionRange = (start, end) => { selected = [start, end]; };
  context.renderLintFindings([{ level: "warn", message: "Warning", line: 2 }]);
  context.goToLintLine(2);
  assert.deepEqual(selected, [6, 12]);
});

test("declining a refinement preserves the playbook and does not remember rules", async () => {
  vm.runInContext(`
    draftSession = { id: "declined", yaml: "original", chat: [] };
    activeId = "declined";
  `, context);
  const calls = [];
  context.confirmAction = async () => false;
  context.apiJson = async url => {
    calls.push(url);
    return { yaml: "AI result", reply: "Fixed", lint: [], rules_verified: true, resolved_rules: ["custom:injected-facts"] };
  };
  await context.refineLintFindings();
  assert.equal(vm.runInContext("draftSession.yaml", context), "original");
  assert.equal(element("lintRefineProgress").classList.hidden, true);
  assert.deepEqual(calls, ["/api/ai/refine-lint"]);
  assert.match(element("lintRefineStatus").textContent, /not applied/);

  element("chatInput").value = "Refine";
  await context.sendChat();
  assert.equal(vm.runInContext("draftSession.yaml", context), "original");
});

test("lint refinement shows progress and leaves errors visible", async () => {
  vm.runInContext(`
    draftSession = { id: "progress", yaml: "original", chat: [] };
    activeId = "progress";
  `, context);
  let reject;
  context.apiJson = () => new Promise((_resolve, fail) => { reject = fail; });
  const pending = context.refineLintFindings();
  assert.equal(element("refineLintBtn").disabled, true);
  assert.equal(element("lintRefineProgress").classList.hidden, false);
  assert.equal(element("chatRefineProgress").classList.hidden, true);
  assert.match(element("lintRefineStatus").textContent, /preparing refinement/i);
  reject(new Error("Provider timed out"));
  await pending;
  assert.equal(element("refineLintBtn").disabled, false);
  assert.equal(element("lintRefineProgress").classList.hidden, true);
  assert.match(element("lintRefineStatus").textContent, /Provider timed out/);
  assert.equal(element("lintRefineStatus").dataset.state, "error");
});

test("refinement status events are decoded across chunks and errors remain visible", async () => {
  const encoder = new TextEncoder();
  const text = '{"type":"status","phase":"thinking"}\n{"type":"status","phase":"receiving"}\n{"type":"result","result":{"yaml":"café"}}\n';
  const bytes = encoder.encode(text);
  const cafe = bytes.indexOf(195);
  const chunks = [bytes.slice(0, 13), bytes.slice(13, cafe + 1), bytes.slice(cafe + 1)];
  let cancelled = false;
  const response = {
    headers: { get: () => "application/x-ndjson" },
    body: { getReader: () => ({
      async read() { return chunks.length ? { value: chunks.shift(), done: false } : { done: true }; },
      async cancel() { cancelled = true; },
      releaseLock() {},
    }) },
  };
  const phases = [];
  const result = await context.readRefinementStream(response, phase => phases.push(phase));
  assert.deepEqual(phases, ["thinking", "receiving"]);
  assert.equal(result.yaml, "café");
  assert.equal(cancelled, false);

  const errorBytes = [encoder.encode('{"type":"error","message":"Provider failed"}\n')];
  response.body.getReader = () => ({
    async read() { return errorBytes.length ? { value: errorBytes.shift(), done: false } : { done: true }; },
    async cancel() { cancelled = true; },
    releaseLock() {},
  });
  await assert.rejects(context.readRefinementStream(response, () => {}), /Provider failed/);
  assert.equal(cancelled, true);
});

test("chat and lint display provider phases only while refinement is active", async () => {
  vm.runInContext('draftSession = { id: "phases", yaml: "original", chat: [] }; activeId = "phases"; sessions = [];', context);
  context.confirmAction = async () => false;
  context.apiJson = async (url, opts) => {
    const status = element(url.endsWith("/chat") ? "chatRefineStatus" : "lintRefineStatus");
    opts.onProgress("thinking");
    assert.match(status.textContent, /provider reports.*thinking/i);
    opts.onProgress("receiving");
    assert.match(status.textContent, /receiving output/i);
    return { yaml: "proposed", reply: "Done", lint: [], resolved_rules: [] };
  };
  element("chatInput").value = "Refine";
  await context.sendChat();
  assert.equal(element("chatRefineStatus").classList.hidden, true);
  await context.refineLintFindings();
  assert.match(element("lintRefineStatus").textContent, /not applied/i);
});

test("manual refinement progress stops before confirmation and on failure", async () => {
  vm.runInContext(`
    draftSession = { id: "chat-progress", yaml: "original", chat: [] };
    activeId = "chat-progress";
  `, context);
  element("chatInput").value = "Refine";
  let resolve;
  context.apiJson = () => new Promise(done => { resolve = done; });
  context.confirmAction = async () => {
    assert.equal(element("chatRefineProgress").classList.hidden, true);
    return false;
  };
  const pending = context.sendChat();
  assert.equal(element("chatRefineProgress").classList.hidden, false);
  assert.equal(element("lintRefineProgress").classList.hidden, true);
  resolve({ yaml: "updated" });
  await pending;
  assert.equal(element("chatRefineProgress").classList.hidden, true);
  assert.equal(vm.runInContext("draftSession.yaml", context), "original");

  element("chatInput").value = "Retry";
  context.apiJson = async () => { throw new Error("Offline"); };
  await context.sendChat();
  assert.equal(element("chatRefineProgress").classList.hidden, true);
  assert.match(vm.runInContext("draftSession.chat.at(-1).text", context), /Offline/);
});

test("refinement explains when no rules can be remembered", async () => {
  vm.runInContext(`
    draftSession = { id: "no-lessons", yaml: "original", chat: [] };
    activeId = "no-lessons";
  `, context);
  let confirmations = 0;
  context.confirmAction = async () => { confirmations++; return true; };
  context.apiJson = async () => ({
    yaml: "updated", reply: "Reviewed",
    lint: [{ level: "warn", message: "Warning remains" }],
    rules_verified: true, resolved_rules: [],
  });
  await context.refineLintFindings();
  assert.equal(confirmations, 1);
  assert.match(element("lintRefineStatus").textContent, /1 lint finding\(s\) remain/);
  assert.match(element("lintRefineStatus").textContent, /nothing was remembered/);
});

test("start over refuses an active deployment and permits reset without cleanup", async () => {
  const calls = [];
  let active = true;
  let reloaded = false;
  context.location = { reload() { reloaded = true; } };
  context.apiJson = async (url, options) => {
    calls.push({ url, body: options?.body && JSON.parse(options.body) });
    if (url.endsWith("/attempts")) return { active, attempts: [] };
    if (url.endsWith("/review")) return { review_token: "review" };
    return { reset: true };
  };
  context.confirmAction = async () => true;
  await context.openStartOver();
  assert.equal(element("startOverConfirm").disabled, true);
  assert.match(element("startOverStatus").textContent, /active deployment/);
  active = false;
  await context.openStartOver();
  assert.equal(element("startOverConfirm").disabled, false);
  await context.restartSetup();
  assert.deepEqual(calls.at(-1).body.attempt_ids, []);
  assert.equal(calls.at(-1).body.delete_data, false);
  assert.equal(reloaded, true);
});

test("start over requires separate approval before deleting selected data", async () => {
  const attempt = { id: "a".repeat(32), app: "semaphore", method: "docker",
    resource: { host: "host", dir: "/deploy", volume: "managed" } };
  const calls = [];
  let confirmations = 0;
  context.apiJson = async (url, options) => {
    calls.push({ url, body: options?.body && JSON.parse(options.body) });
    if (url.endsWith("/attempts")) return { active: false, attempts: [attempt] };
    if (url.endsWith("/review")) return { review_token: "review" };
    return { reset: true };
  };
  context.confirmAction = async () => {
    assert.equal(element("startOverCancel").disabled, true);
    return ++confirmations === 1;
  };
  await context.openStartOver();
  element(`startOverAttempt-${attempt.id}`).checked = true;
  element(`startOverPassword-${attempt.id}`).value = "test-password";
  element("startOverDeleteData").checked = true;
  await context.restartSetup();
  assert.equal(confirmations, 2);
  assert.equal(element("startOverCancel").disabled, false);
  assert.equal(calls.some(call => call.url === "/api/settings/start-over"), false);
  assert.match(element("startOverStatus").textContent, /nothing was reset/);
  context.confirmAction = async () => true;
  await context.restartSetup();
  assert.equal(calls.at(-1).body.ssh_passwords[attempt.id], "test-password");
  assert.equal(calls.at(-1).body.delete_data, true);
});

test("start over warns that interrupted operations require manual inspection", async () => {
  const attempt = { id: "b".repeat(32), app: "gitea", method: "truenas",
    resource: { app_name: "managed-app", truenas_url: "https://nas", dir: "/mnt/data" } };
  let message = "";
  context.apiJson = async url => url.endsWith("/attempts")
    ? { active: false, attempts: [], interrupted: [attempt] } : { review_token: "review" };
  context.confirmAction = async text => { message = text; return false; };
  await context.openStartOver();
  assert.match(element("startOverAttempts").innerHTML, /Interrupted operations.*manual/i);
  await context.restartSetup();
  assert.match(message, /Interrupted operations require manual inspection/);
});

test("start over displays cleanup failures without reloading", async () => {
  let reloaded = false;
  context.location = { reload() { reloaded = true; } };
  context.apiJson = async url => {
    if (url.endsWith("/attempts")) return { active: false, attempts: [] };
    if (url.endsWith("/review")) return { review_token: "review" };
    throw new Error("Unverified resource");
  };
  context.confirmAction = async () => true;
  await context.openStartOver();
  await context.restartSetup();
  assert.equal(reloaded, false);
  assert.match(element("startOverStatus").textContent, /settings were preserved.*resources may already have been removed.*Unverified resource/);
  assert.equal(element("startOverConfirm").disabled, false);
});

test("start over explains mode-specific folder handling before confirmation", async () => {
  const attempt = { id: "c".repeat(32), app: "semaphore", method: "docker",
    resource: { host: "host", dir: "/deploy", folder_identity: "1:2" } };
  let mode = "hold-hands";
  const messages = [];
  context.apiJson = async url => url.endsWith("/attempts")
    ? { active: false, attempts: [attempt], mode }
    : { review_token: "review", mode };
  context.confirmAction = async text => { messages.push(text); return messages.length % 2 === 1; };
  await context.openStartOver();
  assert.match(element("startOverFolderPolicy").textContent, /remove unwanted deployment folders manually/i);
  element(`startOverAttempt-${attempt.id}`).checked = true;
  element("startOverDeleteData").checked = true;
  await context.restartSetup();
  assert.match(messages[1], /Host folders remain/);
  mode = "do-it-all";
  await context.openStartOver();
  assert.match(element("startOverFolderPolicy").textContent, /everything in them/);
  element(`startOverAttempt-${attempt.id}`).checked = true;
  element("startOverDeleteData").checked = true;
  await context.restartSetup();
  assert.match(messages[3], /folders and all their contents may also be permanently deleted/);
});

test("start over warns about successful deployments before resetting", async () => {
  const successful = [
    { app: "semaphore", method: "docker", resource: {} },
    { app: "gitea", method: "docker", resource: {} },
  ];
  let prompt = "";
  const calls = [];
  context.apiJson = async url => {
    calls.push(url);
    if (url.endsWith("/attempts")) return { active: false, attempts: [], successful, unverified: [] };
    return { review_token: "review", successful, unverified: [] };
  };
  context.confirmAction = async text => { prompt = text; return false; };
  await context.openStartOver();
  assert.match(element("startOverDeploymentStatus").textContent, /successful deployments: semaphore, gitea/i);
  assert.match(element("startOverDeploymentStatus").textContent, /should not need to start over/i);
  await context.restartSetup();
  assert.match(prompt, /not current health/i);
  assert.match(prompt, /services or their folders.*remove them manually/i);
  assert.equal(calls.includes("/api/settings/start-over"), false);
});

test("start over distinguishes failed attempts and older unverified deployments", async () => {
  const successful = [{ app: "gitea", method: "docker", resource: {} }];
  const attempts = [{ id: "d".repeat(32), app: "semaphore", method: "docker",
    resource: { host: "host", dir: "/deploy" } }];
  const unverified = [{ app: "semaphore", method: "docker" }];
  context.apiJson = async () => ({ active: false, attempts, successful, unverified });
  await context.openStartOver();
  const status = element("startOverDeploymentStatus").textContent;
  assert.match(status, /Other attempts may have failed/);
  assert.match(status, /successful completion was not recorded/);
  assert.doesNotMatch(status, /should not need to start over/);
});
