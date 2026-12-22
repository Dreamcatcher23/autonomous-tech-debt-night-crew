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

import path from "node:path";
import { fileURLToPath } from "node:url";

const PACKAGE_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);

const config = JSON.parse(
  await readFile(
    path.join(PACKAGE_ROOT, "config/omega.json"),
    "utf8",
  ),
);

const WORKSPACE_ROOT = await realpath(
  path.resolve(PACKAGE_ROOT, config.workspaceRoot),
);

const MODEL = `${config.provider}:${config.model}`;

function resolveWorkspacePath(relativePath: string): string {
  if (typeof relativePath !== "string" || !relativePath.trim()) {
    throw new Error("A non-empty relative path is required.");
  }

  const requested = path.resolve(WORKSPACE_ROOT, relativePath);

  if (
    requested !== WORKSPACE_ROOT &&
    !requested.startsWith(WORKSPACE_ROOT + path.sep)
  ) {
    throw new Error("Access denied: path is outside the workspace.");
  }

  return requested;
}

async function verifyWorkspacePath(requested: string): Promise<string> {
  const actual = await realpath(requested);

  if (
    actual !== WORKSPACE_ROOT &&
    !actual.startsWith(WORKSPACE_ROOT + path.sep)
  ) {
    throw new Error("Access denied: symlink escapes the workspace.");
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
