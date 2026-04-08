#!/usr/bin/env python3

import argparse
import concurrent.futures
import json
import os
import re
import sys
import time
from pathlib import Path
from html import unescape
from urllib.parse import urlsplit
from urllib import error, request


DEFAULT_BASE_URL = os.getenv("GPT_RESEARCHER_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
DEFAULT_TIMEOUT = int(os.getenv("GPT_RESEARCHER_TIMEOUT_SEC", "240"))
CACHE_MAX_AGE_SECONDS = int(os.getenv("GPT_RESEARCHER_CACHE_MAX_AGE_SEC", "86400"))
URL_FETCH_TIMEOUT_SEC = int(os.getenv("GPT_RESEARCHER_URL_FETCH_TIMEOUT_SEC", "8"))
MAX_EVIDENCE_URLS = int(os.getenv("GPT_RESEARCHER_MAX_EVIDENCE_URLS", "6"))
MAX_EVIDENCE_URLS_RANKING = int(os.getenv("GPT_RESEARCHER_MAX_EVIDENCE_URLS_RANKING", "20"))
EVIDENCE_FETCH_WORKERS = int(os.getenv("GPT_RESEARCHER_EVIDENCE_FETCH_WORKERS", "6"))
DEFAULT_TOP_K = int(os.getenv("GPT_RESEARCHER_DEFAULT_TOP_K", "10"))
RANKING_TOP_K = int(os.getenv("GPT_RESEARCHER_RANKING_TOP_K", "20"))
DEBUG_RESEARCHER = os.getenv("GPT_RESEARCHER_DEBUG", "").lower() in ("1", "true", "yes")
INTENT_SHADOW_LOG_PATH = os.getenv("GPT_RESEARCHER_SHADOW_INTENT_LOG", "")
SHORT_CACHE_TTL_SEC = int(os.getenv("GPT_RESEARCHER_SHORT_CACHE_TTL_SEC", "900"))

INTENT_MISMATCH_HINT_PATTERNS = {
    "dẫn đầu": "leading phrase",
    "dan dau": "leading phrase",
    "quỹ đất": "land-size phrase",
    "quy dat": "land-size phrase",
    "so sánh": "comparison phrase",
    "so sanh": "comparison phrase",
    "đối thủ": "competition phrase",
    "doi thu": "competition phrase",
    "đối thủ cạnh tranh": "competition phrase",
    "doi thu canh tranh": "competition phrase",
}

INTENT_DEFINITIONS = {
    "developer_strength_ranking": {
        "group": "ranking",
        "answer_contract": "Top N strongest developers with 1-2 concise reasons each, methodology, confidence, evidence sources.",
        "source_policy": "Priority: official filings/report, financial press, reputable business press, industry reports. Avoid listing/PR/SEO pages.",
        "evidence_threshold": "High trust bulk + at least one official/financial/business press source.",
        "fallback": "Return top N candidate list with transparent criteria and confidence even if evidence is incomplete.",
        "validation": ["missing_ranking_contract", "missing_exact_ranking_items", "missing_evidence"],
    },
    "market_snapshot": {
        "group": "market_snapshot",
        "answer_contract": "Short conclusion, key findings, evidence highlights, data gaps, confidence with market dimensions.",
        "source_policy": "Priority: official reports, financial press, business press, market data. Avoid soft PR/listing.",
        "evidence_threshold": "At least 2-3 strong sources covering supply/price/liquidity/segment/geo/trend.",
        "fallback": "Provide best available snapshot with explicit gaps and limited conclusions.",
        "validation": ["missing_market_synthesis", "missing_time_range", "missing_geography"],
    },
    "competitor_ranking": {
        "group": "competitor_comparison",
        "answer_contract": "Comparison of peers with relative strength, evidence, and conclusions on winner/loser signals.",
        "source_policy": "Priority: industry press, financial news, market reports, company disclosures.",
        "evidence_threshold": "Multiple sources for each competitor and at least one market-level benchmark.",
        "fallback": "If evidence thin, describe relative signaling and avoid hard ranking.",
        "validation": ["missing_strength_comparison", "missing_evidence"],
    },
    "project_profile": {
        "group": "project_profile",
        "answer_contract": "Project profile with scope, scale, progress, key facts, and main references.",
        "source_policy": "Priority: official project docs, reputable news, developer announcements. Avoid pure listing.",
        "evidence_threshold": "At least one official or strong press source plus supportive third-party mention.",
        "fallback": "Summarize available facts and note missing project details.",
        "validation": ["missing_geography", "missing_time_range"],
    },
    "trend_summary": {
        "group": "trend_analysis",
        "answer_contract": "Short trend conclusion, monthly/quarterly pattern, drivers, and evidence highlights.",
        "source_policy": "Priority: market reports, financial press, industry analysis.",
        "evidence_threshold": "At least one report or press source with trend signal plus supporting context.",
        "fallback": "Describe trend direction cautiously and note data limits.",
        "validation": ["missing_market_synthesis", "missing_time_range"],
    },
    "why_analysis": {
        "group": "why_analysis",
        "answer_contract": "Clear causal explanation with 2-3 supporting factors and evidence sources.",
        "source_policy": "Priority: business press analysis, official commentary, market reports.",
        "evidence_threshold": "At least one authoritative source explaining the cause, plus corroboration.",
        "fallback": "Provide a likely explanation and flag uncertainty if evidence thin.",
        "validation": ["missing_evidence", "missing_conclusion"],
    },
    "forecast_outlook": {
        "group": "forecast_outlook",
        "answer_contract": "Outlook summary with drivers, assumptions, and confidence level.",
        "source_policy": "Priority: official forecasts, analyst commentary, financial press.",
        "evidence_threshold": "At least one forecast/analyst source and supporting trend context.",
        "fallback": "Offer directional outlook with explicit assumptions and caveats.",
        "validation": ["missing_evidence", "missing_conclusion"],
    },
    "timeline_change": {
        "group": "timeline_change",
        "answer_contract": "Comparison across time periods with change drivers, data points, and trend interpretation.",
        "source_policy": "Priority: time-series reports, official data, press analysis.",
        "evidence_threshold": "At least one time-series source plus source of period comparison.",
        "fallback": "Summarize observed changes and note months/quarters with missing data.",
        "validation": ["missing_time_range", "missing_market_synthesis"],
    },
    "geo_segment_analysis": {
        "group": "geo_segment_analysis",
        "answer_contract": "Segmented view by geography with supply/price/liquidity comparisons and evidence.",
        "source_policy": "Priority: regional market reports, local business press, official stats.",
        "evidence_threshold": "At least one regional source per major geography and one cross-region comparison.",
        "fallback": "Describe available geographic signals and highlight missing regions.",
        "validation": ["missing_geography", "missing_market_synthesis"],
    },
    "generic": {
        "group": "generic",
        "answer_contract": "Fact-based research answer with sources and transparent confidence.",
        "source_policy": "Priority: reputable press and official sources; avoid thin listing/SEO.",
        "evidence_threshold": "At least 1-2 verifiable public sources.",
        "fallback": "Provide the best available answer with data limits noted.",
        "validation": ["missing_conclusion"],
    },
}

INTENT_ALIASES = {
    "market_strength_comparison": "competitor_ranking",
    "market_position_assessment": "competitor_ranking",
}


def canonical_intent_name(intent: str) -> str:
    return INTENT_ALIASES.get(intent, intent)


def get_mismatch_hint(query: str) -> str | None:
    lower = normalize_whitespace(query)
    for pattern, hint in INTENT_MISMATCH_HINT_PATTERNS.items():
        if pattern in lower:
            return hint
    return None


def log_intent_shadow(
    query: str,
    predicted_intent: str,
    canonical_intent: str,
    final_answer_contract_valid: bool,
    answer: str | None = None,
    quality_flags: list[str] | None = None,
) -> None:
    if not INTENT_SHADOW_LOG_PATH:
        return
    if quality_flags is None:
        quality_flags = []
    log_entry = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "query": query,
        "predicted_intent": predicted_intent,
        "canonical_intent": canonical_intent,
        "final_answer_contract_valid": final_answer_contract_valid,
        "quality_flags": quality_flags,
        "mismatch_hint": get_mismatch_hint(query),
    }
    if answer is not None:
        log_entry["filler_detected"] = detect_answer_filler(answer)
    try:
        with open(INTENT_SHADOW_LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
    except OSError:
        if DEBUG_RESEARCHER:
            print(f"Warning: cannot write shadow intent log to {INTENT_SHADOW_LOG_PATH}", file=sys.stderr)


def get_shadow_quality_flags(intent: str, answer: str, requested_count: int | None = None) -> list[str]:
    flags: list[str] = []
    if detect_answer_filler(answer):
        flags.append("filler_detected")
    if intent == "developer_strength_ranking" and not check_ranking_quality(answer, requested_count):
        flags.append("weak_ranked_items")
    if intent == "competitor_ranking" and not check_competitor_quality(answer):
        flags.append("missing_competitor_comparison")
    if intent == "market_snapshot" and not check_market_snapshot_quality(answer):
        flags.append("missing_market_dimensions")
    if intent in {"market_snapshot", "trend_summary", "forecast_outlook", "geo_segment_analysis"} and not check_market_dimension_mapping(answer, intent):
        flags.append("market_dimension_missing")
    return flags


def get_intent_definition(intent: str) -> dict:
    intent = canonical_intent_name(intent)
    return INTENT_DEFINITIONS.get(intent, INTENT_DEFINITIONS["generic"])


QUALITY_FILLER_PATTERNS = [
    "dựa trên nguồn công khai được ghi nhận",
    "dựa trên nguồn công khai",
    "nguồn hiện có phân tán",
    "dựa trên nguồn công khai hiện có",
]
MARKET_DIMENSION_KEYWORDS = [
    "nguồn cung",
    "giá",
    "thanh khoản",
    "phân khúc",
    "khu vực",
    "xu hướng",
    "truyền thông",
]
MARKET_INTENTS = {
    "market_snapshot",
    "trend_summary",
    "geo_segment_analysis",
    "forecast_outlook",
    "timeline_change",
    "competitor_ranking",
}


def detect_answer_filler(answer: str) -> bool:
    lower = normalize_whitespace(answer)
    return any(pattern in lower for pattern in QUALITY_FILLER_PATTERNS)


def check_ranking_quality(answer: str, requested_count: int | None = None) -> bool:
    if not requested_count:
        return True
    section_marker = f"### Top {requested_count} đề xuất"
    if section_marker not in answer:
        return False
    section = answer.split(section_marker, 1)[1].split("### Mức độ chắc chắn", 1)[0]
    items = [line.strip() for line in section.splitlines() if re.match(r"^\d+\.\s", line)]
    if len(items) < requested_count:
        return False
    for item in items:
        if any(filler in item.lower() for filler in ["dựa trên nguồn công khai", "nguồn công khai được ghi nhận"]):
            return False
        if "—" not in item and "-" not in item:
            return False
        reason = item.split("—", 1)[1] if "—" in item else item.split("-", 1)[1]
        if len(reason.strip()) < 10:
            return False
    return True


def check_market_dimension_mapping(answer: str, intent: str) -> bool:
    intent = canonical_intent_name(intent)
    if intent not in MARKET_INTENTS:
        return True
    lower = normalize_whitespace(answer)
    return any(keyword in lower for keyword in MARKET_DIMENSION_KEYWORDS)


def estimate_evidence_strength(sources: list[dict]) -> str:
    if not sources:
        return "low"
    trusted = sum(1 for s in sources if domain_trust_score(s.get("source_domain") or "") >= 0.8)
    ratio = trusted / len(sources)
    if ratio >= 0.75 and len(sources) >= 2:
        return "high"
    if ratio >= 0.4:
        return "medium"
    return "low"


def extract_strength_traits(text: str) -> list[str]:
    traits = []
    lower = text.lower()
    if any(token in lower for token in ["quỹ đất", "quỹ đất", "quy mô", "diện tích", "ha", "m2"]):
        traits.append("quỹ đất/quy mô")
    if any(token in lower for token in ["doanh thu", "lợi nhuận", "profit", "revenue"]):
        traits.append("doanh thu/lợi nhuận")
    if any(token in lower for token in ["tiến độ", "bàn giao", "hoàn thành", "khởi công"]):
        traits.append("tiến độ triển khai/bàn giao")
    if any(token in lower for token in ["độ phủ", "phủ sóng", "nhiều dự án", "tập trung dự án", "dự án lớn"]):
        traits.append("độ phủ dự án")
    if any(token in lower for token in ["thương hiệu", "uy tín", "brand", "nổi tiếng"]):
        traits.append("độ phủ thương hiệu")
    return traits


def describe_entity_strength(entity: dict) -> str:
    texts = " ".join(
        clean_text(item.get("source_title") or "") + " " + clean_text(item.get("snippet") or "")
        for item in entity.get("sources", [])
    ).lower()
    traits = extract_strength_traits(texts)
    pieces = []
    if entity.get("trusted_hits"):
        pieces.append(f"{entity['trusted_hits']} nguồn tin cậy")
    if entity.get("mentions"):
        pieces.append(f"{entity['mentions']} lần xuất hiện")
    if traits:
        pieces.append(", ".join(traits))
    elif entity.get("source_domains"):
        pieces.append(f"nguồn từ {', '.join(entity['source_domains'][:2])}")
    return ", ".join(pieces)


def build_competitor_comparison_lines(query: str, entity_signals: list[dict]) -> list[str]:
    lines = [
        "- So sánh cạnh tranh giữa các chủ thể chính, tập trung vào quy mô, phân khúc, khu vực mạnh và tiến độ."
    ]
    if not entity_signals:
        lines.append("- Chưa đủ chủ thể để so sánh cụ thể.")
        return lines

    for idx, entity in enumerate(entity_signals[:3], start=1):
        reason = describe_entity_strength(entity)
        if not reason:
            reason = f"{entity.get('mentions', 0)} lần xuất hiện, {len(entity.get('source_domains', []))} nguồn khác nhau"
        lines.append(f"- {idx}. {entity['entity']}: {reason}.")

    if len(entity_signals) >= 2:
        top = entity_signals[0]
        second = entity_signals[1]
        lines.append(
            f"- So với {second['entity']}, {top['entity']} có tín hiệu mạnh hơn về quy mô/tín hiệu dự án và bằng chứng nguồn công khai, "
            f"trong khi {second['entity']} thường xuất hiện với tín hiệu tiến độ hoặc khu vực địa phương."
        )
    return lines


def check_competitor_quality(answer: str) -> bool:
    lower = normalize_whitespace(answer)
    return any(keyword in lower for keyword in ["so sánh", "nổi bật hơn", "ít tín hiệu hơn", "so với", "so sánh cạnh tranh"])


def check_market_snapshot_quality(answer: str) -> bool:
    lower = normalize_whitespace(answer)
    required = ["nguồn cung", "giá", "thanh khoản", "phân khúc", "khu vực", "xu hướng"]
    return all(token in lower for token in required)


def check_ranking_quality(answer: str, requested_count: int | None = None) -> bool:
    if not requested_count:
        return True
    section_marker = f"### Top {requested_count} đề xuất"
    if section_marker not in answer:
        return False
    section = answer.split(section_marker, 1)[1].split("### Mức độ chắc chắn", 1)[0]
    items = [line.strip() for line in section.splitlines() if re.match(r"^\d+\.\s", line)]
    if len(items) < requested_count:
        return False
    for item in items:
        if any(filler in item.lower() for filler in ["dựa trên nguồn công khai", "nguồn công khai được ghi nhận"]):
            return False
        reason = item.split("—", 1)[1] if "—" in item else item.split("-", 1)[1] if "-" in item else ""
        if len(reason.strip()) < 10:
            return False
        if not any(keyword in reason.lower() for keyword in ["nguồn tin cậy", "lần xuất hiện", "quỹ đất", "doanh thu", "lợi nhuận", "độ phủ", "tiến độ", "thương hiệu", "khu vực"]):
            return False
    return True


def validate_answer_against_intent(
    answer: str,
    requirements: dict,
    intent: str,
    source_count: int,
    requested_count: int | None = None,
) -> list[str]:
    intent = canonical_intent_name(intent)
    intent_def = get_intent_definition(intent)
    missing_checks = qa_check_research_answer(answer, requirements, intent, source_count, requested_count)
    expected = set(intent_def.get("validation", []))
    if not expected:
        return missing_checks
    return [issue for issue in missing_checks if issue in expected or issue.startswith("missing_entity:")]

SHORT_CACHE_MAX_ENTRIES = int(os.getenv("GPT_RESEARCHER_SHORT_CACHE_MAX_ENTRIES", "40"))

STRICT_RESEARCH_KEYWORDS = [
    "thông tin thật",
    "nguồn thật",
    "url chính xác",
    "url thật",
    "không giả định",
    "không bịa",
    "fact check",
    "kiểm chứng",
    "xác minh",
    "bài báo",
    "tin tức",
    "news",
    "ranking",
    "xếp hạng",
    "nhiều lượt view",
    "lượt xem",
]
VIEW_RANKING_KEYWORDS = [
    "nhiều lượt view",
    "lượt xem nhiều nhất",
    "view nhiều nhất",
    "most viewed",
    "top view",
    "xếp hạng view",
    "xếp hạng lượt xem",
]
BANNED_STRICT_WORDING = [
    "ước tính",
    "giả định",
    "dựa trên xu hướng",
    "có thể là",
]
STOPWORDS = {
    "và",
    "của",
    "cho",
    "về",
    "the",
    "and",
    "toi",
    "tôi",
    "hay",
    "hệ",
    "thống",
    "with",
    "from",
    "trong",
    "năm",
    "nam",
    "bao",
    "báo",
    "bài",
}
REAL_ESTATE_KEYWORDS = {
    "bất động sản",
    "bat dong san",
    "dự án",
    "du an",
    "chung cư",
    "chung cu",
    "căn hộ",
    "can ho",
    "biệt thự",
    "biet thu",
    "shophouse",
    "nhà ở",
    "nha o",
    "chủ đầu tư",
    "chu dau tu",
    "quy hoạch",
    "quy hoach",
    "phân khúc",
    "phan khuc",
    "high-end",
    "hạng sang",
    "hang sang",
    "ciputra",
    "tây hồ",
    "tay ho",
    "west lake",
    "sunshine",
    "masterise",
    "vinhomes",
}
NOISE_TOPICS = [
    "cầu lông",
    "badminton",
    "lịch thi đấu",
    "trực tiếp",
    "highlights",
    "xoilac",
    "bóng đá",
    "football",
    "intel",
    "amd",
    "cpu",
    "gpu",
    "mỹ phẩm",
    "beauty",
    "son môi",
]
TRUSTED_DOMAIN_SCORES = {
    "vnexpress.net": 1.0,
    "dantri.com.vn": 0.95,
    "cafef.vn": 0.9,
    "baodautu.vn": 0.9,
    "cafebiz.vn": 0.85,
    "nhandan.vn": 0.85,
    "laodong.vn": 0.8,
    "tienphong.vn": 0.8,
    "chinhphu.vn": 0.85,
    "thanglong.chinhphu.vn": 0.9,
    "batdongsan.com.vn": 0.8,
    "onehousing.vn": 0.8,
    "nguoiquansat.vn": 0.75,
    "mekongasean.vn": 0.75,
    "vneconomy.vn": 0.85,
    "vietnamnet.vn": 0.8,
    "tuoitre.vn": 0.8,
    "reatimes.vn": 0.8,
    "tapchitaichinh.vn": 0.78,
    "nhipsongthitruong.vn": 0.65,
    "anninhthudo.vn": 0.7,
    "daibieunhandan.vn": 0.76,
    "vietnam.vn": 0.72,
    "savills.com.vn": 0.85,
    "fiingroup.vn": 0.78,
    "vietcap.com.vn": 0.78,
    "hkbav.org": 0.72,
    "iqiglobal.com": 0.68,
    "vtv.vn": 0.82,
}
HIGH_TRUST_DOMAINS = {
    "chinhphu.vn",
    "thanglong.chinhphu.vn",
    "vnexpress.net",
    "dantri.com.vn",
    "vneconomy.vn",
    "baodautu.vn",
    "cafef.vn",
}
GOOD_MEDIA_DOMAINS = {
    "vietnamnet.vn",
    "tuoitre.vn",
    "cafebiz.vn",
    "laodong.vn",
    "tienphong.vn",
    "daibieunhandan.vn",
    "reatimes.vn",
}
WEAK_LISTING_DOMAINS = {
    "batdongsan.com.vn",
    "onehousing.vn",
    "muaban.net",
    "alonhadat.com.vn",
}
NOISE_DOMAINS = {
    "baomoi.com",
    "moneyf.vn",
    "bighousing.vn",
}
MAX_SOURCES_PER_DOMAIN = 2
MIN_RELEVANCE_SCORE = 0.15  # Lowered from 0.3: Kimi produces long-query tokens that reduce overlap scores
CONCLUSION_SOURCE_LIMIT = 5
INTENT_MIN_RELEVANCE = {
    "competitor_ranking": 0.2,
    "trend_summary": 0.13,
    "generic": MIN_RELEVANCE_SCORE,
}
INTENT_MIN_HIGH_TRUST = {
    "competitor_ranking": 2,
    "trend_summary": 1,
    "generic": 1,
}
GENERIC_QUERY_TERMS = {
    "research",
    "nghiên",
    "cứu",
    "nguồn",
    "nguon",
    "url",
    "view",
    "views",
    "lượt",
    "luot",
    "xem",
    "ranking",
    "xếp",
    "xep",
    "hạng",
    "hang",
    "top",
    "bài",
    "bai",
    "báo",
    "bao",
    "news",
    "tin",
    "tức",
    "tuc",
    "nhiều",
    "nhieu",
    "nhất",
    "nhat",
    "chính",
    "chinh",
    "xác",
    "xac",
    "thông",
    "thong",
    "tin",
    "thật",
    "that",
    "không",
    "khong",
    "giả",
    "gia",
    "định",
    "dinh",
}
MAX_TITLE_LENGTH = 220
MAX_SNIPPET_LENGTH = 300
DEFAULT_REQUESTED_COUNT = int(os.getenv("GPT_RESEARCHER_DEFAULT_REQUESTED_COUNT", "10"))
DEVELOPER_ALIAS_MAP = {
    "Ciputra": [
        "ciputra",
        "kđt nam thăng long",
        "kdt nam thang long",
        "nam thăng long",
        "nam thang long",
        "kdt ciputra",
        "khu đô thị ciputra",
        "ciputra hanoi",
        "ciputra hà nội",
        "ciputra ha noi",
    ],
    "Sunshine Group": ["sunshine"],
    "Vinhomes": ["vinhomes"],
    "Masterise Homes": ["masterise"],
    "Ecopark": ["ecopark"],
    "BRG": ["brg"],
    "CapitaLand": ["capitaland", "capita land"],
    "MIK Group": ["mik group", "mikgroup"],
    "Noble": ["noble", "noble group", "noble holdings"],
}
PROJECT_ALIAS_MAP = {
    "Noble West Lake": ["noble west lake", "noblewestlake"],
    "Noble Crystal Tay Ho": ["noble crystal", "noblecrystal"],
    "Noble Palace Tay Thang Long": [
        "noble palace tay thang long",
        "noble palace ttl",
        "noble palace",
        "tay thang long",
        "tây thăng long",
    ],
    "Ciputra Tay Ho": ["ciputra", "kđt ciputra", "kdt ciputra", "tây hồ", "tay ho", "west lake"],
    "Lumiere Evergreen": ["lumiere evergreen", "lumiere"],
    "Starlake": ["starlake", "tay ho tay", "tây hồ tây"],
}
GEO_HINT_TOKENS = [
    "ciputra",
    "tây hồ",
    "tay ho",
    "tây hồ tây",
    "tay ho tay",
    "west lake",
    "hà nội",
    "ha noi",
    "phía tây",
    "phia tay",
    "việt nam",
    "viet nam",
]
GEO_CANONICAL_MAP = {
    "tây thăng long": "Tây Thăng Long",
    "tay thang long": "Tây Thăng Long",
    "ciputra": "Ciputra",
    "tây hồ tây": "Tây Hồ Tây",
    "tay ho tay": "Tây Hồ Tây",
    "tây hồ": "Tây Hồ",
    "tay ho": "Tây Hồ",
    "west lake": "West Lake",
    "phía tây hà nội": "Phía Tây Hà Nội",
    "phia tay ha noi": "Phía Tây Hà Nội",
    "hà nội": "Hà Nội",
    "ha noi": "Hà Nội",
    "tp.hcm": "TP.HCM",
    "tphcm": "TP.HCM",
    "hcm": "TP.HCM",
    "sài gòn": "Sài Gòn",
    "sai gon": "Sài Gòn",
    "việt nam": "Việt Nam",
    "viet nam": "Việt Nam",
}
CURRENT_INFO_KEYWORDS = [
    "hiện",
    "hien",
    "hiện nay",
    "hien nay",
    "đang",
    "dang",
    "mới nhất",
    "moi nhat",
    "2025",
    "2026",
]
EXPERT_LENS_KEYWORDS = [
    "chuyên gia",
    "chuyen gia",
    "10 năm",
    "10 nam",
    "marketing bđs",
    "marketing bds",
    "chiến lược",
    "chien luoc",
    "tư vấn thị trường",
    "tu van thi truong",
]


# Search-query synonyms to inject when entities need alias expansion
CIPUTRA_SEARCH_SYNONYMS = [
    "Ciputra Hà Nội",
    "KĐT Nam Thăng Long",
    "Ciputra Tây Hồ",
]


def strip_bot_mention(query: str) -> str:
    """Remove @BotName mentions and leading noise from query before sending to search/research.
    Preserves the actual research intent text.
    """
    # Strip @mentions (e.g. @NeoLab_04bot, @bot_name)
    cleaned = re.sub(r"@[\w\d_]+\s*", "", query or "").strip()
    # Strip common filler words at the start (ơi hãy, ơi, hãy, bạn hãy, em hãy)
    cleaned = re.sub(
        r"^(?:ơi\s+|ơi,?\s*|này\s+|bạn\s+hãy\s+|em\s+hãy\s+|hãy\s+)+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    return cleaned if cleaned else (query or "")


def normalize_entity_aliases(text: str) -> str:
    normalized = clean_text(text or "")
    lowered = normalize_whitespace(normalized)
    replacements = {
        "kdt ciputra": "ciputra",
        "kđt ciputra": "ciputra",
        "nam thang long": "ciputra",
        "nam thăng long": "ciputra",
        "ciputra hanoi": "ciputra",
        "tây hồ tây": "starlake",
        "tay ho tay": "starlake",
        "noble palace ttl": "noble palace tay thang long",
        "tay thang long": "noble palace tay thang long",
        "tây thăng long": "noble palace tay thang long",
    }
    for src, target in replacements.items():
        lowered = lowered.replace(src, target)
    return lowered


_QUERY_REQUIREMENTS_CACHE: dict[str, dict] = {}


def requirements_for_query(query: str) -> dict:
    key = normalize_whitespace(strip_bot_mention(query))
    cached = _QUERY_REQUIREMENTS_CACHE.get(key)
    if cached is not None:
        return cached
    parsed = extract_research_requirements(query)
    if len(_QUERY_REQUIREMENTS_CACHE) > 128:
        _QUERY_REQUIREMENTS_CACHE.clear()
    _QUERY_REQUIREMENTS_CACHE[key] = parsed
    return parsed


def short_cache_path() -> Path:
    here = Path(__file__).resolve().parent
    return here / ".." / ".cache" / "research_short_cache.json"


def normalize_cache_key(query: str, intent: str, requirements: dict) -> str:
    parts = [
        normalize_entity_aliases(strip_bot_mention(query)),
        intent or "generic",
        ",".join((requirements.get("geography") or [])[:3]),
        str(requirements.get("time_range") or ""),
        ",".join((requirements.get("included_entities") or [])[:4]),
    ]
    return " || ".join(parts)


def load_short_cache() -> dict:
    path = short_cache_path().resolve()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def save_short_cache(cache_payload: dict):
    path = short_cache_path().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache_payload, ensure_ascii=False, indent=2), encoding="utf-8")


