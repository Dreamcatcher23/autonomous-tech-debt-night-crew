import {
  createProviderFromModel,
  ProviderRegistry,
  OmegaRuntime,
  ToolRegistry,
  tool,
  jsonObjectSchema,
  type AgentSpec,
} from "@future-agi/omega-core";

import {
  readdir,
  realpath,
  stat,
  readFile,
} from "node:fs/promises";

import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const PACKAGE_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);

function failAndExit(message: string): never {
  process.stdout.write(
    JSON.stringify({ success: false, error: message }) + "\n",
  );
  process.exit(1);
}

async function loadConfig(): Promise<any> {
  try {
    return JSON.parse(
      await readFile(
        path.join(PACKAGE_ROOT, "config/omega.json"),
        "utf8",
      ),
    );
  } catch {
    return failAndExit(
      "Omega configuration is missing or invalid. Copy " +
        "omega/config/omega.example.json to omega/config/omega.json.",
    );
  }
}

const config = await loadConfig();

// NIGHTCREW_WORKSPACE_ROOT is set by the Python orchestrator and takes
// precedence, so both runtimes enforce the same boundary. The config file
// value (relative to the omega directory) is only a fallback for running
// the server on its own.
async function resolveApprovedWorkspaceRoot(): Promise<string> {
  const configured = process.env.NIGHTCREW_WORKSPACE_ROOT?.trim();
  const candidate = configured
    ? path.resolve(configured)
    : path.resolve(PACKAGE_ROOT, config.workspaceRoot);

  let resolved: string;

  try {
    resolved = await realpath(candidate);
  } catch {
    return failAndExit(
      "Approved workspace root does not exist. Create it or set " +
        "NIGHTCREW_WORKSPACE_ROOT.",
    );
  }

  if (resolved === path.parse(resolved).root) {
    return failAndExit(
      "Approved workspace root must not be a filesystem root.",
    );
  }

  if (resolved === (await realpath(os.homedir()))) {
    return failAndExit(
      "Approved workspace root must not be the home directory.",
    );
  }

  return resolved;
}

const WORKSPACE_ROOT = await resolveApprovedWorkspaceRoot();

const MODEL = `${config.provider}:${config.model}`;

let ACTIVE_WORKSPACE_ROOT = WORKSPACE_ROOT;

const SENSITIVE_DIR_NAMES = new Set([
  ".git",
  ".omega",
  ".omega-state",
  "secrets",
  "credentials",
]);

const SENSITIVE_FILE_NAMES = new Set([
  ".env",
  "credentials",
  "secrets",
  "id_rsa",
  "id_ed25519",
]);

const SENSITIVE_EXTENSIONS = new Set([
  ".pem",
  ".key",
  ".p12",
  ".pfx",
]);

function isSensitiveRelativePath(relativePath: string): boolean {
  const parts = relativePath
    .replace(/\\/g, "/")
    .split("/")
    .filter((part) => part !== "" && part !== ".");

  if (parts.length === 0) {
    return false;
  }

  if (parts.some((part) => SENSITIVE_DIR_NAMES.has(part))) {
    return true;
  }

  const name = (parts[parts.length - 1] ?? "").toLowerCase();

  if (name === ".env" || name.startsWith(".env.")) {
    return true;
  }

  if (SENSITIVE_FILE_NAMES.has(name)) {
    return true;
  }

  return SENSITIVE_EXTENSIONS.has(path.extname(name).toLowerCase());
}

async function resolveRequestedWorkspace(
  requestedWorkspace: unknown,
): Promise<string> {
  if (
    requestedWorkspace === undefined ||
    requestedWorkspace === null ||
    requestedWorkspace === ""
  ) {
    return WORKSPACE_ROOT;
  }

  if (
    typeof requestedWorkspace !== "string" ||
    !requestedWorkspace.trim()
  ) {
    throw new Error("Invalid workspace path.");
  }

  const requested = path.resolve(
    WORKSPACE_ROOT,
    requestedWorkspace,
  );

  if (
    requested !== WORKSPACE_ROOT &&
    !requested.startsWith(WORKSPACE_ROOT + path.sep)
  ) {
    throw new Error(
      "Access denied: workspace is outside the approved root.",
    );
  }

  const actual = await realpath(requested);

  if (
    actual !== WORKSPACE_ROOT &&
    !actual.startsWith(WORKSPACE_ROOT + path.sep)
  ) {
    throw new Error(
      "Access denied: workspace symlink escapes the approved root.",
    );
  }

  const details = await stat(actual);

  if (!details.isDirectory()) {
    throw new Error("Requested workspace is not a directory.");
  }

  return actual;
}

