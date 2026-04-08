import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import os from "node:os";
import path from "node:path";
import type { OpenClawPluginApi } from "openclaw/plugin-sdk";
import { emptyPluginConfigSchema } from "openclaw/plugin-sdk";

type RetrieveResult = {
  ok?: boolean;
  memory_summary?: string;
  memory_count?: number;
  link_count?: number;
};

type ResearchBridgePayload = {
  answer?: string;
  research_mode?: string;
  allow_model_fill?: boolean;
};

type ResearchBridgeResult = {
  mode?: string;
  query?: string;
  research?: ResearchBridgePayload;
  error?: string;
  details?: string;
};

type TtlBridgeResult = {
  ok?: boolean;
  answer?: string;
  source_count?: number;
  error?: string;
  details?: string;
};

type TaggedMentionStoreRecord = {
  channel?: string;
  chat_id?: string;
  message_id?: string;
  sender_id?: string;
  sender_username?: string;
  sender_name?: string;
  timestamp_ms?: number;
  text?: string;
  status?: TaggedItemStatus;
  tags?: TaggedItemTag[];
};

type MessageSendingMetadata = {
  channel?: string;
};

type TaggedItemStatus =
  | "new"
  | "acknowledged"
  | "summarized"
  | "actioned"
  | "pending_followup";

type TaggedItemTag = "note" | "task" | "question" | "summary_request";

type TaggedSummaryStateRecord = {
  status: TaggedItemStatus;
  tags: TaggedItemTag[];
  updated_at_ms: number;
};

type TaggedSummaryStateStore = {
  items: Record<string, TaggedSummaryStateRecord>;
};

type UserHonorific = "anh" | "chị";
type UserAddress = UserHonorific | "anh/chị" | null;
type AddressingConfidence = "high" | "medium" | "low";
type AddressingReason =
  | "explicit"
  | "confirmed_mapping"
  | "name_heuristic"
  | "username_heuristic"
  | "context_hint"
  | "fallback";

type AddressingInference = {
  speaker_pronoun: "em";
  user_address: UserAddress;
  confidence: AddressingConfidence;
  reason: AddressingReason;
};

type RequestMode = "ttl_project" | "general_assistant" | "research";
type RequestModeReason =
  | "empty_prompt"
  | "strict_project_signal"
  | "ttl_direct_or_followup"
  | "research_signal"
  | "external_research_signal"
  | "default_general";

type RequestModeDecision = {
  mode: RequestMode;
  reason: RequestModeReason;
};

type SenderMeta = {
  chatId: string;
  senderId: string;
  senderName: string;
  senderUsername: string;
  senderLabel: string;
};

type AddressingStoreRecord = {
  user_address: UserHonorific;
  confidence: AddressingConfidence;
  reason: Exclude<AddressingReason, "fallback">;
  updated_at_ms: number;
};

type AddressingStore = {
  users: Record<string, AddressingStoreRecord>;
};

const DEFAULT_AGENT_ID = "marketing-director";
const DEFAULT_WORKSPACE_ID = "marketing-director";
const DEFAULT_LIMIT = 6;
const DEFAULT_TIMEOUT_MS = 6500;
const DEFAULT_RESEARCH_TIMEOUT_MS = 120000;
const DEFAULT_TTL_TIMEOUT_MS = 20000;
const DEFAULT_TTL_WORKSPACE = "marketing-test";
const DEFAULT_TAGGED_SUMMARY_LIMIT = 20;
const MAX_TAGGED_SCAN_LINES = 5000;
const MAX_SUMMARY_CHARS = 1400;
const MAX_RESEARCH_QUERY_CHARS = 1200;
const MAX_TTL_QUERY_CHARS = 1200;
const TTL_SESSION_HINT_TTL_MS = 15 * 60 * 1000;
const MAX_ADDRESSING_LOOKBACK = 8;
const DEFAULT_TAGGED_STORE_PATH = path.join(
  os.homedir(),
  ".openclaw",
  "cache",
  "telegram_tagged_mentions.jsonl",
);
const DEFAULT_TAGGED_STATE_PATH = path.join(
  os.homedir(),
  ".openclaw",
  "cache",
  "telegram_tagged_state.json",
);
const DEFAULT_ADDRESSING_STORE_PATH = path.join(
  os.homedir(),
  ".openclaw",
  "cache",
  "marketing_addressing_profiles.json",
);

const RESEARCH_PATTERNS: RegExp[] = [
  /\bdeep research\b/i,
  /\bresearch\b/i,
  /nghiên cứu/i,
  /bài báo/i,
  /tin tức/i,
  /\bnews\b/i,
  /thông tin thật/i,
  /nguồn thật/i,
  /url chính xác/i,
  /nhiều lượt view/i,
  /lượt xem/i,
  /xếp hạng/i,
  /\branking\b/i,
  /không giả định/i,
];

const EXTERNAL_RESEARCH_PATTERNS: RegExp[] = [
  /đối thủ/i,
  /\bcompetitor\b/i,
  /cạnh tranh/i,
  /benchmark/i,
  /thị trường/i,
  /xu hướng/i,
  /\btrend\b/i,
  /ai mạnh/i,
  /(tin tức|news).*(mới|hôm nay|hiện nay)/i,
  /(giá vàng|tỷ giá|ty gia|lãi suất).*(hôm nay|hiện nay|today|current)/i,
];

const STRICT_PROJECT_PATTERNS: RegExp[] = [
  /trong bộ tri thức/i,
  /trong bo tri thuc/i,
  /trong data ttl/i,
  /theo data ttl/i,
  /trong dữ liệu ttl/i,
  /trong du lieu ttl/i,
  /dữ liệu nội bộ/i,
  /du lieu noi bo/i,
  /tài liệu nội bộ/i,
  /tai lieu noi bo/i,
  /kiến thức nội bộ/i,
  /kien thuc noi bo/i,
  /internal docs?/i,
  /knowledge base/i,
  /fact dự án/i,
  /fact du an/i,
  /grounded ttl/i,
];

const STRICT_RESEARCH_SYSTEM_PROMPT = [
  "Bạn đang ở strict research mode.",
  "Chỉ được trả đúng nguyên văn nội dung trong thẻ <STRICT_FINAL_ANSWER>.",
  "Không được thêm/bớt bất kỳ thông tin nào.",
  "Không được tạo dữ liệu mới từ trí nhớ model.",
  "Không dùng markdown link, chỉ dùng URL trần khi có URL.",
].join("\n");

const TTL_DIRECT_PATTERNS: RegExp[] = [
  /\bttl\b/i,
  /noble palace/i,
  /sunshine/i,
  /dự án có bao nhiêu căn/i,
  /bao nhiêu căn/i,
  /quy mô tổng thể/i,
  /tiến độ xây dựng/i,
  /định vị dự án/i,
  /định vị(?:\s+hiện\s+tại)?(?:\s+của)?\s+dự án/i,
  /vị trí dự án/i,
  /tiện ích/i,
  /concept/i,
  /chiến thuật livestream/i,
  /livestream standard/i,
  /livestream pro/i,
  /format standard/i,
  /format pro/i,
];

const TTL_FOLLOWUP_PRONOUN_PATTERNS: RegExp[] = [
  /\bý đó\b/i,
  /\bthông tin đó\b/i,
  /\bnguồn đó\b/i,
  /\bcái trên\b/i,
  /\bvậy còn\b/i,
  /\bnó\b/i,
];

const CASUAL_STYLE_SKIP_PREFIXES = [
  "Không đủ dữ liệu trong bộ tri thức hiện có.",
  "Không xác minh được dữ liệu research",
  "Không có dữ liệu công khai đủ tin cậy",
  "Tổng hợp tin nhắn đã tag bot",
];
const CASUAL_EMOJI_POOL = ["🙂", "😄", "😌", "😎", "🤝", "📌", "✅", "🔥", "👀", "✍️", "📍", "🎯"] as const;
const TTL_EMOJI_POOL = ["📌", "✅", "🎯"] as const;
const MAX_EMOJI_PER_SHORT_REPLY = 2;

const ttlSessionHints = new Map<string, number>();

function resolveBridgeScriptPath(): string {
  const explicit = process.env.MARKETING_MEMORY_BRIDGE_PATH?.trim();
  if (explicit) {
    return explicit;
  }
  const pluginDir = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(
    pluginDir,
    "..",
    "..",
    "workspace",
    "marketing-director",
    "skills",
    "marketing-director-memory-link",
    "scripts",
    "memory_link_bridge.py",
  );
}

function resolveResearchBridgeScriptPath(): string {
  const explicit = process.env.MARKETING_RESEARCH_BRIDGE_PATH?.trim();
  if (explicit) {
    return explicit;
  }
  const pluginDir = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(
    pluginDir,
    "..",
    "..",
    "workspace",
    "marketing-director",
    "skills",
    "marketing-director-gptr-bridge",
    "scripts",
    "gptr_bridge.py",
  );
}

function resolveTtlBridgeScriptPath(): string {
  const explicit = process.env.MARKETING_TTL_BRIDGE_PATH?.trim();
  if (explicit) {
    return explicit;
  }
  const pluginDir = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(
    pluginDir,
    "..",
    "..",
    "workspace",
    "marketing-director",
    "skills",
    "marketing-director-memory-link",
    "scripts",
    "anythingllm_ttl_bridge.py",
  );
}

function parseDirectPeerFromSessionKey(sessionKey: string | undefined): string {
  const raw = (sessionKey ?? "").trim();
  if (!raw.startsWith("agent:")) {
    return "";
  }
  const parts = raw.split(":");
  const directIndex = parts.indexOf("direct");
  if (directIndex < 0 || directIndex + 1 >= parts.length) {
    return "";
  }
  return (parts[directIndex + 1] ?? "").trim().toLowerCase();
}