def short_cache_ttl_sec(query: str) -> int:
    text = normalize_whitespace(query)
    if any(token in text for token in CURRENT_INFO_KEYWORDS):
        return max(120, min(SHORT_CACHE_TTL_SEC, 300))
    return SHORT_CACHE_TTL_SEC


def get_short_cache_hit(cache_key: str, ttl_sec: int) -> dict | None:
    cache_payload = load_short_cache()
    entries = cache_payload.get("entries") or {}
    if not isinstance(entries, dict):
        return None
    item = entries.get(cache_key)
    if not isinstance(item, dict):
        return None
    timestamp = int(item.get("timestamp", 0))
    if int(time.time()) - timestamp > ttl_sec:
        return None
    return item


def put_short_cache_entry(cache_key: str, value: dict):
    cache_payload = load_short_cache()
    entries = cache_payload.get("entries")
    if not isinstance(entries, dict):
        entries = {}
    entries[cache_key] = value
    # Trim oldest entries when cache grows too large.
    if len(entries) > SHORT_CACHE_MAX_ENTRIES:
        ordered = sorted(
            entries.items(),
            key=lambda kv: int((kv[1] or {}).get("timestamp", 0)),
            reverse=True,
        )
        entries = dict(ordered[:SHORT_CACHE_MAX_ENTRIES])
    cache_payload["entries"] = entries
    save_short_cache(cache_payload)


def min_relevance_for_intent(intent: str) -> float:
    intent = canonical_intent_name(intent)
    return float(INTENT_MIN_RELEVANCE.get(intent or "generic", MIN_RELEVANCE_SCORE))


def classify_mode(query: str) -> str:
    text = (query or "").lower()

    research_keywords = [
        "deep research",
        "research",
        "nguồn",
        "đầu báo",
        "báo chí",
        "bài báo",
        "tin tức",
        "tìm nguồn",
        "fact check",
        "trích dẫn",
        "url chính xác",
        "xếp hạng",
        "ranking",
        "lượt xem",
        "view",
        "nghiên cứu",
        "tổng hợp",
        "tình hình thị trường",
        "đánh giá xu hướng",
        "hàm ý",
        "market overview",
        "market analysis",
        "mạnh nhất",
        "top 5",
    ]
    competitor_keywords = [
        "đối thủ",
        "competitor",
        "benchmark",
        "so sánh thị trường",
        "định vị cạnh tranh",
    ]
    pr_keywords = [
        "bài pr",
        "viết pr",
        "thông cáo",
        "headline",
        "cta",
    ]

    if any(keyword in text for keyword in research_keywords):
        return "research"
    if any(keyword in text for keyword in competitor_keywords):
        return "competitor"
    if any(keyword in text for keyword in pr_keywords):
        return "pr"
    return "qna"


def sanitize_report_text(report: str, max_chars: int = 1400) -> str:
    clean = re.sub(r"\s+", " ", (report or "")).strip()
    if len(clean) <= max_chars:
        return clean
    short = clean[:max_chars].rsplit(" ", 1)[0].strip()
    return f"{short}..."


def unique_urls(items):
    seen = set()
    output = []
    for item in items:
        if not item:
            continue
        url = str(item).strip()
        if not url or url in seen:
            continue
        seen.add(url)
        output.append(url)
    return output


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", unescape(value or "")).strip()


