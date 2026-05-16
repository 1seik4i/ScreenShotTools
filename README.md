# AI Screenshot Analyzer

Ứng dụng desktop Python dùng để chụp một vùng màn hình, hiển thị ảnh trong khung chat, rồi gửi ảnh kèm câu hỏi tới AI khi bạn bấm **Gửi**.

## Tính năng

- Giao diện Tkinter, chạy độc lập trên Windows.
- Cửa sổ luôn nổi trên cùng.
- Chụp vùng màn hình bằng thao tác kéo thả.
- Ảnh sau khi chụp được hiển thị trong chatbox và có thể xóa khỏi ngữ cảnh.
- Chỉ phân tích ảnh sau khi người dùng bấm **Gửi**.
- Hỗ trợ nhiều mô hình AI:
  - Gemini
  - Claude
  - OpenAI
- Lưu API KEY cục bộ để lần sau mở app dùng lại.
- Gọi API bằng thread riêng để UI không bị đứng.

## Cài đặt

Yêu cầu Python 3.10 trở lên.

```powershell
pip install -r requirements.txt
```

## Chạy ứng dụng

```powershell
python app.py
```

## Cách sử dụng

1. Mở ứng dụng.
2. Chọn **Mô hình AI**: Gemini, Claude hoặc OpenAI.
3. Nhập **API KEY** tương ứng rồi bấm **Lưu API KEY**.
4. Chọn model trong ô **Model** hoặc tự nhập model id khác.
5. Bấm **Chụp ảnh**, kéo thả để chọn vùng màn hình.
6. Ảnh sẽ hiện trong chatbox.
7. Nhập câu hỏi rồi bấm **Gửi**.
8. Nếu muốn bỏ ảnh khỏi lần hỏi tiếp theo, bấm **Xóa ảnh khỏi ngữ cảnh**.

Nếu ô chat trống nhưng vẫn còn ảnh, bấm **Gửi** sẽ dùng prompt phân tích ảnh mặc định.

## API KEY

Ứng dụng hỗ trợ các biến môi trường sau nếu bạn không muốn nhập trong UI:

```powershell
$env:GEMINI_API_KEY="YOUR_GEMINI_KEY"
$env:ANTHROPIC_API_KEY="YOUR_ANTHROPIC_KEY"
$env:OPENAI_API_KEY="YOUR_OPENAI_KEY"
```

Bạn cũng có thể đặt model bằng biến môi trường:

```powershell
$env:GEMINI_MODEL="gemini-2.5-flash-lite"
$env:CLAUDE_MODEL="claude-3-5-haiku-latest"
$env:OPENAI_MODEL="gpt-4.1-mini"
```

API KEY được lưu cục bộ tại:

```text
%APPDATA%\AIScreenshotAnalyzer\config.json
```

Nếu không có quyền ghi vào `%APPDATA%`, app sẽ lưu fallback tại:

```text
config\config.json
```

Thư mục `config/` đã được đưa vào `.gitignore` để tránh vô tình đẩy API KEY lên GitHub.

## Đóng gói thành file .exe

Cách nhanh nhất:

```powershell
pyinstaller --clean --noconfirm --onefile --windowed --name AIScreenshotAnalyzer app.py
```

Hoặc dùng file spec có sẵn:

```powershell
pyinstaller --clean --noconfirm AIScreenshotAnalyzer.spec
```

File chạy sẽ nằm tại:

```text
dist\AIScreenshotAnalyzer.exe
```

## Lưu ý về ChatGPT free

ChatGPT free trên web/app không cung cấp API miễn phí chính thức để ứng dụng desktop gọi trực tiếp. Phần OpenAI trong app dùng OpenAI API, nên cần `OPENAI_API_KEY`. Nếu muốn dùng lựa chọn miễn phí thực tế hơn, Gemini free tier thường là phương án dễ bắt đầu nhất.
