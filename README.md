<div align="center">

# 🛡️ lidGen

### Middleware лидген → Битрикс24, который не даёт терять заявки

**Буфер лидов при падении CRM · Анти-дубль на входе · Анти-слив базы**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/runtime%20deps-0-brightgreen)
![Tests](https://img.shields.io/badge/tests-11%20passing-brightgreen)
![Status](https://img.shields.io/badge/status-MVP-orange)
![Stack](https://img.shields.io/badge/stack-stdlib%20%2B%20SQLite-blue)

</div>

---

## Проблема

CRM упала или отдала 503 — заявка с формы/Tilda/коллтрекинга **не доехала и пропала**.
Человек зашёл с двух источников — менеджер звонит дважды, сделка сорвана.
Лидген выкачивает вашу базу к конкуренту — а вы не логируете его действия.

> У Tilda всего 2 ретрая по 5 секунд. У самописных форм буфера нет вообще.
> А Битрикс24 регулярно отдаёт 503 под нагрузкой. **10–30% лидов теряется невидимо.**

## Решение

lidGen — прослойка между источниками лидов и Битрикс24. Три артефакта:

| 🛡️ | Артефакт | Что делает |
|---|---|---|
| **1** | **Буфер лидов** | CRM лежит → заявки копятся в очереди и досылаются с retry, когда оживёт. Ни один лид не теряется. |
| **2** | **Анти-дубль на входе** | Проверяет телефон/email по базе **до** создания лида (`crm.duplicate.findbycomm`). Дубль не засоряет воронку. |
| **3** | **Анти-слив** | Единая точка входа → полный лог действий лидгенов + исходящие события Б24. Видно, кто сливает базу. |

---

## Как это работает

```
ЛИДГЕНЫ                                lidGen                      БИТРИКС24
─────────                          ─────────────                  ─────────
Tilda · Jivo · VK · Директ ──┐
Calltouch · Авито · формы    │  POST/GET
                             ▼
                    /ingress/{source}/{key}
                             │  200 OK < 1 сек
                             ▼
                      ┌─────────────┐
                      │   Очередь   │  SQLite (WAL)
                      │  + retry    │  идемпотентность по external_id
                      └──────┬──────┘
                             ▼
                      Адаптер → Lead{}
                             ▼
                      Анти-дубль ──────────► crm.duplicate.findbycomm
                      (до создания)          PHONE + EMAIL
                             ▼
                      Доставка в Б24 ───────► crm.lead.add
                      throttle 2 req/s ◄──── 503 / 429
                      backoff + мёртвая очередь
                             ▼
                      Лог действий + отчёт по лидгенам

Б24 ──(исходящий вебхук ONCRMLEAD*/ONCRMDEAL*)──► /events/{key}
                                                  → проверка application_token
                                                  → лог + алерт всплеска (анти-слив)
```

---

## Почему не «ещё один коннектор»

| Решение | Буфер при падении CRM | Анти-дубль на входе | Аудит лидгенов |
|---|---|---|---|
| Albato / ApiX-Drive | ❌ | ❌ | ❌ |
| Битрикс24 (нативно) | ❌ | после создания | ❌ |
| **lidGen** | ✅ очередь + retry | ✅ до создания | ✅ полный лог |

---

## Источники (поддерживаются)

`Tilda` · `Jivo` · `VK Lead Ads` · `Яндекс.Директ` · `Calltouch` · `Самописные формы`

*Фаза 2: Авито (OAuth), CoMagic (JSON-RPC), Mango (GET-параметры).*

---

## Быстрый старт

```bash
cp .env.example .env

# 1. Тестовый клиент (его Б24-вебхук)
python3 -m lidgen add-client TESTKEY "Тест" "https://portal.bitrix24.ru" "https://portal.bitrix24.ru/rest/1/TOKEN/"

# 2. Источник
python3 -m lidgen add-source TESTKEY tilda tok123

# 3. Запуск
python3 -m lidgen server   # приёмник → 127.0.0.1:8084
python3 -m lidgen worker   # воркер очереди (другой терминал)

# 4. Тест: прислать лид
curl -X POST "http://127.0.0.1:8084/ingress/tilda/TESTKEY?token=tok123" \
  -d 'tranid=1&phone=+79123456789&name=Иван&email=i@x.ru'

# 5. Отчёт по лидгенам
python3 -m lidgen report TESTKEY
```

## Тесты

```bash
python3 -m unittest discover -s tests -v
# 11 passing
```

---

## Структура

```
src/lidgen/
├── config.py      # .env (порт 8084, retry, throttle Б24)
├── db.py          # SQLite (WAL): clients / sources / queue / leads_log / events_log
├── adapters.py    # нормализаторы источников → Lead{}
├── b24.py         # клиент Б24: lead.add, findbycomm, throttle, retry
├── worker.py      # воркер: нормализация → анти-дубль → доставка с retry
├── server.py      # /ingress (POST+GET <1сек), /events (анти-слив), /healthz
└── __main__.py    # server / worker / add-client / add-source / report

landing/           # лендинг «Аудит потерь лидов»
deployment/        # systemd web+worker, nginx lidgen.conf
docs/              # architecture, PLAN-RAZRABOTKI, outreach, target-companies
RUNBOOK.md         # запуск и подключение клиента пошагово
```

---

## Документы

| Файл | О чём |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Архитектура: единый вход + очередь + доставщик, анти-дубль на входе, буфер, анти-слив в 2 слоя, VPS |
| [`docs/PLAN-RAZRABOTKI.md`](docs/PLAN-RAZRABOTKI.md) | План разработки MVP на 3 недели |
| [`docs/outreach.md`](docs/outreach.md) | Скрипты аутрича (4 сценария + возражения + метрики) |
| [`docs/target-companies.md`](docs/target-companies.md) | 25 целевых компаний/сегментов по ICP + приоритеты + поиск собственника |
| [`исследования/12-lidgen-plan-50k.md`](исследования/12-lidgen-plan-50k.md) | Бизнес-план выхода на 50К/мес |
| [`RUNBOOK.md`](RUNBOOK.md) | Запуск, деплой на VPS, подключение клиента |

---

## Деплой

VPS 2 vCPU / 4 GB, порт **8084**, домен `lidgen.ВАШДОМЕН.ru`, systemd
(`lidgen-web` + `lidgen-worker`), nginx, certbot. Полная инструкция —
[`RUNBOOK.md`](RUNBOOK.md) и [`deployment/`](deployment/).

---

<div align="center">

**B2B-услуга интегратора · Цель 50 000 ₽/мес · Приватный проект**

Каждый лид стоит денег. Ни один не должен потеряться.

</div>
