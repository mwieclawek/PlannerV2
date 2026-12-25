# Plan Testów

## Testy Automatyczne

### Backend (pytest)

```bash
cd backend
python -m pytest tests/ -v
```

Raport JUnit (dla Jenkins):
```bash
python -m pytest tests/ -v --junitxml=test-results/backend.xml
```

### Struktura Testów Backendowych

```
backend/tests/
├── conftest.py                    # Fixtures: client, session, auth_headers, employee_headers
├── test_alembic_migrations.py     # Integralność bazy: długość ID rewizji (<=32), spójność grafu migracji
├── test_api.py                    # Podstawowe testy API (rejestracja, login, CRUD)
├── test_auth_unit.py              # Testy jednostkowe: hash, verify, JWT, multi-tenant auth, walidacja haseł
├── test_employee.py               # Endpointy employee: dostępność, grafik, autoryzacja
├── test_manager_edge_cases.py     # Edge cases: role, zmiany z przypisanymi rolami, RBAC
├── test_manager_attendance.py     # Obecności: CRUD, filtrowanie, zatwierdzanie
├── test_manager_dashboard.py      # Dashboard: dashboard-home, statystyki
├── test_manager_users.py          # Zarządzanie użytkownikami: email, tworzenie, update
├── test_superadmin.py             # Testy panelu Superadmina, izolacji Tenantów, logów systemowych i RBAC
├── test_security_hardening.py     # Utwardzenie bezpieczeństwa: token_version, brak tokenów w odpowiedziach, ochrona eskalacji ról
├── test_hardening_and_features.py # Hardening produkcji (export-ticket, rate limit, ENABLE_POS_MODULE, CSV), email-only login, PDF grafiku, deadline i przypomnienia
├── test_production_hardening_fixes.py # Real IP/Nginx, maskowanie i czyszczenie FCM, deduplikacja OVER_TARGET_WARNING, cache WFM, leniwy import solvera, kontrakty Dockerfile/Jenkinsfile
├── test_employee_preferences.py   # Preferencje pracownika, Google Calendar, szablon Pon-Nd, powiadomienia per kategoria
├── test_employee_preferences_edge_cases.py # Edge cases preferencji, 7 kategorii powiadomień i spójności auto-składania szablonu
├── test_solver_preferences_edge_cases.py # Edge cases solvera: zgoda na dłuższe zmiany, kolejność ról, fallback szablonu, round-trip JSON
├── test_sprint_2026_10_20.py      # Moduł zamknięcia dnia, wymóg checklisty, ukrywanie tip poolingu
├── test_user_update.py            # Aktualizacja użytkownika: dane, cele, is_active
├── test_scheduler_unit.py         # Scheduler: generowanie, batch save, publish
├── test_solver_unit.py            # Solver CP-SAT: constraints, preferencje, warnings
├── test_solver_edge_cases.py      # Solver edge cases
├── test_pdf_export.py             # Eksport PDF obecności
├── test_sprint_features.py        # Testy sprint features
├── test_sprint_features_full.py   # Pełne testy sprint features
├── test_bug_reproduction.py       # Reprodukcja zgłoszonych bugów
├── test_kds.py                    # KDS: monotonic sync, pacing engine, anti-ghosting
└── test_kds_api.py                # KDS: integracja endpoint /pos/v2/kds/sync
```

### Pokrycie Testów Backendowych

