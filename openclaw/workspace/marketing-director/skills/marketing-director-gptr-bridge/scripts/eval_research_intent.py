#!/usr/bin/env python3
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import gptr_bridge


def make_item(domain: str, title: str, snippet: str, published_at: str = "2025-12-01") -> dict:
    return {
        "source_url": f"https://{domain}/article",
        "source_domain": domain,
        "source_title": title,
        "published_at": published_at,
        "snippet": snippet,
        "claim_type": "article",
        "verification_status": "verified",
    }


eval_cases = [
    {"query": "Kể tên 5 chủ đầu tư BĐS mạnh nhất Việt Nam 2025", "expected_intent": "developer_strength_ranking", "requested_count": 5},
    {"query": "Ai là 7 chủ đầu tư BĐS top đầu miền Bắc hiện nay?", "expected_intent": "developer_strength_ranking", "requested_count": 7},
    {"query": "So sánh đối thủ Sunshine và Vinhomes tại Hà Nội 2025", "expected_intent": "competitor_ranking"},
    {"query": "So sánh quỹ đất và tiến độ của các chủ đầu tư lớn", "expected_intent": "competitor_ranking"},
    {"query": "Tình hình thị trường BĐS Hà Nội gần đây", "expected_intent": "market_snapshot"},
    {"query": "Bức tranh thị trường căn hộ studio TP.HCM 2026", "expected_intent": "market_snapshot"},
    {"query": "Xu hướng giá chung cư TP.HCM trong 6 tháng qua", "expected_intent": "trend_summary"},
    {"query": "Xu hướng thanh khoản shophouse quận 1", "expected_intent": "trend_summary"},
    {"query": "Dự báo triển vọng BĐS nghỉ dưỡng Phú Quốc 2026", "expected_intent": "forecast_outlook"},
    {"query": "BĐS nghỉ dưỡng miền Trung năm 2026 sẽ tăng hay giảm?", "expected_intent": "forecast_outlook"},
    {"query": "Tại sao giá đất ven biển tăng nhanh?", "expected_intent": "why_analysis"},
    {"query": "Nguyên nhân thanh khoản chung cư TP.HCM giảm", "expected_intent": "why_analysis"},
    {"query": "Hồ sơ dự án The Metropole Hanoi", "expected_intent": "project_profile"},
    {"query": "Hồ sơ dự án Sunshine City có tiến độ ra sao?", "expected_intent": "project_profile"},
    {"query": "So sánh tiến độ bán hàng theo tháng Q1/2026", "expected_intent": "timeline_change"},
    {"query": "Bức tranh thị trường cao cấp Hà Nội Q2/2026", "expected_intent": "timeline_change"},
    {"query": "Phân tích phân khúc cao cấp và trung cấp tại quận 1", "expected_intent": "geo_segment_analysis"},
    {"query": "Phân khúc nhà giá rẻ Bình Dương hiện nay", "expected_intent": "geo_segment_analysis"},
    {"query": "Cần thông tin nhanh về mặt bằng giá căn hộ studio tại TP.HCM", "expected_intent": "market_snapshot"},
    {"query": "Tổng hợp nhanh đối thủ Ricons, Hưng Thịnh, Vingroup", "expected_intent": "competitor_ranking"},
    {"query": "Báo cáo phân khúc nhà liền thổ khu Tây Hồ", "expected_intent": "market_snapshot"},
    {"query": "Cần đề xuất nhanh thị trường BĐS Hà Nội", "expected_intent": "generic"},
    {"query": "Tổng quan các chủ đầu tư BĐS có quỹ đất lớn", "expected_intent": "competitor_ranking"},
]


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
            snippet=f"Nội dung mẫu hỗ trợ intent {predicted_intent} cho câu hỏi '{query}'.",
        )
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
        "expected_intent": case["expected_intent"],
        "predicted_intent": predicted_intent,
        "predicted_match": predicted_intent == case["expected_intent"],
        "composed": composed is not None,
    }
    if composed is None:
        result.update(
            {
                "pass": False,
                "reason": "compose_intent_aware_answer returned None for predicted intent",
                "missing_contract_fields": ["compose_path_missing"],
            }
        )
        return result

    answer, selected_sources, meta = composed
    result["answer_snippet"] = answer[:240].replace("\n", " ")
    result["final_answer_contract_valid"] = bool(meta.get("final_answer_contract_valid", False))
    result["contract_pass"] = result["final_answer_contract_valid"]
    result["missing_contract_fields"] = meta.get("qa_missing", [])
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
    result["quality_reasons"] = quality_reasons
    result["filler_detected"] = filler_detected
    result["evidence_strength"] = gptr_bridge.estimate_evidence_strength(selected_sources)
    if result["contract_pass"] and quality_pass:
        result.update({"pass": True, "reason": "contract+quality pass"})
    elif not result["contract_pass"]:
        result.update({"pass": False, "reason": "contract_fail"})
    else:
        result.update({"pass": False, "reason": "; ".join(quality_reasons)})
    result["predicted_intent"] = predicted_intent
    result["canonical_intent"] = canonical_intent
    result["predicted_match"] = predicted_intent == canonical_intent
    return result


def main() -> None:
    results = [evaluate_case(case) for case in eval_cases]
    intent_summary: dict[str, dict[str, int]] = {}
    for item in results:
        intent = item["canonical_intent"]
        intent_summary.setdefault(
            intent,
            {
                "total": 0,
                "contract_pass": 0,
                "quality_pass": 0,
                "fail_contract": 0,
                "fail_quality": 0,
            },
        )
        intent_summary[intent]["total"] += 1
        if item["contract_pass"]:
            intent_summary[intent]["contract_pass"] += 1
        else:
            intent_summary[intent]["fail_contract"] += 1
        if item["quality_pass"]:
            intent_summary[intent]["quality_pass"] += 1
        else:
            intent_summary[intent]["fail_quality"] += 1

    print(json.dumps({"results": results, "summary": intent_summary}, ensure_ascii=False, indent=2))

    sorted_failures = sorted(
        intent_summary.items(),
        key=lambda kv: (kv[1]["fail_contract"] + kv[1]["fail_quality"], kv[1]["total"]),
        reverse=True,
    )
    print("\nTop weak intents:")
    for intent, stats in sorted_failures[:3]:
        total_fails = stats["fail_contract"] + stats["fail_quality"]
        print(f"- {intent}: {total_fails} total fails / {stats['total']} total")


if __name__ == "__main__":
    main()
