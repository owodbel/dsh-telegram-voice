# Задание для агента: установить навык dsh-telegram-voice

Установи себе локальный навык расшифровки голосовых Telegram из публичного
репозитория:

**https://github.com/owodbel/dsh-telegram-voice**

Что сделать:

1. Скачай репозиторий в пользовательский каталог навыков DSH так, чтобы
   `SKILL.md` был в корне папки навыка:
   - Windows: `%USERPROFILE%\.dsh\skills\dsh-telegram-voice`
   - если задан `DSH_HOME`: `%DSH_HOME%\skills\dsh-telegram-voice`
   - macOS/Linux (если Python/ffmpeg и совместимый движок есть): `~/.dsh/skills/dsh-telegram-voice`

   Если установлен Git:

   ```powershell
   git clone https://github.com/owodbel/dsh-telegram-voice.git "$env:USERPROFILE\.dsh\skills\dsh-telegram-voice"
   ```

   Без Git скачай ZIP репозитория и распакуй папку `dsh-telegram-voice` в
   `%USERPROFILE%\.dsh\skills\`.

2. Прочитай `SKILL.md`. Проверь, что в системе есть `python` (3.10+) и
   `ffmpeg`. Навык использует только стандартную библиотеку Python, поэтому
   `pip install` не нужен.
3. Первый запуск скачает около 60 МБ (Vosk 0.3.45 и модель
   `vosk-model-small-ru-0.22`) в кэш `%LOCALAPPDATA%\dsh-telegram-voice`.
   Если каталог недоступен для записи, передавай `--cache-dir` внутри рабочей
   папки. Последующие запуски работают офлайн.
4. Проверь установку:

   ```powershell
   python "$env:USERPROFILE\.dsh\skills\dsh-telegram-voice\scripts\transcribe_voice.py" --help
   ```

   После установки навык `dsh-telegram-voice` должен появиться в каталоге
   навыков DSH. Для проверки на реальном голосовом используй тестовый файл
   пользователя, не отправляя аудио в облако.

Ограничения версии 0.1.0: поддержан Windows x64; модель небольшая, поэтому
имена, числа и термины могут распознаваться с ошибками — важные детали
перепроверяй. Это не Telegram-бот и не плагин DSH: навык работает с уже
сохранённым файлом голосового сообщения.

Скрипт не читает токены Telegram, не требует API-ключей и не отправляет звук
во внешние сервисы. Сеть нужна только для первичной загрузки движка и модели.
