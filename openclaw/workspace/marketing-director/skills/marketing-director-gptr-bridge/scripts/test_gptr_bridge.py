#!/usr/bin/env python3

import importlib.util
import re
import unittest
from pathlib import Path
from unittest import mock


def load_bridge_module():
    module_path = Path(__file__).resolve().parent / "gptr_bridge.py"
    spec = importlib.util.spec_from_file_location("gptr_bridge", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


gptr_bridge = load_bridge_module()


def make_item(
    *,
    title: str = "Bài viết mẫu",
    url: str = "https://example.com/a",
    domain: str = "example.com",
    snippet: str = "Nội dung bài viết",
    verification_status: str = "verified",
    metric_type=None,
    metric_value=None,
    metric_verified: bool = False,
):
    return {
        "query": "query",
        "source_url": url,
        "source_domain": domain,
        "source_title": title,
        "published_at": "2026-01-01",
        "snippet": snippet,
        "claim_type": "article",
        "verification_status": verification_status,
        "metric_type": metric_type,
        "metric_value": metric_value,
        "metric_verified": metric_verified,
        "verification_note": "Verified URL + title + snippet from source page.",
    }


class GptrBridgeTruthfulnessTests(unittest.TestCase):
    def test_classify_mode_for_view_ranking_query_is_research(self):
        query = "10 bài báo nhiều lượt view nhất về Sunshine Group trong năm 2026"
        self.assertEqual(gptr_bridge.classify_mode(query), "research")

    def test_classify_mode_for_exact_url_query_is_research(self):
        query = "Cho tôi URL chính xác và nguồn thật"
        self.assertEqual(gptr_bridge.classify_mode(query), "research")

    def test_ranking_without_verified_metric_falls_back_without_fake_views(self):
        items = [
            make_item(url="https://example.com/1"),
            make_item(url="https://example.com/2"),
        ]
        result = gptr_bridge.compose_truthful_answer(
            query="10 bài báo nhiều lượt view nhất",
            evidence_items=items,
            requested_count=10,
            strict_mode=True,
            ranking_mode="verified_only",
        )
        self.assertIn("Không có dữ liệu lượt xem công khai/đáng tin cậy để xếp hạng chính xác", result["text"])
        self.assertNotIn("Lượt xem (đã xác minh)", result["text"])

    def test_fail_closed_when_evidence_empty(self):
        result = gptr_bridge.compose_truthful_answer(
            query="thông tin thật",
            evidence_items=[],
            requested_count=10,
            strict_mode=True,
            ranking_mode="none",
        )
        self.assertIn("Không xác minh được dữ liệu từ nguồn công khai đủ tin cậy", result["text"])
        self.assertIn("Số mục xác minh được: 0", result["text"])
        self.assertEqual(result["items"], [])

    def test_ranking_uses_only_verified_view_metrics(self):
        items = [
            make_item(url="https://example.com/a", metric_type="views", metric_value=1200, metric_verified=True),
            make_item(url="https://example.com/b", metric_type="views", metric_value=5000, metric_verified=False),
            make_item(url="https://example.com/c", metric_type="views", metric_value=9000, metric_verified=True),
        ]
        result = gptr_bridge.compose_truthful_answer(
            query="top view",
            evidence_items=items,
            requested_count=10,
            strict_mode=True,
            ranking_mode="verified_only",
        )
        rendered_urls = [item["source_url"] for item in result["items"]]
        self.assertEqual(rendered_urls, ["https://example.com/c", "https://example.com/a"])
        self.assertIn("Lượt xem (đã xác minh): 9000", result["text"])
        self.assertNotIn("https://example.com/b", result["text"])

    def test_classify_research_intent_competitor_ranking(self):
        intent = gptr_bridge.classify_research_intent(
            "So sánh đối thủ Sunshine và Vinhomes tại Hà Nội 2025"
        )
        self.assertEqual(intent, "competitor_ranking")

    def test_classify_research_intent_detects_strongest_developers(self):
        intent = gptr_bridge.classify_research_intent(
            "Hãy tự nghiên cứu, tổng hợp và kể tên 5 chủ đầu tư BĐS mạnh nhất ở Việt Nam - tính tới hết năm 2025"
        )
        self.assertEqual(intent, "developer_strength_ranking")

    def test_get_intent_definition_falls_back_to_generic(self):
        intent_def = gptr_bridge.get_intent_definition("unknown_intent")
        self.assertEqual(intent_def["group"], "generic")
        self.assertIn("Fact-based research answer", intent_def["answer_contract"])

    def test_canonical_intent_alias_mapping(self):
        self.assertEqual(gptr_bridge.canonical_intent_name("market_strength_comparison"), "competitor_ranking")
        self.assertEqual(gptr_bridge.canonical_intent_name("market_position_assessment"), "competitor_ranking")

    def test_validate_answer_against_intent_filters_by_intent_validation_scheme(self):
        requirements = {"query_intent": "developer_strength_ranking", "time_range": "2025", "geography": ["Việt Nam"]}
        answer = "Kết luận nhanh: Top 5 chủ đầu tư..."
        missing = gptr_bridge.validate_answer_against_intent(answer, requirements, "developer_strength_ranking", source_count=1, requested_count=5)
        self.assertIsInstance(missing, list)

    def test_check_ranking_quality_rejects_generic_reasons(self):
        answer = (
            "### Top 3 đề xuất\n"
            "1. A — Dựa trên nguồn công khai được ghi nhận.\n"
            "2. B — Dựa trên nguồn công khai.\n"
            "3. C — Dựa trên nguồn công khai.\n"
            "### Mức độ chắc chắn"
        )
        self.assertFalse(gptr_bridge.check_ranking_quality(answer, 3))

    def test_extract_research_requirements_for_developer_strength_ranking(self):
        requirements = gptr_bridge.extract_research_requirements(
            "Hãy tự nghiên cứu, tổng hợp và kể tên 5 chủ đầu tư BĐS mạnh nhất ở Việt Nam - tính tới hết năm 2025"
        )
        self.assertTrue(requirements["requires_ranked_list"])
        self.assertTrue(requirements["requires_methodology"])
        self.assertTrue(requirements["requires_timebound_guard"])
        self.assertTrue(requirements["requires_named_entities_output"])

    def test_build_research_plan_for_developer_strength_ranking(self):
        requirements = {
            "query_intent": "developer_strength_ranking",
            "geography": ["Việt Nam"],
            "time_range": "2025",
            "included_entities": [],
            "requested_lens": [],
            "time_months": [],
            "time_year": 2025,
            "complexity_score": 3,
        }
        plan = gptr_bridge.build_research_plan(requirements)
        self.assertTrue(any("Methodology" in line or "tiêu chí 'mạnh nhất'" in line for line in plan))
        self.assertTrue(any("ứng viên mạnh nhất" in line or "top" in line for line in plan))

    def test_build_research_task_for_developer_strength_ranking(self):
        task_text = gptr_bridge.build_research_task(
            "Hãy tự nghiên cứu, tổng hợp và kể tên 5 chủ đầu tư BĐS mạnh nhất ở Việt Nam - tính tới hết năm 2025"
        )
        self.assertIn("xếp hạng quốc gia", task_text)
        self.assertIn("5 chủ đầu tư cụ thể", task_text)
        self.assertIn("methodology", task_text.lower())

    def test_build_research_task_for_developer_strength_ranking_respects_requested_count(self):
        task_text = gptr_bridge.build_research_task(
            "Hãy tự nghiên cứu, tổng hợp và kể tên 7 chủ đầu tư BĐS mạnh nhất ở Việt Nam - tính tới hết năm 2025",
            requested_count=7,
        )
        self.assertIn("top 7 chủ đầu tư BĐS Việt Nam", task_text)
        self.assertIn("trả 7 chủ đầu tư cụ thể", task_text)

    def test_compose_intent_aware_answer_for_developer_strength_ranking(self):
        query = "Kể tên 5 chủ đầu tư mạnh nhất Việt Nam 2025"
        press_item = make_item(domain="cafef.vn", title="Xếp hạng chủ đầu tư", snippet="Báo chí kinh tế và xếp hạng ngành.")
        blog_item = make_item(domain="batdongsan.com.vn", title="Listing chủ đầu tư", snippet="Thông tin quảng cáo dự án.")
        score_press = gptr_bridge.score_evidence_item(query, press_item)
        score_blog = gptr_bridge.score_evidence_item(query, blog_item)
        self.assertGreater(score_press, score_blog)

    def test_compose_intent_aware_answer_for_developer_strength_ranking(self):
        items = [
            make_item(domain="cafef.vn", title="Xếp hạng chủ đầu tư Việt Nam", snippet="Vingroup, Vinhomes...")
        ]
        answer, selected, meta = gptr_bridge.compose_intent_aware_answer(
            query="Hãy tự nghiên cứu, tổng hợp và kể tên 5 chủ đầu tư BĐS mạnh nhất ở Việt Nam - tính tới hết năm 2025",
            items=items,
            intent="developer_strength_ranking",
            requested_count=5,
        )
        self.assertIn("### Methodology", answer)
        self.assertIn("### Top 5 đề xuất", answer)
        self.assertNotIn("khu vực", answer)

    def test_compose_intent_aware_answer_for_developer_strength_ranking_requests_dynamic_count(self):
        items = [
            make_item(domain="cafef.vn", title="Xếp hạng chủ đầu tư Việt Nam", snippet="Vingroup, Vinhomes...")
        ]
        answer, selected, meta = gptr_bridge.compose_intent_aware_answer(
            query="Hãy tự nghiên cứu, tổng hợp và kể tên 7 chủ đầu tư BĐS mạnh nhất ở Việt Nam - tính tới hết năm 2025",
            items=items,
            intent="developer_strength_ranking",
            requested_count=7,
        )
        self.assertIn("### Top 7 đề xuất", answer)
        self.assertIn("7 chủ đầu tư mạnh nhất", answer)
        section = answer.split("### Top 7 đề xuất", 1)[1]
        section = section.split("### Mức độ chắc chắn", 1)[0]
        rank_lines = [
            line
            for line in section.splitlines()
            if line.strip().startswith(tuple(str(i) + "." for i in range(1, 8)))
        ]
        self.assertEqual(len(rank_lines), 7)

    def test_ranking_top_5_returns_exactly_5_items(self):
        items = [make_item(domain="cafef.vn", title="Xếp hạng chủ đầu tư Việt Nam", snippet="Vingroup, Vinhomes...")]
        answer, selected, meta = gptr_bridge.compose_intent_aware_answer(
            query="Hãy tự nghiên cứu và kể tên 5 chủ đầu tư BĐS mạnh nhất ở Việt Nam",
            items=items,
            intent="developer_strength_ranking",
            requested_count=5,
        )
        self.assertIn("### Top 5 đề xuất", answer)
        section = answer.split("### Top 5 đề xuất", 1)[1]
        section = section.split("### Mức độ chắc chắn", 1)[0]
        rank_lines = [
            line
            for line in section.splitlines()
            if line.strip().startswith(tuple(str(i) + "." for i in range(1, 6)))
        ]
        self.assertEqual(len(rank_lines), 5)

    def test_market_query_monthly_synthesis_returns_structured_dimensions(self):
        items = [
            make_item(domain="cafef.vn", title="Thị trường BĐS TP.HCM tháng 1-2-3/2026", snippet="Nguồn cung, giá, thanh khoản và phân khúc cao cấp đang được báo chí bàn luận.")
        ]
        requirements = {
            "query_intent": "market_strength_comparison",
            "geography": ["TP.HCM"],
            "time_range": "1-2-3/2026",
            "time_months": [1, 2, 3],
            "time_year": 2026,
            "included_entities": [],
            "requested_lens": [],
            "required_subanswers": [],
            "complexity_score": 3,
        }
        answer, selected, meta = gptr_bridge.compose_intent_aware_answer(
            query="Thị trường BĐS TP.HCM tháng 1-2-3/2026",
            items=items,
            intent="market_strength_comparison",
            requested_count=3,
            requirements=requirements,
        )
        self.assertIn("### Key findings", answer)
        self.assertIn("Nguồn cung", answer)
        self.assertIn("Giá", answer)
        self.assertIn("Thanh khoản", answer)
        self.assertIn("Phân khúc", answer)
        self.assertIn("Khu vực", answer)
        self.assertIn("xu hướng", answer.lower())

    def test_collect_normalized_evidence_allows_medium_trust_business_press_for_developer_ranking(self):
        item = make_item(domain="cafebiz.vn", title="Báo cáo BĐS Việt Nam", snippet="Tin tức chính thống về quỹ đất và dự án.")
        with mock.patch.object(gptr_bridge, "build_evidence_item", side_effect=[item]):
            collected = gptr_bridge.collect_normalized_evidence(
                query="Kể tên 5 chủ đầu tư mạnh nhất Việt Nam 2025",
                urls=["https://cafebiz.vn/article"],
                timeout_sec=5,
                intent="developer_strength_ranking",
            )
        self.assertEqual(len(collected["accepted"]), 1)

    def test_compose_truthful_answer_developer_strength_ranking_outputs_top_5_candidates(self):
        items = [
            make_item(url="https://cafef.vn/a", domain="cafef.vn", title="Vingroup dẫn đầu xếp hạng chủ đầu tư", snippet="Độ phủ dự án và quỹ đất lớn."),
            make_item(url="https://vtv.vn/a", domain="vtv.vn", title="Top chủ đầu tư BĐS 2025", snippet="Năng lực triển khai và tiến độ bàn giao."),
            make_item(url="https://savills.com.vn/a", domain="savills.com.vn", title="Báo cáo thị trường chủ đầu tư", snippet="Doanh thu và uy tín thương hiệu."),
            make_item(url="https://fiingroup.vn/a", domain="fiingroup.vn", title="Những chủ đầu tư lớn nhất", snippet="Đánh giá quỹ đất và độ phủ dự án."),
            make_item(url="https://vietcap.com.vn/a", domain="vietcap.com.vn", title="Danh sách chủ đầu tư mạnh", snippet="Số lượng dự án và tiến độ giao nhà."),
        ]
        result = gptr_bridge.compose_truthful_answer(
            query="Hãy tự nghiên cứu, tổng hợp và kể tên 5 chủ đầu tư BĐS mạnh nhất ở Việt Nam - tính tới hết năm 2025",
            evidence_items=items,
            requested_count=5,
            strict_mode=False,
            ranking_mode="none",
        )
        self.assertIn("### Methodology", result["text"])
        self.assertIn("Bộ tiêu chí xếp hạng", result["text"])
        self.assertIn("Top 5 đề xuất", result["text"])
        self.assertEqual(len(result["items"]), 5)

    def test_has_geo_match_with_vietnam_query(self):
        item = make_item(title="Báo cáo thị trường bất động sản Việt Nam 2025", url="https://example.com/vn")
        self.assertTrue(gptr_bridge.has_geo_match("top chủ đầu tư Việt Nam 2025", item))

    def test_extract_research_requirements_recognizes_vietnam_geography(self):
        requirements = gptr_bridge.extract_research_requirements(
            "Kể tên 5 chủ đầu tư BĐS mạnh nhất Việt Nam năm 2025"
        )
        self.assertIn("Việt Nam", requirements["geography"])

    def test_collect_normalized_evidence_accepts_low_trust_strength_items(self):
        item = make_item(domain="mogi.vn", title="Thị trường BĐS Việt Nam", snippet="Báo cáo về các chủ đầu tư lớn.")
        with mock.patch.object(gptr_bridge, "build_evidence_item", side_effect=[item]):
            collected = gptr_bridge.collect_normalized_evidence(
                query="Kể tên 5 chủ đầu tư mạnh nhất Việt Nam 2025",
                urls=["https://mogi.vn/article"],
                timeout_sec=5,
                intent="market_strength_comparison",
            )
        self.assertEqual(len(collected["accepted"]), 1)

    def test_build_evidence_item_falls_back_to_snippet_title(self):
        with mock.patch.object(
            gptr_bridge,
            "fetch_url_metadata",
            return_value={
                "final_url": "https://example.com/a",
                "title": "",
                "published_at": "2026-01-01",
                "snippet": "Tin tức về thị trường bất động sản.",
                "source_name": "Example",
            },
        ):
            item = gptr_bridge.build_evidence_item(query="query", url="https://example.com/a", timeout_sec=5)
        self.assertEqual(item["source_title"], "Tin tức về thị trường bất động sản.")
        self.assertIn("snippet but title was missing", item["verification_note"])

    def test_extract_research_requirements_detects_recent_timeframe(self):
        requirements = gptr_bridge.extract_research_requirements(
            "Xu hướng chung BĐS Hà Nội hiện nay"
        )
        self.assertEqual(requirements["time_range"], "gần đây")
        self.assertIn("Hà Nội", requirements["geography"])

    def test_build_research_task_prioritizes_official_sources(self):
        task_text = gptr_bridge.build_research_task("Tình hình bất động sản Hà Nội gần đây")
        self.assertIn("Ưu tiên nguồn chính thống", task_text)

    def test_score_evidence_item_prefers_official_legal_sources(self):
        item = make_item(domain="chinhphu.vn", title="Thông báo pháp lý dự án")
        item["snippet"] = "Thông tin pháp lý và tiến độ."
        score = gptr_bridge.score_evidence_item("pháp lý dự án Hà Nội", item)
        self.assertGreater(score, 0.9)

    def test_build_research_plan_generic_emphasizes_source_quality(self):
        requirements = {
            "query_intent": "generic",
            "geography": ["Hà Nội"],
            "time_range": "gần đây",
            "included_entities": [],
            "requested_lens": [],
            "time_months": [],
            "time_year": None,
            "complexity_score": 2,
        }
        plan = gptr_bridge.build_research_plan(requirements)
        self.assertTrue(any("nguồn chính thống" in line for line in plan))

    def test_output_uses_raw_urls_without_markdown_links(self):
        items = [make_item(url="https://example.com/news/abc")]
        result = gptr_bridge.compose_truthful_answer(
            query="Cho tôi URL chính xác",
            evidence_items=items,
            requested_count=10,
            strict_mode=True,
            ranking_mode="none",
        )
        self.assertIn("URL: https://example.com/news/abc", result["text"])
        self.assertIsNone(re.search(r"\[[^\]]+\]\(https?://", result["text"]))

    def test_strict_mode_removes_banned_wording(self):
        dirty = "Kết quả này là ước tính và dựa trên xu hướng, có thể là chưa đủ."
        cleaned = gptr_bridge.sanitize_strict_text(dirty)
        self.assertNotIn("ước tính", cleaned.lower())
        self.assertNotIn("dựa trên xu hướng", cleaned.lower())
        self.assertNotIn("có thể là", cleaned.lower())

    def test_collect_normalized_evidence_drops_missing_source_title(self):
        mock_items = [
            {**make_item(url="https://example.com/ok"), "source_title": "Đủ title"},
            {**make_item(url="https://example.com/no-title"), "source_title": ""},
        ]
        with mock.patch.object(gptr_bridge, "build_evidence_item", side_effect=mock_items):
            collected = gptr_bridge.collect_normalized_evidence(
                query="query",
                urls=["https://example.com/ok", "https://example.com/no-title"],
                timeout_sec=5,
            )
        self.assertEqual(len(collected["accepted"]), 1)
        self.assertEqual(len(collected["dropped"]), 1)
        self.assertEqual(collected["accepted"][0]["source_url"], "https://example.com/ok")

    def test_requested_ten_but_only_three_verified_returns_three(self):
        items = [
            make_item(url="https://example.com/1"),
            make_item(url="https://example.com/2"),
            make_item(url="https://example.com/3"),
        ]
        result = gptr_bridge.compose_truthful_answer(
            query="10 nguồn về Sunshine Group",
            evidence_items=items,
            requested_count=10,
            strict_mode=True,
            ranking_mode="none",
        )
        self.assertIn("Số mục xác minh được: 3/10", result["text"])
        self.assertEqual(len(result["items"]), 3)

    def test_should_not_reuse_unrelated_cache(self):
        current_query = "10 bài báo về Sunshine Group năm 2026"
        cached_query = "Phân tích đối thủ ngành ô tô điện tại Mỹ"
        self.assertFalse(gptr_bridge.should_reuse_cache(current_query, cached_query))


if __name__ == "__main__":
    unittest.main()
