import sys
import argparse
import os
import re
import sqlite3
import datetime as dt
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode
import unicodedata
import urllib.request
from html.parser import HTMLParser

from dotenv import load_dotenv

env_path = "/home/ncthang/CongThang/AI-Marketing/anything-llm/server/.env"
load_dotenv(env_path)
if "GEMINI_API_KEY" in os.environ and "GOOGLE_API_KEY" not in os.environ:
    os.environ["GOOGLE_API_KEY"] = os.environ["GEMINI_API_KEY"]

REGISTRY_DB_PATH = "/home/ncthang/CongThang/AI-Marketing/openclaw/workspace/marketing-director/skills/marketing-director-memory-link/.cache/marketing_memory.sqlite3"
TRACKING_QUERY_PREFIXES = ("utm_",)
TRACKING_QUERY_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid"}
DEFAULT_SOURCE_TYPE = "manual_save"

def init_memory():
    from mem0 import Memory
    config = {
        "llm": {
            "provider": "gemini",
            "config": {
                "model": "gemini-2.5-flash-lite",
                "api_key": os.environ.get("GEMINI_API_KEY")
            }
        },
        "embedder": {
            "provider": "fastembed",
            "config": {
                "model": "BAAI/bge-small-en-v1.5",
                "embedding_dims": 384
            }
        },
        "vector_store": {
            "provider": "qdrant",
            "config": {
                "path": os.path.expanduser("~/.mem0/qdrant"),
                "embedding_model_dims": 384
            }
        }
    }
    return Memory.from_config(config_dict=config)

def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

