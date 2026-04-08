#!/usr/bin/env python3

import argparse
import datetime as dt
import hashlib
import html
import json
import re
import socket
import sqlite3
import sys
from pathlib import Path
from typing import Any
from urllib import error, parse, request


DEFAULT_TIMEOUT_SEC = 20
DEFAULT_MAX_READ_BYTES = 1_500_000
DEFAULT_DB_RELATIVE = "../.cache/marketing_memory.sqlite3"

SAVE_KEYWORDS = [
    "lưu",
    "luu",
    "save",
    "remember",
    "ghi lại",
    "ghi lai",
    "lưu lại",
    "luu lai",
    "sau dùng",
    "sau dung",
]
ANALYZE_KEYWORDS = ["phân tích", "phan tich", "analyze", "đánh giá", "danh gia", "nhận định", "nhan dinh"]
SUMMARY_KEYWORDS = ["tóm tắt", "tom tat", "summary", "summarize", "rút gọn", "rut gon"]
RESEARCH_KEYWORDS = [
    "research",
    "nguồn",
    "nguon",
    "fact",
    "trích dẫn",
    "trich dan",
    "báo chí",
    "bao chi",
    "context research",
]
COMPETITOR_KEYWORDS = ["đối thủ", "doi thu", "competitor", "benchmark", "so sánh đối thủ", "so sanh doi thu"]
PR_KEYWORDS = ["pr", "thông cáo", "thong cao", "brand voice", "thương hiệu", "thuong hieu", "truyền thông", "truyen thong"]
DATABASE_KEYWORDS = ["database", "db", "sql", "ghi db", "save_to_database"]
SENSITIVE_PATTERNS = [
    re.compile(r"\b(api[_-]?key|secret|password|token)\b", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9]{12,}\b"),
]
SMALLTALK_RE = re.compile(
    r"^(hi|hello|xin chào|chào|ok|thanks|cảm ơn|haha|helo|yo|alo)([\s!.,?]|$)",
    re.IGNORECASE,
)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
STRIP_TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
META_DESC_RE = re.compile(
    r'<meta[^>]+(?:name=["\']description["\']|property=["\']og:description["\'])[^>]+content=["\'](.*?)["\']',
    re.IGNORECASE | re.DOTALL,
)
WS_RE = re.compile(r"\s+")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_workspace_id(value: str | None) -> str:
    return (value or "").strip().lower()


def normalize_token(value: str | None) -> str:
    return (value or "").strip().lower()


def normalize_content(value: str | None) -> str:
    return WS_RE.sub(" ", (value or "").strip())


def hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def resolve_default_db_path() -> Path:
    here = Path(__file__).resolve().parent
    return (here / DEFAULT_DB_RELATIVE).resolve()


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;

        CREATE TABLE IF NOT EXISTS identity_mapping (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            external_platform TEXT NOT NULL,
            external_user_id TEXT NOT NULL,
            canonical_user_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(external_platform, external_user_id, workspace_id)
        );

        CREATE TABLE IF NOT EXISTS memory_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_user_id TEXT,
            workspace_id TEXT NOT NULL DEFAULT '',
            project TEXT,
            topic TEXT,
            memory_type TEXT NOT NULL,
            content TEXT NOT NULL,
            summary TEXT,
            source_kind TEXT NOT NULL,
            source_ref TEXT,
            confidence REAL,
            is_sensitive INTEGER NOT NULL DEFAULT 0,
            unique_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(unique_hash)
        );

        CREATE TABLE IF NOT EXISTS link_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT NOT NULL,
            canonical_user_id TEXT,
            workspace_id TEXT NOT NULL DEFAULT '',
            project TEXT,
            topic TEXT,
            title TEXT,
            source_domain TEXT,
            content_excerpt TEXT,
            summary TEXT,
            intent TEXT,
            intent_confidence REAL,
            status TEXT NOT NULL,
            blocker TEXT,
            raw_user_text TEXT,
            unique_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(unique_hash)
        );

        CREATE TABLE IF NOT EXISTS action_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            status TEXT NOT NULL,
            detail TEXT,
            target_table TEXT,
            target_id TEXT,
            source_kind TEXT,
            source_ref TEXT,
            actor_platform TEXT,
            actor_external_user_id TEXT,
            canonical_user_id TEXT,
            workspace_id TEXT NOT NULL DEFAULT '',
            timestamp TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_identity_canonical
            ON identity_mapping(canonical_user_id, workspace_id);

        CREATE INDEX IF NOT EXISTS idx_memory_lookup
            ON memory_entries(workspace_id, canonical_user_id, project, topic, created_at DESC);

        CREATE INDEX IF NOT EXISTS idx_links_lookup
            ON link_items(workspace_id, canonical_user_id, created_at DESC);

        CREATE INDEX IF NOT EXISTS idx_audit_time
            ON action_audit(timestamp DESC);
        """
    )
    ensure_columns(
        conn,
        "action_audit",
        {
            "actor_platform": "TEXT",
            "actor_external_user_id": "TEXT",
            "canonical_user_id": "TEXT",
            "workspace_id": "TEXT NOT NULL DEFAULT ''",
        },
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_audit_actor_lookup
            ON action_audit(workspace_id, canonical_user_id, timestamp DESC);
        """
    )
    conn.commit()


def ensure_columns(conn: sqlite3.Connection, table_name: str, columns: dict[str, str]) -> None:
    existing_rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    existing = {str(row["name"]) for row in existing_rows}
    for column, sql_def in columns.items():
        if column in existing:
            continue
        conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column} {sql_def}")


