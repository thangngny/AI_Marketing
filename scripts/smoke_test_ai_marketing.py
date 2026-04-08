#!/usr/bin/env python3
import argparse
import json
import subprocess
import urllib.error
import urllib.request


def http_get(url: str, timeout: int):
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.getcode(), resp.read().decode("utf-8", errors="replace")


def http_post_json(url: str, payload: dict, timeout: int):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.getcode(), resp.read().decode("utf-8", errors="replace")


def check(name: str, ok: bool, detail: str):
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}: {detail}")
    return ok


def run_cmd(cmd: str, timeout: int = 15) -> tuple[int, str]:
    try:
        p = subprocess.run(
            cmd,
            shell=True,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        out = (p.stdout or "") + (p.stderr or "")
        return p.returncode, out.strip()
    except Exception as e:
        return 99, str(e)


def diagnose_ranking(timeout_s: int):
    print("\n--- DIAGNOSE RANKING ---")

    rc, out = run_cmd(
        "pgrep -af \"master_router.py|bridge_gptr.py|external_repos/gpt-researcher/.venv/bin/python\""
    )
    if rc == 0 and out:
        print("[DIAG] Active GPTR-related processes:")
        print(out)
    else:
        print("[DIAG] No GPTR-related process found")

    rc, out = run_cmd(
        "external_repos/gpt-researcher/.venv/bin/python -c \"import gpt_researcher; print('gpt_researcher_import_ok')\""
    )
    if rc == 0:
        print("[DIAG] GPTR import: OK")
    else:
        print("[DIAG] GPTR import: FAIL")
    if out:
        print(out)

    rc, out = run_cmd("tail -n 25 web-demo/server.log")
    if out:
        print("[DIAG] web-demo/server.log (last 25):")
        print(out)

    rc, out = run_cmd("tail -n 25 /tmp/tele_success.log 2>/dev/null || true")
    if out:
        print("[DIAG] /tmp/tele_success.log (last 25):")
        print(out)

    print(f"[DIAG] Ranking request timeout used: {timeout_s}s")


def main() -> int:
    p = argparse.ArgumentParser(description="Smoke test AI-Marketing web stack")
    p.add_argument("--host", default="127.0.0.1", help="Host for local checks")
    p.add_argument("--port-ui", type=int, default=8080, help="web-demo UI port")
    p.add_argument("--port-anything", type=int, default=3001, help="AnythingLLM port")
    p.add_argument("--port-gptr", type=int, default=8000, help="GPT-Researcher port")
    p.add_argument("--timeout", type=int, default=20, help="Timeout seconds for normal checks")
    p.add_argument("--gptr-timeout", type=int, default=45, help="Timeout seconds for ranking query")
    p.add_argument("--skip-gptr", action="store_true", help="Skip ranking query test")
    p.add_argument("--diagnose", action="store_true", help="Auto print diagnostics when ranking fails")
    args = p.parse_args()

    base_ui = f"http://{args.host}:{args.port_ui}"
    base_anything = f"http://{args.host}:{args.port_anything}"
    base_gptr = f"http://{args.host}:{args.port_gptr}"

    all_ok = True
    ranking_ok = True

    try:
        code, _ = http_get(f"{base_ui}/", args.timeout)
        all_ok &= check("UI root", code == 200, f"HTTP {code} ({base_ui}/)")
    except Exception as e:
        all_ok &= check("UI root", False, str(e))

    try:
        code, _ = http_get(f"{base_anything}/api/env-dump", args.timeout)
        all_ok &= check("AnythingLLM env", code == 200, f"HTTP {code} ({base_anything}/api/env-dump)")
    except Exception as e:
        all_ok &= check("AnythingLLM env", False, str(e))

    try:
        code, _ = http_get(f"{base_gptr}/", args.timeout)
        all_ok &= check("GPTR root", code == 200, f"HTTP {code} ({base_gptr}/)")
    except Exception as e:
        all_ok &= check("GPTR root", False, str(e))

    try:
        payload = {
            "message": "dự án noble palace tây thăng long có bao nhiêu căn?",
            "sessionId": "smoke-test-session",
        }
        code, body = http_post_json(f"{base_ui}/chat", payload, args.timeout)
        ok = code == 200
        detail = f"HTTP {code}"
        if ok:
            data = json.loads(body)
            ok = data.get("intent") == "internal_grounded_qa" and bool(data.get("response"))
            detail = f"intent={data.get('intent')} response_len={len(str(data.get('response', '')))}"
        all_ok &= check("E2E internal QA", ok, detail)
    except Exception as e:
        all_ok &= check("E2E internal QA", False, str(e))

    if args.skip_gptr:
        print("[SKIP] E2E ranking: skipped by --skip-gptr")
    else:
        try:
            payload = {
                "message": "top 5 dự án bất động sản mạnh nhất Việt Nam",
                "sessionId": "smoke-test-session",
            }
            code, body = http_post_json(f"{base_ui}/chat", payload, args.gptr_timeout)
            ok = code == 200
            detail = f"HTTP {code}"
            if ok:
                data = json.loads(body)
                resp = str(data.get("response", ""))
                ok = data.get("intent") == "ranking_recommendation" and len(resp.strip()) > 0
                detail = f"intent={data.get('intent')} response_len={len(resp)}"
            ranking_ok = ok
            all_ok &= check("E2E ranking", ok, detail)
        except TimeoutError:
            ranking_ok = False
            all_ok &= check("E2E ranking", False, "timed out")
        except urllib.error.URLError as e:
            ranking_ok = False
            all_ok &= check("E2E ranking", False, f"URLError: {e}")
        except Exception as e:
            ranking_ok = False
            all_ok &= check("E2E ranking", False, str(e))

    if args.diagnose and (not args.skip_gptr) and (not ranking_ok):
        diagnose_ranking(args.gptr_timeout)

    print("\nSUMMARY:", "PASS" if all_ok else "FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
