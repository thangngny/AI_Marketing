import fs from "node:fs";
import path from "node:path";
import { spawn } from "node:child_process";

const DEFAULT_GATE_AGENT_ID = "marketing-director";
const DEFAULT_TIMEOUT_MS = 60000;
const MAX_QUERY_CHARS = 1200;

const TTL_PROJECT_ANCHOR_PATTERNS: RegExp[] = [
  /\bttl\b/i,
  /noble palace/i,
  /tay thang long/i,
  /noble tây thăng long/i,
  /noble tay thang long/i,
  /sunshine/i,
  /dự án/i,
  /du an/i,
];

const TTL_FACT_PATTERNS: RegExp[] = [
  /dự án có bao nhiêu căn/i,
  /du an co bao nhieu can/i,
  /bao nhiêu căn/i,
  /bao nhieu can/i,
  /quy mô tổng thể/i,
  /quy mo tong the/i,
  /định vị dự án/i,
  /dinh vi du an/i,
  /định vị(?:\s+hiện\s+tại)?(?:\s+của)?\s+dự án/i,
  /dinh vi(?:\s+hien\s+tai)?(?:\s+cua)?\s+du an/i,
  /tiến độ xây dựng/i,
  /tien do xay dung/i,
  /chiến thuật livestream/i,
  /chien thuat livestream/i,
  /format standard/i,
  /format pro/i,
];

const TTL_FOLLOWUP_PATTERNS: RegExp[] = [
  /\bý đó\b/i,
  /\bthông tin đó\b/i,
  /\bnguồn đó\b/i,
  /\bcái trên\b/i,
  /\bvậy còn\b/i,
  /\b(?:còn|con)\s+format\s+standard\b/i,
  /\b(?:còn|con)\s+format\s+pro\b/i,
  /\b(?:còn|con)\s+pro\b/i,
  /\b(?:còn|con)\s+standard\b/i,
  /\bnó\b/i,
];

const TTL_EXCLUDED_INTENT_PATTERNS: RegExp[] = [
  /(?:^|\s)(?:note lại|note lai|ghi lại|ghi lai|nhắc chị|nhac chi|nhắc anh|nhac anh|nhắc em|nhac em)\b/i,
  /(?:^|\s)(?:tổng hợp|tong hop|tóm tắt|tom tat)\s+(?:cho tao|cho tôi|cho toi|cho mình|cho minh|các tin nhắn được tag|cac tin nhan duoc tag|được tag|duoc tag)\b/i,
];

const TTL_STRICT_PROJECT_PATTERNS: RegExp[] = [
  /trong bộ tri thức ttl hiện có/i,
  /trong bo tri thuc ttl hien co/i,
  /trong data ttl hiện có/i,
  /trong data ttl hien co/i,
  /theo bộ tri thức ttl/i,
  /theo bo tri thuc ttl/i,
  /theo dữ liệu ttl/i,
  /theo du lieu ttl/i,
];

const RESEARCH_PATTERNS: RegExp[] = [
  /\bresearch\b/i,
  /nghiên cứu/i,
  /bài báo/i,
  /\bnews\b/i,
  /tin tức/i,
  /xếp hạng/i,
  /\branking\b/i,
  /nhiều lượt view/i,
  /lượt xem/i,
  /url chính xác/i,
  /thông tin thật/i,
  /nguồn thật/i,
  /không giả định/i,
];
const TTL_STICKY_SESSIONS = new Set<string>();
const TTL_STICKY_MAX = 2000;

type BridgeOutput = {
  ok?: boolean;
  answer?: string;
  error?: string;
  details?: string;
};

type BridgeProcessResult = {
  status: number | null;
  stdout: string;
  stderr: string;
  error?: Error;
};

export type TtlGroundedGateResult = {
  handled: boolean;
  text: string;
  reason: "ttl_bridge_answer" | "ttl_bridge_fail_closed";
};