| Moduł | Plik testowy | Zakres |
|-------|-------------|--------|
| Migracje | `test_alembic_migrations.py` | Integralność grafu Alembic, weryfikacja długości nazw rewizji (<= 32 znaki), ciągłość down_revision |
| Auth | `test_auth_unit.py` | Hashowanie haseł, weryfikacja, tworzenie/walidacja JWT, logowanie wyłącznie e-mailem, walidacja siły haseł |
| API (podstawy) | `test_api.py` | Rejestracja, login, CRUD ról/zmian, generowanie grafiku |
| Employee | `test_employee.py` | Dostępność, grafik, autoryzacja |
| Manager (RBAC) | `test_manager_edge_cases.py` | Edge cases ról/zmian, kontrola dostępu, powiązanie zmian z rolami |
| Manager (Attendance) | `test_manager_attendance.py` | Obecności CRUD, filtry, zatwierdzanie/odrzucanie |
| Manager (Dashboard) | `test_manager_dashboard.py` | Dashboard home, statystyki |
| Manager (Users) | `test_manager_users.py` | Tworzenie użytkowników, dodawanie/edycja adresu email |
| Superadmin & Logi | `test_superadmin.py` | Rola SUPERADMIN, tworzenie Tenantów (slug), globalny dashboard, reset haseł managerów, ochrona 401/403 endpointów logów, filtrowanie per tenant/poziom logowania, czyszczenie pliku |
| Bezpieczeństwo | `test_security_hardening.py` | Blokada eskalacji ról przy aktualizacji, czyszczenie tokenów FCM przy dezaktywacji |
| Opcje Lokalu | `test_sprint_2026_10_20.py` | Przełącznik zamknięcia dnia (`enable_daily_closeout`), wymóg checklisty (`require_checklists_for_attendance`), tip pooling |
| User Update | `test_user_update.py` | Edycja użytkownika, cele godzinowe, is_active |
| Scheduler | `test_scheduler_unit.py` | Generowanie, batch save, publikacja, ręczne przypisania |
| Solver | `test_solver_unit.py` | CP-SAT: puste dane, brak wymagań, niedostępność, preferencje, dopasowanie ról, ostrzeżenia |
| Solver Edge | `test_solver_edge_cases.py` | Przypadki brzegowe solvera |
| PDF | `test_pdf_export.py` | Eksport PDF obecności |
| KDS Sync | `test_kds.py` | Monotoniczny sync batch: walidacja wag stanów, anti-ghosting VOIDED, audit log KDSEventLog |
| KDS Pacing | `test_kds.py` | Anchor-based pacing: obliczanie delay_start_sec per-kurs |
| KDS API | `test_kds_api.py` | Integracja POST /pos/v2/kds/sync: izolowana baza SQLite, JWT auth, pełny przepływ sync |
| Sprint & Audit Log | `test_sprint_new_features.py` | Historia zmian grafiku oparta o sloty (`ASSIGNED`, `UNASSIGNED`, `SWAPPED`, `WEEK_PUBLISHED`), zachowanie historii po usunięciu zmiany (`ondelete=SET NULL`), brak szumu `is_published` |
| WFM Prediction | `test_wfm_prediction_service.py` | Prognozy obłożenia WFM (`WfmPrediction`), zadania `analytics-worker` |
| WFM Ops Modules | `test_wfm_ops_modules.py` | Checklisty operacyjne, HACCP, payroll, ogłoszenia zespołowe |
| Google Calendar | `test_google_calendar_sync.py`, `test_google_calendar_triggers.py` | Synchronizacja OAuth 2.0, automatyczne wyzwalacze przy publikacji i wymianie zmian |
| Multi-Tenant & Sysadmin | `test_multi_tenant.py`, `test_sysadmin.py`, `test_superadmin_security.py` | Pełna izolacja tenantów, zarządzanie restauracjami, bezpieczeństwo logów |
| Godziny Miesięczne | `test_monthly_hours.py` | Wyliczanie godzin przepracowanych (`Attendance`) i zaplanowanych (`Schedule`) w wybranym miesiącu dla zespołu i pracownika |
| Niezawodność Workerów & Pure Engines | `test_worker_reliability.py` | Kontrakty DTO (`SolverInputDTO`/`SolverResultDTO`), cykl życia `WorkerJob`, `recover_stale_jobs`, graceful shutdown, klasyfikacja wąskich gardeł, samoleczenie `pandas`, testy kontraktów `requirements/` |
| Scenariusze Solvera & Rotacja Ról | `test_solver_logic_scenarios.py` | 17 przypadków: miękkie progresywne limity godzinowe, przełomy miesięcy, idempotentność MTD, 3-fazowa rotacja ról (Chi-kwadrat 1D epigraph, pamięć MTD, FT vs PT, cross-shift, granice tygodni, JSON round-trip), zgoda `prefer_longer_shifts`, opt-in `prefer_role_order` |
| Inspektor Bazy Danych (Superadmin) | `test_sysadmin.py` | Metadane tabel, `resolve_fks`, maskowanie `[REDACTED]`, filtry/sortowanie/walidacja białych list, blokada 403 |
| Hardening, PDF Grafiku & Deadline | `test_hardening_and_features.py` | `token_version`, `POST /manager/export-ticket`, `ENABLE_POS_MODULE=false`, neutralizacja CSV Formula Injection, walidacja tenanta w `update_availability`, email-only login, eksport PDF grafiku (`GET /manager/schedules/export/pdf`), status i przypomnienia dyspozycyjności |
| Preferencje Pracownika & Szablon | `test_employee_preferences.py`, `test_employee_preferences_edge_cases.py` | Walidacja granic preferencji, odporność kolejności ról, `max_shift_duration_hours`, renderowanie Google Calendar (polskie presety, `Na zmianie:`, przypomnienia), CRUD szablonu Pon-Nd i statusy urlopów, 7 kategorii powiadomień oraz pełna spójność trybu auto-składania między pracownikiem, managerem, przypomnieniami i solverem |
| Solver - Preferencje & Edge Cases | `test_solver_preferences_edge_cases.py` | 21 testów: limit najdłuższej zmiany (+/- 1 min), zmiany nocne, zespół mieszany, kolizje >30 min/enveloped, odpoczynek 11h, kaskada 3 ról, nieaktualne ID ról, bottleneck > priorytet, przełom miesięcy, fallback szablonu E2E, puste wejścia, `applicable_days`, cap 150%, kompatybilność wsteczna JSON |
| Hardening Produkcji & Optymalizacje RAM | `test_production_hardening_fixes.py` | `get_client_ip` (publiczny IP za prywatnym proxy), dyrektywy real-IP/`2m`/`worker_processes 1` w Nginx, maskowanie i usuwanie martwych tokenów FCM (`UnregisteredError`, `ThirdPartyAuthError`, `InvalidArgumentError`), deduplikacja `OVER_TARGET_WARNING`, `USE_ASYNC_ANALYTICS_WORKER` + TTL cache WFM, leniwy import `ortools`/`pandas` (weryfikacja w podprocesie), kontrakty odchudzonych `requirements/`, multi-stage `Dockerfile`, `.dockerignore` oraz `Jenkinsfile` (**373 passed, 13 skipped POS**) |

