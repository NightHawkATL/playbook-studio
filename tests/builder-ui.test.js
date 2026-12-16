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
  textContent: "",
  dataset: {},
  classList: {
    hidden: false,
    add(name) { if (name === "hidden") this.hidden = true; },
    remove(name) { if (name === "hidden") this.hidden = false; },
    toggle() {},
  },
};
const context = vm.createContext({
  AbortController,
  document: { getElementById: element, querySelectorAll: () => [] },
  window: { addEventListener() {} },
});
vm.runInContext(script, context);
const realApiJson = context.apiJson;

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
  context.window.confirm = () => answers.shift();
  await context.refineLintFindings();
  assert.equal(vm.runInContext("draftSession.yaml", context), "new");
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
  assert.deepEqual(calls, ["/api/ai/refine-lint"]);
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
  context.window.confirm = () => true;
  await context.sendChat();
  assert.deepEqual(body.history, [{ role: "assistant", content: "Earlier reply" }]);
  assert.equal(body.message, "Fix it");
  assert.equal(vm.runInContext("draftSession.yaml", context), "updated");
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
  vm.runInContext('draftSession.yaml = "new";', context);
  const second = context.lintYamlServer("new");
  pending[1]({ findings: [{ message: "new findings" }] });
  await second;
  pending[0]({ findings: [{ message: "old findings" }] });
  await first;
  assert.deepEqual(rendered, ["new findings"]);
});

test("declining a refinement preserves the playbook and does not remember rules", async () => {
  vm.runInContext(`
    draftSession = { id: "declined", yaml: "original", chat: [] };
    activeId = "declined";
  `, context);
  const calls = [];
  context.window.confirm = () => false;
  context.apiJson = async url => {
    calls.push(url);
    return { yaml: "AI result", reply: "Fixed", lint: [], rules_verified: true, resolved_rules: ["custom:injected-facts"] };
  };
  await context.refineLintFindings();
  assert.equal(vm.runInContext("draftSession.yaml", context), "original");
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
  assert.match(element("lintRefineStatus").textContent, /waiting for the AI/);
  reject(new Error("Provider timed out"));
  await pending;
  assert.equal(element("refineLintBtn").disabled, false);
  assert.match(element("lintRefineStatus").textContent, /Provider timed out/);
  assert.equal(element("lintRefineStatus").dataset.state, "error");
});

test("refinement explains when no rules can be remembered", async () => {
  vm.runInContext(`
    draftSession = { id: "no-lessons", yaml: "original", chat: [] };
    activeId = "no-lessons";
  `, context);
  let confirmations = 0;
  context.window.confirm = () => { confirmations++; return true; };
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
