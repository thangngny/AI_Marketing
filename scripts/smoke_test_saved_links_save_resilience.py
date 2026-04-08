#!/usr/bin/env python3
import os
import sqlite3
import subprocess
from pathlib import Path


ROOT = Path("/home/ncthang/CongThang/AI-Marketing")
BRIDGE = ROOT / "openclaw/workspace/marketing-director/skills/master-router-skill/scripts/bridge_mem0.py"
MEM0_PY = ROOT / "external_repos/mem0/.venv/bin/python"
DB_PATH = ROOT / "openclaw/workspace/marketing-director/skills/marketing-director-memory-link/.cache/marketing_memory.sqlite3"


def run(query: str, user_id: str) -> str:
    env = os.environ.copy()
    env["OPENCLAW_SESSION_KEY"] = user_id
    proc = subprocess.run(
        [str(MEM0_PY), str(BRIDGE), "--action", "save", "--query", query],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def get_row(user_id: str, normalized_url: str):
    conn = sqlite3.connect(str(DB_PATH))
    try:
        row = conn.execute(
            """
            SELECT user_id, url, url_normalized, source_domain, source_type, saved_at
            FROM saved_links
            WHERE user_id = ? AND url_normalized = ?
            LIMIT 1
            """,
            (user_id, normalized_url),
        ).fetchone()
        return row
    finally:
        conn.close()


def main():
    user_id = "smoke-save-resilience-user"

    ok_url = "https://www.iana.org/help/example-domains"
    out1 = run(f"Lưu link này lại giúp tôi: {ok_url}", user_id)
    assert "Đã lưu link này vào bộ nhớ" in out1, out1
    row1 = get_row(user_id, ok_url)
    assert row1 is not None, "Expected successful URL to be saved"

    fail_meta_url = "https://127.0.0.1:9/test-path?utm_source=abc"
    out2 = run(f"Lưu link này lại giúp tôi: {fail_meta_url}", user_id)
    assert "Đã lưu link này vào bộ nhớ" in out2, out2
    row2 = get_row(user_id, "https://127.0.0.1:9/test-path")
    assert row2 is not None, "Expected metadata-fail URL to be minimally saved"

    print("PASS: save resilience smoke test")


if __name__ == "__main__":
    main()
