#!/usr/bin/env python3
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import gptr_bridge


def make_item(domain: str, title: str, snippet: str, published_at: str = "2026-03-01") -> dict:
    return {
        "source_url": f"https://{domain}/article",
        "source_domain": domain,
        "source_title": title,
        "published_at": published_at,
        "snippet": snippet,
        "claim_type": "article",
        "verification_status": "verified",
    }


live_eval_cases = [
    {"query": "Cho tôi danh sách 6 chủ đầu tư BĐS có quỹ đất lớn và năng lực triển khai mạnh", "expected_intent": "developer_strength_ranking", "requested_count": 6},
    {"query": "Ai đang dẫn đầu mảng chung cư hạng sang tại TP.HCM?", "expected_intent": "developer_strength_ranking", "requested_count": 5},
    {"query": "So sánh Sunshine Group và Novaland về quỹ đất và tiến độ hiện nay", "expected_intent": "competitor_ranking"},
    {"query": "Thị trường biệt thự ven biển Phú Quốc hiện tại ra sao?", "expected_intent": "market_snapshot"},
    {"query": "Dự báo giá căn hộ studio TP.HCM cuối 2026", "expected_intent": "forecast_outlook"},
    {"query": "Nguyên nhân khiến thanh khoản condotel Vũng Tàu chậm lại", "expected_intent": "why_analysis"},
    {"query": "Hồ sơ dự án The Metropole Hanoi mới nhất", "expected_intent": "project_profile"},
    {"query": "Báo cáo phân khúc nhà liền thổ khu Đông Sài Gòn", "expected_intent": "market_snapshot"},
    {"query": "So sánh quỹ đất Vinhomes với Novaland tại Hà Nội", "expected_intent": "competitor_ranking"},
    {"query": "Tư vấn chiến lược đầu tư đất nền Bình Dương 2025", "expected_intent": "generic"},
    {"query": "Xu hướng giá nhà phố trung tâm quận 1 hiện nay", "expected_intent": "trend_summary"},
    {"query": "Mức độ sôi động của thị trường shophouse quận 7", "expected_intent": "market_snapshot"},
    {"query": "Ai là đối thủ cạnh tranh chính của Sunshine City?", "expected_intent": "competitor_ranking"},
    {"query": "Phân tích phân khúc căn hộ vừa túi tiền tại TP.HCM", "expected_intent": "geo_segment_analysis"},
    {"query": "Tổng quan thị trường BĐS nghỉ dưỡng miền Trung 2026", "expected_intent": "market_snapshot"},
    {"query": "Timeline thay đổi nguồn cung chung cư Hà Nội Q1 so với Q4", "expected_intent": "timeline_change"},
    {"query": "Gợi ý 5 chủ đầu tư có quỹ đất lớn tại miền Bắc", "expected_intent": "developer_strength_ranking", "requested_count": 5},
    {"query": "Sự khác biệt giữa dự án biệt thự và căn hộ du lịch ở Đà Nẵng", "expected_intent": "geo_segment_analysis"},
    {"query": "Bức tranh giá chung cư TP.HCM nửa đầu 2026", "expected_intent": "market_snapshot"},
    {"query": "Chiến lược cạnh tranh của Vingroup với Hưng Thịnh", "expected_intent": "competitor_ranking"},
    {"query": "Dự báo thị trường BĐS công nghiệp Bình Dương", "expected_intent": "forecast_outlook"},
    {"query": "Tại sao nhu cầu văn phòng cho thuê Hà Nội giảm?", "expected_intent": "why_analysis"},
    {"query": "Phân tích phân khúc nhà giá rẻ Hà Nội hiện nay", "expected_intent": "geo_segment_analysis"},
    {"query": "Cần thông tin nhanh về tiến độ bàn giao Sunshine City", "expected_intent": "project_profile"},
    {"query": "Ai đang dẫn đầu mảng chung cư hạng sang tại TP.HCM?", "expected_intent": "developer_strength_ranking"},
    {"query": "So sánh Sunshine Group và Novaland về quỹ đất và tiến độ hiện nay", "expected_intent": "competitor_ranking"},
    {"query": "Cho tôi danh sách 5 chủ đầu tư BĐS có quỹ đất lớn nhất miền Bắc", "expected_intent": "developer_strength_ranking", "requested_count": 5},
    {"query": "Gợi ý những chủ đầu tư dẫn đầu mảng biệt thự ven biển", "expected_intent": "developer_strength_ranking"},
    {"query": "Đối thủ cạnh tranh của Sunshine City trong phân khúc cao cấp", "expected_intent": "competitor_ranking"},
    {"query": "So sánh quỹ đất và quy mô giữa 2 chủ đầu tư lớn", "expected_intent": "competitor_ranking"},
]

