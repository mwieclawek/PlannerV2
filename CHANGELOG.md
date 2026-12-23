# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [v2.3.0] - 2026-12-23

### Dodano (Added)
- **Personalizacja pracownika i konfiguracja Google Calendar (#27)** (`UserPreferences`, `RecurringAvailability`, migracja `20261223_employee_prefs`, `backend/app/services/preferences_service.py`, `frontend/lib/screens/employee/employee_settings_screen.dart`):
  - Konfigurowalne wydarzenia Google Calendar z podglądem na żywo, 4 polskimi presetami tytułu (domyślnie `{rola} - {restauracja}`), przełącznikami opisu (w tym lista osób `Na zmianie:` wyłącznie dla opublikowanych zmian), adresem lokalu i własnym przypomnieniem.
  - 3-trybowy stały szablon dyspozycyjności (Pon-Nd): *Tylko szablon*, *Automatycznie wypełniaj (bez zapisu)* oraz *Automatycznie składaj dyspozycyjność według szablonu* ze spójnym widokiem u pracownika, managera, w przypomnieniach i w solverze (z pierwszeństwem ręcznego zapisu i pomijaniem urlopów `APPROVED`/`PENDING`).
  - Granularne preferencje powiadomień push i in-app dla wszystkich 7 kategorii (`schedule_published`, `shift_changes`, `giveaways`, `leaves`, `availability_reminders`, `announcements`, `attendance`) wraz z aliasami w liczbie pojedynczej.
  - Domyślne widoki aplikacji (zakładka startowa, zakres grafiku, tryb widoku całej załogi).
- **Preferencje indywidualne w silniku CP-SAT** (`backend/app/services/solver.py`, `backend/app/services/scheduler_service.py`, `backend/app/contracts/wfm.py`):
  - Zgoda `prefer_longer_shifts` (*Zezwalaj na zmiany dłuższe niż X h*): domyślny twardy limit dzienny `<=` najdłuższa pojedyncza zmiana lokalu, a po włączeniu zgody zdjęcie limitu bez premiowania podwójnych zmian ponad podział obsady.
  - Opcjonalny priorytet ról (`prefer_role_order` + `preferred_role_ids`) zastępujący rotację 50/50 wyłącznie dla pracownika, który go włączy.
- **Hardening bezpieczeństwa, logowanie e-mailem, eksport grafiku PDF i deadline dyspozycyjności**:
  - Logowanie wyłącznie adresem e-mail + hasłem (usunięto `X-Tenant-Slug`, automatyczne generowanie `username` w `backend/app/utils/username_utils.py`).
  - Unieważnianie sesji przez `token_version` przy zmianie/resecie hasła, krótkotrwały bilet eksportu `POST /manager/export-ticket` (`?ticket=`, TTL 60s), flaga `ENABLE_POS_MODULE=false`, wyłączanie `/docs` na produkcji, rate limiting po `X-Real-IP` / `X-Forwarded-For`, hardening `nginx/nginx.conf` (CSP/HSTS/nagłówki bezpieczeństwa w blokach `location`), usunięcie zahardkodowanego backdoora `"mateusz"`, neutralizacja CSV Formula Injection oraz walidacja tenanta w `update_availability`.
  - Eksport grafiku tygodniowego do PDF (`GET /manager/schedules/export/pdf`, `schedule_pdf_service.py`), spolonizowane raporty PDF obecności/płac/HACCP z czcionkami TrueType UTF-8 PL (`fonts-dejavu-core`, `pdf_fonts.py`), filtrowanie po pracowniku i sortowanie obecności.
  - Terminy i przypomnienia o składaniu dyspozycyjności (`availability_reminder_service.py`, `AvailabilityReminderLog`, migracja `20261221_hardening_deadline`).
- **UX dyspozycyjności i powiadomień**:
  - Wielotygodniowy bufor draftów w `AvailabilityGrid` z podwójnym przyciskiem zapisu (*Zapisz zmiany* vs *Zapisz wszystkie zmiany (do <data>)*), górne powiadomienia `AppToast` oraz ekran `#pwa-splash` / `/splash`.
- **Testy automatyczne i zasady pracy (`AGENTS.md`)**:
  - Nowe zestawy edge-case (`test_employee_preferences.py`, `test_employee_preferences_edge_cases.py`, `test_solver_preferences_edge_cases.py`, `test_hardening_and_features.py`, `employee_settings_test.dart`, rozbudowane `availability_grid_test.dart`, `router_splash_test.dart`): **360 passed / 13 skipped** (backend) oraz **52 passed** (frontend).
  - Dodano `AGENTS.md` z zasadami commitów, dokumentacji przy `push`, changeloga przy tagu oraz utrzymywania działających lokalnych serwerów po każdej zmianie.

### Naprawiono (Fixed)
- Różnicowy `save_batch`, selektywna publikacja zmian z powiadomieniami wyłącznie dla zmienionych wpisów i logowaniem aktora w `ShiftAuditLog`.
- Odporność ekranu startowego PWA na zablokowany Firebase/Analytics, wygasły token 401 i powolny start (`router_splash_test.dart`).
- Zawijanie i przycinanie etykiet w `SegmentedButton` oraz ujednolicenie długich myślników do krótkiego `-` w całym kodzie i UI.
- Poprawki brzegowe: `session.flush()` przy aktualizacji szablonu `RecurringAvailability`, limit 366 dni i filtrowanie zmian tenanta przy `apply_recurring_template`, spójne wyliczanie `compute_weekly_targets` oraz pomijanie urlopów w payloadzie solvera dla trybu auto-składania, respektowanie `notify_giveaways` przy tworzeniu giełdy i wymiany bezpośredniej, obsługa nieaktualnych ID ról w `_uses_role_priority` oraz natychmiastowa widoczność przycisku **Zapisz** w `EmployeeSettingsScreen`.

## [v2.2.7] - 2026-12-20

### Dodano (Added)
- **3-fazowa zbalansowana rotacja stanowisk (ról) w silniku CP-SAT** (`backend/app/contracts/wfm.py`, `backend/app/services/scheduler_service.py`, `backend/app/services/solver.py`):
  - **Znormalizowana kara Chi-kwadrat zakodowana jako dokładna 1D liniowa otoczka wypukła** (`_add_convex_1d_epigraph`, algorytm *monotone chain*, zero zmiennych binarnych, brak `AddMultiplicationEquality`), zapewniająca proporcjonalnie sprawiedliwy rozkład ról między pracownikami pełno- i niepełnoetatowymi.
  - **3-fazowy przebieg optymalizacji** (w ramach budżetu `max_solve_time_sec`):
    - *Faza 0 (Warm-Start Anchor)*: szybkie bazowe rozwiązanie bez rotacji ról.
    - *Faza 1 (Globalny model Chi-kwadrat)*: dodaje ograniczenia epigraph dla ról w miesiącu z `AddHint` z Fazy 0 i bezpiecznikiem `sum(work.values()) >= anchor_slots_filled` (zero regresji pokrycia).
    - *Faza 2 (Role-Only Polish)*: lekki model wyłącznie na pracujących slotach z Fazy 1, minimalizujący dokładny Chi-kwadrat (`T_exact`) oraz karę `consecutive_same_role_penalty` za powtórzenia tej samej roli dzień po dniu (w tym split-shifty przez `AddMaxEquality` oraz granice tygodni `previous_day_role_ids` / `next_day_role_ids`).
  - **Pamięć ról MTD i dni granicznych**: `compute_weekly_targets` zlicza liczbę zmian per `(user_id, YYYY-MM, role_id)` w `monthly_role_counts_by_month` (bez dodatkowych zapytań SQL, z idempotentnym wykluczeniem `[start_date, end_date]`), a `build_solver_job_payload` pobiera jednym zapytaniem SQL role z `start_date - 1` i `end_date + 1`.
  - **Nowe wagi i diagnostyka**: `SolverWeightsDTO.role_balance_weight = 400`, `SolverWeightsDTO.consecutive_same_role_penalty = 35` oraz `assigned_roles_count: Dict[str, int]` w `employee_summaries`.
  - **7 nowych testów scenariuszowych i integracyjnych** w `backend/tests/test_solver_logic_scenarios.py` (równy rozkład i krótkie serie, pamięć MTD, sprawiedliwość FT vs PT przy popycie 3:1, rotacja cross-shift, granice tygodni, hierarchia priorytetów/wyłączniki, pełny round-trip DB -> JSON -> solver).

### Naprawiono (Fixed)
- **Dynamiczna data w teście checklist** (`backend/tests/test_wfm_ops_modules.py`): w `test_module_b_checklists_and_clockout_validation` zastąpiono zahardkodowane `date(2026, 10, 17)` dynamicznym `date.today() - timedelta(days=1)`, aby uniknąć błędu przekroczenia 60-dniowego limitu rejestracji obecności w CI.

## [v2.2.6] - 2026-11-19

### Naprawiono (Fixed)
- **Hotfix generowania grafiku w Flutter Web (`TypeError: null: type 'minified:AP' is not a subtype of type 'int'`)**:
  - `frontend/lib/models/models.dart`: rozszerzono `StaffingWarning` o pola `category`, `message`, `userName`, `overHours`, `totalMonthHours`, `targetHours` oraz zastosowano null-bezpieczne parsowanie w `StaffingWarning.fromJson`.
  - `frontend/lib/screens/manager/scheduler_tab.dart`: zabezpieczono parsowanie `result['warnings']` filtrem `.whereType<Map>()`.
  - `frontend/lib/widgets/schedule_viewer.dart`: dla wpisów `OVER_TARGET_WARNING` wyświetlono etykietę `Nadgodziny: {userName} (+Xh)` z `Tooltip` zawierającym pełną wiadomość.
  - `backend/app/services/solver.py`: dodano wstecznie kompatybilne pola `required: 1`, `assigned: 1`, `missing: 0` oraz nie-nullowe `shift_name`/`role_name` w ostrzeżeniach `OVER_TARGET_WARNING`.

## [v2.2.5] - 2026-11-18

### Dodano (Added)
- **Miękkie, progresywne limity godzin miesięcznych i obsługa przełomu miesięcy (#24)** (`backend/app/contracts/wfm.py`, `backend/app/services/scheduler_service.py`, `backend/app/services/solver.py`):
  - Rozdzielono wyliczanie godzin MTD i celów per miesiąc kalendarzowy (`monthly_hours_by_month`, `monthly_target_by_month`) z bezwzględnym wykluczeniem zakresu `[start_date, end_date]` (idempotentna regeneracja).
  - Przebudowano hierarchię funkcji celu (`slot_fill_reward = 1_000_000`, progresywne kary nadgodzin `overtime_tier1/2/3_penalty`, `extreme_overtime_penalty` oraz priorytet pracowników poniżej celu `under_target_tier1/2/3_penalty`).
  - Dodano ostrzeżenia `OVER_TARGET_WARNING` w `decisions`, `domain_logs` i `warnings`.
  - Utworzono `backend/tests/test_solver_logic_scenarios.py` z 7 scenariuszami logicznymi (8 przypadków parametryzowanych obejmujących przełomy `2026-11/2026-12` oraz `2026-12/2027-01`).
- **Inspektor Bazy Danych (DB Inspector) dla Superadmina**:
  - **Backend** (`backend/app/routers/sysadmin.py`, `backend/app/schemas/tenant.py`, `backend/tests/test_sysadmin.py`): dodano `GET /sysadmin/db/tables` oraz `GET /sysadmin/db/tables/{table_name}/rows` (chronione przez `get_current_superadmin`, walidacja białych list `metadata`, maskowanie wrażliwych kolumn jako `"[REDACTED]"`, zbiorcze rozwiązywanie FK bez N+1 przy `resolve_fks=true`, filtrowanie `tenant_id` i `search`, sortowanie i paginacja).
  - **Frontend** (`frontend/lib/services/sysadmin_service.dart`, `frontend/lib/screens/sysadmin/sysadmin_dashboard.dart`): dodano metody API oraz 3. zakładkę **„Baza Danych”** (`Icons.storage_rounded`) z wyborem tabeli i licznikiem rekordów, przełącznikiem czytelnych nazw FK, filtrem restauracji, wyszukiwarką, dwukierunkowo przewijalną tabelą `DataTable` z sortowaniem, wyróżnieniem `[REDACTED]`/`NULL`, dialogiem podglądu/kopiowania JSON i paginacją.
- **CI/CD Shift-Left Testing i stabilność workera solvera** (wypchnięte wraz z `v2.2.4` hotfixami):
  - Utworzono `backend/app/workers/smoke_check.py` (`--mode=worker`, `--mode=backend-e2e`) i dołączono do `Dockerfile.solver`.
  - Przebudowano `Jenkinsfile` na równoległy etap `DEV Deploy & Prod Readiness (main)` z bramką `Prod Readiness Gate` (audyt sekretów PROD, portów `15672`/`8090`, izolowane obrazy preflight, `alembic heads`, `pg_isready`).
  - Dodano `_load_cp_model()` z pre-ładowaniem `dateutil`/`pandas`/`ortools` w głównym wątku i bezpiecznym samoleczeniem `sys.modules` (bez usuwania deskryptorów Protobuf `ortools.*`).
  - Dodano `ortools` do `backend/requirements/api.txt`, przypięto `python-dateutil>=2.8.2,<3.0.0` w `base.txt` oraz rozdzielono porty RabbitMQ Management UI (PROD `15672`, DEV `15673`).

## [v2.2.4] - 2026-11-14

### Dodano (Added)
- **Zestawienie Godzin Miesięcznych (Przepracowane vs Zaplanowane)**:
  - Rozbudowano endpoint `GET /manager/employee-hours?month=M&year=Y` o wyliczanie godzin rzeczywiście przepracowanych (`worked_hours`, `worked_shift_count` na podstawie zatwierdzonych obecności `Attendance`), godzin zaplanowanych z grafiku (`planned_hours`, `shift_count`) oraz celu miesięcznego (`target_hours_per_month`).
  - Rozbudowano endpoint `GET /manager/users/{user_id}/stats?month=M&year=Y` o parametry wybranego miesiąca (`selected_month`, `selected_month_worked_hours`, `selected_month_planned_hours`, `selected_month_shifts`) oraz sumę godzin dla każdego miesiąca w 6-miesięcznym zestawieniu historycznym.
  - Dodano przycisk **„Godziny w miesiącu”** w nagłówku zakładki *Zespół* (`TeamTab`), otwierający okno dialogowe `_MonthlyHoursDialog` z przełącznikiem miesięcy (`< Miesiąc Rok >`), paskiem postępu celu i porównaniem godzin przepracowanych oraz zaplanowanych dla całego zespołu.
  - Dodano selektor miesiąca i roku (`< Miesiąc Rok >`) bezpośrednio w oknie szczegółów pracownika (`EmployeeDetailDialog`), prezentujący przepracowane godziny, zaplanowane godziny oraz liczbę zmian w dowolnym miesiącu.
- **Kontrakty DTO dla Silników WFM (`backend/app/contracts/wfm.py`)**:
  - Zdefiniowano ścisłe modele Pydantic v2: `SolverInputDTO`, `SolverResultDTO`, `DecisionExplanationDTO`, `SolverWeightsDTO`, `WfmPredictionInputDTO`, `WfmPredictionOutputDTO`.
- **Niezawodność Workerów, Śledzenie Zadań (`WorkerJob`) i Samo-Uzdrawianie (`recovery.py`)**:
  - Dodano tabelę `worker_job` oraz migrację Alembic `20261114_worker_job_table.py` rejestrującą pełny cykl życia zadań asynchronicznych (`PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, `STALE`).
  - Dodano moduł `backend/app/workers/recovery.py` automatycznie odzyskujący lub oznaczający zawieszone zadania (`recover_stale_jobs`) przy starcie workera oraz cyklicznie w tle.
  - Dodano obsługę **Graceful Shutdown** (`SIGINT` / `SIGTERM`) w `solver_worker.py` i `wfm_analytics_worker.py` zapewniającą bezpieczne dokończenie trwających obliczeń przed zatrzymaniem kontenera.
  - Rozbudowano telemetrię CP-SAT o klasyfikację wąskich gardeł (`_classify_bottleneck_reason`, `bottlenecks`, `telemetry`).
- **Nowe Testy Automatyczne**:
  - `backend/tests/test_monthly_hours.py` — testy jednostkowe i integracyjne wyliczania godzin przepracowanych i zaplanowanych w wybranym miesiącu.
  - `backend/tests/test_worker_reliability.py` — testy cyklu życia `WorkerJob`, mechanizmu `recover_stale_jobs`, graceful shutdown oraz klasyfikacji wąskich gardeł solvera.

### Zmieniono (Changed)
- **Refaktoryzacja Pure Domain Engines (`solver.py` i `wfm_prediction_service.py`)**:
  - Całkowicie odizolowano silniki obliczeniowe od sesji bazy danych (`SQLModel` / `Session`). `SolverService.solve()` oraz `WFMPredictionService` operują wyłącznie na bezstanowych kontraktach DTO, a cała orkiestracja I/O (pobranie encji z DB, budowa DTO, zapis `ShiftAuditLog` i `WorkerJob`) została przeniesiona do `solver_worker.py`, `wfm_analytics_worker.py` oraz `scheduler_service.py`.
- **Modularyzacja Modeli, Schematów i Zależności Backendu**:
  - Rozbito monolityczne pliki `models.py` i `schemas.py` na pakiety domenowe `backend/app/models/` oraz `backend/app/schemas/` (`base.py`, `tenant.py`, `users.py`, `scheduling.py`, `operations.py`, `pos_legacy.py`) z zachowaniem pełnej kompatybilności importów.
  - Rozdzielono `backend/requirements.txt` na modułową strukturę `backend/requirements/` (`base.txt`, `api.txt`, `worker.txt`) i zoptymalizowano `backend/Dockerfile` oraz `backend/Dockerfile.solver`.
  - Zaktualizowano `.aiignore` oraz `.cursorignore` o wykluczenia tymczasowo nieużywanych modułów POS/KDS, wygenerowanych mocków i starych migracji.
- **Przebudowa Diagramów i Dokumentacji Technicznej (`ARCHITECTURE.md`, `PUSH_ARCHITECTURE.md`)**:
  - Podzielono rozbudowany diagram ER na **3 czytelne diagramy domenowe** (Multi-Tenancy & Użytkownicy, Grafik & Audyt, Operacje & Workery), dodano bezpośrednie linki do pełnoekranowych wektorowych diagramów SVG (`mermaid.ink`) umożliwiających swobodne powiększanie (Zoom / Ctrl+Scroll) oraz rozwijane schematy ASCII i tabele relacji.

## [v2.2.3] - 2026-11-10

### Added
- **Architektura Mikroserwisowa Workerów oparta o RabbitMQ (AMQP)**:
  - Migracja brokera zadań z Redisa/ARQ na **RabbitMQ (`rabbitmq:3-management-alpine`)** z asynchronicznym klientem `aio-pika`.
  - Trwałe kolejki wiadomości (`durable=True`, `DeliveryMode.PERSISTENT`) z kontrolą przepływu `prefetch_count=1` (QoS) oraz ręcznym potwierdzaniem wykonania (`manual ACK`):
    - `wfm.solver.requests` – kolejka zadań optymalizacyjnych dla `solver-worker`.
    - `wfm.solver.results` – kolejka wyników optymalizacji grafiku.
    - `wfm.analytics.tasks` – kolejka zadań analitycznych i predykcyjnych dla `analytics-worker`.
  - Sub-sekundowa komunikacja RPC pomiędzy API a `solver-worker` z wykorzystaniem ekskluzywnej kolejki zwrotnej (`reply_to` + `correlation_id`).
  - Mapowanie portu panelu administracyjnego RabbitMQ Management (`127.0.0.1:15672:15672`) w `docker-compose.yml` oraz `Jenkinsfile` umożliwiające bezpośredni dostęp przez tunel SSH (`ssh -L 15672:localhost:15672`).
- **Bezstanowy Mikroserwis Obliczeniowy `solver-worker` (`backend/Dockerfile.solver`)**:
  - Pełna izolacja silnika OR-Tools CP-SAT od bazy danych SQL i modeli ORM (kontrakt *Pure-Compute*: `JSON-In -> OR-Tools CP-SAT -> JSON-Out`).
  - Dedykowany, lekki obraz kontenera `Dockerfile.solver` zawierający wyłącznie zależności obliczeniowe (`ortools`, `aio-pika`, `pydantic`), pozwalający na niezależny deployment oraz horyzontalne skalowanie (`docker compose up --scale solver-worker=3`).
- **Dedykowany `analytics-worker` i Predykcja Popytu WFM (`WfmPredictionService`)**:
  - Wydzielony proces workera analitycznego (`app.workers.wfm_analytics_worker`) realizujący prognozy obłożenia (`WfmPrediction`), kalkulacje kosztów pracy oraz cykliczne zadania analityczne w tle.
  - Modele i widoki raportu wyjaśniającego decyzje optymalizatora (`SolverExplanation`) oraz symulatora kosztów pracy na żywo (*Live Labor Cost*).
- **Nowa Historia Zmian Grafiku (`ShiftAuditLog`) oparta o Sloty (`date` + `shift_def_id`)**:
  - Rozbudowa modelu `ShiftAuditLog` oraz migracja Alembic (`20261110_shiftauditlog_details.py`) o pola migawkowe: `shift_name_snapshot`, `role_name_snapshot`, `target_user_name`, `actor_name` oraz czytelne podsumowanie `summary`.
  - Zachowanie pełnej historii slotu po usunięciu przypisania pracownika (`schedule_id` jako `Optional[UUID]` z `ondelete="SET NULL"`).
  - Zastąpienie pojedynczych wpisów zmiany flagi `is_published: false -> true` jednym zbiorczym wpisem publikacji tygodnia (`action="WEEK_PUBLISHED"`, `summary="Opublikowano grafik na tydzień ..."`).
  - Odpytywanie historii po slocie (`date` + `shift_def_id` lub `slot:YYYY-MM-DD:shift_def_id`) oraz dla całego tygodnia (`start_date` – `end_date`) z automatycznym odfiltrowaniem historycznego szumu `is_published`.
  - Nowy interfejs historii zmian we frontendzie Flutter (`scheduler_tab.dart`, `schedule_viewer.dart`):
    - Ikona zegara historii w prawym górnym rogu każdego slotu zmiany otwierająca okno **„Historia zmiany ({Data} – {Nazwa zmiany})”**.
    - Przycisk **„Historia zmian tygodnia”** nad siatką grafiku prezentujący chronologiczny rejestr wszystkich operacji z danego tygodnia.
    - Kolorystyczne oznaczenia akcji: `PRZYPISANIE` (zielony), `USUNIĘCIE` (czerwony), `WYMIANA` (fioletowy), `ODDANIE` (indygo), `PUBLIKACJA` (morski).

### Changed
- **Wygaszenie modułu POS/KDS we frontendzie**:
  - Domyślne wyłączenie modułu POS/KDS (`posEnabled = false`) w `module_provider.dart`, ukrycie tras i zakładek POS/KDS w panelach managera i pracownika oraz dodanie plików `.cursorignore` i `.aiignore`.

## [v2.2.2] - 2026-10-23

### Added
- **Strukturalne logowanie kluczowych zdarzeń biznesowych i audyt anomalii**:
  - Wyciszenie rutynowych, bezstanowych zapytań `GET 200` (polling powiadomień, pobieranie braków obecności) do poziomu `DEBUG`, aby na domyślnym poziomie `INFO` w panelu Superadmina eksponować wyłącznie istotne operacje biznesowe.
  - Dedykowane tagi zdarzeń i anomalii w logach backendu:
    - `[AUTH]` oraz `[AUTH ANOMALY]`: logowanie sukcesów autoryzacji, prób użycia błędnego hasła, wylogowań, prób logowania na zablokowane/dezaktywowane konta oraz do lokali w trybie serwisowym.
    - `[ATTENDANCE]` oraz `[ATTENDANCE ANOMALY]`: rejestracja wejść/wyjść, zgłoszenia nieobecności z powodem, zatwierdzanie/odrzucanie obecności przez managera, wykrywanie prób rejestracji w przyszłości, duplikatów oraz blokad z powodu niewykonanych checklist zamknięcia.
    - `[SWAP]` oraz `[SWAP ANOMALY]`: wystawianie zmian na giełdę, bezpośrednie wymiany A <-> B, przejmowanie ofert, anulowania oraz wykrywanie kolizji grafiku (>30 min) i braków ról.
    - `[LEAVE]` oraz `[LEAVE ANOMALY]`: składanie wniosków urlopowych, anulowania, rozpatrywanie przez managera oraz wykrywanie nakładających się terminów.
    - `[SCHEDULE]` oraz `[SCHEDULE ANOMALY]`: zapis partii grafików, publikacja harmonogramu z liczbą powiadomień oraz ręczne zmiany przypisań i usuwanie zmian.
    - `[USER]` oraz `[USER ANOMALY]`: tworzenie pracowników, modyfikacja danych, zmiany ról i alerty o dezaktywacji kont.
    - `[AVAILABILITY]`: rejestrowanie przesłania dyspozycyjności na grafik przez pracowników z liczbą zadeklarowanych slotów.
    - `[PUSH]`, `[PUSH WARNING]` oraz `[PUSH ANOMALY]`: rejestracja i wyrejestrowanie tokenów FCM, monitorowanie wysyłki powiadomień push do urządzeń, ostrzeżenia o braku zarejestrowanych urządzeń/tokenów pracownika oraz błędy Firebase.
    - `[GCAL]` oraz `[GCAL ANOMALY]`: łączenie i odłączanie Kalendarza Google, odświeżanie tokenów OAuth, podsumowania synchronizacji partii grafików i diagnoza problemów (np. wygasła sesja bez refresh_token).
    - `[CONFIG]` oraz `[CONFIG ANOMALY]`: audyt zmian parametrów lokalu i godzin otwarcia przez managerów restauracji.
- **Szczegółowa telemetria Solver Workera (OR-Tools CP-SAT) i Root Cause Analysis**:
  - Tagi `[SOLVER WORKER]`, `[SOLVER WORKER DEFICIT]`, `[SOLVER WORKER DEFICIT CAUSE]`, `[SOLVER WORKER STATS]`, `[SOLVER WORKER REST VIOLATION]` oraz `[SOLVER WORKER ANOMALY]`.
  - Rejestrowanie parametrów wejściowych (liczba pracowników, zdefiniowanych zmian, ról, dni i łączna liczba wymaganych slotów).
  - Precyzyjny pomiar czasu obliczeń w sekundach (`solve_duration`), liczba zmiennych i składników funkcji celu oraz status solvera (`OPTIMAL`, `FEASIBLE`, `INFEASIBLE`).
  - **Analiza przyczyn braków kadrowych (Root Cause Analysis)**: dla każdego deficytu kadrowego solver analizuje każdego kandydata z wymaganą rolą i loguje przyczynę nieobsadzenia (brak pracowników z daną rolą w lokalu, zajętość na innej zmianie w tym dniu, zadeklarowana niedostępność UNAVAILABLE/UNKNOWN lub optymalizacja innych kryteriów).
  - **Podsumowanie przydziału godzin per pracownik**: zestawienie liczby nowych zmian, wygenerowanych godzin, sumy miesiąca (MTD + nowe) względem miesięcznego limitu godzin (`target_hours_per_month`) i limitu zmian (`target_shifts_per_month`), co natychmiast wyjaśnia decyzje optymalizacyjne solvera.
  - Szczegółowe logowanie każdego deficytu kadrowego (data, zmiana, rola, brakująca liczba pracowników) oraz naruszeń 11-godzinnego dobowego odpoczynku (clopening).
- **Wizualne badge i szybkie filtry w panelu Superadmina**:
  - Dedykowane filtry szybkiego wyboru w nagłówku logów: `Wszystkie zdarzenia`, `ANOMALIE`, `SOLVER WORKER`, `DEFICYTY`, `LOGOWANIA (AUTH)`, `OBECNOŚĆ`, `DYSPOZYCYJNOŚĆ`, `WYMIANA ZMIAN`, `URLOPY`, `GRAFIK`, `POWIADOMIENIA (PUSH)`, `GOOGLE CALENDAR`, `KONFIGURACJA`.
  - Wizualne kolorystyczne badge w kafelkach logów (`ANOMALIA`, `BRAKI KADROWE`, `11H ODPOCZYNEK`, `SOLVER`, `AUTH`, `OBECNOŚĆ`, `DYSPOZYCYJNOŚĆ`, `WYMIANA`, `URLOP`, `GRAFIK`, `UŻYTKOWNIK`, `PUSH`, `GCAL`, `KONFIG`).
  - Specjalne akcentowanie (czerwone obramowanie i delikatne tło) dla wpisów reprezentujących wykryte anomalie i naruszenia prawa pracy.

## [v2.2.1] - 2026-10-22

### Added
- **Podgląd i filtrowanie logów systemowych w panelu Superadmina**:
  - Dedykowana zakładka „Logi systemowe” w panelu Superadmina z możliwością filtrowania logów per restauracja (tenant) oraz po poziomie logowania (`INFO`, `WARNING`, `ERROR`, `CRITICAL`, `DEBUG`).
  - Wyszukiwarka tekstowa, rozwijanie wieloliniowych tracebacków z możliwością kopiowania do schowka oraz przycisk czyszczenia logów.
  - Skrót „Logi” bezpośrednio na liście restauracji umożliwiający natychmiastowe przejście do logów danego lokalu.
  - Backendowy serwis `LogService` z mechanizmem `TenantLogFilter` wstrzykującym identyfikator restauracji `[tenant:X]` do każdego rekordu logów oraz rejestracją zapytań HTTP middleware.
  - Bezpieczne endpointy API `GET /sysadmin/logs` oraz `DELETE /sysadmin/logs` dostępne wyłącznie dla superadministratorów.

### Fixed
- **Zgodność z trybem stron pamięci 16 KB (Android 15+)**:
  - Aktualizacja CameraX do wersji `1.4.1` oraz wdrożenie Google Play Services unbundled ML Kit Barcode Scanning (`dev.steenbakker.mobile_scanner.useUnbundled=true`) eliminujące biblioteki natywne skompilowane z rozmiarem stron 4 KB.
- **Optymalizacje pipeline'u CI/CD i bazy danych**:
  - Zabezpieczenie `pg_dump` limitem czasowym oraz automatyczne zwalnianie transakcji `idle in transaction` blokujących migracje Alembic.
  - Zapewnienie buforowania logów w trybie unbuffered dla kontenerów backendowych.

## [v2.2.0] - 2026-10-20

### Added
- **Moduły operacyjne WFM i rozszerzenia konfiguracji**:
  - Opcjonalny moduł zamknięcia dnia (`enable_daily_closeout`) w konfiguracji lokalu.
  - Warunkowe ukrywanie kafelka puli napiwków (Tip Pooling) na pulpicie, gdy moduł jest wyłączony w lokalu.
  - Konfigurowalny wymóg wykonania checklisty (`require_checklists_for_attendance`) przy rejestracji zakończenia czasu pracy (check-out).
  - Bezpośrednie prośby o wymianę zmian (A <-> B) wyświetlane priorytetowo na ekranie głównym (Home) u zaangażowanych pracowników oraz managera.
  - Moduły operacyjne: checklisty otwarcia/zamknięcia, rejestry i alerty HACCP, ewidencja płacowa (payroll) z maskowaniem danych wrażliwych oraz ogłoszenia zespołowe.
- **Web Push Notifications (FCM & PWA)**:
  - Dedykowany Service Worker Firebase dla przeglądarek (`frontend/web/firebase-messaging-sw.js`) z obsługą komunikatów w tle (`onBackgroundMessage`), systemowymi notyfikacjami oraz akcją powrotu do aplikacji (`notificationclick`).
  - Obsługa parametru `FCM_VAPID_KEY` w aplikacji Flutter (`PushService.vapidKey`).
  - Wieloplatformowa obsługa powiadomień w trybie pierwszoplanowym (Foreground) z podwójną sygnalizacją: natywnym powiadomieniem przeglądarki (HTML5 Notification API za pośrednictwem `package:web`) oraz widocznym banerem `MaterialBanner` (`ScaffoldMessenger`).
  - Interaktywny panel statusu i żądania uprawnień powiadomień w oknie dialogowym `NotificationBell`, spełniający wymóg bezpośredniego gestu użytkownika w przeglądarkach Safari iOS PWA oraz Chrome.
  - Optymalizacja konfiguracji PWA dla urządzeń Apple iOS: meta-tagi `apple-mobile-web-app-capable`, `apple-mobile-web-app-status-bar-style` oraz `apple-touch-icon`.
  - Konfiguracja reguł buforowania Nginx: wyłączenie pamięci podręcznej dla `/firebase-messaging-sw.js` oraz `/flutter_service_worker.js`.
- **Ujednolicona Obsługa Błędów Sieciowych i Walidacja Haseł**:
  - Moduł `ApiErrorHandler` oraz klasa `FriendlyDioException` w aplikacji Flutter tłumaczące kody statusu HTTP, listy błędów walidacji Pydantic 422 i wyjątki sieciowe na komunikaty w języku polskim.
  - Ujednolicona polityka silnych haseł: minimum 8 znaków, co najmniej jedna wielka litera oraz co najmniej jedna cyfra.
  - Walidacja reguł haseł po stronie formularzy frontendowych (`ApiErrorHandler.validatePassword`) oraz w schematach Pydantic backendu (`PasswordChangeRequest`, `ManagerCreateRequest`).

### Changed
- **Interfejs Użytkownika SaaS**:
  - Odświeżenie wyglądu pulpitów na nowoczesny interfejs kartowy SaaS z responsywnym bocznym paskiem nawigacyjnym (desktop hover sidebar) oraz obsługą preferencji zapamiętywania logowania (Remember Me).
  - Skrócenie identyfikatorów rewizji Alembic do 32 znaków oraz wprowadzenie testów integralności grafu migracji.

## [v2.1.2] - 2026-10-15

### Added
- **Trwała synchronizacja Google Calendar w przeglądarkach (Web)**:
  - Wdrożenie procedury pobierania jednorazowego kodu autoryzacyjnego serwera (`serverAuthCode`) w środowisku przeglądarkowym i wymiana na trwały token odświeżający (`offline refresh token`).
  - Automatyczne wznawianie wygasłych sesji synchronizacji grafików bez konieczności ponownego logowania przez użytkownika.

## [v2.1.1] - 2026-10-15

### Fixed
- **Google Calendar Token Expiration & Re-auth**:
  - `get_google_calendar_status` weryfikuje faktyczną ważność i możliwość odświeżenia tokena Google; w przypadku wygaśnięcia zwraca stan braku połączenia z informacją o konieczności ponownej autoryzacji.
  - `sync_user_schedules` sprawdza ważność tokena przed rozpoczęciem synchronizacji i zwraca czytelne komunikaty o błędach w języku polskim.
  - Okno dialogowe Google Calendar w panelu pracownika poprawnie wyświetla stan wygaśnięcia sesji i umożliwia ponowne połączenie.
  - W procedurze `publish_schedule` synchronizacja kalendarza Google jest zlecana dla wszystkich pracowników posiadających opublikowane zmiany w danym tygodniu (w tym przy ponownej publikacji).

## [v2.1.0] - 2026-10-15

### Added
- **Wielodostępność i Panel Superadmina**:
  - Wprowadzenie architektury Multi-Tenancy: model lokalu `Tenant` / `RestaurantConfig` z unikalnym identyfikatorem logowania (`slug`).
  - Pełna separacja zasobów bazodanowych za pomocą kolumny `tenant_id` i zależności `require_tenant`.
  - Tryb Dual-Login: logowanie globalnym adresem `email` LUB parą `username` + `Login ID` (slug).
  - Panel Superadmina pod ścieżką `/#/superadmin` do rejestracji restauracji, podglądu użytkowników i zarządzania kontami menedżerów.
- **Zarządzanie Zmianami i Grafikami**:
  - Bezpośrednia wymiana zmian (Direct Shift Swap) z poziomu widoku całego zespołu wraz z weryfikacją kolizji czasowych i ról.
  - Tryb szkicu grafiku (Draft Schedules: wygeneruj -> zapisz szkic -> opublikuj).
  - Rejestr audytu operacji na zmianach (Shift Audit Log).
  - Ostrzeżenia o naruszeniu 11-godzinnego odpoczynku dobowego w solverze grafików.

### Fixed
- Dostosowanie dialektu PostgreSQL do SQLAlchemy 2.x (`psycopg[binary]`) i normalizacja schematu połączeń.
- Rozwiązanie problemów ze strefami czasowymi w testach backendowych.

## [v2.0.0] - 2026-10-10

### Added
- **Multi-Tenant Architecture & Superadmin Panel**:
  - Fundamenty architektury wielodostępnej w modelach bazy danych i tokenach JWT.
  - Pierwsza wersja dedykowanego panelu Superadmina do obsługi wielu lokali gastronomicznych.
  - Izolacja danych operacyjnych (role, definicje zmian, pracownicy, grafiki, obecności).

### Security
- Migracja mechanizmów weryfikacji tokenów JWT do biblioteki PyJWT.
- Walidacja uprawnień administracyjnych na poziomie globalnym.

## [v1.7.3] - 2026-09-24

### Fixed
- **Google Calendar Conflict Handling**:
  - Obsługa tworzenia wydarzeń za pomocą żądania POST z automatycznym fallbackiem na PUT (aktualizacja) w przypadku napotkania błędu konfliktu HTTP 409.

## [v1.7.2] - 2026-09-24

### Added
- **Prezentacja i synchronizacja kalendarza**:
  - Dołączanie nazwy restauracji do tytułów wydarzeń tworzonych w Kalendarzu Google.
  - Automatyczna synchronizacja kalendarza w momencie przejęcia lub ponownego przypisania zmiany na giełdzie zmian.

## [v1.7.1] - 2026-09-24

### Fixed
- Usprawnienia automatycznej i ręcznej synchronizacji grafików z Kalendarzem Google.

## [v1.7.0] - 2026-09-24

### Added
- **Google Calendar Integration**:
  - Automatyczna i ręczna synchronizacja opublikowanych zmian pracowniczych z Kalendarzem Google.
  - Bezpieczne łączenie tokenów dostępowych OAuth 2.0 i szyfrowanie kluczy w bazie danych za pomocą biblioteki `cryptography` (Fernet).

## [v1.6.7] - 2026-09-23

### Fixed
- Precyzyjne wyodrębnianie szczegółowych komunikatów o błędach Google OAuth z odpowiedzi biblioteki Dio we frontendzie.

## [v1.6.6] - 2026-09-23

### Added
- Dynamiczne wstrzykiwanie zmiennych `APP_VERSION` oraz `BUILD_DATE` podczas kompilacji produkcyjnej Flutter Web w pipeline Jenkins.
- Prezentacja numeru wersji i daty budowy na ekranie logowania.
- Obsługa dat ze świadomością stref czasowych (timezone-aware datetimes) oraz widok harmonogramu zespołu dla pracowników.

## [v1.6.5] - 2026-07-25

### Added
- **POS v2 & KDS Offline-First**:
  - Nowy backend POS v2 z mechanizmem synchronizacji offline-first dla tabletów kuchennych KDS.
  - Silnik Pacing Engine synchronizujący czasy przygotowania poszczególnych dań w kursach.
  - Globalny tryb serwisowy (Kill Switch / Maintenance Mode) blokujący logowanie do aplikacji.

### Fixed
- Poprawka wartości domyślnej typu boolean w migracji PostgreSQL (użycie `true` zamiast `1`).

## [v1.6.4] - 2026-03-25

### Added
- Przełącznik aktywacji modułu POS w konfiguracji restauracji.
- Schematy bazy danych dla modułów POS i KDS (stoliki, strefy sali, menu dań, modyfikatory i zamówienia kuchenne).

### Fixed
- Konfiguracja Nginx: dodanie brakującego proxy dla ścieżki `/kitchen` zapobiegające zwracaniu odpowiedzi HTML zamiast JSON.
- Obsługa pustych lub niepoprawnych danych godzin otwarcia lokalu podczas zapisu konfiguracji.

## [v1.6.3] - 2026-03-02

### Added
- Rozdzielenie okna przypisywania pracowników w grafiku na edytowalny stan UNAVAILABLE oraz zablokowany stan ALREADY_SCHEDULED.

## [v1.6.2] - 2026-03-02

### Fixed
- Usunięcie rozbieżności w sugerowaniu zastępstw przy oddawaniu zmian na giełdzie.
- Ustawienie domyślnego fallbacku solvera grafików na status UNKNOWN.

## [v1.6.1] - 2026-03-02

### Added
- Automatyczne tworzenie kopii zapasowych bazy danych (`pg_dump`) w Jenkinsie przed wdrożeniem nowych kontenerów.
- Migracja zarządzania stanem frontendu na Riverpod.
- Wdrożenie zaawansowanego algorytmu harmonogramowania Google OR-Tools CP-SAT.
- Konfiguracja środowiska budowania aplikacji Android.

## [v1.6.0] - 2026-02-25

### Added
- Statyczne podstrony `/privacy` i `/about` na potrzeby weryfikacji aplikacji w Google OAuth.
- Odświeżenie wyglądu zakładek `SchedulerWrapperTab` oraz `AttendanceApprovalTab`.

## [v1.5.4] - 2026-02-25

### Fixed
- Otwieranie linków do polityki prywatności w nowej karcie przeglądarki w celu uniknięcia pobierania pliku HTML na platformie Web.
- Poprawka aliasów ścieżek statycznych w konfiguracji Nginx.

## [v1.5.3] - 2026-02-24

### Security
- Utwardzenie bezpieczeństwa backendu: pobieranie sekretów JWT ze środowiska, restrykcyjna biała lista CORS, polityka złożoności haseł, hashowanie kodów PIN managera, obsługa tokenów odświeżających.

### Added
- Moduł wniosków urlopowych pracownika z weryfikacją dostępności po stronie managera.
- Przepisywanie testów integracyjnych na asynchroniczne fixtures `pytest`.

## [v1.5.2] - 2026-02-23

### Added
- Inicjalizacja usług Firebase oraz Firebase Crashlytics.
- Utworzenie wieloplatformowych zestawów ikon i brandingu Planista dla platform Android oraz iOS.

## [v1.5.1] - 2026-02-20

### Added
- Widget siatki dostępności (`AvailabilityGrid`) umożliwiający pracownikom intuicyjne deklarowanie dyspozycyjności na poszczególne dni i zmiany.
- Zakładki managera do podglądu dyspozycyjności całego zespołu oraz giełdy oddawania zmian.

## [v1.5.0] - 2026-02-18

### Added
- Moduł zatwierdzania obecności przez managera z możliwością ręcznego wprowadzania wpisów i eksportem do formatu PDF.
- Nowy zestaw testów integracyjnych API uwierzytelniania i harmonogramowania.

### Fixed
- Solver grafików: uwzględnianie pracowników posiadających status dyspozycyjności `AVAILABLE`.

## [v1.4.2] - 2026-02-14

### Added
- Obsługa konfiguracji adresu serwera za pomocą kodu QR (`ConfigService`) oraz wprowadzania ręcznego.
- Integracja ze statystykami Google Analytics.
- Wstępna konfiguracja Gradle dla aplikacji mobilnej Android.

## [v1.4.1] - 2026-02-13

### Added
- Zarządzanie personelem — interfejsy API i widoki managera do przeglądania statystyk, godzin oraz edycji danych pracowników.

## [v1.4.0] - 2026-02-12

### Added
- Panel statystyk obsady w generatorze grafiku.
- Eksport zestawień czasu pracy do formatu PDF.
- Automatyczne dopasowywanie kolorów dla stanowisk pracowniczych.

### Fixed
- Rozwiązanie problemów z wtyczkami przeglądarkowymi Flutter poprzez czyszczenie środowiska (`flutter clean`) w potoku CI/CD.
- Wymuszenie unieważniania pamięci podręcznej przeglądarek (`cache busting`) dla pliku `flutter_bootstrap.js`.

## [v1.3.1] - 2026-02-10

### Fixed
- Wsteczna kompatybilność weryfikacji haseł zahashowanych za pomocą bcrypt dla istniejących kont na produkcji.
- Poprawki w testach jednostkowych dotyczące przejścia z adresu e-mail na nazwę użytkownika (`username`).

## [v1.3.0] - 2026-02-10

### Added
- Wprowadzenie pola `username` w tabeli użytkowników z zachowaniem opcjonalności adresu `email`.
- Wydłużenie okresu ważności tokenów dostępowych JWT do 24 godzin.
- Wdrożenie automatycznych migracji Alembic przy uruchamianiu kontenera bazy danych.

## [v1.2.0] - 2026-02-09

### Added
- RestoPlan V2 — system ewidencji czasu pracy (rejestracja wejść i wyjść pracowników).
- Widok dostępności zespołu dla managera i podział aplikacji na zakładki funkcyjne.

## [v1.0.4] - 2026-02-08

### Fixed
- Pętla oczekiwania na rozwiązywanie nazw DNS dla kontenera backendu przed załadowaniem konfiguracji Nginx.

## [v1.0.3] - 2026-02-08

### Changed
- Usprawnienie procedury wdrażania kontenera Nginx w potoku Jenkins przy użyciu poleceń `docker run -d` oraz `docker exec`.

## [v1.0.2] - 2026-02-08

### Added
- Podstawowe pulpity pracownika i managera z obsługą logowania, tygodniowym grafikiem, zgłaszaniem dyspozycji i rejestracją obecności.

## [v1.0] - 2026-02-06

### Added
- Pierwsza wersja produkcyjna aplikacji: backend FastAPI z bazą SQLite/PostgreSQL, interfejs Flutter Web, integracja Nginx oraz potok wdrażania CI/CD.

## [v0.1] - 2026-02-03

### Added
- Początkowa implementacja aplikacji PlannerV2: silnik harmonogramowania, zarządzanie personelem oraz rozdzielenie etapów wdrażania środowisk DEV i PRODUCTION w Jenkinsfile.
