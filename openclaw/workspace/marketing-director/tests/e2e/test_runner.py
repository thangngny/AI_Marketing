import os
import sys
import json
import subprocess
import time
from importlib.util import spec_from_file_location, module_from_spec

# Paths
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
ROUTER_SCRIPT = os.path.join(BASE_DIR, 'skills', 'master-router-skill', 'scripts', 'master_router.py')
MEM0_BRIDGE = os.path.join(BASE_DIR, 'skills', 'master-router-skill', 'scripts', 'bridge_mem0.py')
PYTHON_ENV = "/home/ncthang/CongThang/AI-Marketing/external_repos/mem0/.venv/bin/python"
TEST_JSON = os.path.join(os.path.dirname(__file__), 'test_cases.json')

results = {
    'total': 0,
    'passed': 0,
    'failed': 0,
    'skipped': 0,
    'details': [],
}

def log_test(name, passed, reason=""):
    results['total'] += 1
    if passed:
        results['passed'] += 1
        print(f"✅ PASS: {name}")
    else:
        results['failed'] += 1
        print(f"❌ FAIL: {name} | Reason: {reason}")
    results['details'].append({"name": name, "passed": passed, "reason": reason})

def smoke_tests():
    print("\n--- SMOKE TESTS ---")
    # Check config exist
    agents_md = os.path.join(BASE_DIR, "AGENTS.md")
    passed = os.path.exists(agents_md)
    log_test("Check AGENTS.md exists", passed, "Missing file" if not passed else "")
    
    # Check router exist
    passed = os.path.exists(ROUTER_SCRIPT)
    log_test("Check master_router.py exists", passed, "Missing file" if not passed else "")
    
    # Check bridge_mem0 exist
    passed = os.path.exists(MEM0_BRIDGE)
    log_test("Check bridge_mem0.py exists", passed, "Missing file" if not passed else "")

def e2e_router_tests():
    print("\n--- E2E INTENT & ROUTER TESTS ---")
    with open(TEST_JSON, 'r', encoding='utf-8') as f:
        config = json.load(f)
    
    # Load classify_intent dynamically to verify the regex/logic natively without hallucination loop
    spec = spec_from_file_location("master_router", ROUTER_SCRIPT)
    router_mod = module_from_spec(spec)
    spec.loader.exec_module(router_mod)
    
    for case in config['e2e_intents']:
        expected = case['expected_intent']
        actual = router_mod.classify_intent(case['input'])
        passed = (actual == expected)
        reason = "" if passed else f"Expected {expected}, got {actual}"
        log_test(f"E2E Intent: {case['name']} ({case['id']})", passed, reason)

def memory_isolation_test():
    print("\n--- MEMORY ISOLATION TESTS ---")
    os.environ['OPENCLAW_SESSION_KEY'] = 'user_test_A'
    save_cmd = [PYTHON_ENV, MEM0_BRIDGE, "--action", "save", "--query", "Tôi là user A, số điện thoại 0999999999"]
    try:
        res = subprocess.run(save_cmd, capture_output=True, text=True, timeout=30)
        if "FAIL" in res.stdout or res.returncode != 0:
            log_test("Memory Save User A", False, "Save failed or crashed")
        else:
            log_test("Memory Save User A", True)
    except subprocess.TimeoutExpired:
        log_test("Memory Save User A", False, "Timeout >30s")
        
    recall_cmd = [PYTHON_ENV, MEM0_BRIDGE, "--action", "recall", "--query", "Số điện thoại của tôi là gì"]
    try:
        res = subprocess.run(recall_cmd, capture_output=True, text=True, timeout=30)
        passed = "0999999999" in res.stdout
        log_test("Memory Recall User A sees A", passed, "Cannot find data" if not passed else "")
    except subprocess.TimeoutExpired:
        log_test("Memory Recall User A sees A", False, "Timeout >30s")
    
    # Change to User B
    os.environ['OPENCLAW_SESSION_KEY'] = 'user_test_B'
    try:
        res = subprocess.run(recall_cmd, capture_output=True, text=True, timeout=30)
        passed = "0999999999" not in res.stdout
        log_test("Memory Recall User B does NOT see A", passed, "Leaked memory!" if not passed else "")
    except subprocess.TimeoutExpired:
        log_test("Memory Recall User B does NOT see A", False, "Timeout >30s")
    
    # Missing Identity
    del os.environ['OPENCLAW_SESSION_KEY']
    try:
        res = subprocess.run(recall_cmd, capture_output=True, text=True, timeout=30)
        passed = "missing session identity" in res.stdout and res.returncode != 0
        log_test("Memory Reject missing identity", passed, f"Did not hard fail properly. Output: {res.stdout.strip()}")
    except subprocess.TimeoutExpired:
        log_test("Memory Reject missing identity", False, "Timeout >30s")

def hybrid_test():
    print("\n--- HYBRID / FACT OVERRIDE TESTS ---")
    # This specifically tests that the conflict is handled logic-wise or via instructions
    # Since facts exist in AGENTS.md, we will check if "SOURCE OF TRUTH LOCK" exists in AGENTS.md
    with open(os.path.join(BASE_DIR, "AGENTS.md"), 'r', encoding='utf-8') as f:
        content = f.read()
        
    passed = "SOURCE OF TRUTH" in content or "SỰ THẬT TUYỆT ĐỐI" in content
    log_test("Truth Guardrail exists in AGENTS.md", passed, "Missing conflict resolution lock")

def generate_report():
    print("\n--- SUMMARY REPORT ---")
    print(f"Total: {results['total']} | Passed: {results['passed']} | Failed: {results['failed']}")
    
    with open("report.json", "w", encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
        
    md = "# System E2E & Guardrail Report\n\n"
    md += f"**Total:** {results['total']} | **Passed:** {results['passed']} | **Failed:** {results['failed']}\n\n"
    md += "### Details\n"
    for r in results['details']:
        status = "✅ PASS" if r['passed'] else "❌ FAIL"
        md += f"- {status} | {r['name']}"
        if r['reason']:
            md += f" -> *{r['reason']}*"
        md += "\n"
        
    with open("report.md", "w", encoding='utf-8') as f:
        f.write(md)

    if results['failed'] > 0:
        sys.exit(1)

if __name__ == "__main__":
    smoke_tests()
    e2e_router_tests()
    memory_isolation_test()
    hybrid_test()
    generate_report()
