import base64
import importlib.util
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, unquote, urljoin, urlparse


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

# Адреса бесплатных публичных шлюзов без ключей
API_VIP = "https://api.bypass." + "vip/bypass"
API_BACKUP = "https://api.adbypass." + "org/bypass"

# Строгий шаблон: только чистая ссылка с http:// или https:// без лишнего текста до и после
STRICT_URL_PATTERN = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.IGNORECASE)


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


def local_fallback_bypass(start_url: str):
  """Резервный обход на твоём сервере, если внешние бесплатные шлюзы не ответили."""
  session = requests.Session()
  session.headers.update({
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML,"
          " like Gecko) Chrome/131.0.0.0 Safari/537.36"
      )
  })
  current_url = start_url
  for _ in range(6):
    parsed = urlparse(current_url)
    params = parse_qs(parsed.query)
    for key in ["url", "u", "target", "dest", "r", "link", "to"]:
      if key in params:
        val = unquote(params[key][0]).strip()
        if val.startswith(("http://", "https://")):
          return True, val
        try:
          decoded = base64.b64decode(val + "=" * (-len(val) % 4)).decode(
              "utf-8", errors="ignore"
          )
          if decoded.startswith(("http://", "https://")):
            return True, decoded
        except Exception:
          pass
    try:
      resp = session.get(current_url, allow_redirects=True, timeout=12)
      if resp.url and resp.url != current_url:
        current_url = resp.url
        continue
      meta = re.search(
          r'<meta[^>]+http-equiv=["\']refresh["\'][^>]+content=["\'][^"\']*url=([^"\'>\s]+)',
          resp.text,
          re.I,
      )
      if meta:
        current_url = urljoin(current_url, unquote(meta.group(1)))
        continue
    except Exception:
      break
    break

  if current_url != start_url:
    return True, current_url
  return False, None


def smart_free_bypass(target_url: str):
  headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

  # 1. Основной бесплатный шлюз: Bypass.vip (без ключа и оплаты)
  try:
    r1 = requests.get(
        API_VIP, params={"url": target_url}, headers=headers, timeout=25
    )
    if r1.status_code == 200:
      data = r1.json()
      res = data.get("result") or data.get("destination")
      if res and res != target_url:
        return True, res
  except Exception:
    pass

  # 2. Запасной бесплатный шлюз (если первый перегружен)
  try:
    r2 = requests.get(
        API_BACKUP, params={"url": target_url}, headers=headers, timeout=20
    )
    if r2.status_code == 200:
      data = r2.json()
      res = data.get("result") or data.get("url")
      if res and res != target_url:
        return True, res
  except Exception:
    pass

  # 3. Автономный разбор редиректов и Base64 на твоём хостинге
  ok, local_res = local_fallback_bypass(target_url)
  if ok and local_res:
    return True, local_res

  return (
      False,
      "Не удалось обойти эту ссылку (возможно, сервис требует ручную капчу"
      " или временно недоступен).",
  )


@bot.message_handler(commands=["start", "help"])
def cmd_start(message):
  text = (
      "🔗 **Timb Link Bot — обход рекламных ссылок**\n\n"
      "Этот бот создан для обхода рекламных ссылок и сокращателей "
      "(по типу ссылок для получения ключа Delta и других сервисов), чтобы"
      " сразу выдать конечную ссылку или ключ.\n\n"
      "📌 **Как отправлять:**\n"
      "Пришли **ровную, чистую ссылку** (`http://` или `https://`) "
      "**без лишних букв, цифр или символов** в начале и в конце."
  )
  bot.send_message(message.chat.id, text, parse_mode="Markdown")


@bot.message_handler(content_types=["text"])
def handle_text(message):
  raw_text = message.text

  # Строгая проверка на ровную ссылку без лишнего текста до и после
  if not STRICT_URL_PATTERN.match(raw_text):
    bot.reply_to(
        message,
        "❌ **Неверный формат!**\n\n"
        "В сообщении есть лишний текст, пробелы или символы.\n"
        "Отправь **строго ровную ссылку** без всего лишнего в начале и в"
        " конце.",
        parse_mode="Markdown",
    )
    return

  status_msg = bot.reply_to(
      message, "⏳ Принял ровную ссылку. Запускаю обход..."
  )

  success, result = smart_free_bypass(raw_text)

  if success:
    bot.edit_message_text(
        f"✅ **Готово! Ссылка пройдена:**\n\n`{result}`",
        message.chat.id,
        status_msg.message_id,
        parse_mode="Markdown",
    )
  else:
    bot.edit_message_text(
        f"⚠️ **Не удалось обойти ссылку**\n\nПричина: {result}",
        message.chat.id,
        status_msg.message_id,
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