def insert_audit(
    conn: sqlite3.Connection,
    *,
    action: str,
    status: str,
    detail: str | None = None,
    target_table: str | None = None,
    target_id: str | None = None,
    source_kind: str | None = None,
    source_ref: str | None = None,
    actor_platform: str | None = None,
    actor_external_user_id: str | None = None,
    canonical_user_id: str | None = None,
    workspace_id: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO action_audit (
            action, status, detail, target_table, target_id, source_kind, source_ref,
            actor_platform, actor_external_user_id, canonical_user_id, workspace_id, timestamp
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            action,
            status,
            detail,
            target_table,
            target_id,
            source_kind,
            source_ref,
            actor_platform,
            actor_external_user_id,
            canonical_user_id,
            normalize_workspace_id(workspace_id),
            now_iso(),
        ),
    )
    conn.commit()


def summarize_text(text: str, max_sentences: int = 3, max_chars: int = 460) -> str:
    compact = normalize_content(text)
    if not compact:
        return ""
    parts = [p.strip() for p in SENTENCE_SPLIT_RE.split(compact) if p.strip()]
    if not parts:
        parts = [compact]
    summary = " ".join(parts[:max_sentences])
    if len(summary) <= max_chars:
        return summary
    clipped = summary[:max_chars].rsplit(" ", 1)[0].strip()
    return f"{clipped}..."


def clip_text(text: str, max_chars: int = 900) -> str:
    compact = normalize_content(text)
    if len(compact) <= max_chars:
        return compact
    return f"{compact[:max_chars].rsplit(' ', 1)[0].strip()}..."


def decode_payload(raw: bytes, content_type: str | None) -> str:
    charset = "utf-8"
    if content_type:
        match = re.search(r"charset=([\w\-]+)", content_type, flags=re.IGNORECASE)
        if match:
            charset = match.group(1)
    return raw.decode(charset, errors="replace")


def html_to_text(payload: str) -> str:
    no_script = SCRIPT_STYLE_RE.sub(" ", payload)
    no_tags = STRIP_TAG_RE.sub(" ", no_script)
    return normalize_content(html.unescape(no_tags))


def extract_title(payload: str) -> str:
    match = TITLE_RE.search(payload)
    if not match:
        return ""
    return normalize_content(html.unescape(match.group(1)))


def extract_meta_description(payload: str) -> str:
    match = META_DESC_RE.search(payload)
    if not match:
        return ""
    return normalize_content(html.unescape(match.group(1)))


def fetch_link(url: str, timeout_sec: int, max_read_bytes: int) -> dict[str, Any]:
    parsed = parse.urlparse(url)
    domain = parsed.netloc.lower().strip()
    req = request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
        method="GET",
    )
    try:
        with request.urlopen(req, timeout=timeout_sec) as response:
            status = getattr(response, "status", 200)
            content_type = response.headers.get("Content-Type", "")
            raw = response.read(max_read_bytes)
    except error.HTTPError as exc:
        return {
            "ok": False,
            "status": "failed",
            "blocker": f"HTTP {exc.code}: {exc.reason}",
            "source_domain": domain,
            "title": "",
            "summary": "",
            "content_excerpt": "",
        }
    except error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        return {
            "ok": False,
            "status": "failed",
            "blocker": f"Network error: {reason}",
            "source_domain": domain,
            "title": "",
            "summary": "",
            "content_excerpt": "",
        }
    except socket.timeout:
        return {
            "ok": False,
            "status": "failed",
            "blocker": f"Timeout after {timeout_sec}s",
            "source_domain": domain,
            "title": "",
            "summary": "",
            "content_excerpt": "",
        }
    except Exception as exc:  # pragma: no cover - defensive path
        return {
            "ok": False,
            "status": "failed",
            "blocker": f"Fetch failed: {exc}",
            "source_domain": domain,
            "title": "",
            "summary": "",
            "content_excerpt": "",
        }

    if status >= 400:
        return {
            "ok": False,
            "status": "failed",
            "blocker": f"HTTP {status}",
            "source_domain": domain,
            "title": "",
            "summary": "",
            "content_excerpt": "",
        }

    payload = decode_payload(raw, content_type)
    title = extract_title(payload)
    desc = extract_meta_description(payload)
    text = html_to_text(payload) if "html" in (content_type or "").lower() else normalize_content(payload)

    summary_source = desc or text
    summary = summarize_text(summary_source)
    excerpt = clip_text(text, max_chars=1200)

    return {
        "ok": True,
        "status": "fetched",
        "blocker": "",
        "source_domain": domain,
        "title": title,
        "summary": summary,
        "content_excerpt": excerpt,
    }


def contains_any(text: str, keywords: list[str]) -> bool:
    return any(keyword in text for keyword in keywords)


def classify_intent(user_text: str) -> dict[str, Any]:
    text = normalize_token(user_text)
    if not text:
        return {
            "intent": "ask_clarification",
            "confidence": 0.35,
            "reason": "No user instruction detected around the link.",
        }

    has_save = contains_any(text, SAVE_KEYWORDS)
    has_db = contains_any(text, DATABASE_KEYWORDS)
    has_competitor = contains_any(text, COMPETITOR_KEYWORDS)
    has_research = contains_any(text, RESEARCH_KEYWORDS)
    has_pr = contains_any(text, PR_KEYWORDS)
    has_analyze = contains_any(text, ANALYZE_KEYWORDS)
    has_summary = contains_any(text, SUMMARY_KEYWORDS)

    if has_db:
        return {
            "intent": "save_to_database",
            "confidence": 0.93,
            "reason": "Instruction contains explicit database persistence keywords.",
        }
    if has_competitor:
        return {
            "intent": "create_competitor_note",
            "confidence": 0.9 if has_save else 0.82,
            "reason": "Instruction references competitor analysis/benchmark context.",
        }
    if has_pr:
        return {
            "intent": "create_pr_context",
            "confidence": 0.88 if has_save else 0.8,
            "reason": "Instruction references PR/brand voice context.",
        }
    if has_research:
        return {
            "intent": "create_research_context",
            "confidence": 0.87 if has_save else 0.79,
            "reason": "Instruction references research/source context.",
        }
    if has_save:
        return {
            "intent": "save_to_memory",
            "confidence": 0.78,
            "reason": "Instruction asks to save/remember this link information.",
        }
    if has_analyze:
        return {
            "intent": "analyze",
            "confidence": 0.76,
            "reason": "Instruction asks for analysis.",
        }
    if has_summary:
        return {
            "intent": "summarize",
            "confidence": 0.74,
            "reason": "Instruction asks for summarization.",
        }

    return {
        "intent": "ask_clarification",
        "confidence": 0.42,
        "reason": "No clear action intent found.",
    }


