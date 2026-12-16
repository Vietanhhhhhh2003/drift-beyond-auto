# Nhật ký dự án — Kênh YouTube **Drift Beyond**

**Cập nhật gần nhất:** 11/12/2026

**Thư mục gốc:** `D:\yt-space-auto`

## Báo cáo tiến độ ngày 11/12/2026

- **Số liệu kênh.** YouTube ghi nhận **58 người đăng ký, 4.658 lượt xem và 50 video công khai** tại thời điểm báo cáo. Trong kỳ 13/11–11/12, Mỹ dẫn đầu các thị trường có dữ liệu với **1.614 lượt xem và 904 phút xem**, tiếp theo là Ấn Độ (161 lượt xem) và Anh (106). [Kênh Drift Beyond](https://www.youtube.com/@DriftBeyondDocs)
- **Đã đăng ngày 11/12.** *How Antarctic Ice Moves the Deepest Ocean* (1 giờ 18 phút 41 giây) đạt 2 lượt xem. Hai Shorts đi kèm đạt 49 và 19 lượt xem. GitHub Actions hoàn tất khoảng 11:28 giờ Việt Nam, gồm cả bước cập nhật hàng đợi và bình luận. [Video dài](https://youtu.be/ohBk7wrB3oU) · [Short 1](https://youtu.be/udrlifJ-F5A) · [Short 2](https://youtu.be/gJSw06hWOVs) · [Lần chạy GitHub Actions](https://github.com/Vietanhhhhhh2003/drift-beyond-auto/actions/runs/48710227893)
- **Kết quả ngày 10/12.** *Why Some Dying Stars Are Turning Into Crystal* đạt 53 lượt xem. Short *Stars Can Freeze While Still Blazing Hot* đạt 385 lượt xem và 15 lượt thích, dẫn đầu trong 25 video gần nhất được truy xuất. [Video dài](https://youtu.be/Q6BCm81b11Q) · [Short](https://youtu.be/d3q0G7WrfKg)
- **Hàng đợi tháng 12.** Nhánh `main` trên GitHub còn **13 kịch bản phim tài liệu dài** từ 14/12 đến 31/12. Tập kế tiếp trong hàng đợi là *Moonquakes: What Apollo Found Beneath the Dust* (14/12). Workflow bỏ qua bước sản xuất ngày 12–13/12 theo cấu hình dành cho nội dung cuối tuần đã lên lịch. [Hàng đợi trên GitHub](https://github.com/Vietanhhhhhh2003/drift-beyond-auto/tree/main/queue/long)
- **Lịch vận hành hiện tại.** Pipeline sản xuất một phim dài kèm hai Shorts vào thứ Hai, Ba, Năm, Sáu và Chủ nhật. Bước bình luận chạy hằng ngày khi xác thực YouTube thành công. GitHub Actions có hai mốc kích hoạt dự phòng lúc 05:07 và 06:37 giờ Việt Nam. Workflow Black Screen Sleep 3 giờ hiện được kích hoạt thủ công. [Workflow hằng ngày](.github/workflows/daily_youtube.yml) · [Workflow Black Screen Sleep](.github/workflows/weekly_sleep_3h.yml)

---

## Mốc khởi động ngày 27/11/2026

## 1. Thông tin kênh & Nhận diện thương hiệu
- **Tên kênh:** `Drift Beyond`
- **Ngách nội dung:** Tài liệu Vũ trụ, Hố đen, Đại dương sâu & Khoa học (tiếng Anh, giọng trầm ấm `en-US-AndrewNeural`, nghe thư giãn / buổi tối cho khán giả Mỹ/Âu/Úc).
- **Linh vật & Watermark:** Phi hành gia người que cử động ở góc dưới bên phải + watermark `DRIFT BEYOND` góc trên bên phải.
- **Bộ ảnh nhận diện (`D:\yt-space-auto\branding\`):**
  - Avatar (`800x800`): `branding\avatar_drift_beyond.png`
  - Banner (`2560x1440`): `branding\banner_drift_beyond.png`
  - Hình mờ video YouTube Studio (`150x150` PNG): `branding\video_watermark_150x150.png`

---

## 2. Lịch vận hành & Mục tiêu
- **Khung giờ chạy tự động hàng ngày:** **11:05 trưa (giờ VN)** qua Windows Task Scheduler (`DriftBeyond_DailyAuto`).
- **Tuần 1 (Ngày 1–7):** `1 Video dài + 1 Short / ngày` (tổng 2 video/ngày).
- **Tuần 2–4 (Ngày 8–30):** `1 Video dài + 2 Shorts / ngày` (tổng 3 video/ngày, trong giới hạn quota 10.000 units/ngày của YouTube API).
- **Dọn dẹp tự động:** Mọi file `.mp4`, `.srt`, `.jpg` sau khi upload thành công lên YouTube sẽ tự động bị xóa khỏi `output/` và `work/` để tiết kiệm ổ cứng. File `.json` đã chạy chuyển sang `queue\done\`.

---

## 3. Các video đã đăng công khai (Ngày 1 — 27/11/2026)
1. **Video mẫu Black Holes (`16:9`, 47.5s + ảnh bìa + phụ đề CC):** https://youtu.be/KYIEqvBbke0
2. **Short Black Holes (`9:16`, 47.5s + phụ đề CC):** https://youtu.be/yOrNOJ85Q8U
3. **Tập 1 — Rogue Planets (`16:9`, 5 phút 9 giây + ảnh bìa + phụ đề CC):** https://youtu.be/VgauoMm9LiE
4. **Short Tập 1 — WORLDS WITH NO SUN (`9:16`, 43.5s + phụ đề CC):** https://youtu.be/RUwvB5cOE0w

---

## 4. Hệ thống Script & Cấu hình (`D:\yt-space-auto\`)
- `build_video.py`: Render video dài `1920x1080` (clip/ảnh NASA Public Domain, hiệu ứng zoom/pan, hạt bụi sao tự nhiên không ám màu, linh vật phi hành gia, watermark, nhạc ambient tự tạo, phụ đề `.srt` và Outro tự động).
- `make_shorts.py`: Xuất YouTube Short dọc `1080x1920` (nền mờ + khung `16:9` nguyên vẹn ở giữa, Hook tiêu đề, linh vật, không gắn chữ phụ đề cứng, xuất `.srt` cho CC).
- `thumbnail_gen.py`: Tạo ảnh bìa `1280x720` (nền làm mờ mịn, gradient tối, tiêu đề nổi bật, dòng mô tả ngắn, badge & linh vật).
- `upload_youtube.py`: Tự động upload `.mp4`, Title, Description, Chapters, Tags, phụ đề `.srt` và Thumbnail lên YouTube qua OAuth (`client_secrets.json` & `youtube_token.json`).
- `run_pipeline.py`: Chạy trọn gói 1 lệnh (Video dài + Ảnh bìa + Short + Upload cả 2).
- `auto_daily.py` & `run_daily.bat`: Lấy tập kế tiếp trong `queue\`, chạy `run_pipeline.py`, xóa file đã đăng và lưu log vào `auto_daily.log`.
- `register_windows_schedule.ps1`: Cài lịch chạy tự động lúc `11:05 AM` hàng ngày trên Windows.
- `plan_30_days.md`: Danh sách 30 chủ đề cho 4 tuần.

---

## 5. Hàng đợi Tuần 1 đang chờ chạy (`D:\yt-space-auto\queue\`)
1. `day02_neutron_stars.json`
2. `day03_bootes_void.json`
3. `day04_gamma_ray_bursts.json`
4. `day05_time_dilation.json`
5. `day06_white_holes.json`
6. `day07_mariana_trench.json`
