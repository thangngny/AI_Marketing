#!/usr/bin/env python3
import argparse
import json
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
import time
import re

DEFAULT_ANYTHING_DB = Path("/home/ncthang/CongThang/AI-Marketing/anything-llm/server/storage/anythingllm.db")
DEFAULT_WORKSPACE_SLUG = "marketing-test"
DEFAULT_BASE_URL = "http://127.0.0.1:3001"
TIMEOUT_SECONDS = 120
CACHE_DIR = Path("/tmp/script_ctx_cache")

def _read_api_key(db_path: Path) -> str:
    if not db_path.exists():
        raise RuntimeError(f"AnythingLLM DB not found: {db_path}")
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("select secret from api_keys order by id desc limit 1").fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        raise RuntimeError("No AnythingLLM API key found in api_keys table")
    return str(row[0]).strip()

def _cache_path(session_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", session_id or "script-default")
    return CACHE_DIR / f"{safe}.txt"

def _read_last_script(session_id: str) -> str:
    p = _cache_path(session_id)
    if p.exists():
        try:
            return p.read_text(encoding="utf-8")
        except Exception:
            return ""
    return ""

def _save_last_script(session_id: str, content: str):
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(session_id).write_text(content, encoding="utf-8")
    except Exception:
        pass

def _build_user_message(query: str, session_id: str) -> str:
    q = (query or "").strip()
    q_lower = q.lower()
    prev_script = _read_last_script(session_id)

    continuity_hints = (
        "\n[QUY TẮC CONTINUITY]\n"
        "- Nếu user yêu cầu 'viết lại/tóm tắt' thì ưu tiên dùng ngữ cảnh kịch bản gần nhất trong session.\n"
        "- Không hỏi ngược người dùng nếu đã có đủ ngữ cảnh để tạo output hữu ích.\n"
        "- Nếu thiếu ngữ cảnh hoàn toàn thì mới hỏi thêm thông tin.\n"
        "- Luôn giữ format Hook / Scene / CTA khi user yêu cầu viết kịch bản.\n"
    )

    if any(k in q_lower for k in ["viết lại kịch bản", "viết lại", "ngắn gọn hơn", "tóm tắt cái kịch bản", "tóm tắt kịch bản"]):
        if prev_script:
            return (
                f"{continuity_hints}\n"
                f"Yêu cầu người dùng: {q}\n\n"
                f"[KỊCH BẢN GẦN NHẤT TRONG SESSION]\n{prev_script}\n"
            )
    return continuity_hints + f"\nYêu cầu Kịch bản của người dùng:\n{q}"

def _looks_like_followup_question(answer: str) -> bool:
    if not answer:
        return True
    low = answer.lower()
    patterns = [
        "vui lòng cung cấp",
        "vui lòng cho",
        "cho biết thêm",
        "cần thêm thông tin",
        "bạn có thể cho",
        "để có thể",
    ]
    return any(p in low for p in patterns)

def _fallback_script(query: str) -> str:
    q = (query or "").strip()
    return (
        "Hook:\n"
        f"\"{q} - đây là bản kịch bản ngắn gọn, trung tính và dễ triển khai.\"\n\n"
        "Scene 1:\n"
        "Diễn biến hình ảnh: Toàn cảnh dự án và hạ tầng xung quanh.\n"
        "Câu thoại: \"Dự án có vị trí kết nối thuận tiện, phù hợp nhu cầu ở thực và đầu tư dài hạn.\"\n\n"
        "Scene 2:\n"
        "Diễn biến hình ảnh: Cận cảnh tiện ích nội khu nổi bật.\n"
        "Câu thoại: \"Hệ tiện ích nội khu được quy hoạch đồng bộ, phục vụ đầy đủ nhu cầu sinh hoạt hằng ngày.\"\n\n"
        "Scene 3:\n"
        "Diễn biến hình ảnh: Không gian thương mại/khu dân cư vận hành thực tế.\n"
        "Câu thoại: \"Giá trị dự án đến từ khả năng khai thác thực tế và tiềm năng gia tăng theo hạ tầng khu vực.\"\n\n"
        "CTA:\n"
        "\"Liên hệ để nhận bản phân tích chi tiết và phương án phù hợp nhu cầu của bạn.\""
    )

def _post_chat(base_url: str, workspace_slug: str, api_key: str, query: str, session_id: str) -> dict:
    url = f"{base_url.rstrip('/')}/api/v1/workspace/{workspace_slug}/chat"
    
    system_instruction = (
        "Bạn là Chuyên gia Đánh giá Bất động sản trực quan. Yêu cầu: Viết kịch bản video theo yêu cầu.\n"
        "[OUTPUT CONTRACT BẮT BUỘC]\n"
        "1. KHÔNG viết giải thích lý thuyết. KHÔNG trộn report nghiên cứu khô khan vào kịch bản.\n"
        "2. TONE GIỌNG MẶC ĐỊNH LÀ REVIEW TRUNG TÍNH, CHUYÊN NGHIỆP.\n"
        "   - NGHIÊM CẤM dùng các từ 'bơm thổi' thái quá như: 'khỏi bàn', 'một vốn ba lời', 'siêu lợi nhuận'.\n"
        "   - Chỉ nêu thông số, tính năng thực tế. Trừ khi user yêu cầu 'bán hàng mạnh'.\n"
        "3. Format DUY NHẤT được chấp nhận:\n"
        "   - Hook (1 câu siêu hút nhưng thực tế)\n"
        "   - Scene 1/2/3... (Ghi rõ Diễn biến hình ảnh + Câu thoại ngắn gọn dễ đọc dễ nhớ)\n"
        "   - CTA (1 câu chốt hạ)\n"
        "4. Sử dụng thông tin chuẩn xác từ FACT_SOURCE và khung từ SCRIPT_REFERENCE.\n"
        "TUYỆT ĐỐI không dài dòng. Đi thẳng vào kịch bản.\n"
        "5. Không hỏi lại thông tin khi có thể suy luận hợp lý từ ngữ cảnh gần nhất trong session.\n"
        "6. Nếu user nhắc 'file mẫu đã nạp', ưu tiên bám style mẫu và vẫn tạo output cụ thể.\n"
        "7. CẤM hỏi ngược người dùng. TRONG MỌI TRƯỜNG HỢP phải trả ra kịch bản hoàn chỉnh hoặc bản tóm tắt kịch bản."
    )
    
    user_message = _build_user_message(query, session_id)
    payload = {
        "message": f"{system_instruction}\n\n{user_message}",
        "sessionId": session_id,
        "mode": "automatic",
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)

def main():
    parser = argparse.ArgumentParser(description="Script Generation bridge via AnythingLLM workspace")
    parser.add_argument("--query", required=True, help="User query")
    parser.add_argument("--session-id", required=True, help="Stable chat session id")
    parser.add_argument("--workspace", default=DEFAULT_WORKSPACE_SLUG, help="AnythingLLM workspace slug")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="AnythingLLM base URL")
    parser.add_argument("--db-path", default=str(DEFAULT_ANYTHING_DB), help="Path to AnythingLLM sqlite DB")
    args = parser.parse_args()

    query = (args.query or "").strip()
    session_id = (args.session_id or "").strip() or "script-default"
    
    if not query:
        print("[FAIL] Query rỗng")
        return 2

    try:
        api_key = _read_api_key(Path(args.db_path))
        data = _post_chat(args.base_url, args.workspace, api_key, query, session_id)
        answer = str(data.get("textResponse") or "").strip()
        
        if not answer:
            time.sleep(3)
            data = _post_chat(args.base_url, args.workspace, api_key, query, session_id)
            answer = str(data.get("textResponse") or "").strip()

        if answer:
            if _looks_like_followup_question(answer):
                answer = _fallback_script(query)
            # Cache the latest script-like content for continuity turns.
            if "hook" in answer.lower() and "scene" in answer.lower():
                _save_last_script(session_id, answer)
            print(answer)
        else:
            print("Không thể kết nối kho dữ liệu kịch bản. Vui lòng thử lại sau.")
            
    except Exception as e:
        print(f"[FAIL] Script Generation Lỗi: {e}")
        return 1
    return 0

if __name__ == "__main__":
    import sys
    sys.exit(main())