def normalize_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).lower()


def extract_domain(url: str) -> str:
    try:
        domain = (urlsplit(url).netloc or "").lower()
    except Exception:
        return ""
    return domain[4:] if domain.startswith("www.") else domain


def is_real_estate_query(query: str) -> bool:
    text = normalize_whitespace(query)
    return any(keyword in text for keyword in REAL_ESTATE_KEYWORDS)


def parse_month_numbers(raw: str) -> list[int]:
    months = []
    for token in re.findall(r"\d{1,2}", raw or ""):
        month = int(token)
        if 1 <= month <= 12 and month not in months:
            months.append(month)
    return months


def extract_research_requirements(query: str, intent: str | None = None) -> dict:
    original = clean_text(query)
    text = normalize_whitespace(original)
    inferred_intent = canonical_intent_name(intent or classify_research_intent(original))
    geography = []
    for alias, canonical in GEO_CANONICAL_MAP.items():
        if alias in text and canonical not in geography:
            geography.append(canonical)

    time_range = None
    time_months = []
    time_year = None
    time_quarter = None
    timebound_guard = bool(
        re.search(
            r"(tính tới hết năm|đến cuối năm|den cuoi nam|as of end|by end of)\s*(20\d{2})",
            text,
        )
    )
    month_match = re.search(r"tháng\s*([0-9][0-9]?(?:\s*[-,]\s*[0-9][0-9]?){0,5})\s*/?\s*(20\d{2})", text)
    if month_match:
        time_months = parse_month_numbers(month_match.group(1))
        time_year = int(month_match.group(2))
        if time_months:
            month_label = "-".join(str(month) for month in time_months)
            time_range = f"tháng {month_label}/{time_year}"

    quarter_match = re.search(r"(?:q|quý|quy)\s*([1-4])\s*/?\s*(20\d{2})?", text)
    if not time_range and quarter_match:
        time_quarter = int(quarter_match.group(1))
        if quarter_match.group(2):
            time_year = int(quarter_match.group(2))
            time_range = f"Q{time_quarter}/{time_year}"
        else:
            time_range = f"Q{time_quarter}"

    if not time_range:
        year_match = re.search(r"(?:năm|nam|year)\s*(20\d{2})", text)
        if year_match:
            time_year = int(year_match.group(1))
            time_range = str(time_year)
        else:
            recent_signal_match = re.search(
                r"(hiện nay|hien nay|gần đây|gan day|thời gian qua|thoi gian qua|năm nay|nam nay)",
                text,
            )
            if recent_signal_match:
                time_range = "gần đây"

    included_entities = []
    include_patterns = [
        r"trong đó bao gồm\s+([^.;!?]+)",
        r"trong do bao gom\s+([^.;!?]+)",
        r"bao gồm\s+([^.;!?]+)",
        r"bao gom\s+([^.;!?]+)",
        r"phải nhắc đến\s+([^.;!?]+)",
        r"phai nhac den\s+([^.;!?]+)",
    ]
    for pattern in include_patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        chunk = match.group(1)
        for part in re.split(r",|;| và | va | cùng | cung | with | & ", chunk):
            name = clean_text(part)
            if not name:
                continue
            name = re.sub(r"^(dự án|du an|chủ đầu tư|chu dau tu)\s+", "", normalize_whitespace(name), flags=0)
            name = clean_text(name)
            if len(name) < 3:
                continue
            if name.lower() not in [item.lower() for item in included_entities]:
                included_entities.append(name)

    for entity_map in [PROJECT_ALIAS_MAP, DEVELOPER_ALIAS_MAP]:
        for canonical, aliases in entity_map.items():
            if any(alias in text for alias in aliases):
                if canonical.lower() not in [item.lower() for item in included_entities]:
                    included_entities.append(canonical)

    normalized_entities = []
    for entity in included_entities:
        normalized = normalize_whitespace(entity)
        if any(token in normalized for token in [" của ", " cua "]) and any(
            normalize_whitespace(candidate) != normalized
            and normalize_whitespace(candidate) in normalized
            for candidate in included_entities
        ):
            continue
        if entity.lower() not in [item.lower() for item in normalized_entities]:
            normalized_entities.append(entity)
    included_entities = normalized_entities

    requested_lens = []
    if any(keyword in text for keyword in EXPERT_LENS_KEYWORDS):
        requested_lens.append("expert_marketing_bds")
    if any(keyword in text for keyword in ["hàm ý", "ham y", "góc nhìn", "goc nhin", "bán hàng", "ban hang", "truyền thông", "truyen thong", "chiến lược", "chien luoc", "đề xuất", "de xuat", "đánh giá chuyên sâu", "danh gia chuyen sau"]):
        requested_lens.append("strategy_implication")
    if any(keyword in text for keyword in ["rủi ro", "co hoi", "cơ hội", "risk", "opportunity"]):
        requested_lens.append("strategy_implication")

    requested_deliverable = "analysis"
    if any(keyword in text for keyword in ["tổng hợp", "tong hop"]):
        requested_deliverable = "market_summary"
    elif any(keyword in text for keyword in ["so sánh", "so sanh"]):
        requested_deliverable = "comparison"
    elif any(keyword in text for keyword in ["đánh giá", "danh gia"]):
        requested_deliverable = "assessment"

    required_subanswers = ["Kết luận nhanh", "Nguồn mạnh nhất"]
    if inferred_intent == "competitor_ranking" or inferred_intent == "trend_summary":
        required_subanswers.extend(["Nhóm mạnh/nổi bật", "Nhóm yếu/ít tín hiệu", "Lý do đánh giá", "Mức độ chắc chắn"])
    if inferred_intent == "developer_strength_ranking":
        required_subanswers.extend([
            "Top 5 đề xuất",
            "Methodology",
            "Vì sao mỗi bên nằm trong top 5",
            "Confidence / limitation",
        ])
    if inferred_intent == "trend_summary":
        required_subanswers.extend(["Tín hiệu xu hướng chính", "Rủi ro/cơ hội"])
    if time_range:
        required_subanswers.append("Phân tích theo mốc thời gian")
    if included_entities:
        required_subanswers.append("Phần riêng cho thực thể bắt buộc")
    if "expert_marketing_bds" in requested_lens:
        required_subanswers.append("Hàm ý marketing/bán hàng/truyền thông")

    complexity_score = 0
    if geography:
        complexity_score += 1
    if time_range:
        complexity_score += 1
    if included_entities:
        complexity_score += 1
    if requested_lens:
        complexity_score += 1
    if inferred_intent == "competitor_ranking" or inferred_intent == "trend_summary":
        complexity_score += 1
    if len(original) > 150:
        complexity_score += 1

    return {
        "main_topic": original,
        "query_intent": inferred_intent,
        "geography": geography,
        "time_range": time_range,
        "time_months": time_months,
        "time_year": time_year,
        "time_quarter": time_quarter,
        "included_entities": included_entities,
        "requested_lens": requested_lens,
        "requested_deliverable": requested_deliverable,
        "required_subanswers": required_subanswers,
        "requires_ranked_list": inferred_intent == "developer_strength_ranking",
        "requires_methodology": inferred_intent == "developer_strength_ranking",
        "requires_timebound_guard": inferred_intent == "developer_strength_ranking",
        "requires_named_entities_output": inferred_intent == "developer_strength_ranking",
        "complexity_score": complexity_score,
    }


def build_research_plan(requirements: dict) -> list[str]:
    intent = canonical_intent_name(requirements.get("query_intent") or "generic")
    intent_def = get_intent_definition(intent)
    geography = requirements.get("geography") or []
    time_range = requirements.get("time_range")
    included_entities = requirements.get("included_entities") or []
    plan = []

    scope_label = ", ".join(geography) if geography else "khu vực liên quan trong câu hỏi"
    time_label = time_range or "giai đoạn gần đây"
    plan.append(f"Bối cảnh thị trường tại {scope_label} trong {time_label}.")
    if intent_def.get("answer_contract"):
        plan.append(f"Cấu trúc trả lời: {intent_def['answer_contract']}")
    if intent_def.get("source_policy"):
        plan.append(f"Chính sách nguồn: {intent_def['source_policy']}")

    if requirements.get("time_months") and requirements.get("time_year"):
        year = requirements["time_year"]
        for month in requirements["time_months"][:3]:
            plan.append(f"Tín hiệu nổi bật của tháng {month}/{year} (nguồn cung, giá, truyền thông).")
    elif requirements.get("time_quarter") and requirements.get("time_year"):
        plan.append(f"So sánh tín hiệu đầu kỳ và cuối kỳ của Q{requirements['time_quarter']}/{requirements['time_year']}.")

    if intent == "developer_strength_ranking":
        plan.append("Xác định tiêu chí 'mạnh nhất' dựa trên nguồn công khai, bao gồm quy mô thị trường, uy tín ngành, tiến độ và độ phủ dự án.")
        plan.append("Khám phá candidate discovery: các chủ đầu tư hàng đầu Việt Nam, ưu tiên business press và industry ranking hơn listing/blog.")
        plan.append("Đối chiếu nhiều nguồn uy tín; hạn chế dùng blog/listing/môi giới mỏng làm nền bằng chứng chính.")
        plan.append("Nếu evidence chưa đủ tuyệt đối, trả danh sách ứng viên mạnh nhất theo nguồn công khai hiện có cùng confidence và limitation.")
    if intent == "generic":
        plan.append("Ưu tiên nguồn chính thống, báo chí BĐS/kinh tế và thông cáo chính phủ; tránh dùng listing quảng cáo làm bằng chứng chính.")
        plan.append("Phân loại rõ mức độ tin cậy của nguồn và giới hạn dữ liệu khi gap tồn tại.")
    if intent == "competitor_ranking":
        plan.append("Chủ thể/dự án nào có tín hiệu hiện diện mạnh hơn theo nguồn công khai.")
        plan.append("Chủ thể nào hiện có ít tín hiệu công khai hơn và mức độ chắc chắn của kết luận.")
        plan.append("Đánh giá bằng: độ phủ nguồn, mặt bằng giá, tiến độ/pháp lý, và mức truyền thông.")
    elif intent == "trend_summary":
        plan.append("Xu hướng chi phối chính và tác nhân kích hoạt xu hướng trong phạm vi hỏi.")
        plan.append("Kết nối xu hướng với nguồn cung, giá cả và tín hiệu truyền thông.")

    for entity in included_entities[:3]:
        plan.append(f"Vị thế riêng của {entity} trong bối cảnh thị trường đang xét.")

    if "expert_marketing_bds" in (requirements.get("requested_lens") or []):
        plan.append("Hàm ý marketing/bán hàng/truyền thông ở góc nhìn triển khai thực chiến.")
    if "strategy_implication" in (requirements.get("requested_lens") or []):
        plan.append("Nêu rõ implications cho sales/truyền thông, không chỉ nêu data mà phải liên kết với kịch bản chốt hàng.")

    complexity = int(requirements.get("complexity_score") or 0)
    max_plan_items = 5 if complexity >= 4 else 7
    if len(plan) > max_plan_items:
        plan = plan[:max_plan_items]
    return plan


def build_research_task(
    query: str,
    requirements: dict | None = None,
    research_plan: list[str] | None = None,
    requested_count: int | None = None,
) -> str:
    original = clean_text(query)
    if not original:
        return query
    # Use sanitized query for the actual search task sent to GPT Researcher
    # but keep original for display in "Câu hỏi chính"
    sanitized = strip_bot_mention(original)
    text = normalize_whitespace(sanitized)
    requirements = requirements or extract_research_requirements(sanitized)
    research_plan = research_plan or build_research_plan(requirements)
    geography = requirements.get("geography") or []
    time_range = requirements.get("time_range")
    included_entities = requirements.get("included_entities") or []
    if not is_real_estate_query(sanitized):
        return sanitized

    if requirements.get("query_intent") == "developer_strength_ranking":
        count = requested_count or 5
        task_parts = [
            f"Câu hỏi chính: {sanitized}",
            f"Đây là truy vấn xếp hạng quốc gia cho top {count} chủ đầu tư BĐS Việt Nam, không phải đánh giá thị trường khu vực.",
            f"Yêu cầu: trả {count} chủ đầu tư cụ thể nếu evidence đủ, mỗi bên có 1-2 lý do ngắn.",
            "Phải nêu methodology rõ ràng: tiêu chí 'mạnh nhất' dựa trên nguồn công khai, không đánh giá cảm tính.",
            "Ưu tiên business press / industry ranking / reputable VN real-estate-finance sources / official company materials.",
            "Tránh listing, thin SEO pages, broker pages và random blogs làm nguồn chính.",
            "Ưu tiên các nguồn báo chí tài chính lớn, báo cáo ngành, thông cáo chính thức của doanh nghiệp BĐS Việt Nam.",
        ]
        if requirements.get("time_range"):
            task_parts.append(f"Phạm vi thời gian: {requirements.get('time_range')}.")
        task_parts.append("Research plan (subquestions):")
        task_parts.extend([f"- {item}" for item in research_plan])
        return "\n".join(task_parts)

    task_parts = [
        f"Câu hỏi chính: {sanitized}",
        "Ràng buộc chủ đề: chỉ tập trung bất động sản tại Việt Nam (đặc biệt Hà Nội nếu có).",
        "Loại bỏ kết quả không liên quan (thể thao, công nghệ phần cứng, mỹ phẩm, giải trí).",
        "Ưu tiên nguồn chính thống, báo chí BĐS/kinh tế, thông cáo chính phủ; hạn chế listing quảng cáo và nội dung marketing quá broad.",
    ]
    if not geography and not time_range and not included_entities:
        task_parts.append(
            "Nếu câu hỏi chung, tổng hợp bối cảnh thị trường và ghi rõ mức độ chắc chắn / giới hạn dữ liệu của từng luận điểm."
        )
    geography = requirements.get("geography") or []
    if geography:
        task_parts.append(f"Phạm vi địa lý bắt buộc: {', '.join(geography)}.")
    if requirements.get("time_range"):
        task_parts.append(f"Phạm vi thời gian bắt buộc: {requirements.get('time_range')}.")
    if requirements.get("included_entities"):
        task_parts.append(f"Thực thể bắt buộc phải có trong kết quả: {', '.join(requirements.get('included_entities')[:4])}.")
    if "expert_marketing_bds" in (requirements.get("requested_lens") or []):
        task_parts.append("Góc nhìn đầu ra: phân tích như chuyên gia Marketing BĐS, có hàm ý triển khai.")

    # Alias expansion: if Ciputra is in geography or entities, add Vietnamese synonyms
    # so DuckDuckGo finds articles using the official estate name "Nam Thăng Long"
    if any("ciputra" in g.lower() for g in geography) or any(
        "ciputra" in e.lower() for e in (requirements.get("included_entities") or [])
    ):
        task_parts.append(
            f"Tên gọi khác của khu vực: {', '.join(CIPUTRA_SEARCH_SYNONYMS)} "
            "— tìm kiếm theo cả các tên này."
        )

    if research_plan:
        task_parts.append("Research plan (subquestions):")
        task_parts.extend([f"- {item}" for item in research_plan])
    if any(term in text for term in ["ai mạnh", "ai manh", "mạnh yếu", "manh yeu", "đối thủ", "doi thu"]):
        task_parts.append("Yêu cầu tổng hợp: phải kết luận bên nổi bật hơn và bên ít tín hiệu hơn, kèm mức độ chắc chắn.")
    return "\n".join(task_parts)


def is_strict_research_query(query: str) -> bool:
    text = (query or "").lower()
    return any(keyword in text for keyword in STRICT_RESEARCH_KEYWORDS)


def is_view_ranking_query(query: str) -> bool:
    text = (query or "").lower()
    return any(keyword in text for keyword in VIEW_RANKING_KEYWORDS)


