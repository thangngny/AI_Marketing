import fs from "node:fs";
import path from "node:path";
import { spawn } from "node:child_process";

const DEFAULT_GATE_AGENT_ID = "marketing-director";
const DEFAULT_TIMEOUT_MS = 120000;
const MAX_QUERY_CHARS = 1200;

const STRICT_PATTERNS: RegExp[] = [
  /\bdeep research\b/i,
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

const EXTERNAL_RESEARCH_PATTERNS: RegExp[] = [
  /thị trường/i,
  /thi truong/i,
  /đối thủ/i,
  /doi thu/i,
  /\bcompetitor\b/i,
  /xu hướng/i,
  /xu huong/i,
  /\btrend\b/i,
  /hiện ai mạnh/i,
  /hien ai manh/i,
  /giá .*hôm nay/i,
  /gia .*hom nay/i,
  /cập nhật/i,
  /cap nhat/i,
  /current/i,
  /\bmarket\b/i,
];

type BridgeResearch = {
  answer?: string;
  research_mode?: string;
  allow_model_fill?: boolean;
};

type BridgeOutput = {
  mode?: string;
  error?: string;
  details?: string;
  research?: BridgeResearch;
};

export type StrictResearchGateResult = {
  handled: boolean;
  text: string;
  reason: "bridge_strict_answer" | "bridge_fail_closed";
  bridgeMode?: string;
};

const COMPLEX_RESEARCH_HINT_PATTERNS: RegExp[] = [
  /như\s*1\s*chuyên gia/i,
  /nhu\s*1\s*chuyen gia/i,
  /trong đó bao gồm/i,
  /trong do bao gom/i,
  /hàm ý/i,
  /ham y/i,
  /tháng\s*\d+[\s\-/,]*\d+/i,
  /q[1-4]\/\d{4}/i,
  /quý\s*[1-4]/i,
  /mạnh\s*[-/]?\s*yếu/i,
  /manh\s*[-/]?\s*yeu/i,
];

type BridgeProcessResult = {
  status: number | null;
  stdout: string;
  stderr: string;
  error?: Error;
};

export function shouldApplyStrictResearchGate(params: {
  agentId: string;
  query: string;
}): boolean {
  const gateAgentId =
    process.env.OPENCLAW_STRICT_RESEARCH_AGENT_ID?.trim().toLowerCase() || DEFAULT_GATE_AGENT_ID;
  if ((params.agentId || "").trim().toLowerCase() !== gateAgentId) {
    return false;
  }
  return isStrictResearchQuery(params.query);
}

export function isStrictResearchQuery(query: string): boolean {
  const text = (query || "").trim();
  if (!text) {
    return false;
  }
  return STRICT_PATTERNS.some((pattern) => pattern.test(text));
}

export function isExternalResearchQuery(query: string): boolean {
  const text = (query || "").trim();
  if (!text) {
    return false;
  }
  return EXTERNAL_RESEARCH_PATTERNS.some((pattern) => pattern.test(text));
}

export function classifyResearchQuery(query: string): "none" | "strict" | "external" {
  if (isStrictResearchQuery(query)) {
    return "strict";
  }
  if (isExternalResearchQuery(query)) {
    return "external";
  }
  return "none";
}

export function shouldApplyResearchGate(params: {
  agentId: string;
  query: string;
}): boolean {
  const gateAgentId =
    process.env.OPENCLAW_STRICT_RESEARCH_AGENT_ID?.trim().toLowerCase() || DEFAULT_GATE_AGENT_ID;
  if ((params.agentId || "").trim().toLowerCase() !== gateAgentId) {
    return false;
  }
  return classifyResearchQuery(params.query) !== "none";
}

export function resolveStrictResearchBridgePath(workspaceDir: string): string {
  const explicit = process.env.MARKETING_RESEARCH_BRIDGE_PATH?.trim();
  if (explicit) {
    return explicit;
  }
  return path.resolve(
    workspaceDir,
    "skills",
    "marketing-director-gptr-bridge",
    "scripts",
    "gptr_bridge.py",
  );
}

export function sanitizeStrictResearchText(text: string): string {
  const input = text || "";
  // Force raw URLs instead of markdown links on Telegram/Zalo delivery.
  const withoutMarkdownLinks = input.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, "$2");
  return withoutMarkdownLinks.trim();
}

function isComplexResearchQuery(query: string): boolean {
  const text = (query || "").trim();
  if (!text) {
    return false;
  }
  const hintCount = COMPLEX_RESEARCH_HINT_PATTERNS.reduce(
    (count, pattern) => (pattern.test(text) ? count + 1 : count),
    0,
  );
  if (hintCount >= 2) {
    return true;
  }
  const hasAndConnector = /\bvà\b|,/.test(text);
  return hintCount >= 1 && hasAndConnector;
}

function findHeaderIndex(text: string, headerPattern: RegExp): number {
  const match = headerPattern.exec(text);
  return match?.index ?? -1;
}

function sliceSection(text: string, start: number, end: number): string {
  if (start < 0) {
    return "";
  }
  const to = end > start ? end : text.length;
  return text.slice(start, to).trim();
}

