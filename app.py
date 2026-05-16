# -*- coding: utf-8 -*-

import ctypes
import base64
import io
import json
import os
import queue
import threading
import tkinter as tk
import urllib.error
import urllib.request
from pathlib import Path
from tkinter import messagebox
from tkinter.scrolledtext import ScrolledText
from tkinter import ttk

from PIL import Image, ImageGrab, ImageTk
from google import genai
from google.genai import types


SYSTEM_PROMPT = (
    "Hãy phân tích chi tiết ảnh này. Nếu là lỗi phần mềm, hãy đưa ra code sửa đổi. "
    "Nếu là biểu đồ, hãy đọc số liệu. Nếu là văn bản, hãy tóm tắt. "
    "Cung cấp câu trả lời bằng tiếng Việt, định dạng Markdown ngắn gọn."
)

DEFAULT_MODEL_NAME = "gemini-2.5-flash-lite"
APP_NAME = "AI Screenshot Analyzer"
CONFIG_DIR_NAME = "AIScreenshotAnalyzer"
PROVIDER_CHOICES = ["Gemini", "Claude", "OpenAI"]
PROVIDER_ENV_KEYS = {
    "Gemini": "GEMINI_API_KEY",
    "Claude": "ANTHROPIC_API_KEY",
    "OpenAI": "OPENAI_API_KEY",
}
MODEL_CHOICES = {
    "Gemini": [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash-lite",
        "gemini-2.0-flash",
        "gemini-3.1-flash-lite",
    ],
    "Claude": [
        "claude-sonnet-4-20250514",
        "claude-3-7-sonnet-latest",
        "claude-3-5-haiku-latest",
    ],
    "OpenAI": [
        "gpt-5-mini",
        "gpt-5-nano",
        "gpt-4.1-mini",
        "gpt-4.1-nano",
    ],
}
DEFAULT_MODELS = {
    "Gemini": DEFAULT_MODEL_NAME,
    "Claude": "claude-3-5-haiku-latest",
    "OpenAI": "gpt-4.1-mini",
}


