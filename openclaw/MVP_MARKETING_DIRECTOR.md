# MVP: Giám đốc Marketing Chiến lược (OpenClaw + GPT Researcher)

## 1) Kiến trúc MVP đã chọn

- `OpenClaw` là lớp ngoài: channel routing + web dashboard + chat runtime.
- `GPT Researcher` chạy như service cục bộ (FastAPI tại `:8000`).
- OpenClaw gọi GPT Researcher thông qua skill script bridge:
  - `workspace/marketing-director/skills/marketing-director-gptr-bridge/scripts/gptr_bridge.py`
- Không sửa core OpenClaw và không thêm repo mới.

## 2) File đã tạo/cập nhật

- `openclaw/workspace/marketing-director/AGENTS.md`
- `openclaw/workspace/marketing-director/skills/marketing-director-gptr-bridge/SKILL.md`
- `openclaw/workspace/marketing-director/skills/marketing-director-gptr-bridge/scripts/gptr_bridge.py`
- `openclaw/examples/marketing-mvp/openclaw.marketing-mvp.json5`
- `openclaw/.env.marketing-mvp.example`
- `gpt-researcher/.env.marketing-mvp.example`

## 3) Setup env

### GPT Researcher

```bash
cd /home/ncthang/CongThang/AI-Marketing/gpt-researcher
cp .env.marketing-mvp.example .env
# điền OPENAI_API_KEY, TAVILY_API_KEY
```

### OpenClaw

```bash
cd /home/ncthang/CongThang/AI-Marketing/openclaw
cp .env.marketing-mvp.example .env
# điền OPENAI_API_KEY, TELEGRAM_BOT_TOKEN
```

## 4) Cấu hình OpenClaw

Copy sample config vào profile thực thi của OpenClaw:

```bash
mkdir -p ~/.openclaw
cp /home/ncthang/CongThang/AI-Marketing/openclaw/examples/marketing-mvp/openclaw.marketing-mvp.json5 ~/.openclaw/openclaw.json
```

Lưu ý:
- File sample đã trỏ sẵn workspace agent vào repo `openclaw/workspace/marketing-director`.
- Agent mặc định là `Giám đốc Marketing Chiến lược`.

## 5) Run từng service (Ubuntu)

### Start GPT Researcher API

```bash
cd /home/ncthang/CongThang/AI-Marketing/gpt-researcher
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### Start OpenClaw Gateway từ source

```bash
cd /home/ncthang/CongThang/AI-Marketing/openclaw
pnpm install
pnpm ui:build
pnpm gateway:watch
```

Web UI demo:
- mở `http://127.0.0.1:18789`

## 6) Test UI web OpenClaw

Checklist nhanh:
- Gateway chạy không lỗi schema config.
- Mở `http://127.0.0.1:18789` được.
- Agent mặc định hiển thị `Giám đốc Marketing Chiến lược`.

## 7) Test Telegram end-to-end (ưu tiên trước)

1. Tạo bot với `@BotFather`, lấy token, set vào `.env` hoặc config.
2. Nhắn bot lần đầu từ Telegram.
3. Duyệt pairing:

```bash
openclaw pairing list telegram
openclaw pairing approve telegram <CODE>
```

4. Gửi test message:
   - `Q&A`: "Brand positioning cho dự án Long Biên nên theo hướng nào?"
   - `Research`: "Research 10 đầu báo theo từ khóa dự án Long Biên"
   - `Competitor`: "Phân tích đối thủ cho dự án Long Biên"
   - `PR`: "Viết bài PR cho dự án Long Biên"

## 8) Test research keyword “dự án Long Biên”

### Test trực tiếp bridge script

```bash
cd /home/ncthang/CongThang/AI-Marketing/openclaw
python3 workspace/marketing-director/skills/marketing-director-gptr-bridge/scripts/gptr_bridge.py \
  --mode research \
  --query "research 10 đầu báo theo từ khóa dự án Long Biên"
```

Kỳ vọng:
- JSON có `mode: research`
- Có `research.top_sources` tối đa 10 URL
- Có `markdown` tóm tắt sạch

Lưu ý timeout bridge:
- Mặc định `gptr_bridge.py` dùng `240s`.
- Có thể override bằng env `GPT_RESEARCHER_TIMEOUT_SEC` hoặc cờ `--timeout-sec`.

## 9) Zalo: trạng thái và scaffold

- Trạng thái hiện tại từ docs OpenClaw: `experimental`, cần plugin `@openclaw/zalo`.
- Đã scaffold config tối thiểu trong sample `openclaw.marketing-mvp.json5` (đang `enabled: false`).
- Để bật nhanh:

