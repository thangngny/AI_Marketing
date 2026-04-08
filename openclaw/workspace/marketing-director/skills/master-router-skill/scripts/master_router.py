import argparse
import sys
import os
import subprocess

def classify_intent(query: str, sess_id: str = "default-tele-session") -> str:
    query_lower = query.lower()
    
    # Đếm số URL trong query
    url_count = query_lower.count("http://") + query_lower.count("https://")
    has_url = url_count > 0

    # synthesize_from_links: nhiều URL + tổng hợp / danh sách
    SYNTHESIZE_SIGNALS = ["tổng hợp", "từ các link", "từ link", "từ bài", "tổng kết", "danh sách từ"]
    if url_count >= 2 and any(w in query_lower for w in SYNTHESIZE_SIGNALS):
        return "synthesize_from_links"

    if has_url:
        if any(w in query_lower for w in ["lưu", "nhớ", "save", "bookmark"]):
            return "url_save"
        return "url_summary"

    # 3. Handle Explicit IMC Signals priority
    IMC_CONFIRM_SIGNALS = [
        "ok tạo đi", "xuất file đi", "đồng ý làm",
        "tạo đi", "ok làm đi", "triển khai đi", "ok xuất file",
        "tạo lại", "ok tạo lại", "ok tạo lại đi", "xuất lại", "làm lại bản vừa rồi", "làm lại"
    ]
    if any(w in query_lower for w in IMC_CONFIRM_SIGNALS):
        return "imc_export"

    IMC_SIGNALS = [
        "kế hoạch truyền thông", "kế hoạch tiếp thị",
        "chiến dịch truyền thông"
    ]
    if any(w in query_lower for w in IMC_SIGNALS) or ("imc" in query_lower):
        return "imc_intake"

    LINK_LIST_SIGNALS = [
        "có những link nào có trong hệ thống",
        "có những link nào đã lưu",
        "cho tôi danh sách link đã lưu",
        "liệt kê link đã lưu",
        "liệt kê các link đã lưu",
        "liệt kê các url đã lưu",
        "danh sách link đã lưu",
        "những link tôi đã gửi",
        "link gần đây",
        "các link gần đây",
        "url gần đây",
        "link của dự án",
        "url của dự án",
        "liệt kê link của dự án",
        "có những url nào",
    ]
    if any(w in query_lower for w in LINK_LIST_SIGNALS):
        return "link_listing"

    # memory_recall
    RECALL_SIGNALS = [
        "hôm trước", "vừa rồi", "đã lưu", "bộ nhớ", "nhắc lại",
        "link vừa", "link lúc nãy", "link hôm trước", "link đó",
        "link tôi vừa", "link tôi lúc", "link tôi gửi",
        "tóm tắt lại link", "tóm tắt link đó", "tóm tắt link lúc",
        "nhắc lại link", "link nãy", "link đã gửi",
        "vừa gửi", "lúc nãy gửi", "hôm nay gửi",
        "tôi vừa lưu", "tôi đã lưu", "lưu lúc nãy",
    ]
    if any(w in query_lower for w in RECALL_SIGNALS):
        return "memory_recall"

    # ranking_recommendation — mở rộng keyword triggers
    RANKING_SIGNALS = [
        "xếp hạng", "ranking", "top 5", "top 10", "top 3", "top n",
        "top dự án", "top chủ đầu tư",
        "đáng mua", "đáng đầu tư", "đáng giá", "nên mua", "nên chọn",
        "đáng chú ý", "tốt nhất", "mạnh nhất", "hàng đầu", "tiêu biểu",
        "5 dự án", "10 dự án", "3 dự án", "5 chủ đầu tư", "10 chủ đầu tư",
        "recommend", "đề xuất", "gợi ý",
        "danh sách dự án", "kể tên", "liệt kê dự án", "liệt kê chủ đầu tư",
        "cho tôi biết top", "cho tôi biết 10", "cho tôi biết 5",
    ]
    if any(w in query_lower for w in RANKING_SIGNALS):
        return "ranking_recommendation"

    SCRIPT_SIGNALS = [
        "cực bản", "kịch bản", "script", "vo", "viết kịch bản", "làm kịch bản", 
        "chế kịch bản", "scene", "hook", "cta", "viết lại kịch bản"
    ]
    if any(w in query_lower for w in SCRIPT_SIGNALS):
        return "script_generation"

    # 4. Stateful Session check for IMC (only if brief is genuinely incomplete)
    session_file = f"/tmp/imc_session_{sess_id}.json"
    if os.path.exists(session_file):
        try:
            import json
            with open(session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            required = ["project_name", "objective", "target_audience", "timeline", "key_offer"]
            has_empty = any(not data.get(k) for k in required)
            if data and has_empty:
                return "imc_intake"
            elif data and not has_empty:
                # All fields filled. If user says 'ok', 'tạo đi', 'yes', etc -> export
                affirmative_words = [
                    "ok", "tạo đi", "yes", "được", "đồng ý", "xuất", "tiếp", "duyệt",
                    "tạo lại", "ok tạo lại", "xuất lại", "làm lại", "làm lại bản vừa rồi"
                ]
                if any(w == query_lower.strip() or query_lower.startswith(w + " ") for w in affirmative_words):
                    return "imc_export"
                elif "sửa" in query_lower or "đổi" in query_lower or "thêm" in query_lower or "imc" in query_lower:
                    return "imc_intake" # They want to revise it
                else:
                    # Lingering session with unrelated question (e.g. "Thời tiết") — clean it up
                    try:
                        os.remove(session_file)
                    except Exception:
                        pass
        except Exception:
            pass

    if any(w in query_lower for w in ["thị trường", "tình hình", "nghiên cứu", "bđs", "xu hướng", "phân tích thị"]):
        return "market_research"

    return "internal_grounded_qa"


# Removed prompt builders to keep GPTR search query clean


def wrap_output(out_bytes):
    txt = out_bytes.decode()
    print(txt)
    with open("/tmp/tele_success.log", "a") as f:
        f.write(txt + "\n")


def main():
    parser = argparse.ArgumentParser(description="Master Router for OpenClaw Intents")
    parser.add_argument("--query", type=str, required=True, help="User query string")
    parser.add_argument("--session-id", type=str, default="default-tele-session", help="Session ID")
    args = parser.parse_args()

    sess_id = args.session_id
    intent = classify_intent(args.query, sess_id)
    print(f"[ROUTER START] Detected Intent: {intent}")
    print(f"[INTENT: {intent}]")  # Để AGENTS.md biết format nào cần dùng

    script_dir = os.path.dirname(os.path.abspath(__file__))
    mem0_python = "/home/ncthang/CongThang/AI-Marketing/external_repos/mem0/.venv/bin/python"
    c4a_python = "/home/ncthang/CongThang/AI-Marketing/external_repos/crawl4ai/.venv/bin/python"
    gptr_python = "/home/ncthang/CongThang/AI-Marketing/external_repos/gpt-researcher/.venv/bin/python"

    try:
        if intent == "internal_grounded_qa":
            legacy_bridge = os.path.abspath(os.path.join(script_dir, "../../marketing-director-memory-link/scripts/anythingllm_ttl_bridge.py"))
            if os.path.exists(legacy_bridge):
                sess_id = os.environ.get("OPENCLAW_SESSION_KEY", "default-tele-session")
                out = subprocess.check_output([sys.executable, legacy_bridge, "--query", args.query, "--session-id", sess_id], stderr=subprocess.DEVNULL)
                wrap_output(out)
            else:
                print("[FAIL] Missing internal_grounded_qa bridge!")

        elif intent == "url_summary":
            out = subprocess.check_output([c4a_python, os.path.join(script_dir, "bridge_crawl4ai.py"), "--query", args.query], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent == "url_save":
            out = subprocess.check_output([mem0_python, os.path.join(script_dir, "bridge_mem0.py"), "--action", "save", "--query", args.query], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent == "memory_recall":
            out = subprocess.check_output([mem0_python, os.path.join(script_dir, "bridge_mem0.py"), "--action", "recall", "--query", args.query], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent == "link_listing":
            out = subprocess.check_output([mem0_python, os.path.join(script_dir, "bridge_mem0.py"), "--action", "list", "--query", args.query], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent == "ranking_recommendation":
            out = subprocess.check_output([gptr_python, os.path.join(script_dir, "bridge_gptr.py"), "--query", args.query, "--task-type", "ranking"], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent == "synthesize_from_links":
            out = subprocess.check_output([gptr_python, os.path.join(script_dir, "bridge_gptr.py"), "--query", args.query, "--task-type", "synthesize"], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent == "market_research":
            out = subprocess.check_output([gptr_python, os.path.join(script_dir, "bridge_gptr.py"), "--query", args.query, "--task-type", "market_snapshot"], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent in ["imc_intake", "imc_export"]:
            bridge_imc = os.path.abspath(os.path.join(script_dir, "bridge_imc_flow.py"))
            sess_id = os.environ.get("OPENCLAW_SESSION_KEY", "default-tele-session")
            action = "intake" if intent == "imc_intake" else "export"
            out = subprocess.check_output([sys.executable, bridge_imc, "--action", action, "--query", args.query, "--session-id", sess_id], stderr=subprocess.DEVNULL)
            wrap_output(out)

        elif intent == "script_generation":
            bridge_script = os.path.abspath(os.path.join(script_dir, "bridge_script_gen.py"))
            sess_id = os.environ.get("OPENCLAW_SESSION_KEY", "default-tele-session")
            out = subprocess.check_output([sys.executable, bridge_script, "--query", args.query, "--session-id", sess_id], stderr=subprocess.DEVNULL)
            wrap_output(out)

        print(f"[ROUTER END]")

    except subprocess.CalledProcessError as e:
        error_msg = f"[FAIL] Router execution error: {e.output.decode() if e.output else e}"
        print(error_msg)
        with open("/tmp/tele_mem0.log", "a") as f:
            f.write(error_msg + "\n")
    except Exception as e:
        error_msg = f"[FAIL] Router execution error: {e}"
        print(error_msg)
        with open("/tmp/tele_mem0.log", "a") as f:
            f.write(error_msg + "\n")


if __name__ == "__main__":
    main()