function resolveWorkspacePath(relativePath: string): string {
  if (typeof relativePath !== "string" || !relativePath.trim()) {
    throw new Error("A non-empty relative path is required.");
  }

  if (isSensitiveRelativePath(relativePath)) {
    throw new Error("Access denied: sensitive path.");
  }

  const requested = path.resolve(
    ACTIVE_WORKSPACE_ROOT,
    relativePath,
  );

  if (
    requested !== ACTIVE_WORKSPACE_ROOT &&
    !requested.startsWith(ACTIVE_WORKSPACE_ROOT + path.sep)
  ) {
    throw new Error("Access denied: path is outside the workspace.");
  }

  return requested;
}

async function verifyWorkspacePath(requested: string): Promise<string> {
  const actual = await realpath(requested);

  if (
    actual !== ACTIVE_WORKSPACE_ROOT &&
    !actual.startsWith(ACTIVE_WORKSPACE_ROOT + path.sep)
  ) {
    throw new Error("Access denied: symlink escapes the workspace.");
  }

  const relativeActual = path.relative(
    ACTIVE_WORKSPACE_ROOT,
    actual,
  );

  if (relativeActual && isSensitiveRelativePath(relativeActual)) {
    throw new Error("Access denied: sensitive path.");
  }

  return actual;
}

const terminalList = tool({
  name: "terminal_list",
  description: "List files and directories inside the approved workspace.",
  inputSchema: jsonObjectSchema({
    path: "string",
  }),

  async execute({ path: relativePath }) {
    if (typeof relativePath !== "string") {
      throw new Error("Invalid path.");
    }

    const requested = resolveWorkspacePath(relativePath);
    const actual = await verifyWorkspacePath(requested);
    const details = await stat(actual);

    if (!details.isDirectory()) {
      throw new Error("Requested path is not a directory.");
    }

    const entries = await readdir(actual, { withFileTypes: true });

    return {
      directory: relativePath,
      entries: entries.map((entry) => ({
        name: entry.name,
        type: entry.isDirectory()
          ? "directory"
          : entry.isFile()
            ? "file"
            : "other",
      })),
    };
  },
});

const terminalRead = tool({
  name: "terminal_read",
  description: "Read a text file inside the approved workspace. Maximum 64 KB.",
  inputSchema: jsonObjectSchema({
    path: "string",
  }),

  async execute({ path: relativePath }) {
    if (typeof relativePath !== "string") {
      throw new Error("Invalid path.");
    }

    const requested = resolveWorkspacePath(relativePath);
    const actual = await verifyWorkspacePath(requested);
    const details = await stat(actual);

    if (!details.isFile()) {
      throw new Error("Requested path is not a regular file.");
    }

    if (details.size > config.maxFileReadBytes) {
      throw new Error("File exceeds the configured read limit.");
    }

    return {
      path: relativePath,
      sizeBytes: details.size,
      content: await readFile(actual, "utf8"),
    };
  },
});

const providers = new ProviderRegistry();

providers.register(
  createProviderFromModel(MODEL, {
    apiKey: process.env.FIREWORKS_API_KEY,
    env: process.env,
    timeoutMs: config.timeoutMs,
    totalTimeoutMs: config.totalTimeoutMs,
  }),
);

const tools = new ToolRegistry({ validateInput: true });

tools.register(terminalList);
tools.register(terminalRead);

const runtime = new OmegaRuntime({
  providers,
  tools,
});

const agent: AgentSpec = {
  id: "night-crew-inspector",
  name: "Night Crew Inspector",
  model: MODEL,
  tools: ["terminal_list", "terminal_read"],
  skills: [],
  instructions: `
You are a read-only software repository inspection agent.

Inspect the approved workspace using terminal_list and terminal_read.
Only report information obtained from actual files.
Never invent files, findings, or test results.
Never attempt to modify or delete files.
`,
};

let rawInput = "";

for await (const chunk of process.stdin) {
  rawInput += chunk.toString();
}

try {
  const request = JSON.parse(rawInput);

  if (
    typeof request.input !== "string" ||
    !request.input.trim()
  ) {
    throw new Error("Request must contain a non-empty input string.");
  }

  ACTIVE_WORKSPACE_ROOT = await resolveRequestedWorkspace(
    request.workspace,
  );

  const result = await runtime.run(agent, {
    input: request.input,
    sessionId: request.sessionId ?? "night-crew-session",
    userId: "night-crew-local",
    workspaceId: "night-crew-workspace",
  });

  process.stdout.write(
    JSON.stringify({
      success: true,
      content: result.content,
      toolResults: result.toolResults,
    }) + "\n",
  );
} catch (error) {
  process.stdout.write(
    JSON.stringify({
      success: false,
      error: error instanceof Error ? error.message : String(error),
    }) + "\n",
  );

  process.exitCode = 1;
}
