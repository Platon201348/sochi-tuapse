# -*- coding: utf-8 -*-
"""MAX_3 — тревоги Туапсе с карты «Радара Кубани» (kuban-radar.ru).

Источник: официальный API карты проекта «Радар Кубани»:
    https://kuban-radar.ru/api/events.php
Это их собственный сайт (не Telegram и не MAX). API отдаёт АКТИВНЫЕ
события по районам края: district (например "tuapse"), kind
(тип угрозы), id, text, created_at. Карта обновляет данные каждые
25 секунд. Когда опасность снимается, событие исчезает из списка —
поэтому отбой вычисляется по исчезновению события.

Правила рассылки в канал MAX (шаблон MAX_2, чтобы MAX_1 обновлял
панель city_statuses.json):

- тревога по Туапсе (alarm*, в т.ч. alarm_drone) -> «Туапсе. Атака БПЛА»
- опасность/внимание -> «Туапсе. <Тип> опасность — …»
- работа ПВО -> «Туапсе. Работа ПВО.» (панель не меняет)
- отбой: когда события по Туапсе полностью закончились и это
  подтвердилось на двух запусках подряд (защита от кратковременных
  сбоев API) -> «Туапсе. Отбой атаки БПЛА» / «Отбой <типа> опасности».
  Если события закончились не все — вместо отбоя скрипт повторяет
  сообщения оставшихся событий (панель MAX_1 берёт итог последнего
  сообщения, поэтому после отбоя она бы потеряла ещё активные типы).

Каждый опрос и каждое решение пишется в scripts/MAX_3_decisions.log
(хвост 400 строк) — он коммитится в репозиторий, по нему видно,
что отдал API и почему сообщение не отправлено.
"""
import os
import re
import json
import time

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# --- Настройки ---
API_URL = "https://kuban-radar.ru/api/events.php"
CITY = "tuapse"

MAX_TOKEN = os.environ["MAX_3"]                 # секрет MAX_3 из GitHub Actions
MAX_API = "https://platform-api2.max.ru"
DEST_CHAT_ID = -76288947045824                  # chat_id канала-приёмника в MAX

STATE_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_state.json")
LOG_FILE = os.path.join(os.path.dirname(__file__), "MAX_3_decisions.log")
SOURCE_TAG = "kuban_radar_api"
INIT_TAG = "initialized"

LOG_TAIL = 400                                  # сколько последних строк хранить в журнале
OFF_CONFIRM_SEC = 60                            # событие должно отсутствовать дольше этого
                                                # (два запуска подряд при ежеминутных вызовах)

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}

# сообщения в шаблоне MAX_2
ATTACK_MSG = "Туапсе. Атака БПЛА"
DANGER_MSG = {
    "drone": "Туапсе. Беспилотная опасность — на территории соседнего муниципалитета атака БПЛА.",
    "rocket": "Туапсе. Ракетная опасность — на территории соседнего муниципалитета ракетная атака.",
    "aviation": "Туапсе. Авиационная опасность — на территории соседнего муниципалитета налёт пилотируемой авиации.",
    "sea": "Туапсе. Морская опасность — на территории соседнего муниципалитета атака безэкипажных катеров.",
    "underwater": "Туапсе. Подводная опасность — на территории соседнего муниципалитета применение автономных необитаемых подводных аппаратов.",
    "mvsh": "Туапсе. Опасность МВШ — на территории соседнего муниципалитета перемещение малоразмерных воздушных шаров.",
    "mrsh": "Туапсе. Опасность МРШ — на территории соседнего муниципалитета перемещение малоразмерных разведывательных шаров.",
}
CANCEL_MSG = {
    "drone": "Туапсе. Отбой беспилотной опасности",
    "rocket": "Туапсе. Отбой ракетной опасности",
    "aviation": "Туапсе. Отбой авиационной опасности",
    "sea": "Туапсе. Отбой морской опасности",
    "underwater": "Туапсе. Отбой подводной опасности",
    "mvsh": "Туапсе. Отбой опасности МВШ",
    "mrsh": "Туапсе. Отбой опасности МРШ",
}
ALARM_CANCEL = "Туапсе. Отбой атаки БПЛА"
PVO_MSG = "Туапсе. Работа ПВО."
SKIP_KINDS = {"other"}

# тип события API -> (семейство для сообщений, уровень 0..3)
# 0 — тревога (атака), 1 — ракетная опасность, 2 — прочие опасности,
# 3 — работа ПВО (панель не меняет).
KINDS = {
    "alarm":              ("drone", 0),
    "alarm_drone":        ("drone", 0),
    "alarm_rocket":       ("rocket", 1),
    "alarm_aviation":     ("aviation", 2),
    "alarm_jet":          ("aviation", 2),
    "danger":             ("drone", 2),
    "danger_rocket":      ("rocket", 1),
    "danger_drone":       ("drone", 2),
    "pvo":                ("pvo", 3),
    "aviation":           ("aviation", 2),
    "warning":            ("drone", 2),
    "attention":          ("drone", 2),
    "attention_rocket":   ("rocket", 1),
    "attention_drone":    ("drone", 2),
    "attention_aviation": ("aviation", 2),
    "attention_jet":      ("aviation", 2),
}


def normalize_kind(kind: str):
    """('семейство', уровень) или ('other', 4) для незнакомых типов."""
    if kind in KINDS:
        return KINDS[kind]
    if kind.startswith("alarm"):
        return ("drone", 0)
    if kind.startswith("danger") or kind.startswith("attention") or kind.startswith("warning"):
        return ("drone", 2)
    return ("other", 4)


