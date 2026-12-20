import os
import re
import json
import time
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timezone, timedelta
from curl_cffi import requests as cffi_requests

TOKEN = os.getenv("BOT_TOKEN", "9257801183:AAHfb3NeFt5hfIAnxjpj9S5gotrCyuq7tLI")
CHAT_IDS = ["757987493", "1941981584"]

QUEUE_SLUG = "cherha-3-2"  # при необходимости замените на "cherha-4-2"
QUEUE_LABEL = "3.2"        # при необходимости замените на "4.2"
URL = f"https://bezsvitla.com.ua/chernihivska-oblast/{QUEUE_SLUG}"
STATE_FILE = "state.json"


def get_kyiv_now():
    # Зима в Украине: UTC+2
    return datetime.now(timezone(timedelta(hours=2)))


def get_current_date_ukr():
    months = {
        1: "січня", 2: "лютого", 3: "березня", 4: "квітня",
        5: "травня", 6: "червня", 7: "липня", 8: "серпня",
        9: "вересня", 10: "жовтня", 11: "листопада", 12: "грудня"
    }
    now = get_kyiv_now()
    return f"{now.day} {months[now.month]}"


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return {
                        "last_schedule": data.get("last_schedule", ""),
                        "messages": data.get("messages", {})
                    }
        except Exception as e:
            print(f"Не удалось прочитать {STATE_FILE}: {e}")
    return {"last_schedule": "", "messages": {}}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def fetch_html():
    response = None
    for attempt in range(3):
        try:
            response = cffi_requests.get(URL, impersonate="chrome", timeout=20)
            if response.status_code == 200:
                return response.text
            print(f"Попытка {attempt + 1}: код {response.status_code}, ждем 5 сек...")
            time.sleep(5)
        except Exception as e:
            print(f"Попытка {attempt + 1} ошибка: {e}")
            time.sleep(5)

    code = response.status_code if response is not None else "нет ответа"
    print(f"Ошибка загрузки: {code}")
    return None


def parse_schedule(html):
    soup = BeautifulSoup(html, "html.parser")
    result_lines = []
    time_pattern = re.compile(r'(\d{2}:\d{2})\s*[\-–—]\s*(\d{2}:\d{2})')

    for element in soup.find_all(True):
        text = element.get_text(" ", strip=True)
        match = time_pattern.search(text)

        if match and len(text) < 35:
            interval = f"{match.group(1)} - {match.group(2)}"

            parent = element.find_parent()
            classes = " ".join(element.get("class", []))
            parent_classes = " ".join(parent.get("class", [])) if parent else ""
            combined_classes = (classes + " " + parent_classes).lower()

            is_off = any(
                c in combined_classes
                for c in ["off", "red", "danger", "disable", "outage", "no-light"]
            )

            full_html = str(parent).lower() if parent else str(element).lower()
            if "вимк" in full_html or "нема" in full_html or 'class="off' in full_html:
                is_off = True

            status_text = "немає світла" if is_off else "є світло"
            line = f"{interval} — {status_text}"

            if line not in result_lines and not any(interval in existing for existing in result_lines):
                result_lines.append(line)

    return result_lines


def delete_telegram_message(chat_id, message_id):
    url = f"https://api.telegram.org/bot{TOKEN}/deleteMessage"
    try:
        res = requests.post(url, json={"chat_id": str(chat_id), "message_id": int(message_id)}, timeout=15)
        print(f"Удаление сообщения {message_id} для {chat_id}: статус {res.status_code}")
    except Exception as e:
        print(f"Ошибка удаления сообщения {message_id} для {chat_id}: {e}")


def send_telegram_message(chat_id, text):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    payload = {
        "chat_id": str(chat_id),
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    try:
        res = requests.post(url, json=payload, timeout=15)
        print(f"Отправка для {chat_id}: статус {res.status_code}")
        if res.status_code == 200:
            data = res.json()
            return data.get("result", {}).get("message_id")
        print(f"Ответ Telegram для {chat_id}: {res.text}")
    except Exception as e:
        print(f"Ошибка отправки для {chat_id}: {e}")
    return None


def check_schedule():
    html = fetch_html()
    if not html:
        return

    result_lines = parse_schedule(html)
    if not result_lines:
        print("Не удалось найти интервалы расписания.")
        return

    date_str = get_current_date_ukr()
    schedule_body = "\n".join(result_lines)
    # Сравниваем дату + интервалы (без ссылки, чтобы не реагировать на мелочи)
    compare_key = f"{date_str}\n{schedule_body}"

    state = load_state()
    if state.get("last_schedule") == compare_key:
        print("График не изменился. Пропускаем отправку.")
        return

    message = (
        f"⚡ <b>ГРАФІК СВІТЛА (Черга {QUEUE_LABEL})</b>\n"
        f" <b>Дата: {date_str}</b>\n\n"
        f"{schedule_body}\n\n"
        f"🔗 <a href='{URL}'>Переглянути на сайті</a>"
    )

    new_messages = {}
    old_messages = state.get("messages", {})

    for chat_id in CHAT_IDS:
        chat_key = str(chat_id)
        old_msg_id = old_messages.get(chat_key)
        if old_msg_id:
            delete_telegram_message(chat_key, old_msg_id)

        new_msg_id = send_telegram_message(chat_key, message)
        if new_msg_id is not None:
            new_messages[chat_key] = new_msg_id

    state["last_schedule"] = compare_key
    state["messages"] = new_messages
    save_state(state)
    print("Состояние обновлено.")


if __name__ == "__main__":
    check_schedule()
