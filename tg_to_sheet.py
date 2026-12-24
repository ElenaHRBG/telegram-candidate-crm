import asyncio
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import gspread
from dotenv import load_dotenv
from telethon import TelegramClient, events

try:
    from gspread.exceptions import CellNotFound
except ImportError:
    class CellNotFound(Exception):
        pass

load_dotenv()

API_ID = int(os.environ['TG_API_ID'])
API_HASH = os.environ['TG_API_HASH']
SESSION = os.getenv('TG_SESSION', '/opt/tg-sheet/data/session')
SHEET_ID = os.environ['SHEET_ID']
GOOGLE_CREDS = os.getenv('GOOGLE_CREDS', '/opt/tg-sheet/data/google.json')
DOWNLOADS = Path(os.getenv('DOWNLOADS', '/opt/tg-sheet/data/files'))
MAX_FILE_MB = int(os.getenv('MAX_FILE_MB', '20'))
CHANNEL_TITLE = os.getenv('CHANNEL_TITLE', 'Кандидаты: файлы')
LINKS_DB = Path(os.getenv('LINKS_DB', '/opt/tg-sheet/data/file_links.json'))
MAX_CELL = 45000
VAC_TAB = os.getenv('VAC_TAB', 'Вакансии')

HEADER = ['Имя', 'Username', 'Вакансия', 'Файлы', 'Переписка', 'Ссылка на чат',
          'Первое сообщение', 'Последнее сообщение', 'ID', 'Сообщений', 'Статус']
ID_COL = 9
FILES_COL = 4
LOCK = threading.Lock()
CHANNEL = None


def parse_vacancies(raw):
    # формат: название=слово1,слово2;название2=слово3
    result = {}
    for part in raw.split(';'):
        if '=' not in part:
            continue
        title, words = part.split('=', 1)
        items = [w.strip().lower() for w in words.split(',') if w.strip()]
        if title.strip() and items:
            result[title.strip()] = items
    return result


ENV_VACANCIES = parse_vacancies(os.getenv('VACANCIES', ''))
_vac_cache = {'t': 0.0, 'data': None}


def matches(low, kw):
    # короткие слова (hr, qa) ищем как целые слова, длинные - по началу слова (рекрутер, рекрутера)
    if len(kw) <= 3:
        pattern = r'(?<!\w)' + re.escape(kw) + r'(?!\w)'
    else:
        pattern = r'(?<!\w)' + re.escape(kw)
    return re.search(pattern, low) is not None


def get_vacancies():
    # список вакансий берется из вкладки "Вакансии" в таблице, обновляется раз в минуту
    now = time.time()
    if _vac_cache['data'] is not None and now - _vac_cache['t'] < 60:
        return _vac_cache['data']
    data = {}
    try:
        rows = sh.worksheet(VAC_TAB).get_all_values()[1:]
        for r in rows:
            if len(r) >= 1 and r[0].strip():
                title = r[0].strip()
                raw = r[1] if len(r) > 1 else ''
                words = [w.strip().lower() for w in raw.replace(';', ',').split(',') if w.strip()]
                words.append(title.lower())
                data[title] = words
    except Exception:
        data = {}
    if not data:
        data = {k: v + [k.lower()] for k, v in ENV_VACANCIES.items()}
    _vac_cache['t'] = now
    _vac_cache['data'] = data
    return data


def detect_vacancy(texts):
    # выбираем вакансию с наибольшим числом совпавших слов; при равенстве первая в списке
    low = ' '.join(texts).lower()
    best, best_n = '', 0
    for title, words in get_vacancies().items():
        n = sum(1 for w in words if matches(low, w))
        if n > best_n:
            best, best_n = title, n
    return best


gc = gspread.service_account(filename=GOOGLE_CREDS)
sh = gc.open_by_key(SHEET_ID)
ws = sh.sheet1
try:
    _loc = sh.fetch_sheet_metadata({'fields': 'properties.locale'})['properties']['locale']
except Exception:
    _loc = 'ru_RU'
SEP = ',' if _loc.startswith('en') else ';'


def link_formula(url, label='Открыть чат'):
    return '=HYPERLINK("' + url + '"' + SEP + '"' + label + '")'


def ensure_header():
    if not ws.row_values(1):
        ws.update(values=[HEADER], range_name='A1', value_input_option='RAW')


def load_links():
    try:
        return json.loads(LINKS_DB.read_text(encoding='utf-8'))
    except Exception:
        return {}


def save_links(data):
    LINKS_DB.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


def build_files_cell(items):
    # items: список [имя, ссылка или None]; каждое имя файла становится ссылкой
    text = ', '.join(name for name, _ in items)
    runs = []
    pos = 0
    for name, url in items:
        runs.append({'startIndex': pos, 'format': {'link': {'uri': url}} if url else {}})
        pos += len(name)
        if pos < len(text):
            runs.append({'startIndex': pos, 'format': {}})
        pos += 2
    return text, runs


