# Szybki Start

## Nowa Architektura (Wielodostępność - Multi-Tenancy)

System PlannerV2 obsługuje **wiele restauracji na jednej instancji** (model Tenant):
- Każda restauracja (Tenant) posiada swoją nazwę (`name`) oraz unikalny identyfikator (`slug`, zarządzany przez Superadmina).
- **Logowanie wyłącznie e-mailem**: Użytkownicy logują się za pomocą globalnie unikalnego adresu `email` i hasła (bez pola kodu restauracji). Pole `username` jest generowane automatycznie.

## Wymagania

- Python 3.11+
- Flutter SDK 3.x+
- Git

## Uruchomienie Lokalne

### 1. Backend

```bash
cd backend

# Utwórz wirtualne środowisko (zalecane)
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Linux/Mac

# Zainstaluj zależności
pip install -r requirements.txt

# (Opcjonalnie) Utwórz plik .env w katalogu backend/
# DATABASE_URL=sqlite:///./planner.db  (domyślnie)

# Uruchom migracje bazy danych
alembic upgrade head

# Wygeneruj dane testowe (tenanci, superadmin, managerowie, pracownicy itp.)
python seed_test_data.py

# Uruchom serwer
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

> **Domyślne dane logowania po wygenerowaniu danych (seed):**
> **Superadmin / Pierwszy Manager**: `manager@default.pl` / hasło: `Manager123`
> (Superadmin posiada również uprawnienia managera testowej restauracji).
>
> Pracownicy logują się przypisanym adresem e-mail (np. `anna@default.pl`, `piotr@default.pl`, `tomasz@default.pl`). Domyślne hasło pracowników testowych to `Employee123`.
> Wymagania dla haseł: minimum 8 znaków, co najmniej jedna wielka litera i jedna cyfra.

Backend będzie dostępny pod: http://127.0.0.1:8000
Dokumentacja API (Swagger, tylko w trybie developerskim — wyłączona przy `APP_ENV=prod|production`): http://127.0.0.1:8000/docs

### 2. Frontend

```bash
cd frontend

# Zainstaluj zależności
flutter pub get

# Uruchom serwer deweloperski
flutter run -d web-server --web-hostname=127.0.0.1 --web-port=5000
```

Dla powiadomień Web Push można opcjonalnie przekazać klucz VAPID:
```bash
flutter run -d web-server --web-hostname=127.0.0.1 --web-port=5000 --dart-define=FCM_VAPID_KEY=twoj_klucz_vapid
```

Aplikacja będzie dostępna pod: http://127.0.0.1:5000

## Role i Konfiguracja Systemu

### 1. Panel Superadmina
W systemie dostępna jest rola globalna **SUPERADMIN**. Superadmin zarządza całą platformą z poziomu dedykowanego panelu dostępnego pod adresem: `/#/superadmin`.
Możliwości Superadmina:
- Tworzenie i edycja restauracji (Tenantów).
- Przegląd wszystkich użytkowników w systemie (niezależnie od restauracji).
- Dodawanie pierwszych managerów do nowo utworzonych restauracji.
- Resetowanie haseł managerów.
- Podgląd i filtrowanie logów serwerowych w czasie rzeczywistym z podziałem na restauracje i poziomy logowania.

### 2. Panel Managera i Zarządzanie Pracownikami
Manager danej restauracji zarządza swoim lokalem:
- **Zarządzanie personelem:** Managerowie mogą dodawać oraz edytować adresy email swoich pracowników (zakładka Zespół).
- **Konfiguracja ról i zmian:** Manager konfiguruje stanowiska (JobRoles) oraz zmiany (ShiftDefinition). Zmiany są przypisywane do ról, co oznacza, że pracownicy widzą tylko te zmiany (w grafiku i na liście zmian), które są powiązane z ich rolami.

## Przepływ Pracy (Workflow)

1. **Inicjalizacja (Superadmin)**: 
   - Superadmin tworzy nową restaurację (`name`, `slug`).
   - Następnie tworzy dla niej konto Managera podając adres email.
2. **Konfiguracja restauracji (Manager)**: 
   - Manager loguje się, tworzy Role (np. Kucharz, Kelner).
   - Tworzy definicje Zmian (np. "Poranna 08-16") i **przypisuje je do ról**.
   - Manager zaprasza/tworzy pracowników, podając ich imię, wymagany unikalny `email` (`username` generuje się automatycznie) oraz przypisując im odpowiednie Role.
3. **Generowanie Grafiku**: 
   - Manager ustala wymagania kadrowe na konkretne dni.
   - Algorytm dopasowuje pracowników m.in. uwzględniając ich dostępność oraz wymagane role dla danych zmian.
   - Manager weryfikuje szkic (Draft), zapisuje i publikuje grafik.
4. **Odbiór (Pracownik)**:
   - Pracownik loguje się adresem e-mail i widzi w swoim panelu zmiany przypisane wyłącznie do jego stanowisk.
   - Może włączyć powiadomienia push w oknie dialogowym dzwoneczka (dostępne również jako aplikacja PWA na iOS/Android).
   - W **Ustawieniach i preferencjach** może dostosować format wydarzeń Google Calendar (polskie presety z domyślnym `{rola} - {restauracja}` i listą `Na zmianie:`), skonfigurować stały szablon dyspozycyjności Pon-Nd (3 tryby, w tym automatyczne składanie), wybrać domyślne widoki oraz wyciszyć wybrane kategorie powiadomień.