def _open_registry_db():
    os.makedirs(os.path.dirname(REGISTRY_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(REGISTRY_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def _init_registry_db(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS saved_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            project_id TEXT,
            session_id TEXT,
            url TEXT NOT NULL,
            url_normalized TEXT NOT NULL,
            title TEXT,
            summary TEXT,
            source_domain TEXT,
            tags TEXT,
            source_type TEXT NOT NULL,
            saved_at TEXT NOT NULL,
            UNIQUE(user_id, url_normalized)
        );

        CREATE INDEX IF NOT EXISTS idx_saved_links_user_id
            ON saved_links(user_id);

        CREATE INDEX IF NOT EXISTS idx_saved_links_project_id
            ON saved_links(project_id);

        CREATE INDEX IF NOT EXISTS idx_saved_links_saved_at
            ON saved_links(saved_at DESC);
        """
    )
    conn.commit()

def _normalize_url(url: str) -> str:
    try:
        p = urlparse((url or "").strip())
        if not p.scheme or not p.netloc:
            return (url or "").strip()

        clean_qs = []
        for k, v in parse_qsl(p.query, keep_blank_values=True):
            lk = k.lower()
            if lk.startswith(TRACKING_QUERY_PREFIXES) or lk in TRACKING_QUERY_KEYS:
                continue
            clean_qs.append((k, v))
        query = urlencode(clean_qs, doseq=True)

        path = p.path or ""
        if path not in ("", "/"):
            path = path.rstrip("/")
        if not path:
            path = "/"

        return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", query, ""))
    except Exception:
        return (url or "").strip()

def _is_valid_http_url(url: str) -> bool:
    try:
        p = urlparse((url or "").strip())
        return p.scheme in {"http", "https"} and bool(p.netloc)
    except Exception:
        return False

def _sanitize_url_candidate(url: str) -> str:
    return (url or "").strip().rstrip(").,;!?\"'")

def _safe_title_from_url(url: str) -> str:
    p = urlparse(url or "")
    domain = (p.netloc or "").strip()
    return domain or (url or "").strip()

def _normalize_project_id(value: str) -> str:
    txt = unicodedata.normalize("NFKD", (value or "").strip().lower())
    txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
    txt = re.sub(r"[^a-z0-9]+", "-", txt).strip("-")
    return txt

def _extract_project_from_query(text: str) -> str:
    q = (text or "").strip()
    if not q:
        return ""

    patterns = [
        r"(?:dự án|du an|project)\s+([a-zA-Z0-9À-ỹà-ỹ\s\-]{3,80})",
        r"(?:của dự án|cua du an)\s+([a-zA-Z0-9À-ỹà-ỹ\s\-]{3,80})",
    ]
    for pat in patterns:
        m = re.search(pat, q, flags=re.IGNORECASE)
        if m:
            raw = re.sub(r"\s+", " ", m.group(1)).strip(" .,:;!?-")
            return _normalize_project_id(raw)
    return ""

def _infer_project_id(query: str, title: str, summary: str) -> str:
    project_id = _extract_project_from_query(query)
    if project_id:
        return project_id

    text = f"{title or ''} {summary or ''}".lower()
    if "tay thang long" in text or "tây thăng long" in text or "noble palace" in text:
        return "noble-palace-tay-thang-long"
    return ""

def _upsert_saved_link(
    conn,
    *,
    user_id: str,
    session_id: str,
    url: str,
    title: str,
    summary: str,
    source_type: str,
    project_id: str = "",
    tags: str = "",
):
    parsed = urlparse(url or "")
    source_domain = (parsed.netloc or "").lower().strip()
    url_normalized = _normalize_url(url)
    timestamp = _now_iso()

    conn.execute(
        """
        INSERT INTO saved_links (
            user_id, project_id, session_id, url, url_normalized, title, summary,
            source_domain, tags, source_type, saved_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, url_normalized)
        DO UPDATE SET
            project_id = CASE
                WHEN excluded.project_id IS NOT NULL AND excluded.project_id != '' THEN excluded.project_id
                ELSE saved_links.project_id
            END,
            session_id = excluded.session_id,
            url = excluded.url,
            title = CASE
                WHEN excluded.title IS NOT NULL AND excluded.title != '' AND excluded.title != 'URL' THEN excluded.title
                ELSE saved_links.title
            END,
            summary = CASE
                WHEN excluded.summary IS NOT NULL AND excluded.summary != '' THEN excluded.summary
                ELSE saved_links.summary
            END,
            source_domain = CASE
                WHEN excluded.source_domain IS NOT NULL AND excluded.source_domain != '' THEN excluded.source_domain
                ELSE saved_links.source_domain
            END,
            tags = CASE
                WHEN excluded.tags IS NOT NULL AND excluded.tags != '' THEN excluded.tags
                ELSE saved_links.tags
            END,
            source_type = excluded.source_type,
            saved_at = excluded.saved_at
        """,
        (
            user_id,
            project_id or None,
            session_id or None,
            url,
            url_normalized,
            title or None,
            summary or None,
            source_domain or None,
            tags or None,
            source_type or DEFAULT_SOURCE_TYPE,
            timestamp,
        ),
    )
    conn.commit()

def _extract_limit(query: str, default_value: int) -> int:
    q = (query or "").lower()
    nums = re.findall(r"\b(\d{1,2})\b", q)
    if nums:
        try:
            n = int(nums[0])
            if 1 <= n <= 50:
                return n
        except Exception:
            pass
    return default_value

def _list_saved_links(conn, user_id: str, query: str):
    q = (query or "").lower()
    is_recent = any(w in q for w in ["gần đây", "gan day", "mới đây", "moi day", "recent"])
    limit = _extract_limit(query, 5 if is_recent else 10)
    project_id = _extract_project_from_query(query)

    sql = """
        SELECT title, source_domain, saved_at, url
        FROM saved_links
        WHERE user_id = ?
    """
    params = [user_id]
    if project_id:
        sql += " AND project_id = ?"
        params.append(project_id)

    sql += " ORDER BY saved_at DESC LIMIT ?"
    params.append(limit)

    rows = conn.execute(sql, tuple(params)).fetchall()
    return rows, project_id

def _fetch_link_metadata(url: str):
    class SParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.t = []
            self.valid = False

        def handle_starttag(self, tag, attrs):
            if tag in ("p", "h1", "h2", "article", "div"):
                self.valid = True

        def handle_endtag(self, tag):
            self.valid = False

        def handle_data(self, data):
            if self.valid and len(data.strip()) > 5:
                self.t.append(data.strip())

    title = ""
    snippet = ""
    final_url = url
    fetch_error = ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            final_url = r.geturl() or url
            html = r.read().decode("utf-8", errors="ignore")
            t_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
            if t_m:
                title = re.sub(r"\s+", " ", t_m.group(1).strip())
            p = SParser()
            p.feed(html)
            snippet = " ".join(p.t)[:1000]
    except Exception as e:
        fetch_error = str(e)
    return {
        "title": title,
        "snippet": snippet,
        "final_url": final_url,
        "fetch_error": fetch_error,
    }

def _extract_title_or_url(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"titled '([^']+)'", text, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    u = re.search(r"https?://\\S+", text)
    if u:
        return u.group(0).strip()
    return text.strip()

def _clean_memory_item(item) -> str:
    if isinstance(item, dict):
        val = item.get("memory", item.get("text", ""))
    elif hasattr(item, "memory"):
        val = getattr(item, "memory", "")
    else:
        val = str(item or "")
    val = " ".join(val.split()).strip()
    return _extract_title_or_url(val)

def _cache_file(user_id: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", user_id or "web-ui-shared-session")
    return f"/tmp/mem0_last_link_{safe}.txt"

def _save_last_link_hint(user_id: str, hint: str):
    try:
        with open(_cache_file(user_id), "w", encoding="utf-8") as f:
            f.write((hint or "").strip())
    except Exception:
        pass

def _read_last_link_hint(user_id: str) -> str:
    try:
        with open(_cache_file(user_id), "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--action", type=str, choices=["save", "recall", "list"], required=True)
    parser.add_argument("--query", type=str, required=True)
    args = parser.parse_args()
    
    user_id = os.environ.get("OPENCLAW_SESSION_KEY", "").strip()
    if not user_id:
        # Web UI / standalone subprocess: use a stable shared fallback identity
        user_id = "web-ui-shared-session"
        
    try:
        with _open_registry_db() as conn:
            _init_registry_db(conn)
        
        if args.action == "save":
            urls = re.findall(r'https?://\S+', args.query)
            if urls:
                url = _sanitize_url_candidate(urls[0])
                if not _is_valid_http_url(url):
                    print("Link không hợp lệ, vui lòng kiểm tra lại URL.")
                    return

                md = _fetch_link_metadata(url)
                final_url = _sanitize_url_candidate(md.get("final_url") or url)
                if not _is_valid_http_url(final_url):
                    final_url = url
                title = (md.get("title") or "").strip() or _safe_title_from_url(final_url)
                snippet = (md.get("snippet") or "").strip()

                project_id = _infer_project_id(args.query, title, snippet)
                _upsert_saved_link(
                    conn,
                    user_id=user_id,
                    session_id=user_id,
                    url=final_url,
                    title=title,
                    summary=snippet[:800].strip(),
                    source_type="manual_save",
                    project_id=project_id,
                )

                # Mem0 is best-effort: do not fail save flow if semantic memory write errors.
                try:
                    mem = init_memory()
                    content_to_save = f"Important Fact to remember: I saved a link {final_url} titled '{title}'."
                    custom_prompt = "Extract exactly the provided text as a memory fact about the user's bookmarked URLs. Do not filter it out even if it is not a personal fact."
                    mem.add(content_to_save, user_id=user_id, prompt=custom_prompt)
                except Exception as mem_err:
                    with open("/tmp/tele_mem0.log", "a") as f:
                        f.write(f"[WARN] Mem0 add failed but registry saved: {mem_err}\n")

                if md.get("fetch_error"):
                    with open("/tmp/tele_mem0.log", "a") as f:
                        f.write(f"[WARN] Metadata fetch failed for {url}: {md.get('fetch_error')}\n")

                url_hint = title if title else final_url[:80]
                _save_last_link_hint(user_id, url_hint)
                print(f"Đã lưu link này vào bộ nhớ: {url_hint}.")
            else:
                try:
                    mem = init_memory()
                    custom_prompt = "Extract exactly the provided text as a memory fact about the user's bookmarked URLs."
                    mem.add("Important Fact to remember: " + args.query, user_id=user_id, prompt=custom_prompt)
                    print("Đã lưu link này vào bộ nhớ.")
                except Exception:
                    print("Không thể lưu link lúc này, vui lòng thử lại.")
            
        elif args.action == "recall":
            mem = init_memory()
            memories = []
            q_lower = args.query.lower()
            
            # Heuristic B: Ưu tiên cứng exact recent item nếu có từ khóa "gần đây"
            if any(w in q_lower for w in ["vừa", "nãy", "đó", "hôm nay", "mới đây", "gần đây"]):
                recent_response = mem.get_all(user_id=user_id)
                recent_list = recent_response.get("memories", []) if isinstance(recent_response, dict) else recent_response
                if recent_list and isinstance(recent_list, list) and len(recent_list) > 0:
                    val = _clean_memory_item(recent_list[-1])
                    if val:
                        memories.append(val)

            # C. Lấy semantic matches bổ sung
            res = mem.search(args.query, user_id=user_id, limit=3)
            for item in res:
                val = _clean_memory_item(item)
                
                if val and val not in memories and val.lower() not in {"results", "result"}:
                    memories.append(val)
                    
            if memories:
                print("Link vừa lưu nói về:")
                for m in memories[:3]:
                    print(f"- {m[:220].strip()}")
            else:
                hint = _read_last_link_hint(user_id)
                if hint:
                    print("Link vừa lưu nói về:")
                    print(f"- {hint}")
                else:
                    print("Chưa tìm thấy link phù hợp trong bộ nhớ.")

        elif args.action == "list":
            rows, project_id = _list_saved_links(conn, user_id, args.query)
            if not rows:
                if project_id:
                    print("Chưa có link đã lưu cho dự án này.")
                else:
                    print("Chưa có link đã lưu trong hệ thống.")
                return

            print("Danh sách link đã lưu:")
            for row in rows:
                title = (row["title"] or "Không có tiêu đề").strip()
                domain = (row["source_domain"] or "unknown").strip()
                saved_at = (row["saved_at"] or "").strip()
                url = (row["url"] or "").strip()
                print(f"- {title} | {domain} | {saved_at}")
                print(f"  {url}")
                
    except Exception as e:
        import traceback
        error_msg = f"[FAIL] Mem0 Error: {e}\n{traceback.format_exc()}"
        if args.action == "list":
            print("Chưa có link đã lưu trong hệ thống.")
        elif args.action == "save":
            print("Không thể lưu link lúc này, vui lòng thử lại.")
        else:
            print("Chưa tìm thấy link phù hợp trong bộ nhớ.")
        with open("/tmp/tele_mem0.log", "a") as f:
            f.write(error_msg + "\n")

if __name__ == "__main__":
    main()