export function shouldApplyTtlGroundedGate(params: {
  agentId: string;
  query: string;
  sessionId: string;
}): boolean {
  const gateAgentId =
    process.env.OPENCLAW_TTL_GROUNDED_AGENT_ID?.trim().toLowerCase() || DEFAULT_GATE_AGENT_ID;
  if ((params.agentId || "").trim().toLowerCase() !== gateAgentId) {
    return false;
  }
  const text = (params.query || "").trim();
  if (!text) {
    return false;
  }
  if (TTL_EXCLUDED_INTENT_PATTERNS.some((pattern) => pattern.test(text))) {
    return false;
  }
  if (RESEARCH_PATTERNS.some((pattern) => pattern.test(text))) {
    return false;
  }
  if (TTL_STRICT_PROJECT_PATTERNS.some((pattern) => pattern.test(text))) {
    return true;
  }
  const sessionId = (params.sessionId || "").trim();
  if (sessionId && TTL_STICKY_SESSIONS.has(sessionId) && TTL_FOLLOWUP_PATTERNS.some((p) => p.test(text))) {
    return true;
  }
  const hasProjectAnchor = TTL_PROJECT_ANCHOR_PATTERNS.some((pattern) => pattern.test(text));
  const hasFactSignal = TTL_FACT_PATTERNS.some((pattern) => pattern.test(text));
  if (hasFactSignal && hasProjectAnchor) {
    return true;
  }
  if (hasFactSignal && /dự án|du an/i.test(text)) {
    return true;
  }
  return false;
}

function rememberStickySession(sessionId: string): void {
  const normalized = (sessionId || "").trim();
  if (!normalized) {
    return;
  }
  TTL_STICKY_SESSIONS.add(normalized);
  if (TTL_STICKY_SESSIONS.size <= TTL_STICKY_MAX) {
    return;
  }
  const first = TTL_STICKY_SESSIONS.values().next().value;
  if (typeof first === "string") {
    TTL_STICKY_SESSIONS.delete(first);
  }
}

function resolveTtlBridgePath(workspaceDir: string): string {
  const explicit = process.env.MARKETING_TTL_BRIDGE_PATH?.trim();
  if (explicit) {
    return explicit;
  }
  return path.resolve(
    workspaceDir,
    "skills",
    "marketing-director-memory-link",
    "scripts",
    "anythingllm_ttl_bridge.py",
  );
}

function buildFailClosedText(params: {
  query: string;
  reason?: string;
}): string {
  const compactQuery = (params.query || "").replace(/\s+/g, " ").trim();
  const lines = [
    "Không đủ dữ liệu trong bộ tri thức hiện có.",
    compactQuery ? `Truy vấn đã nhận: ${compactQuery}` : "",
    params.reason ? `Lý do kỹ thuật: ${params.reason}` : "",
  ].filter(Boolean);
  return lines.join("\n");
}

type TtlQuestionType =
  | "numeric"
  | "scale"
  | "positioning"
  | "progress"
  | "livestream"
  | "format"
  | "source_confidence"
  | "general";

function normalizeSpacing(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

function stripLegacyWrapper(text: string): string {
  return text
    .replace(/^Em chốt nhanh fact cứng cho chị nhé:\s*/i, "")
    .replace(/^Nếu bám đúng data hiện có thì:\s*/i, "")
    .trim();
}

function stripTrailingPunctuation(text: string): string {
  return text.replace(/[.?!:;,\s]+$/g, "").trim();
}

function ensureSentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) {
    return "";
  }
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

function pickDeterministic(query: string, pool: readonly string[]): string {
  if (!pool.length) {
    return "";
  }
  let hash = 0;
  for (const ch of query) {
    hash = (hash + ch.codePointAt(0)!) >>> 0;
  }
  return pool[hash % pool.length] ?? pool[0]!;
}

function detectTtlQuestionType(query: string): TtlQuestionType {
  const q = (query || "").toLowerCase();
  if (/fact cứng|fact cung|nguồn|nguon|độ chắc|do chac|tin cậy|tin cay|có đúng|co dung|chắc chắn|chac chan/.test(q)) {
    return "source_confidence";
  }
  if (/quy mô|quy mo|diện tích|dien tich|\bha\b/.test(q)) {
    return "scale";
  }
  if (/bao nhiêu|bao nhieu|số căn|so can|số lượng|so luong/.test(q)) {
    return "numeric";
  }
  if (/định vị|dinh vi|tagline|slogan/.test(q)) {
    return "positioning";
  }
  if (/tiến độ|tien do|khởi công|khoi cong|bàn giao|ban giao/.test(q)) {
    return "progress";
  }
  if (/format/.test(q)) {
    return "format";
  }
  if (/livestream/.test(q)) {
    return "livestream";
  }
  return "general";
}

function shouldUseSoftGrounded(params: { type: TtlQuestionType; answer: string }): boolean {
  if (params.type === "progress" || params.type === "livestream" || params.type === "format") {
    return true;
  }
  if (params.answer.includes("\n")) {
    return true;
  }
  if (/^\s*[-*]\s/m.test(params.answer)) {
    return true;
  }
  return params.answer.length > 240;
}

