#!/usr/bin/env node
/**
 * Fail-closed YAML syntax & structural validator for `.github/workflows/*.{yml,yaml}`.
 *
 * Uses `js-yaml` already locked in `frontend/node_modules` (via `openapi-typescript`),
 * adding zero new dependencies while catching YAML syntax errors (such as unquoted
 * `: ` in plain `run:` scalars), duplicate mapping keys, and malformed workflow schemas
 * before CI runs.
 */

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
export const REPO_ROOT = path.resolve(__dirname, "..");
export const DEFAULT_WORKFLOWS_DIR = path.join(REPO_ROOT, ".github", "workflows");

const requireFromFrontend = createRequire(
  new URL("../frontend/package.json", import.meta.url),
);

let yaml;
try {
  yaml = requireFromFrontend("js-yaml");
} catch (err) {
  throw new Error(
    `workflow-yaml: unable to load 'js-yaml' from frontend/node_modules (run 'make install' first): ${err.message}`,
  );
}

function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function collectWorkflowFiles(workflowsDir = DEFAULT_WORKFLOWS_DIR) {
  if (!fs.existsSync(workflowsDir) || !fs.statSync(workflowsDir).isDirectory()) {
    throw new Error(`workflows directory not found: ${workflowsDir}`);
  }
  const files = fs
    .readdirSync(workflowsDir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && /\.(?:yml|yaml)$/i.test(entry.name))
    .map((entry) => path.join(workflowsDir, entry.name))
    .sort();
  if (files.length === 0) {
    throw new Error(`no .yml/.yaml workflow files found under ${workflowsDir}`);
  }
  return files;
}

export function validateWorkflowText(rawText, sourceName = "<memory>") {
  if (typeof rawText !== "string" || rawText.trim().length === 0) {
    throw new Error(`${sourceName}: workflow file is empty`);
  }
  let doc;
  try {
    doc = yaml.load(rawText, { filename: sourceName });
  } catch (err) {
    throw new Error(`${sourceName}: YAML syntax error: ${err.message}`);
  }
  if (!isPlainObject(doc)) {
    throw new Error(`${sourceName}: top-level workflow document must be a YAML mapping`);
  }
  if (!Object.prototype.hasOwnProperty.call(doc, "on")) {
    throw new Error(`${sourceName}: workflow missing required 'on' trigger key`);
  }
  const trigger = doc.on;
  const validTrigger =
    (typeof trigger === "string" && trigger.trim().length > 0) ||
    (Array.isArray(trigger) && trigger.length > 0) ||
    (isPlainObject(trigger) && Object.keys(trigger).length > 0);
  if (!validTrigger) {
    throw new Error(`${sourceName}: workflow 'on' trigger must be non-empty string, list, or mapping`);
  }
  if (!isPlainObject(doc.jobs) || Object.keys(doc.jobs).length === 0) {
    throw new Error(`${sourceName}: workflow must define a non-empty 'jobs' mapping`);
  }
  for (const [jobId, job] of Object.entries(doc.jobs)) {
    if (!isPlainObject(job)) {
      throw new Error(`${sourceName}: job '${jobId}' must be a mapping`);
    }
    const hasUses = typeof job.uses === "string" && job.uses.trim().length > 0;
    const hasSteps = Array.isArray(job.steps) && job.steps.length > 0;
    if (!hasUses && !hasSteps) {
      throw new Error(`${sourceName}: job '${jobId}' must define non-empty 'steps' or reusable 'uses'`);
    }
    if (Array.isArray(job.steps)) {
      for (let i = 0; i < job.steps.length; i += 1) {
        const step = job.steps[i];
        if (!isPlainObject(step)) {
          throw new Error(`${sourceName}: job '${jobId}' step #${i + 1} must be a mapping`);
        }
        const stepHasRun = typeof step.run === "string" && step.run.trim().length > 0;
        const stepHasUses = typeof step.uses === "string" && step.uses.trim().length > 0;
        if (!stepHasRun && !stepHasUses) {
          throw new Error(
            `${sourceName}: job '${jobId}' step #${i + 1} must define non-empty 'run' or 'uses'`,
          );
        }
      }
    }
  }
  return doc;
}

export function validateWorkflowFile(filePath) {
  if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
    throw new Error(`workflow file not found: ${filePath}`);
  }
  const raw = fs.readFileSync(filePath, "utf8");
  return validateWorkflowText(raw, filePath);
}

export function validateWorkflowPaths(paths) {
  const targets = paths && paths.length > 0 ? paths : collectWorkflowFiles();
  const validated = [];
  for (const filePath of targets) {
    validateWorkflowFile(filePath);
    validated.push(filePath);
  }
  return validated;
}

function main(argv = process.argv.slice(2)) {
  try {
    const validated = validateWorkflowPaths(argv);
    const relPaths = validated.map((p) => path.relative(REPO_ROOT, path.resolve(p)) || p);
    console.log(`workflow-yaml: PASS (${validated.length} file(s): ${relPaths.join(", ")})`);
    return 0;
  } catch (err) {
    console.error(`workflow-yaml: FAIL: ${err.message}`);
    return 1;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  process.exit(main());
}
