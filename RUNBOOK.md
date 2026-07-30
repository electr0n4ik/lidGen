# Запуск lidGen

MVP middleware лидген → Битрикс24: приёмник /ingress, воркер очереди с retry,
анти-дубль на входе, анти-слив, мультитенант. 11 тестов зелёные.

## Быстрый старт (локально)

```bash
cp .env.example .env   # заполнить
# 1. Добавить тестового клиента (его Б24-вебхук)
python3 -m lidgen add-client TESTKEY "Тест" "https://portal.bitrix24.ru" "https://portal.bitrix24.ru/rest/1/TOKEN/"
# 2. Добавить источник (Tilda) с токеном
python3 -m lidgen add-source TESTKEY tilda tok123
# 3. Запустить приёмник и воркер
python3 -m lidgen server   # 127.0.0.1:8084
python3 -m lidgen worker   # в другом терминале
# 4. Тест: прислать лид из Tilda
curl -X POST http://127.0.0.1:8084/ingress/tilda/TESTKEY?token=tok123 \
  -d 'tranid=1&phone=+79123456789&name=Иван&email=i@x.ru'
# 5. Отчёт
python3 -m lidgen report TESTKEY
```

## Структура

```
src/lidgen/
  config.py     — .env
  db.py         — SQLite (WAL): clients/sources/queue/leads_log/events_log
  adapters.py   — нормализаторы источников → Lead{}
  b24.py        — клиент Б24: lead.add, findbycomm, throttle, retry
  worker.py     — воркер очереди: нормализация → анти-дубль → доставка с retry
  server.py     — приёмник /ingress (POST+GET), /events (анти-слив), /healthz
  __main__.py   — server/worker/add-client/add-source/report
landing/        — лендинг «Аудит потерь лидов»
deployment/     — systemd юниты + nginx
docs/           — architecture, PLAN-RAZRABOTKI, outreach
```

## Подключение клиента (для интегратора)

1. **Клиент выдаёт входящий вебхук Б24:** Приложения → Разработчикам → Другое →
   Входящий вебхук → пользователь с правами только CRM → скопировать URL.
2. **Добавить клиента:** `add-client KEY ИМЯ BASE_URL WEBHOOK_URL`
3. **Подключить источники:** `add-source KEY tilda/jivo/vk/direct TOKEN`
4. **URL для источника:** `https://lidgen.ДОМЕН/ingress/{тип}/{KEY}?token={TOKEN}`
   — вставить в webhook источника (Tilda → Настройки форм → Webhook).
5. **Исходящие события Б24 (анти-слив):** Другое → Исходящий вебхук →
   URL `https://lidgen.ДОМЕН/events/{KEY}`, события onCrmLead*/onCrmDeal*,
   токен → в add-client как B24_OUT_TOKEN.

## Деплой на VPS #2 (порт 8084, схема 08)

1. `useradd -r -s /usr/sbin/nologin lidgen`
2. `mkdir -p /opt/lidgen /var/lib/lidgen /etc/lidgen`
3. Код → /opt/lidgen, секреты → /etc/lidgen/.env
4. Юниты → /etc/systemd/system/ → `systemctl enable --now lidgen-web lidgen-worker`
5. nginx `deployment/nginx-lidgen.conf` → домен lidgen.ВАШДОМЕН.ru → certbot
6. `curl https://lidgen.ДОМЕН/healthz` → {"ok":true}

## Что ещё не сделано (фаза 2)

- Адаптеры Авито (OAuth), CoMagic (JSON-RPC), Mango (GET-параметры)
- Кабинет клиента (UI отчётов)
- Self-service onboarding → SaaS
- Алерты анти-слива в Telegram (всплеск UPDATE/DELETE)
