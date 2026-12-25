# PlannerV2 Backend

Backend systemu PlannerV2 — FastAPI + SQLModel + PostgreSQL / SQLite.

## Struktura Projektu

```
backend/
├── app/
│   ├── main.py                 # FastAPI app, CORS, lifespan, log_requests_middleware
│   ├── contracts/              # Ścisłe kontrakty DTO dla Pure Domain Engines (wfm.py)
│   ├── models/                 # Modularne modele SQLModel (base, tenant, users, scheduling, operations)
│   ├── schemas/                # Modularne schematy Pydantic v2
│   ├── database.py             # Konfiguracja bazy danych (SQLite / PostgreSQL)
│   ├── auth_utils.py           # JWT creation/verification, password hashing, tenant context
│   ├── tenant_context.py       # ContextVar z aktualnym tenant_id dla loggera
│   ├── routers/
│   │   ├── auth.py             # Login wyłącznie e-mailem, /refresh (20/min), /me, change-password (token_version)
│   │   ├── superadmin.py       # Global panel API: tenanci, managerowie, logi systemowe
│   │   ├── manager.py          # CRUD: role, zmiany, pracownicy, obecności, eksporty (?ticket=), deadline/przypomnienia
│   │   ├── employee.py         # Grafik, dostępność, obecność, giveaway, Google Calendar
│   │   ├── scheduler.py        # Generowanie, diff-based batch save, selektywne publish, assignment
│   │   ├── pos.py              # POS v2 (montowany tylko gdy ENABLE_POS_MODULE=true)
│   │   ├── kitchen.py          # POS v1 legacy (montowany tylko gdy ENABLE_POS_MODULE=true)
│   │   ├── health.py           # Health check (DB + Alembic migration status)
│   │   ├── notifications.py    # Powiadomienia in-app + rejestracja urządzeń FCM
│   │   └── bug_report.py       # Proxy do GitHub Issues API
│   ├── utils/
│   │   ├── pdf_fonts.py        # Rejestracja czcionek TrueType UTF-8 PL dla ReportLab
│   │   └── username_utils.py   # Automatyczne generowanie unikalnego username z e-maila
│   └── services/
│       ├── solver.py           # OR-Tools CP-SAT constraint solver
│       ├── log_service.py      # Agregacja, filtrowanie i inspekcja logów systemowych
│       ├── pos_service.py      # POS v2 logika biznesowa
│       ├── kds_service.py      # KDS: monotonic sync + pacing engine
│       ├── manager_service.py  # Logika biznesowa managera
│       ├── employee_service.py # Logika biznesowa pracownika (z walidacją tenanta)
│       ├── scheduler_service.py # Diff-based save_batch, selektywna publikacja i ShiftAuditLog
│       ├── schedule_pdf_service.py # Eksport grafiku tygodniowego PDF (UTF-8 PL)
│       ├── availability_reminder_service.py # Deadline i przypomnienia o dyspozycyjności
│       ├── preferences_service.py # Preferencje pracownika, szablony Pon-Nd (3 tryby), Google Calendar, powiadomienia per kategoria
│       ├── operations_service.py # Checklisty, HACCP PDF (UTF-8 PL), Payroll PDF/CSV (anti-formula injection)
│       ├── rabbitmq_service.py  # Klient AMQP (aio-pika, kolejki trwałe, RPC)
│       ├── wfm_prediction_service.py # Prognozy obłożenia i analityka WFM
│       └── push_service.py     # Firebase Cloud Messaging (Android, iOS, Web)
│   └── workers/
│       ├── solver_worker.py    # Bezstanowy mikroserwis CP-SAT (Pure-Compute JSON)
│       ├── wfm_analytics_worker.py # Worker analityczny i predykcyjny WFM
│       ├── recovery.py         # Automatyczne odzyskiwanie zawieszonych zadań (WorkerJob)
│       └── smoke_check.py      # Diagnostyka kontenerowa i E2E RabbitMQ RPC
├── alembic/                    # Migracje bazy danych (m.in. 20261221_hardening_deadline, 20261223_employee_prefs)
├── tests/                      # Zestaw testów automatycznych (373 passed, 13 skipped POS przy ENABLE_POS_MODULE=false)
├── seed_test_data.py           # Generator danych testowych
├── reset_db_alembic.py         # Reset bazy + migracje
├── requirements/               # Modularne zależności (base.txt: psycopg[binary], api.txt, odchudzony worker.txt bez stacku DB)
├── requirements.txt            # Agregator zależności dla środowiska dev/CI
├── alembic.ini
├── .dockerignore               # Wyklucza tests/, logs/, *.db, __pycache__/, .pytest_cache/ z kontekstu builda
├── Dockerfile                  # Multi-stage build głównego API (bez gcc w runtime, MALLOC_ARENA_MAX=2)
└── Dockerfile.solver           # Lekki, bezstanowy obraz dla solver-worker (MALLOC_ARENA_MAX=2)
```

## Uruchamianie

### Lokalnie

Wymagane: Python 3.11+

