import { describe, expect, it } from "vitest";
import {
  buildStrictResearchDeliveryMessages,
  classifyResearchQuery,
  isExternalResearchQuery,
  isStrictResearchQuery,
  runStrictResearchBridge,
  sanitizeStrictResearchText,
  shouldApplyResearchGate,
} from "./strict-research-gate.js";

function makeBridgeResult(params: {
  status: number | null;
  stdout?: string;
  stderr?: string;
  error?: Error;
}) {
  return async () => ({
    stdout: params.stdout ?? "",
    stderr: params.stderr ?? "",
    status: params.status,
    error: params.error,
  });
}

describe("strict-research-gate", () => {
  it("detects strict research query", () => {
    expect(isStrictResearchQuery("10 bài báo nhiều lượt view nhất về Sunshine Group")).toBe(true);
    expect(isStrictResearchQuery("cho tôi URL chính xác")).toBe(true);
    expect(isStrictResearchQuery("nội dung chào hỏi bình thường")).toBe(false);
  });

  it("routes external market/news-style questions into research mode", () => {
    expect(isExternalResearchQuery("Thị trường Ciputra Hà Nội hiện ai mạnh?")).toBe(true);
    expect(isExternalResearchQuery("Xu hướng BĐS cao cấp Hà Nội hiện nay là gì?")).toBe(true);
    expect(isExternalResearchQuery("Kimi là gì?")).toBe(false);
    expect(classifyResearchQuery("Đối thủ trực tiếp của Noble West Lake là ai?")).toBe("external");
    expect(classifyResearchQuery("Cho tôi URL chính xác")).toBe("strict");
  });

  it("applies research gate for strict and external intents", () => {
    expect(
      shouldApplyResearchGate({
        agentId: "marketing-director",
        query: "Thị trường Ciputra Hà Nội hiện ai mạnh?",
      }),
    ).toBe(true);
    expect(
      shouldApplyResearchGate({
        agentId: "marketing-director",
        query: "cho tôi URL chính xác",
      }),
    ).toBe(true);
    expect(
      shouldApplyResearchGate({
        agentId: "marketing-director",
        query: "Kimi là gì?",
      }),
    ).toBe(false);
  });

  it("strips markdown links to raw URLs", () => {
    const input = "Nguồn: [VnExpress](https://vnexpress.net/test-url)";
    expect(sanitizeStrictResearchText(input)).toBe("Nguồn: https://vnexpress.net/test-url");
  });

  it("returns bridge strict answer when bridge succeeds", async () => {
    const output = {
      research: {
        research_mode: "strict_verified",
        answer:
          "Tiêu đề: Test\nNguồn: vnexpress.net\nURL: [VnExpress](https://vnexpress.net/test-url)\nGhi chú xác minh: verified",
      },
    };
    const result = await runStrictResearchBridge({
      workspaceDir: "/tmp/workspace",
      query: "cho tôi URL chính xác",
      existsSyncFn: () => true,
      runProcessFn: makeBridgeResult({
        status: 0,
        stdout: JSON.stringify(output),
      }),
    });
    expect(result.reason).toBe("bridge_strict_answer");
    expect(result.bridgeMode).toBe("strict_verified");
    expect(result.text).toContain("https://vnexpress.net/test-url");
    expect(result.text).not.toContain("[VnExpress](");
  });

  it("fails closed when bridge fails", async () => {
    const result = await runStrictResearchBridge({
      workspaceDir: "/tmp/workspace",
      query: "thông tin thật, không giả định",
      existsSyncFn: () => true,
      runProcessFn: makeBridgeResult({
        status: 2,
        stderr: JSON.stringify({
          error: "GPT Researcher call failed",
          details: "network error",
        }),
      }),
    });
    expect(result.reason).toBe("bridge_fail_closed");
    expect(result.text).toContain("Không xác minh được");
    expect(result.text).toContain("GPT Researcher call failed");
  });

  it("splits complex strict research text into multiple delivery messages", () => {
    const text = [
      "### Tin 1 — Kết luận nhanh",
      "- Ý 1",
      "",
      "### Tin 2 — Bức tranh thị trường",
      "- Ý 2",
      "",
      "### Tin 3 — Hàm ý marketing / bán hàng",
      "- Ý 3",
    ].join("\n");
    const parts = buildStrictResearchDeliveryMessages({
      query:
        "Hãy nghiên cứu thị trường như 1 chuyên gia Marketing BĐS 10 năm, tổng hợp Ciputra tháng 1-2-3/2026",
      text,
      reason: "bridge_strict_answer",
    });
    expect(parts.length).toBe(3);
    expect(parts[0]).toContain("Tin 1");
    expect(parts[1]).toContain("Tin 2");
    expect(parts[2]).toContain("Tin 3");
  });

  it("keeps fail-closed exact output as single delivery message", () => {
    const parts = buildStrictResearchDeliveryMessages({
      query: "Trong bộ tri thức TTL hiện có, doanh thu Q1/2026 là bao nhiêu?",
      text: "Không đủ dữ liệu trong bộ tri thức hiện có.",
      reason: "bridge_fail_closed",
    });
    expect(parts).toEqual(["Không đủ dữ liệu trong bộ tri thức hiện có."]);
  });
});
