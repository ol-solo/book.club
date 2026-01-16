#!/bin/bash
set -e

echo "⏳ Ожидание запуска PostgreSQL..."

# Ожидание готовности PostgreSQL
until PGPASSWORD=$DB_PASSWORD psql -h "$DB_HOST" -U "$DB_USER" -d "postgres" -c '\q' 2>/dev/null; do
  >&2 echo "PostgreSQL недоступен - ожидание..."
  sleep 2
done

echo "✅ PostgreSQL готов!"

# Создание базы данных, если её нет
echo "📦 Проверка базы данных..."
PGPASSWORD=$DB_PASSWORD psql -h "$DB_HOST" -U "$DB_USER" -d "postgres" -tc "SELECT 1 FROM pg_database WHERE datname = '$DB_NAME'" | grep -q 1 || \
PGPASSWORD=$DB_PASSWORD psql -h "$DB_HOST" -U "$DB_USER" -d "postgres" -c "CREATE DATABASE $DB_NAME"

echo "✅ База данных готова!"

# Запуск бота
echo "🚀 Запуск бота..."
exec python bot2.py
