---
name: marketing-director-memory-link
description: Dung khi can xu ly link, route intent hanh dong, va luu/goi lai memory dai han theo user/workspace/project/topic. Skill dung SQLite local, co confirm/dry-run cho write action.
metadata:
  openclaw:
    emoji: "🧠"
    os: ["linux", "darwin"]
    requires:
      bins: ["python3"]
---

# Marketing Director Memory + Link Bridge

Skill nay bo sung 4 lop nho cho MVP mo rong:

1. `identity mapping` (external platform/user -> canonical user)
2. `long-term memory` co quy tac luu
3. `link ingestion + intent classify`
4. `audit trail` cho write action

## Script

```bash
python3 {baseDir}/scripts/memory_link_bridge.py <command> ...
```

DB mac dinh:

- `{baseDir}/../.cache/marketing_memory.sqlite3`

## Command chinh

### 1) Identity mapping

```bash
python3 {baseDir}/scripts/memory_link_bridge.py identity-upsert \
  --external-platform telegram \
  --external-user-id 123456 \
  --canonical-user-id user_alice \
  --workspace-id marketing-director

python3 {baseDir}/scripts/memory_link_bridge.py identity-export-links --workspace-id marketing-director
```

`identity-export-links` tra ve payload de paste vao `session.identityLinks` trong config OpenClaw.

### 2) Link ingestion + intent

```bash
python3 {baseDir}/scripts/memory_link_bridge.py link-ingest \
  --url "https://example.com/article" \
  --user-text "phan tich doi thu tu link nay" \
  --provider telegram \
  --external-user-id 123456 \
  --workspace-id marketing-director \
  --auto-resolve-canonical \
  --output json
```

Intent duoc classify trong tap:

- `summarize`
- `analyze`
- `save_to_memory`
- `save_to_database`
- `create_research_context`
- `create_competitor_note`
- `create_pr_context`
- `ask_clarification`

Neu khong doc duoc link, script tra `blocker` cu the (HTTP/network/timeout).

### 3) Save action (co confirm)

Mac dinh la dry-run (khong ghi). Muon ghi that phai them `--confirm`.

```bash
# Dry-run (de xac nhan)
python3 {baseDir}/scripts/memory_link_bridge.py save-note \
  --content "Brand voice du an A: chuyen nghiep, ngan gon" \
  --workspace-id marketing-director

# Commit write
python3 {baseDir}/scripts/memory_link_bridge.py save-note \
  --content "Brand voice du an A: chuyen nghiep, ngan gon" \
  --workspace-id marketing-director \
  --confirm
```

Write paths:

- `save-memory`
- `save-note`
- `save-research-item`
- `save-competitor-fact`
- `save-pr-context`

### 4) Retrieval + audit

```bash
python3 {baseDir}/scripts/memory_link_bridge.py retrieve-context \
  --query "long bien doi thu" \
  --workspace-id marketing-director \
  --limit 8

python3 {baseDir}/scripts/memory_link_bridge.py audit-list --limit 20
```

## Quy tac quan trong

- Khong auto-save tat ca.
- Bo qua small talk/rac/noi dung qua ngan.
- Chan noi dung nhay cam neu chua cho phep.
- Write action quan trong phai qua buoc confirm.
- Neu input co URL:
  - Khong duoc goi `save-note` voi `--url` (command nay khong ho tro tham so nay).
  - Bat buoc goi `link-ingest --url ...` truoc de trich xuat context + classify intent.
  - Chi sau khi user xac nhan moi duoc ghi that (`--confirm`) vao memory qua command phu hop.