function parseProviderFromSessionKey(sessionKey: string | undefined): string {
  const raw = (sessionKey ?? "").trim();
  if (!raw.startsWith("agent:")) {
    return "";
  }
  const parts = raw.split(":");
  if (parts.length >= 5 && parts[2] !== "direct") {
    return (parts[2] ?? "").trim().toLowerCase();
  }
  return "";
}

function clipSummary(text: string): string {
  const compact = text.replace(/\s+\n/g, "\n").trim();
  if (!compact) {
    return "";
  }
  if (compact.length <= MAX_SUMMARY_CHARS) {
    return compact;
  }
  return `${compact.slice(0, MAX_SUMMARY_CHARS).trimEnd()}...`;
}

function isResearchLikeQuery(text: string): boolean {
  const prompt = (text || "").trim();
  if (!prompt) {
    return false;
  }
  return RESEARCH_PATTERNS.some((pattern) => pattern.test(prompt));
}

function isExternalResearchQuery(text: string): boolean {
  const prompt = (text || "").trim();
  if (!prompt) {
    return false;
  }
  return EXTERNAL_RESEARCH_PATTERNS.some((pattern) => pattern.test(prompt));
}

function pruneExpiredTtlHints(nowMs: number): void {
  for (const [key, expiresAt] of ttlSessionHints.entries()) {
    if (expiresAt <= nowMs) {
      ttlSessionHints.delete(key);
    }
  }
}

function rememberTtlHint(sessionKey: string | undefined): void {
  const key = (sessionKey ?? "").trim();
  if (!key) {
    return;
  }
  const now = Date.now();
  pruneExpiredTtlHints(now);
  ttlSessionHints.set(key, now + TTL_SESSION_HINT_TTL_MS);
}

function hasRecentTtlHint(sessionKey: string | undefined): boolean {
  const key = (sessionKey ?? "").trim();
  if (!key) {
    return false;
  }
  const now = Date.now();
  pruneExpiredTtlHints(now);
  return (ttlSessionHints.get(key) ?? 0) > now;
}

function isTtlDirectQuery(text: string): boolean {
  const prompt = (text || "").trim();
  if (!prompt) {
    return false;
  }
  return TTL_DIRECT_PATTERNS.some((pattern) => pattern.test(prompt));
}

function isTtlPronounFollowup(text: string): boolean {
  const prompt = (text || "").trim();
  if (!prompt) {
    return false;
  }
  return TTL_FOLLOWUP_PRONOUN_PATTERNS.some((pattern) => pattern.test(prompt));
}

function shouldRouteToTtlBridge(params: { prompt: string; sessionKey?: string }): boolean {
  if (isTtlDirectQuery(params.prompt)) {
    rememberTtlHint(params.sessionKey);
    return true;
  }
  if (hasRecentTtlHint(params.sessionKey) && isTtlPronounFollowup(params.prompt)) {
    rememberTtlHint(params.sessionKey);
    return true;
  }
  return false;
}

function isStrictProjectQuery(text: string): boolean {
  const prompt = (text || "").trim();
  if (!prompt) {
    return false;
  }
  return STRICT_PROJECT_PATTERNS.some((pattern) => pattern.test(prompt));
}

function shouldFailClosedWhenTtlMiss(text: string): boolean {
  return isStrictProjectQuery(text) || isTtlDirectQuery(text);
}

function classifyRequestMode(params: { prompt: string; sessionKey?: string }): RequestModeDecision {
  const prompt = (params.prompt || "").trim();
  if (!prompt) {
    return { mode: "general_assistant", reason: "empty_prompt" };
  }
  if (isStrictProjectQuery(prompt)) {
    return { mode: "ttl_project", reason: "strict_project_signal" };
  }
  if (isResearchLikeQuery(prompt)) {
    return { mode: "research", reason: "research_signal" };
  }
  if (isExternalResearchQuery(prompt)) {
    return { mode: "research", reason: "external_research_signal" };
  }
  if (
    shouldRouteToTtlBridge({
      prompt,
      sessionKey: params.sessionKey,
    })
  ) {
    return { mode: "ttl_project", reason: "ttl_direct_or_followup" };
  }
  return { mode: "general_assistant", reason: "default_general" };
}

function normalizeIntentText(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[đĐ]/g, "d")
    .replace(/@\w+/g, " ")
    .toLowerCase()
    .replace(/\s+/g, " ")
    .trim();
}

function isTaggedSummaryIntent(text: string): boolean {
  const signals = extractRoutingSignals(text);
  return signals.has_explicit_tagged_summary_phrase;
}

type RoutingSignals = {
  has_url: boolean;
  has_recent_link_reference: boolean;
  has_explicit_tagged_summary_phrase: boolean;
  has_save_phrase: boolean;
  has_summary_phrase: boolean;
  has_research_phrase: boolean;
  has_ranking_phrase: boolean;
  has_script_phrase: boolean;
};

function extractRoutingSignals(text: string): RoutingSignals {
  const normalized = normalizeIntentText(text || "");
  const has_url = /(https?:\/\/[^\s]+)/g.test(text);
  
  const recentLinkWords = [
    "link toi vua", "link vua", "link luc nay", "link hom truoc", "link do", "link nay", "link tui vua"
  ];
  const has_recent_link_reference = recentLinkWords.some(w => normalized.includes(w));
  
  const explicitTaggedSummaryWords = [
    "tom tat cac tin duoc tag", "tong hop cac tin nhan duoc tag", "tong hop cac tin tag"
  ];
  const has_summary_verb = normalized.includes("tong hop") || normalized.includes("tom tat");
  const has_tag_scope = normalized.includes("duoc tag") || normalized.includes("tin tag") || normalized.includes("message tag") || normalized.includes("mention");
  const has_explicit_tagged_summary_phrase = explicitTaggedSummaryWords.some(w => normalized.includes(w)) || (has_summary_verb && has_tag_scope);
  
  const saveWords = ["luu", "nho", "save", "bookmark", "ghi lai", "note lai"];
  const has_save_phrase = saveWords.some(w => normalized.includes(w));
  
  const summarizeWords = ["tom tat", "tong hop", "trich xuat", "doc"];
  const has_summary_phrase = summarizeWords.some(w => normalized.includes(w));
  
  const researchVerbs = ["tim kiem", "research", "phan tich", "tra cuu", "tim hieu", "kiem tra"];
  const newsOrMarketScope = ["tin tuc", "tong quan thi truong", "gia vang", "chung khoan", "thi truong bds"];
  const has_research_phrase = researchVerbs.some(w => normalized.includes(w)) && newsOrMarketScope.some(w => normalized.includes(w));
  
  const rankingWords = ["xep hang", "ranking", "top 5", "top 10", "top 3", "top n", "top du an", "top chu dau tu", "dang mua", "dang dau tu", "tot nhat", "manh nhat", "hang dau", "tieu bieu"];
  const has_ranking_phrase = rankingWords.some(w => normalized.includes(w));

  const scriptWords = ["kich ban", "script", "vo ", "scene", "viet kịch ban", "viet lai", "sang tao content", "lam kịch ban"];
  const has_script_phrase = scriptWords.some(w => normalized.includes(w));

  return {
    has_url,
    has_recent_link_reference,
    has_explicit_tagged_summary_phrase,
    has_save_phrase,
    has_summary_phrase,
    has_research_phrase,
    has_ranking_phrase,
    has_script_phrase
  };
}

function parseRecentHours(text: string): number | null {
  const normalized = normalizeIntentText(text);
  const match = normalized.match(/(\d+)\s*gio/);
  if (!match) {
    return null;
  }
  const hours = Number.parseInt(match[1] || "", 10);
  if (!Number.isFinite(hours) || hours <= 0) {
    return null;
  }
  return Math.min(hours, 72);
}

function resolveTaggedWindowStartMs(text: string): number | null {
  const now = Date.now();
  const recentHours = parseRecentHours(text);
  if (recentHours != null) {
    return now - recentHours * 60 * 60 * 1000;
  }
  const normalized = normalizeIntentText(text);
  if (normalized.includes("hom nay")) {
    const dayStart = new Date(now);
    dayStart.setHours(0, 0, 0, 0);
    return dayStart.getTime();
  }
  return null;
}

function resolveTaggedStorePath(): string {
  const explicit =
    process.env.MARKETING_TELEGRAM_TAGGED_STORE_PATH?.trim() ||
    process.env.TELEGRAM_TAGGED_MENTIONS_STORE?.trim();
  return explicit || DEFAULT_TAGGED_STORE_PATH;
}

function resolveTaggedStatePath(): string {
  const explicit = process.env.MARKETING_TELEGRAM_TAGGED_STATE_PATH?.trim();
  return explicit || DEFAULT_TAGGED_STATE_PATH;
}

function taggedRecordKey(record: TaggedMentionStoreRecord): string {
  const chat = toSafeTrimmedText(record.chat_id);
  const messageId = toSafeTrimmedText(record.message_id);
  if (chat && messageId) {
    return `${chat}:${messageId}`;
  }
  const ts = String(Number(record.timestamp_ms || 0));
  const sender = toSafeTrimmedText(record.sender_id || record.sender_username || record.sender_name);
  const text = cleanTaggedMessageText(record.text);
  return `${chat}:${ts}:${sender}:${text.slice(0, 80)}`;
}

function loadTaggedStateStore(): TaggedSummaryStateStore {
  const filePath = resolveTaggedStatePath();
  try {
    if (!existsSync(filePath)) {
      return { items: {} };
    }
    const raw = readFileSync(filePath, "utf-8");
    if (!raw.trim()) {
      return { items: {} };
    }
    const parsed = JSON.parse(raw) as TaggedSummaryStateStore;
    if (!parsed || typeof parsed !== "object" || typeof parsed.items !== "object" || parsed.items == null) {
      return { items: {} };
    }
    return parsed;
  } catch {
    return { items: {} };
  }
}