### Frontend (flutter test)

```bash
cd frontend
flutter test
```

### Struktura Testów Frontendowych

```
frontend/test/
├── api_error_handler_test.dart    # Testy ApiErrorHandler (walidacja haseł, mapowanie błędów Dio, Pydantic)
├── availability_grid_test.dart    # Wielotygodniowy bufor draftów, podwójny zapis, auto-fill szablonu, statusy urlopów i Odrzuć
├── employee_settings_test.dart    # EmployeeSettingsScreen: presety GCal, kolejność ról, 3 tryby szablonu Pon-Nd, siatka 3-stanowa, MyScheduleScreen
├── router_splash_test.dart        # Start PWA (/splash), przekierowanie do /login i odporność na 401/FCM
├── session_401_and_push_test.dart # Zatrzymanie pollingu po 401, POST /devices/unregister bez tokenu w URL, czyszczenie sesji i onSessionExpired (56 passed)
├── web_push_test.dart             # Testy WebNotificationHelper, PushService i VAPID
├── home_tab_test.dart             # Testy widoku domowego managera
├── my_schedule_test.dart          # Testy widoku grafiku pracownika (w tym widok całego zespołu)
├── team_tab_test.dart             # Testy zarządzania zespołem (dodawanie pracownika, dialog)
├── leave_requests_test.dart       # Testy obsługi wniosków urlopowych
├── requirements_test.dart         # Testy modeli wymagań kadrowych
└── widget_test.dart               # Testy modeli danych i parsowania JSON
```

---

## Testy Manualne

### Scenariusz 1: Logowanie i Zarządzanie Kontem
- [x] Zaloguj się jako manager (wyłącznie przez e-mail i hasło, bez kodu lokalu).
- [x] Utwórz konto pracownika (zakładka Zespół -> +, wymagany unikalny e-mail, automatyczny `username`).
- [x] Dodaj i wyedytuj adres email pracownika.
- [x] Przypisz pracownikowi rolę.
- [x] Zaloguj się jako pracownik (wyłącznie przez przypisany e-mail).
- [x] Dezaktywuj konto pracownika (jako manager).
- [x] Sprawdź że dezaktywowany pracownik nie może się zalogować.

### Scenariusz 2: Konfiguracja
- [x] Dodaj role (Barista, Kucharz) z kolorami.
- [x] Dodaj zmiany i przypisz je do konkretnych ról (Role-Based Shifts).
- [x] Zaloguj się jako pracownik i upewnij się, że widzi w grafiku/dostępnościach tylko zmiany zgodne z jego rolami.
- [x] Sprawdź walidację duplikatów godzin.
- [x] Edytuj istniejącą rolę.
- [x] Usuń rolę.

### Scenariusz 3: Grafik — Pełny Cykl
- [x] Ustaw wymagania kadrowe.
- [x] Kliknij „Generuj grafik" (Draft).
- [x] Edytuj ręcznie (dodaj/usuń pracownika).
- [x] Zapisz zmiany (Batch Save).
- [x] Opublikuj grafik.
- [x] Sprawdź widoczność u pracownika.