def write_files_cell(row, items):
    text, runs = build_files_cell(items)
    body = {'requests': [{'updateCells': {
        'rows': [{'values': [{'userEnteredValue': {'stringValue': text},
                              'textFormatRuns': runs}]}],
        'fields': 'userEnteredValue,textFormatRuns',
        'start': {'sheetId': ws.id, 'rowIndex': row - 1, 'columnIndex': FILES_COL - 1},
    }}]}
    sh.batch_update(body)


def save_to_sheet(uid, name, username, line, vacancy, new_files):
    # new_files: список пар (имя файла, ссылка на сообщение в канале или '')
    with LOCK:
        _save(uid, name, username, line, vacancy, new_files)


def _save(uid, name, username, line, vacancy, new_files):
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    try:
        cell = ws.find(str(uid), in_column=ID_COL)
    except CellNotFound:
        cell = None

    if cell is None:
        uname = '@' + username if username else ''
        link = 'https://t.me/' + username if username else ''
        ws.append_row(
            [name, uname, vacancy, '', line[:MAX_CELL], '', now, now, str(uid), 1, 'новый'],
            value_input_option='RAW',
        )
        new_cell = ws.find(str(uid), in_column=ID_COL)
        if new_cell is None:
            return
        row = new_cell.row
        ws.update(values=[[link_formula(link) if link else 'нет username, искать по имени']],
                  range_name='F' + str(row), value_input_option='USER_ENTERED')
        if username:
            ws.update(values=[[link_formula(link, '@' + username)]],
                      range_name='B' + str(row), value_input_option='USER_ENTERED')
        old_names = ''
    else:
        row = cell.row
        old = ws.row_values(row)
        old += [''] * (len(HEADER) - len(old))
        try:
            count = int(old[9]) + 1
        except ValueError:
            count = 1
        conv = (old[4] + '\n' + line)[-MAX_CELL:]
        vac = old[2] or vacancy
        ws.batch_update([
            {'range': 'C' + str(row), 'values': [[vac]]},
            {'range': 'E' + str(row), 'values': [[conv]]},
            {'range': 'H' + str(row), 'values': [[now]]},
            {'range': 'J' + str(row), 'values': [[count]]},
        ], value_input_option='RAW')
        old_names = old[3]

    if new_files:
        data = load_links()
        items = data.get(str(uid))
        if items is None:
            items = [[n.strip(), None] for n in old_names.split(',') if n.strip()]
        for fname, url in new_files:
            items.append([fname, url or None])
        data[str(uid)] = items
        save_links(data)
        write_files_cell(row, items)


client = TelegramClient(SESSION, API_ID, API_HASH)


async def copy_to_channel(event, path):
    # копия сообщения с файлом в закрытый канал; возвращает ссылку или ''
    if CHANNEL is None:
        return ''
    try:
        sent = await client.forward_messages(CHANNEL, event.message)
    except Exception:
        try:
            sent = await client.send_file(CHANNEL, path, caption=Path(path).name)
        except Exception as e:
            print('Не удалось скопировать файл в канал:', e, flush=True)
            return ''
    if isinstance(sent, list):
        sent = sent[0] if sent else None
    if sent is None:
        return ''
    return 'https://t.me/c/' + str(CHANNEL.id) + '/' + str(sent.id)


@client.on(events.NewMessage(incoming=True))
async def handler(event):
    if not event.is_private:
        return
    sender = await event.get_sender()
    if sender is None or sender.id == 777000:
        return
    if getattr(sender, 'bot', False) or getattr(sender, 'contact', False) or getattr(sender, 'is_self', False):
        return

    files = []
    if event.file and (event.file.size or 0) <= MAX_FILE_MB * 1024 * 1024:
        folder = DOWNLOADS / str(sender.id)
        folder.mkdir(parents=True, exist_ok=True)
        path = await event.download_media(file=str(folder) + '/')
        if path:
            url = await copy_to_channel(event, path)
            files.append((Path(path).name, url))

    text = event.raw_text or ('[файл]' if files else '[сообщение без текста]')
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    line = '[' + now + '] ' + text
    name = ((sender.first_name or '') + ' ' + (sender.last_name or '')).strip()
    texts = [event.raw_text or '']
    try:
        reply = await event.get_reply_message()
        if reply is not None and reply.raw_text:
            texts.append(reply.raw_text)
    except Exception:
        pass
    vacancy = await asyncio.to_thread(detect_vacancy, texts)

    try:
        await asyncio.to_thread(
            save_to_sheet, sender.id, name, sender.username or '', line, vacancy, files)
    except Exception as e:
        print('Ошибка записи в таблицу:', e, flush=True)


async def find_channel():
    global CHANNEL
    async for d in client.iter_dialogs():
        if d.is_channel and not d.is_group and d.name == CHANNEL_TITLE:
            CHANNEL = d.entity
            print('Канал для файлов найден:', CHANNEL_TITLE, flush=True)
            return
    print('Канал "' + CHANNEL_TITLE + '" не найден, файлы без ссылок', flush=True)


async def main():
    await asyncio.to_thread(ensure_header)
    await client.start()
    await find_channel()
    print('Программа запущена', flush=True)
    await client.run_until_disconnected()


asyncio.run(main())
