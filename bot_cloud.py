import importlib.util
import math
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


def ensure_package(module_name, package_name):
  if importlib.util.find_spec(module_name) is None:
    subprocess.check_call([
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "-U",
        package_name,
    ])


ensure_package("telebot", "pyTelegramBotAPI")
ensure_package("yt_dlp", "yt-dlp")
ensure_package("imageio_ffmpeg", "imageio-ffmpeg")

import imageio_ffmpeg
import telebot
from telebot import types
import yt_dlp

TOKEN = (
    os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("TOKEN")
)
if not TOKEN:
  raise RuntimeError("Не задан BOT_TOKEN.")

bot = telebot.TeleBot(TOKEN)
PORT = int(os.getenv("PORT", "8080"))
FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()

user_links = {}

STRICT_URL_PATTERN = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)


class HealthHandler(BaseHTTPRequestHandler):

  def do_GET(self):
    self.send_response(200)
    self.end_headers()
    self.wfile.write(b"OK")

  def log_message(self, *args):
    pass


def run_health_server():
  try:
    server = HTTPServer(("0.0.0.0", PORT), HealthHandler)
    print(f"HTTP server: {PORT}", flush=True)
    server.serve_forever()
  except Exception as e:
    print(f"HTTP Error: {e}", flush=True)


def split_media_into_chunks(
    input_path: str, prefix: str, target_mb: float = 44.0
):
  file_size = os.path.getsize(input_path)
  if file_size <= 48 * 1024 * 1024:
    return [input_path]

  proc = subprocess.run(
      [FFMPEG_PATH, "-i", input_path],
      stdout=subprocess.PIPE,
      stderr=subprocess.PIPE,
      text=True,
  )
  dur_match = re.search(
      r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr
  )
  if not dur_match:
    return [input_path]

  hours, mins, secs = map(float, dur_match.groups())
  total_duration = hours * 3600 + mins * 60 + secs
  if total_duration <= 0:
    return [input_path]

  num_parts = math.ceil(file_size / (target_mb * 1024 * 1024))
  segment_time = max(5, int(total_duration / num_parts))

  ext = os.path.splitext(input_path)[1] or ".mp4"
  chunk_pattern = f"{prefix}_part_%03d{ext}"

  cmd = [
      FFMPEG_PATH,
      "-y",
      "-i",
      input_path,
      "-c",
      "copy",
      "-map",
      "0",
      "-segment_time",
      str(segment_time),
      "-f",
      "segment",
      "-reset_timestamps",
      "1",
      chunk_pattern,
  ]
  subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

  parts = sorted([
      fname for fname in os.listdir(".") if fname.startswith(f"{prefix}_part_")
  ])
  return parts if parts else [input_path]


def build_quality_keyboard(link_id: str):
  markup = types.InlineKeyboardMarkup(row_width=1)
  markup.add(
      types.InlineKeyboardButton(
          "🔥 1080p Full HD (Видео + Звук)", callback_data=f"dl_1080:{link_id}"
      ),
      types.InlineKeyboardButton(
          "🎞 1080p Full HD (Только видео без звука — для CapCut)",
          callback_data=f"dl_1080_mute:{link_id}",
      ),
      types.InlineKeyboardButton(
          "🎬 720p HD (Видео + Звук)", callback_data=f"dl_720:{link_id}"
      ),
      types.InlineKeyboardButton(
          "📱 480p (Лёгкий вес)", callback_data=f"dl_480:{link_id}"
      ),
      types.InlineKeyboardButton(
          "🎵 Только звук (MP3 дорожка)", callback_data=f"dl_mp3:{link_id}"
      ),
      types.InlineKeyboardButton(
          "❌ Не надо (Отмена)", callback_data=f"dl_cancel:{link_id}"
      ),
  )
  return markup


@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
  text = (
      "🎬 **Timb Media Downloader (CapCut + автонарезка по 45 МБ)**\n\n"
      "Скачиваю видео в **1080p** и музыку с **YouTube, TikTok, Instagram, VK,"
      " Pinterest**.\n"
      "✂️ Если файл тяжелее 48 МБ, я сам аккуратно порежу его на части по **~45"
      " МБ** без потери качества, чтобы ты мог склеить их в CapCut!\n\n"
      "📌 **Как пользоваться:**\n"
      "Отправь **ровную ссылку** (`https://...`) без лишних слов и символов."
  )
  bot.send_message(message.chat.id, text, parse_mode="Markdown")