function saveTaggedStateStore(store: TaggedSummaryStateStore): void {
  const filePath = resolveTaggedStatePath();
  mkdirSync(path.dirname(filePath), { recursive: true });
  writeFileSync(filePath, `${JSON.stringify(store, null, 2)}\n`, "utf-8");
}

function classifyTaggedItemTags(text: string): TaggedItemTag[] {
  const normalized = normalizeIntentText(text);
  const tags: TaggedItemTag[] = [];
  if (isTaggedSummaryIntent(text)) {
    tags.push("summary_request");
  }
  if (/\bnote|ghi lai|ghi lại|nhac|nhắc\b/i.test(normalized)) {
    tags.push("note");
  }
  if (/\btask|to do|viec|việc|chot|chốt|lam|làm|xu ly|xử lý\b/i.test(normalized)) {
    tags.push("task");
  }
  if (/\?/.test(text) || /\bcan|cần|help|giup|giúp|nho|nhờ|hay|hãy\b/i.test(normalized)) {
    tags.push("question");
  }
  return tags.length ? tags : ["task"];
}

function inferInitialTaggedStatus(text: string): TaggedItemStatus {
  if (isTaggedSummaryIntent(text)) {
    return "summarized";
  }
  if (detectNoteAckIntent(text).mode === "ack_note") {
    return "acknowledged";
  }
  if (/\?/.test(text) || /\bfollow[- ]?up|cần|giúp|nhờ|hãy|xử lý\b/i.test(normalizeIntentText(text))) {
    return "pending_followup";
  }
  return "new";
}

function getTaggedState(record: TaggedMentionStoreRecord): TaggedSummaryStateRecord {
  const key = taggedRecordKey(record);
  const store = loadTaggedStateStore();
  const existing = store.items[key];
  if (existing) {
    return existing;
  }
  const inferred: TaggedSummaryStateRecord = {
    status: inferInitialTaggedStatus(record.text || ""),
    tags: classifyTaggedItemTags(record.text || ""),
    updated_at_ms: Date.now(),
  };
  store.items[key] = inferred;
  saveTaggedStateStore(store);
  return inferred;
}

function updateTaggedStateForRecords(records: TaggedMentionStoreRecord[], status: TaggedItemStatus): void {
  if (!records.length) {
    return;
  }
  const store = loadTaggedStateStore();
  let changed = false;
  for (const record of records) {
    const key = taggedRecordKey(record);
    const current = store.items[key] || {
      status: inferInitialTaggedStatus(record.text || ""),
      tags: classifyTaggedItemTags(record.text || ""),
      updated_at_ms: Date.now(),
    };
    const next: TaggedSummaryStateRecord = {
      ...current,
      status,
      updated_at_ms: Date.now(),
    };
    if (
      current.status !== next.status ||
      JSON.stringify(current.tags || []) !== JSON.stringify(next.tags || [])
    ) {
      store.items[key] = next;
      changed = true;
    }
  }
  if (changed) {
    saveTaggedStateStore(store);
  }
}

function resolveTelegramGroupIdFromSessionKey(sessionKey: string | undefined): string {
  const raw = (sessionKey ?? "").trim().toLowerCase();
  if (!raw) {
    return "";
  }
  const parts = raw.split(":");
  for (let i = 0; i < parts.length - 2; i += 1) {
    if (parts[i] === "telegram" && parts[i + 1] === "group") {
      return (parts[i + 2] ?? "").trim();
    }
  }
  return "";
}

function parseConversationInfoFromPrompt(prompt: string): Record<string, unknown> | null {
  const raw = (prompt || "").trim();
  if (!raw) {
    return null;
  }
  const match = raw.match(/Conversation info \(untrusted metadata\):\s*```json\s*([\s\S]*?)\s*```/i);
  if (!match || !match[1]) {
    return null;
  }
  try {
    const parsed = JSON.parse(match[1]) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function parseNumericIdFromUnknown(value: unknown): string {
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(Math.trunc(value));
  }
  const text = typeof value === "string" ? value : "";
  if (!text) {
    return "";
  }
  const match = text.match(/-?\d+/);
  return match?.[0] || "";
}

function resolveTelegramGroupIdFromPrompt(prompt: string): string {
  const info = parseConversationInfoFromPrompt(prompt);
  if (!info) {
    return "";
  }
  const directKeys = ["chat_id", "group_id", "conversation_id"];
  for (const key of directKeys) {
    const found = parseNumericIdFromUnknown(info[key]);
    if (found) {
      return found;
    }
  }
  const fromLabel = parseNumericIdFromUnknown(info.conversation_label);
  if (fromLabel) {
    return fromLabel;
  }
  return "";
}

function extractEffectiveUserPrompt(cleanedBody: string): string {
  const raw = (cleanedBody || "").trim();
  if (!raw) {
    return "";
  }
  const lastFence = raw.lastIndexOf("```");
  if (lastFence >= 0) {
    const tail = raw.slice(lastFence + 3).trim();
    if (tail) {
      return tail;
    }
  }
  return raw;
}

function parseBooleanLike(value: unknown): boolean {
  if (typeof value === "boolean") {
    return value;
  }
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    return normalized === "true" || normalized === "1" || normalized === "yes";
  }
  if (typeof value === "number") {
    return value !== 0;
  }
  return false;
}

function isGroupCasualMentionContext(params: {
  cleanedBody: string;
  sessionKey?: string;
  channelId?: string;
}): boolean {
  const info = parseConversationInfoFromPrompt(params.cleanedBody);
  const infoGroup = parseBooleanLike(info?.is_group_chat);
  const infoMention = parseBooleanLike(info?.was_mentioned);
  if (infoGroup && infoMention) {
    return true;
  }

  const channel = toSafeLowerText(params.channelId);
  const isKnownGroupChannel = channel === "telegram" || channel === "zalo" || channel === "zalouser";
  if (!isKnownGroupChannel) {
    return false;
  }
  return toSafeTrimmedText(params.sessionKey).includes(":group:");
}

type NoteAckIntent =
  | { mode: "none" }
  | { mode: "missing_content" }
  | { mode: "ack_note"; noteText: string };

function normalizeNoteAckContent(raw: string): string {
  const compact = raw.replace(/\s+/g, " ").trim().replace(/[.。!！?？]+$/u, "");
  if (!compact) {
    return "";
  }
  const ttlRuleMatch = compact.match(/^(?:khi trả lời|khi tra loi)\s*ttl\s*(?:phải|phai)\s+(.+)$/iu);
  if (ttlRuleMatch?.[1]) {
    return `lúc trả lời TTL em sẽ ${ttlRuleMatch[1].trim()}`;
  }
  return compact;
}

function detectNoteAckIntent(prompt: string): NoteAckIntent {
  const raw = (prompt || "").replace(/@\w+/g, " ").replace(/\s+/g, " ").trim();
  if (!raw) {
    return { mode: "none" };
  }

  const patterns: RegExp[] = [
    /^(?:note lại|note lai|ghi lại|ghi lai)(?:\s+giúp|\s+giup)?(?:\s+(?:chị|chi|anh|em|tôi|toi|mình|minh))?(?:\s+là|\s+la|:)?\s*(.*)$/iu,
    /^(?:nhắc|nhac)(?:\s+(?:chị|chi|anh|em|tôi|toi|mình|minh))?(?:\s+là|\s+la|:)?\s*(.*)$/iu,
  ];
  let matchedContent: string | null = null;
  for (const pattern of patterns) {
    const matched = raw.match(pattern);
    if (matched) {
      matchedContent = (matched[1] || "").trim();
      break;
    }
  }

  if (matchedContent == null) {
    return { mode: "none" };
  }
  const normalized = normalizeNoteAckContent(matchedContent);
  if (!normalized) {
    return { mode: "missing_content" };
  }
  return { mode: "ack_note", noteText: normalized };
}

function cleanTaggedMessageText(text: string | undefined): string {
  const compact = (text || "").replace(/\s+/g, " ").trim();
  if (!compact) {
    return "";
  }
  if (compact.length <= 180) {
    return compact;
  }
  return `${compact.slice(0, 180).trimEnd()}...`;
}

function senderLabel(record: TaggedMentionStoreRecord): string {
  const name = (record.sender_name || "").trim();
  const username = (record.sender_username || "").trim();
  const senderId = (record.sender_id || "").trim();
  if (name && username) {
    return `${name} (@${username})`;
  }
  if (name) {
    return name;
  }
  if (username) {
    return `@${username}`;
  }
  if (senderId) {
    return `user:${senderId}`;
  }
  return "người dùng chưa rõ";
}

function readTaggedMentions(params: {
  chatId: string;
  maxItems: number;
  minTimestampMs?: number | null;
}): TaggedMentionStoreRecord[] {
  const storePath = resolveTaggedStorePath();
  if (!existsSync(storePath)) {
    return [];
  }
  const raw = readFileSync(storePath, "utf-8");
  if (!raw.trim()) {
    return [];
  }
  const lines = raw.split("\n");
  const picked: TaggedMentionStoreRecord[] = [];
  const minTs = params.minTimestampMs ?? null;
  let scanned = 0;
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    const line = lines[i]?.trim();
    if (!line) {
      continue;
    }
    scanned += 1;
    if (scanned > MAX_TAGGED_SCAN_LINES) {
      break;
    }
    try {
      const record = JSON.parse(line) as TaggedMentionStoreRecord;
      if ((record.channel || "").toLowerCase() !== "telegram") {
        continue;
      }
      if ((record.chat_id || "").trim() !== params.chatId) {
        continue;
      }
      if (minTs != null) {
        const ts = Number(record.timestamp_ms || 0);
        if (!Number.isFinite(ts) || ts < minTs) {
          continue;
        }
      }
      const text = cleanTaggedMessageText(record.text);
      if (!text) {
        continue;
      }
      if (isTaggedSummaryIntent(text)) {
        continue;
      }
      const state = getTaggedState({ ...record, text });
      picked.push({ ...record, text, status: state.status, tags: state.tags });
      if (picked.length >= params.maxItems) {
        break;
      }
    } catch {
      continue;
    }
  }
  return picked.reverse();
}

