import importlib.util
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

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
  raise RuntimeError("Не задан BOT_TOKEN.")

bot = telebot.TeleBot(TOKEN)
PORT = int(os.getenv("PORT", "8080"))
FFMPEG_PATH = imageio_ffmpeg.get_ffmpeg_exe()

user_links = {}

# Строгий шаблон: только чистая ссылка без лишнего текста, пробелов и символов в начале и конце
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


def build_quality_keyboard(link_id: str):
  markup = types.InlineKeyboardMarkup(row_width=1)
  markup.add(
      types.InlineKeyboardButton(
          "🔥 Видео — Максимальное качество (1080p Full HD)",
          callback_data=f"dl_1080:{link_id}",
      ),
      types.InlineKeyboardButton(
          "🎬 Видео — Высокое качество (720p HD)",
          callback_data=f"dl_720:{link_id}",
      ),
      types.InlineKeyboardButton(
          "📱 Видео — Среднее качество (480p)", callback_data=f"dl_480:{link_id}"
      ),
      types.InlineKeyboardButton(
          "🎵 Только звук (Аудио MP3)", callback_data=f"dl_mp3:{link_id}"
      ),
      types.InlineKeyboardButton(
          "❌ Не надо (Отмена)", callback_data=f"dl_cancel:{link_id}"
      ),
  )
  return markup


@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
  text = (
      "🎬 **Timb Media Downloader Bot**\n\n"
      "Я скачиваю видео (до **1080p Full HD**) и музыку с **YouTube, TikTok,"
      " Instagram, VK, Pinterest** и других площадок!\n\n"
      "📌 **Как пользоваться:**\n"
      "Отправь мне **ровную ссылку** (`https://...`) без лишних слов и"
      " символов в начале и в конце, а затем выбери нужное качество или звук"
      " кнопкой."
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
        " символов в начале и в конце.\n"
        "Пример: `https://youtube.com...`",
        parse_mode="Markdown",
    )
    return

  link_id = f"{message.chat.id}_{message.message_id}"
  user_links[link_id] = raw_text

  bot.reply_to(
      message,
      "🔗 **Ссылка принята!** Выбери качество видео или скачай только звук:",
      parse_mode="Markdown",
      reply_markup=build_quality_keyboard(link_id),
  )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith(
        ("dl_1080:", "dl_720:", "dl_480:", "dl_mp3:", "dl_cancel:")
    )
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

  bot.answer_callback_query(call.id, "Начинаю загрузку...")
  bot.edit_message_text(
      "⏳ Скачиваю и склеиваю видео/звук в выбранном качестве, подожди...",
      chat_id,
      msg_id,
  )

  file_prefix = f"media_{chat_id}_{int(time.time())}"
  out_template = f"{file_prefix}.%(ext)s"

  ydl_opts = {
      "outtmpl": out_template,
      "ffmpeg_location": FFMPEG_PATH,
      "noplaylist": True,
      "quiet": True,
      "no_warnings": True,
      "http_headers": {
          "User-Agent": (
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
              " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
          )
      },
  }

  if mode == "dl_1080":
    ydl_opts["format"] = (
        "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best[ext=mp4]/best"
    )
    ydl_opts["merge_output_format"] = "mp4"
  elif mode == "dl_720":
    ydl_opts["format"] = (
        "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[ext=mp4]/best"
    )
    ydl_opts["merge_output_format"] = "mp4"
  elif mode == "dl_480":
    ydl_opts["format"] = (
        "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[height<=480][ext=mp4]/worst[ext=mp4]/best"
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
      if fname.startswith(file_prefix):
        downloaded_file = fname
        break

    if not downloaded_file or not os.path.exists(downloaded_file):
      bot.edit_message_text(
          "⚠️ Не удалось скачать файл (возможно, видео закрыто настройками"
          " приватности или ссылка недоступна).",
          chat_id,
          msg_id,
      )
      return

    size_mb = round(os.path.getsize(downloaded_file) / (1024 * 1024), 1)
    bot.edit_message_text(
        f"📤 Скачано ({size_mb} МБ). Отправляю файл в чат...", chat_id, msg_id
    )

    with open(downloaded_file, "rb") as media_f:
      if mode == "dl_mp3":
        bot.send_audio(
            chat_id,
            media_f,
            title=title[:60],
            caption=f"🎵 {title}",
            timeout=180,
        )
      else:
        bot.send_video(
            chat_id,
            media_f,
            caption=f"🎬 {title}",
            supports_streaming=True,
            timeout=180,
        )

    bot.delete_message(chat_id, msg_id)

  except Exception as e:
    err_str = str(e)
    if "413" in err_str or "Request Entity Too Large" in err_str:
      reason = (
          "Сервер Telegram отклонил отправку, так как файл тяжелее 50 МБ."
          " Попробуй выбрать **720p**, **480p** или **Только звук**."
      )
    elif "Sign in to confirm" in err_str or "bot" in err_str.lower():
      reason = (
          "YouTube запросил проверку (нужны cookies), попробуй другую ссылку"
          " или TikTok/Instagram."
      )
    else:
      reason = err_str[:200]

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
      "🚫 Я принимаю только текстовые сообщения с **ровной ссылкой** на видео"
      " или музыку.",
      parse_mode="Markdown",
  )


if __name__ == "__main__":
  print("Timb Media Downloader Bot (No Limits) запущен!", flush=True)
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

