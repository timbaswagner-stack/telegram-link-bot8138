import importlib.util
import math
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


def ensure_package(mod, pkg):
  if importlib.util.find_spec(mod) is None:
    subprocess.check_call([
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "-U",
        pkg,
    ])


ensure_package("telebot", "pyTelegramBotAPI")
ensure_package("yt_dlp", "yt-dlp")
ensure_package("imageio_ffmpeg", "imageio-ffmpeg")
ensure_package("requests", "requests")

import imageio_ffmpeg
import requests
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
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
user_links = {}
URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)


class HealthHandler(BaseHTTPRequestHandler):

  def do_GET(self):
    self.send_response(200)
    self.end_headers()
    self.wfile.write(b"OK")

  def log_message(self, *args):
    pass


def run_server():
  HTTPServer(("0.0.0.0", PORT), HealthHandler).serve_forever()


def split_chunks(path, prefix, target_mb=44.0):
  size = os.path.getsize(path)
  if size <= 48 * 1024 * 1024:
    return [path]
  p = subprocess.run(
      [FFMPEG, "-i", path],
      stdout=subprocess.PIPE,
      stderr=subprocess.PIPE,
      text=True,
  )
  m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", p.stderr)
  if not m:
    return [path]
  h, mn, s = map(float, m.groups())
  dur = h * 3600 + mn * 60 + s
  if dur <= 0:
    return [path]
  parts_num = math.ceil(size / (target_mb * 1024 * 1024))
  seg = max(5, int(dur / parts_num))
  ext = os.path.splitext(path)[1] or ".mp4"
  subprocess.run(
      [
          FFMPEG,
          "-y",
          "-i",
          path,
          "-c",
          "copy",
          "-map",
          "0",
          "-segment_time",
          str(seg),
          "-f",
          "segment",
          "-reset_timestamps",
          "1",
          f"{prefix}_part_%03d{ext}",
      ],
      stdout=subprocess.PIPE,
      stderr=subprocess.PIPE,
  )
  res = sorted([f for f in os.listdir(".") if f.startswith(f"{prefix}_part_")])
  return res if res else [path]


def download_via_cobalt(url, mode, pref):
  qual = "1080" if "1080" in mode else ("720" if "720" in mode else "480")
  payload = {
      "url": url,
      "videoQuality": qual,
      "youtubeVideoCodec": "h264",
      "downloadMode": (
          "audio"
          if mode == "dl_mp3"
          else ("mute" if mode == "dl_1080_mute" else "auto")
      ),
      "audioFormat": "mp3",
  }
  headers = {"Accept": "application/json", "Content-Type": "application/json"}
  instances = [
      "https://cobalt.tools",
      "https://kwiatekmiki.com",
      "https://canine.tools",
  ]
  for api in instances:
    try:
      r = requests.post(api, json=payload, headers=headers, timeout=20)
      if r.status_code == 200:
        data = r.json()
        dl_url = data.get("url")
        if dl_url:
          ext = "mp3" if mode == "dl_mp3" else "mp4"
          out_path = f"{pref}.{ext}"
          with requests.get(dl_url, stream=True, timeout=180) as stream:
            stream.raise_for_status()
            with open(out_path, "wb") as f:
              for chunk in stream.iter_content(chunk_size=1024 * 1024):
                if chunk:
                  f.write(chunk)
          if os.path.exists(out_path) and os.path.getsize(out_path) > 10000:
            return out_path, data.get("filename", "YouTube Media")
    except Exception:
      continue
  return None, None


def make_kb(lid):
  kb = types.InlineKeyboardMarkup(row_width=1)
  kb.add(
      types.InlineKeyboardButton(
          "🔥 1080p Full HD (Видео + Звук)", callback_data=f"dl_1080:{lid}"
      ),
      types.InlineKeyboardButton(
          "🎞 1080p (Без звука — для CapCut)",
          callback_data=f"dl_1080_mute:{lid}",
      ),
      types.InlineKeyboardButton("🎬 720p HD", callback_data=f"dl_720:{lid}"),
      types.InlineKeyboardButton("📱 480p", callback_data=f"dl_480:{lid}"),
      types.InlineKeyboardButton(
          "🎵 Только звук (MP3)", callback_data=f"dl_mp3:{lid}"
      ),
      types.InlineKeyboardButton("❌ Отмена", callback_data=f"dl_cancel:{lid}"),
  )
  return kb


@bot.message_handler(commands=["start", "help"])
def cmd_start(msg):
  bot.send_message(
      msg.chat.id,
      "🎬 **Timb Media Downloader (1080p + автонарезка по 45 МБ)**\n\n"
      "Скачиваю видео и музыку с **YouTube, TikTok, Instagram, VK**.\n"
      "Отправь **ровную ссылку** (`https://...`) без лишних слов и символов.",
      parse_mode="Markdown",
  )


