---
name: master-router-skill
description: Dùng để phân chia luồng xử lý (router) cho 6 intent chính, kết nối với AnythingLLM, Crawl4AI, GPT Researcher, và Mem0.
metadata:
  openclaw:
    emoji: "🚦"
    os: ["linux", "darwin"]
    requires:
      bins: ["python3"]
---

# Master Router Skill

Mọi câu hỏi phức tạp hoặc có context ngoài (URL, market research, competitor, ranking, memory) đều BẮT BUỘC phải gọi Router này trước. 
Không được tự trả lời từ memory thuần túi.

## Cú pháp
```bash
python3 {baseDir}/scripts/master_router.py --query "<nội dung câu hỏi user hoặc url>"
```

Script sẽ phân tích intent và tự động chuyển nội dung đến module/script phụ trợ đã thiết lập (AnythingLLM, Mem0, Crawl4AI, GPTR).
Đầu ra (stdout) là kết quả dạng raw text. Agent chỉ việc đọc output và format lại theo cấu trúc Marketing Lens.