def message_for(kind: str) -> str:
    family, level = normalize_kind(kind)
    if level == 0:
        return ATTACK_MSG
    if level == 3:
        return PVO_MSG
    if family == "other":
        return None
    return DANGER_MSG[family]


def cancel_for(kind: str) -> str:
    family, level = normalize_kind(kind)
    if level == 0:
        return ALARM_CANCEL
    if level in (3, 4):
        return None
    return CANCEL_MSG[family]


def log_line(text: str):
    lines = []
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    lines.append(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text)
    lines = lines[-LOG_TAIL:]
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def fetch_events():
    """Активные события Туапсе: {kind: [id, ...]}. None — если API сбойнул."""
    r = requests.get(API_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    try:
        data = r.json()
    except ValueError:
        log_line(f"ОШИБКА: API вернул не-JSON ({len(r.text)} байт: {r.text[:200]!r})")
        return None
    if not isinstance(data, list):
        log_line(f"ОШИБКА: неожиданный формат ответа: {str(data)[:200]}")
        return None

    active = {}
    for ev in data:
        district = str(ev.get("district") or "").lower()
        if district != CITY:
            continue
        kind = str(ev.get("kind") or "other")
        active.setdefault(kind, []).append(ev.get("id"))
    return active


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def send_to_max(text):
    resp = requests.post(
        f"{MAX_API}/messages",
        params={"chat_id": DEST_CHAT_ID},
        headers={"Authorization": MAX_TOKEN},
        json={"text": text},
        timeout=15,
        verify=False,          # у MAX сертификат Минцифры, раннер его не знает
    )
    resp.raise_for_status()


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
            if state.get("source") == SOURCE_TAG:
                state.setdefault("open", {})
                state.setdefault("pending", {})
                state.setdefault("initialized", False)
                return state
        except (ValueError, OSError):
            pass
    return {"source": SOURCE_TAG, "open": {}, "pending": {}, "initialized": False}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"source": SOURCE_TAG,
                   "initialized": bool(state.get(INIT_TAG)),
                   "open": state["open"],
                   "pending": state["pending"]}, f, ensure_ascii=False)


def main():
    state = load_state()
    open_kinds = state["open"]          # kind -> "1" (событие открыто)
    pending = state["pending"]          # kind -> iso первого отсутствия

    active = fetch_events()
    if active is None:
        print("API недоступен — отбои не отправляются, состояние не меняется")
        return

    first_run = not state.get(INIT_TAG)
    if first_run:
        # первый запуск: запоминаем активные события, ничего не рассылаем
        for kind in active:
            open_kinds[kind] = "1"
        state[INIT_TAG] = True
        save_state(state)
        print(f"Первый запуск: открыто типов {len(open_kinds)}, рассылки не было")
        log_line("первый запуск, активные типы: " + (", ".join(sorted(open_kinds)) or "нет"))
        return

    sent = []
    needs_repeat = False    # событие кончилось, но остались активные типы
    cancel_sent = False     # в этом запуске отбой уже отправлен

    def do_send(text, kind, why):
        if text:
            send_to_max(text)
            sent.append(text)
            log_line(f"SENT ({why}, kind={kind}): {text}")
            print(f"Отправлено ({why}): {text}")

    # 1) подтверждённые исчезновения
    for kind in sorted(pending):
        first_absence = pending[kind]
        if kind in active:
            del pending[kind]
            continue
        elapsed = time.time() - time.mktime(time.strptime(first_absence, "%Y-%m-%dT%H:%M:%S"))
        if elapsed < OFF_CONFIRM_SEC:
            continue
        del pending[kind]
        if kind in open_kinds:
            del open_kinds[kind]
        msg = cancel_for(kind)
        if msg is None:
            log_line(f"SKIP отбой (kind={kind}): для типа нет сообщения в шаблоне")
            continue
        if active:
            # закончился не весь набор: не отбиваем, а повторяем оставшиеся
            log_line(f"SKIP отбой (kind={kind}): ещё активны типы {', '.join(sorted(active))}")
            needs_repeat = True
            continue
        if cancel_sent:
            # MAX_1 после первого отбоя уже снял все флаги города
            log_line(f"SKIP отбой (kind={kind}): дублирует уже отправленный отбой")
            continue
        cancel_sent = True
        do_send(msg, kind, "отбой")

    # 2) новые события
    for kind in sorted(active):
        if kind not in open_kinds:
            open_kinds[kind] = "1"
            msg = message_for(kind)
            do_send(msg, kind, "новое событие")

    # 3) повтор активных типов, если в этом запуске что-то менялось
    #    (панель MAX_1 берёт итог последнего сообщения)
    if sent or needs_repeat:
        remaining = [k for k in sorted(active, key=lambda k: normalize_kind(k)[1]) if k in open_kinds]
        for kind in remaining:
            msg = message_for(kind)
            if msg and msg not in sent:
                do_send(msg, kind, "повтор активного")

    # 4) фиксируем первые отсутствия
    for kind in list(open_kinds):
        if kind not in active and kind not in pending:
            pending[kind] = now_iso()
            log_line(f"событие kind={kind} пропало, ждём подтверждение")

    save_state(state)
    if not sent:
        print(f"Изменений нет (активные типы: {', '.join(sorted(active)) or 'нет'})")


if __name__ == "__main__":
    main()