@bot.message_handler(content_types=["text"])
def on_text(msg):
  if not URL_RE.match(msg.text):
    bot.reply_to(
        msg,
        "❌ Отправь **строго ровную ссылку** без лишних слов и пробелов.",
        parse_mode="Markdown",
    )
    return
  lid = f"{msg.chat.id}_{msg.message_id}"
  user_links[lid] = msg.text
  bot.reply_to(
      msg,
      "🔗 **Ссылка принята!** Выбери формат:",
      parse_mode="Markdown",
      reply_markup=make_kb(lid),
  )


@bot.callback_query_handler(func=lambda c: c.data.startswith("dl_"))
def on_cb(call):
  mode, lid = call.data.split(":", 1)
  cid, mid = call.message.chat.id, call.message.message_id
  if mode == "dl_cancel":
    user_links.pop(lid, None)
    bot.answer_callback_query(call.id, "Отменено")
    bot.edit_message_text("❌ Отменено.", cid, mid)
    return
  url = user_links.pop(lid, None)
  if not url:
    bot.answer_callback_query(
        call.id, "Ссылка устарела, отправь заново.", show_alert=True
    )
    return
  bot.answer_callback_query(call.id, "Загружаю...")
  bot.edit_message_text("⏳ Скачиваю файл (обхожу защиту)...", cid, mid)
  pref = f"m_{cid}_{int(time.time())}"
  dl_file, title = None, "media"

  try:
    if "youtube.com" in url or "youtu.be" in url:
      dl_file, c_title = download_via_cobalt(url, mode, pref)
      if c_title:
        title = c_title

    if not dl_file:
      opts = {
          "outtmpl": f"{pref}.%(ext)s",
          "ffmpeg_location": FFMPEG,
          "noplaylist": True,
          "quiet": True,
          "no_warnings": True,
          "extractor_args": {
              "youtube": {"player_client": ["tv_embedded", "mweb", "ios"]}
          },
      }
      if os.path.exists("cookies.txt"):
        opts["cookiefile"] = "cookies.txt"

      if mode == "dl_1080":
        opts["format"] = (
            "bestvideo[height<=1080][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
        )
        opts["merge_output_format"] = "mp4"
      elif mode == "dl_1080_mute":
        opts["format"] = (
            "bestvideo[height<=1080][vcodec^=avc1]/bestvideo[height<=1080]/best[height<=1080]"
        )
      elif mode == "dl_720":
        opts["format"] = (
            "bestvideo[height<=720][vcodec^=avc1]+bestaudio[ext=m4a]/best[height<=720]/best"
        )
        opts["merge_output_format"] = "mp4"
      elif mode == "dl_480":
        opts["format"] = (
            "bestvideo[height<=480][vcodec^=avc1]+bestaudio[ext=m4a]/best[height<=480]/best"
        )
        opts["merge_output_format"] = "mp4"
      elif mode == "dl_mp3":
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }]

      with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title", "media")
      dl_file = next(
          (
              f
              for f in os.listdir(".")
              if f.startswith(pref) and "_part_" not in f
          ),
          None,
      )

    if not dl_file or not os.path.exists(dl_file):
      bot.edit_message_text("⚠️ Не удалось скачать файл.", cid, mid)
      return

    mb = round(os.path.getsize(dl_file) / (1024 * 1024), 1)
    if mb > 48.0:
      bot.edit_message_text(
          f"✂️ Вес {mb} МБ. Режу на части по ~45 МБ...", cid, mid
      )

    chunks = split_chunks(dl_file, pref, 44.0)
    for i, ch in enumerate(chunks, 1):
      lbl = f" (Часть {i}/{len(chunks)})" if len(chunks) > 1 else ""
      bot.edit_message_text(f"📤 Отправляю{lbl}...", cid, mid)
      with open(ch, "rb") as f:
        if mode == "dl_mp3":
          bot.send_audio(
              cid, f, title=f"{title[:50]}{lbl}", caption=f"🎵 {title}{lbl}"
          )
        else:
          bot.send_video(
              cid, f, caption=f"🎬 {title}{lbl}", supports_streaming=True
          )
    bot.delete_message(cid, mid)
  except Exception as e:
    err = str(e)
    msg_err = (
        "YouTube заблокировал IP сервера (нужен файл cookies.txt в"
        " репозитории)."
        if "Sign in" in err
        else err[:200]
    )
    bot.edit_message_text(f"❌ **Ошибка:**\n{msg_err}", cid, mid)
  finally:
    for f in os.listdir("."):
      if f.startswith(pref):
        try:
          os.remove(f)
        except Exception:
          pass


@bot.message_handler(
    func=lambda m: True,
    content_types=[
        "document",
        "audio",
        "photo",
        "sticker",
        "video",
        "voice",
        "animation",
    ],
)
def reject_media(msg):
  bot.reply_to(msg, "🚫 Принимаю только ровную ссылку.")
if __name__ == "__main__":
  threading.Thread(target=run_server, daemon=True).start()
  while True:
    try:
      bot.infinity_polling(
          timeout=20, long_polling_timeout=20, skip_pending=True
      )
    except Exception:
      time.sleep(3)