```bash
cd backend

# Zainstaluj zależności
pip install -r requirements.txt

# Uruchom migracje
alembic upgrade head

# Wygeneruj dane testowe (manager, pracownicy, menu, stoliki, grafiki)
python seed_test_data.py

# Uruchom serwer
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

> **Domyślne dane logowania po seedzie**:
> - Superadmin / Manager: `manager@default.pl` / `Manager123`
> - Pracownicy testowi: `anna@default.pl`, `piotr@default.pl`, `tomasz@default.pl` / `Employee123`
> Wszystkie hasła podlegają regułom złożoności: min. 8 znaków, 1 wielka litera, 1 cyfra.

### Docker

```bash
docker build -t plannerv2-backend .
docker run -p 8000:8000 \
  -e DATABASE_URL=postgresql://user:pass@host/db \
  -e SECRET_KEY=your_secret_key \
  plannerv2-backend
```

Migracje Alembic uruchamiane są automatycznie przy starcie kontenera.

## Baza Danych

### Inicjalizacja
Aplikacja tworzy tabele przy starcie (`init_db()` w lifespan), co zapewnia natychmiastowe działanie w środowiskach bez Alembic (np. w pipeline testowym Jenkins).

### Migracje (Alembic)

```bash
# Nowa migracja
alembic revision --autogenerate -m "opis zmiany"

# Uruchom migracje
alembic upgrade head

