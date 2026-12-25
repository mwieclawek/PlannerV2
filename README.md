# PlannerV2 — Inteligentny System Planowania Grafików

<div align="center">

**Kompleksowa aplikacja do automatycznego generowania grafików pracy, zarządzania zespołem i obsługi zamówień kuchennych z obsługą wielu restauracji (Multi-Tenancy).**

[![Backend](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi)](backend/)
[![Frontend](https://img.shields.io/badge/Frontend-Flutter-02569B?logo=flutter)](frontend/)
[![Solver](https://img.shields.io/badge/Solver-OR--Tools-4285F4?logo=google)](https://developers.google.com/optimization)
[![CI/CD](https://img.shields.io/badge/CI%2FCD-Jenkins-D24939?logo=jenkins)](Jenkinsfile)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

</div>

---

## Architektura Wielodostępna (Multi-Tenancy)

System wspiera wiele restauracji na pojedynczej instancji (model Tenant):
- Każda restauracja (Tenant) posiada własną nazwę oraz unikalny identyfikator (`slug`, zarządzany przez Superadmina).
- **Logowanie wyłącznie e-mailem**: Logowanie odbywa się wyłącznie za pomocą globalnie unikalnego adresu `email` oraz hasła (pole kodu restauracji / `X-Tenant-Slug` zostało usunięte). Pole `username` jest generowane automatycznie (`backend/app/utils/username_utils.py`) na potrzeby audytu i logów.
- **Izolacja danych i bezpieczeństwo sesji**: Modele bazy danych oraz payload tokenów JWT są odseparowane z użyciem `tenant_id` i chronione licznikiem `token_version` (`tv` w JWT) unieważniającym stare sesje po zmianie lub resecie hasła.

---

## Funkcjonalności

### Panel Superadmina (Globalny)

| Moduł | Opis |
|-------|------|
| **Globalny Dashboard** | Dostęp pod `/#/superadmin` dla globalnych administratorów systemu. |
| **Zarządzanie Restauracjami** | Tworzenie, edycja i podgląd wszystkich lokali (Tenants) w systemie. |
| **Konta Globalne** | Wgląd w bazę wszystkich użytkowników, tworzenie pierwszych kont managerów dla nowych restauracji, możliwość resetu hasła managera. |
| **Logi Systemowe** | Podgląd i filtrowanie logów aplikacji w czasie rzeczywistym per restauracja (tenant) oraz poziom logowania (INFO, WARNING, ERROR, CRITICAL, DEBUG), wyszukiwarka tekstowa, rozwijanie tracebacków błędów i czyszczenie logów. |

### Panel Managera

| Moduł | Opis |
|-------|------|
| **Dashboard** | Podgląd dziennego grafiku, kalendarz, statystyki zespołu. |
| **Auto-Grafik** | Inteligentny generator OR-Tools CP-SAT w bezstanowym mikroserwisie `solver-worker` (AMQP RPC), tryb szkicu (Draft -> Save -> Publish), raport wyjaśniający decyzje solvera (`SolverExplanation`), predykcja popytu WFM (`WfmPrediction`), symulator kosztów pracy (*Live Labor Cost*) oraz ostrzeżenia kadrowe i kodeksowe (11h odpoczynku). |
| **Edycja i Historia Grafiku** | Ręczne przypisanie/usunięcie pracowników, różnicowy batch save (zachowujący `is_published` niezmienionych zmian), selektywna publikacja z powiadomieniami wyłącznie dla zmienionych zmian i logowaniem aktora, **eksport grafiku tygodniowego do PDF** („do druku / na lodówkę”) oraz pełna **Historia zmian slotu** i **tygodnia** (`ShiftAuditLog`). |
| **Zarządzanie zespołem** | Tworzenie kont z wymaganym, globalnie unikalnym e-mailem (automatyczny `username`), edycja adresów e-mail, przypisywanie ról, aktywacja/dezaktywacja, reset hasła (unieważniający stare sesje), cele godzinowe/zmianowe. |
| **Konfiguracja** | Role (stanowiska), definicje zmian z przypisaniem do konkretnych ról (Role-Based Shifts), wymagania kadrowe (globalne i per-datę), dane lokalu, godziny otwarcia, **deadline i automatyczne przypomnienia o dyspozycyjności**, włączniki modułów (zamknięcie dnia, wymóg checklisty, ukrywanie kafelka tip poolingu). |
| **Obecności** | Ewidencja czasu pracy, filtrowanie po pracowniku/statusie/datach i sortowanie, zatwierdzanie/odrzucanie, ręczne dodawanie, spolonizowany eksport PDF (UTF-8 PL). |
| **Dostępność i Przypomnienia** | Podgląd dyspozycyjności zespołu, **status złożenia dyspozycyjności** (`GET /manager/availability/submission-status`) oraz ręczna/automatyczna wysyłka przypomnień (`POST /manager/availability/remind`). |
| **Operacje WFM** | Moduły operacyjne: checklisty otwarcia/zamknięcia, rejestr pomiarów HACCP (eksport PDF UTF-8 PL) i alerty korygujące, ewidencja płacowa (payroll PDF/CSV z ochroną przed CSV Formula Injection), ogłoszenia pracownicze. |
| **Giełda Zmian** | Zarządzanie prośbami o oddanie zmiany, sugerowane zastępstwa, przydzielanie/anulowanie. |
| **Urlopy** | Przeglądanie wniosków urlopowych, zatwierdzanie/odrzucanie, widok kalendarza urlopów. |
| **Podsumowania** | Miesięczne godziny i zmiany per pracownik, status dostępności. |
| **POS (opcjonalnie)** | Zarządzanie stołami restauracji i menu — **domyślnie wyłączone** za flagą `ENABLE_POS_MODULE=false`. |
| **Zgłaszanie błędów** | Integracja z GitHub Issues. |

### Panel Pracownika

| Moduł | Opis |
|-------|------|
| **Mój Grafik** | Kalendarz z opublikowanymi zmianami, lista współpracowników na zmianę, przełącznik widoku całego zespołu (respektujący domyślne ustawienia pracownika). |
| **Dostępność** | Dostępny / Niedostępny - tygodniowy grid z **wielotygodniowym buforem draftów** (podwójny przycisk `Zapisz zmiany` / `Zapisz wszystkie zmiany`), stałym szablonem Pon-Nd, ostrzeżeniem przy wyjściu z zakładki oraz **paskiem terminu składania dyspozycyjności**. |
| **Ustawienia i preferencje** | Personalizacja `EmployeeSettingsScreen`: format wydarzeń Google Calendar (polskie presety `{rola} - {restauracja}`, opis z `Na zmianie:`, przypomnienia), 3-trybowy stały szablon dyspozycyjności (tylko szablon / auto-wypełnianie bez zapisu / automatyczne składanie), granularne powiadomienia (7 kategorii), domyślne widoki oraz zgoda na dłuższe zmiany i opcjonalna kolejność ról. |
| **Obecność** | Rejestracja check-in / check-out z domyślnymi godzinami z grafiku oraz opcjonalną weryfikacją checklisty lokalu. |
| **Wymiana i oddawanie zmian** | Zgłoszenie oddania na giełdę, bezpośrednia wymiana zmian z uprawnionym współpracownikiem (A <-> B) z priorytetowym powiadomieniem na ekranie głównym. |
| **Urlopy** | Składanie wniosków urlopowych, śledzenie statusu. |
| **Powiadomienia** | In-app + Push (FCM Android/iOS/Web) o publikacji grafiku, zmianach na giełdzie, urlopach - z możliwością wyciszenia per kategoria. |
| **Google Calendar** | Bezpieczna integracja z Google Calendar (OAuth 2.0 z trwałym tokenem odświeżającym offline) oraz konfigurowalnym tytułem, opisem i przypomnieniem. |

### Moduł POS v2 / Kitchen Display System (KDS)

| Moduł | Opis |
|-------|------|
| **Strefy i Stoły** | Zarządzanie strefami sali (Sala Główna, Ogródek) i stolikami z pojemnością miejsc. |
| **Menu v2** | Kategorie dynamiczne, pozycje z `prep_time_sec` (KDS Pacing), grupy modyfikatorów. |
| **Zamówienia (POS)** | Tworzenie zamówień per-stolik, snapshot cen/nazw, kursy (course-based), notatki, rabaty. |
| **KDS Offline-First** | Monotoniczny sync batch (tablet -> serwer), stany: NEW -> ACKNOWLEDGED -> PREPARING -> READY -> DELIVERED, anti-ghosting. |
| **Pacing Engine** | Automatyczne obliczanie opóźnień startu przygotowania per-kurs (anchor-based staggering). |
| **Płatności** | Multi-method split payments (gotówka, karta, voucher, mobile), napiwki. |
| **Void / Cancel** | Anulowanie pozycji z potwierdzeniem na tablecie KDS. |

---

## Tech Stack

| Warstwa | Technologia |
|---------|-------------|
| Frontend | Flutter Web / Android / iOS, PWA (Progressive Web App) |
| Android Compatibility | 16 KB page size support (CameraX 1.4.1 + unbundled Google Play Services ML Kit) |
| Backend | FastAPI + SQLModel + Pydantic v2 |
| Solver | Google OR-Tools (CP-SAT) - wyizolowany bezstanowy mikroserwis `solver-worker` (`Dockerfile.solver`, odchudzony `worker.txt` bez SQLModel/Alembic/sterowników DB; leniwy import w API) |
| Message Broker | RabbitMQ 3 (`rabbitmq:3-alpine` domyślnie; opcjonalnie `rabbitmq:3-management-alpine` przez `ENABLE_RABBIT_MANAGEMENT`) + `aio-pika` (AMQP RPC & Durable Queues) + `20-memory.conf` watermark |
| Analytics Worker | Synchronicznie w backendzie z 30s cache TTL (`USE_ASYNC_ANALYTICS_WORKER=false`); opcjonalny kontener `analytics-worker` w profilu `scaled-workers` |
| Database | SQLite (dev) / PostgreSQL 15 (prod, tuning `shared_buffers=64MB`, `work_mem=2MB`, `maintenance_work_mem=32MB`, `max_connections=50`; pula SQLAlchemy `DB_POOL_SIZE`/`DB_MAX_OVERFLOW`) |
| Migracje | Alembic (z testami integralności grafu rewizji) |
| Auth | JWT (PyJWT) + `pbkdf2_sha256` + logowanie e-mailem + `token_version` + współdzielone odświeżanie 401 + krótkotrwały bilet eksportu (`?ticket=`) |
| Error Handling | `ApiErrorHandler` (ujednolicona obsługa Dio + reguły haseł) + górne powiadomienia `AppToast` |
| Logging | RotatingFileHandler + TenantLogFilter (kontekst lokalu per zapytanie) + maskowanie tokenów FCM |
| KDS Sync | Monotonic weight state machine (offline-first batch; moduł POS/KDS domyślnie wyłączony za `ENABLE_POS_MODULE=false`) |
| Push Notifications | Firebase Cloud Messaging (Android/iOS) + Web Push (Service Worker + VAPID) + automatyczne czyszczenie martwych tokenów i `POST /api/notifications/devices/unregister` |
| Encryption | cryptography (Fernet) - tokeny Google Calendar |
| PDF | ReportLab + TrueType UTF-8 PL (`fonts-dejavu-core` + `pdf_fonts.py`) |
| CI/CD | Jenkins + Docker (efemeryczny DEV z `KEEP_DEV_ALIVE`, sekwencyjne testy i build, skompresowane backupy `.sql.gz` 7 dni, multi-stage `Dockerfile`, Blue-Green PROD) |
| Proxy | Nginx (`worker_processes 1`, `set_real_ip_from` / `real_ip_header X-Real-IP`, strefy `limit_req` `2m`, `/auth/me` poza limitem logowania, CSP/HSTS/X-Frame-Options/nosniff/Referrer-Policy; brak publicznych `/docs`, `/openapi.json`, `/kitchen`) |

---

## Szybki Start

```bash
# Backend
cd backend
python -m venv venv && venv\Scripts\activate  # Windows
pip install -r requirements.txt
alembic upgrade head
python seed_test_data.py   # Wygeneruj dane testowe (manager/pracownicy/menu/stoliki)
uvicorn app.main:app --reload --port 8000

# Frontend
cd frontend
flutter pub get
flutter run -d web-server --web-port 5000
```

> **Uwaga**: System wspiera wielu tenantów. Kontami pracowników i managerów lokalu zarządza Manager lub Superadmin.
> Początkowy dostęp globalny może być przydzielony z uprawnieniami `SUPERADMIN`.
> Domyślne hasło testowego managera to `Manager123`, a pracowników `Employee123`.

---

## Struktura Projektu

```
PlannerV2/
├── backend/
│   ├── requirements/              # Modularne zależności (base.txt, api.txt, worker.txt)
│   ├── app/
│   │   ├── main.py                # FastAPI app + lifespan
│   │   ├── contracts/             # Kontrakty DTO Pure Domain Engines (wfm.py)
│   │   ├── models/                # Modularne modele SQLModel (base, tenant, users, scheduling, operations)
│   │   ├── schemas/               # Modularne schematy Pydantic v2 (w tym preferences.py)
│   │   ├── database.py            # Konfiguracja bazy danych
│   │   ├── auth_utils.py          # JWT + password hashing (pbkdf2_sha256)
│   │   ├── routers/
│   │   │   ├── auth.py            # Login, /me, change-password
│   │   │   ├── manager.py         # CRUD zespołu, ról, zmian, obecności, urlopy
│   │   │   ├── employee.py        # Grafik, dostępność, obecność, giełda, urlopy
│   │   │   ├── scheduler.py       # Generowanie, save, publish, assignment
│   │   │   ├── pos.py             # POS v2 (montowany tylko gdy ENABLE_POS_MODULE=true)
│   │   │   ├── kitchen.py         # POS v1 legacy (montowany tylko gdy ENABLE_POS_MODULE=true)
│   │   │   ├── notifications.py   # Powiadomienia in-app + rejestracja FCM
│   │   │   ├── health.py          # Health check z weryfikacją migracji
│   │   │   └── bug_report.py      # Proxy do GitHub Issues API
│   │   ├── utils/
│   │   │   ├── pdf_fonts.py        # Rejestracja czcionek TrueType UTF-8 PL dla ReportLab
│   │   │   └── username_utils.py   # Automatyczne generowanie unikalnego username z e-maila
│   │   └── services/
│   │       ├── solver.py           # OR-Tools constraint solver
│   │       ├── preferences_service.py # Preferencje pracownika, szablony Pon-Nd, Google Calendar, powiadomienia per kategoria
│   │       ├── pos_service.py      # POS v2 logika biznesowa
│   │       ├── kds_service.py      # KDS: monotonic sync + pacing engine
│   │       ├── manager_service.py  # Logika biznesowa managera
│   │       ├── employee_service.py # Logika biznesowa pracownika (z walidacją tenanta)
│   │       ├── scheduler_service.py# Operacje na grafiku (diff-based save_batch, selektywna publikacja, ShiftAuditLog)
│   │       ├── schedule_pdf_service.py # Eksport grafiku tygodniowego PDF (UTF-8 PL)
│   │       ├── availability_reminder_service.py # Deadline i przypomnienia o dyspozycyjności
│   │       ├── rabbitmq_service.py # Klient AMQP (aio-pika, kolejki trwałe, RPC)
│   │       ├── wfm_prediction_service.py # Prognozy obłożenia i analityka WFM
│   │       └── push_service.py     # Firebase Cloud Messaging
│   │   └── workers/
│   │       ├── solver_worker.py    # Orkiestracja CP-SAT + Graceful Shutdown + WorkerJob
│   │       ├── wfm_analytics_worker.py # Worker analityczny i predykcyjny WFM
│   │       ├── recovery.py         # Automatyczne odzyskiwanie zawieszonych zadań (recover_stale_jobs)
│   │       └── smoke_check.py      # Diagnostyka kontenerowa i testy E2E RabbitMQ RPC
│   ├── Dockerfile                  # Obraz głównego API oraz analytics-worker
│   ├── Dockerfile.solver           # Lekki, bezstanowy obraz dla solver-worker
│   ├── alembic/                    # Migracje bazy danych
│   ├── tests/                      # Testy (pytest)
│   ├── seed_test_data.py           # Generator danych testowych
│   └── reset_db_alembic.py         # Reset bazy + migracje
├── frontend/
│   ├── web/
│   │   ├── firebase-messaging-sw.js # Service worker Web Push FCM
│   │   ├── index.html              # PWA meta-tagi dla iOS
│   │   └── manifest.json           # Standalone PWA manifest
│   └── lib/
│       ├── screens/
│       │   ├── login_screen.dart
│       │   ├── server_setup_screen.dart
│       │   ├── privacy_policy_screen.dart
│       │   ├── superadmin/         # Global dashboard dla ról SUPERADMIN
│       │   ├── manager/            # Dashboard + 8 zakładek
│       │   ├── employee/           # Dashboard + 5 ekranów
│       │   └── pos/                # POS: waiter, kds, orders, setup
│       ├── widgets/                # Reużywalne komponenty (w tym NotificationBell)
│       ├── providers/              # Riverpod state management
│       ├── services/               # ApiService (Dio), PushService, WebNotificationHelper
│       ├── utils/                  # ApiErrorHandler, AppToast, router (z ochroną Firebase), scaffold_messenger
│       └── models/                 # Modele Dart
├── nginx/                          # Konfiguracja reverse proxy z regułami no-cache dla PWA
├── docker-compose.yml              # PostgreSQL + Backend + Nginx
├── Jenkinsfile                     # CI/CD pipeline (DEV + PROD)
└── docs/                           # Dokumentacja techniczna i podręczniki
```

---

## API — Główne Endpointy

### Sysadmin (`/sysadmin`)

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `GET` | `/sysadmin/restaurants` | Lista restauracji z liczbą pracowników i managerów |
| `POST` | `/sysadmin/restaurants` | Rejestracja nowej restauracji (nazwa, unikalny slug) |
| `PUT` | `/sysadmin/restaurants/{id}` | Edycja restauracji lub zmiana statusu aktywności |
| `GET` | `/sysadmin/users` | Globalny przegląd wszystkich użytkowników w systemie |
| `POST` | `/sysadmin/restaurants/{id}/managers` | Dodanie pierwszego managera do lokalu |
| `PUT` | `/sysadmin/users/{id}/password` | Awaryjny reset hasła managera/użytkownika |
| `GET` | `/sysadmin/logs` | Podgląd i filtrowanie logów (filtry: tenant, poziom, fraza, paginacja) |
| `DELETE` | `/sysadmin/logs` | Czyszczenie / rotacja aktywnego pliku logów |
| `GET` | `/sysadmin/db/tables` | Inspektor DB: lista tabel, `row_count`, metadane kolumn i flagi wrażliwości |
| `GET` | `/sysadmin/db/tables/{table_name}/rows` | Inspektor DB: paginowane wiersze z maskowaniem `[REDACTED]`, filtrami, sortowaniem i rozwiązywaniem FK (`resolve_fks=true`) |

### Auth (`/auth`)

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `POST` | `/auth/token` | Login wyłącznie przez adres `email` + hasło (brak `X-Tenant-Slug`) |
| `POST` | `/auth/refresh` | Odświeżenie tokenu (rate limit `20/minute`, weryfikacja `token_version`) |
| `POST` | `/auth/register` | Rejestracja globalnego administratora / menedżera |
| `GET` | `/auth/me` | Dane zalogowanego użytkownika (z tenant_id i uprawnieniami) |
| `PUT` | `/auth/change-password` | Zmiana hasła (inkrementuje `token_version`, zwraca świeże tokeny) |

### Manager (`/manager`)

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `CRUD` | `/manager/roles` | Role (stanowiska) |
| `CRUD` | `/manager/shifts` | Definicje zmian (Role-Based Shifts) |
| `GET/POST` | `/manager/requirements` | Wymagania kadrowe |
| `GET/POST` | `/manager/users` | Lista / tworzenie pracowników (wymagany unikalny e-mail, automatyczny `username`) |
| `PUT` | `/manager/users/{id}` | Aktualizacja użytkownika |
| `PUT` | `/manager/users/{id}/roles` | Przypisanie ról |
| `PUT` | `/manager/users/{id}/password` | Reset hasła pracownika (inkrementuje `token_version`) |
| `GET` | `/manager/dashboard/home` | Dashboard z dziennym podglądem |
| `GET` | `/manager/users/{id}/stats` | Statystyki pracownika (w tym godziny przepracowane i zaplanowane dla wybranego miesiąca `?month=&year=`) |
| `GET/POST` | `/manager/config` | Konfiguracja restauracji (w tym deadline i przypomnienia o dyspozycyjności) |
| `GET/POST` | `/manager/attendance` | Obecności (CRUD + filtry `user_id`, status, daty + sortowanie `sort_by`, `sort_dir`) |
| `PUT` | `/manager/attendance/{id}/confirm` | Zatwierdzenie obecności |
| `PUT` | `/manager/attendance/{id}/reject` | Odrzucenie obecności |
| `POST` | `/manager/export-ticket` | Krótkotrwały bilet eksportu (TTL 60s) używany jako `?ticket=` zamiast pełnego JWT w URL |
| `GET` | `/manager/attendance/export` | Spolonizowany eksport PDF obecności (UTF-8 PL, zgodny z filtrami i sortowaniem, `?ticket=`) |
| `GET` | `/manager/schedules/export/pdf` | Eksport grafiku tygodniowego PDF („do druku / na lodówkę”, `?ticket=`) |
| `GET` | `/manager/employee-hours` | Zestawienie godzin miesięcznych zespołu (przepracowane `worked_hours`, zaplanowane `planned_hours`, cel `target_hours_per_month`) |
| `GET` | `/manager/availability` | Dostępność wszystkich pracowników |
| `GET` | `/manager/availability/submission-status` | Status złożenia dyspozycyjności przez zespół na wybrany tydzień |
| `POST` | `/manager/availability/remind` | Ręczna wysyłka przypomnień o brakującej dyspozycyjności |
| `GET` | `/manager/schedules/available-employees` | Dostępni na zmianę |
| `GET/POST/DELETE` | `/manager/giveaways` | Giełda zmian (zarządzanie) |
| `GET/POST` | `/manager/leave-requests` | Wnioski urlopowe (przeglądanie + zatwierdzanie) |
| `GET` | `/manager/leave-requests/calendar` | Kalendarz urlopów |
| `GET` | `/manager/shifts/{shift_id}/audit-log` | Historia zmian dla slotu (`date` + `shift_def_id`), zmiany lub tygodnia (`start_date` – `end_date`) |
| `GET` | `/manager/schedules/audit-log` | Zbiorcza historia operacji na grafiku w wybranym zakresie dat |

### Employee (`/employee`)

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `GET/POST` | `/employee/availability` | Moja dostępność (zmiany wg ról) |
| `GET` | `/employee/availability/status` | Status wysłanej dostępności |
| `GET` | `/employee/my-schedule` | Mój grafik |
| `GET` | `/employee/schedules/all` | Grafik całego zespołu |
| `GET` | `/employee/schedule-summary` | Podsumowanie godzin (tydzień/miesiąc) |
| `GET/POST` | `/employee/attendance` | Rejestracja i historia obecności |
| `GET` | `/employee/attendance/defaults/{date}` | Domyślne godziny z grafiku |
| `POST/DELETE` | `/employee/giveaway` | Oddaj / Anuluj zmianę |
| `GET` | `/employee/giveaways` | Dostępne zmiany na giełdzie |
| `POST` | `/employee/giveaways/{id}/claim` | Przejmij zmianę |
| `POST/GET/DELETE` | `/employee/leave-requests` | Wnioski urlopowe |
| `POST` | `/employee/google-calendar/auth` | Integracja Google Calendar (autoryzacja offline) |

### Scheduler (`/scheduler`)

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `POST` | `/scheduler/generate` | Generuj grafik (AI solver) |
| `POST` | `/scheduler/save_batch` | Zapisz zmiany (batch) |
| `GET` | `/scheduler/list` | Lista przypisań w zakresie dat |
| `POST` | `/scheduler/publish` | Opublikuj grafik |
| `POST` | `/scheduler/assignment` | Ręczne przypisanie |
| `DELETE` | `/scheduler/assignment/{id}` | Usuń przypisanie |

### POS v2 (`/pos/v2`)

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `CRUD` | `/pos/v2/zones` | Strefy restauracji (Sala Główna, Ogródek) |
| `CRUD` | `/pos/v2/tables` | Stoły ze strefami i pojemnością |
| `CRUD` | `/pos/v2/categories` | Dynamiczne kategorie menu |
| `CRUD` | `/pos/v2/menu` | Pozycje menu z `prep_time_sec` i modyfikatorami |
| `CRUD` | `/pos/v2/modifier-groups` | Grupy modyfikatorów |
| `POST` | `/pos/v2/orders` | Utwórz zamówienie (kelner, z kursami) |
| `GET` | `/pos/v2/orders` | Lista zamówień (filtr po statusie/stoliku) |
| `POST` | `/pos/v2/kds/sync` | Batch sync KDS (offline-first, monotonic weights) |
| `GET` | `/pos/v2/kds/items` | Lista pozycji KDS z metadanymi pacingu |
| `POST` | `/pos/v2/payments` | Dodaj płatność (multi-method split) |

### Notifications (`/api/notifications`)

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `GET` | `/api/notifications` | Moje powiadomienia |
| `PATCH` | `/api/notifications/{id}/read` | Oznacz jako przeczytane |
| `POST` | `/api/notifications/devices` | Rejestracja tokenu urządzenia (Android, iOS, Web FCM) |
| `DELETE` | `/api/notifications/devices/{token}` | Wyrejestrowanie urządzenia przy wylogowaniu |

### Inne

| Metoda | Endpoint | Opis |
|--------|----------|------|
| `GET` | `/health` | Health check (DB + migracje) |
| `POST` | `/bug-report` | Zgłoszenie błędu -> GitHub Issue |

---

## Zmienne Środowiskowe

| Zmienna | Opis | Status |
|---------|------|--------|
| `DATABASE_URL` | Connection string bazy danych | Wymagana na produkcji |
| `SECRET_KEY` | Klucz prywatny do podpisywania JWT | Wymagana |
| `MANAGER_REGISTRATION_PIN` | PIN do rejestracji pierwszego managera | Opcjonalna |
| `ENCRYPTION_KEY` | Klucz Fernet do szyfrowania tokenów Google | Opcjonalna |
| `GOOGLE_CLIENT_ID` | OAuth 2.0 Client ID | Opcjonalna |
| `GOOGLE_CLIENT_SECRET` | OAuth 2.0 Client Secret | Opcjonalna |
| `GOOGLE_REDIRECT_URI` | OAuth 2.0 Redirect URI | Opcjonalna |
| `GOOGLE_APPLICATION_CREDENTIALS` | Ścieżka do Firebase service account JSON | Opcjonalna |
| `GITHUB_TOKEN` | Token do tworzenia Issues | Opcjonalna |
| `GITHUB_REPO` | Repozytorium do Issues (format: `owner/repo`) | Opcjonalna |
| `RABBITMQ_URL` | Adres brokera AMQP (wymaga ustawienia w `.env`) | Wymagana dla workerów |
| `RABBITMQ_DEFAULT_USER` | Użytkownik RabbitMQ (brak domyślnego fallbacku w `docker-compose.yml`) | Wymagana w Docker Compose |
| `RABBITMQ_DEFAULT_PASS` | Hasło RabbitMQ (brak domyślnego fallbacku w `docker-compose.yml`) | Wymagana w Docker Compose |
| `USE_ASYNC_WORKER` | Aktywacja asynchronicznego zlecania solvera przez RabbitMQ (`true`/`false`) | Opcjonalna |
| `USE_ASYNC_ANALYTICS_WORKER` | Osobny kontener `analytics-worker` (`false` domyślnie w Compose/Jenkins; fallback do backendu z cache TTL) | Opcjonalna |
| `WFM_ANALYTICS_CACHE_TTL_SEC` | TTL cache'u predykcji WFM w sekundach (domyślnie `30`, `0` w testach) | Opcjonalna |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | Rozmiar puli połączeń PostgreSQL w SQLAlchemy (domyślnie `5` / `10`, DEV `5` / `5`; `DB_POOL_TIMEOUT=10`) | Opcjonalna |
| `RABBITMQ_IMAGE` | Obraz RabbitMQ w Compose (domyślnie `rabbitmq:3-alpine`) | Opcjonalna |
| `APP_ENV` | Środowisko (`development` / `production`); na `prod`/`production` wyłącza `/docs`, `/redoc`, `/openapi.json` | Zalecana |
| `ALLOWED_ORIGINS` | Dozwolone originy CORS (rozdzielone przecinkiem) | Zalecana |
| `ENABLE_POS_MODULE` | Włącza routery `pos` i `kitchen` (domyślnie `false`) | Opcjonalna |

Dla frontendu Web dopuszczalna jest flaga kompilacji:
`--dart-define=FCM_VAPID_KEY=twoj_klucz_vapid` (lub pobieranie z konfiguracji domyślnej).

---

## CI/CD & Deployment

Aplikacja wykorzystuje Jenkins (`Jenkinsfile`) do automatycznych wdrożeń z kontrolą pików RAM i dysku (`buildDiscarder`, `disableConcurrentBuilds`):

- **Testy & build (sekwencyjne)**: `Backend Tests` -> `Frontend Analyze & Tests` -> `Frontend Build (Web)` (brak równoczesnego konkurowania `pytest` i Dart/Flutter VM o pamięć).
- **DEV (efemeryczny, gałąź `main`)**: Połączona bramka `Prod Readiness` + deploy DEV z pojedynczym buildem obrazów `:dev` (`smoke_check --mode=worker`, `alembic heads == 1`, pełne testy E2E RabbitMQ -> CP-SAT). Parametr `KEEP_DEV_ALIVE` (domyślnie `false`) zatrzymuje kontenery `*-dev` po zakończeniu testów (wolumeny pozostają zachowane).
- **PROD (tagi `v*`)**: Blue-Green deployment na `postgres:15`, skompresowane backupy `.sql.gz` z 7-dniową retencją oraz automatycznym `docker image prune` + `docker builder prune --filter "until=72h"`.
- **Monitoring Kolejek RabbitMQ**: Domyślnie uruchamiany jest lekki obraz `rabbitmq:3-alpine` z limitem pamięci (`384m` PROD, `320m` DEV) i watermarkiem w `/etc/rabbitmq/conf.d/20-memory.conf` (`256MiB` PROD, `224MiB` DEV; `256MiB` z Management UI). Panel Management UI uruchamia parametr `ENABLE_RABBIT_MANAGEMENT=true` (`rabbitmq:3-management-alpine`, port `127.0.0.1:15672` PROD / `15673` DEV przez tunel SSH):
  ```bash
  ssh -L 15672:localhost:15672 root@<adres-serwera>
  # Otwórz w przeglądarce: http://localhost:15672 (poświadczenia z RABBITMQ_DEFAULT_USER / RABBITMQ_DEFAULT_PASS)
  ```

```yaml
services:
  db:
    image: postgres:15
  backend:
    build: ./backend
  nginx:
    image: nginx:alpine
    ports: ["80:80"]
```

---

## Dokumentacja

| Dokument | Opis |
|----------|------|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Architektura systemu, diagramy, modele danych |
| [USER_GUIDE.md](USER_GUIDE.md) | Podręcznik użytkownika (Manager, Pracownik, POS, Powiadomienia) |
| [QUICKSTART.md](QUICKSTART.md) | Instrukcja uruchomienia |
| [UI_DESIGN.md](UI_DESIGN.md) | Specyfikacja interfejsu i komponentów |
| [TEST_PLAN.md](TEST_PLAN.md) | Plan testów automatycznych i manualnych |
| [PUSH_ARCHITECTURE.md](PUSH_ARCHITECTURE.md) | Architektura powiadomień push (Mobile + Web Push) |

---

## Licencja

MIT License — zobacz [LICENSE](LICENSE)
