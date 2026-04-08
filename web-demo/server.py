import os
import sys
import re
import subprocess
import json
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

app = Flask(__name__, static_folder='static')
CORS(app)

MASTER_ROUTER_PATH = "/home/ncthang/CongThang/AI-Marketing/openclaw/workspace/marketing-director/skills/master-router-skill/scripts/master_router.py"
PYTHON_BIN = sys.executable

@app.route('/')
def serve_index():
    from flask import make_response
    resp = make_response(send_from_directory('static', 'index.html'))
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp

@app.route('/api/files/download/<path:filename>')
def download_file(filename):
    import mimetypes
    from flask import send_file, abort
    out_dir = os.path.abspath("/home/ncthang/CongThang/AI-Marketing/outputs/imc")
    file_path = os.path.join(out_dir, filename)
    if not os.path.exists(file_path):
        abort(404)
    mime, _ = mimetypes.guess_type(filename)
    if not mime:
        mime = "application/octet-stream"
    return send_file(
        file_path,
        mimetype=mime,
        as_attachment=True,
        download_name=filename
    )

@app.route('/chat', methods=['POST'])
def chat():
    data = request.json
    if not data or 'message' not in data:
        return jsonify({"error": "Missing message"}), 400
        
    query = data['message']
    session_id = data.get('sessionId', 'web-demo-session')
    
    # Run master_router.py
    env = os.environ.copy()
    env['OPENCLAW_SESSION_KEY'] = session_id
    
    try:
        # Detect route internally for logging to UI
        from importlib.util import spec_from_file_location, module_from_spec
        spec = spec_from_file_location("master_router", MASTER_ROUTER_PATH)
        mr_module = module_from_spec(spec)
        spec.loader.exec_module(mr_module)
        route_intent = mr_module.classify_intent(query, session_id)
        
        # Execute
        result = subprocess.run(
            [PYTHON_BIN, MASTER_ROUTER_PATH, "--query", query, "--session-id", session_id],
            capture_output=True,
            text=True,
            env=env
        )
        
        output = result.stdout.strip()
        final_answer = ""
        
        # Strip  the entire CRAWLED_MARKDOWN block (raw crawler dump)
        if "CRAWLED_MARKDOWN:" in output:
            # Only keep lines before the crawler dump OR after a SUMMARY: marker
            parts = output.split("CRAWLED_MARKDOWN:")
            pre_crawl = parts[0]
            post_crawl = parts[-1] if len(parts) > 1 else ""
            # Try to find SUMMARY section after the crawl block
            summary_marker = None
            for marker in ["TÓM TẮT:", "SUMMARY:", "KẾT QUẢ:", "**Tóm tắt", "**Summary"]:
                if marker in post_crawl:
                    summary_marker = marker
                    break
            if summary_marker:
                output = pre_crawl + "\n" + post_crawl.split(summary_marker, 1)[1]
            else:
                # No summary found, use pre_crawl lines only (router/intent lines)
                output = pre_crawl
        
        for line in output.split('\n'):
            line = line.strip()
            if not line: continue
            if line.startswith('[ROUTER'): continue
            if line.startswith('[INTENT'): continue
            if line.startswith('[INIT]'): continue
            if line.startswith('[FETCH]'): continue
            if line.startswith('[SCRAPE]'): continue
            if line.startswith('[COMPLETE]'): continue
            if line.startswith('| '): continue  # crawl status: | ✓ | ⏱:
            if line.startswith('CRAWL'): continue
            if '⏱:' in line: continue
            if re.match(r'^https?://', line): continue  # bare URL lines
            if "master_router.py" in line: continue
            
            # Try parse JSON from bridge
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict) and "answer" in parsed:
                    final_answer += parsed["answer"] + "\n"
                    continue
            except json.JSONDecodeError:
                pass
                
            final_answer += line + "\n"
        
        final_answer = final_answer.strip()
        if not final_answer and result.stderr:
            final_answer = f"Error: {result.stderr}"
            
        return jsonify({
            "response": final_answer,
            "intent": route_intent,
            "raw_output": output
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8080)