def decide_when_to_store(content: str, memory_type: str, allow_sensitive: bool = False) -> dict[str, Any]:
    normalized = normalize_content(content)
    if len(normalized) < 24:
        return {"store": False, "reason": "Content too short for durable memory."}
    if SMALLTALK_RE.match(normalized):
        return {"store": False, "reason": "Small talk should not be stored as long-term memory."}
    if not allow_sensitive:
        for pattern in SENSITIVE_PATTERNS:
            if pattern.search(normalized):
                return {
                    "store": False,
                    "reason": "Potentially sensitive content detected; skip persistence unless explicitly approved.",
                }
    if memory_type == "note" and len(normalized) < 40:
        return {"store": False, "reason": "Generic note is too shallow to be useful later."}
    return {"store": True, "reason": "Content appears useful for future work context."}


def resolve_canonical_user(
    conn: sqlite3.Connection,
    *,
    workspace_id: str,
    platform: str | None,
    external_user_id: str | None,
) -> str | None:
    p = normalize_token(platform)
    u = (external_user_id or "").strip()
    if not p or not u:
        return None

    row = conn.execute(
        """
        SELECT canonical_user_id
        FROM identity_mapping
        WHERE external_platform = ?
          AND external_user_id = ?
          AND workspace_id = ?
        LIMIT 1
        """,
        (p, u, workspace_id),
    ).fetchone()
    if row:
        return row["canonical_user_id"]

    row = conn.execute(
        """
        SELECT canonical_user_id
        FROM identity_mapping
        WHERE external_platform = ?
          AND external_user_id = ?
          AND workspace_id = ''
        LIMIT 1
        """,
        (p, u),
    ).fetchone()
    return row["canonical_user_id"] if row else None


