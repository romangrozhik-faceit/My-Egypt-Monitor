import os
import json
import time
import threading
import re
from concurrent.futures import ThreadPoolExecutor
from http.server import HTTPServer, BaseHTTPRequestHandler
import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = str(os.environ.get("CHAT_ID", "")).strip()
PORT = int(os.environ.get("PORT", 10000))

TG_API_BASE = "https://" + "api.telegram.org" + "/bot"
CONFIG_FILE = "config.json"
HISTORY_FILE = "history.json"

DEFAULT_BUDGET = 12000
MIN_TOTAL_PRICE = 5000
MIN_NIGHTS = 7
MIN_STARS = 4
VALID_MEALS = ["AI", "UAI", "UAL", "ALL", "ВСЕ ВКЛЮЧЕНО", "ВСЁ ВКЛЮЧЕНО", "УЛЬТРА"]
TARGET_RESORTS = ["шарм", "sharm", "хургад", "hurghada", "макади", "makadi", "сахл", "sahl", "египет", "egypt"]

WHITELIST_KEYWORDS = [
    "jaz fanara", "movenpick", "mövenpick", "novotel sharm", "novotel beach", "novotel palm",
    "reef oasis blue bay", "sentido reef oasis", "sunrise diamond",
    "iberotel palace", "monte carlo sharm", "royal monte carlo",
    "sunrise crystal bay", "sunrise grand select crystal bay",
    "steigenberger aldau", "steigenberger pure",
    "pickalbatros citadel", "albatros citadel",
    "desert rose", "sunrise royal makadi"
]

FREE_MINIBAR_DETAILS = {
    "steigenberger aldau": "вода, газировка, пиво (ежедневно)",
    "steigenberger pure": "вода, газировка, местное пиво (ежедневно)",
    "sunrise diamond": "вода, соки, газировка (пиво — на UAI)",
    "sunrise crystal bay": "вода, газировка (пиво — раз в неделю)",
    "sunrise grand select crystal bay": "вода, газировка (пиво — раз в неделю)",
    "sunrise royal makadi": "вода, газировка (пиво — на UAI)",
    "monte carlo sharm": "вода, кола, спрайт (без алкоголя)",
    "royal monte carlo": "вода, газировка, пиво (ежедневно)",
    "pickalbatros citadel": "вода, кола, фанта, спрайт (без пива)",
    "albatros citadel": "вода, кола, фанта, спрайт (без пива)",
    "desert rose": "вода, соки, газировка (раз в 2 дня)",
    "sentido reef oasis": "вода и газировка (без алкоголя)"
}

MAIN_KEYBOARD = {
    "keyboard": [
        [{"text": "🔄 Обновить список"}, {"text": "💰 Задать бюджет"}],
        [{"text": "🧹 Очистить историю"}]
    ],
    "resize_keyboard": True
}

is_scanning = False
waiting_for_budget = False

