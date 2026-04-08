import sys
import argparse
import asyncio
import os
import json
import urllib.request
import glob
from dotenv import load_dotenv



# Load env variables for LLM
env_path = "/home/ncthang/CongThang/AI-Marketing/anything-llm/server/.env"
load_dotenv(env_path)

# Safeguard the Gemini key into GOOGLE_API_KEY
if "GEMINI_API_KEY" in os.environ and "GOOGLE_API_KEY" not in os.environ:
    os.environ["GOOGLE_API_KEY"] = os.environ.get("GEMINI_API_KEY")

# 1. Clean up confusing or deprecated keys
to_remove = ["OPENAI_API_KEY", "OPENAI_BASE_URL", "PROVIDER", "LLM_PROVIDER", "FAST_LLM_MODEL", "SMART_LLM_MODEL", "GEMINI_API_KEY", "EMBEDDING_PROVIDER"]
for key in to_remove:
    if key in os.environ:
        del os.environ[key]

# 3. Explicitly set FAST_LLM and SMART_LLM via the newest standard
os.environ["FAST_LLM"] = "google_genai:gemini-2.5-flash"
os.environ["SMART_LLM"] = "google_genai:gemini-2.5-flash"
os.environ["STRATEGIC_LLM"] = "google_genai:gemini-2.5-flash"
os.environ["EMBEDDING"] = "google_genai:models/gemini-embedding-2-preview"
os.environ["RETRIEVER"] = "duckduckgo"

# 4. Removed Debug statements to ensure stdout is clean.
GENERIC_FALLBACK = "Chưa đủ dữ liệu để trả lời chính xác. Vui lòng thử lại sau."

def _log_gptr(message: str):
    try:
        with open("/tmp/tele_gptr.log", "a", encoding="utf-8") as f:
            f.write(str(message).strip() + "\n")
    except Exception:
        pass

def _extract_cached_markdown(payload: dict) -> str:
    if not isinstance(payload, dict):
        return ""
    parsed = payload.get("parsed")
    if isinstance(parsed, dict):
        md = parsed.get("markdown")
        if isinstance(md, str) and md.strip():
            return md.strip()
    md = payload.get("markdown")
    if isinstance(md, str) and md.strip():
        return md.strip()
    return ""

def _fallback_from_local_cache(query: str) -> str:
    """Best-effort fallback from local GPTR cache files when live research fails."""
    try:
        base = "/home/ncthang/CongThang/AI-Marketing/openclaw/workspace/marketing-director/skills/marketing-director-gptr-bridge/scripts"
        files = sorted(glob.glob(os.path.join(base, "q*.json")))
        if not files:
            return ""

        q = (query or "").lower()
        tokens = [t for t in q.replace("-", " ").split() if len(t) >= 4]
        best_score = -1
        best_markdown = ""

        for fp in files:
            try:
                data = json.load(open(fp, "r", encoding="utf-8"))
            except Exception:
                continue
            context_text = ""
            if isinstance(data, dict):
                context_text = f"{data.get('query', '')}"
                parsed = data.get("parsed")
                if isinstance(parsed, dict):
                    context_text += " " + str(parsed.get("query", ""))
            context_lower = context_text.lower()
            score = sum(1 for t in tokens if t in context_lower)
            md = _extract_cached_markdown(data)
            if md and score > best_score:
                best_score = score
                best_markdown = md

        # Require some relevance overlap to avoid random cached answer.
        if best_score >= 2 and best_markdown:
            return _clean_answer(best_markdown)
    except Exception as e:
        _log_gptr(f"[CACHE FALLBACK ERROR] {e}")
    return ""

