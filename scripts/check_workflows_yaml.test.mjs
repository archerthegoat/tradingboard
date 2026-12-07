import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  DEFAULT_WORKFLOWS_DIR,
  REPO_ROOT,
  collectWorkflowFiles,
  validateWorkflowFile,
  validateWorkflowText,
} from "./check_workflows_yaml.mjs";

const SCRIPT_PATH = path.join(REPO_ROOT, "scripts", "check_workflows_yaml.mjs");

test("repository .github/workflows/*.{yml,yaml} parse cleanly", () => {
  const files = collectWorkflowFiles(DEFAULT_WORKFLOWS_DIR);
  assert.ok(files.some((f) => f.endsWith("ci.yml")));
  assert.ok(files.some((f) => f.endsWith("release.yml")));
  for (const filePath of files) {
    const doc = validateWorkflowFile(filePath);
    assert.ok(doc && typeof doc === "object");
  }
});

test("reproduces P0-1 bug: unquoted colon-space inside run scalar fails YAML parse", () => {
  const brokenWorkflow = `
name: CI
on:
  pull_request:
jobs:
  bot-path-guard:
    runs-on: ubuntu-latest
    steps:
      - name: Skip on non-PR events
        if: github.event_name != 'pull_request'
        run: echo "bot-path-guard: skipped on \${{ github.event_name }}"
`;
  assert.throws(() => validateWorkflowText(brokenWorkflow, "broken-ci.yml"), /YAML syntax error/);

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "tb-wf-test-"));
  try {
    const badPath = path.join(tmpDir, "bad.yml");
    fs.writeFileSync(badPath, brokenWorkflow, "utf8");
    const proc = spawnSync(process.execPath, [SCRIPT_PATH, badPath], {
      encoding: "utf8",
    });
    assert.equal(proc.status, 1);
    assert.match(proc.stderr, /workflow-yaml: FAIL/);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("fixed multiline run block passes validation", () => {
  const fixedWorkflow = `
name: CI
on:
  pull_request:
  push:
    branches: [main]
jobs:
  bot-path-guard:
    runs-on: ubuntu-latest
    steps:
      - name: Skip on non-PR events
        if: github.event_name != 'pull_request'
        run: |
          echo "bot-path-guard: skipped on \${{ github.event_name }}"
`;
  const doc = validateWorkflowText(fixedWorkflow, "fixed-ci.yml");
  assert.equal(doc.jobs["bot-path-guard"].steps.length, 1);
});

test("rejects duplicate keys, missing triggers/jobs, and empty workflows dir", () => {
  const duplicateJobs = `
name: Dup
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - run: echo one
  a:
    runs-on: ubuntu-latest
    steps:
      - run: echo two
`;
  assert.throws(() => validateWorkflowText(duplicateJobs, "dup.yml"), /YAML syntax error/);

  const missingOn = `
name: NoTrigger
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
`;
  assert.throws(() => validateWorkflowText(missingOn, "no-on.yml"), /missing required 'on'/);

  const emptyJobs = `
name: EmptyJobs
on: push
jobs: {}
`;
  assert.throws(() => validateWorkflowText(emptyJobs, "empty-jobs.yml"), /non-empty 'jobs'/);

  const emptyDir = fs.mkdtempSync(path.join(os.tmpdir(), "tb-wf-empty-"));
  try {
    assert.throws(() => collectWorkflowFiles(emptyDir), /no \.yml\/\.yaml workflow files/);
  } finally {
    fs.rmSync(emptyDir, { recursive: true, force: true });
  }
});
