import os
import re
import json
import requests
import zipfile

DOCX_FILE = "/home/ncthang/CongThang/AI-Marketing/[NeoLab _ ODE] KỊCH BẢN REVIEW BĐS NB TTL.docx"
ANYTHING_API = "http://localhost:3001/api/v1"
API_KEY = "RK5ZX71-6X7MQZR-MJS6FX7-JNBJQ7S"
HEADERS = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}
WORKSPACE = "marketing-test"

def extract_docx(filepath):
    try:
        with zipfile.ZipFile(filepath) as z:
            xml_content = z.read("word/document.xml").decode("utf-8")
            parts = re.findall(r'<w:t[^>]*>([^<]+)</w:t>', xml_content)
            text = ' '.join(p.strip() for p in parts if p.strip())
            return text
    except Exception as e:
        print(f"Error reading docx: {e}")
        return ""

def ingest():
    print("1. Extracting script content...")
    raw_text = extract_docx(DOCX_FILE)
    if not raw_text:
        print("Empty extraction!")
        return

    # Add explicit classification header
    formatted_text = (
        "[KNOWLEDGE_TYPE: SCRIPT_REFERENCE]\n"
        "[CONTENT_TYPE: REVIEW_VIDEO_SCRIPT]\n"
        "[PROJECT: NOBLE_PALACE_TAY_THANG_LONG]\n\n"
        "--- NỘI DUNG KỊCH BẢN MẪU ---\n\n"
    ) + raw_text

    print(f"Extracted {len(formatted_text)} chars.")
    
    print("2. Uploading as Raw Text to AnythingLLM...")
    upload_res = requests.post(
        f"{ANYTHING_API}/document/raw-text",
        headers=HEADERS,
        json={
            "textContent": formatted_text,
            "metadata": {
                "title": "[SCRIPT_REFERENCE] Kich ban review BDS Noble Palace TTL.txt",
                "knowledge_type": "SCRIPT_REFERENCE"
            }
        }
    )
    if not upload_res.ok:
        print(f"Failed to upload: {upload_res.text}")
        return
    
    upload_data = upload_res.json()
    documents = upload_data.get("documents", [])
    if not documents:
        print("No documents returned in upload response")
        return
        
    doc_location = documents[0]["location"]
    print(f"Uploaded location: {doc_location}")

    print(f"3. Adding to workspace '{WORKSPACE}'...")
    add_res = requests.post(
        f"{ANYTHING_API}/workspace/{WORKSPACE}/update-embeddings",
        headers=HEADERS,
        json={
            "adds": [doc_location],
            "deletes": []
        }
    )
    
    if add_res.ok:
        print("Success! Document ingested into RAG.")
    else:
        print(f"Failed to add to workspace: {add_res.text}")

if __name__ == "__main__":
    ingest()
