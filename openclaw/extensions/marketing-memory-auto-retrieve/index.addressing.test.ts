import { mkdtempSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { __test__ } from "./index.js";

describe("marketing-memory-auto-retrieve addressing inference", () => {
  let tempDir = "";
  let previousAddressingStorePath: string | undefined;

  beforeEach(() => {
    tempDir = mkdtempSync(path.join(os.tmpdir(), "marketing-addressing-"));
    previousAddressingStorePath = process.env.MARKETING_ADDRESSING_STORE_PATH;
    process.env.MARKETING_ADDRESSING_STORE_PATH = path.join(tempDir, "profiles.json");
  });

  afterEach(() => {
    if (previousAddressingStorePath == null) {
      delete process.env.MARKETING_ADDRESSING_STORE_PATH;
    } else {
      process.env.MARKETING_ADDRESSING_STORE_PATH = previousAddressingStorePath;
    }
    rmSync(tempDir, { recursive: true, force: true });
  });

  it("explicit override wins: Minh + 'gọi chị nhé' => chị and persists", () => {
    const first = __test__.inferAddressing({
      channel: "telegram",
      chatId: "-1001",
      sender: { senderId: "u-minh", senderName: "Minh", senderUsername: "minh_88" },
      text: "@bot gọi chị nhé",
    });
    expect(first.user_address).toBe("chị");
    expect(first.confidence).toBe("high");
    expect(first.reason).toBe("explicit");

    __test__.upsertAddressingMapping({
      channel: "telegram",
      chatId: "-1001",
      senderId: "u-minh",
      senderName: "Minh",
      senderUsername: "minh_88",
      userAddress: "chị",
      confidence: "high",
      reason: "explicit",
    });

    const next = __test__.inferAddressing({
      channel: "telegram",
      chatId: "-1001",
      sender: { senderId: "u-minh", senderName: "Minh", senderUsername: "minh_88" },
      text: "note lại giúp em",
    });
    expect(next.user_address).toBe("chị");
    expect(next.reason).toBe("confirmed_mapping");
  });

  it("explicit override beats name heuristic: Giang + 'tôi là nam' => anh", () => {
    const inferred = __test__.inferAddressing({
      channel: "telegram",
      chatId: "-1002",
      sender: { senderId: "u-giang", senderName: "Giang", senderUsername: "giang_22" },
      text: "tôi là nam",
    });
    expect(inferred.user_address).toBe("anh");
    expect(inferred.confidence).toBe("high");
    expect(inferred.reason).toBe("explicit");
  });

  it("confirmed mapping persists and wins over later hints", () => {
    __test__.upsertAddressingMapping({
      channel: "telegram",
      chatId: "-1003",
      senderId: "u-thang",
      senderName: "Thắng",
      senderUsername: "thang.nguyen",
      userAddress: "anh",
      confidence: "high",
      reason: "explicit",
    });
    const inferred = __test__.inferAddressing({
      channel: "telegram",
      chatId: "-1003",
      sender: { senderId: "u-thang", senderName: "Giang", senderUsername: "giangtran_22" },
      text: "chị đang cần chốt nhanh",
    });
    expect(inferred.user_address).toBe("anh");
    expect(inferred.reason).toBe("confirmed_mapping");
  });

  it("confirmed mapping for Giang stays chị", () => {
    __test__.upsertAddressingMapping({
      channel: "telegram",
      chatId: "-1004",
      senderId: "u-giang",
      senderName: "Giang",
      senderUsername: "giangtran_22",
      userAddress: "chị",
      confidence: "high",
      reason: "explicit",
    });
    const inferred = __test__.inferAddressing({
      channel: "telegram",
      chatId: "-1004",
      sender: { senderId: "u-giang", senderName: "Giang", senderUsername: "giangtran_22" },
      text: "tóm tắt giúp em",
    });
    expect(inferred.user_address).toBe("chị");
    expect(inferred.reason).toBe("confirmed_mapping");
  });

  it("name heuristic - clear male names => anh", () => {
    for (const name of ["Thắng", "Hùng", "Dũng", "Tuấn"]) {
      const inferred = __test__.inferAddressing({
        channel: "telegram",
        chatId: "-1005",
        sender: { senderId: `u-${name}`, senderName: name, senderUsername: "" },
        text: "check",
      });
      expect(inferred.user_address, name).toBe("anh");
      expect(["high", "medium"]).toContain(inferred.confidence);
    }
  });

  it("name heuristic - clear female names => chị", () => {
    for (const name of ["Hương", "Linh", "Trang", "Lan"]) {
      const inferred = __test__.inferAddressing({
        channel: "telegram",
        chatId: "-1006",
        sender: { senderId: `u-${name}`, senderName: name, senderUsername: "" },
        text: "check",
      });
      expect(inferred.user_address, name).toBe("chị");
      expect(["high", "medium"]).toContain(inferred.confidence);
    }
  });

  it("ambiguous names fallback safely (except Giang medium chị)", () => {
    const expected: Record<string, string> = {
      Giang: "chị",
      Minh: "anh/chị",
      Anh: "anh/chị",
      Dương: "anh/chị",
      Hà: "anh/chị",
      Bình: "anh/chị",
    };
    for (const [name, address] of Object.entries(expected)) {
      const inferred = __test__.inferAddressing({
        channel: "telegram",
        chatId: "-1007",
        sender: { senderId: `u-${name}`, senderName: name, senderUsername: "" },
        text: "check",
      });
      expect(inferred.user_address, name).toBe(address);
      if (address === "anh/chị") {
        expect(inferred.confidence, name).toBe("low");
      } else {
        expect(inferred.confidence, name).toBe("medium");
      }
    }
  });

  it("username heuristic covers common handles and keeps ambiguous safe", () => {
    const cases = [
      { username: "thang.nguyen99", expected: "anh", confidence: ["high", "medium"] as const },
      { username: "giangtran_22", expected: "chị", confidence: "medium" },
      { username: "minhxinh", expected: "anh/chị", confidence: "low" },
      { username: "duong.le", expected: "anh/chị", confidence: "low" },
    ] as const;
    for (const sample of cases) {
      const inferred = __test__.inferAddressing({
        channel: "telegram",
        chatId: "-1008",
        sender: { senderId: `u-${sample.username}`, senderName: "", senderUsername: sample.username },
        text: "check",
      });
      expect(inferred.user_address, sample.username).toBe(sample.expected);
      if (Array.isArray(sample.confidence)) {
        expect(sample.confidence, sample.username).toContain(inferred.confidence);
      } else {
        expect(inferred.confidence, sample.username).toBe(sample.confidence);
      }
    }
  });
});

describe("marketing-memory-auto-retrieve rendering + regression guards", () => {
  let tempDir = "";
  let previousAddressingStorePath: string | undefined;

  beforeEach(() => {
    tempDir = mkdtempSync(path.join(os.tmpdir(), "marketing-addressing-render-"));
    previousAddressingStorePath = process.env.MARKETING_ADDRESSING_STORE_PATH;
    process.env.MARKETING_ADDRESSING_STORE_PATH = path.join(tempDir, "profiles.json");
  });

  afterEach(() => {
    if (previousAddressingStorePath == null) {
      delete process.env.MARKETING_ADDRESSING_STORE_PATH;
    } else {
      process.env.MARKETING_ADDRESSING_STORE_PATH = previousAddressingStorePath;
    }
    rmSync(tempDir, { recursive: true, force: true });
  });

  it("casual note female: em/chị, no tôi-bạn-quý khách", () => {
    const prompt = "@bot note lại giúp chị là khi trả lời TTL phải ưu tiên fact cứng trước";
    const noteIntent = __test__.detectNoteAckIntent(prompt);
    expect(noteIntent.mode).toBe("ack_note");
    const inferred = __test__.inferAddressing({
      channel: "telegram",
      chatId: "-2001",
      sender: { senderId: "u-giang", senderName: "Giang" },
      text: prompt,
    });
    const reply = __test__.formatNoteAckReply({
      honorific: inferred.user_address,
      noteIntent,
    });
    expect(reply).toContain("em note rồi");
    expect(reply).toContain("chị");
    expect(reply).toContain("✍️");
    expect(reply).not.toMatch(/\btôi\b|\bbạn\b|\bquý khách\b/i);
  });

  it("casual note male: em/anh", () => {
    const prompt = "@bot note lại giúp anh là từ giờ gọi anh nhé";
    const noteIntent = __test__.detectNoteAckIntent(prompt);
    const inferred = __test__.inferAddressing({
      channel: "telegram",
      chatId: "-2002",
      sender: { senderId: "u-minh", senderName: "Minh" },
      text: prompt,
    });
    const reply = __test__.formatNoteAckReply({
      honorific: inferred.user_address,
      noteIntent,
    });
    expect(reply).toContain("em");
    expect(reply).toContain("anh");
    expect(reply).toContain("✍️");
    expect(reply).not.toMatch(/\btôi\b|\bbạn\b|\bquý khách\b/i);
  });

  it("TTL fact female remains grounded and natural", () => {
    const grounded = __test__.formatTtlSoftAnswer({
      answer: "2.448 căn",
      query: "@bot dự án có bao nhiêu căn?",
    });
    const rewritten = __test__.enforceEmAndHonorific(grounded, "chị");
    expect(rewritten).toContain("2.448 căn");
    expect(rewritten).toContain("chị");
    expect(rewritten).not.toMatch(/\btôi\b|\bbạn\b|\bquý khách\b/i);
  });

  it("TTL fact male remains grounded and natural", () => {
    const grounded = __test__.formatTtlSoftAnswer({
      answer: "77 ha; 42,04 ha (420.353 m2)",
      query: "@bot quy mô tổng thể là gì?",
    });
    const rewritten = __test__.enforceEmAndHonorific(grounded, "anh");
    expect(rewritten).toContain("77 ha");
    expect(rewritten).toContain("42,04 ha");
    expect(rewritten).toContain("anh");
  });

  it("fail-closed string is kept exact", () => {
    const failClosed = "Không đủ dữ liệu trong bộ tri thức hiện có.";
    expect(__test__.enforceEmAndHonorific(failClosed, "chị")).toBe(failClosed);
    expect(__test__.maybeDecorateCasualWithEmoji(failClosed)).toBe(failClosed);
  });

  it("tagged-summary keeps exact first line and adds readable emoji sections", () => {
    const summaryText = "Tổng hợp tin nhắn đã tag bot (group -100123)\n1) Tóm tắt chung";
    const rewritten = __test__.enforceEmAndHonorific(
      __test__.rewriteRobotOpeningToCasual(summaryText),
      "anh",
    );
    expect(rewritten).toBe(summaryText);

    const generated = __test__.buildTaggedSummaryReply({
      chatId: "-100123",
      records: [
        {
          channel: "telegram",
          chat_id: "-100123",
          sender_name: "Giang",
          sender_username: "giangtran",
          timestamp_ms: Date.now(),
          text: "@bot tổng hợp giúp chị",
        },
      ],
      windowStartMs: null,
    });
    expect(generated.startsWith("Tổng hợp tin nhắn đã tag bot")).toBe(true);
    expect(generated).toContain("1) 📌 Tóm tắt chung");
    expect(generated).toContain("4) ✅ Việc cần follow-up");
    expect(generated).toContain("5) 👀 Việc chưa được trả lời rõ");
  });

  it("action intent still works: note + summary intent", () => {
    const note = __test__.detectNoteAckIntent("@bot note lại giúp chị");
    expect(note.mode).toBe("missing_content");
    expect(__test__.isTaggedSummaryIntent("@bot tổng hợp cho tao")).toBe(true);
    expect(__test__.isTaggedSummaryIntent("@bot tóm tắt các tin được tag hôm nay")).toBe(true);
  });

  it("tagged-summary renders stateful sections and status counters", () => {
    const generated = __test__.buildTaggedSummaryReply({
      chatId: "-100123",
      records: [
        {
          channel: "telegram",
          chat_id: "-100123",
          sender_name: "Leo",
          message_id: "11",
          timestamp_ms: Date.now() - 10000,
          text: "@bot note lại giúp chị là ưu tiên fact cứng",
          status: "acknowledged",
          tags: ["note"],
        },
        {
          channel: "telegram",
          chat_id: "-100123",
          sender_name: "Giang",
          message_id: "12",
          timestamp_ms: Date.now() - 5000,
          text: "@bot kiểm tra lại giúp chị số căn dự án?",
          status: "pending_followup",
          tags: ["question", "task"],
        },
      ],
      windowStartMs: null,
    });
    expect(generated).toContain("Trạng thái: new=");
    expect(generated).toContain("6) ✅ Việc đã xử lý");
    expect(generated).toContain("pending_followup");
  });

  it("casual emoji policy does not spam", () => {
    const decorated = __test__.maybeDecorateCasualWithEmoji("Ok chị, em chốt nhanh cho chị như này");
    expect(__test__.countKnownEmoji(decorated)).toBeLessThanOrEqual(2);
  });

  it("TTL formatting keeps fact and stays restrained on emoji", () => {
    const output = __test__.formatTtlSoftAnswer({
      answer: "Tổng diện tích 77 ha; diện tích nghiên cứu khoảng 42,04 ha",
      query: "quy mô tổng thể của dự án là gì?",
    });
    expect(output).toContain("77 ha");
    expect(output).toContain("42,04 ha");
    expect(__test__.countKnownEmoji(output)).toBeLessThanOrEqual(1);
  });
});

describe("marketing-memory-auto-retrieve request mode routing", () => {
  it("routes TTL project fact to ttl_project mode", () => {
    const routed = __test__.classifyRequestMode({
      prompt: "@bot dự án có bao nhiêu căn?",
      sessionKey: "agent:marketing-director:telegram:group:-5284662727",
    });
    expect(routed.mode).toBe("ttl_project");
  });

  it("routes general knowledge to general_assistant mode", () => {
    const routed = __test__.classifyRequestMode({
      prompt: "Kimi là gì?",
      sessionKey: "agent:marketing-director:telegram:group:-5284662727",
    });
    expect(routed.mode).toBe("general_assistant");
  });

  it("routes market/competitor to research mode", () => {
    const routed = __test__.classifyRequestMode({
      prompt: "Thị trường Ciputra Hà Nội hiện ai mạnh?",
      sessionKey: "agent:marketing-director:telegram:group:-5284662727",
    });
    expect(routed.mode).toBe("research");
  });

  it("routes strict project prompt to ttl_project and keeps fail-closed policy", () => {
    const prompt = "Trong bộ tri thức TTL hiện có, doanh thu Q1/2026 của chủ đầu tư là bao nhiêu?";
    const routed = __test__.classifyRequestMode({
      prompt,
      sessionKey: "agent:marketing-director:telegram:group:-5284662727",
    });
    expect(routed.mode).toBe("ttl_project");
    expect(__test__.isStrictProjectQuery(prompt)).toBe(true);
    expect(__test__.shouldFailClosedWhenTtlMiss(prompt)).toBe(true);
  });

  it("routes internal-doc / knowledge-base queries to ttl_project mode", () => {
    const routed = __test__.classifyRequestMode({
      prompt: "Cho em xem tài liệu nội bộ về dự án này",
      sessionKey: "agent:marketing-director:telegram:group:-5284662727",
    });
    expect(routed.mode).toBe("ttl_project");
  });

  it("routes external current-info query to research mode", () => {
    const routed = __test__.classifyRequestMode({
      prompt: "@bot giá vàng hôm nay bao nhiêu?",
      sessionKey: "agent:marketing-director:telegram:group:-5284662727",
    });
    expect(routed.mode).toBe("research");
  });

  it("allows ttl miss fallback for non-strict pronoun follow-up", () => {
    const strictMiss = __test__.shouldFailClosedWhenTtlMiss("dự án có bao nhiêu căn?");
    const nonStrictMiss = __test__.shouldFailClosedWhenTtlMiss("vậy còn cái trên?");
    expect(strictMiss).toBe(true);
    expect(nonStrictMiss).toBe(false);
  });
});
