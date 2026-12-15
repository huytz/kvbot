# KV bot – tín hiệu Key Volume SFP (BTCUSDT 15m)

Chỉ báo tín hiệu qua Telegram, **không đặt lệnh**, không cần API key Binance.
Quy tắc giống job hiện tại: chỉ đánh cùng xu hướng, SFP + đóng lại + nến xác nhận,
volume ≥ 1,5x, R/R ≥ 1,5 tới vùng gần nhất mà giá chưa chạm, SL ≥ 0,2%,
tối đa 3 lệnh/ngày (không tính lệnh lỡ, hết hạn), khung im lặng quanh tin mức 3.
Sổ lệnh lưu trong SQLite (`kvbot.db`, nằm cạnh file config).

Cách sổ tính kết quả: lệnh khớp khi giá chạm `entry` (giữa vùng vào lệnh),
không tính TP ngay trên nến khớp. Bot báo cả khi lệnh chờ bị huỷ (giá chạm TP
trước khi khớp, hoặc hết hạn 24h) để bạn huỷ lệnh đã đặt tay.

## Cài đặt
1. `cp config.example.json config.json` (nếu chưa có) và `pip install -r requirements.txt`.
2. Trong Telegram, nhắn @BotFather lệnh `/newbot`, đặt tên, nhận token.
3. Điền token vào `telegram_token` trong `config.json` (hoặc biến môi trường `TELEGRAM_TOKEN`).
4. Mở bot vừa tạo trong Telegram và nhắn `/start` (muốn nhận trong nhóm thì thêm bot vào nhóm
   và nhắn một tin).
5. Chạy `python kvbot.py --telegram-test`: lệnh kiểm tra token, tự tìm và ghi
   `telegram_chat_id` vào `config.json`, rồi gửi một tin thử.

## Chạy
- Chạy liên tục (tự chạy 20 giây sau mỗi nến 15m đóng): `python kvbot.py`
- Chạy 1 lần (dùng cron): `python kvbot.py --once`
- Kiểm tra lại trên dữ liệu cũ: `python kvbot.py --replay sample_m15.csv`
  (CSV: `openTime_giây,open,high,low,close,volume`)
- Chạy test: `python3 -m unittest -v test_kvbot`
- macOS: bấm đúp `start-kvbot.command` (tự tạo `.venv` và cài thư viện).
- Docker: `docker build -t kvbot . && docker run -d --restart=always -v $PWD:/data kvbot`
- VPS Linux: chép thư mục vào `/opt/kvbot`, tạo user riêng
  `useradd -r -s /sbin/nologin kvbot && chown -R kvbot: /opt/kvbot && chmod 600 /opt/kvbot/config.json`,
  cài thư viện `pip install -r requirements.txt`, chép `kvbot.service` vào
  `/etc/systemd/system/`, rồi `systemctl enable --now kvbot`.

Máy chạy bot phải truy cập được api.binance.com (một số nhà cung cấp VPS ở Mỹ bị Binance chặn).

## Phần bạn cập nhật tay trong config.json (bot tự đọc lại mỗi 15 phút)
- `trend`: `down` / `up` / `unclear` theo bản đếm Elliott 4h.
  Khi một nến 4h đóng vượt `invalidation_4h_close`, bot báo Telegram, chuyển sang
  "chưa rõ" và **giữ nguyên** cho tới khi bạn sửa `trend` hoặc `invalidation_4h_close`.
  Đặt `invalidation_4h_close: null` để tắt mốc này.
- `events`: lịch tin vĩ mô (giờ UTC). Mức 3 có khung im lặng
  60 phút trước và 60 phút sau tin (90 phút với FED, `"fomc": true`).
  Bot nhắc một lần khi lịch không còn tin mức 3 nào ở tương lai.
- `heartbeat_hour` (mặc định 8): giờ Việt Nam gửi tin "đang chạy" mỗi ngày, `-1` để tắt.
- `catchup_bars` (mặc định 16): số nến 15m bị lỡ (máy ngủ, mất mạng) được chạy bù.

## Xu hướng tự động (`"trend": "auto"`)
Bot tự xác định xu hướng lớn thay cho việc bạn gõ tay `trend` và `invalidation_4h_close`:

