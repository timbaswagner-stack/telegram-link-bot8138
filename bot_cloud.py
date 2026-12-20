import importlib.util
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote, urlparse

def ensure_package(module_name, package_name):
  if importlib.util.find_spec(module_name) is None:
    subprocess.check_call([
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        package_name,
    ])

ensure_package("telebot", "pyTelegramBotAPI")
ensure_package("requests", "requests")

import requests
import telebot

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
  raise RuntimeError("Не задан BOT_TOKEN.")

bot = telebot.TeleBot(TOKEN)
PORT = int(os.getenv("PORT", "8080"))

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

def bypass_delta_and_lootlabs(target_url: str):
  encoded_url = quote(target_url, safe="")
  headers = {
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
      ),
      "Accept": "application/json",
  }
  errors = []

  # Список актуальных бесплатных API-шлюзов для Platoboost (Delta) и LootLabs
  endpoints = [
      ("BypassVIP", f"https://bypass.vip{encoded_url}"),
      ("iZen", f"https://izen.lol{encoded_url}"),
      ("AdBypass", f"https://adbypass.org{encoded_url}"),
  ]

  for name, api_link in endpoints:
    try:
      resp = requests.get(api_link, headers=headers, timeout=25)
      if resp.status_code == 200:
        data = resp.json()
        # Проверяем все возможные поля, куда API кладут результат или ключ
        res = (
            data.get("result")
            or data.get("key")
            or data.get("destination")
            or data.get("url")
        )
        if res and str(res).strip() and str(res).strip() != target_url:
          return True, str(res).strip()
        msg = data.get("message") or data.get("error") or "пустой ответ"
        errors.append(f"{name}: {msg}")
      else:
        errors.append(f"{name}: код {resp.status_code}")
    except Exception as e:
      errors.append(f"{name}: таймаут/ошибка")

  # Если ни один бесплатный шлюз не смог пройти
  domain = urlparse(target_url).netloc
  reason_text = "\n".join(f"• {err}" for err in errors)
  return False, (
      f"Сервис `{domain}` не удалось пройти автоматически.\n\n"
      f"**Ответы шлюзов:**\n{reason_text}\n\n"
      "💡 *Примечание:* ссылки `auth.platorelay.com` (Platoboost) и"
      " `links.lootlabs.gg` часто требуют ручного прохождения или платного"
      " API-ключа из-за защиты Cloudflare и привязки к IP."
  )

@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
  text = (
      "🔗 **Timb Link Bot — обход рекламных ссылок**\n\n"
      "Этот бот создан для обхода рекламных ссылок (по типу ссылок для"
      " получения ключа Delta, LootLabs, Linkvertise и др.), чтобы сразу выдать"
      " конечную ссылку или ключ.\n\n"
      "📌 **Как отправлять:**\n"
      "Пришли **ровную, чистую ссылку** (начинающуюся с `http://` или"
      " `https://`) **без лишних букв, цифр или символов** в начале и в конце."
  )
  bot.send_message(message.chat.id, text, parse_mode="Markdown")

@bot.message_handler(content_types=["text"])
def handle_text(message):
  raw_text = message.text

  # Строгая проверка: ни одного лишнего символа до или после ссылки
  if not STRICT_URL_PATTERN.match(raw_text):
    bot.reply_to(
        message,
        "❌ **Отклонено!**\n\n"
        "Я принимаю **только ровную ссылку** без лишних слов, пробелов или"
        " символов в начале и в конце.",
        parse_mode="Markdown",
    )
    return

  status_msg = bot.reply_to(
      message, "⏳ Принял ровную ссылку. Пробую обойти через шлюзы..."
  )

  success, result = bypass_delta_and_lootlabs(raw_text)

  if success:
    bot.edit_message_text(
        f"✅ **Готово! Ссылка пройдена:**\n\n`{result}`",
        message.chat.id,
        status_msg.message_id,
        parse_mode="Markdown",
    )
  else:
    bot.edit_message_text(
        f"⚠️ **Не удалось обойти ссылку**\n\n{result}",
        message.chat.id,
        status_msg.message_id,
        parse_mode="Markdown",
    )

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
      "🚫 Я принимаю только текстовые сообщения с **ровной ссылкой**.",
      parse_mode="Markdown",
  )

if __name__ == "__main__":
  print("Timb Link Bot запущен!", flush=True)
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
