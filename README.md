# Công cụ tải Video & Nhạc từ Link

Trang web công cụ chạy trên máy của bạn, mở bằng Chrome tại `http://127.0.0.1:8765`.
Chạy trên máy nhà nên dùng IP nhà — YouTube / TikTok / Facebook / Bilibili ít chặn hơn
hẳn so với đặt trên máy chủ đám mây miễn phí.

## Cách dùng (Windows)

1. Giải nén thư mục này ra chỗ cố định (ví dụ `D:\tai-video-nhac`), đừng để trong file zip.
2. Nháy đúp **`CHAY-CONG-CU.bat`**.
   - Lần đầu công cụ tự tải khoảng 170MB (Python portable + yt-dlp + ffmpeg + Deno)
     từ trang chính thức của từng dự án, chỉ một lần, không cần quyền Admin.
   - Xong nó tự mở Chrome vào trang công cụ.
3. Dán link (dán cả đoạn chữ chia sẻ của Douyin / Xiaohongshu / Kuaishou cũng được),
   bấm **Kiểm tra link**, chọn chất lượng, rồi **Tải video MP4** hoặc **Tải nhạc MP3**.
4. File nằm trong thư mục **`tai-ve`** cạnh công cụ, đồng thời Chrome tải một bản về máy.
5. Đóng cửa sổ đen là tắt công cụ. Lần sau chỉ cần nháy đúp `CHAY-CONG-CU.bat` là mở ngay.

## Nền tảng

YouTube (kể cả Shorts, Music) · TikTok · Facebook/Reels · Bilibili ·
Douyin 抖音 · Kuaishou 快手 · Xiaohongshu 小红书 · Weibo · Ixigua ·
Youku · iQIYI (chỉ nội dung miễn phí) · Instagram · X · và hàng nghìn trang yt-dlp hỗ trợ.

## Lưu ý thật lòng

- Video **DRM/VIP** (phim trả phí iQIYI, Youku, Tencent Video…) không tải được.
- Bilibili chất lượng trên 720p thường cần tài khoản đăng nhập.
- Video riêng tư / cần đăng nhập: bật **“Dùng cookie Chrome”** (đóng hết Chrome trước,
  chỉ dùng tài khoản của bạn). Đừng bật thường xuyên cho mọi link.
- Nền tảng đổi cách phát liên tục: nếu một ngày tải lỗi, chạy **`CAP-NHAT.bat`** để cập nhật yt-dlp.
- Chỉ tải nội dung bạn sở hữu hoặc được phép tải, tôn trọng bản quyền của chủ kênh.

## Bản online (nếu muốn có link mở mọi nơi)

Thư mục này có sẵn `Dockerfile` + `render.yaml` để đưa lên Render (gói free).
Nhưng phải biết trước: máy chủ free ngủ sau 15 phút không dùng, băng thông 5GB/tháng,
và IP trung tâm dữ liệu hay bị YouTube/TikTok chặn “kiểm tra bot” — bản chạy trên
máy nhà vẫn ổn định hơn. Nếu đưa online, nhớ đặt mật khẩu `APP_PASSWORD`
(file render.yaml đã tự sinh), đừng để trang mở cho người lạ dùng ké.