def build_accepted_summary(selected_sources: list[dict]) -> tuple[int, list[str], list[dict]]:
    accepted_count = len(selected_sources)
    accepted_domains = sorted({item.get("source_domain") for item in selected_sources if item.get("source_domain")})
    accepted_source_tiers = [
        {
            "domain": item.get("source_domain"),
            "tier": gptr_bridge.source_tier(item.get("source_domain") or ""),
            "trust": round(gptr_bridge.domain_trust_score(item.get("source_domain") or ""), 2),
        }
        for item in selected_sources
    ]
    return accepted_count, accepted_domains, accepted_source_tiers


def evaluate_case(case: dict) -> dict:
    query = case["query"]
    requested_count = case.get("requested_count", 3)
    raw_predicted_intent = gptr_bridge.classify_research_intent(query)
    predicted_intent = gptr_bridge.canonical_intent_name(raw_predicted_intent)
    canonical_intent = gptr_bridge.canonical_intent_name(case["expected_intent"])
    requirements = gptr_bridge.extract_research_requirements(query, intent=predicted_intent)
    answer_items = [
        make_item(
            domain="cafef.vn",
            title=f"Tin tức liên quan đến {predicted_intent}",
            snippet=f"Nguồn mẫu hỗ trợ intent {predicted_intent} cho câu hỏi '{query}'.",
        ),
        make_item(
            domain="vnexpress.net",
            title=f"Phân tích thị trường {predicted_intent}",
            snippet=f"Đoạn tin mẫu về {predicted_intent} với yếu tố cung/cầu và tiến độ.",
        ),
        make_item(
            domain="ndh.vn",
            title=f"Bình luận BĐS {predicted_intent}",
            snippet=f"Nguồn tham khảo bổ trợ cho câu hỏi '{query}', nhấn mạnh quỹ đất và tiến độ.",
        ),
    ]
    composed = gptr_bridge.compose_intent_aware_answer(
        query=query,
        items=answer_items,
        intent=predicted_intent,
        requested_count=requested_count,
        requirements=requirements,
    )

    result = {
        "query": query,
        "expected_intent": canonical_intent,
        "predicted_intent": predicted_intent,
        "canonical_intent": canonical_intent,
    }
    if composed is None:
        result.update(
            {
                "final_answer_contract_valid": False,
                "contract_pass": False,
                "quality_pass": False,
                "qa_missing": ["compose_path_missing"],
                "filler_detected": False,
                "evidence_strength": "low",
                "accepted_count": 0,
                "accepted_domains": [],
                "accepted_source_tiers": [],
                "verdict": "Không thể tạo câu trả lời do thiếu nguồn hoặc intent không hỗ trợ",
            }
        )
        return result

    answer, selected_sources, meta = composed
    accepted_count, accepted_domains, accepted_source_tiers = build_accepted_summary(selected_sources)
    result["final_answer_contract_valid"] = bool(meta.get("final_answer_contract_valid", False))
    result["contract_pass"] = result["final_answer_contract_valid"]
    result["qa_missing"] = meta.get("qa_missing", [])
    filler_detected = gptr_bridge.detect_answer_filler(answer)
    quality_reasons = []
    if filler_detected:
        quality_reasons.append("filler_detected")
    if predicted_intent == "developer_strength_ranking" and not gptr_bridge.check_ranking_quality(answer, requested_count):
        quality_reasons.append("weak_ranked_items")
    if predicted_intent == "competitor_ranking" and not gptr_bridge.check_competitor_quality(answer):
        quality_reasons.append("missing_competitor_comparison")
    if predicted_intent == "market_snapshot" and not gptr_bridge.check_market_snapshot_quality(answer):
        quality_reasons.append("missing_market_dimensions")
    if predicted_intent in {"market_snapshot", "trend_summary", "forecast_outlook", "geo_segment_analysis"} and not gptr_bridge.check_market_dimension_mapping(answer, predicted_intent):
        quality_reasons.append("market_dimension_missing")
    quality_pass = not quality_reasons
    result["quality_pass"] = quality_pass
    result["filler_detected"] = filler_detected
    result["evidence_strength"] = gptr_bridge.estimate_evidence_strength(selected_sources)
    result["accepted_count"] = accepted_count
    result["accepted_domains"] = accepted_domains
    result["accepted_source_tiers"] = accepted_source_tiers
    if result["contract_pass"] and quality_pass:
        result["verdict"] = "Pass: trả lời hợp lệ và chất lượng"
    elif not result["contract_pass"] and quality_pass:
        result["verdict"] = "Contract fail: thiếu trường hợp lệ"
    elif result["contract_pass"] and not quality_pass:
        result["verdict"] = f"Quality fail: {', '.join(quality_reasons)}"
    else:
        result["verdict"] = f"Fail: contract+quality ({', '.join(quality_reasons)})"
    return result


