#!/usr/bin/env python3
"""Tiny TTL bridge: fetch grounded answer from AnythingLLM workspace.

This script is intentionally fail-closed:
- returns ok=true only when AnythingLLM returns non-empty textResponse
- otherwise returns ok=false with error/details
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path


DEFAULT_ANYTHING_DB = Path("/home/ncthang/CongThang/AI-Marketing/anything-llm/server/storage/anythingllm.db")
DEFAULT_WORKSPACE_SLUG = "marketing-test"
DEFAULT_BASE_URL = "http://127.0.0.1:3001"
TIMEOUT_SECONDS = 60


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


def _post_chat(base_url: str, workspace_slug: str, api_key: str, query: str, session_id: str) -> dict:
    url = f"{base_url.rstrip('/')}/api/v1/workspace/{workspace_slug}/chat"
    
    payload = {
        "message": f"{query}\n\n[CHỈ THỊ CẤP CAO]\n- TRẢ LỜI CỰC NGẮN BẰNG 1-2 CÂU.\n- NẾU SỐ LIỆU ĐANG LÀ ĐƠN VỊ X (vd: căn), NHƯNG NGƯỜI DÙNG HỎI ĐƠN VỊ Y (vd: lô, block, tầng), TUYỆT ĐỐI KHÔNG TỰ ĐỒNG NHẤT.\n- Nếu lệch đơn vị, phải trả lời: 'Hiện dự án chỉ có số liệu là X, chưa có số liệu cho đơn vị Y'.\n- Đính kèm nguồn dưới dạng (Nguồn: ...).\n- KHÔNG sử dụng thông tin từ file SCRIPT_REFERENCE.",
        "sessionId": session_id,
        "mode": "query",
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


def main() -> int:
    parser = argparse.ArgumentParser(description="TTL grounded bridge via AnythingLLM workspace")
    parser.add_argument("--query", required=True, help="User query")
    parser.add_argument("--session-id", required=True, help="Stable chat session id for continuity")
    parser.add_argument("--workspace", default=DEFAULT_WORKSPACE_SLUG, help="AnythingLLM workspace slug")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="AnythingLLM base URL")
    parser.add_argument("--db-path", default=str(DEFAULT_ANYTHING_DB), help="Path to AnythingLLM sqlite DB")
    args = parser.parse_args()

    query = (args.query or "").strip()
    session_id = (args.session_id or "").strip() or "ttl-default"
    if not query:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "empty_query",
                    "details": "query is empty",
                },
                ensure_ascii=False,
            )
        )
        return 2

    import time

    def _attempt(retry: bool = False) -> tuple[dict, str]:
        data = _post_chat(args.base_url, args.workspace, api_key, query, session_id)
        answer = str(data.get("textResponse") or "").strip()
        return data, answer

    try:
        api_key = _read_api_key(Path(args.db_path))

        # First attempt
        data, answer = _attempt()

        # Fix C: single retry on empty (warmup / model loading race)
        if not answer:
            time.sleep(3)
            data, answer = _attempt(retry=True)

        sources = data.get("sources") or []
        if answer:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "answer": answer,
                        "source_count": len(sources) if isinstance(sources, list) else 0,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "empty_answer",
                    "details": str(data.get("error") or "AnythingLLM returned empty textResponse"),
                },
                ensure_ascii=False,
            )
        )
        return 1
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "http_error",
                    "details": f"HTTP {err.code}: {detail}",
                },
                ensure_ascii=False,
            )
        )
        return 1
    except Exception as err:  # noqa: BLE001 - return structured fail-closed payload
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "bridge_exception",
                    "details": str(err),
                },
                ensure_ascii=False,
            )
        )
        return 1



if __name__ == "__main__":
    raise SystemExit(main())