def export_identity_links(conn: sqlite3.Connection, workspace_id: str | None) -> dict[str, list[str]]:
    ws = normalize_workspace_id(workspace_id)
    if ws:
        rows = conn.execute(
            """
            SELECT canonical_user_id, external_platform, external_user_id
            FROM identity_mapping
            WHERE workspace_id = ? OR workspace_id = ''
            ORDER BY canonical_user_id, external_platform, external_user_id
            """,
            (ws,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT canonical_user_id, external_platform, external_user_id
            FROM identity_mapping
            ORDER BY canonical_user_id, external_platform, external_user_id
            """
        ).fetchall()

    links: dict[str, list[str]] = {}
    for row in rows:
        canonical = row["canonical_user_id"]
        links.setdefault(canonical, []).append(f"{row['external_platform']}:{row['external_user_id']}")

    for key in list(links.keys()):
        links[key] = sorted(set(links[key]))
    return links


def format_link_context_block(payload: dict[str, Any]) -> str:
    lines = [
        "[LINK_CONTEXT]",
        f"url: {payload.get('url', '')}",
        f"status: {payload.get('status', 'unknown')}",
    ]

    blocker = payload.get("blocker") or ""
    if blocker:
        lines.append(f"blocker: {blocker}")

    title = payload.get("title") or ""
    if title:
        lines.append(f"title: {title}")

    domain = payload.get("source_domain") or ""
    if domain:
        lines.append(f"source: {domain}")

    summary = payload.get("summary") or ""
    if summary:
        lines.append(f"summary: {summary}")

    intent = payload.get("intent") or "ask_clarification"
    confidence = payload.get("intent_confidence") or 0
    lines.append(f"intent_guess: {intent} ({confidence:.2f})")

    intent_reason = payload.get("intent_reason") or ""
    if intent_reason:
        lines.append(f"intent_reason: {intent_reason}")

    suggestion = payload.get("suggested_next_step") or ""
    if suggestion:
        lines.append(f"next_step: {suggestion}")

    lines.append("[/LINK_CONTEXT]")
    return "\n".join(lines)


def resolve_suggested_step(intent: str, ok: bool) -> str:
    if not ok:
        return "report blocker clearly and ask user for an alternate link or manual content"
    if intent in {"save_to_memory", "save_to_database", "create_research_context", "create_competitor_note", "create_pr_context"}:
        return "ask for explicit confirmation before writing to memory/database"
    if intent == "analyze":
        return "perform analysis with assumptions and highlight risks"
    if intent == "summarize":
        return "return concise summary and optionally ask if user wants it saved"
    return "ask a short clarification question to disambiguate the intended action"


def maybe_print_json_or_text(payload: dict[str, Any], output: str) -> None:
    if output == "text":
        print(format_link_context_block(payload))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def save_memory_entry(
    conn: sqlite3.Connection,
    *,
    canonical_user_id: str | None,
    workspace_id: str,
    project: str,
    topic: str,
    memory_type: str,
    content: str,
    summary: str,
    source_kind: str,
    source_ref: str,
    confidence: float,
    is_sensitive: int,
) -> dict[str, Any]:
    normalized_content = normalize_content(content)
    fingerprint = hash_text(
        "\t".join(
            [
                workspace_id,
                canonical_user_id or "",
                memory_type,
                project,
                topic,
                normalized_content.lower(),
            ]
        )
    )

    existing = conn.execute(
        "SELECT id FROM memory_entries WHERE unique_hash = ? LIMIT 1",
        (fingerprint,),
    ).fetchone()
    if existing:
        return {
            "stored": False,
            "reason": "Duplicate memory entry already exists.",
            "existing_id": int(existing["id"]),
        }

    timestamp = now_iso()
    cur = conn.execute(
        """
        INSERT INTO memory_entries (
            canonical_user_id, workspace_id, project, topic, memory_type,
            content, summary, source_kind, source_ref, confidence,
            is_sensitive, unique_hash, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            canonical_user_id,
            workspace_id,
            project or None,
            topic or None,
            memory_type,
            normalized_content,
            summary or None,
            source_kind,
            source_ref or None,
            confidence,
            is_sensitive,
            fingerprint,
            timestamp,
            timestamp,
        ),
    )
    conn.commit()

    memory_id = int(cur.lastrowid)
    return {
        "stored": True,
        "id": memory_id,
    }


def cmd_init(args: argparse.Namespace) -> int:
    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
    print(json.dumps({"ok": True, "db_path": str(db_path)}, ensure_ascii=False, indent=2))
    return 0


def cmd_identity_upsert(args: argparse.Namespace) -> int:
    platform = normalize_token(args.external_platform)
    external_user_id = (args.external_user_id or "").strip()
    canonical_user_id = (args.canonical_user_id or "").strip()
    workspace_id = normalize_workspace_id(args.workspace_id)

    if not platform or not external_user_id or not canonical_user_id:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "external_platform, external_user_id, canonical_user_id are required",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2

    db_path = Path(args.db_path).resolve()
    identity_preview: dict[str, list[str]] = {}
    with open_db(db_path) as conn:
        init_db(conn)
        timestamp = now_iso()
        conn.execute(
            """
            INSERT INTO identity_mapping (
                external_platform, external_user_id, canonical_user_id,
                workspace_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(external_platform, external_user_id, workspace_id)
            DO UPDATE SET
                canonical_user_id = excluded.canonical_user_id,
                updated_at = excluded.updated_at
            """,
            (platform, external_user_id, canonical_user_id, workspace_id, timestamp, timestamp),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT external_platform, external_user_id, canonical_user_id, workspace_id, updated_at
            FROM identity_mapping
            WHERE external_platform = ? AND external_user_id = ? AND workspace_id = ?
            LIMIT 1
            """,
            (platform, external_user_id, workspace_id),
        ).fetchone()

        insert_audit(
            conn,
            action="identity_upsert",
            status="stored",
            detail=f"{platform}:{external_user_id} -> {canonical_user_id}",
            target_table="identity_mapping",
            target_id=f"{platform}:{external_user_id}:{workspace_id}",
            source_kind="chat",
            actor_platform=platform,
            actor_external_user_id=external_user_id,
            canonical_user_id=canonical_user_id,
            workspace_id=workspace_id,
        )
        identity_preview = export_identity_links(conn, workspace_id)

    print(
        json.dumps(
            {
                "ok": True,
                "mapping": dict(row) if row else None,
                "identity_links_preview": identity_preview,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_identity_resolve(args: argparse.Namespace) -> int:
    workspace_id = normalize_workspace_id(args.workspace_id)
    platform = normalize_token(args.external_platform)
    external_user_id = (args.external_user_id or "").strip()

    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
        canonical = resolve_canonical_user(
            conn,
            workspace_id=workspace_id,
            platform=platform,
            external_user_id=external_user_id,
        )

    print(
        json.dumps(
            {
                "ok": True,
                "external_platform": platform,
                "external_user_id": external_user_id,
                "workspace_id": workspace_id,
                "canonical_user_id": canonical,
                "mapped": bool(canonical),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_identity_export_links(args: argparse.Namespace) -> int:
    workspace_id = normalize_workspace_id(args.workspace_id)

    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
        identity_links = export_identity_links(conn, workspace_id)

    payload = {
        "ok": True,
        "workspace_id": workspace_id,
        "identity_links": identity_links,
        "config_patch": {"session": {"identityLinks": identity_links}},
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_classify_intent(args: argparse.Namespace) -> int:
    user_text = args.user_text or ""
    result = classify_intent(user_text)
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


def cmd_link_ingest(args: argparse.Namespace) -> int:
    url = (args.url or "").strip()
    if not url:
        print(json.dumps({"ok": False, "error": "url is required"}, ensure_ascii=False, indent=2))
        return 2

    workspace_id = normalize_workspace_id(args.workspace_id)
    provider = normalize_token(args.provider)
    external_user_id = (args.external_user_id or "").strip()
    canonical_input = (args.canonical_user_id or "").strip()
    user_text = args.user_text or ""

    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
        canonical_user_id = canonical_input
        if args.auto_resolve_canonical:
            resolved = (
                resolve_canonical_user(
                    conn,
                    workspace_id=workspace_id,
                    platform=provider,
                    external_user_id=external_user_id,
                )
                or ""
            )
            if resolved:
                canonical_user_id = resolved

        fetch = fetch_link(url, timeout_sec=args.timeout_sec, max_read_bytes=args.max_read_bytes)
        intent_result = classify_intent(user_text)
        intent = intent_result["intent"]
        confidence = float(intent_result["confidence"])

        output: dict[str, Any] = {
            "ok": bool(fetch.get("ok")),
            "url": url,
            "status": fetch.get("status", "failed"),
            "blocker": fetch.get("blocker", ""),
            "title": fetch.get("title", ""),
            "source_domain": fetch.get("source_domain", ""),
            "summary": fetch.get("summary", ""),
            "content_excerpt": fetch.get("content_excerpt", ""),
            "intent": intent,
            "intent_confidence": confidence,
            "intent_reason": intent_result.get("reason", ""),
            "workspace_id": workspace_id,
            "canonical_user_id": canonical_user_id or None,
            "provider": provider,
            "external_user_id": external_user_id or None,
        }
        output["suggested_next_step"] = resolve_suggested_step(intent, bool(fetch.get("ok")))

        if args.save_link:
            if not args.confirm:
                output["requires_confirmation"] = True
                output["write_action"] = "save_link"
            else:
                timestamp = now_iso()
                fingerprint = hash_text(
                    "\t".join(
                        [
                            workspace_id,
                            canonical_user_id,
                            url,
                            output["summary"],
                            intent,
                        ]
                    )
                )
                existing = conn.execute(
                    "SELECT id FROM link_items WHERE unique_hash = ? LIMIT 1",
                    (fingerprint,),
                ).fetchone()
                if existing:
                    output["saved"] = False
                    output["reason"] = "Duplicate link item already exists"
                    output["existing_id"] = int(existing["id"])
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO link_items (
                            url, canonical_user_id, workspace_id, project, topic,
                            title, source_domain, content_excerpt, summary,
                            intent, intent_confidence, status, blocker,
                            raw_user_text, unique_hash, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            url,
                            canonical_user_id or None,
                            workspace_id,
                            (args.project or "").strip() or None,
                            (args.topic or "").strip() or None,
                            output["title"] or None,
                            output["source_domain"] or None,
                            output["content_excerpt"] or None,
                            output["summary"] or None,
                            intent,
                            confidence,
                            output["status"],
                            output["blocker"] or None,
                            user_text or None,
                            fingerprint,
                            timestamp,
                            timestamp,
                        ),
                    )
                    conn.commit()
                    link_id = int(cur.lastrowid)
                    insert_audit(
                        conn,
                        action="save_link",
                        status="stored",
                        detail=output["title"] or output["summary"] or url,
                        target_table="link_items",
                        target_id=str(link_id),
                        source_kind="link",
                        source_ref=url,
                        actor_platform=provider or None,
                        actor_external_user_id=external_user_id or None,
                        canonical_user_id=canonical_user_id or None,
                        workspace_id=workspace_id,
                    )
                    output["saved"] = True
                    output["link_id"] = link_id

        maybe_print_json_or_text(output, args.output)

    return 0


def run_save_memory(args: argparse.Namespace, memory_type: str, action_name: str) -> int:
    content = (args.content or "").strip() or (getattr(args, "query", "") or "").strip()
    if not normalize_content(content):
        print(json.dumps({"ok": False, "error": "content is required"}, ensure_ascii=False, indent=2))
        return 2

    workspace_id = normalize_workspace_id(args.workspace_id)
    provider = normalize_token(getattr(args, "provider", ""))
    external_user_id = (getattr(args, "external_user_id", "") or "").strip()
    canonical_user_id = (args.canonical_user_id or "").strip()
    summary = (args.summary or "").strip() or summarize_text(content, max_sentences=2, max_chars=220)
    decision = decide_when_to_store(content, memory_type, allow_sensitive=bool(args.allow_sensitive))
    do_confirm = bool(args.confirm) and not bool(getattr(args, "dry_run", False))

    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
        if getattr(args, "auto_resolve_canonical", False):
            resolved = (
                resolve_canonical_user(
                    conn,
                    workspace_id=workspace_id,
                    platform=provider,
                    external_user_id=external_user_id,
                )
                or ""
            )
            if resolved:
                canonical_user_id = resolved

        payload: dict[str, Any] = {
            "ok": True,
            "action": action_name,
            "memory_type": memory_type,
            "workspace_id": workspace_id,
            "canonical_user_id": canonical_user_id or None,
            "provider": provider or None,
            "external_user_id": external_user_id or None,
            "decision": decision,
            "dry_run": not do_confirm,
        }

        if not decision["store"]:
            payload["stored"] = False
            payload["status"] = "skipped"
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        if not do_confirm:
            payload["requires_confirmation"] = True
            payload["status"] = "awaiting_confirmation"
            payload["preview"] = {
                "project": (args.project or "").strip() or None,
                "topic": (args.topic or "").strip() or None,
                "summary": summary,
                "source_kind": args.source_kind,
                "source_ref": args.source_ref,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        stored = save_memory_entry(
            conn,
            canonical_user_id=canonical_user_id or None,
            workspace_id=workspace_id,
            project=(args.project or "").strip(),
            topic=(args.topic or "").strip(),
            memory_type=memory_type,
            content=content,
            summary=summary,
            source_kind=args.source_kind,
            source_ref=args.source_ref,
            confidence=float(args.confidence),
            is_sensitive=1 if args.allow_sensitive else 0,
        )
        payload.update(stored)
        payload["status"] = "stored" if stored.get("stored") else "duplicate"

        if stored.get("stored"):
            insert_audit(
                conn,
                action=action_name,
                status="stored",
                detail=summary,
                target_table="memory_entries",
                target_id=str(stored.get("id")),
                source_kind=args.source_kind,
                source_ref=args.source_ref,
                actor_platform=provider or None,
                actor_external_user_id=external_user_id or None,
                canonical_user_id=canonical_user_id or None,
                workspace_id=workspace_id,
            )

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def tokenize_query(query: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9_\-\u00C0-\u024F\u1E00-\u1EFF]+", query.lower())
    return [token for token in tokens if len(token) > 2]


def score_row(row: sqlite3.Row, query_tokens: list[str], project: str, topic: str) -> float:
    haystack = " ".join(
        [
            (row["summary"] or ""),
            (row["content"] or ""),
            (row["project"] or ""),
            (row["topic"] or ""),
        ]
    ).lower()
    score = 0.0
    for token in query_tokens:
        if token in haystack:
            score += 1.0
    if project and (row["project"] or "").lower() == project:
        score += 1.5
    if topic and (row["topic"] or "").lower() == topic:
        score += 1.2
    if row["memory_type"] in {"project_fact", "competitor_fact", "research_finding", "pr_context", "decision"}:
        score += 0.6
    return score


def cmd_retrieve_context(args: argparse.Namespace) -> int:
    workspace_id = normalize_workspace_id(args.workspace_id)
    canonical_user_id = (args.canonical_user_id or "").strip()
    provider = normalize_token(getattr(args, "provider", ""))
    external_user_id = (getattr(args, "external_user_id", "") or "").strip()
    project = normalize_token(args.project)
    topic = normalize_token(args.topic)
    query = (args.query or "").strip()
    query_tokens = tokenize_query(query)

    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
        if getattr(args, "auto_resolve_canonical", False):
            resolved = (
                resolve_canonical_user(
                    conn,
                    workspace_id=workspace_id,
                    platform=provider,
                    external_user_id=external_user_id,
                )
                or ""
            )
            if resolved:
                canonical_user_id = resolved

        where = ["workspace_id = ?"]
        params: list[Any] = [workspace_id]

        if canonical_user_id:
            where.append("(canonical_user_id = ? OR canonical_user_id IS NULL OR canonical_user_id = '')")
            params.append(canonical_user_id)
        if project:
            where.append("LOWER(COALESCE(project, '')) = ?")
            params.append(project)
        if topic:
            where.append("LOWER(COALESCE(topic, '')) = ?")
            params.append(topic)

        rows = conn.execute(
            f"""
            SELECT id, canonical_user_id, workspace_id, project, topic, memory_type,
                   content, summary, source_kind, source_ref, confidence, created_at
            FROM memory_entries
            WHERE {' AND '.join(where)}
            ORDER BY created_at DESC
            LIMIT 250
            """,
            tuple(params),
        ).fetchall()

        ranked = sorted(
            rows,
            key=lambda row: (
                score_row(row, query_tokens, project, topic),
                row["created_at"],
            ),
            reverse=True,
        )
        selected = ranked[: max(1, int(args.limit))]

        link_rows = conn.execute(
            """
            SELECT id, url, title, summary, intent, status, created_at
            FROM link_items
            WHERE workspace_id = ?
              AND (? = '' OR canonical_user_id = ? OR canonical_user_id IS NULL OR canonical_user_id = '')
            ORDER BY created_at DESC
            LIMIT 100
            """,
            (workspace_id, canonical_user_id, canonical_user_id),
        ).fetchall()

    if query_tokens:
        link_selected = [
            row
            for row in link_rows
            if any(
                token in ((row["title"] or "") + " " + (row["summary"] or "")).lower()
                for token in query_tokens
            )
        ][:4]
    else:
        link_selected = list(link_rows[:4])

    memory_items = []
    summary_lines = []
    for row in selected:
        brief = row["summary"] or summarize_text(row["content"], max_sentences=1, max_chars=180)
        summary_lines.append(
            f"- [{row['memory_type']}] {brief} (project={row['project'] or '-'}, topic={row['topic'] or '-'}, at={row['created_at']})"
        )
        memory_items.append(dict(row))

    link_items = []
    if link_selected:
        summary_lines.append("- [links] Recent related links:")
        for row in link_selected:
            summary_lines.append(
                f"  {row['title'] or row['url']} | intent={row['intent']} | status={row['status']}"
            )
            link_items.append(dict(row))

    if not summary_lines:
        summary_lines.append("- No relevant long-term memory found for current filters.")

    payload = {
        "ok": True,
        "workspace_id": workspace_id,
        "canonical_user_id": canonical_user_id or None,
        "provider": provider or None,
        "external_user_id": external_user_id or None,
        "query": query,
        "memory_count": len(memory_items),
        "link_count": len(link_items),
        "memory_summary": "\n".join(summary_lines),
        "memory_items": memory_items,
        "link_items": link_items,
    }

    if args.output == "text":
        print(payload["memory_summary"])
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_audit_list(args: argparse.Namespace) -> int:
    workspace_id = normalize_workspace_id(getattr(args, "workspace_id", ""))
    canonical_user_id = (getattr(args, "canonical_user_id", "") or "").strip()
    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
        where = ["1 = 1"]
        params: list[Any] = []
        if workspace_id:
            where.append("workspace_id = ?")
            params.append(workspace_id)
        if canonical_user_id:
            where.append("canonical_user_id = ?")
            params.append(canonical_user_id)
        params.append(max(1, int(args.limit)))
        rows = conn.execute(
            f"""
            SELECT id, action, status, detail, target_table, target_id,
                   source_kind, source_ref,
                   actor_platform, actor_external_user_id,
                   canonical_user_id, workspace_id, timestamp
            FROM action_audit
            WHERE {' AND '.join(where)}
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()

    payload = {
        "ok": True,
        "count": len(rows),
        "items": [dict(row) for row in rows],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_daily_digest(args: argparse.Namespace) -> int:
    workspace_id = normalize_workspace_id(args.workspace_id)
    provider = normalize_token(getattr(args, "provider", ""))
    external_user_id = (getattr(args, "external_user_id", "") or "").strip()
    canonical_user_id = (args.canonical_user_id or "").strip()
    project = normalize_token(args.project)
    topic = normalize_token(args.topic)
    digest_date = (args.date or "").strip()
    if not digest_date:
        digest_date = dt.datetime.now(dt.timezone.utc).date().isoformat()
    try:
        dt.date.fromisoformat(digest_date)
    except ValueError:
        print(
            json.dumps(
                {"ok": False, "error": "date must be YYYY-MM-DD"},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2

    db_path = Path(args.db_path).resolve()
    with open_db(db_path) as conn:
        init_db(conn)
        if not canonical_user_id and getattr(args, "auto_resolve_canonical", False):
            canonical_user_id = (
                resolve_canonical_user(
                    conn,
                    workspace_id=workspace_id,
                    platform=provider,
                    external_user_id=external_user_id,
                )
                or ""
            )

        mem_where = ["workspace_id = ?", "created_at LIKE ?"]
        mem_params: list[Any] = [workspace_id, f"{digest_date}%"]
        if canonical_user_id:
            mem_where.append("canonical_user_id = ?")
            mem_params.append(canonical_user_id)
        if project:
            mem_where.append("LOWER(COALESCE(project, '')) = ?")
            mem_params.append(project)
        if topic:
            mem_where.append("LOWER(COALESCE(topic, '')) = ?")
            mem_params.append(topic)
        mem_params.append(max(1, int(args.limit)))
        memory_rows = conn.execute(
            f"""
            SELECT id, memory_type, summary, content, project, topic, created_at
            FROM memory_entries
            WHERE {' AND '.join(mem_where)}
            ORDER BY created_at DESC
            LIMIT ?
            """,
            tuple(mem_params),
        ).fetchall()

        link_where = ["workspace_id = ?", "created_at LIKE ?"]
        link_params: list[Any] = [workspace_id, f"{digest_date}%"]
        if canonical_user_id:
            link_where.append("canonical_user_id = ?")
            link_params.append(canonical_user_id)
        if project:
            link_where.append("LOWER(COALESCE(project, '')) = ?")
            link_params.append(project)
        if topic:
            link_where.append("LOWER(COALESCE(topic, '')) = ?")
            link_params.append(topic)
        link_params.append(max(1, int(args.limit)))
        link_rows = conn.execute(
            f"""
            SELECT id, url, title, summary, intent, status, created_at
            FROM link_items
            WHERE {' AND '.join(link_where)}
            ORDER BY created_at DESC
            LIMIT ?
            """,
            tuple(link_params),
        ).fetchall()

        audit_where = ["timestamp LIKE ?"]
        audit_params: list[Any] = [f"{digest_date}%"]
        if workspace_id:
            audit_where.append("workspace_id = ?")
            audit_params.append(workspace_id)
        if canonical_user_id:
            audit_where.append("canonical_user_id = ?")
            audit_params.append(canonical_user_id)
        audit_params.append(max(1, int(args.limit * 2)))
        audit_rows = conn.execute(
            f"""
            SELECT id, action, status, detail, target_table, target_id,
                   actor_platform, actor_external_user_id, timestamp
            FROM action_audit
            WHERE {' AND '.join(audit_where)}
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            tuple(audit_params),
        ).fetchall()

    type_counts: dict[str, int] = {}
    for row in memory_rows:
        key = (row["memory_type"] or "unknown").strip() or "unknown"
        type_counts[key] = type_counts.get(key, 0) + 1

    lines: list[str] = [
        f"Daily digest {digest_date} (workspace={workspace_id or '-'}, canonical={canonical_user_id or '-'})",
        f"- memory_entries={len(memory_rows)}, link_items={len(link_rows)}, actions={len(audit_rows)}",
    ]
    if project:
        lines.append(f"- project filter: {project}")
    if topic:
        lines.append(f"- topic filter: {topic}")

    if type_counts:
        parts = ", ".join(f"{k}:{v}" for k, v in sorted(type_counts.items(), key=lambda item: item[0]))
        lines.append(f"- memory_types: {parts}")

    if memory_rows:
        lines.append("- key memories:")
        for row in memory_rows[:4]:
            brief = row["summary"] or summarize_text(row["content"], max_sentences=1, max_chars=160)
            lines.append(f"  [{row['memory_type']}] {brief}")

    if link_rows:
        lines.append("- key links:")
        for row in link_rows[:4]:
            title = row["title"] or row["url"]
            lines.append(f"  {title} | intent={row['intent']} | status={row['status']}")

    if audit_rows:
        lines.append("- latest writes/actions:")
        for row in audit_rows[:6]:
            actor = (
                f"{row['actor_platform']}:{row['actor_external_user_id']}"
                if row["actor_platform"] and row["actor_external_user_id"]
                else "-"
            )
            lines.append(f"  {row['timestamp']} | {row['action']} ({row['status']}) | actor={actor}")

    payload = {
        "ok": True,
        "date": digest_date,
        "workspace_id": workspace_id,
        "canonical_user_id": canonical_user_id or None,
        "provider": provider or None,
        "external_user_id": external_user_id or None,
        "project": project or None,
        "topic": topic or None,
        "counts": {
            "memory_entries": len(memory_rows),
            "link_items": len(link_rows),
            "audit_actions": len(audit_rows),
        },
        "memory_types": type_counts,
        "summary": "\n".join(lines),
        "memory_items": [dict(row) for row in memory_rows],
        "link_items": [dict(row) for row in link_rows],
        "audit_items": [dict(row) for row in audit_rows],
    }

    if args.output == "text":
        print(payload["summary"])
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Marketing Director bridge for identity mapping, long-term memory, and link intent",
    )
    parser.add_argument("--db-path", default=str(resolve_default_db_path()))

    sub = parser.add_subparsers(dest="command", required=True)

    init_cmd = sub.add_parser("init", help="Initialize sqlite store")
    init_cmd.set_defaults(handler=cmd_init)

    identity_upsert = sub.add_parser("identity-upsert", help="Upsert external identity mapping")
    identity_upsert.add_argument("--external-platform", required=True)
    identity_upsert.add_argument("--external-user-id", required=True)
    identity_upsert.add_argument("--canonical-user-id", required=True)
    identity_upsert.add_argument("--workspace-id", default="")
    identity_upsert.set_defaults(handler=cmd_identity_upsert)

    identity_resolve = sub.add_parser("identity-resolve", help="Resolve canonical user from platform id")
    identity_resolve.add_argument("--external-platform", required=True)
    identity_resolve.add_argument("--external-user-id", required=True)
    identity_resolve.add_argument("--workspace-id", default="")
    identity_resolve.set_defaults(handler=cmd_identity_resolve)

    identity_export = sub.add_parser(
        "identity-export-links",
        help="Export session.identityLinks payload for OpenClaw config",
    )
    identity_export.add_argument("--workspace-id", default="")
    identity_export.set_defaults(handler=cmd_identity_export_links)

    classify_cmd = sub.add_parser("classify-intent", help="Classify action intent from user text")
    classify_cmd.add_argument("--user-text", required=True)
    classify_cmd.set_defaults(handler=cmd_classify_intent)

    link_cmd = sub.add_parser("link-ingest", help="Fetch URL, summarize, classify intent")
    link_cmd.add_argument("--url", required=True)
    link_cmd.add_argument("--user-text", default="")
    link_cmd.add_argument("--provider", default="")
    link_cmd.add_argument("--external-user-id", default="")
    link_cmd.add_argument("--canonical-user-id", default="")
    link_cmd.add_argument("--workspace-id", default="")
    link_cmd.add_argument("--project", default="")
    link_cmd.add_argument("--topic", default="")
    link_cmd.add_argument("--timeout-sec", type=int, default=DEFAULT_TIMEOUT_SEC)
    link_cmd.add_argument("--max-read-bytes", type=int, default=DEFAULT_MAX_READ_BYTES)
    link_cmd.add_argument("--auto-resolve-canonical", action="store_true")
    link_cmd.add_argument("--save-link", action="store_true")
    link_cmd.add_argument("--confirm", action="store_true")
    link_cmd.add_argument("--output", choices=["json", "text"], default="json")
    link_cmd.set_defaults(handler=cmd_link_ingest)

    def add_save_common(cmd: argparse.ArgumentParser) -> None:
        cmd.add_argument("--content", default="")
        cmd.add_argument("--query", default="")
        cmd.add_argument("--summary", default="")
        cmd.add_argument("--canonical-user-id", default="")
        cmd.add_argument("--provider", default="")
        cmd.add_argument("--external-user-id", default="")
        cmd.add_argument("--auto-resolve-canonical", action="store_true")
        cmd.add_argument("--workspace-id", default="")
        cmd.add_argument("--project", default="")
        cmd.add_argument("--topic", default="")
        cmd.add_argument("--source-kind", default="chat")
        cmd.add_argument("--source-ref", default="")
        cmd.add_argument("--confidence", type=float, default=0.75)
        cmd.add_argument("--allow-sensitive", action="store_true")
        cmd.add_argument("--confirm", action="store_true")
        cmd.add_argument("--dry-run", action="store_true")

    save_memory = sub.add_parser("save-memory", help="Save durable memory item")
    add_save_common(save_memory)
    save_memory.set_defaults(handler=lambda args: run_save_memory(args, "project_fact", "save_memory"))

    save_note = sub.add_parser("save-note", help="Save generic note")
    add_save_common(save_note)
    save_note.set_defaults(handler=lambda args: run_save_memory(args, "note", "save_note"))

    save_research = sub.add_parser("save-research-item", help="Save research finding")
    add_save_common(save_research)
    save_research.set_defaults(
        handler=lambda args: run_save_memory(args, "research_finding", "save_research_item")
    )

    save_competitor = sub.add_parser("save-competitor-fact", help="Save competitor fact")
    add_save_common(save_competitor)
    save_competitor.set_defaults(
        handler=lambda args: run_save_memory(args, "competitor_fact", "save_competitor_fact")
    )

    save_pr = sub.add_parser("save-pr-context", help="Save PR/brand context")
    add_save_common(save_pr)
    save_pr.set_defaults(handler=lambda args: run_save_memory(args, "pr_context", "save_pr_context"))

    retrieve_cmd = sub.add_parser("retrieve-context", help="Retrieve relevant long-term context")
    retrieve_cmd.add_argument("--query", default="")
    retrieve_cmd.add_argument("--canonical-user-id", default="")
    retrieve_cmd.add_argument("--provider", default="")
    retrieve_cmd.add_argument("--external-user-id", default="")
    retrieve_cmd.add_argument("--auto-resolve-canonical", action="store_true")
    retrieve_cmd.add_argument("--workspace-id", default="")
    retrieve_cmd.add_argument("--project", default="")
    retrieve_cmd.add_argument("--topic", default="")
    retrieve_cmd.add_argument("--limit", type=int, default=8)
    retrieve_cmd.add_argument("--output", choices=["json", "text"], default="json")
    retrieve_cmd.set_defaults(handler=cmd_retrieve_context)

    audit_cmd = sub.add_parser("audit-list", help="List recent audit entries")
    audit_cmd.add_argument("--limit", type=int, default=20)
    audit_cmd.add_argument("--workspace-id", default="")
    audit_cmd.add_argument("--canonical-user-id", default="")
    audit_cmd.set_defaults(handler=cmd_audit_list)

    digest_cmd = sub.add_parser("daily-digest", help="Build short daily digest from stored memory/links/audit")
    digest_cmd.add_argument("--date", default="")
    digest_cmd.add_argument("--workspace-id", default="")
    digest_cmd.add_argument("--canonical-user-id", default="")
    digest_cmd.add_argument("--provider", default="")
    digest_cmd.add_argument("--external-user-id", default="")
    digest_cmd.add_argument("--auto-resolve-canonical", action="store_true")
    digest_cmd.add_argument("--project", default="")
    digest_cmd.add_argument("--topic", default="")
    digest_cmd.add_argument("--limit", type=int, default=12)
    digest_cmd.add_argument("--output", choices=["json", "text"], default="json")
    digest_cmd.set_defaults(handler=cmd_daily_digest)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    handler = getattr(args, "handler", None)
    if not handler:
        parser.print_help()
        return 2

    try:
        return int(handler(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # pragma: no cover - defensive path
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
