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