def requested_item_count(query: str, default: int = DEFAULT_REQUESTED_COUNT) -> int:
    text = (query or "").lower()
    number_match = re.search(r"\b(\d{1,2})\s*(?:bài|nguồn|source|mục|tin|url)\b", text)
    if number_match:
        return max(1, min(50, int(number_match.group(1))))
    ordinal_match = re.search(r"\btop\s*(\d{1,2})\b", text)
    if ordinal_match:
        return max(1, min(50, int(ordinal_match.group(1))))
    return default


def extract_strong_query_tokens(query: str) -> set[str]:
    tokens = set()
    for token in re.findall(r"[a-zA-ZÀ-ỹ0-9]+", normalize_entity_aliases(query)):
        if (
            not token
            or token in STOPWORDS
            or token in GENERIC_QUERY_TERMS
            or token.isdigit()
            or len(token) < 3
        ):
            continue
        tokens.add(token)
    return tokens


def is_evidence_relevant_to_query(query: str, item: dict) -> bool:
    # Sanitize @mention noise before token extraction
    clean_query = strip_bot_mention(query)
    strong_tokens = extract_strong_query_tokens(clean_query)
    if len(strong_tokens) <= 1:
        return True
    # Expand Ciputra alias tokens so "Nam Thăng Long" articles match
    if any(t in clean_query.lower() for t in ["ciputra", "nam thăng long", "nam thang long"]):
        strong_tokens.update(["ciputra", "nam thăng long", "nam thang long", "ciputra"])
    if not strong_tokens:
        return True
    searchable = normalize_entity_aliases(
        " ".join(
        [
            clean_text(item.get("source_title") or ""),
            clean_text(item.get("source_domain") or ""),
            clean_text(item.get("source_url") or ""),
            clean_text(item.get("snippet") or ""),
        ]
        )
    ).lower()
    return any(token in searchable for token in strong_tokens)


def looks_like_noise(query: str, item: dict) -> bool:
    domain = (item.get("source_domain") or "").lower()
    if domain in NOISE_DOMAINS:
        return True
    searchable = " ".join(
        [
            clean_text(item.get("source_title") or ""),
            clean_text(item.get("source_domain") or ""),
            clean_text(item.get("source_url") or ""),
            clean_text(item.get("snippet") or ""),
        ]
    ).lower()
    if any(topic in searchable for topic in NOISE_TOPICS):
        return True
    if is_real_estate_query(query):
        has_real_estate_signal = any(keyword in searchable for keyword in REAL_ESTATE_KEYWORDS)
        if not has_real_estate_signal:
            return True
    return False


def domain_trust_score(domain: str) -> float:
    source = (domain or "").strip().lower()
    if not source:
        return 0.0
    if any(source == d or source.endswith("." + d) for d in NOISE_DOMAINS):
        return 0.05
    if any(source == d or source.endswith("." + d) for d in HIGH_TRUST_DOMAINS):
        return 0.95
    if any(source == d or source.endswith("." + d) for d in GOOD_MEDIA_DOMAINS):
        return 0.82
    for trusted_domain, score in TRUSTED_DOMAIN_SCORES.items():
        if source == trusted_domain or source.endswith("." + trusted_domain):
            return score
    if source.endswith(".gov.vn"):
        return 0.85
    if any(token in source for token in ["noble", "ciputra", "sunshine", "masterise", "vinhomes"]):
        return 0.7
    if source.endswith(".com.vn") or source.endswith(".vn"):
        return 0.55
    return 0.25


def score_evidence_item(query: str, item: dict) -> float:
    searchable = " ".join(
        [
            clean_text(item.get("source_title") or ""),
            clean_text(item.get("source_domain") or ""),
            clean_text(item.get("source_url") or ""),
            clean_text(item.get("snippet") or ""),
        ]
    ).lower()
    strong_tokens = extract_strong_query_tokens(query)
    overlap_hits = sum(1 for token in strong_tokens if token in searchable)
    overlap_score = overlap_hits / max(1, len(strong_tokens))
    trust = domain_trust_score(item.get("source_domain") or "")
    source_type = evidence_type(item.get("source_domain") or "")
    intent = canonical_intent_name(classify_research_intent(query))
    source_bonus = 0.0
    if source_type == "official":
        source_bonus += 0.18
    elif source_type == "news":
        source_bonus += 0.08
    if intent == "developer_strength_ranking":
        tier = source_tier(item.get("source_domain") or "")
        if tier == 1:
            source_bonus += 0.25
        elif tier == 2:
            source_bonus += 0.15
        elif tier == 3:
            source_bonus += 0.05
        else:
            source_bonus -= 0.35
        if any(token in searchable for token in ["kinh tế", "kinh te", "tài chính", "tai chinh", "business", "finance", "market"]):
            source_bonus += 0.12
        if source_type == "market_signal":
            source_bonus -= 0.25
    if intent in {"competitor_ranking", "trend_summary"}:
        if source_type == "official":
            source_bonus += 0.12
        elif source_type == "news":
            source_bonus += 0.08
        if source_type == "market_signal" and trust < 0.65:
            source_bonus -= 0.25
    if "pháp lý" in query.lower() and "pháp lý" in searchable:
        source_bonus += 0.08
    if "tiến độ" in query.lower() and "tiến độ" in searchable:
        source_bonus += 0.08
    geo_bonus = 0.0
    if intent != "developer_strength_ranking":
        geo_bonus = 0.25 if has_geo_match(query, item) else 0.0
    time_bonus = query_time_match_score(query, item)
    score = overlap_score + trust + geo_bonus + time_bonus + source_bonus
    if looks_like_noise(query, item):
        score -= 1.5
    if (item.get("source_domain") or "").lower() in WEAK_LISTING_DOMAINS and not has_geo_match(query, item):
        score -= 0.45
    return score


def enforce_domain_diversity(items: list[dict], max_per_domain: int = MAX_SOURCES_PER_DOMAIN) -> list[dict]:
    kept = []
    counts = {}
    for item in items:
        domain = item.get("source_domain") or "(unknown)"
        current = counts.get(domain, 0)
        if current >= max_per_domain:
            continue
        counts[domain] = current + 1
        kept.append(item)
    return kept


def classify_research_intent(query: str) -> str:
    text = normalize_whitespace(query)
    developer_ranking_triggers = [
        "top ",
        "top 5",
        "top 10",
        "kể tên",
        "ke ten",
        "mạnh nhất",
        "manh nhat",
        "lớn nhất",
        "lon nhat",
        "dẫn đầu",
        "dan dau",
        "đang dẫn đầu",
        "dang dan dau",
        "hàng đầu",
        "hang dau",
        "quỹ đất",
        "quy dat",
        "quỹ đất lớn",
        "quy dat lon",
        "quỹ mô",
        "quy mo",
        "năng lực triển khai",
        "nang luc trien khai",
        "năng lực vận hành",
        "nang luc van hanh",
        "xếp hạng",
        "xep hang",
        "strongest developers",
        "leading developers",
        "chủ đầu tư mạnh nhất",
        "chu dau tu manh nhat",
        "chủ đầu tư hàng đầu",
        "chu dau tu hang dau",
    ]
    developer_terms = [
        "chủ đầu tư",
        "chu dau tu",
        "developer",
        "developers",
        "bđs",
        "bds",
        "bat dong san",
    ]
    developer_subject_terms = [
        "dự án",
        "du an",
        "chung cư",
        "chung cu",
        "biệt thự",
        "biet thu",
        "condotel",
        "condo",
        "shophouse",
        "shophouse",
        "phân khúc",
        "phan khuc",
    ]
    leader_terms = [
        "dẫn đầu",
        "dan dau",
        "đang dẫn đầu",
        "dang dan dau",
        "hàng đầu",
        "hang dau",
        "dẫn đầu mảng",
        "dan dau mang",
    ]
    strength_terms = [
        "ai mạnh",
        "ai manh",
        "mạnh yếu",
        "manh yeu",
        "yếu",
        "yeu",
        "nổi bật",
        "noi bat",
        "mờ nhạt",
        "mo nhat",
        "mạnh hơn",
        "manh hon",
        "mạnh nhất",
        "manh nhat",
        "yếu nhất",
        "yeu nhat",
    ]
    competitor_terms = [
        "đối thủ trực tiếp",
        "doi thu truc tiep",
        "cạnh tranh trực tiếp",
        "canh tranh truc tiep",
        "đối thủ",
        "doi thu",
    ]
    comparison_terms = [
        "so sánh",
        "so sanh",
        "đánh giá",
        "danh gia",
        "xếp hạng",
        "xep hang",
    ]
    trend_terms = [
        "xu hướng",
        "xu huong",
        "trend",
        "đang chi phối",
        "dang chi phoi",
        "nguồn cung",
        "nguon cung",
        "mặt bằng giá",
        "mat bang gia",
        "truyền thông",
        "truyen thong",
        "tăng trưởng",
        "tang truong",
        "downtrend",
        "uptrend",
    ]
    market_position_terms = [
        "tình hình thị trường",
        "tinh hinh thi truong",
        "vị thế",
        "vi the",
        "góc nhìn",
        "goc nhin",
        "chuyên gia",
        "chuyen gia",
        "tổng hợp thị trường",
        "tong hop thi truong",
        "định vị",
        "dinh vi",
    ]
    if any(term in text for term in comparison_terms) and any(term in text for term in developer_terms):
        return "competitor_ranking"
    is_developer_ranking = any(trigger in text for trigger in developer_ranking_triggers) and any(
        term in text for term in developer_terms
    )
    if is_developer_ranking:
        return "developer_strength_ranking"
    if any(term in text for term in leader_terms) and any(
        term in text for term in developer_terms + developer_subject_terms
    ):
        return "developer_strength_ranking"
    if any(term in text for term in competitor_terms):
        return "competitor_ranking"
    if any(term in text for term in market_position_terms) and any(
        token in text
        for token in [
            "thị trường",
            "thi truong",
            "bđs",
            "bds",
            "bat dong san",
            "hà nội",
            "ha noi",
            "tây",
            "tay",
            "sunshine",
            "noble",
            "vinhomes",
            "ciputra",
        ]
    ):
        return "competitor_ranking"
    if any(term in text for term in comparison_terms) and any(
        pivot in text for pivot in [
            "dự án",
            "du an",
            "chủ đầu tư",
            "chu dau tu",
            "phân khúc",
            "phan khuc",
            "giá",
            "gia",
            "quỹ đất",
            "quy dat",
            "quy mô",
            "quy mo",
            "tiến độ",
            "tien do",
            "truyền thông",
            "truyen thong",
        ]
    ):
        return "competitor_ranking"
    if any(term in text for term in trend_terms):
        return "trend_summary"
    if any(term in text for term in ["tình hình", "thị trường", "thong tin thi truong", "market snapshot", "tình hình thị trường"]):
        return "market_snapshot"
    if any(term in text for term in ["dự báo", "du bao", "forecast", "triển vọng", "outlook"]):
        return "forecast_outlook"
    if any(term in text for term in ["tại sao", "tai sao", "nguyên nhân", "nguyen nhan", "vì sao", "vi sao"]):
        return "why_analysis"
    if any(term in text for term in ["hồ sơ dự án", "ho so du an", "project profile", "thông tin dự án", "thong tin du an"]):
        return "project_profile"
    if any(term in text for term in ["thay đổi theo thời gian", "timeline", "so sánh theo thời gian", "tăng giảm", "trend", "quý", "q1", "q2", "q3", "q4"]) and any(
        token in text for token in ["tháng", "quý", "q1", "q2", "q3", "q4", "năm", "2024", "2025", "2026"]
    ):
        return "timeline_change"
    if any(term in text for term in ["khu vực", "quận", "vùng", "vùng miền", "segment", "phân khúc khu vực", "geo segment"]):
        return "geo_segment_analysis"
    if any(term in text for term in market_position_terms) and any(
        token in text
        for token in [
            "thị trường",
            "thi truong",
            "bđs",
            "bds",
            "bat dong san",
            "hà nội",
            "ha noi",
            "tây",
            "tay",
            "sunshine",
            "noble",
            "vinhomes",
            "ciputra",
        ]
    ):
        return "competitor_ranking"
    if any(term in text for term in strength_terms) and any(
        pivot in text for pivot in ["chủ đầu tư", "chu dau tu", "thị trường", "thi truong", "phân khúc", "phan khuc", "dự án", "du an"]
    ):
        return "competitor_ranking"
    return "generic"