def enable_windows_dpi_awareness():
    """Keep Tk mouse coordinates aligned with real screen pixels on scaled displays."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_config_path():
    appdata = os.getenv("APPDATA")
    if appdata:
        config_dir = Path(appdata) / CONFIG_DIR_NAME
    else:
        config_dir = Path.home() / f".{CONFIG_DIR_NAME}"

    try:
        config_dir.mkdir(parents=True, exist_ok=True)
        return config_dir / "config.json"
    except OSError:
        fallback_dir = Path(__file__).resolve().parent / "config"
        fallback_dir.mkdir(parents=True, exist_ok=True)
        return fallback_dir / "config.json"


class SnipOverlay(tk.Toplevel):
    """Fullscreen translucent overlay that lets the user drag a capture box."""

    def __init__(self, master, on_capture):
        super().__init__(master)
        self.master = master
        self.on_capture = on_capture
        self.start_x = None
        self.start_y = None
        self.rect_id = None

        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.28)
        self.configure(bg="black")

        self.left = self.winfo_vrootx()
        self.top = self.winfo_vrooty()
        self.width = self.winfo_vrootwidth()
        self.height = self.winfo_vrootheight()
        self.geometry(f"{self.width}x{self.height}+{self.left}+{self.top}")

        self.canvas = tk.Canvas(
            self,
            cursor="crosshair",
            bg="black",
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<ButtonPress-1>", self.on_mouse_down)
        self.canvas.bind("<B1-Motion>", self.on_mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_mouse_up)
        self.bind("<Escape>", self.cancel)

        self.deiconify()
        self.focus_force()
        self.grab_set()

    def on_mouse_down(self, event):
        self.start_x = event.x
        self.start_y = event.y
        self.rect_id = self.canvas.create_rectangle(
            self.start_x,
            self.start_y,
            self.start_x,
            self.start_y,
            outline="#00e5ff",
            width=2,
        )

    def on_mouse_drag(self, event):
        if self.rect_id is None:
            return
        self.canvas.coords(self.rect_id, self.start_x, self.start_y, event.x, event.y)

    def on_mouse_up(self, event):
        if self.start_x is None or self.start_y is None:
            self.cancel()
            return

        x1 = min(self.start_x, event.x) + self.left
        y1 = min(self.start_y, event.y) + self.top
        x2 = max(self.start_x, event.x) + self.left
        y2 = max(self.start_y, event.y) + self.top

        self.grab_release()
        self.withdraw()
        self.update_idletasks()

        if abs(x2 - x1) < 5 or abs(y2 - y1) < 5:
            self.destroy()
            messagebox.showinfo("Thông báo", "Vùng chọn quá nhỏ. Vui lòng thử lại.")
            return

        # Delay one tick so the overlay is hidden before ImageGrab reads pixels.
        self.after(120, lambda: self.capture_and_close((x1, y1, x2, y2)))

    def capture_and_close(self, bbox):
        try:
            image = ImageGrab.grab(bbox=bbox, all_screens=True)
        except Exception as exc:
            self.destroy()
            messagebox.showerror("Lỗi chụp màn hình", str(exc))
            return

        self.destroy()
        self.on_capture(image)

    def cancel(self, event=None):
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class AIScreenshotAnalyzer(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AI Screenshot Analyzer")
        self.geometry("1140x827")
        self.minsize(620, 460)
        self.resizable(True, True)
        self.attributes("-topmost", True)

        self.config_path = get_config_path()
        self.config_data = self.load_config()
        self.result_queue = queue.Queue()
        self.worker_thread = None

        self.current_image_bytes = None
        self.current_image_photo = None
        self.current_image_widgets = []
        self.current_image_block = None
        self.image_block_counter = 0
        self.chat_history = []

        self.build_ui()
        self.after(100, self.poll_result_queue)

    def load_config(self):
        if not self.config_path.exists():
            return {}
        try:
            return json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def save_config(self):
        provider = self.provider_var.get()
        api_key = self.api_key_var.get().strip()
        model_name = self.model_var.get().strip() or DEFAULT_MODELS.get(provider, DEFAULT_MODEL_NAME)
        if not api_key:
            env_key = PROVIDER_ENV_KEYS.get(provider, "API_KEY")
            messagebox.showwarning("Thiếu API KEY", f"Vui lòng nhập API KEY trước khi lưu.")
            return

        providers = self.config_data.get("providers", {})
        providers[provider] = {"api_key": api_key, "model": model_name}
        self.config_data = {
            "selected_provider": provider,
            "providers": providers,
        }
        try:
            self.config_path.write_text(
                json.dumps(self.config_data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            messagebox.showerror("Không thể lưu cấu hình", str(exc))
            return

        self.append_system_message(f"Đã lưu API KEY cho {provider} vào: {self.config_path}")

    def build_ui(self):
        self.configure(bg="#f4f6f8")
        self.option_add("*Font", "{Segoe UI} 10")

        header = tk.Frame(self, bg="#f4f6f8")
        header.pack(fill=tk.X, padx=14, pady=(14, 8))

        title = tk.Label(
            header,
            text="AI Screenshot Analyzer",
            font=("Segoe UI", 15, "bold"),
            bg="#f4f6f8",
            fg="#17202a",
        )
        title.pack(side=tk.LEFT)

        self.capture_button = tk.Button(
            header,
            text="Chụp ảnh",
            command=self.start_snipping,
            font=("Segoe UI", 10, "bold"),
            bg="#0b7285",
            fg="white",
            activebackground="#095c6b",
            activeforeground="white",
            relief=tk.FLAT,
            padx=16,
            pady=8,
            cursor="hand2",
        )
        self.capture_button.pack(side=tk.RIGHT)

        settings = tk.Frame(self, bg="#f4f6f8")
        settings.pack(fill=tk.X, padx=14, pady=(0, 8))

        selected_provider = self.config_data.get("selected_provider", "Gemini")
        if selected_provider not in PROVIDER_CHOICES:
            selected_provider = "Gemini"
        self.provider_var = tk.StringVar(value=selected_provider)
        self.api_key_var = tk.StringVar()
        self.model_var = tk.StringVar()

        tk.Label(settings, text="Mô hình AI", bg="#f4f6f8", fg="#17202a").pack(side=tk.LEFT)
        self.provider_combo = ttk.Combobox(
            settings,
            textvariable=self.provider_var,
            values=PROVIDER_CHOICES,
            width=10,
            state="readonly",
        )
        self.provider_combo.pack(side=tk.LEFT, padx=(6, 10))
        self.provider_combo.bind("<<ComboboxSelected>>", self.on_provider_changed)

        self.api_label = tk.Label(settings, text="API KEY", bg="#f4f6f8", fg="#17202a")
        self.api_label.pack(side=tk.LEFT)
        self.api_entry = tk.Entry(settings, textvariable=self.api_key_var, show="*", width=30)
        self.api_entry.pack(side=tk.LEFT, padx=(6, 10))

        tk.Label(settings, text="Model", bg="#f4f6f8", fg="#17202a").pack(side=tk.LEFT)
        self.model_combo = ttk.Combobox(
            settings,
            textvariable=self.model_var,
            values=MODEL_CHOICES[selected_provider],
            width=26,
        )
        self.model_combo.pack(side=tk.LEFT, padx=(6, 10))
        self.apply_provider_settings(selected_provider)

        self.save_api_button = tk.Button(
            settings,
            text="Lưu API KEY",
            command=self.save_config,
            bg="#495057",
            fg="white",
            activebackground="#343a40",
            activeforeground="white",
            relief=tk.FLAT,
            padx=10,
            cursor="hand2",
        )
        self.save_api_button.pack(side=tk.LEFT)

        self.chatbox = ScrolledText(
            self,
            wrap=tk.WORD,
            font=("Segoe UI", 10),
            bg="white",
            fg="#17202a",
            relief=tk.SOLID,
            borderwidth=1,
            padx=10,
            pady=10,
        )
        self.chatbox.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 8))
        self.chatbox.configure(state=tk.DISABLED)

        composer = tk.Frame(self, bg="#f4f6f8")
        composer.pack(fill=tk.X, padx=14, pady=(0, 14))

        self.prompt_entry = tk.Text(
            composer,
            height=3,
            wrap=tk.WORD,
            font=("Segoe UI", 10),
            undo=True,
            relief=tk.SOLID,
            borderwidth=1,
        )
        self.prompt_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.prompt_entry.bind("<Control-Return>", self.submit_from_keyboard)
        self.prompt_entry.bind("<Shift-Return>", self.submit_from_keyboard)

        self.send_button = tk.Button(
            composer,
            text="Gửi",
            command=self.send_chat_message,
            font=("Segoe UI", 10, "bold"),
            bg="#1864ab",
            fg="white",
            activebackground="#124f86",
            activeforeground="white",
            relief=tk.FLAT,
            padx=18,
            pady=8,
            cursor="hand2",
        )
        self.send_button.pack(side=tk.RIGHT, padx=(10, 0))

        self.append_system_message(
            "Bấm 'Chụp ảnh' để chọn vùng màn hình. "
            "Ảnh sẽ chỉ được gửi tới AI khi bạn bấm 'Gửi'."
        )

    def on_provider_changed(self, event=None):
        self.apply_provider_settings(self.provider_var.get())

    def apply_provider_settings(self, provider):
        provider_config = self.config_data.get("providers", {}).get(provider, {})

        # Backward compatibility with the older config format that only stored Gemini.
        if provider == "Gemini" and not provider_config:
            provider_config = {
                "api_key": self.config_data.get("api_key", ""),
                "model": self.config_data.get("model", DEFAULT_MODEL_NAME),
            }

        env_key = PROVIDER_ENV_KEYS.get(provider, "")
        env_api_key = os.getenv(env_key, "")
        env_model = os.getenv(f"{provider.upper()}_MODEL", "")
        model_choices = MODEL_CHOICES.get(provider, MODEL_CHOICES["Gemini"])

        self.api_label.configure(text="API KEY")
        self.api_key_var.set(env_api_key or provider_config.get("api_key", ""))
        self.model_combo.configure(values=model_choices)
        self.model_var.set(
            env_model
            or provider_config.get("model", "")
            or DEFAULT_MODELS.get(provider, model_choices[0])
        )

    def start_snipping(self):
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showinfo("Đang xử lý", "Vui lòng chờ lần phân tích hiện tại hoàn tất.")
            return

        self.iconify()
        self.after(180, lambda: SnipOverlay(self, self.on_image_captured))

    def on_image_captured(self, image):
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)

        self.clear_image_context(remove_from_chat=True)
        self.current_image_bytes = self.image_to_png_bytes(image)
        self.append_user_message("Đã chụp ảnh màn hình:")
        self.append_image_message(image)
        self.append_system_message("Ảnh đã sẵn sàng. Nhập câu hỏi rồi bấm 'Gửi' để phân tích.")

    def send_chat_message(self):
        prompt = self.prompt_entry.get("1.0", tk.END).strip()
        image_bytes = self.current_image_bytes
        if not prompt and not image_bytes:
            return
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showinfo("Đang xử lý", "Vui lòng chờ AI trả lời xong rồi gửi tiếp.")
            return

        if not prompt and image_bytes:
            prompt = SYSTEM_PROMPT
        self.prompt_entry.delete("1.0", tk.END)
        display_prompt = "Phân tích ảnh đã chụp." if prompt == SYSTEM_PROMPT and image_bytes else prompt
        self.append_user_message(display_prompt)
        self.append_system_message("Đang xử lý...")
        self.set_busy(True)

        self.worker_thread = threading.Thread(
            target=self.analyze_worker,
            args=(prompt, image_bytes),
            daemon=True,
        )
        self.worker_thread.start()

    def submit_from_keyboard(self, event=None):
        self.send_chat_message()
        return "break"

    def analyze_worker(self, prompt, image_bytes=None):
        try:
            api_key = self.get_api_key()
            provider = self.provider_var.get()
            if not api_key:
                env_key = PROVIDER_ENV_KEYS.get(provider, "API_KEY")
                raise RuntimeError(
                    f"Chưa có API KEY. Hãy nhập API KEY của {provider} rồi bấm 'Lưu API KEY'."
                )

            answer = self.call_ai_provider(provider, api_key, prompt, image_bytes)
            self.result_queue.put(("success", provider, prompt, answer))
        except Exception as exc:
            self.result_queue.put(("error", self.provider_var.get(), prompt, str(exc)))

    def poll_result_queue(self):
        try:
            status, provider, prompt, message = self.result_queue.get_nowait()
        except queue.Empty:
            self.after(100, self.poll_result_queue)
            return

        if status == "success":
            self.chat_history.append(("user", prompt))
            self.chat_history.append(("assistant", message))
            self.append_assistant_message(message.strip(), provider)
        else:
            self.append_system_message(
                f"Đã xảy ra lỗi khi gọi {provider}:\n"
                f"{message}\n\n"
                "Gợi ý: kiểm tra API KEY đã lưu, kết nối mạng, quota/free tier và tên model."
            )
        self.set_busy(False)
        self.after(100, self.poll_result_queue)

    def get_api_key(self):
        provider = self.provider_var.get()
        env_key = PROVIDER_ENV_KEYS.get(provider, "")
        provider_config = self.config_data.get("providers", {}).get(provider, {})
        legacy_key = self.config_data.get("api_key", "") if provider == "Gemini" else ""
        return os.getenv(env_key) or self.api_key_var.get().strip() or provider_config.get("api_key", "").strip() or legacy_key.strip()

    def call_ai_provider(self, provider, api_key, prompt, image_bytes=None):
        model_name = self.model_var.get().strip() or DEFAULT_MODELS.get(provider, DEFAULT_MODEL_NAME)
        if provider == "Gemini":
            return self.call_gemini(api_key, model_name, prompt, image_bytes)
        if provider == "Claude":
            return self.call_claude(api_key, model_name, prompt, image_bytes)
        if provider == "OpenAI":
            return self.call_openai(api_key, model_name, prompt, image_bytes)
        raise RuntimeError(f"Mô hình AI không được hỗ trợ: {provider}")

    def call_gemini(self, api_key, model_name, prompt, image_bytes=None):
        client = genai.Client(api_key=api_key)
        contents = [prompt]
        if image_bytes:
            contents.append(types.Part.from_bytes(data=image_bytes, mime_type="image/png"))
        response = client.models.generate_content(model=model_name, contents=contents)
        return getattr(response, "text", None) or "Gemini không trả về nội dung văn bản."

    def call_claude(self, api_key, model_name, prompt, image_bytes=None):
        content = [{"type": "text", "text": prompt}]
        if image_bytes:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    },
                }
            )

        payload = {
            "model": model_name,
            "max_tokens": 2048,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": content}],
        }
        data = self.post_json(
            "https://api.anthropic.com/v1/messages",
            payload,
            {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
        )
        text_parts = [
            item.get("text", "")
            for item in data.get("content", [])
            if item.get("type") == "text"
        ]
        return "\n".join(part for part in text_parts if part).strip() or "Claude không trả về nội dung văn bản."

    def call_openai(self, api_key, model_name, prompt, image_bytes=None):
        content = [{"type": "input_text", "text": f"{SYSTEM_PROMPT}\n\n{prompt}"}]
        if image_bytes:
            image_b64 = base64.b64encode(image_bytes).decode("ascii")
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:image/png;base64,{image_b64}",
                }
            )

        payload = {
            "model": model_name,
            "input": [{"role": "user", "content": content}],
        }
        data = self.post_json(
            "https://api.openai.com/v1/responses",
            payload,
            {"Authorization": f"Bearer {api_key}"},
        )
        if data.get("output_text"):
            return data["output_text"]

        text_parts = []
        for output in data.get("output", []):
            for item in output.get("content", []):
                if item.get("type") in {"output_text", "text"} and item.get("text"):
                    text_parts.append(item["text"])
        return "\n".join(text_parts).strip() or "OpenAI không trả về nội dung văn bản."

    def post_json(self, url, payload, headers):
        request_headers = {
            "Content-Type": "application/json",
            **headers,
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=request_headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code}: {body}") from exc

    def set_busy(self, is_busy):
        state = tk.DISABLED if is_busy else tk.NORMAL
        self.capture_button.configure(state=state)
        self.send_button.configure(state=state)
        self.prompt_entry.configure(state=state)

    def image_to_png_bytes(self, image):
        image_buffer = io.BytesIO()
        image.save(image_buffer, format="PNG")
        return image_buffer.getvalue()

    def append_user_message(self, text):
        self.append_text(f"\nBạn: {text}\n", "user")

    def append_assistant_message(self, text, provider):
        self.append_text(f"\n{provider}:\n{text}\n", "assistant")

    def append_system_message(self, text):
        self.append_text(f"\n{text}\n", "system")

    def append_text(self, text, tag):
        self.chatbox.configure(state=tk.NORMAL)
        self.chatbox.insert(tk.END, text, tag)
        self.chatbox.tag_configure("user", foreground="#0b7285", font=("Segoe UI", 10, "bold"))
        self.chatbox.tag_configure("assistant", foreground="#17202a", font=("Segoe UI", 10))
        self.chatbox.tag_configure("system", foreground="#6c757d", font=("Segoe UI", 10, "italic"))
        self.chatbox.see(tk.END)
        self.chatbox.configure(state=tk.DISABLED)

    def append_image_message(self, image):
        thumbnail = image.copy()
        thumbnail.thumbnail((560, 300), Image.LANCZOS)
        self.current_image_photo = ImageTk.PhotoImage(thumbnail)

        self.image_block_counter += 1
        start_mark = f"image_start_{self.image_block_counter}"
        end_mark = f"image_end_{self.image_block_counter}"

        self.chatbox.configure(state=tk.NORMAL)
        self.chatbox.mark_set(start_mark, tk.END)

        image_label = tk.Label(self.chatbox, image=self.current_image_photo, bg="white", bd=1, relief=tk.SOLID)
        image_label.image = self.current_image_photo
        self.chatbox.window_create(tk.END, window=image_label)
        self.chatbox.insert(tk.END, "\n")

        delete_button = tk.Button(
            self.chatbox,
            text="Xóa ảnh khỏi ngữ cảnh",
            command=self.delete_current_image,
            bg="#c92a2a",
            fg="white",
            activebackground="#a61e1e",
            activeforeground="white",
            relief=tk.FLAT,
            padx=10,
            cursor="hand2",
        )
        self.chatbox.window_create(tk.END, window=delete_button)
        self.chatbox.insert(tk.END, "\n")
        self.chatbox.mark_set(end_mark, tk.END)

        self.current_image_widgets = [image_label, delete_button]
        self.current_image_block = (start_mark, end_mark)
        self.chatbox.see(tk.END)
        self.chatbox.configure(state=tk.DISABLED)

    def delete_current_image(self):
        self.clear_image_context(remove_from_chat=True)
        self.append_system_message("Đã xóa ảnh. Các câu hỏi tiếp theo sẽ không gửi kèm ảnh.")

    def clear_image_context(self, remove_from_chat):
        self.current_image_bytes = None
        self.current_image_photo = None

        if remove_from_chat and self.current_image_block:
            start_mark, end_mark = self.current_image_block
            self.chatbox.configure(state=tk.NORMAL)
            try:
                self.chatbox.delete(start_mark, end_mark)
            except tk.TclError:
                pass
            self.chatbox.configure(state=tk.DISABLED)

        for widget in self.current_image_widgets:
            try:
                widget.destroy()
            except tk.TclError:
                pass
        self.current_image_widgets = []
        self.current_image_block = None


if __name__ == "__main__":
    enable_windows_dpi_awareness()
    app = AIScreenshotAnalyzer()
    app.mainloop()