def summarize_report(report: str, query: str, task_type: str) -> str:
    """Use Gemini API to rewrite the English GPTR report into concise Vietnamese formatted text."""
    import urllib.request, json, os
    api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not api_key: return "Thiếu API Key để xử lý format."
    
    if task_type == "ranking":
        instruction = (
            "TRẢ LỜI CỰC NGẮN BẰNG TIẾNG VIỆT THEO FORMAT BẮT BUỘC SAU:\n"
            "1. Viết 1-2 dòng kết luận ngắn gọn.\n"
            "2. Xếp hạng danh sách Top N (mỗi mục CHỈ viết 1 dòng rất ngắn gọn lý do).\n"
            "3. 1 dòng cuối cùng trích nguồn.\n"
            "Nếu report thiếu danh sách rõ ràng, vẫn phải đề xuất shortlist tốt nhất theo bằng chứng hiện có.\n"
            "CẤM SAO CHÉP ESSAY BẰNG TIẾNG ANH. CẤM CÂU NỆ. Đi thẳng vào vấn đề."
        )
    elif task_type == "synthesize":
        instruction = "Chuyển Báo cáo tiếng Anh bên dưới thành 1 danh sách bullet points ngắn gọn bằng Tiếng Việt. Cấm viết essay."
    else:
        instruction = "Tóm tắt các ý chính từ report tiếng Anh bên dưới thành 3-4 đoạn ngắn gọn, súc tích bằng tiếng Việt. Cắt bỏ rườm rà."

    prompt = f"Câu hỏi của User: {query}\n\n[CHỈ THỊ CẤP CAO]\n{instruction}\n\n--- RAW REPORT CẦN TÓM TẮT ---\n{report}"
    
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    req_body = {"contents": [{"parts": [{"text": prompt}]}]}
    req = urllib.request.Request(url, data=json.dumps(req_body).encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read())
            return res["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        return ""

def _clean_answer(text: str) -> str:
    if not text:
        return ""
    lines = []
    for line in str(text).splitlines():
        s = line.strip()
        if not s:
            continue
        # Hide technical noise from user-facing output
        low = s.lower()
        if "requestsdependencywarning" in low:
            continue
        if s.startswith("[FAIL]") or s.startswith("Traceback"):
            continue
        lines.append(s)
    return "\n".join(lines).strip()

def _direct_fallback_answer(query: str, task_type: str) -> str:
    api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
    if not api_key:
        local = _fallback_from_local_cache(query)
        return local if local else GENERIC_FALLBACK
    if task_type == "ranking":
        instruction = (
            "Trả lời bằng tiếng Việt, ngắn gọn, có danh sách Top rõ ràng.\n"
            "Format: 1 câu kết luận + danh sách top (mỗi mục 1 dòng) + 1 dòng nguồn."
        )
    else:
        instruction = (
            "Tóm tắt ngắn gọn 3-4 ý chính bằng tiếng Việt, không dài dòng, có 1 dòng nguồn."
        )
    prompt = f"{instruction}\n\nYêu cầu người dùng: {query}"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    body = {"contents": [{"parts": [{"text": prompt}]}]}
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.loads(r.read())
            txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            cleaned = _clean_answer(txt)
            if cleaned:
                return cleaned
    except Exception as e:
        _log_gptr(f"[DIRECT FALLBACK ERROR] query={query} err={e}")
    local = _fallback_from_local_cache(query)
    return local if local else GENERIC_FALLBACK

async def _run_gptr_once(search_query: str, report_type: str) -> str:
    from gpt_researcher import GPTResearcher
    researcher = GPTResearcher(query=search_query, report_type=report_type)
    await researcher.conduct_research()
    return await researcher.write_report()

async def run_research(query: str, task_type: str):
    try:
        import sys

        if task_type == "ranking":
            report_type = "research_report"
            search_query = query
        elif task_type == "synthesize":
            report_type = "research_report"
            search_query = query
        else:
            report_type = "research_report"
            search_query = query

        # Suppress GPTR noisy stdout while running the heavy research phase.
        original_stdout = sys.stdout
        with open(os.devnull, 'w') as devnull:
            sys.stdout = devnull
            try:
                timeout_sec = 70 if task_type == "ranking" else 55
                report = await asyncio.wait_for(_run_gptr_once(search_query, report_type), timeout=timeout_sec)
            finally:
                sys.stdout = original_stdout

        output = _clean_answer(summarize_report(report, query, task_type))
        if output:
            print(output)
        else:
            print(_direct_fallback_answer(query, task_type))

    except asyncio.TimeoutError:
        _log_gptr(f"[GPTR TIMEOUT] task={task_type} query={query}")
        print(_direct_fallback_answer(query, task_type))
    except Exception as e:
        _log_gptr(f"[GPTR EXCEPTION] task={task_type} query={query} err={e}")
        print(_direct_fallback_answer(query, task_type))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", type=str, required=True)
    parser.add_argument("--task-type", type=str, default="market_snapshot",
                        choices=["ranking", "synthesize", "market_snapshot"],
                        help="Task type để chọn output format")
    args = parser.parse_args()
    asyncio.run(run_research(args.query, args.task_type))


if __name__ == "__main__":
    main()
