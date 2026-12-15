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
  document: { getElementById: element },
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

test("notification settings link opens and focuses the provider field", () => {
  let destination;
  let scrolled = false;
  let focused = false;
  context.switchView = view => { destination = view; return true; };
  element("notificationSettings").scrollIntoView = () => { scrolled = true; };
  element("setNotifyType").focus = () => { focused = true; };
  context.openNotificationSettings();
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