function buildTaggedSummaryReply(params: {
  chatId: string;
  records: TaggedMentionStoreRecord[];
  windowStartMs?: number | null;
}): string {
  const records = params.records;
  if (records.length === 0) {
    return "Chưa có tin nhắn được tag để tổng hợp.";
  }
  const firstTs = Number(records[0]?.timestamp_ms || Date.now());
  const lastTs = Number(records[records.length - 1]?.timestamp_ms || Date.now());
  const uniqueSenders = new Set(records.map((record) => senderLabel(record)));

  const latestBySender = new Map<string, TaggedMentionStoreRecord>();
  for (let i = records.length - 1; i >= 0; i -= 1) {
    const record = records[i];
    const label = senderLabel(record);
    if (!latestBySender.has(label)) {
      latestBySender.set(label, record);
    }
  }
  const senderLines = Array.from(latestBySender.entries())
    .slice(0, 6)
    .map(([label, record]) => `- ${label}: ${cleanTaggedMessageText(record.text)}`);

  const focusLines = records
    .slice(-6)
    .map((record) => `- ${cleanTaggedMessageText(record.text)}`)
    .filter(Boolean);

  const followupLines = records
    .filter((record) => (record.status || inferInitialTaggedStatus(record.text || "")) === "pending_followup")
    .slice(-6)
    .map((record) => `- ${senderLabel(record)}: ${cleanTaggedMessageText(record.text)}`);

  const doneLines = records
    .filter((record) => {
      const status = record.status || inferInitialTaggedStatus(record.text || "");
      return status === "actioned" || status === "acknowledged" || status === "summarized";
    })
    .slice(-6)
    .map((record) => `- ${senderLabel(record)}: ${cleanTaggedMessageText(record.text)} (${record.status || "actioned"})`);

  const unresolvedLines = records
    .filter((record) => {
      const status = record.status || inferInitialTaggedStatus(record.text || "");
      return status === "new" || status === "pending_followup";
    })
    .slice(-6)
    .map((record) => `- ${senderLabel(record)}: ${cleanTaggedMessageText(record.text)} (${record.status || "new"})`);

  const statusCount = records.reduce(
    (acc, record) => {
      const status = record.status || inferInitialTaggedStatus(record.text || "");
      acc[status] = (acc[status] || 0) + 1;
      return acc;
    },
    {} as Record<TaggedItemStatus, number>,
  );

  const scopeLabel =
    params.windowStartMs != null
      ? `từ ${new Date(params.windowStartMs).toLocaleString("vi-VN")} đến hiện tại`
      : `${records.length} tin tag gần nhất`;

  return [
    `Tổng hợp tin nhắn đã tag bot (group ${params.chatId})`,
    `Phạm vi: ${scopeLabel}.`,
    "",
    "1) 📌 Tóm tắt chung",
    `- Có ${records.length} tin tag từ ${uniqueSenders.size} người.`,
    `- Khoảng thời gian: ${new Date(firstTs).toLocaleString("vi-VN")} -> ${new Date(lastTs).toLocaleString("vi-VN")}.`,
    `- Trạng thái: new=${statusCount.new || 0}, pending_followup=${statusCount.pending_followup || 0}, acknowledged=${statusCount.acknowledged || 0}, actioned=${statusCount.actioned || 0}, summarized=${statusCount.summarized || 0}.`,
    "",
    "2) 📍 Ý chính",
    ...(focusLines.length > 0 ? focusLines : ["- Chưa có ý chính đủ rõ để tổng hợp."]),
    "",
    "3) 🤝 Ai đang nhờ gì",
    ...(senderLines.length > 0 ? senderLines : ["- Chưa xác định được người gửi."]),
    "",
    "4) ✅ Việc cần follow-up",
    ...(followupLines.length > 0
      ? followupLines
      : ["- Chưa thấy yêu cầu follow-up rõ ràng trong các tin đã tag."]),
    "",
    "5) 👀 Việc chưa được trả lời rõ",
    ...(unresolvedLines.length > 0
      ? unresolvedLines
      : ["- Hiện không có mục new/pending_followup còn treo."]),
    "",
    "6) ✅ Việc đã xử lý",
    ...(doneLines.length > 0 ? doneLines : ["- Chưa có mục nào được đánh dấu handled rõ trong cửa sổ này."]),
  ].join("\n");
}