```bash
cd /home/ncthang/CongThang/AI-Marketing/openclaw
openclaw plugins install @openclaw/zalo
openclaw config set channels.zalo.enabled true
openclaw config set channels.zalo.accounts.default.dmPolicy pairing
```

Lý do chưa ưu tiên làm ngay cho MVP:
- Telegram có độ ổn định cao hơn trong repo.
- Zalo docs ghi rõ trạng thái experimental + giới hạn tính năng.

## 10) Done / Chưa done / Blocker

### Đã xong
- Có agent/persona `Giám đốc Marketing Chiến lược`.
- Có routing guideline 4 mode (`qna/research/competitor/pr`).
- Có bridge gọi GPT Researcher cho research mode.
- Có env mẫu + config mẫu + runbook Ubuntu + checklist Telegram + scaffold Zalo.

### Chưa xong (cần key thật để chạy E2E)
- Chưa thể xác nhận chạy live nếu thiếu API keys/token thật.

### Blocker nếu gặp
- `openclaw doctor` báo lỗi schema: kiểm tra file `~/.openclaw/openclaw.json`.
- `gptr_bridge.py` lỗi kết nối: GPT Researcher chưa chạy hoặc sai `GPT_RESEARCHER_BASE_URL`.
- Telegram không phản hồi: thiếu/nhầm `TELEGRAM_BOT_TOKEN` hoặc chưa approve pairing.

## 11) Bước tiếp theo nhỏ nhất

1. Điền key/token thật.
2. Chạy 2 service theo mục 5.
3. Test 4 câu chuẩn qua Telegram theo mục 7.
4. Nếu cần, bật Zalo plugin ở phase 2.

## 12) Patch mở rộng nhỏ (cross-platform context + memory + link intent)

Đã thêm patch nhỏ theo hướng không refactor rộng:

- Skill mới:
  - `workspace/marketing-director/skills/marketing-director-memory-link/SKILL.md`
  - `workspace/marketing-director/skills/marketing-director-memory-link/scripts/memory_link_bridge.py`
- Cập nhật `AGENTS.md` để enforce:
  - URL -> link ingest + intent routing
  - write path -> dry-run + confirm trước khi ghi
  - retrieval theo ngữ cảnh trước câu trả lời cần memory
- Cập nhật sample config:
  - `tools.links` gọi `memory_link_bridge.py link-ingest` tự động
  - `session.dmScope = "per-peer"` + `session.identityLinks` scaffold cho continuity xuyên Telegram/Zalo

### Store/schema thực thi

SQLite local: `workspace/marketing-director/skills/marketing-director-memory-link/.cache/marketing_memory.sqlite3`

Tables:

1. `identity_mapping`
   - `external_platform`
   - `external_user_id`
   - `canonical_user_id`
   - `workspace_id`
2. `memory_entries`
   - loại memory thực dụng (`project_fact`, `competitor_fact`, `research_finding`, `pr_context`, `note`)
   - `canonical_user_id`, `workspace_id`, `project`, `topic`
3. `link_items`
   - URL đã xử lý, title/source/summary, intent, blocker nếu fail
4. `action_audit`
   - log write action + timestamp + source

### Flow trước/sau patch

Trước patch:
- Link chủ yếu do model tự xử lý theo prompt, chưa có intent/action classifier chuyên biệt.
- Chưa có store memory có cấu trúc cho user/workspace/project/topic.
- Cross-platform continuity phụ thuộc session/channel hiện tại.

Sau patch:
- URL vào -> `tools.links` gọi script -> append `LINK_CONTEXT` (summary + intent + next step) vào prompt trước khi agent trả lời.
- Có write path nhỏ: `save-memory`, `save-note`, `save-research-item`, `save-competitor-fact`, `save-pr-context` (confirm trước khi ghi).
- Có retrieval theo `workspace/project/topic/canonical_user`.
- Có identity mapping + export ra `session.identityLinks` để continuity Telegram <-> Zalo khi map cùng canonical user.

### Checklist test patch

1. Telegram -> Telegram continuity
   - map identity Telegram user
   - gửi context ở phiên 1, hỏi lại ở phiên 2
2. Telegram -> Zalo continuity
   - map Telegram + Zalo cùng `canonical_user_id`
   - export `identityLinks` -> cập nhật config -> restart gateway
   - verify follow-up trên Zalo vẫn nối mạch từ Telegram
3. gửi link -> summarize
   - prompt có `LINK_CONTEXT` + intent `summarize`
4. gửi link -> save_to_memory
   - intent `save_to_memory` + bot hỏi confirm trước write
5. gửi link -> create_competitor_note
   - intent `create_competitor_note` + route output đúng dạng competitor
6. hỏi lại ở phiên sau -> bot nhớ
   - `retrieve-context` trả đúng memory đã lưu, không dump raw quá dài