def load_json(filename, default):
    if os.path.exists(filename):
        try:
            with open(filename, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default

def save_json(filename, data):
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def get_budget():
    return int(load_json(CONFIG_FILE, {"max_price": DEFAULT_BUDGET}).get("max_price", DEFAULT_BUDGET))

def set_budget(new_price):
    config = load_json(CONFIG_FILE, {})
    config["max_price"] = int(new_price)
    save_json(CONFIG_FILE, config)

def send_telegram(text, reply_markup=MAIN_KEYBOARD):
    if not BOT_TOKEN or not CHAT_ID:
        return
    url = f"{TG_API_BASE}{BOT_TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        requests.post(url, json=payload, timeout=15)
    except Exception as e:
        print(f"Ошибка Telegram: {e}")

def is_whitelisted(hotel_name):
    return any(kw in hotel_name.lower() for kw in WHITELIST_KEYWORDS)

def get_minibar_info(hotel_name):
    name_low = hotel_name.lower()
    for kw, details in FREE_MINIBAR_DETAILS.items():
        if kw in name_low:
            return details
    return None

def check_tour_valid(tour, max_budget):
    if tour["price"] < MIN_TOTAL_PRICE or tour["price"] > max_budget:
        return False
    if tour["nights"] < MIN_NIGHTS:
        return False
    if tour.get("stars", 0) < MIN_STARS and not is_whitelisted(tour["hotel"]):
        return False
    if not any(m in str(tour["meal"]).upper() for m in VALID_MEALS):
        return False
    loc = (tour.get("resort", "") + " " + tour["hotel"]).lower()
    if not any(r in loc for r in TARGET_RESORTS):
        return False
    return True
def parse_line_or_card(text, link, source_name, resort_hint="", allow_default_ai=False, default_type="✈️ Авиатур"):
    text_clean = re.sub(r"\s+", " ", text).strip()
    text_low = text_clean.lower()

    bad_places = ["из москвы", "вылет из мск", "из спб", "из питера", "из киева", "индия", "гоа", "оаэ", "турция", "вьетнам", "таиланд", "тайланд", "марса-алам", "эль-аламейн", "сафага", "эль-гуна"]
    if any(c in text_low for c in bad_places):
        return None

    has_ai = bool(re.search(r"(?:uai|ual|\bai\b|\ball\b|всё включено|все включено|ультра)", text_low))
    has_bad_meal = bool(re.search(r"\b(?:bb|hb|fb|ro|завтрак|полупансион)\b", text_low))
    if has_bad_meal and not has_ai:
        return None

    byn_matches = re.findall(r"(\d[\d\s]{2,6})(?:[.,]\d{1,2})?\s*(?:byn|бел\.?\s*руб|р\.|руб)", text_low)
    usd_matches = re.findall(r"(?:от\s*)?(\d[\d\s]{2,5})(?:[.,]\d{1,2})?\s*(?:usd|\$)", text_low)

    if byn_matches:
        raw_price = int(re.sub(r"\s+", "", byn_matches[0]))
    elif usd_matches:
        raw_price = int(int(re.sub(r"\s+", "", usd_matches[0])) * 3.25)
    else:
        return None

    if raw_price < 1500:
        return None

    if any(k in text_low for k in ["за 1 чел", "за человека", "1/2 dbl", "на человека", "/чел"]):
        total_price = raw_price * 4
        one_room_price = raw_price * 2
    elif raw_price < 7500 or "на двоих" in text_low:
        one_room_price = raw_price
        total_price = raw_price * 2
    else:
        total_price = raw_price
        one_room_price = raw_price // 2

    nights_match = re.search(r"(\d{1,2})\s*(?:ноч|нч)", text_low)
    nights = int(nights_match.group(1)) if nights_match else 7

    hotel_match = re.search(r"([A-Za-zА-Яа-яЁё0-9&\-\(\)\s\'\.]{4,65}?\s*[45]\s*(?:\*|★|зв)\+?)", text_clean)
    if hotel_match:
        hotel_name = hotel_match.group(1).strip(" -–—•|🏨✨🔥,")
        hotel_name = re.sub(r"^(?:египет|шарм-эль-шейх|хургада|макади|сахл-хашиш|от\s*\d+\s*byn)[,\s\-]+", "", hotel_name, flags=re.I)
        stars_m = re.search(r"([45])", hotel_name)
        stars = int(stars_m.group(1)) if stars_m else 4
    else:
        stars_m = re.search(r"([45])\s*(?:\*|★|зв)", text_clean)
        stars = int(stars_m.group(1)) if stars_m else (5 if is_whitelisted(text_clean) else 0)
        hotel_name = re.split(r"(?:вылет|цена|от\s*\d|\d+\s*ноч|\d+\s*нч|горящий|раннее)", text_clean, flags=re.I)[0][:60].strip(" -–—•|🏨✨🔥,")

    bad_names = ["суперцены", "в отеле", "ночей в", "подбор тура", "горящие туры", "стоимость с перелетом"]
    if len(hotel_name) < 4 or any(b in hotel_name.lower() for b in bad_names):
        return None

    if any(x in text_low for x in ["uai", "ual", "ультра", "ultra"]):
        meal = "UAI (Ультра)"
    elif has_ai:
        meal = "AI"
    elif allow_default_ai:
        meal = "AI (уточнить)"
    else:
        meal = ""

    combined_loc = (resort_hint + " " + text_low)
    hurgada_kw = ["хургад", "hurghada", "макади", "makadi", "сахл", "sahl", "desert rose", "albatros palace", "citadel", "crystal bay", "dana beach", "titanic", "jaz makadi", "steigenberger aldau", "steigenberger pure", "serenity", "baron palace", "hilton hurghada", "pharaoh", "premier le reve", "pyramisa", "tropitel sahl", "aladdin", "ali baba", "jungle aqua", "meraki", "sindbad", "serry beach"]
    sharm_kw = ["шарм", "sharm", "наама", "naama", "рас-ум", "шаркс", "набк", "хадаба", "charmillion", "domina", "cyrene", "continental plaza", "jaz fanara", "reef oasis", "iberotel palace", "monte carlo", "novotel", "movenpick", "mövenpick", "sunrise diamond", "sultan gardens", "rixos", "savoy", "baron resort", "baron palms", "cleopatra", "concorde", "coral sea", "dreams beach", "faraana", "gafy", "ghazala", "island view", "jaz belvedere", "jaz mirabel", "maritim", "marriott sharm", "nubian", "parrotel", "rehana", "renaissance", "sheraton sharm", "sierra", "siva sharm", "stella di mare", "sunrise montemare", "xperience", "albatros moderna", "laguna club"]

    if any(x in combined_loc for x in hurgada_kw):
        resort = "Хургада"
    elif any(x in combined_loc for x in sharm_kw):
        resort = "Шарм-эль-Шейх"
    elif "египет" in combined_loc or "egypt" in combined_loc or resort_hint:
        resort = resort_hint if resort_hint else "Египет"
    else:
        resort = ""

    if "горящ" in text_low:
        tour_type = "🔥 Горящий тур"
    elif "ранн" in text_low:
        tour_type = "📅 Раннее бронирование"
    else:
        tour_type = default_type

    return {
        "id": f"{source_name}_{hotel_name}_{total_price}_{nights}",
        "hotel": hotel_name,
        "resort": resort,
        "nights": nights,
        "stars": stars,
        "meal": meal,
        "price": total_price,
        "one_room": one_room_price,
        "tour_type": tour_type,
        "source": source_name,
        "link": link
    }
def scrape_web_page(item):
    source_name, base_url, page_url, r_hint, tour_type = item
    found = []
    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"}
    price_rx = re.compile(r"\d[\d\s]{2,6}(?:[.,]\d{1,2})?\s*(?:byn|бел\.?\s*руб|руб|р\.|\$|usd)", re.I)
    try:
        resp = requests.get(page_url, headers=headers, timeout=14)
        if resp.status_code != 200:
            return found
        soup = BeautifulSoup(resp.text, "html.parser")
        for block in soup.find_all(["div", "article", "li", "tr"]):
            txt = block.get_text(" ", strip=True)
            if not (25 < len(txt) < 420) or not price_rx.search(txt):
                continue
            a_tag = block.find("a", href=True)
            link = a_tag["href"] if a_tag else page_url
            if link.startswith("/"):
                link = base_url + link
            elif not link.startswith("http"):
                link = page_url
            parsed = parse_line_or_card(txt, link, source_name, r_hint, allow_default_ai=True, default_type=tour_type)
            if parsed:
                found.append(parsed)
    except Exception as e:
        print(f"Ошибка сайта {source_name}: {e}")
    return found

def scrape_tg_channel(item):
    source_name, url = item
    found = []
    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"}
    try:
        resp = requests.get(url, headers=headers, timeout=12)
        if resp.status_code != 200:
            return found
        soup = BeautifulSoup(resp.text, "html.parser")
        for msg_wrap in soup.find_all("div", class_="tgme_widget_message"):
            text_el = msg_wrap.find("div", class_="tgme_widget_message_text")
            if not text_el:
                continue
            full_text = text_el.get_text("\n", strip=True)
            full_low = full_text.lower()

            post_resort = ""
            if any(x in full_low for x in ["хургад", "макади", "сахл"]):
                post_resort = "Хургада"
            elif any(x in full_low for x in ["шарм", "наама", "рас-ум"]):
                post_resort = "Шарм-эль-Шейх"
            elif "египет" in full_low:
                post_resort = "Египет"
            if not post_resort:
                continue

            tg_type = "🔥 Горящий тур (TG)" if "горящ" in full_low else ("📅 Раннее бронирование (TG)" if "ранн" in full_low else "✈️ Авиатур (TG)")
            post_link = msg_wrap.get("data-post", "")
            direct_link = ("https://" + "t.me/" + post_link) if post_link else url.replace("/s/", "/")

            lines = [ln.strip() for ln in full_text.split("\n") if len(ln.strip()) > 15]
            found_in_lines = 0
            for line in lines:
                if re.search(r"\d{3,5}(?:[.,]\d{1,2})?\s*(?:byn|р\.|руб|usd|\$)", line, re.I):
                    enriched = line
                    if not re.search(r"\d+\s*(?:ноч|нч)", line, re.I):
                        nm = re.search(r"(\d{1,2}\s*(?:ноч|нч))", full_low)
                        if nm:
                            enriched += f" {nm.group(1)}"
                    if not re.search(r"(?:uai|ai|все включено|всё включено|ультра)", line, re.I):
                        if "ультра" in full_low or "uai" in full_low:
                            enriched += " UAI"
                        elif "всё включено" in full_low or "все включено" in full_low or " ai" in full_low:
                            enriched += " AI"
                    parsed = parse_line_or_card(enriched, direct_link, source_name, post_resort, allow_default_ai=False, default_type=tg_type)
                    if parsed:
                        found.append(parsed)
                        found_in_lines += 1

            if found_in_lines == 0:
                parsed = parse_line_or_card(full_text, direct_link, source_name, post_resort, allow_default_ai=False, default_type=tg_type)
                if parsed:
                    found.append(parsed)
    except Exception as e:
        print(f"Ошибка канала {source_name}: {e}")
    return found

def fetch_tours():
    p = "https://"
    web_sources = [
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/", "Египет", "🏷 Акция / Витрина"),
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/goryashchie-tury/egipet.html", "Египет", "🔥 Горящий тур"),
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/aviaturi/egipet.html", "Египет", "✈️ Авиатур"),
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/rannee-bronirovanie/egipet.html", "Египет", "📅 Раннее бронирование"),
        ("Tury.by", p + "tury.by", p + "tury.by/tours/egipet/", "Египет", "✈️ Авиатур"),
        ("Tury.by", p + "tury.by", p + "tury.by/tours/egipet/tury-v-egipet-iz-minska/", "Египет", "✈️ Авиатур"),
        ("Turmarket", p + "www.turmarket.by", p + "www.turmarket.by/", "", "🏷 Витрина"),
        ("Softtour", p + "www.softtour.by", p + "www.softtour.by/tour/country/egypt/town/minsk/new/usd", "Египет", "✈️ Авиатур"),
        ("Belturizm", p + "belturizm.by", p + "belturizm.by/tury-v-egipet/", "Египет", "✈️ Авиатур"),
        ("Podbortura", p + "podbortura.by", p + "podbortura.by/tury-v-egipet/", "Египет", "✈️ Авиатур"),
        ("Интерсити", p + "intercity.by", p + "intercity.by/countries/egipet/", "Египет", "✈️ Авиатур"),
        ("Ростинг", p + "rosting.by", p + "rosting.by/countries/egypt/", "Египет", "✈️ Авиатур"),
        ("TravelHouse", p + "th.by", p + "th.by/tours/egypt/", "Египет", "✈️ Авиатур"),
        ("Alltour", p + "alltour.by", p + "alltour.by/tury-v-egipet/", "Египет", "✈️ Авиатур"),
        ("Travel.by", p + "travel.by", p + "travel.by/tours/egypt", "Египет", "✈️ Авиатур")
    ]
    tg_web = p + "t.me" + "/s/"
    tg_sources = [
        ("TEZ TOUR BY", tg_web + "teztourby"), ("Ростинг TG", tg_web + "rosting_by"),
        ("Coral BY TG", tg_web + "coraltravel_by"), ("Интерсити TG", tg_web + "intercity_by"),
        ("Аэробелсервис TG", tg_web + "belservice_by"), ("Softtour TG", tg_web + "softtour_by"),
        ("TH.BY Горящие", tg_web + "travelhouse_minsk"), ("Горящие Минск", tg_web + "travelby"),
        ("Белтурист TG", tg_web + "beltourizm"), ("Санни Холидейз", tg_web + "sunnyholidays_by")
    ]
    tours = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        for res in executor.map(scrape_web_page, web_sources):
            tours.extend(res)
        for res in executor.map(scrape_tg_channel, tg_sources):
            tours.extend(res)
    unique = {}
    for t in tours:
        key = f"{t['hotel'].lower()[:25]}_{t['price']}_{t['nights']}"
        if key not in unique:
            unique[key] = t
    return list(unique.values())
def run_scan(manual=False):
    global is_scanning
    if is_scanning:
        if manual:
            send_telegram("⏳ Поиск уже запущен, подождите пару секунд...")
        return
    is_scanning = True
    try:
        max_budget = get_budget()
        history = load_json(HISTORY_FILE, [])
        all_tours = fetch_tours()
        valid_tours = [t for t in all_tours if check_tour_valid(t, max_budget)]
        new_tours = [t for t in valid_tours if t["id"] not in history]

        if new_tours:
            new_tours.sort(key=lambda x: (not is_whitelisted(x["hotel"]), x["price"]))
            for tour in new_tours[:35]:
                badge = "🚨 <b>ТОП! (Белый список)</b>\n" if is_whitelisted(tour["hotel"]) else ""
                mb_info = get_minibar_info(tour["hotel"])
                minibar = f"🍹 Мини-бар: <i>{mb_info}</i>\n" if mb_info else ""
                one_room = tour.get("one_room", tour["price"] // 2)
                msg = (
                    f"{badge}{minibar}"
                    f"🏨 <b>{tour['hotel']}</b> ({tour['resort']})\n"
                    f"📌 Тип: <b>{tour['tour_type']}</b>\n"
                    f"🌙 Ночей: <b>{tour['nights']} нч</b> | 🍽 <b>{tour['meal']}</b>\n"
                    f"💰 1 номер: {one_room} BYN | 4 чел: <b>{tour['price']} BYN</b>\n"
                    f"🔗 <a href='{tour['link']}'>Открыть тур ({tour['source']})</a>"
                )
                send_telegram(msg)
                history.append(tour["id"])
                time.sleep(0.4)
            save_json(HISTORY_FILE, history[-500:])
        elif manual:
            send_telegram(
                f"🤷‍♂️ Под ваши фильтры (до <b>{max_budget} BYN</b>, от <b>7 ночей</b>, "
                f"от <b>4★</b>, питание от <b>AI</b>, Шарм и Хургада) новых туров сейчас нет.\n"
                f"<i>(Всего распознано карточек: {len(all_tours)}, подошло: {len(valid_tours)})</i>"
            )
    finally:
        is_scanning = False

def telegram_polling():
    global waiting_for_budget
    offset = 0
    while True:
        try:
            url = f"{TG_API_BASE}{BOT_TOKEN}/getUpdates"
            resp = requests.get(url, params={"offset": offset, "timeout": 30}, timeout=35)
            data = resp.json()
            if not data.get("ok"):
                time.sleep(5)
                continue
            for update in data.get("result", []):
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text = msg.get("text", "").strip()
                if not text or (CHAT_ID and chat_id != CHAT_ID):
                    continue
                if text == "/start":
                    waiting_for_budget = False
                    send_telegram(
                        f"👋 <b>Бот мониторинга туров готов!</b>\n\n"
                        f"📌 <b>Активные критерии:</b>\n"
                        f"• Направления: <b>Шарм-эль-Шейх и Хургада</b> (из Минска)\n"
                        f"• Отели: <b>от 4★ и выше</b> (белый список помечается 🚨 ТОП!)\n"
                        f"• Питание: <b>от AI (Всё включено) и выше</b>\n"
                        f"• Длительность: <b>от 7 ночей</b>\n"
                        f"• Текущий бюджет: <b>до {get_budget()} BYN</b>"
                    )
                elif text == "🔄 Обновить список":
                    waiting_for_budget = False
                    send_telegram("🔍 Сканирую 10 сайтов РБ и 10 Telegram-каналов...")
                    threading.Thread(target=run_scan, args=(True,), daemon=True).start()
                elif text == "💰 Задать бюджет":
                    waiting_for_budget = True
                    send_telegram(f"Текущий лимит: <b>{get_budget()} BYN</b>.\nОтправьте в чат новую сумму цифрами (например: 12500):")
                elif text == "🧹 Очистить историю":
                    waiting_for_budget = False
                    save_json(HISTORY_FILE, [])
                    send_telegram("🧹 <b>История просмотренных туров очищена!</b>\nНажмите <b>🔄 Обновить список</b>, чтобы загрузить все актуальные туры заново.")
                elif text.replace(" ", "").isdigit():
                    new_val = int(text.replace(" ", ""))
                    if 3000 <= new_val <= 100000:
                        set_budget(new_val)
                        waiting_for_budget = False
                        send_telegram(f"✅ Новый бюджет установлен: <b>до {new_val} BYN</b>.")
                    else:
                        send_telegram("⚠️ Введите корректную сумму в BYN (например, 12000).")
                elif waiting_for_budget:
                    send_telegram("⚠️ Пожалуйста, введите бюджет только цифрами (например, 12000).")
        except Exception as e:
            print(f"Ошибка polling: {e}")
            time.sleep(5)

def background_scheduler():
    while True:
        run_scan(manual=False)
        time.sleep(24 * 60 * 60)

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Bot is running!")
    def log_message(self, format, *args):
        pass

if __name__ == "__main__":
    print("Запуск бота...")
    threading.Thread(target=telegram_polling, daemon=True).start()
    threading.Thread(target=background_scheduler, daemon=True).start()
    server = HTTPServer(("0.0.0.0", PORT), HealthHandler)
    print(f"Сервер запущен на порту {PORT}")
    server.serve_forever()