function toSafeTrimmedText(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function toSafeLowerText(value: unknown): string {
  return toSafeTrimmedText(value).toLowerCase();
}

function isLikelyGroupTarget(channel: string, to: string): boolean {
  const target = to.trim().toLowerCase();
  if (!target) {
    return false;
  }
  if (channel === "telegram") {
    return /^-\d+$/.test(target) || target.includes("group:");
  }
  if (channel === "zalo" || channel === "zalouser") {
    return true;
  }
  return false;
}

function normalizeNameHint(value: string): string {
  return value
    .normalize("NFD")
    .replace(/\p{Diacritic}+/gu, "")
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function sanitizeIdentityToken(value: string): string {
  return normalizeNameHint(value).replace(/\s+/g, "");
}

function resolveAddressingStorePath(): string {
  return process.env.MARKETING_ADDRESSING_STORE_PATH?.trim() || DEFAULT_ADDRESSING_STORE_PATH;
}

function loadAddressingStore(): AddressingStore {
  const filePath = resolveAddressingStorePath();
  if (!existsSync(filePath)) {
    return { users: {} };
  }
  try {
    const raw = readFileSync(filePath, "utf-8");
    if (!raw.trim()) {
      return { users: {} };
    }
    const parsed = JSON.parse(raw) as AddressingStore;
    if (!parsed || typeof parsed !== "object" || typeof parsed.users !== "object") {
      return { users: {} };
    }
    return { users: parsed.users };
  } catch {
    return { users: {} };
  }
}

function saveAddressingStore(store: AddressingStore): void {
  const filePath = resolveAddressingStorePath();
  mkdirSync(path.dirname(filePath), { recursive: true });
  writeFileSync(filePath, `${JSON.stringify(store, null, 2)}\n`, "utf-8");
}

function buildAddressingKeyCandidates(params: {
  channel?: string;
  chatId?: string;
  senderId?: string;
  senderUsername?: string;
  senderName?: string;
}): string[] {
  const channel = toSafeLowerText(params.channel);
  const chatId = toSafeTrimmedText(params.chatId);
  const senderId = toSafeTrimmedText(params.senderId);
  const senderUsername = sanitizeIdentityToken(toSafeTrimmedText(params.senderUsername).replace(/^@+/, ""));
  const senderName = sanitizeIdentityToken(toSafeTrimmedText(params.senderName));
  const keys: string[] = [];

  if (channel && chatId && senderId) {
    keys.push(`${channel}:chat:${chatId}:id:${senderId}`);
  }
  if (channel && senderId) {
    keys.push(`${channel}:id:${senderId}`);
  }
  if (channel && chatId && senderUsername) {
    keys.push(`${channel}:chat:${chatId}:username:${senderUsername}`);
  }
  if (channel && senderUsername) {
    keys.push(`${channel}:username:${senderUsername}`);
  }
  if (channel && chatId && senderName) {
    keys.push(`${channel}:chat:${chatId}:name:${senderName}`);
  }
  if (channel && senderName) {
    keys.push(`${channel}:name:${senderName}`);
  }
  return keys;
}

function parseSenderInfoFromPrompt(prompt: string): SenderMeta {
  const info = parseConversationInfoFromPrompt(prompt);
  const chatId =
    parseNumericIdFromUnknown(info?.chat_id) ||
    parseNumericIdFromUnknown(info?.conversation_id) ||
    parseNumericIdFromUnknown(info?.conversation_label);

  const senderIdFromInfo = toSafeTrimmedText(info?.sender_id);
  const senderLabelFromInfo = toSafeTrimmedText(info?.sender);

  const senderBlockMatch = (prompt || "").match(/Sender \(untrusted metadata\):\s*```json\s*([\s\S]*?)\s*```/i);
  let senderName = "";
  let senderUsername = "";
  let senderId = senderIdFromInfo;
  let senderLabel = senderLabelFromInfo;
  if (senderBlockMatch?.[1]) {
    try {
      const sender = JSON.parse(senderBlockMatch[1]) as Record<string, unknown>;
      senderName = toSafeTrimmedText(sender?.name);
      senderUsername = toSafeTrimmedText(sender?.username);
      senderId = toSafeTrimmedText(sender?.id) || senderId;
      senderLabel = toSafeTrimmedText(sender?.label) || senderLabel;
    } catch {
      // no-op
    }
  }

  return {
    chatId,
    senderId,
    senderName,
    senderUsername,
    senderLabel,
  };
}

const STRONGLY_MALE_VIET_NAMES = new Set([
  "thang",
  "hung",
  "dung",
  "tuan",
  "nam",
  "quan",
  "long",
  "duc",
  "son",
  "hai",
  "khang",
  "khanh",
  "huy",
  "cong",
  "phat",
  "phuc",
  "vinh",
  "thinh",
  "trung",
  "viet",
  "toan",
]);

const STRONGLY_FEMALE_VIET_NAMES = new Set([
  "huong",
  "lan",
  "linh",
  "trang",
  "hanh",
  "nhung",
  "thao",
  "vy",
  "nhi",
  "trinh",
  "mai",
  "hien",
  "yen",
  "quynh",
  "my",
  "thu",
  "chau",
  "phuong",
]);

const AMBIGUOUS_VIET_NAMES = new Set([
  "minh",
  "anh",
  "duong",
  "giang",
  "ha",
  "binh",
  "ngoc",
  "phuc",
  "tam",
  "kim",
  "thanh",
  "yen",
]);

function extractNameTokens(value: string): string[] {
  const normalized = normalizeNameHint(value);
  if (!normalized) {
    return [];
  }
  const tokens = normalized.split(" ").filter(Boolean);
  const last = tokens[tokens.length - 1];
  const first = tokens[0];
  const unique: string[] = [];
  for (const token of [last, first, ...tokens]) {
    if (token && !unique.includes(token)) {
      unique.push(token);
    }
  }
  return unique;
}

function inferHonorificFromNameWithConfidence(
  rawName: string,
): { user_address: UserHonorific; confidence: AddressingConfidence } | null {
  const normalizedFull = normalizeNameHint(rawName);
  const tokens = extractNameTokens(rawName);
  if (!tokens.length && !normalizedFull) {
    return null;
  }
  for (const token of tokens) {
    if (STRONGLY_MALE_VIET_NAMES.has(token)) {
      return { user_address: "anh", confidence: "high" };
    }
    if (STRONGLY_FEMALE_VIET_NAMES.has(token)) {
      return { user_address: "chị", confidence: "high" };
    }
  }
  for (const token of tokens) {
    if (AMBIGUOUS_VIET_NAMES.has(token)) {
      if (token === "giang") {
        return { user_address: "chị", confidence: "medium" };
      }
      return null;
    }
  }
  if (normalizedFull) {
    if (/\bthang[a-z0-9]*\b/.test(normalizedFull)) {
      return { user_address: "anh", confidence: "medium" };
    }
    if (/\bgiang[a-z0-9]*\b/.test(normalizedFull)) {
      return { user_address: "chị", confidence: "medium" };
    }
  }
  return null;
}

function detectExplicitAddressingPreference(text: string): UserHonorific | null {
  const normalized = normalizeIntentText(text);
  if (!normalized) {
    return null;
  }
  if (/\b(toi|minh|em)\s+la\s+nu\b/.test(normalized)) {
    return "chị";
  }
  if (/\b(toi|minh|em)\s+la\s+nam\b/.test(normalized)) {
    return "anh";
  }
  if (/\bgoi\s+(toi|minh)\s+la\s+chi\b/.test(normalized)) {
    return "chị";
  }
  if (/\bgoi\s+(toi|minh)\s+la\s+anh\b/.test(normalized)) {
    return "anh";
  }
  if (/\bxung\s+em\s+goi\s+(toi|minh)\s+la\s+chi\b/.test(normalized)) {
    return "chị";
  }
  if (/\bxung\s+em\s+goi\s+(toi|minh)\s+la\s+anh\b/.test(normalized)) {
    return "anh";
  }
  if (/\bgoi\s+chi\s+nhe\b/.test(normalized)) {
    return "chị";
  }
  if (/\bgoi\s+anh\s+nhe\b/.test(normalized)) {
    return "anh";
  }
  return null;
}

function detectContextHintAddressing(text: string): UserHonorific | null {
  const normalized = normalizeIntentText(text);
  if (!normalized) {
    return null;
  }
  if (/\bchi\s+(dang|muon|can|nho|gui|noi|bao|la)\b/.test(normalized)) {
    return "chị";
  }
  if (/\banh\s+(dang|muon|can|nho|gui|noi|bao|la)\b/.test(normalized)) {
    return "anh";
  }
  return null;
}

function findConfirmedAddressing(params: {
  channel?: string;
  chatId?: string;
  senderId?: string;
  senderUsername?: string;
  senderName?: string;
}): UserHonorific | null {
  const store = loadAddressingStore();
  const keys = buildAddressingKeyCandidates(params);
  for (const key of keys) {
    const found = store.users[key];
    if (found?.user_address === "anh" || found?.user_address === "chị") {
      return found.user_address;
    }
  }
  return null;
}

function upsertAddressingMapping(params: {
  channel?: string;
  chatId?: string;
  senderId?: string;
  senderUsername?: string;
  senderName?: string;
  userAddress: UserHonorific;
  confidence: AddressingConfidence;
  reason: Exclude<AddressingReason, "fallback">;
}): void {
  const keys = buildAddressingKeyCandidates(params);
  if (!keys.length) {
    return;
  }
  const store = loadAddressingStore();
  const updated: AddressingStoreRecord = {
    user_address: params.userAddress,
    confidence: params.confidence,
    reason: params.reason,
    updated_at_ms: Date.now(),
  };
  for (const key of keys) {
    store.users[key] = updated;
  }
  saveAddressingStore(store);
}

function latestTaggedSenderForChat(chatId: string): TaggedMentionStoreRecord | null {
  if (!chatId) {
    return null;
  }
  const records = readTaggedMentions({
    chatId,
    maxItems: MAX_ADDRESSING_LOOKBACK,
  });
  return records.length ? records[records.length - 1] || null : null;
}

function normalizeTaggedTextForMatch(text: string): string {
  return normalizeIntentText(cleanTaggedMessageText(text));
}

function findTaggedRecordsByPrompt(chatId: string, prompt: string): TaggedMentionStoreRecord[] {
  const normalizedPrompt = normalizeTaggedTextForMatch(prompt);
  if (!chatId || !normalizedPrompt) {
    return [];
  }
  const records = readTaggedMentions({
    chatId,
    maxItems: Number(process.env.MARKETING_TAGGED_SUMMARY_LIMIT || DEFAULT_TAGGED_SUMMARY_LIMIT),
  });
  return records.filter((record) => {
    const normalizedRecord = normalizeTaggedTextForMatch(record.text || "");
    return !!normalizedRecord && (normalizedRecord === normalizedPrompt || normalizedRecord.includes(normalizedPrompt));
  });
}

function markTaggedPromptStatus(params: { chatId: string; prompt: string; status: TaggedItemStatus }): void {
  const records = findTaggedRecordsByPrompt(params.chatId, params.prompt);
  if (!records.length) {
    return;
  }
  updateTaggedStateForRecords(records.slice(-3), params.status);
}

function markLatestTaggedForChatStatus(chatId: string, status: TaggedItemStatus): void {
  if (!chatId) {
    return;
  }
  const records = readTaggedMentions({
    chatId,
    maxItems: 3,
  });
  if (!records.length) {
    return;
  }
  updateTaggedStateForRecords([records[records.length - 1] as TaggedMentionStoreRecord], status);
}

function inferAddressing(params: {
  channel?: string;
  chatId?: string;
  sender?: Partial<SenderMeta>;
  text: string;
}): AddressingInference {
  const channel = toSafeLowerText(params.channel);
  const chatId = toSafeTrimmedText(params.chatId);
  const senderId = toSafeTrimmedText(params.sender?.senderId);
  const senderName = toSafeTrimmedText(params.sender?.senderName || params.sender?.senderLabel);
  const senderUsername = toSafeTrimmedText(params.sender?.senderUsername);
  const text = params.text || "";

  const explicit = detectExplicitAddressingPreference(text);
  if (explicit) {
    return {
      speaker_pronoun: "em",
      user_address: explicit,
      confidence: "high",
      reason: "explicit",
    };
  }

  const confirmed = findConfirmedAddressing({
    channel,
    chatId,
    senderId,
    senderUsername,
    senderName,
  });
  if (confirmed) {
    return {
      speaker_pronoun: "em",
      user_address: confirmed,
      confidence: "high",
      reason: "confirmed_mapping",
    };
  }

  const byName = inferHonorificFromNameWithConfidence(senderName);
  if (byName) {
    return {
      speaker_pronoun: "em",
      user_address: byName.user_address,
      confidence: byName.confidence,
      reason: "name_heuristic",
    };
  }

  const byUsername = inferHonorificFromNameWithConfidence(senderUsername);
  if (byUsername) {
    return {
      speaker_pronoun: "em",
      user_address: byUsername.user_address,
      confidence: byUsername.confidence,
      reason: "username_heuristic",
    };
  }

  const byContext = detectContextHintAddressing(text);
  if (byContext) {
    return {
      speaker_pronoun: "em",
      user_address: byContext,
      confidence: "medium",
      reason: "context_hint",
    };
  }

  if (channel === "telegram" && /^-?\d+$/.test(chatId)) {
    const latest = latestTaggedSenderForChat(chatId);
    if (latest) {
      const fromStore = findConfirmedAddressing({
        channel,
        chatId,
        senderId: latest.sender_id,
        senderUsername: latest.sender_username,
        senderName: latest.sender_name,
      });
      if (fromStore) {
        return {
          speaker_pronoun: "em",
          user_address: fromStore,
          confidence: "high",
          reason: "confirmed_mapping",
        };
      }
      const latestName = inferHonorificFromNameWithConfidence(latest.sender_name || "");
      if (latestName) {
        return {
          speaker_pronoun: "em",
          user_address: latestName.user_address,
          confidence: latestName.confidence,
          reason: "name_heuristic",
        };
      }
      const latestUser = inferHonorificFromNameWithConfidence(latest.sender_username || "");
      if (latestUser) {
        return {
          speaker_pronoun: "em",
          user_address: latestUser.user_address,
          confidence: latestUser.confidence,
          reason: "username_heuristic",
        };
      }
    }
  }

  return {
    speaker_pronoun: "em",
    user_address: "anh/chị",
    confidence: "low",
    reason: "fallback",
  };
}

function formatNoteAckReply(params: {
  honorific: UserAddress;
  noteIntent: NoteAckIntent;
}): string | null {
  if (params.noteIntent.mode === "none") {
    return null;
  }
  const honorific = params.honorific || "anh/chị";
  if (params.noteIntent.mode === "ack_note") {
    return `Ok ${honorific}, em note rồi nhé ✍️ ${params.noteIntent.noteText}.`;
  }
  return `Ok ${honorific}, ${honorific} muốn em note nội dung gì để em ghi đúng ý 👀`;
}

function enforceEmAndHonorific(text: string, honorific: UserAddress): string {
  let rewritten = text.trim();
  if (!rewritten || shouldSkipCasualStyleRewrite(rewritten)) {
    return text;
  }
  const targetAddress: UserAddress = honorific || "anh/chị";
  rewritten = rewritten.replace(/(^|[.!?]\s+)Tôi đã\s+/gi, "$1Em đã ");
  rewritten = rewritten.replace(/(^|[.!?]\s+)Tôi sẽ\s+/gi, "$1Em sẽ ");
  rewritten = rewritten.replace(/(^|[.!?]\s+)Tôi\s+/gi, "$1Em ");
  rewritten = rewritten.replace(/(^|[.!?,]\s+)tôi đã\s+/gi, "$1em đã ");
  rewritten = rewritten.replace(/(^|[.!?,]\s+)tôi sẽ\s+/gi, "$1em sẽ ");
  rewritten = rewritten.replace(/(^|[.!?,]\s+)tôi\s+/gi, "$1em ");
  rewritten = rewritten.replace(/\bmình\b/gi, "em");
  rewritten = rewritten.replace(/\btao\b/gi, "em");
  rewritten = rewritten.replace(/\bbạn\b/gi, targetAddress);
  rewritten = rewritten.replace(/\bquý khách\b/gi, targetAddress);
  if (targetAddress === "anh/chị") {
    rewritten = rewritten.replace(/\banh\b/giu, "anh/chị");
    rewritten = rewritten.replace(/\bchị\b/giu, "anh/chị");
    rewritten = rewritten.replace(/anh\/chị\/chị|anh\/chị\/anh/giu, "anh/chị");
  }
  if (targetAddress === "anh" || targetAddress === "chị") {
    rewritten = rewritten.replace(/\banh\/chị\b/giu, targetAddress);
    rewritten = rewritten.replace(/\b(?:anh|chị)\b/giu, targetAddress);
  }
  if (
    (targetAddress === "anh" || targetAddress === "chị") &&
    !/\b(?:anh|chị)\b/iu.test(rewritten) &&
    rewritten.length <= 220 &&
    !rewritten.includes("\n")
  ) {
    if (/\bnhé\b/iu.test(rewritten)) {
      rewritten = rewritten.replace(/\bnhé\b/iu, `${targetAddress} nhé`);
    } else if (/\bạ\b/iu.test(rewritten)) {
      rewritten = rewritten.replace(/\bạ\b/iu, `${targetAddress} ạ`);
    } else {
      rewritten = `${rewritten} ${targetAddress} nhé.`;
    }
  }
  return rewritten.replace(/\s{2,}/g, " ").trim();
}

function shouldSkipCasualStyleRewrite(text: string): boolean {
  const compact = text.trim();
  if (!compact) {
    return true;
  }
  return CASUAL_STYLE_SKIP_PREFIXES.some((prefix) => compact.startsWith(prefix));
}

function rewriteRobotOpeningToCasual(text: string): string {
  let rewritten = text.trim();
  if (!rewritten || shouldSkipCasualStyleRewrite(rewritten)) {
    return text;
  }

  rewritten = rewritten.replace(
    /^Tôi đang xử lý yêu cầu của bạn\.?\s*Vui lòng đợi trong giây lát\.?/i,
    "Em đang xử lý nè, chị đợi em chút nhé 🙂",
  );
  rewritten = rewritten.replace(
    /^Tôi đã ghi nhận yêu cầu của bạn\.?\s*/i,
    "Ok chị, em note rồi nhé ✍️ ",
  );
  rewritten = rewritten.replace(/^Đã ghi nhận\.?\s*/i, "Ok chị, em note rồi nhé ✍️ ");
  rewritten = rewritten.replace(
    /^Bạn muốn tôi tổng hợp về vấn đề gì\?\s*Vui lòng cung cấp thêm thông tin chi tiết(?: về nội dung bạn muốn tổng hợp)?\.?/i,
    "Ok chị, em tổng hợp luôn theo ngữ cảnh vừa trao đổi nhé 📌",
  );
  rewritten = rewritten.replace(
    /^Vui lòng cung cấp thêm thông tin chi tiết(?: về nội dung bạn muốn tổng hợp)?\.?/i,
    "Cho em thêm thông tin cụ thể nhé.",
  );
  rewritten = rewritten.replace(
    /^Cảm ơn bạn đã chia sẻ(?: thông tin này)?\.?\s*/i,
    "Em nhận ý này rồi ✅ ",
  );
  rewritten = rewritten.replace(/^Tôi hiểu rồi\.?\s*/i, "Em hiểu ý chị rồi. ");
  rewritten = rewritten.replace(
    /^Dạ,\s*em xin lỗi[^.?!]*[.?!]\s*(Em sẽ rút kinh nghiệm[^.?!]*[.?!]\s*)?/i,
    "Em hiểu ý chị rồi, để em xử lý gọn hơn nhé. ",
  );
  rewritten = rewritten.replace(/(^|[.!?]\s+)Tôi đã\s+/gi, "$1Em đã ");
  rewritten = rewritten.replace(/(^|[.!?]\s+)Tôi sẽ\s+/gi, "$1Em sẽ ");
  rewritten = rewritten.replace(/(^|[.!?]\s+)Tôi\s+/gi, "$1Em ");
  rewritten = rewritten.replace(/(^|[.!?,]\s+)tôi đã\s+/gi, "$1em đã ");
  rewritten = rewritten.replace(/(^|[.!?,]\s+)tôi sẽ\s+/gi, "$1em sẽ ");
  rewritten = rewritten.replace(/(^|[.!?,]\s+)tôi\s+/gi, "$1em ");
  rewritten = rewritten.replace(/^Vui lòng\s+/i, "Cho em xin ");

  return rewritten.replace(/\s{2,}/g, " ").trim();
}

function buildFailClosedResearchReply(params: {
  query: string;
  reason?: string;
}): string {
  const compactQuery = params.query.replace(/\s+/g, " ").trim();
  const lines = [
    "Không xác minh được dữ liệu research từ nguồn công khai đủ tin cậy ở thời điểm hiện tại.",
    "Không có dữ liệu công khai đủ tin cậy để trả lời chính xác theo yêu cầu.",
    compactQuery ? `Truy vấn đã nhận: ${compactQuery}` : "",
    "Vui lòng thử lại với phạm vi hẹp hơn (nguồn báo cụ thể, khoảng thời gian rõ, hoặc tiêu chí thay thế không phụ thuộc lượt xem).",
  ].filter(Boolean);
  if (params.reason) {
    lines.push(`Lý do kỹ thuật: ${params.reason}`);
  }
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

function countKnownEmoji(text: string): number {
  if (!text) {
    return 0;
  }
  let count = 0;
  for (const emoji of [...CASUAL_EMOJI_POOL, ...TTL_EMOJI_POOL]) {
    if (text.includes(emoji)) {
      count += 1;
    }
  }
  return count;
}

function pickIntentEmoji(text: string): string | null {
  const normalized = normalizeIntentText(text);
  if (!normalized) {
    return null;
  }
  if (normalized.includes("note") || normalized.includes("ghi") || normalized.includes("nhac")) {
    return "✍️";
  }
  if (normalized.includes("tong hop") || normalized.includes("tom tat")) {
    return "📌";
  }
  if (normalized.includes("chot") || normalized.includes("xong") || normalized.includes("done")) {
    return "✅";
  }
  if (normalized.includes("can chu y") || normalized.includes("luu y") || normalized.includes("cho xu ly")) {
    return "👀";
  }
  if (
    normalized.includes("chien luoc") ||
    normalized.includes("muc tieu") ||
    normalized.includes("dinh vi")
  ) {
    return "🎯";
  }
  if (normalized.includes("ho tro") || normalized.includes("support")) {
    return "🤝";
  }
  if (normalized.includes("ok") || normalized.includes("duoc") || normalized.includes("on")) {
    return "🙂";
  }
  return null;
}

function maybeDecorateCasualWithEmoji(text: string): string {
  const compact = (text || "").trim();
  if (!compact || shouldSkipCasualStyleRewrite(compact)) {
    return text;
  }
  if (countKnownEmoji(compact) >= MAX_EMOJI_PER_SHORT_REPLY) {
    return compact;
  }
  const emoji = pickIntentEmoji(compact);
  if (!emoji) {
    return compact;
  }
  if (compact.length > 320) {
    return compact;
  }
  if (compact.includes("\n")) {
    const lines = compact.split("\n");
    const first = (lines[0] || "").trim();
    if (first && !first.includes(emoji) && first.length <= 120) {
      lines[0] = `${first} ${emoji}`;
      return lines.join("\n");
    }
    return compact;
  }
  if (compact.endsWith(emoji)) {
    return compact;
  }
  return `${compact} ${emoji}`;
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

function shouldAddTtlEmoji(params: { query: string; type: TtlQuestionType; rendered: string }): boolean {
  if (!params.rendered || shouldSkipCasualStyleRewrite(params.rendered)) {
    return false;
  }
  if (params.type === "numeric") {
    return false;
  }
  if (params.rendered.includes("\n")) {
    return false;
  }
  if (countKnownEmoji(params.rendered) >= 1) {
    return false;
  }
  let hash = 0;
  for (const ch of params.query || "") {
    hash = (hash + ch.codePointAt(0)!) >>> 0;
  }
  return hash % 4 === 0;
}

function decorateTtlAnswer(params: { query: string; type: TtlQuestionType; rendered: string }): string {
  const compact = (params.rendered || "").trim();
  if (!shouldAddTtlEmoji({ query: params.query, type: params.type, rendered: compact })) {
    return compact;
  }
  if (params.type === "source_confidence") {
    return `🎯 ${compact}`;
  }
  const emoji = pickDeterministic(params.query, TTL_EMOJI_POOL);
  return `${emoji} ${compact}`;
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
    return decorateTtlAnswer({
      query: params.query,
      type,
      rendered: renderConfidenceAnswer({ answer, query: params.query }),
    });
  }
  if (shouldUseSoftGrounded({ type, answer })) {
    return decorateTtlAnswer({
      query: params.query,
      type,
      rendered: renderSoftGroundedAnswer({ type, answer, query: params.query }),
    });
  }
  return decorateTtlAnswer({
    query: params.query,
    type,
    rendered: renderDirectNaturalAnswer({ type, answer, query: params.query }),
  });
}

function runResearchBridge(params: {
  bridgeScript: string;
  query: string;
  timeoutMs: number;
  logger: OpenClawPluginApi["logger"];
}): ResearchBridgeResult | null {
  const query = params.query.slice(0, MAX_RESEARCH_QUERY_CHARS);
  const args = [params.bridgeScript, "--mode", "research", "--query", query];

  const proc = spawnSync("python3", args, {
    encoding: "utf-8",
    timeout: Math.max(5000, params.timeoutMs),
  });

  if (proc.error) {
    params.logger.warn(
      `marketing-memory-auto-retrieve: research bridge spawn failed: ${String(proc.error)}`,
    );
    return null;
  }
  if (proc.status !== 0) {
    const stderr = (proc.stderr || "").trim();
    params.logger.warn(
      `marketing-memory-auto-retrieve: research bridge exit ${String(proc.status)}${
        stderr ? `: ${stderr}` : ""
      }`,
    );
  }

  const stdout = (proc.stdout || "").trim();
  if (!stdout) {
    return null;
  }

  try {
    return JSON.parse(stdout) as ResearchBridgeResult;
  } catch {
    params.logger.warn("marketing-memory-auto-retrieve: research bridge returned non-json output");
    return null;
  }
}

function runTtlBridge(params: {
  bridgeScript: string;
  query: string;
  sessionId: string;
  timeoutMs: number;
  workspace: string;
  baseUrl?: string;
  dbPath?: string;
  logger: OpenClawPluginApi["logger"];
}): TtlBridgeResult | null {
  const query = params.query.slice(0, MAX_TTL_QUERY_CHARS);
  const args = [
    params.bridgeScript,
    "--query",
    query,
    "--session-id",
    params.sessionId || "ttl-default",
    "--workspace",
    params.workspace,
  ];
  const trimmedBaseUrl = params.baseUrl?.trim();
  if (trimmedBaseUrl) {
    args.push("--base-url", trimmedBaseUrl);
  }
  const trimmedDbPath = params.dbPath?.trim();
  if (trimmedDbPath) {
    args.push("--db-path", trimmedDbPath);
  }
  const proc = spawnSync("python3", args, {
    encoding: "utf-8",
    timeout: Math.max(5000, params.timeoutMs),
  });
  if (proc.error) {
    params.logger.warn(`marketing-memory-auto-retrieve: ttl bridge spawn failed: ${String(proc.error)}`);
    return null;
  }
  if (proc.status !== 0) {
    const stderr = (proc.stderr || "").trim();
    params.logger.warn(
      `marketing-memory-auto-retrieve: ttl bridge exit ${String(proc.status)}${stderr ? `: ${stderr}` : ""}`,
    );
  }
  const stdout = (proc.stdout || "").trim();
  if (!stdout) {
    return null;
  }
  try {
    return JSON.parse(stdout) as TtlBridgeResult;
  } catch {
    params.logger.warn("marketing-memory-auto-retrieve: ttl bridge returned non-json output");
    return null;
  }
}

function runRetrieve(params: {
  bridgeScript: string;
  dbPath?: string;
  workspaceId: string;
  canonicalUserId: string;
  provider: string;
  externalUserId: string;
  query: string;
  limit: number;
  timeoutMs: number;
  logger: OpenClawPluginApi["logger"];
}): RetrieveResult | null {
  const args = [params.bridgeScript];
  if (params.dbPath) {
    args.push("--db-path", params.dbPath);
  }
  args.push(
    "retrieve-context",
    "--workspace-id",
    params.workspaceId,
    "--provider",
    params.provider,
    "--external-user-id",
    params.externalUserId,
    "--auto-resolve-canonical",
    "--query",
    params.query,
    "--limit",
    String(params.limit),
    "--output",
    "json",
  );
  if (params.canonicalUserId) {
    args.push("--canonical-user-id", params.canonicalUserId);
  }

  const proc = spawnSync("python3", args, {
    encoding: "utf-8",
    timeout: Math.max(2000, params.timeoutMs),
  });

  if (proc.error) {
    params.logger.warn(`marketing-memory-auto-retrieve: retrieve spawn failed: ${String(proc.error)}`);
    return null;
  }
  if (proc.status !== 0) {
    const stderr = (proc.stderr || "").trim();
    params.logger.warn(
      `marketing-memory-auto-retrieve: retrieve exit ${String(proc.status)}${stderr ? `: ${stderr}` : ""}`,
    );
    return null;
  }

  const stdout = (proc.stdout || "").trim();
  if (!stdout) {
    return null;
  }
  try {
    return JSON.parse(stdout) as RetrieveResult;
  } catch {
    params.logger.warn("marketing-memory-auto-retrieve: retrieve returned non-json output");
    return null;
  }
}

const plugin = {
  id: "marketing-memory-auto-retrieve",
  name: "Marketing Memory Auto Retrieve",
  description:
    "Prepends concise long-term memory summary before agent run for cross-session continuity.",
  configSchema: emptyPluginConfigSchema(),
  register(api: OpenClawPluginApi) {
    api.on("before_agent_start", async (event, ctx) => {
      const agentId = (ctx.agentId ?? "").trim().toLowerCase();
      if (agentId && agentId !== DEFAULT_AGENT_ID) {
        return;
      }

      const prompt = (event.prompt || "").trim();
      if (!prompt || prompt.length < 3) {
        return;
      }

      if (isResearchLikeQuery(prompt)) {
        const bridgeScript = resolveResearchBridgeScriptPath();
        const bridge = runResearchBridge({
          bridgeScript,
          query: prompt,
          timeoutMs: Number(process.env.MARKETING_RESEARCH_TIMEOUT_MS || DEFAULT_RESEARCH_TIMEOUT_MS),
          logger: api.logger,
        });
        const answer =
          toSafeTrimmedText(bridge?.research?.answer) ||
          buildFailClosedResearchReply({
            query: prompt,
            reason: toSafeTrimmedText(bridge?.error) || toSafeTrimmedText(bridge?.details),
          });

        api.logger.info?.(
          `marketing-memory-auto-retrieve: strict research context injected mode=${
            bridge?.research?.research_mode || "unknown"
          }`,
        );

        return {
          systemPrompt: STRICT_RESEARCH_SYSTEM_PROMPT,
          prependContext: `<STRICT_FINAL_ANSWER>\n${answer}\n</STRICT_FINAL_ANSWER>\n`,
        };
      }

      const directPeerId = parseDirectPeerFromSessionKey(ctx.sessionKey);
      const canonicalUserId = directPeerId.startsWith("user_") ? directPeerId : "";
      const provider = parseProviderFromSessionKey(ctx.sessionKey) || (ctx.channelId ?? "").toLowerCase();
      const externalUserId = directPeerId;
      if (!canonicalUserId && !externalUserId) {
        return;
      }

      const bridgeScript = resolveBridgeScriptPath();
      const result = runRetrieve({
        bridgeScript,
        dbPath: process.env.MARKETING_MEMORY_DB_PATH?.trim() || undefined,
        workspaceId: process.env.MARKETING_MEMORY_WORKSPACE_ID?.trim() || DEFAULT_WORKSPACE_ID,
        canonicalUserId,
        provider,
        externalUserId,
        query: prompt.slice(0, 500),
        limit: Number(process.env.MARKETING_MEMORY_RETRIEVE_LIMIT || DEFAULT_LIMIT),
        timeoutMs: Number(process.env.MARKETING_MEMORY_RETRIEVE_TIMEOUT_MS || DEFAULT_TIMEOUT_MS),
        logger: api.logger,
      });

      if (!result?.ok || !result.memory_summary) {
        return;
      }

      const summary = clipSummary(result.memory_summary);
      if (!summary || summary.includes("No relevant long-term memory found")) {
        return;
      }

      api.logger.info?.(
        `marketing-memory-auto-retrieve: injected context canonical=${canonicalUserId} memories=${String(result.memory_count ?? 0)} links=${String(result.link_count ?? 0)}`,
      );

      return {
        prependContext:
          [
            "[Shared Context Summary]",
            `canonical_user_id=${canonicalUserId}`,
            summary,
            "Only use points directly relevant to the current request.",
          ].join("\n") + "\n",
      };
    });

    api.on("before_agent_reply", async (event, ctx) => {
      const agentId = (ctx.agentId ?? "").trim().toLowerCase();
      if (agentId && agentId !== DEFAULT_AGENT_ID) {
        return;
      }

      const cleanedBody = (event.cleanedBody || "").trim();
      const prompt = extractEffectiveUserPrompt(cleanedBody);
      const channelId = (ctx.channelId ?? "").trim().toLowerCase();
      const senderMeta = parseSenderInfoFromPrompt(cleanedBody);
      const telegramGroupId =
        resolveTelegramGroupIdFromSessionKey(ctx.sessionKey) || resolveTelegramGroupIdFromPrompt(cleanedBody);
      const resolvedChatId = telegramGroupId || senderMeta.chatId;

      const inferredAddressing = inferAddressing({
        channel: channelId,
        chatId: resolvedChatId,
        sender: senderMeta,
        text: prompt,
      });
      if (
        inferredAddressing.user_address &&
        inferredAddressing.user_address !== "anh/chị" &&
        (inferredAddressing.reason === "explicit" || inferredAddressing.confidence === "high")
      ) {
        upsertAddressingMapping({
          channel: channelId,
          chatId: resolvedChatId,
          senderId: senderMeta.senderId,
          senderUsername: senderMeta.senderUsername,
          senderName: senderMeta.senderName || senderMeta.senderLabel,
          userAddress: inferredAddressing.user_address,
          confidence: inferredAddressing.confidence,
          reason:
            inferredAddressing.reason === "fallback"
              ? "context_hint"
              : inferredAddressing.reason,
        });
      }
      const isTelegram = channelId === "telegram" || channelId.startsWith("telegram") || !!telegramGroupId;
      
      const signals = extractRoutingSignals(prompt || "");
      api.logger.info?.(
        `[ROUTING_DEBUG] channel_type=${channelId} is_group=${!!telegramGroupId} has_url=${signals.has_url} ` +
        `normalized_text="${normalizeIntentText(prompt || "")}" ` +
        `extracted_signals=${JSON.stringify(signals)}`
      );

      // Veto block: If user clearly intents to use external research / url / recall / script, WE MUST NOT INTERCEPT IT with casual handlers!
      const isVetoedByHighPriorityTask = signals.has_script_phrase || signals.has_url || signals.has_recent_link_reference || signals.has_research_phrase || signals.has_ranking_phrase;

      if (isTelegram && telegramGroupId && prompt && !isVetoedByHighPriorityTask && isTaggedSummaryIntent(prompt)) {
        const windowStartMs = resolveTaggedWindowStartMs(prompt);
        const records = readTaggedMentions({
          chatId: telegramGroupId,
          maxItems: Number(process.env.MARKETING_TAGGED_SUMMARY_LIMIT || DEFAULT_TAGGED_SUMMARY_LIMIT),
          minTimestampMs: windowStartMs,
        });
        updateTaggedStateForRecords(records, "summarized");
        const summaryReply = buildTaggedSummaryReply({
          chatId: telegramGroupId,
          records,
          windowStartMs,
        });
        api.logger.info?.(
          `marketing-memory-auto-retrieve: telegram tagged-summary intercepted group=${telegramGroupId} items=${records.length}`,
        );
        return {
          handled: true,
          reason: "telegram-tagged-summary",
          reply: { text: summaryReply },
        };
      }

      if (
        prompt &&
        !isVetoedByHighPriorityTask &&
        isGroupCasualMentionContext({
          cleanedBody,
          sessionKey: ctx.sessionKey,
          channelId: ctx.channelId,
        })
      ) {
        const honorific = inferredAddressing.user_address || "anh/chị";
        const noteIntent = detectNoteAckIntent(prompt);
        const noteReply = formatNoteAckReply({ honorific, noteIntent });
        if (noteReply && noteIntent.mode === "ack_note") {
          if (isTelegram && telegramGroupId) {
            markTaggedPromptStatus({
              chatId: telegramGroupId,
              prompt,
              status: "acknowledged",
            });
          }
          return {
            handled: true,
            reason: "casual-ack-note",
            reply: { text: noteReply },
          };
        }
        if (noteReply && noteIntent.mode === "missing_content") {
          return {
            handled: true,
            reason: "casual-ack-note-missing-content",
            reply: { text: noteReply },
          };
        }
      }

      const modeDecision = classifyRequestMode({
        prompt,
        sessionKey: ctx.sessionKey,
      });
      api.logger.info?.(
        `marketing-memory-auto-retrieve: mode=${modeDecision.mode} reason=${modeDecision.reason}`,
      );

      if (modeDecision.mode === "ttl_project" && prompt) {
        const ttlBridge = runTtlBridge({
          bridgeScript: resolveTtlBridgeScriptPath(),
          query: prompt,
          sessionId: (ctx.sessionKey || "").trim() || "ttl-default",
          timeoutMs: Number(process.env.MARKETING_TTL_TIMEOUT_MS || DEFAULT_TTL_TIMEOUT_MS),
          workspace: process.env.MARKETING_TTL_WORKSPACE?.trim() || DEFAULT_TTL_WORKSPACE,
          baseUrl: process.env.MARKETING_TTL_BASE_URL?.trim() || undefined,
          dbPath: process.env.MARKETING_TTL_DB_PATH?.trim() || undefined,
          logger: api.logger,
        });
        const ttlAnswer = toSafeTrimmedText(ttlBridge?.answer);
        if (ttlBridge?.ok && ttlAnswer) {
          if (isTelegram && telegramGroupId) {
            markTaggedPromptStatus({
              chatId: telegramGroupId,
              prompt,
              status: "actioned",
            });
          }
          api.logger.info?.(
            `marketing-memory-auto-retrieve: ttl grounded intercepted sources=${String(ttlBridge.source_count ?? 0)}`,
          );
          return {
            handled: true,
            reason: "ttl-grounded-bridge",
            reply: { text: formatTtlSoftAnswer({ answer: ttlAnswer, query: prompt }) },
          };
        }
        if (!shouldFailClosedWhenTtlMiss(prompt)) {
          api.logger.info?.(
            `marketing-memory-auto-retrieve: ttl miss -> fallback general (${toSafeTrimmedText(ttlBridge?.error) || "unknown"})`,
          );
          return;
        }
        api.logger.info?.(
          `marketing-memory-auto-retrieve: ttl grounded fail-closed (${toSafeTrimmedText(ttlBridge?.error) || "unknown"})`,
        );
        if (isTelegram && telegramGroupId) {
          markTaggedPromptStatus({
            chatId: telegramGroupId,
            prompt,
            status: "actioned",
          });
        }
        return {
          handled: true,
          reason: "ttl-grounded-fail-closed",
          reply: { text: "Không đủ dữ liệu trong bộ tri thức hiện có." },
        };
      }

      if (modeDecision.mode !== "research" || !prompt) {
        return;
      }

      const bridgeScript = resolveResearchBridgeScriptPath();
      const bridge = runResearchBridge({
        bridgeScript,
        query: prompt,
        timeoutMs: Number(process.env.MARKETING_RESEARCH_TIMEOUT_MS || DEFAULT_RESEARCH_TIMEOUT_MS),
        logger: api.logger,
      });

      const answer = toSafeTrimmedText(bridge?.research?.answer);
      if (answer) {
        if (isTelegram && telegramGroupId) {
          markTaggedPromptStatus({
            chatId: telegramGroupId,
            prompt,
            status: "actioned",
          });
        }
        api.logger.info?.(
          `marketing-memory-auto-retrieve: strict research intercepted mode=${
            bridge?.research?.research_mode || "unknown"
          }`,
        );
        return {
          handled: true,
          reason: "strict-research-bridge",
          reply: { text: answer },
        };
      }

      const reason = toSafeTrimmedText(bridge?.error) || toSafeTrimmedText(bridge?.details);
      if (isTelegram && telegramGroupId) {
        markTaggedPromptStatus({
          chatId: telegramGroupId,
          prompt,
          status: "actioned",
        });
      }
      return {
        handled: true,
        reason: "strict-research-fail-closed",
        reply: { text: buildFailClosedResearchReply({ query: prompt, reason }) },
      };
    });

    api.on("message_sending", async (event, ctx) => {
      const original = toSafeTrimmedText(event.content);
      if (!original) {
        return;
      }
      const metadata = (event.metadata || {}) as MessageSendingMetadata;
      const channel = toSafeLowerText(metadata.channel || ctx.channelId);
      if (!channel) {
        return;
      }
      if (!["telegram", "zalo", "zalouser"].includes(channel)) {
        return;
      }
      const target = toSafeTrimmedText(event.to);
      if (!target) {
        return;
      }
      const isGroupTarget = channel === "telegram" && isLikelyGroupTarget(channel, target);
      const targetChatId = channel === "telegram" ? (target.match(/-?\d+/)?.[0] || "") : target;
      if (isGroupTarget && targetChatId) {
        if (original.startsWith("Tổng hợp tin nhắn đã tag bot")) {
          markLatestTaggedForChatStatus(targetChatId, "summarized");
        } else if (original !== "Không đủ dữ liệu trong bộ tri thức hiện có.") {
          markLatestTaggedForChatStatus(targetChatId, "actioned");
        }
      }
      const latestTagged = isGroupTarget && targetChatId ? latestTaggedSenderForChat(targetChatId) : null;
      const casualRewritten = rewriteRobotOpeningToCasual(original);
      const addressing = inferAddressing({
        channel,
        chatId: targetChatId,
        sender: {
          chatId: targetChatId,
          senderId: latestTagged?.sender_id || (!isGroupTarget ? target : ""),
          senderUsername: latestTagged?.sender_username || "",
          senderName: latestTagged?.sender_name || "",
          senderLabel: latestTagged?.sender_name || latestTagged?.sender_username || "",
        },
        text: original,
      });
      const rewritten = maybeDecorateCasualWithEmoji(
        enforceEmAndHonorific(casualRewritten, addressing.user_address),
      );
      if (!rewritten || rewritten === original) {
        return;
      }
      api.logger.info?.(
        `marketing-memory-auto-retrieve: casual style guard applied channel=${channel} to=${target} address=${String(addressing.user_address ?? "")} confidence=${addressing.confidence} reason=${addressing.reason}`,
      );
      return { content: rewritten };
    });
  },
};

export const __test__ = {
  classifyRequestMode,
  isExternalResearchQuery,
  isStrictProjectQuery,
  shouldFailClosedWhenTtlMiss,
  inferAddressing,
  detectNoteAckIntent,
  formatNoteAckReply,
  upsertAddressingMapping,
  findConfirmedAddressing,
  enforceEmAndHonorific,
  maybeDecorateCasualWithEmoji,
  countKnownEmoji,
  pickIntentEmoji,
  rewriteRobotOpeningToCasual,
  formatTtlSoftAnswer,
  isTaggedSummaryIntent,
  buildTaggedSummaryReply,
  shouldSkipCasualStyleRewrite,
  resolveTtlBridgeScriptPath,
  resolveResearchBridgeScriptPath,
};

export default plugin;
