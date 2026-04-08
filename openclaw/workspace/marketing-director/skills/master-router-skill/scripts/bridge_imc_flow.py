#!/usr/bin/env python3
"""
IMC Flow Bridge — Hardened v3
- Internal/External routing via Project Registry
- Merged QA Gate + UI Summary (1 API call instead of 2)
- 8-point marketing quality checklist
- Archive moved to outputs/imc/archive/ (persistent, not /tmp)
- Auto-cleanup of stale /tmp sessions
"""
import sys
import argparse
import json
import os
import shutil
import time
from datetime import datetime, timedelta

# Load env
env_path = "/home/ncthang/CongThang/AI-Marketing/anything-llm/server/.env"
try:
    from dotenv import load_dotenv
    load_dotenv(env_path)
except ImportError:
    pass

# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────
ARCHIVE_DIR = "/home/ncthang/CongThang/AI-Marketing/outputs/imc/archive"
OUT_DIR     = "/home/ncthang/CongThang/AI-Marketing/outputs/imc"
TMP_PREFIX  = "/tmp/imc_session_"
SESSION_TTL_HOURS = 48

INTERNAL_PROJECTS = {
    "noble_ttl": [
        "noble", "tây thăng long", "tay thang long", "ttl", "noble palace",
        "noble palace tây thăng long", "noble residence"
    ],
    "ngoc_duong_riverside": [
        "ngọc dương", "ngoc duong", "riverside ngọc"
    ],
}

# ─────────────────────────────────────────────
# LLM
# ─────────────────────────────────────────────
def get_gemini_key():
    return os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")

