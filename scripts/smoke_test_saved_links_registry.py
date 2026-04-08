#!/usr/bin/env python3
import os
import sqlite3
import subprocess
import sys
from pathlib import Path


ROOT = Path("/home/ncthang/CongThang/AI-Marketing")
ROUTER_PATH = ROOT / "openclaw/workspace/marketing-director/skills/master-router-skill/scripts/master_router.py"
BRIDGE_PATH = ROOT / "openclaw/workspace/marketing-director/skills/master-router-skill/scripts/bridge_mem0.py"
MEM0_PY = ROOT / "external_repos/mem0/.venv/bin/python"
DB_PATH = ROOT / "openclaw/workspace/marketing-director/skills/marketing-director-memory-link/.cache/marketing_memory.sqlite3"


def check(cond: bool, message: str):
    if not cond:
        raise AssertionError(message)


def run_cmd(cmd: list[str], env: dict[str, str]):
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, check=True)
    return proc.stdout.strip()


def test_router_intent():
    sys.path.insert(0, str(ROUTER_PATH.parent))
    import master_router  # type: ignore

    cases = [
        ("có những link nào có trong hệ thống", "link_listing"),
        ("cho tôi danh sách link đã lưu", "link_listing"),
        ("liệt kê link của dự án Noble Palace Tây Thăng Long", "link_listing"),
        ("link gần đây", "link_listing"),
        ("Link tôi vừa gửi nói gì?", "memory_recall"),
    ]
    for query, expected in cases:
        got = master_router.classify_intent(query, "smoke-session")
        check(got == expected, f"Intent mismatch: '{query}' => {got} (expected {expected})")


def test_saved_links_schema():
    env = os.environ.copy()
    env["OPENCLAW_SESSION_KEY"] = "smoke-schema-user"
    run_cmd([str(MEM0_PY), str(BRIDGE_PATH), "--action", "list", "--query", "link gần đây"], env)

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        cols = conn.execute("PRAGMA table_info(saved_links)").fetchall()
        col_names = {str(c["name"]) for c in cols}
        required_cols = {
            "id",
            "user_id",
            "project_id",
            "session_id",
            "url",
            "url_normalized",
            "title",
            "summary",
            "source_domain",
            "tags",
            "source_type",
            "saved_at",
        }
        check(required_cols.issubset(col_names), f"Missing columns: {required_cols - col_names}")

        idx_rows = conn.execute("PRAGMA index_list(saved_links)").fetchall()
        idx_names = {str(i["name"]) for i in idx_rows}
        required_idx = {
            "idx_saved_links_user_id",
            "idx_saved_links_project_id",
            "idx_saved_links_saved_at",
        }
        check(required_idx.issubset(idx_names), f"Missing indexes: {required_idx - idx_names}")
    finally:
        conn.close()


def main():
    test_router_intent()
    test_saved_links_schema()
    print("PASS: saved_links registry smoke test")


if __name__ == "__main__":
    main()