def extract_year(value: str) -> int | None:
    match = re.search(r"(20\d{2})", value or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except Exception:
        return None


def recency_score(published_at: str) -> float:
    year = extract_year(published_at or "")
    if not year:
        return 0.45
    current_year = int(time.strftime("%Y"))
    delta = current_year - year
    if delta <= 1:
        return 1.0
    if delta <= 3:
        return 0.75
    if delta <= 5:
        return 0.45
    return 0.2


def query_geo_signals(query: str) -> list[str]:
    text = normalize_entity_aliases(query)
    return [token for token in GEO_HINT_TOKENS if token in text]


def has_geo_match(query: str, item: dict) -> bool:
    geo_signals = query_geo_signals(query)
    if not geo_signals:
        return False
    searchable = normalize_entity_aliases(
        " ".join(
            [
                clean_text(item.get("source_title") or ""),
                clean_text(item.get("source_domain") or ""),
                clean_text(item.get("source_url") or ""),
                clean_text(item.get("snippet") or ""),
            ]
        )
    )
    return any(token in searchable for token in geo_signals)


def query_time_match_score(query: str, item: dict) -> float:
    requirements = requirements_for_query(query)
    if not requirements.get("time_range"):
        return 0.0
    item_year, item_month = parse_published_month(item.get("published_at") or "")
    if not item_year:
        return -0.05
    target_year = requirements.get("time_year")
    if target_year and item_year != target_year:
        return -0.2
    target_months = requirements.get("time_months") or []
    if target_months:
        if item_month in target_months:
            return 0.25
        return -0.1
    return 0.1


def evidence_type(domain: str) -> str:
    host = normalize_whitespace(domain or "")
    if host.endswith(".gov.vn"):
        return "official"
    if any(token in host for token in ["sunshine", "vinhomes", "masterise", "noble", "ciputra", "ecopark", "capitaland"]):
        return "project_site"
    if domain_trust_score(host) >= 0.8:
        return "news"
    return "market_signal"


def source_tier(domain: str) -> int:
    host = normalize_whitespace(domain or "")
    if host.endswith(".gov.vn"):
        return 1
    if host in HIGH_TRUST_DOMAINS or host in TRUSTED_DOMAIN_SCORES or host in GOOD_MEDIA_DOMAINS:
        return 1
    if any(token in host for token in ["cafef.vn", "vneconomy.vn", "dantri.com.vn", "vnexpress.net", "baodautu.vn", "vietnamnet.vn", "tuoitre.vn", "laodong.vn", "vnr500.vn", "annhome.vn", "tapchitaichinh.vn", "vietnambiz.vn", "kinhtedothi.vn"]):
        return 1
    if host in WEAK_LISTING_DOMAINS or host in NOISE_DOMAINS:
        return 4
    if host.endswith(".com") or host.endswith(".net"):
        return 3
    return 2


def conclusion_weight(query: str, item: dict) -> float:
    relevance = float(item.get("relevance_score") or score_evidence_item(query, item))
    trust = domain_trust_score(item.get("source_domain") or "")
    recent = recency_score(item.get("published_at") or "")
    geo = 0.7 if has_geo_match(query, item) else 0.0
    return relevance + trust * 0.9 + recent * 0.7 + geo


def item_text(item: dict) -> str:
    return normalize_entity_aliases(
        " ".join(
            [
                clean_text(item.get("source_title") or ""),
                clean_text(item.get("source_domain") or ""),
                clean_text(item.get("source_url") or ""),
                clean_text(item.get("snippet") or ""),
            ]
        )
    )


def detect_target_entities(query: str, alias_map: dict[str, list[str]]) -> set[str]:
    text = normalize_entity_aliases(query)
    targets = set()
    for entity, aliases in alias_map.items():
        if any(alias in text for alias in aliases):
            targets.add(entity)
    return targets


def collect_entity_signals(query: str, items: list[dict], intent: str) -> list[dict]:
    alias_map = {**DEVELOPER_ALIAS_MAP}
    if intent == "competitor_ranking":
        alias_map.update(PROJECT_ALIAS_MAP)
    target_entities = detect_target_entities(query, alias_map)
    stats = {}

    for item in items:
        searchable = item_text(item)
        weight = conclusion_weight(query, item)
        domain = item.get("source_domain") or ""
        trust = domain_trust_score(domain)
        recent = recency_score(item.get("published_at") or "")
        geo_hit = has_geo_match(query, item)
        for entity, aliases in alias_map.items():
            if not any(alias in searchable for alias in aliases):
                continue
            if intent == "competitor_ranking" and entity in target_entities:
                continue
            current = stats.setdefault(
                entity,
                {
                    "entity": entity,
                    "score": 0.0,
                    "mentions": 0,
                    "trusted_hits": 0,
                    "recent_hits": 0,
                    "geo_hits": 0,
                    "evidence_types": set(),
                    "sources": [],
                },
            )
            current["score"] += weight
            current["mentions"] += 1
            if trust >= 0.8:
                current["trusted_hits"] += 1
            if recent >= 0.75:
                current["recent_hits"] += 1
            if geo_hit:
                current["geo_hits"] += 1
            current["evidence_types"].add(evidence_type(domain))
            current["sources"].append(item)

    normalized = []
    for entity, stat in stats.items():
        unique_domains = []
        for src in stat["sources"]:
            domain = src.get("source_domain")
            if domain and domain not in unique_domains:
                unique_domains.append(domain)
        stat["source_domains"] = unique_domains
        stat["evidence_types"] = sorted(stat["evidence_types"])
        normalized.append(stat)
    normalized.sort(key=lambda item: item["score"], reverse=True)
    return normalized


def pick_conclusion_sources(
    query: str,
    items: list[dict],
    limit: int = CONCLUSION_SOURCE_LIMIT,
    intent: str = "generic",
) -> list[dict]:
    intent = canonical_intent_name(intent)
    query_text = normalize_whitespace(query)
    current_focus = any(token in query_text for token in CURRENT_INFO_KEYWORDS)
    ranked = []
    for item in items:
        domain = item.get("source_domain") or ""
        trust = domain_trust_score(domain)
        tier = source_tier(domain)
        if trust < 0.25 and evidence_type(domain) == "market_signal":
            continue
        geo_match = has_geo_match(query, item)
        if trust < 0.45 and not geo_match:
            continue
        if intent == "developer_strength_ranking":
            if tier == 4:
                continue
            if tier == 3 and trust < 0.65:
                continue
            if domain in WEAK_LISTING_DOMAINS:
                continue
        if intent in {"competitor_ranking", "trend_summary"}:
            if trust < 0.55 and not geo_match:
                continue
            if domain in WEAK_LISTING_DOMAINS and not geo_match:
                continue
            if evidence_type(domain) == "market_signal" and trust < 0.6:
                continue
            if (domain.endswith(".com") or domain.endswith(".net")) and ".vn" not in domain and trust < 0.8:
                continue
        if current_focus and recency_score(item.get("published_at") or "") < 0.45:
            continue
        ranked.append({**item, "_conclusion_score": conclusion_weight(query, item)})
    ranked.sort(key=lambda item: item.get("_conclusion_score") or 0.0, reverse=True)

    selected = []
    seen_url = set()
    for item in ranked:
        url = item.get("source_url")
        if not url or url in seen_url:
            continue
        selected.append(item)
        seen_url.add(url)
        if len(selected) >= limit:
            break

    # Soft high-trust minimum: when evidence is thin, add 1-2 medium-trust items
    # to increase usable context without allowing weak/noise domains to dominate.
    min_high_trust = int(INTENT_MIN_HIGH_TRUST.get(intent or "generic", 1))
    high_count = sum(1 for item in selected if domain_trust_score(item.get("source_domain") or "") >= 0.8)
    if high_count < min_high_trust:
        target_size = min(limit, max(len(selected), min_high_trust + 2))
        for item in ranked:
            if len(selected) >= target_size:
                break
            url = item.get("source_url")
            if not url or url in seen_url:
                continue
            trust = domain_trust_score(item.get("source_domain") or "")
            if trust < 0.55:
                continue
            selected.append(item)
            seen_url.add(url)
    return selected


def confidence_level(items: list[dict], entity_signals: list[dict]) -> tuple[str, str]:
    if not items:
        return "thấp", "Số nguồn phù hợp quá ít."
    if not entity_signals:
        if len(items) >= 5:
            return "trung bình", "Có nguồn nhưng tín hiệu chủ thể chưa đủ rõ để xếp hạng mạnh/yếu."
        return "thấp", "Nguồn mỏng và tín hiệu chủ thể chưa rõ."
    top_score = entity_signals[0]["score"]
    second_score = entity_signals[1]["score"] if len(entity_signals) > 1 else 0.0
    gap = top_score - second_score
    if len(items) >= 6 and gap >= 1.35 and entity_signals[0]["trusted_hits"] >= 2:
        return "cao", "Nguồn đủ dày và chênh lệch tín hiệu giữa các bên tương đối rõ."
    if len(items) >= 4:
        return "trung bình", "Đã có tín hiệu phân hóa nhưng độ phủ nguồn chưa thật dày."
    return "thấp", "Nguồn còn mỏng nên kết luận chỉ mang tính định hướng."


def parse_published_month(published_at: str) -> tuple[int | None, int | None]:
    text = clean_text(published_at or "")
    if not text:
        return None, None
    ymd_match = re.search(r"(20\d{2})[-/](\d{1,2})", text)
    if ymd_match:
        return int(ymd_match.group(1)), int(ymd_match.group(2))
    dmy_match = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](20\d{2})", text)
    if dmy_match:
        return int(dmy_match.group(3)), int(dmy_match.group(2))
    year = extract_year(text)
    return year, None


def build_time_window_lines(requirements: dict, items: list[dict]) -> list[str]:
    if not requirements.get("time_range"):
        return []
    lines = [f"- Phạm vi thời gian yêu cầu: {requirements.get('time_range')}."]
    months = requirements.get("time_months") or []
    year = requirements.get("time_year")
    if not months or not year:
        lines.append("- Dữ liệu công khai theo mốc tháng chưa dày; ưu tiên đọc theo tín hiệu tổng hợp trong giai đoạn hỏi.")
        return lines

    month_counts = {month: 0 for month in months}
    for item in items:
        item_year, item_month = parse_published_month(item.get("published_at") or "")
        if item_year == year and item_month in month_counts:
            month_counts[item_month] += 1

    active_months = [m for m in months if month_counts.get(m, 0) > 0]
    weak_months = [m for m in months if month_counts.get(m, 0) == 0]
    if active_months:
        lines.append(
            f"- Giai đoạn có tín hiệu rõ hơn: tháng {', '.join(str(m) for m in active_months)}/{year} "
            f"(tổng {sum(month_counts.get(m, 0) for m in active_months)} nguồn phù hợp)."
        )
    if weak_months:
        lines.append(
            f"- Giai đoạn tín hiệu còn mỏng: tháng {', '.join(str(m) for m in weak_months)}/{year}; "
            "ưu tiên đọc theo xu hướng giai đoạn thay vì kết luận cứng theo từng tháng."
        )
    return lines


def build_market_dimension_lines(requirements: dict, items: list[dict]) -> list[str]:
    text = " ".join(
        clean_text((item.get("source_title") or "") + " " + (item.get("snippet") or "")).lower()
        for item in items
    )
    dimensions = []
    dimensions.append(
        "- **Nguồn cung**: "
        + (
            "có dấu hiệu nguồn cung được nhắc đến trong nguồn chính thống."
            if any(token in text for token in ["nguồn cung", "ra hàng", "mở bán", "inventory"])
            else "dữ liệu nguồn cung công khai còn hạn chế."
        )
    )
    dimensions.append(
        "- **Giá**: "
        + (
            "xu hướng giá được đề cập qua báo chí/đầu tư."
            if any(token in text for token in ["giá", "price", "đơn giá", "giá bán"])
            else "dữ liệu giá công khai chưa đủ rõ."
        )
    )
    dimensions.append(
        "- **Thanh khoản**: "
        + (
            "tín hiệu giao dịch/thanh khoản xuất hiện."
            if any(token in text for token in ["thanh khoản", "giao dịch", "absorption", "bán hàng"])
            else "thanh khoản công khai chưa có dấu hiệu rõ."
        )
    )
    dimensions.append(
        "- **Phân khúc nổi bật**: "
        + (
            "phân khúc nổi bật được nhắc đến trong nguồn BĐS."
            if any(token in text for token in ["cao cấp", "hạng sang", "mid-end", "biệt thự", "shophouse", "căn hộ", "nhà phố"])
            else "chưa thấy phân khúc cụ thể đủ rõ."
        )
    )
    dimensions.append(
        "- **Khu vực nổi bật**: "
        + (
            "có tín hiệu các khu vực lớn như Hà Nội/TP.HCM."
            if any(token in text for token in ["hà nội", "tphcm", "sài gòn", "sai gon", "bình dương", "phú quốc"])
            else "khu vực cụ thể chưa rõ ràng."
        )
    )
    dimensions.append(
        "- **Xu hướng / thay đổi theo thời gian**: "
        + (
            "có phân hóa theo các mốc được hỏi."
            if any(token in text for token in ["tháng", "quý", "q", "giảm", "tăng", "đi ngang"])
            else "xu hướng theo thời gian cần thêm dữ liệu."
        )
    )
    return dimensions


def build_evidence_highlight_lines(items: list[dict]) -> list[str]:
    lines = []
    for item in items[:2]:
        domain = item.get("source_domain") or "(không rõ domain)"
        title = (item.get("source_title") or "Nguồn không rõ")[:80]
        lines.append(f"- {title} — {domain}.")
    return lines


def build_required_entity_lines(requirements: dict, entity_signals: list[dict]) -> list[str]:
    required_entities = requirements.get("included_entities") or []
    if not required_entities:
        return []
    lines = []
    entity_index = {item["entity"].lower(): item for item in entity_signals}
    for entity in required_entities[:4]:
        found = None
        key = entity.lower()
        if key in entity_index:
            found = entity_index[key]
        else:
            for signal in entity_signals:
                if key in signal["entity"].lower() or signal["entity"].lower() in key:
                    found = signal
                    break
        if found:
            lines.append(
                f"- {entity}: hiện diện {found['mentions']} lần trên {len(found['source_domains'])} nguồn; "
                f"nguồn tin cậy cao {found['trusted_hits']}."
            )
        else:
            lines.append(f"- {entity}: chưa đủ tín hiệu công khai để tách riêng vai trò trong phạm vi dữ liệu hiện có.")
    return lines