def summarize_results(results: list[dict]) -> dict:
    summary = {
        "harness_pass": True,
        "live_pass": all(item["contract_pass"] and item["quality_pass"] for item in results),
        "summary_by_intent": {},
        "failure_patterns": {},
    }
    for item in results:
        intent = item["canonical_intent"]
        group = summary["summary_by_intent"].setdefault(
            intent,
            {"total": 0, "contract_pass": 0, "quality_pass": 0, "fail_contract": 0, "fail_quality": 0},
        )
        group["total"] += 1
        if item["contract_pass"]:
            group["contract_pass"] += 1
        else:
            group["fail_contract"] += 1
        if item["quality_pass"]:
            group["quality_pass"] += 1
        else:
            group["fail_quality"] += 1
        for reason in item.get("verdict", "").split(": ")[-1].split(", "):
            if reason and reason not in {"Pass", "trả lời hợp lệ và chất lượng"}:
                summary["failure_patterns"][reason] = summary["failure_patterns"].get(reason, 0) + 1
    return summary


def format_top_weak_intents(summary_by_intent: dict) -> list[tuple[str, int, int]]:
    intents = []
    for intent, stats in summary_by_intent.items():
        fail_count = stats["fail_contract"] + stats["fail_quality"]
        intents.append((intent, fail_count, stats["total"]))
    intents.sort(key=lambda item: (-item[1], item[2]))
    return intents[:3]


def main() -> None:
    results = [evaluate_case(case) for case in live_eval_cases]
    summary = summarize_results(results)
    top_weak = format_top_weak_intents(summary["summary_by_intent"])
    top_failures = sorted(summary["failure_patterns"].items(), key=lambda x: -x[1])

    output = {
        "results": results,
        "summary": summary,
        "top_weak_intents": top_weak,
        "top_failure_patterns": top_failures,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    print("\n=== Live eval summary ===")
    print(f"Harness pass: {summary['harness_pass']}")
    print(f"Live pass: {summary['live_pass']}")
    print("Top weak intents:")
    for intent, fails, total in top_weak:
        print(f"- {intent}: {fails} fails / {total} cases")
    print("Repeated failure patterns:")
    for reason, count in top_failures[:5]:
        print(f"- {reason}: {count}")
    failing_examples = [item for item in results if not (item["contract_pass"] and item["quality_pass"])]
    if failing_examples:
        print("\nRepresentative failing cases:")
        for item in failing_examples[:5]:
            print(f"- {item['query']} | intent={item['canonical_intent']} | verdict={item['verdict']} | qa_missing={item['qa_missing']}")


if __name__ == "__main__":
    main()