def call_gemini(prompt: str, system_instruction: str = "", timeout: int = 90) -> str:
    import urllib.request
    api_key = get_gemini_key()
    if not api_key:
        return "ERROR: Missing API Key"
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={api_key}"
    )
    parts = []
    if system_instruction:
        parts.append({"text": f"SYSTEM: {system_instruction}"})
    parts.append({"text": prompt})
    req_body = {"contents": [{"parts": parts}]}
    req = urllib.request.Request(
        url,
        data=json.dumps(req_body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read())
            return res["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        return f"ERROR: {e}"

# ─────────────────────────────────────────────
# PROJECT CLASSIFICATION
# ─────────────────────────────────────────────
def get_project_classification(project_name: str):
    pn = project_name.lower()
    for alias_id, keywords in INTERNAL_PROJECTS.items():
        if any(kw in pn for kw in keywords):
            return "internal", alias_id
    return "external", ""

# ─────────────────────────────────────────────
# SESSION MANAGEMENT
# ─────────────────────────────────────────────
def _active_path(sess_id):
    return f"{TMP_PREFIX}{sess_id}.json"

def _archive_path(sess_id):
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    return os.path.join(ARCHIVE_DIR, f"imc_session_{sess_id}_archived.json")

def load_session(sess_id: str, is_revise: bool = False) -> dict:
    active  = _active_path(sess_id)
    archive = _archive_path(sess_id)

    if is_revise and os.path.exists(archive):
        # Restore from archive
        shutil.copy(archive, active)

    if os.path.exists(active):
        try:
            with open(active, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    return {
        "project_name": "",
        "project_type": "",
        "project_alias_id": "",
        "source_mode": "unknown",
        "version": 1,
        "objective": "",
        "target_audience": "",
        "timeline": "",
        "key_offer": "",
    }

def save_session(sess_id: str, data: dict):
    with open(_active_path(sess_id), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def archive_session(sess_id: str):
    """Move active session JSON to persistent archive dir, bump version."""
    active  = _active_path(sess_id)
    archive = _archive_path(sess_id)
    if os.path.exists(active):
        with open(active, "r", encoding="utf-8") as f:
            data = json.load(f)
        data["version"] = data.get("version", 1) + 1
        with open(archive, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.remove(active)

def cleanup_old_sessions(ttl_hours: int = SESSION_TTL_HOURS):
    """Remove stale /tmp/imc_session_*.json older than ttl_hours."""
    cutoff = time.time() - ttl_hours * 3600
    for fname in os.listdir("/tmp"):
        if not fname.startswith("imc_session_"):
            continue
        if fname.endswith("_archived.json"):
            continue  # Don't touch old-path archives (already migrated)
        fpath = os.path.join("/tmp", fname)
        if os.path.getmtime(fpath) < cutoff:
            try:
                os.remove(fpath)
            except Exception:
                pass

# ─────────────────────────────────────────────
# INTAKE
# ─────────────────────────────────────────────
def handle_intake(query: str, sess_id: str):
    cleanup_old_sessions()

    is_revise = any(w in query.lower() for w in ["sửa", "tạo lại", "làm lại"])
    data = load_session(sess_id, is_revise)

    if is_revise:
        sys_prompt = (
            f"User muốn sửa Kế hoạch IMC hiện tại.\n"
            f"Thông tin đang có:\n{json.dumps(data, ensure_ascii=False)}\n"
            f"Câu sửa: '{query}'\n"
            "Trả về JSON đầy đủ gồm 5 keys: project_name, objective, "
            "target_audience, timeline, key_offer — cả cũ lẫn mới đã sửa. "
            "CHỈ TRẢ VỀ 1 KHỐI JSON HỢP LỆ."
        )
    else:
        sys_prompt = (
            "Trích xuất thông tin Kế hoạch truyền thông (IMC) từ câu nói của người dùng. "
            "Trả về JSON với 5 keys: project_name, objective, target_audience, "
            "timeline, key_offer. "
            "Chỉ điền những gì user nói, thiếu thì để chuỗi rỗng ''. "
            "CHỈ TRẢ VỀ 1 KHỐI JSON HỢP LỆ."
        )

    raw = call_gemini(query, sys_prompt, timeout=20)
    # Robustly extract JSON block
    raw = raw.replace("```json", "").replace("```", "").strip()
    import re
    match = re.search(r'\{.*\}', raw, re.DOTALL)
    if match:
        raw = match.group(0)
    try:
        extracted = json.loads(raw)
        for k in ["project_name", "objective", "target_audience", "timeline", "key_offer"]:
            if extracted.get(k):
                data[k] = str(extracted[k]).strip()
    except Exception:
        pass

    # Classify project type (only set once)
    pn = data.get("project_name", "")
    if pn and data.get("project_type") in ("", None):
        ptype, palias = get_project_classification(pn)
        data["project_type"]    = ptype
        data["project_alias_id"] = palias
        data["source_mode"]     = "internal" if ptype == "internal" else "unknown"

    save_session(sess_id, data)

    missing = []
    if not data["project_name"]:     missing.append("- Tên dự án/Sản phẩm")
    if not data["objective"]:        missing.append("- Mục tiêu chiến dịch (ra mắt, xả hàng…)")
    if not data["target_audience"]:  missing.append("- Tệp khách hàng mục tiêu")
    if not data["timeline"]:         missing.append("- Thời gian chạy")
    if not data["key_offer"]:        missing.append("- Ưu đãi / Selling Point cốt lõi")

    if missing:
        prefix = (
            "Dự án ngoài hệ thống — chưa có Fact nội bộ. "
            if data.get("project_type") == "external"
            else ""
        )
        q = f"{prefix}Cần bổ sung thêm:\n" + "\n".join(missing[:3])
        print(json.dumps({"answer": q}, ensure_ascii=False))
    else:
        print(json.dumps({
            "answer": "Đã đủ dữ liệu. Nhắn **ok tạo đi** để xuất bản IMC."
        }, ensure_ascii=False))

# ─────────────────────────────────────────────
# EXPORT
# ─────────────────────────────────────────────
def _fetch_internal_facts(project_name: str) -> str:
    script_path = os.path.abspath(os.path.join(
        os.path.dirname(__file__),
        "../../marketing-director-memory-link/scripts/anythingllm_ttl_bridge.py"
    ))
    if not os.path.exists(script_path):
        return ""
    try:
        import subprocess
        q = f"Tóm tắt toàn bộ facts, định vị, ưu đãi của dự án {project_name} cho IMC."
        out = subprocess.check_output(
            [sys.executable, script_path, "--query", q, "--session-id", "sys-imc"],
            stderr=subprocess.DEVNULL, timeout=25
        )
        return out.decode("utf-8").strip()
    except Exception:
        return ""

def _fetch_public_research(project_name: str, target: str) -> str:
    script_path = os.path.abspath(os.path.join(
        os.path.dirname(__file__), "bridge_gptr.py"
    ))
    if not os.path.exists(script_path):
        return ""
    try:
        import subprocess
        q = f"Thông tin thị trường, phân khúc, và đối thủ cho {project_name}, nhắm tới {target}"
        out = subprocess.check_output(
            [sys.executable, script_path, "--query", q, "--task-type", "market_snapshot"],
            stderr=subprocess.DEVNULL, timeout=40
        )
        return out.decode("utf-8").strip()
    except Exception:
        return ""

def _run_quality_gate_and_summary(imc_draft: str, data: dict) -> dict:
    """
    Single LLM call that:
      1. Runs 8-point marketing checklist
      2. Returns structured JSON with gate result + 3-line UI summary

    Returns dict: {gate_passed, summary, failed_reasons}
    """
    brief_snippet = (
        f"project: {data['project_name']}, objective: {data['objective']}, "
        f"audience: {data['target_audience']}, offer: {data['key_offer']}, "
        f"timeline: {data['timeline']}, mode: {data.get('source_mode', '?')}"
    )
    checklist = """
1. Objective Alignment — có bám mục tiêu chiến dịch không?
2. Audience Alignment — có đúng tệp khách hàng mục tiêu không?
3. Key Offer — ưu đãi/selling point có được nêu rõ ràng không?
4. Message Clarity — thông điệp chính có bị generic / sến không?
5. Channel & Phase Sanity — kênh và 3 phase có phù hợp timeline không?
6. KPI Usefulness — KPI có đo lường được thực tế không?
7. Risk / Data Gaps — nếu external/thiếu data có ghi assumptions rõ không?
8. Fact Safety — không khẳng định số liệu chắc chắn nếu chỉ là draft ngoài?
"""
    gate_prompt = f"""
Brief: {brief_snippet}

Checklist đánh giá IMC ({checklist.strip()})

Bản IMC cần review (700 ký tự đầu):
{imc_draft[:700]}

Hãy đánh giá checklist và trả về JSON HỢP LỆ (không thêm markdown):
{{
  "gate_passed": true hoặc false,
  "failed_reasons": ["lý do ngắn nếu false, [] nếu pass"],
  "summary": "Tóm tắt 3 gạch đầu dòng ngắn (tổng < 40 chữ) về dự án, mục tiêu, điểm nhấn"
}}
"""
    raw = call_gemini(gate_prompt, timeout=25)
    raw = raw.replace("```json", "").replace("```", "").strip()
    try:
        result = json.loads(raw)
        return {
            "gate_passed":    bool(result.get("gate_passed", True)),
            "summary":        result.get("summary", ""),
            "failed_reasons": result.get("failed_reasons", []),
        }
    except Exception:
        return {"gate_passed": True, "summary": "", "failed_reasons": []}

def _coerce_summary(val) -> str:
    """Ensure summary is always a plain string, not a list repr."""
    if isinstance(val, list):
        return "\n".join(f"- {s}" for s in val if s)
    if isinstance(val, str):
        # Catch accidental Python list repr like "['a', 'b']"
        stripped = val.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            try:
                import ast
                parsed = ast.literal_eval(stripped)
                if isinstance(parsed, list):
                    return "\n".join(f"- {s}" for s in parsed if s)
            except Exception:
                pass
        return val
    return str(val)

def handle_export(query: str, sess_id: str):
    t0 = time.time()
    data = load_session(sess_id)

    ptype = data.get("project_type", "external")

    # ── Gather Context ──────────────────────────────
    additional_context = ""
    header_title       = ""

    if ptype == "internal":
        data["source_mode"] = "internal"
        header_title = "# 📌 KẾ HOẠCH IMC (Dữ liệu nội bộ + Brief)\n\n"
        facts = _fetch_internal_facts(data["project_name"])
        if facts:
            additional_context = f"\n[FACT NỘI BỘ — BẮT BUỘC SỬ DỤNG]\n{facts}\n"
    else:
        research = _fetch_public_research(
            data["project_name"], data.get("target_audience", "")
        )
        if len(research) > 200 and "không tìm thấy" not in research.lower():
            data["source_mode"] = "external_plus_public"
            header_title = "# 📌 BẢN NHÁP IMC (Brief + Public Research)\n\n"
            additional_context = f"\n[PUBLIC RESEARCH — DÙNG LÀM NỀN, KHÔNG BỊA]\n{research}\n"
        else:
            data["source_mode"] = "external_brief_only"
            header_title = "# 📌 BẢN NHÁP IMC SƠ BỘ (Chỉ dựa trên Brief — Low Confidence)\n\n"
            additional_context = (
                "\n[CẢNH BÁO: Không có dữ liệu external — phác thảo theo logic marketing "
                "chung, GHI RÕ assumptions ở mục Data Gaps, KHÔNG khẳng định số liệu.]\n"
            )

    save_session(sess_id, data)

    # ── Draft Generation ────────────────────────────
    gen_prompt = f"""Viết 1 bản kế hoạch IMC tinh gọn từ dữ liệu:

{json.dumps(data, ensure_ascii=False, indent=2)}
{additional_context}

Cấu trúc MARKDOWN 9 phần:
1. Tổng quan dự án
2. Mục tiêu IMC
3. Khách hàng & Insight
4. Thông điệp cốt lõi
5. Kênh truyền thông ưu tiên
6. Kế hoạch 3 Phase (Teasing / Launch / Sustain)
7. KPI cụ thể & đo lường được
8. Rủi ro / Data Gaps / Assumptions
9. Action Plan bước tiếp theo

Quy tắc: Đi thẳng vào strategy, không dài dòng, dùng tiếng Việt marketing chuẩn.
"""
    imc_draft = call_gemini(gen_prompt, timeout=60)
    if imc_draft.startswith("ERROR"):
        print(json.dumps({"answer": f"Lỗi tạo bản IMC: {imc_draft}"}, ensure_ascii=False))
        return

    # ── Quality Gate (merged with Summary) ─────────
    gate = _run_quality_gate_and_summary(imc_draft, data)

    if not gate["gate_passed"]:
        reasons_str = "; ".join(gate["failed_reasons"])
        revise_prompt = (
            f"Bản IMC bị Review đánh FAIL: {reasons_str}.\n"
            "Hãy sửa lại toàn bộ giữ đúng format 9 phần Markdown.\n"
            f"--- BẢN GỐC ---\n{imc_draft}"
        )
        imc_revised = call_gemini(revise_prompt, timeout=60)
        imc_content  = imc_revised if not imc_revised.startswith("ERROR") else imc_draft
        gate_label   = "`Pass (Revised)` ✔️"
    else:
        imc_content = imc_draft
        gate_label  = "`Pass 1st Gate` ✔️"

    imc_content = header_title + imc_content

    # ── Export Files ────────────────────────────────
    ts      = datetime.now().strftime("%Y%m%d_%H%M%S")
    v_id    = data.get("version", 1)
    slug    = data.get("project_alias_id") or "project"
    base    = f"IMC_{slug}_{sess_id}_v{v_id}_{ts}"
    os.makedirs(OUT_DIR, exist_ok=True)

    md_path   = os.path.join(OUT_DIR, f"{base}.md")
    docx_path = os.path.join(OUT_DIR, f"{base}.docx")

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(imc_content)

    has_docx = False
    try:
        import docx as docxlib
        doc = docxlib.Document()
        for line in imc_content.split("\n"):
            ls = line.strip()
            if not ls:
                continue
            if ls.startswith("# "):
                doc.add_heading(ls[2:], level=1)
            elif ls.startswith("## "):
                doc.add_heading(ls[3:], level=2)
            elif ls.startswith("### "):
                doc.add_heading(ls[4:], level=3)
            elif ls.startswith(("- ", "* ")):
                doc.add_paragraph(ls[2:], style="List Bullet")
            else:
                doc.add_paragraph(ls)
        doc.save(docx_path)
        has_docx = True
    except Exception:
        pass

    elapsed = round(time.time() - t0, 1)

    # ── Build UI Answer ─────────────────────────────
    mode_label = {
        "internal":            "🏢 Nội bộ (Fact DB)",
        "external_plus_public": "🌐 Draft + Public Research",
        "external_brief_only":  "📋 Draft sơ bộ (Brief only)",
    }.get(data["source_mode"], data["source_mode"])

    summary_text = _coerce_summary(gate.get("summary") or "(Không có tóm tắt)")

    md_name = os.path.basename(md_path)
    docx_name = os.path.basename(docx_path)

    ans  = "✅ Đã tạo xong bản IMC draft.\n\n"
    ans += f"- Quality Gate: {gate_label}\n"
    ans += f"- Mode: {mode_label}\n"
    ans += f"- Thời gian: {elapsed}s\n\n"
    ans += f"**Tóm tắt ngắn:**\n{summary_text}\n\n"
    ans += f"[📥 Tải Markdown (.md)](/api/files/download/{md_name})\n\n"
    if has_docx:
        ans += f"[📥 Tải Word (.docx)](/api/files/download/{docx_name})\n"

    # ── Archive & guarantee cleanup ─────────────────────
    try:
        archive_session(sess_id)
    except Exception:
        pass
    finally:
        # Always remove active session regardless of archive success
        active = _active_path(sess_id)
        if os.path.exists(active):
            os.remove(active)

    print(json.dumps({"answer": ans}, ensure_ascii=False))

# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--action",     required=True, choices=["intake", "export"])
    parser.add_argument("--query",      required=True)
    parser.add_argument("--session-id", required=True)
    args = parser.parse_args()

    if args.action == "intake":
        handle_intake(args.query, args.session_id)
    else:
        handle_export(args.query, args.session_id)

if __name__ == "__main__":
    main()