## Docker (Produkcja)

```bash
# Zbuduj frontend (wymagane przed docker-compose)
cd frontend
flutter build web

# Uruchom wszystkie kontenery
cd ..
docker-compose up -d
```

Aplikacja będzie dostępna pod: http://localhost (port 80)
- Nginx serwuje frontend z regułami no-cache dla service workerów i proxy'uje `/api` do backendu
- PostgreSQL używany jest jako baza danych
- **RabbitMQ (domyślnie `rabbitmq:3-alpine`, opcjonalnie `rabbitmq:3-management-alpine` przez `RABBITMQ_IMAGE`)** obsługuje kolejki zadań AMQP (`wfm.solver.requests`, `wfm.solver.results`, `wfm.analytics.tasks`). Port `5672` nie jest publikowany na hoście, a panel Management UI (gdy włączony) jest dostępny wyłącznie lokalnie na `127.0.0.1:15672` (przez tunel SSH: `ssh -L 15672:localhost:15672 root@<host>`, poświadczenia z wymaganych zmiennych `RABBITMQ_DEFAULT_USER` / `RABBITMQ_DEFAULT_PASS` w `.env`)
- **PostgreSQL 15** z ograniczeniami pamięci dla mniejszych VPS-ów (`shared_buffers=64MB`, `work_mem=2MB`, `maintenance_work_mem=32MB`, `max_connections=50`, limit kontenera `256M`)
- **Bezstanowy `solver-worker` (`Dockerfile.solver`)** wykonuje obliczenia harmonogramu OR-Tools CP-SAT w izolowanym kontenerze bez zależności bazy danych (możliwość skalowania: `docker compose up -d --scale solver-worker=3`)
- **Opcjonalny `analytics-worker` (profil `scaled-workers`)** - domyślnie wyłączony dla oszczędności RAM; analityka WFM działa wtedy w backendzie z 30s cache TTL (`USE_ASYNC_ANALYTICS_WORKER=false`). Aby uruchomić go osobno: `docker compose --profile scaled-workers up -d`
- Migracje Alembic uruchamiają się automatycznie przy starcie kontenerów

## Zmienne Środowiskowe

| Zmienna | Domyślna | Opis |
|---------|----------|------|
| `DATABASE_URL` | `sqlite:///./planner.db` | URL bazy danych |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `5` / `10` | Rozmiar puli połączeń PostgreSQL w SQLAlchemy (`DB_POOL_TIMEOUT=10`) |
| `GITHUB_TOKEN` | (brak) | Token GitHub do zgłaszania bugów |
| `SECRET_KEY` | (wbudowany) | Klucz JWT (zmienić w produkcji!) |
| `RABBITMQ_DEFAULT_USER` | (wymagana w Docker) | Użytkownik RabbitMQ (bez hardcoded fallbacku) |
| `RABBITMQ_DEFAULT_PASS` | (wymagana w Docker) | Hasło RabbitMQ (bez hardcoded fallbacku) |
| `RABBITMQ_IMAGE` | `rabbitmq:3-alpine` | Obraz brokera AMQP w Docker Compose |
| `USE_ASYNC_ANALYTICS_WORKER` | `false` | Włącza dedykowany kontener `analytics-worker` zamiast cache'owanego fallbacku w backendzie |
| `WFM_ANALYTICS_CACHE_TTL_SEC` | `30` (`0` w testach) | Czas życia cache'u predykcji WFM w sekundach |
| `APP_ENV` | `production` (Compose) | Na `prod`/`production` wyłącza `/docs`, `/redoc`, `/openapi.json` |
| `ALLOWED_ORIGINS` | (puste) | Lista dozwolonych originów CORS |
| `ENABLE_POS_MODULE` | `false` | Włącza routery `pos` i `kitchen` |

## Rozwiązywanie Problemów

| Problem | Rozwiązanie |
|---------|-------------|
| 401 Unauthorized | Token wygasł lub hasło zostało zmienione (`token_version`) — zaloguj się ponownie |
| Nieudane logowanie użytkownika | Sprawdź poprawność adresu e-mail oraz hasła (logowanie nazwą użytkownika i kodem restauracji zostało usunięte) |
| Błąd walidacji hasła | Hasło musi mieć co najmniej 8 znaków, 1 wielką literę i 1 cyfrę |
| Pracownik nie widzi zmian | Zmiany (Role-Based Shifts) są przypisane do ról. Upewnij się, że pracownik posiada rolę powiązaną z daną zmianą |
| Brak powiadomień w Safari iOS | Dodaj aplikację do ekranu początkowego (PWA Standalone) i kliknij „Włącz powiadomienia” w oknie dzwonka |
| Brak dostępu do `/superadmin` | Tylko użytkownik z uprawnieniem `SUPERADMIN` (np. ten z pliku seed) ma tam dostęp |
| Błąd migracji Alembic | `alembic upgrade head` — upewnij się że baza jest poprawnie skonfigurowana |
| Baza zablokowana (SQLite locked) | Zamknij uvicorn, odpal `python reset_db_alembic.py` i ponownie wygeneruj dane: `python seed_test_data.py` |