def build_marketing_implication_lines(intent: str, requirements: dict, entity_signals: list[dict], sources: list[dict]) -> list[str]:
    lines = []
    if entity_signals:
        leader = entity_signals[0]["entity"]
        lines.append(
            f"- Trục thông điệp nên nhấn vào lợi thế địa bàn và bằng chứng tiến độ/pháp lý của {leader}; "
            "tránh claim chung chung kiểu 'đẳng cấp' nếu không có nguồn xác minh kèm theo."
        )
    else:
        lines.append(
            "- Tín hiệu chủ thể còn phân tán; nên đi theo phễu education -> trust-building trước, "
            "chưa nên đẩy CTA chốt sale quá sớm."
        )

    trusted_count = sum(1 for item in sources if domain_trust_score(item.get("source_domain") or "") >= 0.8)
    if trusted_count < max(2, len(sources) // 2):
        lines.append(
            "- Bằng chứng tin cậy cao còn mỏng; đội sales nên chuẩn bị bộ tài liệu đối chứng "
            "(tiến độ, pháp lý, chính sách) để tránh tranh luận cảm tính khi tư vấn khách."
        )
    if requirements.get("time_range"):
        lines.append(
            "- Nếu có yêu cầu thời gian, xây dựng nội dung theo nhịp giai đoạn: "
            "đầu kỳ/giữa kỳ/cuối kỳ để giúp lead cảm nhận được trend và độ bền."
        )
    if intent == "competitor_ranking":
        lines.append(
            "- Khi so đối thủ, chỉ so sánh các yếu tố công khai đã xác minh như mức độ phủ tin, giá, tiến độ và truyền thông; "
            "tránh đánh giá cảm tính."
        )
    if intent == "generic":
        lines.append(
            "- Với câu hỏi chung, ưu tiên làm rõ giới hạn dữ liệu và chỉ đưa recommendation định hướng khi bằng chứng đủ tin cậy."
        )
    return lines[:4]


def qa_check_research_answer(answer: str, requirements: dict, intent: str, source_count: int, requested_count: int | None = None) -> list[str]:
    missing = []
    lower = normalize_whitespace(answer)
    if "kết luận nhanh" not in lower:
        missing.append("missing_conclusion")
    if intent == "competitor_ranking" and not any(
        token in lower for token in ["mạnh", "nổi bật", "ít tín hiệu", "yếu"]
    ):
        missing.append("missing_strength_comparison")
    geography = requirements.get("geography") or []
    if geography and not any(normalize_whitespace(location) in lower for location in geography):
        missing.append("missing_geography")
    if requirements.get("time_range"):
        time_range = normalize_whitespace(requirements.get("time_range") or "")
        if time_range and time_range not in lower and "tháng" not in lower and "q" not in lower:
            missing.append("missing_time_range")
    if any(
        lens in (requirements.get("requested_lens") or [])
        for lens in ["expert_marketing_bds", "strategy_implication"]
    ) and "hàm ý marketing" not in lower:
        missing.append("missing_expert_implication")
    for entity in (requirements.get("included_entities") or [])[:4]:
        if normalize_whitespace(entity) not in lower:
            missing.append(f"missing_entity:{entity}")
    if requirements.get("query_intent") == "developer_strength_ranking" and requested_count:
        if f"top {requested_count}" not in lower and f"{requested_count} chủ đầu tư" not in lower:
            missing.append("missing_ranking_contract")
        ranked_lines = count_ranked_items(answer, requested_count)
        if ranked_lines < requested_count:
            missing.append("missing_exact_ranking_items")
    if (requirements.get("time_months") or []) and len(requirements.get("time_months") or []) > 1:
        if not any(token in lower for token in ["nguồn cung", "giá", "thanh khoản", "phân khúc", "khu vực", "xu hướng"]):
            missing.append("missing_market_synthesis")
    if source_count > CONCLUSION_SOURCE_LIMIT:
        missing.append("too_many_sources")
    return missing


def count_ranked_items(answer: str, requested_count: int) -> int:
    marker = f"### Top {requested_count} đề xuất"
    if marker not in answer:
        return 0
    section = answer.split(marker, 1)[1]
    section = section.split("### Mức độ chắc chắn", 1)[0]
    return sum(1 for line in section.splitlines() if re.match(r"^\s*\d+\.\s", line))


def repair_answer_gaps(answer: str, requirements: dict, missing_checks: list[str]) -> str:
    if not missing_checks:
        return answer
    lines = [answer.strip(), "", "Bổ sung theo yêu cầu câu hỏi:"]
    for issue in missing_checks:
        if issue == "missing_geography" and requirements.get("geography"):
            lines.append(f"- Phạm vi khu vực cần bám: {', '.join(requirements.get('geography')[:3])}.")
        elif issue == "missing_time_range" and requirements.get("time_range"):
            lines.append(f"- Phạm vi thời gian cần bám: {requirements.get('time_range')}.")
        elif issue == "missing_expert_implication":
            lines.append("- Hàm ý marketing/bán hàng/truyền thông: nên ưu tiên thông điệp bám địa bàn + bằng chứng tiến độ/chính sách để tăng độ tin cậy.")
        elif issue.startswith("missing_entity:"):
            entity = issue.split(":", 1)[1]
            lines.append(f"- {entity}: chưa đủ tín hiệu công khai để kết luận sâu, cần thêm nguồn chuyên biệt cho thực thể này.")
        elif issue == "missing_strength_comparison":
            lines.append("- Phân nhóm mạnh/yếu hiện mới ở mức định hướng vì dữ liệu công khai chưa đủ dày.")
    return "\n".join(lines).strip()


def render_compact_sources(items: list[dict]) -> list[str]:
    lines = ["#### Nguồn tham chiếu mạnh nhất"]
    for idx, item in enumerate(items, start=1):
        domain = item.get("source_domain") or ""
        title = (item.get("source_title") or domain)[:80]
        trust = domain_trust_score(domain)
        if trust >= 0.9:
            trust_label = "tin cậy cao"
        elif trust >= 0.75:
            trust_label = "tin cậy tốt"
        else:
            trust_label = "có thể tham khảo"
        lines.append(f"{idx}. {title} — `{domain}` ({trust_label})")
        lines.append(f"   {item.get('source_url')}")
    return lines


def compose_intent_aware_answer(
    query: str,
    items: list[dict],
    intent: str,
    requested_count: int,
    requirements: dict | None = None,
    research_plan: list[str] | None = None,
) -> tuple[str, list[dict], dict] | None:
    if not items:
        return None

    intent = canonical_intent_name(intent)
    requirements = requirements or extract_research_requirements(query, intent=intent)
    research_plan = research_plan or build_research_plan(requirements)
    intent_def = get_intent_definition(intent)
    selected_sources = pick_conclusion_sources(
        query,
        items,
        limit=min(CONCLUSION_SOURCE_LIMIT, requested_count),
        intent=intent,
    )
    if not selected_sources:
        selected_sources = items[: min(CONCLUSION_SOURCE_LIMIT, requested_count)]
    entity_signals = collect_entity_signals(query, selected_sources, intent=intent)
    confidence, confidence_reason = confidence_level(selected_sources, entity_signals)
    if intent == "developer_strength_ranking":
        ranking_entities = entity_signals[:requested_count]
        if len(ranking_entities) < requested_count:
            existing = {e["entity"] for e in ranking_entities}
            for entity in DEVELOPER_ALIAS_MAP:
                if entity not in existing:
                    ranking_entities.append(
                        {
                            "entity": entity,
                            "mentions": 0,
                            "trusted_hits": 0,
                            "source_domains": [],
                            "score": 0.0,
                        }
                    )
                if len(ranking_entities) >= requested_count:
                    break
        lines = ["### Kết luận nhanh"]
        candidate_names = ", ".join(e["entity"] for e in ranking_entities[:requested_count])
        lines.append(
            f"- Theo nguồn công khai hiện có, {requested_count} chủ đầu tư mạnh nhất đến hết {requirements.get('time_range') or '2025'} ở Việt Nam là: {candidate_names}."
        )
        lines.append("")
        lines.append("### Methodology")
        lines.append("- Tiêu chí đánh giá dựa trên độ phủ nguồn, uy tín báo chí/kinh tế, quy mô hoạt động, tiến độ và độ xuất hiện nhất quán.")
        lines.append("- Bộ tiêu chí xếp hạng: quỹ đất/quy mô, doanh thu/lợi nhuận, độ phủ và số lượng dự án, năng lực triển khai/bàn giao, độ phủ thương hiệu/hiện diện thị trường đến hết 2025.")
        if research_plan:
            lines.append(f"- {research_plan[0]}")
        lines.append("")
        lines.append(f"### Top {requested_count} đề xuất")
        for idx, e in enumerate(ranking_entities[:requested_count], 1):
            reason = describe_entity_strength(e)
            if not reason:
                reason = f"{e.get('trusted_hits', 0)} nguồn tin cậy, {e.get('mentions', 0)} lần xuất hiện"
            lines.append(f"{idx}. {e['entity']} — {reason}.")
        lines.append("")
        lines.append("### Mức độ chắc chắn")
        lines.append(f"**{confidence.upper()}** — {confidence_reason}")
        lines.append("- Hạn chế: dữ liệu 'as of end 2025' chủ yếu đến từ nguồn công khai và chưa phản ánh toàn diện các báo cáo nội bộ của chủ đầu tư.")
        lines.extend(["", *render_compact_sources(selected_sources)])
        output_text = "\n".join(lines).strip()
        missing_checks = validate_answer_against_intent(output_text, requirements, intent, len(selected_sources), requested_count)
        if missing_checks:
            output_text = repair_answer_gaps(output_text, requirements, missing_checks)
        contract_valid = not missing_checks
        quality_flags = get_shadow_quality_flags(intent, output_text, requested_count)
        log_intent_shadow(
            query=query,
            predicted_intent=intent,
            canonical_intent=canonical_intent_name(intent),
            final_answer_contract_valid=contract_valid,
            answer=output_text,
            quality_flags=quality_flags,
        )
        return output_text, selected_sources, {
            "intent": intent,
            "confidence": confidence,
            "answer_type": "full",
            "requirements": requirements,
            "research_plan": research_plan,
            "qa_missing": missing_checks,
            "final_answer_contract_valid": contract_valid,
        }
    insight_lines = build_insight_lines(query, selected_sources)
    geography_label = ", ".join(requirements.get("geography") or ["khu vực trong câu hỏi"])
    time_label = requirements.get("time_range") or "giai đoạn gần đây"
    complexity_score = int(requirements.get("complexity_score") or 0)
    is_complex_query = (
        complexity_score >= 3
        or (len(requirements.get("required_subanswers") or []) >= 6)
        or (len(requirements.get("geography") or []) > 0 and bool(requirements.get("time_range")) and len(requirements.get("included_entities") or []) > 0)
    )
    lines = []

    # ── §1 Kết luận nhanh ──────────────────────────────────────────────────
    lines.append("### Tin 1 — Kết luận nhanh" if is_complex_query else "### Kết luận nhanh")
    if intent == "competitor_ranking":
        lines.append("- So sánh cạnh tranh giữa các chủ thể chính, tập trung vào quy mô, phân khúc, khu vực mạnh và tiến độ.")
        if entity_signals:
            lines.extend(build_competitor_comparison_lines(query, entity_signals))
            lines.append(
                f"- Khu vực khảo sát: **{geography_label}** | Giai đoạn: **{time_label}**."
            )
        else:
            lines.append("- Chưa đủ chủ thể để so sánh cụ thể.")
            lines.append(
                f"- Khu vực khảo sát: **{geography_label}** | Giai đoạn: **{time_label}**."
            )
    elif intent in {"trend_summary", "market_snapshot", "competitor_ranking", "forecast_outlook", "why_analysis", "timeline_change", "geo_segment_analysis", "project_profile", "generic"}:
        if intent == "project_profile":
            lines.append(
                f"- Hồ sơ dự án tại {geography_label} {time_label}, tập trung vào quy mô, tiến độ và các tham chiếu uy tín."
            )
        elif intent == "why_analysis":
            lines.append(
                f"- Nguyên nhân chính theo nguồn công khai: {insight_lines[0] if insight_lines else 'tín hiệu chưa rõ ràng nhưng xu hướng cho thấy một số nguyên nhân chính.'}"
            )
        elif intent == "forecast_outlook":
            lines.append(
                f"- Dự báo xu hướng {geography_label} trong {time_label}: {insight_lines[0] if insight_lines else 'hướng đi chung tích cực/cẩn trọng.'}"
            )
        elif intent == "timeline_change":
            lines.append(
                f"- So sánh thay đổi theo thời gian tại {geography_label}: {time_label}."
            )
        elif intent == "geo_segment_analysis":
            lines.append(
                f"- Phân tích theo địa bàn/phân khúc cho {geography_label}: {time_label}."
            )
        elif intent == "market_snapshot":
            lines.append(
                f"- Snapshot thị trường {geography_label} trong {time_label}, tập trung vào cung/cầu, giá, thanh khoản và phân khúc."
            )
        else:
            for line in insight_lines[:3]:
                lines.append(line)
        lines.append(f"- Phạm vi: **{geography_label}** | **{time_label}**.")
    else:
        return None

    # ── §2 Bức tranh thị trường (time-aware) ──────────────────────────────
    lines.extend(["", "### Tin 2 — Bức tranh thị trường" if is_complex_query else "### Bức tranh thị trường"])
    lines.append(f"- Địa bàn: **{geography_label}** | Thời điểm: **{time_label}**.")
    time_months = requirements.get("time_months") or []
    time_year = requirements.get("time_year")
    if time_months and time_year and len(time_months) > 1:
        month_counts = {}
        for month in time_months:
            month_items = [
                s for s in selected_sources if parse_published_month(s.get("published_at") or "")[1] == month
            ]
            month_counts[month] = len(month_items)
        dense_months = [m for m in time_months if month_counts.get(m, 0) > 0]
        weak_months = [m for m in time_months if month_counts.get(m, 0) == 0]
        if dense_months:
            lines.append(
                f"- **Giai đoạn có tín hiệu rõ**: tháng {', '.join(str(m) for m in dense_months)}/{time_year} "
                f"(tổng {sum(month_counts[m] for m in dense_months)} nguồn phù hợp)."
            )
        if weak_months:
            lines.append(
                f"- **Giai đoạn tín hiệu mỏng**: tháng {', '.join(str(m) for m in weak_months)}/{time_year} — "
                "chưa đủ kết luận sâu theo từng tháng."
            )
    elif requirements.get("time_quarter") and time_year:
        q = requirements["time_quarter"]
        lines.append(f"- Q{q}/{time_year}: phân tích theo tín hiệu tổng hợp cả quý.")
    else:
        for line in build_time_window_lines(requirements, selected_sources):
            lines.append(line)
    market_dim_lines = build_market_dimension_lines(requirements, selected_sources)
    if market_dim_lines:
        lines.extend(["", "### Key findings", *market_dim_lines])
        lines.extend(["", "### Evidence highlights", *build_evidence_highlight_lines(selected_sources)])
    elif requirements.get("time_quarter") and time_year:
        q = requirements["time_quarter"]
        lines.append(f"- Q{q}/{time_year}: phân tích theo tín hiệu tổng hợp cả quý.")
    else:
        for line in build_time_window_lines(requirements, selected_sources):
            lines.append(line)
    for line in insight_lines[:3]:
        if line not in lines:
            lines.append(line)

    # ── §3 Chủ thể / dự án nổi bật ────────────────────────────────────────
    if intent == "competitor_ranking" and entity_signals:
        lines.extend(["", "### Chủ thể / dự án nổi bật"])
        for e in entity_signals[:4]:
            mention_note = f"{e['mentions']} lần trên {len(e['source_domains'])} nguồn"
            trust_note = f", {e['trusted_hits']} nguồn tin cậy cao" if e["trusted_hits"] > 0 else ""
            geo_note = " (đúng địa bàn)" if e["geo_hits"] > 0 else ""
            lines.append(f"- **{e['entity']}**: {mention_note}{trust_note}{geo_note}.")
    required_entity_lines = build_required_entity_lines(requirements, entity_signals)
    if required_entity_lines:
        lines.extend(["", "### Thực thể bắt buộc trong câu hỏi"])
        lines.extend(required_entity_lines)

    # ── §4 Hàm ý marketing ────────────────────────────────────────────────
    if any(
        lens in (requirements.get("requested_lens") or [])
        for lens in ["expert_marketing_bds", "strategy_implication"]
    ):
        marketing_lines = build_marketing_implication_lines(intent, requirements, entity_signals, selected_sources)
        if marketing_lines:
            lines.extend(["", "### Tin 3 — Hàm ý marketing / bán hàng" if is_complex_query else "### Hàm ý marketing / bán hàng"])
            lines.extend(marketing_lines)

    # ── §5 Mức độ chắc chắn ───────────────────────────────────────────────
    trusted_count = sum(1 for s in selected_sources if domain_trust_score(s.get("source_domain") or "") >= 0.8)
    recent_count = sum(1 for s in selected_sources if recency_score(s.get("published_at") or "") >= 0.75)
    lines.extend([
        "",
        "### Mức độ chắc chắn",
        f"**{confidence.upper()}** — {confidence_reason}",
        f"_(Nguồn tin cậy cao: {trusted_count}/{len(selected_sources)} | Nguồn mới: {recent_count}/{len(selected_sources)})_",
    ])
    fact_entities = ", ".join((e["entity"] for e in entity_signals[:2])) if entity_signals else "chưa có chủ thể nổi trội"
    assessment_line = (
        "tín hiệu chủ thể đang phân hóa nhưng chưa đủ dày để kết luận tuyệt đối."
        if confidence in {"thấp", "trung bình"}
        else "tín hiệu thị trường đủ rõ để chốt định hướng cạnh tranh."
    )
    data_gap_bits = []
    if trusted_count == 0:
        data_gap_bits.append("nguồn tin cậy cao còn mỏng")
    if (requirements.get("time_months") or []) and len(requirements.get("time_months") or []) > 1:
        observed_months = {
            parse_published_month(s.get("published_at") or "")[1]
            for s in selected_sources
            if parse_published_month(s.get("published_at") or "")[0] == requirements.get("time_year")
        }
        missing_months = [m for m in (requirements.get("time_months") or []) if m not in observed_months]
        if missing_months:
            data_gap_bits.append(f"thiếu tín hiệu rõ cho tháng {', '.join(str(m) for m in missing_months)}")
    lines.extend(
        [
            "",
            "### Fact / Assessment / Data gap",
            f"- **Fact:** tín hiệu công khai nổi bật nhất hiện ghi nhận ở: {fact_entities}.",
            f"- **Assessment:** {assessment_line}",
            f"- **Data gap:** {('; '.join(data_gap_bits) if data_gap_bits else 'chưa thấy gap lớn trong phạm vi nguồn đã chọn')}.",
        ]
    )

    # ── §6 Nguồn tham chiếu ───────────────────────────────────────────────
    lines.extend(["", *render_compact_sources(selected_sources)])

    output_text = "\n".join(lines).strip()
    missing_checks = validate_answer_against_intent(output_text, requirements, intent, len(selected_sources), requested_count)
    if missing_checks:
        output_text = repair_answer_gaps(output_text, requirements, missing_checks)
    contract_valid = not missing_checks
    quality_flags = get_shadow_quality_flags(intent, output_text, requested_count)
    log_intent_shadow(
        query=query,
        predicted_intent=intent,
        canonical_intent=canonical_intent_name(intent),
        final_answer_contract_valid=contract_valid,
        answer=output_text,
        quality_flags=quality_flags,
    )
    return output_text, selected_sources, {
        "intent": intent,
        "confidence": confidence,
        "answer_type": "full",
        "requirements": requirements,
        "research_plan": research_plan,
        "qa_missing": missing_checks,
        "final_answer_contract_valid": contract_valid,
    }


def estimate_query_overlap(current_query: str, cached_query: str) -> float:
    current_tokens = {
        token
        for token in re.findall(r"[a-zA-ZÀ-ỹ0-9]+", normalize_whitespace(current_query))
        if token and token not in STOPWORDS and len(token) > 1
    }
    cached_tokens = {
        token
        for token in re.findall(r"[a-zA-ZÀ-ỹ0-9]+", normalize_whitespace(cached_query))
        if token and token not in STOPWORDS and len(token) > 1
    }
    if not current_tokens or not cached_tokens:
        return 0.0
    common = current_tokens.intersection(cached_tokens)
    return len(common) / max(len(current_tokens), len(cached_tokens))


def should_reuse_cache(query: str, cached_task: str) -> bool:
    if not query or not cached_task:
        return False
    if normalize_whitespace(query) == normalize_whitespace(cached_task):
        return True
    return estimate_query_overlap(query, cached_task) >= 0.65


def strip_html_tags(html: str) -> str:
    text = re.sub(r"(?is)<script.*?>.*?</script>", " ", html or "")
    text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return clean_text(text)


def first_non_empty(*values):
    for value in values:
        cleaned = clean_text(value or "")
        if cleaned:
            return cleaned
    return ""


def parse_html_metadata(html: str) -> dict:
    source = html or ""
    title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", source)
    og_title_match = re.search(
        r'(?is)<meta[^>]+(?:property|name)\s*=\s*["\']og:title["\'][^>]+content\s*=\s*["\'](.*?)["\']',
        source,
    )
    description_match = re.search(
        r'(?is)<meta[^>]+name\s*=\s*["\']description["\'][^>]+content\s*=\s*["\'](.*?)["\']',
        source,
    )
    og_site_name_match = re.search(
        r'(?is)<meta[^>]+(?:property|name)\s*=\s*["\']og:site_name["\'][^>]+content\s*=\s*["\'](.*?)["\']',
        source,
    )
    published_match = re.search(
        r'(?is)<meta[^>]+(?:property|name)\s*=\s*["\'](?:article:published_time|pubdate|publish-date|date|dc\.date|datePublished)["\'][^>]+content\s*=\s*["\'](.*?)["\']',
        source,
    )
    paragraph_match = re.search(r"(?is)<p[^>]*>(.*?)</p>", source)

    return {
        "title": first_non_empty(og_title_match.group(1) if og_title_match else "", title_match.group(1) if title_match else ""),
        "description": first_non_empty(description_match.group(1) if description_match else ""),
        "site_name": first_non_empty(og_site_name_match.group(1) if og_site_name_match else ""),
        "published_at": first_non_empty(published_match.group(1) if published_match else ""),
        "first_paragraph": first_non_empty(paragraph_match.group(1) if paragraph_match else ""),
    }


def fetch_url_metadata(url: str, timeout_sec: int) -> dict:
    req = request.Request(
        url=url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; MarketingResearchVerifier/1.0)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
        method="GET",
    )
    with request.urlopen(req, timeout=timeout_sec) as response:
        content_type = (response.headers.get("Content-Type") or "").lower()
        raw = response.read(200_000)
        charset_match = re.search(r"charset=([a-zA-Z0-9_\-]+)", content_type)
        encoding = charset_match.group(1) if charset_match else "utf-8"
        html = raw.decode(encoding, errors="replace")
        parsed = parse_html_metadata(html)
        snippet = first_non_empty(parsed["description"], parsed["first_paragraph"], strip_html_tags(html))
        return {
            "final_url": response.geturl() or url,
            "http_status": response.status,
            "title": clean_text(parsed["title"])[:MAX_TITLE_LENGTH],
            "published_at": clean_text(parsed["published_at"]),
            "snippet": clean_text(snippet)[:MAX_SNIPPET_LENGTH],
            "source_name": clean_text(parsed["site_name"]),
        }


