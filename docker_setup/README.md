# Docker Setup для Book Club Bot

Этот набор файлов позволяет запустить бота и базу данных PostgreSQL в Docker контейнерах.

## Структура

- `Dockerfile` - образ для бота
- `docker-compose.yml` - оркестрация контейнеров
- `entrypoint.sh` - скрипт инициализации и запуска
- `.env.example` - пример файла с переменными окружения

## Быстрый старт

### 1. Создайте файл `.env`

Скопируйте `.env.example` в `.env` и заполните значения:

```bash
cp .env.example .env
```

Отредактируйте `.env`:
```env
BOT_TOKEN=ваш_токен_бота
GROUP_CHAT_ID=ваш_id_группы
```

### 2. Запустите контейнеры

```bash
cd docker_setup
docker-compose up -d
```

### 3. Просмотр логов

```bash
docker-compose logs -f bot
```

### 4. Остановка

```bash
docker-compose down
```

### 5. Остановка с удалением данных БД

```bash
docker-compose down -v
```

## Что происходит при запуске

1. **PostgreSQL** запускается и ждет готовности
2. **Бот** ждет готовности PostgreSQL
3. Автоматически создается база данных `book_club` (если её нет)
4. Бот инициализирует таблицы в БД
5. Бот запускается

## Полезные команды

### Перезапуск бота
```bash
docker-compose restart bot
```

### Просмотр логов PostgreSQL
```bash
docker-compose logs -f postgres
```

### Подключение к БД
```bash
docker-compose exec postgres psql -U postgres -d book_club
```

### Обновление бота после изменений кода
```bash
docker-compose build bot
docker-compose up -d bot
```

## Переменные окружения

Все переменные можно переопределить через `.env` файл или напрямую в `docker-compose.yml`.

## Проблемы и решения

### Бот не запускается
- Проверьте логи: `docker-compose logs bot`
- Убедитесь, что `BOT_TOKEN` и `GROUP_CHAT_ID` установлены в `.env`

### База данных не создается
- Проверьте логи PostgreSQL: `docker-compose logs postgres`
- Убедитесь, что PostgreSQL контейнер запущен: `docker-compose ps`

### Порт 5432 уже занят
- Измените порт в `docker-compose.yml`:
  ```yaml
  ports:
    - "5433:5432"  # Используйте другой порт
  ```
