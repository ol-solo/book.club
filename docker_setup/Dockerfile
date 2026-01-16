FROM python:3.11-slim

WORKDIR /app

# Установка системных зависимостей
RUN apt-get update && apt-get install -y \
    gcc \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Копирование requirements и установка зависимостей
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копирование кода приложения
COPY bot2.py .
COPY database.py .
COPY yandex_books_parser.py .
COPY flibusta_parser.py .
COPY litres_parser.py .
COPY google_books_parser.py .

# Создание скрипта запуска
COPY docker_setup/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Переменные окружения по умолчанию (можно переопределить через docker-compose)
ENV DB_HOST=postgres
ENV DB_PORT=5432
ENV DB_NAME=book_club
ENV DB_USER=postgres
ENV DB_PASSWORD=postgres

ENTRYPOINT ["/entrypoint.sh"]