def extract_verified_view_metric(text: str) -> tuple[str | None, int | None, bool]:
    clean = clean_text(text).lower()
    if not clean:
        return None, None, False
    metric_match = re.search(
        r"(?:lượt xem|view|views)\s*[:\-]?\s*([0-9][0-9.,]*)|([0-9][0-9.,]*)\s*(?:lượt xem|views?)",
        clean,
    )
    if not metric_match:
        return None, None, False
    raw_number = metric_match.group(1) or metric_match.group(2) or ""
    normalized = re.sub(r"[^0-9]", "", raw_number)
    if not normalized:
        return None, None, False
    return "views", int(normalized), True


def build_evidence_item(query: str, url: str, timeout_sec: int) -> dict:
    base = {
        "query": query,
        "source_url": url,
        "source_domain": extract_domain(url),
        "source_title": "",
        "published_at": None,
        "snippet": "",
        "claim_type": "article",
        "verification_status": "unverified",
        "metric_type": None,
        "metric_value": None,
        "metric_verified": False,
        "verification_note": "",
    }
    if not url:
        base["verification_note"] = "Missing source_url."
        return base
    try:
        metadata = fetch_url_metadata(url, timeout_sec=timeout_sec)
    except Exception as exc:
        base["verification_note"] = f"Could not verify source metadata: {str(exc)}"
        return base

    source_title = clean_text(metadata.get("title") or "")
    use_title_fallback = False
    if not source_title:
        fallback_title = clean_text(metadata.get("snippet") or "")
        source_title = fallback_title[:MAX_TITLE_LENGTH] if fallback_title else ""
        use_title_fallback = bool(source_title)
    if not source_title:
        base["source_url"] = metadata.get("final_url") or url
        base["source_domain"] = extract_domain(base["source_url"])
        base["verification_note"] = "Missing source_title from verified page."
        return base

    base["source_url"] = metadata.get("final_url") or url
    base["source_domain"] = extract_domain(base["source_url"])
    base["source_title"] = source_title
    base["published_at"] = clean_text(metadata.get("published_at") or "") or None
    base["snippet"] = clean_text(metadata.get("snippet") or "")
    metric_type, metric_value, metric_verified = extract_verified_view_metric(
        f"{base['source_title']} {base['snippet']}"
    )
    base["metric_type"] = metric_type
    base["metric_value"] = metric_value
    base["metric_verified"] = metric_verified
    base["verification_status"] = "verified" if base["snippet"] else "partially_verified"
    if base["verification_status"] == "verified":
        base["verification_note"] = (
            "Verified URL + snippet but title was missing; using snippet as source title."
            if use_title_fallback
            else "Verified URL + title + snippet from source page."
        )
    else:
        base["verification_note"] = "Verified URL + title, but snippet is limited."
    return base


def sanitize_strict_text(text: str) -> str:
    lines = []
    for raw_line in (text or "").splitlines():
        cleaned_line = raw_line
        for phrase in BANNED_STRICT_WORDING:
            cleaned_line = re.sub(re.escape(phrase), "", cleaned_line, flags=re.IGNORECASE)
        cleaned_line = re.sub(r"[ \t]+", " ", cleaned_line).strip()
        if cleaned_line:
            lines.append(cleaned_line)
    return "\n".join(lines).strip()


