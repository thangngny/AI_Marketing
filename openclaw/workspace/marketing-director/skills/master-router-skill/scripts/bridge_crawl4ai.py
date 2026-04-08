import sys
import argparse
import asyncio
import re
import json
import sqlite3
import urllib.request
import io
import contextlib
import socket
from urllib.parse import urlparse
from pathlib import Path

ANYTHINGLLM_DB = Path("/home/ncthang/CongThang/AI-Marketing/anything-llm/server/storage/anythingllm.db")
ANYTHINGLLM_BASE = "http://127.0.0.1:3001"
WORKSPACE = "marketing-test"

async def crawl(url: str) -> str:
    try:
        from crawl4ai import AsyncWebCrawler
        # Suppress crawler internal stdout/stderr to keep user-facing output clean.
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            async with AsyncWebCrawler() as crawler:
                result = await crawler.arun(url=url)
            return result.markdown or ""
    except Exception as e:
        return f"[CRAWL_FAIL] {e}"

def get_api_key() -> str:
    try:
        conn = sqlite3.connect(str(ANYTHINGLLM_DB))
        row = conn.execute("SELECT secret FROM api_keys ORDER BY id DESC LIMIT 1").fetchone()
        conn.close()
        return str(row[0]).strip() if row else ""
    except:
        return ""

def summarize_via_llm(raw_text: str, url: str) -> str:
    try:
        api_key = get_api_key()
        if not api_key:
            return raw_text[:2000]

        truncated = raw_text[:8000]
        message = (
            "[OUTPUT CONTRACT BẮT BUỘC: Tóm tắt nội dung bằng tiếng Việt.\n"
            "Format: 1 câu kết luận ngắn gọn, sau đó liệt kê TỐI ĐA 3 gạch đầu dòng ý chính.\n"
            "Không thêm giải thích, không dùng raw markdown, không copy paste text thô.\n"
            "Bỏ qua menu/nav/footer. Trả lời cực kỳ ngắn gọn.]\n\n"
            f"URL: {url}\n\nNỘI DUNG:\n{truncated}"
        )

        payload = json.dumps({
            "message": message,
            "sessionId": "url-summary-web",
            "mode": "query"
        }, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(
            f"{ANYTHINGLLM_BASE}/api/v1/workspace/{WORKSPACE}/chat",
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}"
            }
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("textResponse") or "Không tóm tắt được."
    except Exception as e:
        return f"[LLM_FAIL] {e}"

def extract_url(text: str) -> str:
    match = re.search(r"https?://(?:[-\w.]|(?:%[\da-fA-F]{2}))+[^\s]*", text)
    return match.group(0) if match else None


def _friendly_error(raw_error: str) -> str:
    """Map raw crawl error strings to user-friendly Vietnamese messages."""
    err = raw_error.lower()

    if any(k in err for k in ["err_name_not_resolved", "name or service not known",
                               "nodename nor servname", "getaddrinfo"]):
        return "Không tìm thấy tên miền. Hãy kiểm tra lại URL xem có đúng không nhé!"

    if any(k in err for k in ["timeout", "timed out", "read timeout",
                               "connection timeout", "asyncio.timeouterror"]):
        return "Trang web phản hồi quá chậm. Bạn thử lại sau một chút hoặc dùng URL khác nhé!"

    if any(k in err for k in ["ssl", "certificate", "cert_", "handshake"]):
        return "Có lỗi bảo mật khi kết nối trang web (SSL). Thường gặp với các trang không hỗ trợ HTTPS đúng chuẩn."

    if any(k in err for k in ["403", "forbidden", "access denied"]):
        return "Trang web từ chối cho đọc nội dung (lỗi 403). Trang này không cho phép truy cập tự động."

    if any(k in err for k in ["404", "not found"]):
        return "Không tìm thấy trang (lỗi 404). URL có thể đã bị xóa hoặc thay đổi."

    if any(k in err for k in ["connection refused", "connection reset", "err_connection"]):
        return "Không thể kết nối tới trang web. Trang có thể đang bảo trì hoặc đã đóng cửa."

    if any(k in err for k in ["paywall", "subscription", "login required", "sign in"]):
        return "Trang này yêu cầu đăng nhập hoặc trả phí để đọc nội dung."

    # Generic fallback — không lộ raw error
    return "Không thể đọc nội dung trang web này. Bạn thử URL khác hoặc dán thẳng nội dung cần tóm tắt nhé!"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", type=str, required=True)
    args = parser.parse_args()

    url = extract_url(args.query)
    if not url:
        print(json.dumps({"ok": False, "answer": "Không tìm thấy URL trong câu hỏi."}, ensure_ascii=False))
        return

    fail_safe_msg = "Không đọc được link này. Vui lòng kiểm tra lại URL hoặc thử link khác."
    # Fast DNS pre-check to fail closed without leaking crawler internals.
    try:
        hostname = (urlparse(url).hostname or "").strip()
        if not hostname:
            print(json.dumps({"ok": False, "answer": fail_safe_msg}, ensure_ascii=False))
            return
        socket.getaddrinfo(hostname, None)
    except Exception:
        print(json.dumps({"ok": False, "answer": fail_safe_msg}, ensure_ascii=False))
        return

    raw = asyncio.run(crawl(url))
    if raw.startswith("[CRAWL_FAIL]"):
        print(json.dumps({"ok": False, "answer": fail_safe_msg}, ensure_ascii=False))
        return

    # Some crawler failures can leak into markdown-like raw text; fail closed.
    raw_lower = raw.lower()
    technical_markers = [
        "err_name_not_resolved",
        "failed on navigating",
        "acs-goto",
        "unexpected error in _crawl_web",
        "[antibot]",
        "net::err_",
    ]
    if any(m in raw_lower for m in technical_markers):
        print(json.dumps({"ok": False, "answer": fail_safe_msg}, ensure_ascii=False))
        return

    summary = summarize_via_llm(raw, url)
    if summary.startswith("[LLM_FAIL]"):
        print(json.dumps({"ok": False, "answer": fail_safe_msg}, ensure_ascii=False))
        return
    print(json.dumps({"ok": True, "answer": summary}, ensure_ascii=False))

if __name__ == "__main__":
    main()