### Scenariusz 4: Obecności
- [x] Pracownik rejestruje obecność (check-in/check-out).
- [x] Manager widzi wpisy w zakładce Obecności.
- [x] Manager zatwierdza/odrzuca.
- [x] Filtr po pracowniku (w tym nieaktywnych) i sortowanie listy obecności.
- [x] Spolonizowany eksport PDF obecności (polskie znaki UTF-8, `?ticket=`, zgodność z filtrami i sortowaniem).
- [x] Eksport grafiku tygodniowego PDF („Eksportuj PDF”, `?ticket=`).
- [x] Konfiguracja deadline'u dyspozycyjności i ręczna wysyłka przypomnień.

### Scenariusz 5: Oddawanie i Wymiana Zmian
- [x] Pracownik oddaje zmianę na giełdę.
- [x] Manager widzi prośbę w zakładce Zmiany i przydziela zastępstwo.
- [x] Bezpośrednia wymiana zmian: pracownik proponuje wymianę uprawnionemu koledze z zespołu.
- [x] Sprawdź aktualizację grafiku po zaakceptowaniu wymiany.

### Scenariusz 6: Walidacja Haseł i Obsługa Błędów Sieciowych
- [x] Przejdź do formularza zmiany hasła w panelu pracownika lub resetu hasła w panelu managera.
- [x] Wprowadź hasło krótsze niż 8 znaków -> zweryfikuj czytelny komunikat walidacji.
- [x] Wprowadź hasło bez wielkiej litery -> zweryfikuj czytelny komunikat walidacji.
- [x] Wprowadź hasło bez cyfry -> zweryfikuj czytelny komunikat walidacji.
- [x] Wprowadź poprawne hasło (np. Haslo123) -> zweryfikuj pomyślne zatwierdzenie.
- [x] Wywołaj celowy błąd sieciowy (np. brak łączności) -> zweryfikuj czytelny komunikat SnackBar w języku polskim.

### Scenariusz 7: Powiadomienia Web Push i PWA
- [x] Otwórz aplikację w przeglądarce i kliknij ikonę dzwonka (powiadomienia).
- [x] Zweryfikuj obecność karty z zachętą do włączenia powiadomień przeglądarkowych.
- [x] Kliknij przycisk „Włącz powiadomienia” (User Gesture) -> zaakceptuj monit przeglądarki.
- [x] Zweryfikuj aktualizację statusu na „Powiadomienia w przeglądarce są aktywne”.
- [x] Wyślij powiadomienie testowe (np. publikacja grafiku) -> zweryfikuj baner u góry ekranu i odświeżenie listy pod dzwonkiem.
- [x] Zweryfikuj instalację PWA na urządzeniu mobilnym (Safari iOS: Dodaj do ekranu początkowego).

### Scenariusz 8: POS v2 / KDS
- [ ] Zaloguj się jako manager -> utwórz strefy i stoliki w Manager Setup.
- [ ] Dodaj kategorie i pozycje menu z `prep_time_sec`.
- [ ] Dodaj grupy modyfikatorów (Stopień Wysmażenia).
- [ ] Zaloguj się jako kelner -> złóż zamówienie na Stolik 1 (2 kursy).
- [ ] Otwórz widok KDS -> sprawdź pacing metadata.
- [ ] Zmień stany pozycji: NEW -> PREPARING -> READY.
- [ ] Wyłącz Wi-Fi -> spróbuj zmienić stan offline -> włącz Wi-Fi -> batch sync.
- [ ] Sprawdź że stale updates są odrzucane (monotonic validation).
- [ ] Zapłać split payment (gotówka + karta).

### Scenariusz 9: Architektura Multi-Tenant i Superadmin
- [x] Zaloguj się na globalny dashboard (`/#/superadmin`) jako użytkownik z rolą `SUPERADMIN`.
- [x] Utwórz nową restaurację (Tenant), nadając jej unikalną nazwę i `slug` (Login ID).
- [x] Sprawdź poprawność widoku wszystkich użytkowników z różnych restauracji.
- [x] Dodaj pierwszego managera do nowo utworzonej restauracji.
- [x] Przetestuj funkcję resetowania hasła managera z panelu Superadmina.
- [x] Zaloguj się na nowo utworzonego managera za pomocą jego emaila oraz (w osobnej próbie) za pomocą username + Login ID.
- [x] Sprawdź izolację danych: upewnij się, że nowo dodany manager widzi wyłącznie pracowników, zmiany i dane swojej własnej restauracji (payload JWT zawiera poprawny `tenant_id`).

---

## CI/CD (Jenkins)

Pipeline w `Jenkinsfile` uruchamia:
1. **Backend Tests** — `pytest tests/ -v --junitxml=test-results/backend.xml`
2. **Flutter Analyze** — `flutter analyze`
3. **Flutter Tests** — `flutter test`
4. **Docker Build** — budowanie obrazów backend + nginx
5. **Deploy** — wdrożenie na serwer dev/staging