function renderDirectNaturalAnswer(params: {
  type: TtlQuestionType;
  answer: string;
  query: string;
}): string {
  const fragment = stripTrailingPunctuation(params.answer);
  if (!fragment) {
    return "";
  }
  if (params.type === "numeric" && /căn|can/i.test(fragment)) {
    return ensureSentence(`Dự án này có ${fragment} nhé`);
  }
  if (params.type === "scale") {
    return ensureSentence(`Quy mô tổng thể hiện tại là ${fragment}`);
  }
  if (params.type === "positioning") {
    return ensureSentence(`Định vị hiện tại của dự án là ${fragment}`);
  }
  const genericPool = [
    "Hiện tại dự án đang được thể hiện là",
    "Phần này hiện tại đang là",
    "Thông tin hiện tại là",
  ] as const;
  const starter = pickDeterministic(params.query, genericPool);
  return ensureSentence(`${starter} ${fragment}`);
}

function renderSoftGroundedAnswer(params: {
  type: TtlQuestionType;
  answer: string;
  query: string;
}): string {
  const typePool: Record<string, readonly string[]> = {
    progress: [
      "Tiến độ hiện tại em tóm nhanh như này nhé",
      "Phần tiến độ hiện tại đang như này nhé",
    ],
    livestream: [
      "Phần livestream hiện đang đi theo hướng này nhé",
      "Nếu tóm gọn dễ hiểu thì livestream đang tập trung vào",
    ],
    format: [
      "Format hiện tại em tóm gọn như này nhé",
      "Phần format bọn mình đang bám là",
    ],
    default: [
      "Theo bộ dữ liệu em đang bám thì",
      "Trong data hiện tại, phần này đang thể hiện là",
      "Thông tin em đang bám hiện tại là",
    ],
  };
  const pool = typePool[params.type] ?? typePool.default;
  const starter = pickDeterministic(params.query, pool);
  return `${starter}: ${normalizeSpacing(params.answer)}`;
}

function renderConfidenceAnswer(params: { answer: string; query: string }): string {
  const pool = [
    "Nếu xét theo fact hiện có thì",
    "Theo nguồn dữ liệu em đang bám thì",
    "Về độ chắc chắn, dữ liệu hiện tại thể hiện là",
  ] as const;
  const starter = pickDeterministic(params.query, pool);
  return `${starter}: ${normalizeSpacing(params.answer)}`;
}

function formatTtlSoftAnswer(params: { answer: string; query: string }): string {
  const raw = (params.answer || "").trim();
  if (!raw) {
    return "";
  }
  if (raw === "Không đủ dữ liệu trong bộ tri thức hiện có.") {
    return raw;
  }
  const answer = normalizeSpacing(stripLegacyWrapper(raw));
  if (!answer) {
    return raw;
  }
  const type = detectTtlQuestionType(params.query);
  if (type === "source_confidence") {
    return renderConfidenceAnswer({ answer, query: params.query });
  }
  if (shouldUseSoftGrounded({ type, answer })) {
    return renderSoftGroundedAnswer({ type, answer, query: params.query });
  }
  return renderDirectNaturalAnswer({ type, answer, query: params.query });
}

function parseBridgeOutput(raw: string): BridgeOutput | null {
  if (!raw.trim()) {
    return null;
  }
  try {
    return JSON.parse(raw) as BridgeOutput;
  } catch {
    return null;
  }
}

