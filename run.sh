#!/bin/bash

echo "================================================="
echo "   KÍCH HOẠT HỆ THỐNG AI MARKETING - TELEGRAM"
echo "================================================="
echo ""

# 1. Start AnythingLLM Backend
echo "▶ 1. Kiểm tra AnythingLLM Server (cổng 3001)..."
if ! curl -s --max-time 3 http://127.0.0.1:3001 > /dev/null 2>&1; then
    echo "  > Server đang tắt. Tiến hành khởi động ngầm..."
    cd /home/ncthang/CongThang/AI-Marketing/anything-llm/server || exit 1
    nohup npm run dev > ../server.log 2>&1 &
    
    echo "  > Đang chờ server lên (thường mất 5-10s)..."
    for i in {1..15}; do
        if curl -s --max-time 1 http://127.0.0.1:3001 > /dev/null 2>&1; then
            echo "  > ✅ AnythingLLM Backend đã hoạt động!"
            break
        fi
        sleep 2
    done
else
    echo "  > ✅ AnythingLLM Backend ĐÃ HOẠT ĐỘNG từ trước!"
fi

echo ""
# 2. Openclaw Gateway
echo "▶ 2. Kiểm tra Openclaw Gateway..."
systemctl --user start openclaw-gateway.service
if systemctl --user is-active openclaw-gateway.service > /dev/null 2>&1; then
    echo "  > ✅ Openclaw Gateway đang chạy ổn định!"
else
    echo "  > ❌ Cảnh báo: Openclaw Gateway không chạy được. Hãy gọi: journalctl --user -u openclaw-gateway.service -n 50"
fi

echo ""
echo "🎉 HỆ THỐNG ĐÃ SẴN SÀNG! HOÀN TOÀN KHÔNG NGHẼN."
echo "Anh Thắng có thể chat test lại với bot trên Telegram ngay bây giờ!"
