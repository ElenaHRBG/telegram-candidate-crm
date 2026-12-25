# telegram-candidate-crm: a mini-CRM for recruiters, Telegram messages from unknown people in one Google Sheet

A small Python program (Telethon + gspread) for recruiters who get hundreds of Telegram messages from candidates. It watches your Telegram account and writes every new message from people who are **not in your contacts** into a Google Sheet.

- One person = one row; repeated messages are appended to the same row.
- The vacancy is detected automatically from keywords in the `Вакансии` (Vacancies) tab of the sheet. Re-read once a minute, no restart needed.
- Resumes and photos are copied to a private Telegram channel; the file name in the sheet becomes a link to that copy.
- The status column (new, in progress, call, offer, reserve, rejected) is yours; the program never overwrites it.
- The program only **reads** incoming messages. It never sends or replies.

## How it works
```
Candidate -> your Telegram -> program on a server -> Google Sheet (text, vacancy, status)
                                                  -> private channel (copies of files)
```

## Setup (about one hour)
1. Get `api_id` and `api_hash` at https://my.telegram.org ("API development tools").
2. Create an empty Google Sheet and note its ID (the part of the URL between `/d/` and `/edit`).
3. In Google Cloud: create a project, enable Google Sheets API, create a service account, download its key as `google.json`, share the sheet with the service account email as Editor.
4. In Telegram create a **private** channel named exactly `Кандидаты: файлы` (or set `CHANNEL_TITLE`). Without it the program still works, but file names will not be links.
5. On an Ubuntu server:
   ```bash
   sudo apt update && sudo apt install -y python3-venv
   sudo useradd -r -m -s /bin/bash tgsheet
   sudo mkdir -p /opt/tg-sheet/data
   # copy tg_to_sheet.py, requirements.txt, tg-sheet.service and your .env (from .env.example) to /opt/tg-sheet
   # copy google.json to /opt/tg-sheet/data/
   sudo chown -R tgsheet:tgsheet /opt/tg-sheet
   sudo -u tgsheet bash -c "cd /opt/tg-sheet && python3 -m venv venv && venv/bin/pip install -r requirements.txt"
   sudo chmod 600 /opt/tg-sheet/.env /opt/tg-sheet/data/google.json
   ```
6. First run by hand to log in to Telegram (phone number, code, 2FA password if enabled):
   ```bash
   sudo -u tgsheet bash -c "cd /opt/tg-sheet && set -a && . ./.env && set +a && venv/bin/python tg_to_sheet.py"
   ```
   When "Программа запущена" appears, press Ctrl+C.
7. Enable autostart:
   ```bash
   sudo cp /opt/tg-sheet/tg-sheet.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now tg-sheet
   ```

## Security and personal data
- **Never commit** `.env`, `google.json`, or any `session` file. The `.gitignore` here excludes them. A session file gives full access to your Telegram account.
- Do not paste secrets, candidate names or messages into AI chats or issues.
- The program stores personal data of candidates (name, username, messages, CVs). You are the data controller (GDPR) and responsible for legal basis, retention and deletion. This is not legal advice.
- Telegram API terms apply. Use only on your own account.

## Status
Tested on test data with a test account; there are no figures from real candidate flows. Provided as is, without warranty.

Author: [Elena Shchelchkova](https://www.linkedin.com/in/elenabg)

---

## По-русски
**telegram-candidate-crm** - небольшая программа (мини-CRM) для рекрутеров: она сама записывает каждое новое сообщение от незнакомых людей в Telegram в Google-таблицу. Один человек - одна строка, вакансия определяется по ключевым словам из вкладки "Вакансии", резюме и фото копируются в закрытый канал, а название файла в таблице становится ссылкой на копию. Программа только читает, ничего не отправляет.

Важно: файлы `.env`, `google.json` и `session` никогда не загружайте на GitHub и не отправляйте в чаты. Данные кандидатов - персональные данные, за них отвечаете вы. Это не юридическая консультация.