# Cofnij ostatnią
alembic downgrade -1
```

## Algorytm Grafiku (Solver)

OR-Tools CP-SAT solver z regułami:
- **Role-Based Shifts**: pracownik przypisywany wyłącznie do zmian zgodnych z posiadanymi rolami.
- **Split shift**: pracownik może dostać do 2 zmian dziennie.
- **Nakładanie zmian**: dozwolone do 30 minut (na przekazanie stanowiska).
- **Odpoczynek dobowy**: minimalna przerwa 11 godzin między kolejnymi dniami pracy.
- **Cele**: respektuje `target_hours_per_month` i `target_shifts_per_month`.
- **Dostępność**: uwzględnia deklarowane preferencje (PREFERRED > AVAILABLE > UNAVAILABLE) oraz spójny fallback stałego szablonu (`RecurringAvailability`) dla pustych tygodni przy włączonym trybie automatycznego składania.
- **Zgoda na dłuższe zmiany (`prefer_longer_shifts`)**: domyślnie twardy limit dzienny `<=` najdłuższa pojedyncza zmiana lokalu; włączenie zgody zdejmuje limit bez premiowania podwójnych zmian ponad podział obsady.
- **Rotacja i kolejność ról**: 3-fazowa rotacja Chi-kwadrat (50/50 z pamięcią MTD) oraz opcjonalny `prefer_role_order` / `preferred_role_ids` zastępujący rotację dla wybranego pracownika.
- **Draft mode**: `solve(save=False)` - generuje szkic bez zapisu do bazy.

## Główne Grupy API

### Auth (`/auth`)
| Metoda | Endpoint | Opis |
|--------|----------|------|
| `POST` | `/auth/token` | Logowanie wyłącznie e-mailem + hasłem (brak `X-Tenant-Slug`) |
| `POST` | `/auth/refresh` | Odświeżenie tokenu (`20/minute`, weryfikacja `token_version`) |
| `POST` | `/auth/register` | Rejestracja pierwszego managera z kodem PIN |
| `GET` | `/auth/me` | Dane zalogowanego użytkownika (tenant_id, role) |
| `PUT` | `/auth/change-password` | Zmiana hasła (inkrementuje `token_version`, zwraca nowe tokeny) |

### Superadmin (`/sysadmin`)
| Metoda | Endpoint | Opis |
|--------|----------|------|
| `GET/POST` | `/sysadmin/restaurants` | Lista i tworzenie lokali (Tenants) |
| `PUT` | `/sysadmin/restaurants/{id}` | Edycja danych lokalu |
| `PUT` | `/sysadmin/restaurants/{id}/status` | Aktywacja / dezaktywacja lokalu |
| `POST` | `/sysadmin/restaurants/{id}/managers` | Tworzenie managera dla lokalu |
| `GET` | `/sysadmin/users` | Wgląd w bazę wszystkich użytkowników w systemie |
| `PUT` | `/sysadmin/users/{id}/reset-password` | Awaryjny reset hasła (inkrementuje `token_version`) |

### Manager (`/manager`)
| Metoda | Endpoint | Opis |
|--------|----------|------|
| `CRUD` | `/manager/roles` | CRUD ról (stanowisk) |
| `CRUD` | `/manager/shifts` | CRUD definicji zmian powiązanych z rolami |
| `POST/GET` | `/manager/requirements` | Wymagania kadrowe |
| `GET/POST` | `/manager/users` | Lista i tworzenie pracowników (wymagany unikalny e-mail, automatyczny `username`) |
| `PUT` | `/manager/users/{id}` | Aktualizacja danych pracownika (w tym email) |
| `PUT` | `/manager/users/{id}/roles` | Przypisanie ról |
| `PUT` | `/manager/users/{id}/password` | Reset hasła pracownika (inkrementuje `token_version`) |
| `GET` | `/manager/dashboard-home` | Dashboard (dzienne podsumowanie) |
| `GET/PUT` | `/manager/config` | Konfiguracja restauracji (w tym deadline i przypomnienia dyspozycyjności) |
| `GET` | `/manager/attendance` | Ewidencja obecności (filtry: daty, status, `user_id`, sortowanie `sort_by`, `sort_dir`) |
| `PUT` | `/manager/attendance/{id}/confirm` | Zatwierdzenie obecności |
| `PUT` | `/manager/attendance/{id}/reject` | Odrzucenie obecności |
| `POST` | `/manager/export-ticket` | Krótkotrwały bilet eksportu (TTL 60s) dla `?ticket=` |
| `GET` | `/manager/attendance/export` | Spolonizowany eksport raportu PDF obecności (UTF-8 PL, filtry i sortowanie, `?ticket=`) |
| `GET` | `/manager/schedules/export/pdf` | Eksport grafiku tygodniowego PDF (UTF-8 PL, `?ticket=`) |
| `GET` | `/manager/availability/submission-status` | Status złożenia dyspozycyjności zespołu |
| `POST` | `/manager/availability/remind` | Ręczna wysyłka przypomnień o dyspozycyjności |

## Kluczowe Zmienne Środowiskowe Bezpieczeństwa i Wydajności
- `APP_ENV` - ustawienie `prod`/`production` wyłącza `/docs`, `/redoc` i `/openapi.json`.
- `ALLOWED_ORIGINS` - lista dozwolonych originów CORS.
- `ENABLE_POS_MODULE` - domyślnie `false` (wyłącza montowanie routerów `pos` i `kitchen`).
- `RABBITMQ_DEFAULT_USER`, `RABBITMQ_DEFAULT_PASS` - wymagane w `docker-compose.yml` (bez domyślnych haseł w repozytorium).
- `USE_ASYNC_ANALYTICS_WORKER` - domyślnie `false` w Compose/Jenkins (analityka WFM działa w backendzie z 30s cache TTL, co oszczędza RAM; unieważnianie w `scheduler.py`).
- `WFM_ANALYTICS_CACHE_TTL_SEC` - TTL cache'u predykcji WFM w sekundach (domyślnie `30`, `0` w testach).
- `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE` - limity puli połączeń PostgreSQL w `database.py` (domyślnie `5`, `10`, `10`, `300`; DEV `5`, `5`).
- Solver ładuje `ortools`/`pandas` leniwie w `solve_to_dto()` (nie zajmuje RAM w procesie API przy `USE_ASYNC_WORKER=true`), a `PushService` maskuje tokeny FCM w logach i usuwa martwe subskrypcje przy błędach permanentnych (`ThirdPartyAuthError`, `InvalidArgumentError`, `UnregisteredError`, `SenderIdMismatchError`).

### Employee (`/employee`)
| Metoda | Endpoint | Opis |
|--------|----------|------|
| `GET/PUT` | `/employee/availability` | Moja dostępność na zmiany zgodne z rolami (uwzględnia tryb auto-składania szablonu) |
| `GET/PUT` | `/employee/preferences` | Preferencje pracownika (Google Calendar, widoki, powiadomienia 7 kategorii, solver) |
| `GET/PUT` | `/employee/availability/template` | Odczyt i zapis stałego szablonu dyspozycyjności (Pon-Nd) |
| `POST` | `/employee/availability/template/apply` | Zastosowanie stałego szablonu do zakresu dat (pomija urlopy `APPROVED`/`PENDING`) |
| `GET` | `/employee/my-schedule` | Mój grafik |
| `GET` | `/employee/schedules/all` | Grafik całego zespołu |
| `POST` | `/employee/attendance` | Rejestracja obecności |
| `POST` | `/employee/giveaway/{schedule_id}` | Oddanie zmiany na giełdę |
| `GET` | `/employee/giveaways` | Lista dostępnych zmian na giełdzie |
| `POST` | `/employee/giveaways/{id}/claim` | Przejęcie zmiany |
| `POST` | `/employee/google-calendar/auth` | Integracja Google Calendar (autoryzacja offline) |

### Notifications (`/api/notifications`)
| Metoda | Endpoint | Opis |
|--------|----------|------|
| `GET` | `/api/notifications` | Lista moich powiadomień |
| `PATCH` | `/api/notifications/{id}/read` | Oznaczenie jako przeczytane |
| `POST` | `/api/notifications/devices` | Rejestracja tokenu urządzenia (Android, iOS, Web FCM) |
| `POST` | `/api/notifications/devices/unregister` | Bezpieczne wyrejestrowanie urządzenia (token w body JSON, bez tokenu w URL) |
| `DELETE` | `/api/notifications/devices/{token}` | Starszy wariant wyrejestrowania urządzenia (kompatybilność wsteczna) |

## Testowanie

```bash
cd backend
python -m pytest tests/ -v

# Z raportem JUnit dla Jenkins
python -m pytest tests/ -v --junitxml=test-results/backend.xml
```

Testy uruchamiane są w pamięci (SQLite in-memory) z użyciem izolowanych fixture'ów sesji.
