import { existsSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { __test__ } from "./index.js";

type RouteCase = {
  query: string;
  expectedMode: "ttl_project" | "research";
  expectedBridgePath: "anythingllm_ttl_bridge.py" | "gptr_bridge.py";
};

const cases: RouteCase[] = [
  // Knowledge / AnythingLLM
  {
    query: "Cho tôi tài liệu nội bộ dự án Noble Palace Tây Thăng Long",
    expectedMode: "ttl_project",
    expectedBridgePath: "anythingllm_ttl_bridge.py",
  },
  {
    query: "Factsheet Noble Palace Tây Thăng Long có gì nổi bật?",
    expectedMode: "ttl_project",
    expectedBridgePath: "anythingllm_ttl_bridge.py",
  },
  {
    query: "Cho tôi knowledge base của dự án TTL",
    expectedMode: "ttl_project",
    expectedBridgePath: "anythingllm_ttl_bridge.py",
  },
  {
    query: "Dự án này có thông tin gì về vị trí, tiện ích, concept sản phẩm?",
    expectedMode: "ttl_project",
    expectedBridgePath: "anythingllm_ttl_bridge.py",
  },

  // Research / GPT Researcher
  {
    query: "Nghiên cứu cho tôi tình hình thị trường bất động sản TP.HCM quý 1/2026",
    expectedMode: "research",
    expectedBridgePath: "gptr_bridge.py",
  },
  {
    query: "Hãy tự nghiên cứu và tổng hợp xu hướng bất động sản Hà Nội năm 2026",
    expectedMode: "research",
    expectedBridgePath: "gptr_bridge.py",
  },
  {
    query: "So sánh tín hiệu thị trường BĐS TP.HCM và Hà Nội gần đây",
    expectedMode: "research",
    expectedBridgePath: "gptr_bridge.py",
  },
  {
    query: "Tìm giúp tôi các nguồn tin về giá vàng hôm nay",
    expectedMode: "research",
    expectedBridgePath: "gptr_bridge.py",
  },
];

describe("marketing-memory-auto-retrieve Telegram route classification", () => {
  it("classifies sample Telegram queries into ttl_project vs research and resolves bridge scripts", () => {
    const ttlPath = __test__.resolveTtlBridgeScriptPath();
    const researchPath = __test__.resolveResearchBridgeScriptPath();

    expect(ttlPath.endsWith("anythingllm_ttl_bridge.py")).toBe(true);
    expect(researchPath.endsWith("gptr_bridge.py")).toBe(true);
    expect(existsSync(ttlPath)).toBe(true);
    expect(existsSync(researchPath)).toBe(true);

    for (const testcase of cases) {
      const route = __test__.classifyRequestMode({
        prompt: testcase.query,
        sessionKey: "agent:marketing-director:telegram:group:-5284662727",
      });
      const actualMode = route.mode;
      const actualBridgePath = actualMode === "ttl_project" ? ttlPath : researchPath;

      expect(actualMode).toBe(testcase.expectedMode);
      expect(path.basename(actualBridgePath)).toBe(testcase.expectedBridgePath);
    }
  });
});
