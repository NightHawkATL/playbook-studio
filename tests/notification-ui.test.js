const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const html = fs.readFileSync(path.join(__dirname, "../app/static/index.html"), "utf8");
const script = html.split("<script>")[1].split("</script>")[0].replace(/initApp\(\);\s*$/, "");
const elements = {};
const element = id => elements[id] ||= {
  value: "",
  style: {},
  classList: {
    toggle(_name, hidden) { this.hidden = hidden; },
    add() {},
    remove() {},
  },
};
const context = vm.createContext({
  document: { getElementById: element, documentElement: { style: {} } },
  window: { addEventListener() {} },
});
vm.runInContext(script, context);

test("notification reminder uses the saved fields required by each provider", () => {
  const cases = [
    [{ notify_type: "gotify", has_notify_url: true }, false],
    [{ notify_type: "gotify", has_notify_url: true, has_notify_token: true }, true],
    [{ notify_type: "ntfy", has_notify_url: true }, true],
    [{ notify_type: "apprise", has_notify_url: true }, true],
    [{ notify_type: "pushbullet", has_notify_token: true }, true],
    [{ notify_type: "pushover", has_notify_token: true }, false],
    [{ notify_type: "pushover", has_notify_token: true, has_notify_user_key: true }, true],
    [{ notify_type: "none" }, false],
    [{ notify_type: "unknown" }, false],
  ];
  for (const [settings, configured] of cases) {
    context.updateNotificationSetupAlert(settings);
    assert.equal(element("notificationSetupAlert").classList.hidden, configured);
  }
});

test("notification settings link opens and focuses the provider field", async () => {
  let destination;
  let scrolled = false;
  let focused = false;
  context.switchView = view => { destination = view; return true; };
  element("notificationSettings").scrollIntoView = () => { scrolled = true; };
  element("setNotifyType").focus = () => { focused = true; };
  await context.openNotificationSettings();
  assert.equal(destination, "settings");
  assert.ok(scrolled && focused);
});

test("saved notification URL reappears after loading and switching providers back", () => {
  vm.runInContext(`
    onAiFlavorChange = () => {};
    applyAppearance = () => {};
    syncMode = () => {};
    refreshSettingsChecks = s => { if (s) cachedSettingsMeta = s; };
  `, context);
  const settings = { notify_type: "gotify", notify_url: "https://example.test", has_notify_url: true };
  context.loadSettingsToUi(settings);
  assert.equal(element("setNotifyUrl").value, settings.notify_url);

  element("setNotifyType").value = "ntfy";
  context.notificationTypeChanged();
  assert.equal(element("setNotifyUrl").value, "");

  element("setNotifyType").value = "gotify";
  context.notificationTypeChanged();
  assert.equal(element("setNotifyUrl").value, settings.notify_url);
  context.loadSettingsToUi(settings);
  assert.equal(element("setNotifyUrl").value, settings.notify_url);
});

test("model discovery selects a model and ignores stale provider results", async () => {
  vm.runInContext('toast = message => { document.getElementById("testToast").textContent = message; };', context);
  context.loadSettingsToUi({ ai_flavor: "Google Gemini" });
  context.apiJson = async () => ({ models: [{ id: "gemini-test", displayName: "Test <model>", description: "Test description" }] });
  await context.loadAiModels();
  assert.equal(element("aiModelsSelect").disabled, false);
  assert.match(element("aiModelsSelect").innerHTML, /Test &lt;model&gt;/);
  element("aiModelsSelect").value = "gemini-test";
  context.selectAiModel();
  assert.equal(element("setAiModel").value, "gemini-test");
  assert.equal(element("aiModelDescription").textContent, "Test description");
  await context.loadAiModels();
  assert.match(element("testToast").textContent, /Save or cancel/);

  context.loadSettingsToUi({ ai_flavor: "Google Gemini" });
  let resolve;
  context.apiJson = () => new Promise(done => { resolve = done; });
  const pending = context.loadAiModels();
  vm.runInContext("markUnsaved(); invalidateAiModels();", context);
  resolve({ models: [{ id: "old-model", displayName: "Old model", description: "" }] });
  await pending;
  assert.equal(element("aiModelsSelect").disabled, true);
  assert.doesNotMatch(element("aiModelsSelect").innerHTML, /old-model/);
});

test("AI connection errors retain full details in the wrapping status area", async () => {
  context.loadSettingsToUi({ ai_flavor: "Google Gemini" });
  const message = "Model unavailable: " + "x".repeat(500);
  context.apiJson = async () => { throw new Error(message); };
  await context.testAiConnection();
  assert.equal(element("aiTestStatusBadge").textContent, "Failed: " + message);
  assert.match(element("aiTestStatusBadge").className, /ai-test-status/);
  assert.equal(element("testToast").textContent, "AI test failed. See details in Settings.");
});

test("changing an AI URL clears an unsaved key before saving", () => {
  element("setAiKey").value = "unsaved-key";
  context.onAiUrlChange();
  assert.equal(element("setAiKey").value, "");
  assert.equal(element("aiKeyStatus").textContent, "(save to check)");
});

test("AI response timeout loads, saves, and rejects invalid input", async () => {
  vm.runInContext(`
    checkServicesHealth = () => {};
    toast = message => { document.getElementById("testToast").textContent = message; };
  `, context);
  context.loadSettingsToUi({});
  assert.equal(element("setAiResponseTimeout").value, 120);
  context.loadSettingsToUi({ ai_response_timeout: 300 });
  assert.equal(element("setAiResponseTimeout").value, 300);
  let saved;
  context.apiJson = async (_url, options) => {
    if (options?.method === "POST") saved = JSON.parse(options.body);
    return { ai_response_timeout: 300 };
  };
  element("setAiResponseTimeout").value = "300";
  assert.equal(await context.persistSettings(), true);
  assert.equal(saved.ai_response_timeout, 300);
  for (const invalid of ["", "0", "-1", "1.5", "9007199254740992"]) {
    element("setAiResponseTimeout").value = invalid;
    saved = undefined;
    assert.equal(await context.persistSettings(), false);
    assert.equal(saved, undefined);
    assert.match(element("testToast").textContent, /positive whole number/);
  }
});
