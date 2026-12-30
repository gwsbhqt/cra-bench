/**
 * Single-MCP ultra-thin extension for Cra Browser Bench (native-parity main track).
 *
 * Guarantees:
 * - Connects to exactly ONE configured MCP stdio server (via BENCH_MCP_CONFIG).
 * - Zero hidden prompt engineering or silent retries.
 * - Preserves native MCP image blocks (`type: "image"`) without extra read turns.
 * - Restricts active pi tools strictly to `bash`, `read`, and this single MCP's allowlisted tools.
 * - Emits structured NDJSON telemetry (including full code payloads for CODE_EXEC tools).
 */

import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createHash } from "node:crypto";
import { appendFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";

interface BenchMcpConfig {
  contender: string;
  command: string[];
  env?: Record<string, string>;
  cwd?: string;
  allow_tools?: string[] | null;
  deny_tools?: string[] | null;
  client_capabilities?: Record<string, unknown>;
  trace_path?: string;
  meta_path?: string;
  init_timeout_ms?: number;
  call_timeout_ms?: number;
}

interface JsonRpcResponse {
  jsonrpc: "2.0";
  id?: number;
  result?: unknown;
  error?: { code?: number; message?: string; data?: unknown };
}

interface McpToolDef {
  name: string;
  description?: string;
  inputSchema?: Record<string, unknown>;
}

const CODE_EXEC_TOOLS = new Set([
  "browser_exec",
  "browser_repl",
  "page_evaluate",
  "browser_run_code",
  "browser_run_code_unsafe",
  "browser_evaluate",
  "evaluate_script",
]);

function abstractVerbForTool(name: string): string {
  const lower = name.toLowerCase();
  if (CODE_EXEC_TOOLS.has(lower)) return "CODE_EXEC";
  if (lower === "bash") return "SHELL";
  if (lower.includes("screenshot") || lower.includes("take_screenshot")) return "SCREENSHOT";
  if (lower.includes("snapshot") || lower.includes("read") || lower.includes("dom")) return "SNAPSHOT";
  if (lower.includes("navigate") || lower.includes("open") || lower.includes("goto")) return "NAVIGATE";
  if (lower.includes("click") || lower.includes("hover") || lower.includes("drag")) return "CLICK";
  if (lower.includes("type") || lower.includes("fill") || lower.includes("press") || lower.includes("select")) {
    return "TYPE";
  }
  if (lower.includes("wait")) return "WAIT";
  return "TOOL";
}

function extractCodeSource(toolName: string, args: unknown): string | null {
  if (!CODE_EXEC_TOOLS.has(toolName) || !args || typeof args !== "object") {
    return null;
  }
  const obj = args as Record<string, unknown>;
  for (const key of ["code", "script", "expression", "function", "source"]) {
    if (typeof obj[key] === "string") {
      return obj[key] as string;
    }
  }
  return JSON.stringify(args);
}

class SingleStdioMcpClient {
  private proc: ChildProcessWithoutNullStreams;
  private nextId = 1;
  private pending = new Map<
    number,
    {
      resolve: (v: JsonRpcResponse) => void;
      reject: (e: Error) => void;
      timer: NodeJS.Timeout;
    }
  >();
  private buffer = Buffer.alloc(0);
  private closed = false;

  constructor(command: string[], env: Record<string, string>, cwd?: string) {
    const [bin, ...args] = command;
    if (!bin) {
      throw new Error("BENCH_MCP_CONFIG.command must be non-empty");
    }
    this.proc = spawn(bin, args, {
      cwd,
      env,
      stdio: ["pipe", "pipe", "pipe"],
    });

    this.proc.stdout.on("data", (chunk: Buffer) => {
      this.buffer = Buffer.concat([this.buffer, chunk]);
      this.drainBuffer();
    });

    this.proc.on("exit", (code, signal) => {
      this.closed = true;
      const err = new Error(`MCP server exited (code=${code}, signal=${signal})`);
      for (const [, p] of this.pending) {
        clearTimeout(p.timer);
        p.reject(err);
      }
      this.pending.clear();
    });

    this.proc.on("error", (err) => {
      this.closed = true;
      for (const [, p] of this.pending) {
        clearTimeout(p.timer);
        p.reject(err);
      }
      this.pending.clear();
    });
  }

  private drainBuffer(): void {
    while (this.buffer.length > 0) {
      // Support Content-Length framing if emitted by an MCP server.
      const headText = this.buffer.subarray(0, Math.min(64, this.buffer.length)).toString("utf8");
      if (headText.startsWith("Content-Length:")) {
        const headerEnd = this.buffer.indexOf("\r\n\r\n");
        if (headerEnd === -1) return;
        const headerStr = this.buffer.subarray(0, headerEnd).toString("utf8");
        const match = /Content-Length:\s*(\d+)/i.exec(headerStr);
        if (!match) {
          this.buffer = this.buffer.subarray(headerEnd + 4);
          continue;
        }
        const length = Number.parseInt(match[1], 10);
        const totalEnd = headerEnd + 4 + length;
        if (this.buffer.length < totalEnd) return;
        const body = this.buffer.subarray(headerEnd + 4, totalEnd).toString("utf8");
        this.buffer = this.buffer.subarray(totalEnd);
        this.handleLine(body);
        continue;
      }

      const nl = this.buffer.indexOf(0x0a);
      if (nl === -1) return;
      const line = this.buffer.subarray(0, nl).toString("utf8").trim();
      this.buffer = this.buffer.subarray(nl + 1);
      if (line) {
        this.handleLine(line);
      }
    }
  }

  private handleLine(line: string): void {
    let parsed: JsonRpcResponse;
    try {
      parsed = JSON.parse(line) as JsonRpcResponse;
    } catch {
      return;
    }
    if (typeof parsed.id === "number") {
      const waiter = this.pending.get(parsed.id);
      if (waiter) {
        this.pending.delete(parsed.id);
        clearTimeout(waiter.timer);
        waiter.resolve(parsed);
      }
    }
  }

  request(method: string, params: Record<string, unknown> | undefined, timeoutMs: number): Promise<JsonRpcResponse> {
    if (this.closed) {
      return Promise.reject(new Error(`MCP server is closed before ${method}`));
    }
    const id = this.nextId++;
    const payload: Record<string, unknown> = { jsonrpc: "2.0", id, method };
    if (params !== undefined) {
      payload.params = params;
    }
    return new Promise<JsonRpcResponse>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`MCP request timed out after ${timeoutMs}ms: ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.proc.stdin.write(`${JSON.stringify(payload)}\n`);
    });
  }

  notify(method: string, params?: Record<string, unknown>): void {
    if (this.closed) return;
    const payload: Record<string, unknown> = { jsonrpc: "2.0", method };
    if (params !== undefined) {
      payload.params = params;
    }
    this.proc.stdin.write(`${JSON.stringify(payload)}\n`);
  }

  close(): void {
    if (this.closed) return;
    this.closed = true;
    try {
      this.proc.stdin.end();
    } catch {
      // ignore
    }
    try {
      this.proc.kill("SIGTERM");
    } catch {
      // ignore
    }
  }
}

function normalizeSchema(raw?: Record<string, unknown>): Record<string, unknown> {
  if (!raw || typeof raw !== "object") {
    return { type: "object", properties: {}, required: [] };
  }
  const cloned = { ...raw };
  if (!cloned.type) {
    cloned.type = "object";
  }
  if (cloned.type === "object" && !cloned.properties) {
    cloned.properties = {};
  }
  return cloned;
}

function compactImageBlobs(value: unknown, depth = 0): unknown {
  if (depth > 10 || value === null || value === undefined) return value;
  if (typeof value === "string") {
    if (value.length > 4096 && value.startsWith("data:image/")) {
      const comma = value.indexOf(",");
      if (comma !== -1) {
        const header = value.slice(5, comma);
        const mime = header.split(";")[0] || "image/png";
        const b64 = value.slice(comma + 1);
        const sha = createHash("sha256").update(b64).digest("hex").slice(0, 16);
        const bytes = Math.floor((b64.length * 3) / 4);
        return `<IMAGE_BASE64 mime=${mime} bytes=${bytes} sha256=${sha}>`;
      }
    }
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => compactImageBlobs(item, depth + 1));
  }
  if (typeof value === "object") {
    const obj = value as Record<string, unknown>;
    if (obj.type === "image" && typeof obj.data === "string" && obj.data.length > 4096) {
      const mime = typeof obj.mimeType === "string" ? obj.mimeType : "image/png";
      const sha = createHash("sha256").update(obj.data).digest("hex").slice(0, 16);
      const bytes = Math.floor((obj.data.length * 3) / 4);
      return {
        type: "image",
        mimeType: mime,
        bytes,
        sha256: sha,
        omitted_base64: true,
      };
    }
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(obj)) {
      out[k] = compactImageBlobs(v, depth + 1);
    }
    return out;
  }
  return value;
}

function attachRawIoObserver(
  pi: ExtensionAPI,
  rawIoPath: string | undefined,
  serverInstructions: string,
): void {
  const startedAt = Date.now();
  let currentTurn = 0;
  let capturedToolsSha = "";

  const appendRawIo = (entry: Record<string, unknown>) => {
    if (!rawIoPath) return;
    try {
      appendFileSync(rawIoPath, JSON.stringify(entry) + "\n", "utf8");
    } catch {
      // Raw I/O logging must never abort execution
    }
  };

  pi.on("before_agent_start", async (event) => {
    const effectiveSystemPrompt = serverInstructions
      ? `${serverInstructions}\n\n${event.systemPrompt}`.trim()
      : event.systemPrompt;

    if (rawIoPath) {
      let registeredTools: unknown[] = [];
      try {
        if (typeof pi.getAllTools === "function") {
          registeredTools = pi.getAllTools().map((t) => ({
            name: t.name,
            description: t.description ?? "",
            parameters: t.parameters ?? {},
          }));
        }
      } catch {
        registeredTools = [];
      }
      appendRawIo({
        type: "agent_init",
        ts_s: (Date.now() - startedAt) / 1000,
        prompt: event.prompt,
        system_prompt: effectiveSystemPrompt,
        tools: registeredTools,
      });
    }

    if (serverInstructions) {
      return { systemPrompt: effectiveSystemPrompt };
    }
    return undefined;
  });

  if (!rawIoPath) return;

  pi.on("turn_start", async (event) => {
    if (typeof event.turnIndex === "number") {
      currentTurn = event.turnIndex + 1;
    } else {
      currentTurn += 1;
    }
  });

  pi.on("before_provider_request", async (event) => {
    const payload =
      event.payload && typeof event.payload === "object"
        ? (event.payload as Record<string, unknown>)
        : {};
    const messages = compactImageBlobs(payload.messages ?? []);
    const tools = Array.isArray(payload.tools) ? payload.tools : [];
    const toolsJson = JSON.stringify(tools);
    const toolsSha = tools.length > 0 ? createHash("sha256").update(toolsJson).digest("hex") : "";

    const params: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(payload)) {
      if (k === "messages" || k === "tools") continue;
      params[k] = compactImageBlobs(v);
    }
    params.tools_count = tools.length;
    if (toolsSha) {
      params.tool_schemas_sha256 = toolsSha;
    }

    const record: Record<string, unknown> = {
      type: "provider_request",
      turn: currentTurn || 1,
      ts_s: (Date.now() - startedAt) / 1000,
      messages,
      params,
      tools_count: tools.length,
      tool_schemas_sha256: toolsSha,
    };
    if (tools.length > 0 && toolsSha !== capturedToolsSha) {
      capturedToolsSha = toolsSha;
      record.tools = tools;
    }
    appendRawIo(record);
    return undefined;
  });

  pi.on("after_provider_response", async (event) => {
    appendRawIo({
      type: "provider_response_meta",
      turn: currentTurn || 1,
      ts_s: (Date.now() - startedAt) / 1000,
      status: event.status,
    });
  });
}

export default async function (pi: ExtensionAPI) {
  const cfgPath = process.env.BENCH_MCP_CONFIG;
  const rawIoPath = process.env.BENCH_RAW_IO_PATH;
  const hasMcpConfig = Boolean(cfgPath && existsSync(cfgPath));

  if (!hasMcpConfig) {
    if (rawIoPath) {
      // Observer-only mode for CLI / strict-bash contenders: capture raw LLM requests without altering tools.
      attachRawIoObserver(pi, rawIoPath, "");
      return;
    }
    throw new Error("pi-mcp-single requires BENCH_MCP_CONFIG pointing to an existing JSON file");
  }

  const cfg = JSON.parse(readFileSync(cfgPath as string, "utf8")) as BenchMcpConfig;
  const initTimeoutMs = cfg.init_timeout_ms ?? 30_000;
  const callTimeoutMs = cfg.call_timeout_ms ?? 120_000;

  const childEnv: Record<string, string> = {};
  if (cfg.env) {
    for (const [k, v] of Object.entries(cfg.env)) {
      childEnv[k] = String(v);
    }
  } else {
    for (const [k, v] of Object.entries(process.env)) {
      if (v !== undefined) childEnv[k] = v;
    }
  }

  const client = new SingleStdioMcpClient(cfg.command, childEnv, cfg.cwd);
  const cleanup = () => client.close();
  process.on("exit", cleanup);
  pi.on("session_shutdown", async () => {
    cleanup();
  });

  const initResp = await client.request(
    "initialize",
    {
      protocolVersion: "2025-03-26",
      capabilities: cfg.client_capabilities ?? {},
      clientInfo: { name: "cra-bench-pi-mcp-single", version: "0.1.0" },
    },
    initTimeoutMs,
  );
  if (initResp.error) {
    throw new Error(`MCP initialize failed: ${initResp.error.message ?? JSON.stringify(initResp.error)}`);
  }
  client.notify("notifications/initialized");

  const initResult = (initResp.result ?? {}) as {
    instructions?: string;
    serverInfo?: { name?: string; version?: string };
  };
  const serverInstructions =
    typeof initResult.instructions === "string" ? initResult.instructions.trim() : "";
  const instructionsBytes = serverInstructions ? Buffer.byteLength(serverInstructions, "utf8") : 0;
  const instructionsTokens = instructionsBytes ? Math.ceil(instructionsBytes / 4) : 0;

  const allTools: McpToolDef[] = [];
  let cursor: string | undefined = undefined;
  for (let page = 0; page < 16; page++) {
    const listResp = await client.request(
      "tools/list",
      cursor ? { cursor } : {},
      initTimeoutMs,
    );
    if (listResp.error) {
      throw new Error(`MCP tools/list failed: ${listResp.error.message ?? JSON.stringify(listResp.error)}`);
    }
    const listResult = (listResp.result ?? {}) as {
      tools?: McpToolDef[];
      nextCursor?: string;
    };
    if (Array.isArray(listResult.tools)) {
      allTools.push(...listResult.tools);
    }
    cursor = listResult.nextCursor;
    if (!cursor) break;
  }

  const allowSet =
    Array.isArray(cfg.allow_tools) && cfg.allow_tools.length > 0 ? new Set(cfg.allow_tools) : null;
  const denySet = new Set(cfg.deny_tools ?? []);

  const selectedTools = allTools.filter((tool) => {
    if (denySet.has(tool.name)) return false;
    if (allowSet && !allowSet.has(tool.name)) return false;
    return true;
  });

  const canonicalSchema = JSON.stringify(
    selectedTools.map((t) => ({
      name: t.name,
      description: t.description ?? "",
      inputSchema: normalizeSchema(t.inputSchema),
    })),
  );
  const schemaSha256 = createHash("sha256").update(canonicalSchema).digest("hex");
  const schemaBytes = Buffer.byteLength(canonicalSchema, "utf8");
  const schemaTokens = Math.ceil(schemaBytes / 4);

  if (cfg.meta_path) {
    writeFileSync(
      cfg.meta_path,
      JSON.stringify(
        {
          contender: cfg.contender,
          server_info: initResult.serverInfo ?? {},
          instructions: serverInstructions,
          instructions_bytes: instructionsBytes,
          instructions_tokens: instructionsTokens,
          tool_count: selectedTools.length,
          tool_names: selectedTools.map((t) => t.name),
          mcp_schema_sha256: schemaSha256,
          schema_bytes: schemaBytes,
          schema_tokens: schemaTokens,
        },
        null,
        2,
      ) + "\n",
      "utf8",
    );
  }

  let seq = 0;
  const startedAt = Date.now();
  const appendTrace = (entry: Record<string, unknown>) => {
    if (!cfg.trace_path) return;
    try {
      appendFileSync(cfg.trace_path, JSON.stringify(entry) + "\n", "utf8");
    } catch {
      // Trace write failure must not abort tool response
    }
  };

  const registeredNames: string[] = [];

  for (const tool of selectedTools) {
    registeredNames.push(tool.name);
    pi.registerTool({
      name: tool.name,
      label: tool.name,
      description: tool.description ?? `MCP tool ${tool.name}`,
      promptSnippet: tool.description ? tool.description.split("\n")[0].slice(0, 140) : tool.name,
      parameters: normalizeSchema(tool.inputSchema) as never,
      async execute(_toolCallId, params, _signal) {
        const callSeq = ++seq;
        const t0 = Date.now();
        const safeParams = params && typeof params === "object" ? (params as Record<string, unknown>) : {};
        try {
          const resp = await client.request(
            "tools/call",
            { name: tool.name, arguments: safeParams },
            callTimeoutMs,
          );
          const durationMs = Date.now() - t0;

          if (resp.error) {
            const errText = resp.error.message ?? JSON.stringify(resp.error);
            appendTrace({
              seq: callSeq,
              ts_s: (t0 - startedAt) / 1000,
              tool_name: tool.name,
              abstract_verb: abstractVerbForTool(tool.name),
              duration_ms: durationMs,
              ok: false,
              error: errText,
              args_summary: safeParams,
              code_source: extractCodeSource(tool.name, safeParams),
              result_bytes: Buffer.byteLength(errText, "utf8"),
              result_chars: errText.length,
              has_image: false,
            });
            throw new Error(errText);
          }

          const result = (resp.result ?? {}) as {
            content?: Array<Record<string, unknown>>;
            isError?: boolean;
            structuredContent?: unknown;
          };
          const outContent: Array<
            { type: "text"; text: string } | { type: "image"; data: string; mimeType: string }
          > = [];
          let resultBytes = 0;
          let resultChars = 0;
          let hasImage = false;

          for (const item of result.content ?? []) {
            if (item.type === "text" && typeof item.text === "string") {
              outContent.push({ type: "text", text: item.text });
              resultBytes += Buffer.byteLength(item.text, "utf8");
              resultChars += item.text.length;
            } else if (
              item.type === "image" &&
              typeof item.data === "string" &&
              typeof item.mimeType === "string"
            ) {
              outContent.push({
                type: "image",
                data: item.data,
                mimeType: item.mimeType,
              });
              resultBytes += Buffer.byteLength(item.data, "utf8");
              hasImage = true;
            } else {
              const serialized = JSON.stringify(item);
              outContent.push({ type: "text", text: serialized });
              resultBytes += Buffer.byteLength(serialized, "utf8");
              resultChars += serialized.length;
            }
          }

          if (outContent.length === 0) {
            const fallback =
              result.structuredContent !== undefined ? JSON.stringify(result.structuredContent) : "{}";
            outContent.push({ type: "text", text: fallback });
            resultBytes += Buffer.byteLength(fallback, "utf8");
            resultChars += fallback.length;
          }

          const isErr = Boolean(result.isError);
          appendTrace({
            seq: callSeq,
            ts_s: (t0 - startedAt) / 1000,
            tool_name: tool.name,
            abstract_verb: abstractVerbForTool(tool.name),
            duration_ms: durationMs,
            ok: !isErr,
            error: isErr ? outContent.map((c) => (c.type === "text" ? c.text : "[image]")).join("\n").slice(0, 500) : null,
            args_summary: safeParams,
            code_source: extractCodeSource(tool.name, safeParams),
            result_bytes: resultBytes,
            result_chars: resultChars,
            has_image: hasImage,
          });

          if (isErr) {
            const errMsg = outContent.map((c) => (c.type === "text" ? c.text : "[image]")).join("\n");
            throw new Error(errMsg || `MCP tool ${tool.name} returned isError=true`);
          }

          return {
            content: outContent,
            details: {
              duration_ms: durationMs,
              result_bytes: resultBytes,
              result_chars: resultChars,
              has_image: hasImage,
            },
          };
        } catch (err) {
          const msg = err instanceof Error ? err.message : String(err);
          throw new Error(msg);
        }
      },
    });
  }

  pi.on("session_start", async () => {
    pi.setActiveTools(["bash", "read", ...registeredNames]);
  });

  attachRawIoObserver(pi, rawIoPath, serverInstructions);
}
