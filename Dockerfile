# Используем официальный образ Python
FROM python:3.11-slim

# Рабочая директория
WORKDIR /app

# Скопировать код
COPY . .

# Установить зависимости
RUN pip install --no-cache-dir -r requirements.txt

# Задать переменную окружения для токена (Google Cloud её подставит)
ENV BOT_TOKEN=""

# Команда запуска
CMD ["python", "bot.py"]
