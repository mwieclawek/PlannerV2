# PlannerV2 Frontend

Aplikacja Flutter (Web, PWA, Android, iOS) — interfejs użytkownika dla platformy PlannerV2.

## Uruchomienie Deweloperskie

```bash
cd frontend
flutter pub get
flutter run -d web-server --web-hostname=127.0.0.1 --web-port=5000
```

Dla powiadomień Web Push można przekazać klucz VAPID:
```bash
flutter run -d web-server --web-hostname=127.0.0.1 --web-port=5000 --dart-define=FCM_VAPID_KEY=twoj_klucz_vapid
```

## Architektura Technologiczna

| Warstwa | Technologia |
|---------|-------------|
| State Management | Riverpod (`flutter_riverpod`) |
| Routing | GoRouter z przekierowaniami na bazie ról i modułów |
| HTTP Client | Dio z interceptorami autoryzacji JWT, współdzielonym odświeżaniem 401 (`_refreshFuture`) i callbackiem `onSessionExpired` |
| Error Handling | `ApiErrorHandler` + `FriendlyDioException` (polska lokalizacja błędów, walidacja haseł) + górne toasty `AppToast` |
| Secure Storage | `flutter_secure_storage` (tokeny JWT) |
| Config Storage | `shared_preferences` (adres backendu) |
| UI Framework | Material 3 + Google Fonts (Outfit, Inter) |
| Push Notifications | Firebase Cloud Messaging (Android/iOS) + Web Push (`firebase-messaging-sw.js`) |
| Web Interop | `package:web` + `dart:js_interop` (`WebNotificationHelper`) |
| Calendar | `calendar_view` |
| Scanner / QR | `mobile_scanner` + `qr_flutter` |

## Moduły i Ekrany

### Logowanie i Setup
- **Logowanie wyłącznie e-mailem**: Logowanie globalnie unikalnym adresem e-mail i hasłem (usunięto pole kodu restauracji / slug).
- **Start PWA bez mignięcia `/login`**: Ekran `#pwa-splash` (`web/index.html`) + `SplashScreen` (`/splash`) + cache sesji w `SharedPreferences`. Zamykanie splasha działa na `flutter-first-frame`, `MutationObserver` (`flutter-view` / `flt-glass-pane`) oraz 12-sekundowy fallback z przyciskiem odświeżenia. Inicjalizacja Firebase i obserwator Analytics są zabezpieczone timeoutami i obsługą błędów (blokada skryptów Firebase/Analytics nie blokuje startu), `ApiService` ma bezpieczne timeouty HTTP, a `PushService.unregisterOnLogout` nie blokuje przejścia do `/login`.
- **Zarządzanie połączeniem**: Skanowanie kodu QR z adresem backendu lub ręczna konfiguracja.
- **Autofill**: Wskazówki autouzupełniania dla menedżerów haseł przeglądarek.

### Superadmin Dashboard (`/superadmin`)
- Zarządzanie lokalami w systemie (tworzenie, edycja parametrów i slug, zmiana statusu).
- Podgląd użytkowników ze wszystkich restauracji.
- Tworzenie pierwszych managerów lokali i awaryjny reset haseł.
- Podgląd i filtrowanie logów systemowych (per lokal, poziom logowania, wyszukiwanie fraz, analiza tracebacków, czyszczenie pliku).
- Bezpośredni skrót „Logi” na karcie każdej restauracji przełączający filtr na dany lokal.
- Trzecia zakładka **„Baza Danych”** (DB Inspector): przegląd tabel z licznikiem rekordów, przełącznik czytelnych nazw kluczy obcych (`resolve_fks`), filtr restauracji, wyszukiwarka, dwukierunkowo przewijalna tabela z sortowaniem, dialog podglądu/kopiowania JSON i paginacja.

### Manager Dashboard (zakładki)
- **Home (`home_tab.dart`)**: Kalendarz dzienny z podglądem obsady, bezpośrednie prośby o wymianę zmian.
- **Grafik (`scheduler_tab.dart`, `schedule_viewer.dart`)**: Generator CP-SAT (AMQP RPC), tryb szkicu (Draft), różnicowy batch save, selektywna publikacja z powiadomieniami push, **eksport grafiku tygodniowego do PDF** (`?ticket=`), **Historia zmiany per slot** (`Icons.history_rounded` na każdej komórce), **Historia zmian tygodnia**, panel **Analityki i Predykcji WFM**, **Symulator Kosztu Tygodnia** oraz raport wyjaśniający decyzje solvera (`SolverExplanation`).
- **Zespół (`team_tab.dart`, `employee_detail_dialog.dart`)**: Zarządzanie personelem (wymagany unikalny e-mail, automatyczny `username`), zestawienie **„Godziny w miesiącu”** (porównanie godzin przepracowanych i zaplanowanych dla całego zespołu lub wybranego pracownika w dowolnym miesiącu), przypisywanie ról, cele godzinowe/zmianowe, reset haseł.
- **Ustawienia (`setup_tab.dart`)**: Konfiguracja stanowisk (ról), definicji zmian powiązanych z rolami, dane lokalu, **deadline i przypomnienia o dyspozycyjności**, włączniki modułów (zamknięcie dnia, wymóg checklisty, ukrywanie tip poolingu).
- **Obecności (`attendance_approval_tab.dart`)**: Zatwierdzanie ewidencji czasu pracy, **filtr po pracowniku i sortowanie**, spolonizowany eksport raportu PDF (`?ticket=`).
- **Dostępność (`availability_view_tab.dart`)**: Podgląd dyspozycyjności zespołu, **status złożenia dyspozycyjności** i ręczna wysyłka przypomnień.
- **Giełda (`giveaway_tab.dart`)**: Zarządzanie oddawanymi zmianami i sugerowane zastępstwa.