@bot.message_handler(content_types=["text"])
def handle_url(message):
  raw_text = message.text

  if not STRICT_URL_PATTERN.match(raw_text):
    bot.reply_to(
        message,
        "❌ **Неверный формат!**\n\n"
        "Я принимаю **только ровную ссылку** без лишних слов, пробелов и"
        " символов в начале и в конце.",
        parse_mode="Markdown",
    )
    return

  link_id = f"{message.chat.id}_{message.message_id}"
  user_links[link_id] = raw_text

  bot.reply_to(
      message,
      "🔗 **Ссылка принята!** Выбери нужный формат для скачивания:",
      parse_mode="Markdown",
      reply_markup=build_quality_keyboard(link_id),
  )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith((
        "dl_1080:",
        "dl_1080_mute:",
        "dl_720:",
        "dl_480:",
        "dl_mp3:",
        "dl_cancel:",
    ))
)
def handle_download_callback(call):
  mode, link_id = call.data.split(":", 1)
  chat_id = call.message.chat.id
  msg_id = call.message.message_id

  if mode == "dl_cancel":
    user_links.pop(link_id, None)
    bot.answer_callback_query(call.id, "Отменено")
    bot.edit_message_text("❌ Скачивание отменено.", chat_id, msg_id)
    return

  url = user_links.pop(link_id, None)
  if not url:
    bot.answer_callback_query(
        call.id, "Ссылка устарела, отправь её заново.", show_alert=True
    )
    return

  bot.answer_callback_query(call.id, "Загружаю...")
  bot.edit_message_text("⏳ Скачиваю медиа с площадки...", chat_id, msg_id)

  file_prefix = f"media_{chat_id}_{int(time.time())}"
  out_template = f"{file_prefix}.%(ext)s"

  ydl_opts = {
      "outtmpl": out_template,
      "ffmpeg_location": FFMPEG_PATH,
      "noplaylist": True,
      "quiet": True,
      "no_warnings": True,
      "extractor_args": {
          "youtube": {
              "player_client": ["android", "ios", "tv", "web"],
              "player_skip": ["webpage", "configs"],
          }
      },
      "http_headers": {
          "User-Agent": (
              "com.google.android.youtube/19.45.38 (Linux; U; Android 14;"
              " ru_RU) gzip"
          )
      },
  }

  if os.path.exists("cookies.txt"):
    ydl_opts["cookiefile"] = "cookies.txt"

  if mode == "dl_1080":
    ydl_opts["format"] = (
        "bestvideo[height<=1080][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best"
    )
    ydl_opts["merge_output_format"] = "mp4"
  elif mode == "dl_1080_mute":
    ydl_opts["format"] = (
        "bestvideo[height<=1080][vcodec^=avc1]/bestvideo[height<=1080][ext=mp4]/best[height<=1080]"
    )
  elif mode == "dl_720":
    ydl_opts["format"] = (
        "bestvideo[height<=720][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best"
    )
    ydl_opts["merge_output_format"] = "mp4"
  elif mode == "dl_480":
    ydl_opts["format"] = (
        "bestvideo[height<=480][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/worst[ext=mp4]/best"
    )
    ydl_opts["merge_output_format"] = "mp4"
  elif mode == "dl_mp3":
    ydl_opts["format"] = "bestaudio/best"
    ydl_opts["postprocessors"] = [{
        "key": "FFmpegExtractAudio",
        "preferredcodec": "mp3",
        "preferredquality": "192",
    }]

  downloaded_file = None

  try:
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
      info = ydl.extract_info(url, download=True)
      title = info.get("title", "media")

    for fname in os.listdir("."):
      if fname.startswith(file_prefix) and "_part_" not in fname:
        downloaded_file = fname
        break

    if not downloaded_file or not os.path.exists(downloaded_file):
      bot.edit_message_text(
          "⚠️ Не удалось скачать файл (возможно, видео закрыто настройками"
          " приватности).",
          chat_id,
          msg_id,
      )
      return

    total_mb = round(os.path.getsize(downloaded_file) / (1024 * 1024), 1)

    if total_mb > 48.0:
      bot.edit_message_text(
          f"✂️ Файл весит {total_mb} МБ (больше лимита Telegram). Делю на"
          " части по ~45 МБ без потери качества...",
          chat_id,
          msg_id,
      )

    chunks = split_media_into_chunks(
        downloaded_file, file_prefix, target_mb=44.0
    )
    total_parts = len(chunks)

    for idx, chunk_path in enumerate(chunks, start=1):
      part_label = (
          f" (Часть {idx} из {total_parts})" if total_parts > 1 else ""
      )
      chunk_mb = round(os.path.getsize(chunk_path) / (1024 * 1024), 1)
      bot.edit_message_text(
          f"📤 Отправляю{part_label} ({chunk_mb} МБ)...", chat_id, msg_id
      )

      with open(chunk_path, "rb") as media_f:
        if mode == "dl_mp3":
          bot.send_audio(
              chat_id,
              media_f,
              title=f"{title[:50]}{part_label}",
              caption=f"🎵 {title}{part_label}",
              timeout=180,
          )
        else:
          bot.send_video(
              chat_id,
              media_f,
              caption=f"🎬 {title}{part_label}",
              supports_streaming=True,
              timeout=180,
          )

    bot.delete_message(chat_id, msg_id)

  except Exception as e:
    err_str = str(e)
    if "Sign in to confirm" in err_str or "bot" in err_str.lower():
      reason = (
          "YouTube запросил проверку для IP этого сервера (нужен файл"
          " `cookies.txt` в репозитории)."
      )
    else:
      reason = err_str[:220]

    bot.edit_message_text(
        f"❌ **Ошибка:**\n{reason}",
        chat_id,
        msg_id,
        parse_mode="Markdown",
    )

  finally:
    for fname in os.listdir("."):
if fname.startswith(file_prefix):
try:
os.remove(fname)
except Exception:
pass
@bot.message_handler(
func=lambda message: True,
content_types=[
"document",
"audio",
"photo",
"sticker",
"video",
"video_note",
"voice",
"location",
"contact",
"animation",
],
)
def reject_non_text(message):
bot.reply_to(
message,
"🚫 Я принимаю только текстовые сообщения с ровной ссылкой на видео"
" или музыку.",
parse_mode="Markdown",
)
if name == "main":
print("Timb Media Downloader Bot (Auto-Split 45MB) запущен!", flush=True)
threading.Thread(target=run_health_server, daemon=True).start()
while True:
try:
bot.infinity_polling(
timeout=20, long_polling_timeout=20, skip_pending=True
)
print("Перезапуск...", flush=True)
except KeyboardInterrupt:
break
except Exception as e:
print(f"Ошибка: {e}", flush=True)
time.sleep(3)
