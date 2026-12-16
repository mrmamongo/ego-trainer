# Локальный пилот Cogito и Bifrost

Профиль `mock` запускает Bifrost OSS 2.8.0 с тестовым OpenAI-совместимым провайдером `vibe-mock` и моделями `gpt-4o-mini` и `gpt-4.1-mini`. Mock возвращает фиксированный ответ и 15 токенов на запрос. Bifrost и mock работают во внутренней сети Docker, стартовый каталог моделей читается из локальных фикстур. Единственный опубликованный порт принадлежит прокси и привязан к `127.0.0.1`. Содержимое LLM-запросов не сохраняется в логах Bifrost. [Изолированное окружение Bifrost](https://docs.getbifrost.ai/deployment-guides/how-to/airgapped)

## Запуск

Из этого каталога создайте локальный `.env` с тестовыми значениями и запустите профиль. `.env` исключён из Git. В PowerShell:

```powershell
if (-not (Test-Path .env)) {
    @(
        'BIFROST_ADMIN_USERNAME=pilot-admin'
        ('BIFROST_ADMIN_PASSWORD=' + [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N'))
        ('VIBE_MOCK_UPSTREAM_KEY=' + [guid]::NewGuid().ToString('N'))
    ) | Set-Content -LiteralPath .env -Encoding utf8
}
docker compose --project-name cogito-bifrost-pilot --profile mock up -d --wait
python smoke.py
```

При занятом порте добавьте `BIFROST_PILOT_PORT=<свободный порт>` в `.env`. По умолчанию Cogito обращается к Bifrost по служебному адресу `http://127.0.0.1:18080`. Команда `docker compose --project-name cogito-bifrost-pilot --profile mock down` останавливает профиль и сохраняет локальную базу Bifrost в томе Compose.

## Подключение Cogito

Для локального процесса задайте `EGO_PUBLIC_URL=http://127.0.0.1:18081` и `EGO_VIBE` одним JSON-объектом. Подставьте имя экземпляра, значения `BIFROST_ADMIN_USERNAME` и `BIFROST_ADMIN_PASSWORD` из локального `.env` и UUID тестового ученика Cogito. Получите точный `id` ключа `vibe-mock-key` из `GET /api/providers/vibe-mock/keys`. Management использует заголовок `Authorization: Bearer <base64(username:password)>`. Виртуальный ключ ученика передаётся как `Authorization: Bearer <virtual key>` для inference.

```json
{
  "instance": "local-mock",
  "admin_url": "http://127.0.0.1:18080",
  "admin_username": "<BIFROST_ADMIN_USERNAME>",
  "admin_password": "<BIFROST_ADMIN_PASSWORD>",
  "providers": {
    "vibe-mock": {
      "allowed_models": ["gpt-4o-mini", "gpt-4.1-mini"],
      "key_ids": ["<id ключа vibe-mock-key>"]
    }
  },
  "student_limits": {"<Cogito user UUID>": 100000},
  "window_hours": 720
}
```

Запрашиваемые идентификаторы моделей — `vibe-mock/gpt-4o-mini` и `vibe-mock/gpt-4.1-mini`. Храните management-реквизиты только в серверном окружении. Для этого профиля используют тестовых пользователей и синтетические данные.

Cogito выдаёт адрес моделей из `EGO_PUBLIC_URL` с путём `/vibe/v1`. По этому адресу доступны `GET /models` и потоковый `POST /chat/completions`. Расширению достаточно указать адрес Cogito. Если в `EGO_VIBE` явно указан `base_url`, Cogito продолжает выдавать этот адрес для схемы с отдельным шлюзом.

Публичный `GET /.well-known/ego` возвращает конфигурацию версии 1. В ней есть базовый адрес API, страницы ученика, панели и IDE, адрес способов входа, ссылки на обновление расширения и адрес Vibe при доступе с того же домена. Расширение проверяет домен каждой ссылки и использует вход Cogito для получения разрешённых моделей, квоты и ключа. `404` на запрос конфигурации включает обычные маршруты для старого сервера.

После запуска Cogito ученик открывает `/student?view=vibe`, входит под существующей учётной записью и получает ключ. В `student_limits` можно задать первоначальные лимиты по внутреннему `user_id` из `/auth/me`. Настроенные модели и `window_hours` задают окно и доступ при первой выдаче.

В админке открой «Пользователи», карточку ученика и блок «Агент Pi». Администратор может включить доступ, выбрать модели из конфигурации шлюза и назначить общий лимит на окно. Изменение квоты сохраняет ключ и накопленный расход. Отключение доступа деактивирует ключ в Bifrost, включая его использование во внешних клиентах.

В той же карточке можно задать инструкции Pi, подтверждение чтения, возможность предлагать правки, доступ к skills и документации через MCP. Эти параметры применяет расширение Cogito. Правки рабочих файлов по-прежнему требуют подтверждения ученика.

`rate_limit.token_max_limit` — порог по использованным входным и выходным токенам в окне. Bifrost учитывает usage после ответа. Запрос, начатый до исчерпания остатка, может перевести счётчик за порог. Последующие запросы блокируются после обновления счётчика. Окно конечное, при его сбросе квота возобновляется. В smoke окно `1h`, в примере Cogito `720h`. [Virtual keys и rate limits](https://docs.getbifrost.ai/deployment-guides/config-json/governance)

## Реестр моделей

В админке открой «Реестр моделей», выбери подключение и введи ключ сервисного аккаунта из рабочей области с подпиской OpenCode Go. Ключу нужен доступ к чтению моделей и к инференсу. Cogito проверяет ключ через каталог Go и шифрует его с помощью `EGO_SETTINGS_ENCRYPTION_KEY` перед записью в SQLite. При замене ключа Cogito обновляет подключение опубликованных моделей в Bifrost. Выполни тестовый запрос отдельно. [Ключи и API OpenCode Go](https://opencode.ai/docs/console/harnesses/)

Для публикации моделей используй Bifrost 2.8 с включённым хранилищем конфигурации и шифрованием через `BIFROST_ENCRYPTION_KEY`. После включения шифрования укажи `"encrypted_provider_keys": true` в `EGO_VIBE`. Cogito добавит провайдера `cogito-opencode-go` и выделенный ключ для выбранных моделей. Затем их можно назначать ученикам в настройках агента. [Шифрование Bifrost](https://github.com/maximhq/bifrost/blob/dev/docs/deployment-guides/config-json/client.mdx#encryption-key)

## Расширение VS Code

Локальная сборка добавляет команду **Cogito: Вайбкодинг**. Укажи `http://127.0.0.1:18081` через **Cogito: Указать адрес сервера**, войди в Cogito и открой доверенную рабочую папку. Панель использует аккаунт и квоту Cogito. Pi получает персональный ключ в Extension Host при первом запросе. Ученик выбирает одну из разрешённых моделей и видит ответы по мере генерации.

Pi может перечислять и читать текстовые файлы выбранной рабочей папки. При создании или изменении файла VS Code показывает diff и ждёт подтверждения. Сессия, переписка и ключ хранятся в памяти Extension Host.