- Mỗi `trend_refresh_min` phút (mặc định 60) bot gọi Claude Code CLI trên máy
  (`claude -p`, dùng đăng nhập sẵn có, không cần API key), gửi nến 1d và 4h đã đóng
  cùng các đỉnh/đáy zigzag, nhận lại bản đếm Elliott: xu hướng 1d, 4h, hướng giao dịch
  và mốc vô hiệu. Bot kiểm tra mốc vô hiệu nằm đúng phía so với giá rồi mới dùng.
- Khi xu hướng hoặc mốc vô hiệu đổi, bot báo Telegram kèm lý do.
- Claude lỗi (chưa đăng nhập, hết hạn mức, không có CLI như trong Docker): bot giữ nhận
  định cũ tối đa `trend_max_age_hours` (6 giờ), sau đó dùng luật đỉnh/đáy: 4h có đỉnh
  thấp dần và đáy thấp dần là `down`, ngược lại là `up`, 1d ngược hướng thì `unclear`.
- `"trend_source": "swing"`: chỉ dùng luật đỉnh/đáy, không gọi Claude.
- `claude_model` (mặc định `claude-opus-5-5`), `claude_bin` (đặt đường dẫn tuyệt đối,
  ví dụ `~/.local/bin/claude` viết đầy đủ, nếu bot chạy bằng systemd/cron không có PATH).
- Xem ngay nhận định hiện tại: `python kvbot.py --trend`.
- `--replay` với `auto` luôn dùng luật đỉnh/đáy (không gọi Claude cho dữ liệu cũ).

## Tin vĩ mô tự động (`"events_source": "claude"`)
- Mỗi `calendar_refresh_hours` giờ (mặc định 12) bot nhờ Claude CLI tìm trên web lịch tin Mỹ
  72 giờ tới (CPI, PPI, NFP, FED, PCE, GDP là mức 3), lưu lại và báo Telegram khi danh sách
  tin mức 3 thay đổi. Các tin này được dùng cho khung im lặng, cùng với `events` bạn tự điền.
- 60 phút trước mỗi tin mức 3, bot nhắc một lần và cho biết sẽ im lặng tới mấy giờ.
- Khoảng 3 phút sau giờ ra tin, bot nhờ Claude tìm số liệu vừa công bố và gửi: thực tế,
  dự báo, kỳ trước, kèm một câu nhận định. Chưa có số thì thử lại mỗi 15 phút, tối đa 4 lần.
- Lịch và số liệu do Claude tìm trên web nên có thể sai giờ hoặc sai số; hãy đối chiếu với
  nguồn chính thức trước khi vào lệnh. `"events_source": "manual"` để tắt.

## Ảnh chart
Bot gửi kèm ảnh chart M15 (nến, các vùng Key Volume gần giá, cột khối lượng có số lần so với
trung bình, đường Vào/SL/TP và nhãn SFP khi có lệnh mở) sau mỗi tín hiệu mới và sau tin
"đang chạy" buổi sáng. Vùng mờ là vùng giá đã đóng xuyên qua.

- Tắt: `"chart": false`. Số nến hiển thị: `chart_bars` (mặc định 150).
- Vẽ ra file để xem: `python kvbot.py --chart chart.png`.
- Cần `matplotlib` (đã có trong `requirements.txt`); thiếu thì bot vẫn chạy, chỉ không có ảnh.

## Khi có sự cố
- `config.json` sai cú pháp hoặc `trend` gõ sai: bot báo Telegram một lần và giữ cấu hình cũ.
- Telegram không gửi được: tin được xếp hàng trong `kvbot.db` và gửi lại ở lượt sau.
- Không thấy tin "đang chạy" buổi sáng nghĩa là bot đã dừng.
- Giữ `config.json` ở quyền 600 vì nó chứa token Telegram.

## Chưa có trong bản này
- Lệnh phá vỡ hỗ trợ 4h theo Elliott (job hiện tại có): bot chỉ bắt SFP.
- Ảnh chart và bình luận vĩ mô.
- Đặt lệnh thật: cố ý chưa làm. Nên chạy vài tuần, xem tỉ lệ thắng trong sổ trước.

Không phải lời khuyên đầu tư.
