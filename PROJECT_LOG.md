# Nhật ký dự án — Kênh YouTube **Drift Beyond**

**Ngày chốt:** 27/11/2026  
**Thư mục gốc:** `D:\yt-space-auto`

---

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
