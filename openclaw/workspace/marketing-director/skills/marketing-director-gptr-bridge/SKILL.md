---
name: marketing-director-gptr-bridge
description: Dùng khi user cần deep research nguồn báo chí, phân tích đối thủ dựa trên nguồn, hoặc viết PR dựa trên research. Skill gọi GPT Researcher qua API bridge script và trả dữ liệu đã lọc gọn để agent tổng hợp câu trả lời với marketing lens.
metadata:
  openclaw:
    emoji: "📈"
    os: ["linux", "darwin"]
    requires:
      bins: ["python3"]
---

# Marketing Director GPT Researcher Bridge

Skill này kết nối OpenClaw với GPT Researcher API, dùng cho các tác vụ cần nguồn web đáng tin cậy.

## Khi nào phải dùng

- User yêu cầu: "research", "deep research", "tìm nguồn", "10 đầu báo", "báo chí", "nguồn tham khảo".
- User yêu cầu phân tích đối thủ nhưng muốn có dữ liệu nguồn cập nhật.
- User yêu cầu viết PR và nói rõ cần dựa trên dữ liệu/nguồn vừa research.
- User hỏi về thị trường / vị thế chủ đầu tư / xu hướng / tín hiệu cạnh tranh theo góc chuyên gia.

## Cách gọi chuẩn

```bash
python3 {baseDir}/scripts/gptr_bridge.py --mode auto --query "<nguyên văn yêu cầu user>"
```

Tuỳ chọn rõ mode:

```bash
# Research thị trường (kèm góc marketing)
python3 {baseDir}/scripts/gptr_bridge.py --mode research --query "tổng hợp thị trường BĐS Tây Thăng Long Q1/2026"

# Phân tích đối thủ (tự quyết định có fetch research mới hay dùng cache)
python3 {baseDir}/scripts/gptr_bridge.py --mode competitor --query "phân tích đối thủ Noble West Lake Q1/2026"

# Viết PR dựa trên context đã có
python3 {baseDir}/scripts/gptr_bridge.py --mode pr --query "viết bài PR cho Noble Palace Tay Thang Long, tông chuyên nghiệp"
```

## Quy tắc sử dụng output — MARKETING SYNTHESIS (quan trọng)

Sau khi nhận được `research.answer` và `research.normalized_evidence`, **không được chỉ tóm tắt rồi trả**. Phải chạy qua marketing synthesis:

### Bước 1 — Extract signals
Từ evidence, nhặt ra:
- Tín hiệu thị trường mạnh (giao dịch, giá, quy hoạch, hạ tầng, sự kiện lớn)
- Tín hiệu CĐT/dự án (quảng cáo, sự kiện mở bán, tin tức chủ đầu tư)
- Tín hiệu buyer mindset (sentiment thị trường, kênh đang hot, nhu cầu phân khúc)

### Bước 2 — Layer analysis
- **Fact:** thứ quan sát được rõ ràng từ evidence
- **Assessment:** nhận định từ tổng hợp tín hiệu (nói rõ là nhận định)
- **Implication:** hàm ý cho marketing/sales/communication (nói rõ là gợi ý)

### Bước 3 — Marketing synthesis output
Kết thúc bằng 1 trong 2 dạng:
- Dạng ngắn: kết luận + 1-2 implication marketing dùng được ngay
- Dạng đầy đủ (khi user yêu cầu phân tích hoặc tổng hợp toàn diện):
  1. Kết luận nhanh
  2. Bức tranh thị trường / bối cảnh
  3. Đọc vị các chủ thể liên quan
  4. Góc nhìn marketing & bán hàng
  5. Mức độ chắc chắn (Fact / Assessment / Implication)
  6. Nguồn mạnh nhất (3-5 nguồn)

## Quy tắc dùng evidence theo mode

- Nếu mode là `research`: ưu tiên dùng `research.answer` và `research.normalized_evidence` (đã qua verify guard), không tự viết thêm fact ngoài evidence.
- Nếu mode là `competitor` hoặc `pr`: chỉ dùng context từ `research.normalized_evidence` có `verification_status != unverified`.
- Nếu mode là `qna`: không gọi script, trả lời trực tiếp.

## Strict truthfulness mode

Khi query có dấu hiệu `thông tin thật`, `nguồn thật`, `URL chính xác`, `nhiều lượt view nhất`, `ranking`:

- Bridge sẽ bật strict verified mode:
  - `research_mode = strict_verified`
  - `allow_model_fill = false`
  - `ranking_mode = verified_only` (nếu query là ranking theo view)
- Không bổ sung tiêu đề/URL/lượt xem nếu không có trong evidence verified.
- Nếu metric view không verify được, bắt buộc đổi phrasing sang:
  - `bài nổi bật/tìm thấy được từ nguồn công khai`
  - và nêu rõ không thể xếp hạng chính xác theo lượt xem.
- Với output cho Telegram/Zalo: dùng raw URL trần, không dùng markdown link `[text](url)`.

## Chất lượng trả lời

- Không trả JSON thô cho người dùng cuối.
- Luôn rewrite 1 pass để loại lặp ý và câu rối.
- Nếu script trả lỗi kết nối GPT Researcher, báo lỗi ngắn gọn + đề xuất retry.
- Trong strict mode không dùng cụm: `ước tính`, `giả định`, `dựa trên xu hướng`, `có thể là`.
- **Không được kết thúc bằng việc dump source list mà thiếu kết luận marketing.**

## Anti-patterns cần tránh sau synthesis

- ❌ Chỉ summary nguồn rồi kết thúc: "Theo nguồn X, thị trường BĐS đang..."
- ❌ List dự án + giá mà không có nhận định: "Dự án A: X tỷ, Dự án B: Y tỷ..."  
- ❌ Trả lời chung chung: "Thị trường đang có nhiều biến động..."
- ❌ Kết luận mạnh/yếu khi evidence mỏng: "Chủ đầu tư A đang yếu thế..."
- ✅ Luôn có 1 dòng implication marketing dùng được: "→ Với dự án Noble Palace, góc truyền thông nên..."