### Employee Dashboard (zakładki pracownicze)
- **Mój Grafik (`my_schedule_screen.dart`)**: Opublikowane zmiany, przełącznik widoku całego zespołu (respektujący domyślny zakres i widok z preferencji), bezpośrednia wymiana zmian z uprawnionym współpracownikiem (A <-> B) z priorytetowym banerem na ekranie głównym.
- **Dostępność (`AvailabilityGrid`)**: Tygodniowy grid dyspozycji na zmiany zgodne ze stanowiskiem z **wielotygodniowym buforem draftów**, podwójnym paskiem zapisu (`Zapisz zmiany` / `Zapisz wszystkie zmiany (do <data>)`), wczytywaniem i auto-wypełnianiem stałego szablonu, ostrzeżeniem przy wyjściu z zakładki, górnymi powiadomieniami `AppToast`, **paskiem terminu składania dyspozycyjności** oraz wnioskami urlopowymi.
- **Ustawienia i preferencje (`employee_settings_screen.dart`)**: Kalendarz Google (podgląd na żywo, 4 polskie presety tytułu z domyślnym `{rola} - {restauracja}`, opis z `Na zmianie:`, przypomnienia), zgoda na dłuższe zmiany i kolejność ról, stały szablon Pon-Nd z 3 trybami (*Tylko szablon* / *Automatycznie wypełniaj (bez zapisu)* / *Automatycznie składaj dyspozycyjność według szablonu*), domyślne widoki oraz 7 przełączników powiadomień.
- **Obecność (`attendance_tab.dart`)**: Rejestracja check-in / check-out z domyślnymi godzinami z grafiku oraz opcjonalną weryfikacją checklisty lokalu.
- **Giełda (`GiveawaysScreen`)**: Przegląd otwartych ofert i bezpieczne przejmowanie zmian bez konfliktów czasowych.

### Ekosystem Gastronomiczny (POS i KDS)
- **POS (Kelner)**: Obsługa stref i stolików, zamówienia z podziałem na kursy, modyfikatory dań, płatności dzielone.
- **KDS (Kuchnia)**: Pacing engine (synchronizacja wydawania dań), kolejkowanie kaskadowe, pełna praca offline z bezpieczną synchronizacją batch.

### Komponenty Powiadomień i Web Push
- **`NotificationBell`**: Dzwonek z licznikiem nieprzeczytanych wiadomości, okno dialogowe z historią oraz interaktywny panel sprawdzania uprawnień przeglądarki i ponownego wywoływania zgody (`requestPermission()`) po kliknięciu. `NotificationsNotifier` natychmiast zatrzymuje 30s timer odpytywania po odpowiedzi `401`.
- **Powiadomienia Pierwszoplanowe (Foreground)**: Równoczesne powiadomienie przeglądarki HTML5 oraz widoczny baner `MaterialBanner` u góry ekranu z poziomu `rootScaffoldMessengerKey`.
- **Bezpieczne wyrejestrowanie FCM**: `ApiService.unregisterDeviceToken()` wysyła `POST /api/notifications/devices/unregister` z tokenem w body JSON (bez tokenu w URL i bez wysyłki żądania bez aktywnej sesji).
- **Service Worker (`web/firebase-messaging-sw.js`)**: Odbiór powiadomień w tle z ikoną i przywracaniem aktywnej karty aplikacji.

## Testowanie i Weryfikacja Jakości

```bash
# Uruchomienie wszystkich testów (56 passed, w tym test/session_401_and_push_test.dart)
flutter test

# Analiza statyczna kodu
flutter analyze

# Regeneracja mocków testowych (jeśli zmodyfikowano interfejsy)
dart run build_runner build --delete-conflicting-outputs
```

## Budowanie Aplikacji

### Web & PWA
```bash
flutter build web --release --dart-define=FCM_VAPID_KEY=twoj_klucz_vapid
```
Wygenerowane pliki znajdują się w `build/web`. Serwowane są przez Nginx z wyłączonym buforowaniem dla service workerów.

### Android
```bash
flutter build apk --release
flutter build appbundle --release
```
Szczegóły: [ANDROID_SETUP.md](ANDROID_SETUP.md)

### iOS
```bash
flutter build ios --release
```
Szczegóły: [iOS_SETUP.md](iOS_SETUP.md)
Aplikacja może być również instalowana jako PWA bezpośrednio z Safari (Add to Home Screen).