async function runBridgeProcess(params: {
  bridgeScript: string;
  query: string;
  sessionId: string;
  timeoutMs: number;
}): Promise<BridgeProcessResult> {
  return await new Promise((resolve) => {
    const startTime = Date.now();
    const timestamp = new Date().toISOString();
    const argv = ["python3", params.bridgeScript, "--query", params.query, "--session-id", params.sessionId];
    const cwd = process.cwd();
    const logFile = "/tmp/bridge_debug.log";
    const envVars = `MARKETING_BRIDGE_BASE_URL=${process.env.MARKETING_BRIDGE_BASE_URL} OPENCLAW_WORKSPACE_DIR=${process.env.OPENCLAW_WORKSPACE_DIR} PATH=${process.env.PATH}`;
    
    fs.appendFileSync(logFile, `\n\n--- [${timestamp}] TTL Bridge Execution Triggered ---\n`);
    fs.appendFileSync(logFile, `[DEBUG] query: ${params.query}\n`);
    fs.appendFileSync(logFile, `[DEBUG] scriptPath: ${params.bridgeScript}\n`);
    fs.appendFileSync(logFile, `[DEBUG] argv: ${argv.join(" ")}\n`);
    fs.appendFileSync(logFile, `[DEBUG] cwd: ${cwd}\n`);
    fs.appendFileSync(logFile, `[DEBUG] env (partial): ${envVars}\n`);

    const child = spawn(
      "python3",
      [
        params.bridgeScript,
        "--query",
        params.query,
        "--session-id",
        params.sessionId,
      ],
      {
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    let stdout = "";
    let stderr = "";
    let timedOut = false;
    let settled = false;

    const finish = (result: BridgeProcessResult) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timeoutId);
      
      const elapsed = Date.now() - startTime;
      fs.appendFileSync(logFile, `[DEBUG] finished in ${elapsed}ms\n`);
      fs.appendFileSync(logFile, `[DEBUG] exit code: ${result.status}\n`);
      fs.appendFileSync(logFile, `[DEBUG] error: ${result.error}\n`);
      fs.appendFileSync(logFile, `[DEBUG] stdout: ${stdout}\n`);
      fs.appendFileSync(logFile, `[DEBUG] stderr: ${stderr}\n`);
      fs.appendFileSync(logFile, `--- End Execution ---\n`);

      resolve(result);
    };

    const timeoutId = setTimeout(() => {
      timedOut = true;
      child.kill("SIGKILL");
    }, params.timeoutMs);

    child.stdout.setEncoding("utf-8");
    child.stdout.on("data", (chunk: string | Buffer) => {
      stdout += String(chunk);
    });
    child.stderr.setEncoding("utf-8");
    child.stderr.on("data", (chunk: string | Buffer) => {
      stderr += String(chunk);
    });
    child.once("error", (err) => {
      finish({
        status: null,
        stdout,
        stderr,
        error: err,
      });
    });
    child.once("close", (status) => {
      const timeoutError = timedOut
        ? new Error(`TTL bridge timeout after ${String(params.timeoutMs)}ms`)
        : undefined;
      finish({
        status,
        stdout,
        stderr,
        error: timeoutError,
      });
    });
  });
}

export async function runTtlGroundedBridge(params: {
  workspaceDir: string;
  query: string;
  sessionId: string;
  timeoutMs?: number;
  runProcessFn?: (params: {
    bridgeScript: string;
    query: string;
    sessionId: string;
    timeoutMs: number;
  }) => Promise<BridgeProcessResult>;
  existsSyncFn?: (filePath: string) => boolean;
}): Promise<TtlGroundedGateResult> {
  const bridgeScript = resolveTtlBridgePath(params.workspaceDir);
  const existsSyncFn = params.existsSyncFn ?? fs.existsSync;
  if (!existsSyncFn(bridgeScript)) {
    return {
      handled: true,
      reason: "ttl_bridge_fail_closed",
      text: buildFailClosedText({
        query: params.query,
        reason: `Không tìm thấy bridge script tại: ${bridgeScript}`,
      }),
    };
  }

  const timeoutInput = params.timeoutMs;
  const timeoutMs =
    typeof timeoutInput === "number" && Number.isFinite(timeoutInput) && timeoutInput > 0
      ? Math.max(5000, timeoutInput)
      : DEFAULT_TIMEOUT_MS;
  const query = (params.query || "").slice(0, MAX_QUERY_CHARS);
  const sessionId = (params.sessionId || "").trim() || "ttl-default";
  rememberStickySession(sessionId);
  const runProcessFn = params.runProcessFn ?? runBridgeProcess;
  const proc = await runProcessFn({
    bridgeScript,
    query,
    sessionId,
    timeoutMs,
  });

  if (proc.error) {
    return {
      handled: true,
      reason: "ttl_bridge_fail_closed",
      text: buildFailClosedText({
        query,
        reason: `Không gọi được TTL bridge: ${String(proc.error)}`,
      }),
    };
  }

  const parsedStdout = parseBridgeOutput(proc.stdout || "");
  const parsedStderr = parseBridgeOutput(proc.stderr || "");
  const parsed = parsedStdout ?? parsedStderr;
  const answer = (parsed?.answer || "").trim();
  if (proc.status === 0 && parsed?.ok && answer) {
    return {
      handled: true,
      reason: "ttl_bridge_answer",
      text: formatTtlSoftAnswer({ answer, query }),
    };
  }

  const bridgeReason =
    (parsed?.error || "").trim() ||
    (parsed?.details || "").trim() ||
    (proc.stderr || "").trim() ||
    (proc.stdout || "").trim() ||
    `TTL bridge exit code ${String(proc.status)}`;
  return {
    handled: true,
    reason: "ttl_bridge_fail_closed",
    text: buildFailClosedText({
      query,
      reason: bridgeReason,
    }),
  };
}