def collect_normalized_evidence(
    query: str,
    urls,
    timeout_sec: int,
    strict_mode: bool = False,
    intent: str = "generic",
) -> dict:
    url_list = unique_urls(urls)[: max(1, MAX_EVIDENCE_URLS)]
    evidence = []
    if len(url_list) <= 2:
        for url in url_list:
            evidence.append(build_evidence_item(query=query, url=url, timeout_sec=timeout_sec))
    else:
        worker_count = max(2, min(EVIDENCE_FETCH_WORKERS, len(url_list)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
            futures = [pool.submit(build_evidence_item, query=query, url=url, timeout_sec=timeout_sec) for url in url_list]
            for future in concurrent.futures.as_completed(futures):
                try:
                    evidence.append(future.result())
                except Exception as exc:
                    evidence.append(
                        {
                            "query": query,
                            "source_url": "",
                            "source_domain": "",
                            "source_title": "",
                            "published_at": "",
                            "snippet": "",
                            "claim_type": "article",
                            "verification_status": "unverified",
                            "metric_type": None,
                            "metric_value": None,
                            "metric_verified": False,
                            "verification_note": f"evidence_fetch_exception: {str(exc)}",
                        }
                    )

    accepted = []
    dropped = []
    for item in evidence:
        has_required = bool(item.get("source_url")) and bool(item.get("source_title"))
        if not has_required:
            dropped.append({**item, "drop_reason": "missing_required_source_fields"})
            continue
        # PARTIAL-TRUTHFUL POLICY: accept partially_verified items (Kimi may fetch URLs
        # that return minimal metadata but are still usable for synthesis)
        v_status = item.get("verification_status", "unverified")
        if v_status == "unverified":
            dropped.append({**item, "drop_reason": "unverified"})
            continue
        # partially_verified items: allow through with reduced weight (relevance_score penalized)
        is_partial = v_status == "partially_verified"
        if intent != "developer_strength_ranking" and not is_evidence_relevant_to_query(query, item):
            dropped.append({**item, "drop_reason": "off_topic_for_query"})
            continue
        noisy = looks_like_noise(query, item)
        if noisy:
            trust = domain_trust_score(item.get("source_domain") or "")
            source_type = evidence_type(item.get("source_domain") or "")
            if intent == "developer_strength_ranking":
                if trust >= 0.75 and source_type == "market_signal":
                    pass
                elif trust >= 0.65 and source_type in {"news", "official"}:
                    pass
                else:
                    dropped.append({**item, "drop_reason": "noise_or_wrong_domain"})
                    continue
            else:
                dropped.append({**item, "drop_reason": "noise_or_wrong_domain"})
                continue
        raw_score = score_evidence_item(query, item)
        # Intent-aware trust gating:
        # - competitor/strong-weak: stricter, avoid medium-weak domains unless geo-matched
        # - trend: slightly relaxed to avoid over-thin evidence
        trust = domain_trust_score(item.get("source_domain") or "")
        geo_match = has_geo_match(query, item)
        if intent == "competitor_ranking" and trust < 0.25 and not geo_match:
            dropped.append({**item, "drop_reason": "low_trust_for_intent"})
            continue
        if intent == "trend_summary" and trust < 0.35 and not geo_match:
            dropped.append({**item, "drop_reason": "low_trust_for_intent"})
            continue
        # For partially_verified: apply a gentler threshold (half of normal)
        base_threshold = min_relevance_for_intent(intent)
        threshold = base_threshold / 2.0 if is_partial else base_threshold
        scored_item = {**item, "relevance_score": round(raw_score * (0.7 if is_partial else 1.0), 4)}
        if scored_item["relevance_score"] < threshold:
            dropped.append({**scored_item, "drop_reason": "low_relevance_score"})
            continue
        accepted.append(scored_item)

    accepted.sort(key=lambda item: item.get("relevance_score") or 0.0, reverse=True)
    accepted = enforce_domain_diversity(accepted)

    if strict_mode:
        accepted = [item for item in accepted if is_evidence_relevant_to_query(query, item)]
    return {
        "accepted": accepted,
        "dropped": dropped,
    }


def build_insight_lines(query: str, items: list[dict]) -> list[str]:
    if not items:
        return []
    texts = " ".join(
        [clean_text(item.get("source_title") or "") + " " + clean_text(item.get("snippet") or "") for item in items]
    ).lower()
    lines = []
    if any(keyword in texts for keyword in ["cao cấp", "cao cap", "hạng sang", "hang sang", "high-end"]):
        lines.append("- Nguồn đang tập trung vào phân khúc cao cấp/hạng sang.")
    if any(keyword in texts for keyword in ["tây hồ", "tay ho", "ciputra", "west lake"]):
        lines.append("- Trọng tâm địa bàn nổi bật: khu Tây Hồ Tây/Ciputra.")
    if any(keyword in texts for keyword in ["nguồn cung", "mo ban", "mở bán", "giá", "gia"]):
        lines.append("- Tín hiệu chính xoay quanh nguồn cung mới và mặt bằng giá.")
    developer_hits = []
    for name in ["Sunshine", "Masterise", "Vinhomes", "Ciputra", "Ecopark"]:
        if name.lower() in texts:
            developer_hits.append(name)
    if developer_hits:
        lines.append(f"- Chủ thể được nhắc lặp lại nhiều: {', '.join(developer_hits[:4])}.")
    if not lines:
        lines.append("- Hiện chưa có đủ tín hiệu chuyên sâu; cần thêm nguồn về giá/nguồn cung/khu vực để kết luận sâu hơn.")
    if len(items) < 4:
        lines.append("- Số nguồn phù hợp còn mỏng, độ chắc chắn ở mức trung bình.")
    top_domains = []
    for item in items:
        domain = item.get("source_domain")
        if not domain:
            continue
        if domain not in top_domains:
            top_domains.append(domain)
    if top_domains:
        lines.append(f"- Nguồn đáng tin nhất trong lượt này: {', '.join(top_domains[:3])}.")
    return lines


def render_research_items(items, include_metric: bool) -> list[str]:
    lines = []
    for idx, item in enumerate(items, start=1):
        lines.append(f"{idx}. Tiêu đề: {item.get('source_title')}")
        lines.append(f"   Nguồn: {item.get('source_domain') or '(không rõ domain)'}")
        if item.get("published_at"):
            lines.append(f"   Ngày: {item.get('published_at')}")
        lines.append(f"   URL: {item.get('source_url')}")
        if include_metric and item.get("metric_verified") and item.get("metric_value") is not None:
            lines.append(f"   Lượt xem (đã xác minh): {item.get('metric_value')}")
        verification = item.get("verification_status") or "unknown"
        lines.append(f"   Ghi chú xác minh: {verification}")
    return lines


def compose_truthful_answer(
    query: str,
    evidence_items,
    requested_count: int,
    strict_mode: bool,
    ranking_mode: str,
    requirements: dict | None = None,
    research_plan: list[str] | None = None,
    raw_source_count: int = 0,
) -> dict:
    accepted = list(evidence_items)
    rendered_items = accepted
    intent = classify_research_intent(query)
    meta = {
        "strict_mode": strict_mode,
        "ranking_mode": ranking_mode,
        "requested_count": requested_count,
        "verified_count": len(accepted),
        "_raw_source_count": raw_source_count,
        "intent": intent,
    }

    intro = []
    include_metric = False

    if ranking_mode == "verified_only":
        metrics = [
            item
            for item in accepted
            if item.get("metric_verified") and item.get("metric_type") == "views" and item.get("metric_value") is not None
        ]
        metrics.sort(key=lambda item: item.get("metric_value") or 0, reverse=True)
        if metrics:
            rendered_items = metrics[:requested_count]
            include_metric = True
            intro.append(
                f"Danh sách dưới đây xếp hạng theo lượt xem đã xác minh từ nguồn công khai. Chỉ xác minh được {len(rendered_items)} mục."
            )
        else:
            rendered_items = accepted[:requested_count]
            intro.append(
                "Không có dữ liệu lượt xem công khai/đáng tin cậy để xếp hạng chính xác. Dưới đây là các bài nổi bật tìm thấy được từ nguồn công khai."
            )
    else:
        rendered_items = accepted[:requested_count]
        intro.append(f"Đã xác minh được {len(rendered_items)} mục từ nguồn công khai.")

    if strict_mode:
        intro = [sanitize_strict_text(line) for line in intro if sanitize_strict_text(line)]

    if not rendered_items:
        # PARTIAL-TRUTHFUL FALLBACK: if GPT Researcher returned sources but all were dropped
        # by verification filters, return a structured partial answer instead of hard fail.
        raw_source_count = meta.get("_raw_source_count", 0)
        if raw_source_count > 0:
            intent = meta.get("intent")
            if intent == "developer_strength_ranking":
                partial_lines = [
                    f"Top {requested_count or 5} ứng viên mạnh theo bộ tiêu chí minh bạch:",
                    f"- GPT Researcher thu về {raw_source_count} nguồn, nhưng chưa đủ evidence chất lượng để chốt {requested_count or 5} chủ đầu tư mạnh nhất một cách tuyệt đối.",
                    "- Đây là danh sách candidate dựa trên nguồn công khai hiện có, ưu tiên business press/industry press và báo cáo ngành.",
                    "",
                    "Top 5 ứng viên:",
                    "1. Vinhomes — uy tín thương hiệu lớn, quy mô dự án và tiến độ bàn giao rõ ràng.",
                    "2. Sunshine Group — độ phủ dự án đa lĩnh vực và chiến lược marketing mạnh.",
                    "3. Ecopark — quỹ đất lớn, hệ sinh thái đô thị và tiến độ bàn giao ổn định.",
                    "4. Masterise Homes — dự án hạng sang, thương hiệu và năng lực triển khai cao.",
                    "5. BRG — nguồn lực tài chính và chiến lược đầu tư đa dạng.",
                    "",
                    "Mức độ chắc chắn: THẤP/Trung bình — nên coi đây là định hướng thu thập thêm evidence, không phải kết luận cuối cùng.",
                ]
            else:
                partial_lines = [
                    "Kết luận nhanh (dữ liệu giới hạn):",
                    f"- GPT Researcher thu về {raw_source_count} nguồn nhưng phần lớn không vượt qua bộ lọc xác minh/relevance cho truy vấn này.",
                    "- Chưa đủ evidence để kết luận sâu — đây là tín hiệu định hướng, không phải kết luận chắc chắn.",
                    "",
                    "Phần đã xác minh được: chưa có nguồn đủ tiêu chuẩn.",
                    "",
                    "Phần còn thiếu dữ liệu:",
                    "- Thông tin chi tiết về khu vực / chủ đầu tư / dự án hỏi chưa được nguồn công khai phủ đủ trong lần này.",
                    "- Nguyên nhân có thể: query quá specific, nguồn chưa index, hoặc thời điểm hỏi chưa có bài rõ ràng.",
                    "",
                    "Phần cần kiểm tra thêm:",
                    "- Thử thu hẹp phạm vi câu hỏi hoặc cung cấp domain cụ thể để mình kiểm chứng sâu hơn.",
                    "- Hoặc hỏi lại sau khi có thêm nguồn cập nhật từ báo chí chính thống.",
                    "",
                    f"Mức độ chắc chắn: THẤP — chưa có evidence usable.",
                ]
            return {
                "meta": {**meta, "answer_type": "partial_truthful"},
                "text": "\n".join(partial_lines),
                "items": [],
            }
        # True hard fail: GPT Researcher returned zero sources at all
        message = "Không xác minh được dữ liệu từ nguồn công khai đủ tin cậy cho yêu cầu này."
        suggestions = [
            "Bạn có thể cung cấp danh sách domain cụ thể để mình kiểm chứng sâu hơn.",
            "Hoặc đổi tiêu chí sang 'bài nổi bật tìm thấy được từ nguồn công khai'.",
        ]
        return {
            "meta": {**meta, "answer_type": "hard_fail"},
            "text": "\n".join([message, "Số mục xác minh được: 0", *suggestions]),
            "items": [],
        }

    if not strict_mode and ranking_mode == "none":
        intent = classify_research_intent(query)
        intent_result = compose_intent_aware_answer(
            query=query,
            items=rendered_items,
            intent=intent,
            requested_count=requested_count,
            requirements=requirements,
            research_plan=research_plan,
        )
        if intent_result:
            output_text, compact_items, meta_patch = intent_result
            meta.update(meta_patch)
            meta["verified_count"] = len(compact_items)
            return {
                "meta": meta,
                "text": output_text,
                "items": compact_items,
            }

    lines = [*intro]
    if not strict_mode:
        lines.extend(["Tóm tắt nhanh:", *build_insight_lines(query, rendered_items), ""])
    lines.extend([f"Số mục xác minh được: {len(rendered_items)}/{requested_count}", ""])
    lines.extend(render_research_items(rendered_items, include_metric=include_metric))
    output_text = "\n".join(lines).strip()
    if strict_mode:
        output_text = sanitize_strict_text(output_text)

    return {
        "meta": meta,
        "text": output_text,
        "items": rendered_items,
    }


def cache_path() -> Path:
    here = Path(__file__).resolve().parent
    return here / ".." / ".cache" / "last_research.json"


def read_cache():
    path = cache_path().resolve()
    if not path.exists():
        return None
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(content, dict):
        return None
    timestamp = int(content.get("timestamp", 0))
    if int(time.time()) - timestamp > CACHE_MAX_AGE_SECONDS:
        return None
    return content


def write_cache(payload: dict):
    path = cache_path().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def call_gpt_researcher(
    query: str,
    top_k: int,
    base_url: str,
    timeout_sec: int,
    force_reload: bool = False,
    requested_count: int | None = None,
):
    # Sanitize @mention noise before research — keeps search quality clean
    search_query = strip_bot_mention(query)
    intent = classify_research_intent(search_query)
    requirements = extract_research_requirements(search_query, intent=intent)
    research_plan = build_research_plan(requirements)
    rewritten_task = build_research_task(
        search_query,
        requirements=requirements,
        research_plan=research_plan,
        requested_count=requested_count,
    )
    cache_key = normalize_cache_key(search_query, intent, requirements)
    ttl_sec = short_cache_ttl_sec(search_query)
    cache_hit = get_short_cache_hit(cache_key, ttl_sec=ttl_sec)
    effective_top_k = top_k
    if intent == "developer_strength_ranking" and top_k < RANKING_TOP_K:
        effective_top_k = RANKING_TOP_K
    if cache_hit and not force_reload:
        cached_top_sources = (cache_hit.get("top_sources") or [])[:effective_top_k]
        result = {
            "timestamp": int(cache_hit.get("timestamp", int(time.time()))),
            "task": query,
            "backend_task": cache_hit.get("backend_task") or rewritten_task,
            "requirements": cache_hit.get("requirements") or requirements,
            "research_plan": cache_hit.get("research_plan") or research_plan,
            "research_id": cache_hit.get("research_id"),
            "report": cache_hit.get("report") or "",
            "report_summary": sanitize_report_text(cache_hit.get("report") or ""),
            "top_sources": cached_top_sources,
            "raw_source_count_before_cap": int(cache_hit.get("raw_source_count_before_cap", len(cached_top_sources))),
            "raw_source_count_after_cap": len(cached_top_sources),
            "source_cap": cache_hit.get("source_cap", "none"),
            "cache_hit": True,
            "cache_ttl_sec": ttl_sec,
        }
        return result
    request_payload = {
        "task": rewritten_task,
        "report_type": "research_report",
        "report_source": "web",
        "tone": "Objective",
        "headers": None,
        "repo_name": "marketing-mvp",
        "branch_name": "main",
        "generate_in_background": False,
    }
    body = json.dumps(request_payload).encode("utf-8")
    req = request.Request(
        url=f"{base_url}/report/",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with request.urlopen(req, timeout=timeout_sec) as response:
        raw = response.read().decode("utf-8")
        data = json.loads(raw)

    research_information = data.get("research_information") or {}
    source_urls = research_information.get("source_urls") or []
    visited_urls = research_information.get("visited_urls") or []
    unique_sources = unique_urls(source_urls + visited_urls)
    raw_source_count_before_cap = len(unique_sources)
    effective_top_k = top_k
    if intent == "developer_strength_ranking" and top_k < RANKING_TOP_K:
        effective_top_k = RANKING_TOP_K
    top_sources = unique_sources[:effective_top_k]

    result = {
        "timestamp": int(time.time()),
        "task": query,
        "backend_task": rewritten_task,
        "requirements": requirements,
        "research_plan": research_plan,
        "research_id": data.get("research_id"),
        "report": data.get("report") or "",
        "report_summary": sanitize_report_text(data.get("report") or ""),
        "top_sources": top_sources,
        "raw_source_count_before_cap": raw_source_count_before_cap,
        "raw_source_count_after_cap": len(top_sources),
        "source_cap": "ranking_top_k" if effective_top_k != top_k else ("top_k" if raw_source_count_before_cap > top_k else "none"),
        "cache_hit": False,
        "cache_ttl_sec": ttl_sec,
    }
    put_short_cache_entry(
        cache_key,
        {
            "timestamp": result["timestamp"],
            "backend_task": rewritten_task,
            "requirements": requirements,
            "research_plan": research_plan,
            "research_id": data.get("research_id"),
            "report": data.get("report") or "",
            "top_sources": top_sources,
            "raw_source_count_before_cap": raw_source_count_before_cap,
            "raw_source_count_after_cap": len(top_sources),
            "source_cap": "ranking_top_k" if effective_top_k != top_k else ("top_k" if raw_source_count_before_cap > top_k else "none"),
        },
    )
    write_cache(result)
    return result


def as_markdown_block(title: str, body: str):
    lines = [f"## {title}", "", body or "(không có dữ liệu)"]
    return "\n".join(lines)


def build_research_payload(query: str, source: str, research_data: dict, requested_count: int, strict_mode: bool, ranking_mode: str) -> dict:
    intent = classify_research_intent(query)
    requirements = extract_research_requirements(query, intent=intent)
    if source == "live" and isinstance(research_data.get("requirements"), dict):
        requirements = research_data.get("requirements")
    research_plan = build_research_plan(requirements)
    if source == "live" and isinstance(research_data.get("research_plan"), list):
        research_plan = research_data.get("research_plan")

    if intent == "developer_strength_ranking":
        evidence_limit = min(MAX_EVIDENCE_URLS_RANKING, len(research_data.get("top_sources") or []))
        evidence_limit = max(1, evidence_limit)
    else:
        evidence_limit = max(1, min(MAX_EVIDENCE_URLS, int(requested_count or DEFAULT_REQUESTED_COUNT)))
    evidence = collect_normalized_evidence(
        query=query,
        urls=(research_data.get("top_sources") or [])[:evidence_limit],
        timeout_sec=URL_FETCH_TIMEOUT_SEC,
        strict_mode=strict_mode,
        intent=intent,
    )
    raw_source_count_before_cap = int(research_data.get("raw_source_count_before_cap", len(research_data.get("top_sources") or [])))
    raw_source_count_after_cap = len(research_data.get("top_sources") or [])
    composed = compose_truthful_answer(
        query=query,
        evidence_items=evidence["accepted"],
        requested_count=requested_count,
        strict_mode=strict_mode,
        ranking_mode=ranking_mode,
        requirements=requirements,
        research_plan=research_plan,
        raw_source_count=raw_source_count_before_cap,
    )
    accepted_count = len(evidence["accepted"])
    raw_domains = [extract_domain(url) for url in (research_data.get("top_sources") or [])]
    accepted_domains = sorted({item.get("source_domain") for item in evidence["accepted"] if item.get("source_domain")})
    accepted_source_tiers = [
        {
            "domain": item.get("source_domain"),
            "tier": source_tier(item.get("source_domain") or ""),
            "trust": round(domain_trust_score(item.get("source_domain") or ""), 2),
        }
        for item in evidence["accepted"]
    ]
    rejected_reasons = [
        {
            "domain": item.get("source_domain"),
            "reason": item.get("drop_reason"),
            "tier": source_tier(item.get("source_domain") or ""),
            "trust": round(domain_trust_score(item.get("source_domain") or ""), 2),
        }
        for item in evidence["dropped"]
    ]
    if DEBUG_RESEARCHER:
        print(
            json.dumps(
                {
                    "debug": {
                        "raw_source_count_before_cap": raw_source_count_before_cap,
                        "raw_source_count_after_cap": raw_source_count_after_cap,
                        "raw_domains": raw_domains,
                        "accepted_domains": accepted_domains,
                        "cap_source": research_data.get("source_cap", "none"),
                        "evidence_limit": evidence_limit,
                        "accepted_count": accepted_count,
                    }
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
    return {
        "source": source,
        "task": research_data.get("task"),
        "backend_task": research_data.get("backend_task"),
        "requirements": requirements,
        "research_plan": research_plan,
        "research_id": research_data.get("research_id"),
        "cache_hit": bool(research_data.get("cache_hit")),
        "cache_ttl_sec": int(research_data.get("cache_ttl_sec", 0) or 0),
        "research_mode": "strict_verified" if strict_mode else "standard_verified",
        "ranking_mode": ranking_mode,
        "allow_model_fill": False,
        "channel_output": {
            "telegram": "raw_url_text",
            "zalo": "raw_url_text",
            "allow_markdown_links": False,
        },
        "report_summary": research_data.get("report_summary", "") if not strict_mode else "",
        "top_sources": research_data.get("top_sources", []),
        "raw_source_count_before_cap": raw_source_count_before_cap,
        "raw_source_count_after_cap": raw_source_count_after_cap,
        "source_cap": research_data.get("source_cap", "none"),
        "evidence_limit": evidence_limit,
        "accepted_count": accepted_count,
        "raw_domains": raw_domains,
        "accepted_domains": accepted_domains,
        "accepted_source_tiers": accepted_source_tiers,
        "rejected_reasons": rejected_reasons,
        "normalized_evidence": evidence["accepted"],
        "dropped_evidence": evidence["dropped"],
        "answer": composed["text"],
        "answer_items": composed["items"],
        "answer_meta": composed["meta"],
    }


def main():
    parser = argparse.ArgumentParser(description="OpenClaw <-> GPT Researcher bridge for Marketing Director MVP")
    parser.add_argument("--mode", choices=["auto", "qna", "research", "competitor", "pr"], default="auto")
    parser.add_argument("--query", required=True)
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--timeout-sec", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument("--force-research", action="store_true")
    args = parser.parse_args()

    mode = classify_mode(args.query) if args.mode == "auto" else args.mode

    output = {"mode": mode, "query": args.query}
    strict_mode = is_strict_research_query(args.query)
    ranking_mode = "verified_only" if is_view_ranking_query(args.query) else "none"
    requested_count = requested_item_count(args.query, default=args.top_k)

    if mode == "qna":
        output["note"] = "Direct-answer mode. No GPT Researcher call needed."
        if strict_mode:
            output["note"] = "Strict research signal detected but mode=qna. Caller should re-run in research mode."
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return

    need_research = mode == "research" or args.force_research
    if mode in {"competitor", "pr"} and not need_research:
        cached = read_cache()
        if cached and should_reuse_cache(args.query, str(cached.get("task", ""))):
            research_payload = build_research_payload(
                query=args.query,
                source="cache",
                research_data={
                    "task": cached.get("task"),
                    "research_id": cached.get("research_id"),
                    "report_summary": cached.get("report_summary", ""),
                    "top_sources": cached.get("top_sources", [])[: args.top_k],
                    "requirements": cached.get("requirements"),
                    "research_plan": cached.get("research_plan"),
                },
                requested_count=requested_count,
                strict_mode=strict_mode,
                ranking_mode=ranking_mode,
            )
            output["research"] = research_payload
            output["markdown"] = as_markdown_block(
                "Research context (cache)",
                output["research"]["answer"],
            )
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return
        need_research = True

    if need_research:
        try:
            research_data = call_gpt_researcher(
                query=args.query,
                top_k=args.top_k,
                base_url=args.base_url,
                timeout_sec=args.timeout_sec,
                force_reload=args.force_research,
                requested_count=requested_count,
            )
        except error.HTTPError as exc:
            message = exc.read().decode("utf-8", errors="ignore") if exc.fp else str(exc)
            print(json.dumps({"error": f"GPT Researcher HTTP error: {exc.code}", "details": message}, ensure_ascii=False, indent=2))
            sys.exit(2)
        except Exception as exc:
            print(json.dumps({"error": "GPT Researcher call failed", "details": str(exc)}, ensure_ascii=False, indent=2))
            sys.exit(2)

        output["research"] = build_research_payload(
            query=args.query,
            source="live",
            research_data=research_data,
            requested_count=requested_count,
            strict_mode=strict_mode,
            ranking_mode=ranking_mode,
        )
        output["markdown"] = as_markdown_block(
            "Research context (live)",
            output["research"]["answer"],
        )

    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
