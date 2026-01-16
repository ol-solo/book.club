# Book Club Bot

Telegram бот для управления книжным клубом с функциями голосования, ревью книг и управления библиотекой.

## Функциональность

- 📖 Предложение книг для чтения
- 📚 Список книг для чтения
- 📘 Отметка прочитанных книг
- 🗳️ Голосования:
  - 🎭 Голосование по жанрам месяца
  - 🔖 Голосование по книге месяца
  - 💬 Голосование по обсуждению прочитанных книг
- ✍️ Ревью книг администраторами
- ⚙️ Управление администраторами и настройками

## Технологии

- Python 3.11+
- aiogram 3.0 (Telegram Bot API)
- PostgreSQL (asyncpg)
- Docker & Docker Compose

## Установка

1. Клонируйте репозиторий:
```bash
git clone https://github.com/ol-solo/book.club.git
cd book.club
```

2. Создайте файл `.env` в корне проекта:
```env
BOT_TOKEN=your_telegram_bot_token
GROUP_CHAT_ID=your_group_chat_id
DB_HOST=postgres
DB_PORT=5432
DB_NAME=book_club
DB_USER=postgres
DB_PASSWORD=your_password
```

3. Запустите через Docker Compose:
```bash
cd docker_setup
docker-compose up -d
```

## Структура проекта

- `bot2.py` - основной файл бота с обработчиками
- `database.py` - работа с базой данных PostgreSQL
- `*_parser.py` - парсеры для различных книжных сайтов
- `docker_setup/` - конфигурация Docker
- `requirements.txt` - зависимости Python

## Документация

- `VOTING_LOGIC.md` - логика работы голосований
- `ADMIN_BOOK_REVIEW_PROCESS.md` - процесс ревью книг администраторами

## Лицензия

MIT
