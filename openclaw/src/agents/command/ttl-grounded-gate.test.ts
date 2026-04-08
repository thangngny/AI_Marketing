import { describe, expect, it } from "vitest";
import { runTtlGroundedBridge, shouldApplyTtlGroundedGate } from "./ttl-grounded-gate.js";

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

describe("ttl-grounded-gate", () => {
  it("routes TTL direct query phrased as 'định vị hiện tại của dự án'", () => {
    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId: "sess-ttl-direct",
        query: "@NeoLab_04bot định vị hiện tại của dự án là gì?",
      }),
    ).toBe(true);
  });

  it("routes TTL direct fact query for project scale", () => {
    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId: "sess-ttl-scale",
        query: "@NeoLab_04bot quy mô tổng thể của dự án là gì?",
      }),
    ).toBe(true);
  });

  it("does not route note/summary action-intent into TTL hard gate", () => {
    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId: "sess-a",
        query: "@NeoLab_04bot note lại giúp chị là khi trả lời TTL phải ưu tiên fact cứng trước",
      }),
    ).toBe(false);

    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId: "sess-a",
        query: "@NeoLab_04bot tổng hợp các tin nhắn được tag hôm nay",
      }),
    ).toBe(false);
  });

  it("does not force generic non-project livestream questions into TTL mode", () => {
    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId: "sess-general-live",
        query: "Livestream marketing là gì?",
      }),
    ).toBe(false);
  });

  it("forces strict project wording into TTL mode", () => {
    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId: "sess-strict-project",
        query: "Trong bộ tri thức TTL hiện có, doanh thu Q1/2026 của chủ đầu tư là bao nhiêu?",
      }),
    ).toBe(true);
  });

  it("keeps sticky continuity only for follow-up pronouns", async () => {
    const sessionId = "ttl-sticky-followup";
    const result = await runTtlGroundedBridge({
      workspaceDir: "/tmp/workspace",
      query: "dự án có bao nhiêu căn?",
      sessionId,
      existsSyncFn: () => true,
      runProcessFn: makeBridgeResult({
        status: 0,
        stdout: JSON.stringify({
          ok: true,
          answer: "2.448 căn.",
        }),
      }),
    });
    expect(result.reason).toBe("ttl_bridge_answer");
    expect(result.text).toBe("Dự án này có 2.448 căn nhé.");

    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId,
        query: "vậy còn phân khu trọng tâm thì sao?",
      }),
    ).toBe(true);

    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId,
        query: "còn format standard thì sao?",
      }),
    ).toBe(true);

    expect(
      shouldApplyTtlGroundedGate({
        agentId: "marketing-director",
        sessionId,
        query: "@NeoLab_04bot tổng hợp cho tao",
      }),
    ).toBe(false);
  });

  it("uses source-confidence phrasing only when query asks confidence/source", async () => {
    const result = await runTtlGroundedBridge({
      workspaceDir: "/tmp/workspace",
      query: "nguồn nào mạnh hơn và độ chắc chắn ra sao?",
      sessionId: "sess-source-confidence",
      existsSyncFn: () => true,
      runProcessFn: makeBridgeResult({
        status: 0,
        stdout: JSON.stringify({
          ok: true,
          answer: "factsheet/chính sách mạnh hơn livestream note.",
        }),
      }),
    });
    expect(result.reason).toBe("ttl_bridge_answer");
    expect(result.text).toMatch(
      /^(Nếu xét theo fact hiện có thì|Theo nguồn dữ liệu em đang bám thì|Về độ chắc chắn, dữ liệu hiện tại thể hiện là): /,
    );
  });
});