function splitTinSections(text: string): string[] {
  const idx1 = findHeaderIndex(text, /^###\s*Tin\s*1\b.*$/im);
  const idx2 = findHeaderIndex(text, /^###\s*Tin\s*2\b.*$/im);
  const idx3 = findHeaderIndex(text, /^###\s*Tin\s*3\b.*$/im);
  if (idx1 < 0 || idx2 < 0) {
    return [];
  }
  const part1 = sliceSection(text, idx1, idx2);
  const part2 = sliceSection(text, idx2, idx3 > idx2 ? idx3 : text.length);
  const part3 = idx3 >= 0 ? sliceSection(text, idx3, text.length) : "";
  return [part1, part2, part3].map((s) => s.trim()).filter(Boolean).slice(0, 3);
}

function splitLegacyResearchSections(text: string): string[] {
  const idxConclusion = findHeaderIndex(text, /^###\s*Kết luận nhanh\b.*$/im);
  const idxMarket = findHeaderIndex(text, /^###\s*Bức tranh thị trường\b.*$/im);
  if (idxConclusion < 0 || idxMarket < 0) {
    return [];
  }
  const idxImplication = findHeaderIndex(text, /^###\s*Hàm ý marketing\b.*$/im);
  const idxConfidence = findHeaderIndex(text, /^###\s*Mức độ chắc chắn\b.*$/im);
  const split3 = idxImplication >= 0 ? idxImplication : idxConfidence;
  const part1 = sliceSection(text, idxConclusion, idxMarket);
  const part2 = sliceSection(text, idxMarket, split3 > idxMarket ? split3 : text.length);
  const part3 = split3 >= 0 ? sliceSection(text, split3, text.length) : "";
  return [part1, part2, part3].map((s) => s.trim()).filter(Boolean).slice(0, 3);
}

export function buildStrictResearchDeliveryMessages(params: {
  query: string;
  text: string;
  reason: StrictResearchGateResult["reason"];
}): string[] {
  const text = sanitizeStrictResearchText(params.text || "");
  if (!text) {
    return [];
  }
  // Keep fail-closed and short/simple answers as single-message for compatibility.
  if (params.reason !== "bridge_strict_answer") {
    return [text];
  }
  if (text === "Không đủ dữ liệu trong bộ tri thức hiện có.") {
    return [text];
  }
  const complex = isComplexResearchQuery(params.query);
  if (!complex && text.length < 900) {
    return [text];
  }
  const splitByTin = splitTinSections(text);
  if (splitByTin.length >= 2) {
    return splitByTin;
  }
  const splitLegacy = splitLegacyResearchSections(text);
  if (splitLegacy.length >= 2) {
    return splitLegacy;
  }
  return [text];
}

function buildFailClosedText(params: {
  query: string;
  reason?: string;
}): string {
  const compactQuery = (params.query || "").replace(/\s+/g, " ").trim();
  const lines = [
    "Không xác minh được dữ liệu research từ nguồn công khai đủ tin cậy ở thời điểm hiện tại.",
    "Không có dữ liệu công khai đủ tin cậy để trả lời chính xác theo yêu cầu.",
    compactQuery ? `Truy vấn đã nhận: ${compactQuery}` : "",
    "Vui lòng thử lại với phạm vi hẹp hơn (nguồn báo cụ thể, khoảng thời gian rõ, hoặc đổi tiêu chí không phụ thuộc lượt xem).",
  ].filter(Boolean);
  if (params.reason) {
    lines.push(`Lý do kỹ thuật: ${params.reason}`);
  }
  return lines.join("\n");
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
  timeoutMs: number;
}): Promise<BridgeProcessResult> {
  return await new Promise((resolve) => {
    const child = spawn(
      "python3",
      [params.bridgeScript, "--mode", "research", "--query", params.query],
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
        ? new Error(`Bridge timeout after ${String(params.timeoutMs)}ms`)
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

export async function runStrictResearchBridge(params: {
  workspaceDir: string;
  query: string;
  timeoutMs?: number;
  runProcessFn?: (params: {
    bridgeScript: string;
    query: string;
    timeoutMs: number;
  }) => Promise<BridgeProcessResult>;
  existsSyncFn?: (filePath: string) => boolean;
}): Promise<StrictResearchGateResult> {
  const bridgeScript = resolveStrictResearchBridgePath(params.workspaceDir);
  const existsSyncFn = params.existsSyncFn ?? fs.existsSync;
  if (!existsSyncFn(bridgeScript)) {
    return {
      handled: true,
      reason: "bridge_fail_closed",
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
  const runProcessFn = params.runProcessFn ?? runBridgeProcess;
  const proc = await runProcessFn({
    bridgeScript,
    query,
    timeoutMs,
  });

  if (proc.error) {
    return {
      handled: true,
      reason: "bridge_fail_closed",
      text: buildFailClosedText({
        query,
        reason: `Không gọi được bridge: ${String(proc.error)}`,
      }),
    };
  }

  const parsedStdout = parseBridgeOutput(proc.stdout || "");
  const parsedStderr = parseBridgeOutput(proc.stderr || "");
  const parsed = parsedStdout ?? parsedStderr;
  const answer = sanitizeStrictResearchText(parsed?.research?.answer || "");
  if (proc.status === 0 && answer) {
    return {
      handled: true,
      reason: "bridge_strict_answer",
      bridgeMode: parsed?.research?.research_mode,
      text: answer,
    };
  }

  const bridgeReason =
    (parsed?.error || "").trim() ||
    (parsed?.details || "").trim() ||
    (proc.stderr || "").trim() ||
    (proc.stdout || "").trim() ||
    `Bridge exit code ${String(proc.status)}`;
  return {
    handled: true,
    reason: "bridge_fail_closed",
    text: buildFailClosedText({
      query,
      reason: bridgeReason,
    }),
  };
}
