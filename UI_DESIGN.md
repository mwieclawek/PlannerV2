# Specyfikacja UI

## Paleta Kolorów

| Nazwa | Hex | Użycie |
|-------|-----|--------|
| Primary | `#006A6A` (Deep Teal) | Przyciski, akcenty, nawigacja |
| Primary Container | `#9CF4F4` (Light Mint) | Tła kontenerów wyróżnionych |
| Secondary | `#4A6363` (Muted Grey-Green) | Elementy drugorzędne |
| Success | `#2E7D32` | Potwierdzenia, status aktywny, dostępność preferowana |
| Warning | `#ED6C02` | Ostrzeżenia, status neutralny, powiadomienia zablokowane |
| Error | `#BA1A1A` | Błędy, niedostępność, odrzucone wnioski |
| Background | `#FAFDFC` (Ice White) | Tło aplikacji |
| Surface | `#F2FBFB` | Karty, dialogi, panele |
| On Surface | `#191C1C` | Tekst główny |

## Typografia

- **Nagłówki**: Google Fonts — Outfit / Inter
- **Treść**: Google Fonts — Inter
- **Rozmiary**: 12 / 14 / 16 / 20 / 24 / 32px

## Komponenty

### Przyciski
- `FilledButton` — główne akcje (Zapisz, Generuj, Opublikuj, Włącz powiadomienia)
- `OutlinedButton` — akcje drugorzędne (Anuluj, Filtruj, Wymień)
- `IconButton` — akcje inline (Edytuj, Usuń, Dodaj, Odśwież)
- `FloatingActionButton` — szybkie dodawanie (+)

### Formularze
- `TextField` z `OutlineInputBorder` (zaokrąglenie 10px, tło `surfaceContainerLow`)
- Walidacja inline z `errorText`
- Walidacja siły haseł: minimum 8 znaków, 1 wielka litera, 1 cyfra (`ApiErrorHandler.validatePassword`)
- `DropdownButtonFormField` dla select
- `TimePicker` dla godzin zmian

### Karty
- `Card` z zaokrągleniem 8–12px
- Obramowanie `BorderSide(color: outline.withValues(alpha: 0.2))`
- Padding wewnętrzny: 12–16px

### Dialogi
- `AlertDialog` — potwierdzenia, ostrzeżenia, usuwanie
- `SimpleDialog` — wybory (np. wybór pracownika)
- Customowe dialogi: `EmployeeDetailDialog`, `NotificationDialog`, `BugReportDialog`, `HelpDialog`, `QrConfigDialog`

### Banery i Powiadomienia
- **`AppToast`** (`frontend/lib/utils/app_toast.dart`) — nakładkowe powiadomienia wyświetlane u góry ekranu (warianty `success`, `error`, `warning`, `info`), z automatycznym zastępowaniem poprzedniego toastu i gestem odrzucenia, dzięki czemu nie zasłaniają dolnego przycisku „Zapisz” ani nawigacji.
- `MaterialBanner` (`ScaffoldMessenger`) — wyrazisty baner u góry ekranu dla powiadomień pierwszoplanowych (Foreground Push), z przyciskiem zamknięcia i automatycznym wygaszaniem po 6 sekundach.
- `SnackBar` — komunikaty statusu, błędy sieciowe (floating, 4–5 sekund).
- Baner uprawnień Web Push - wbudowany w okno dialogowe `NotificationBell`, prezentujący stan uprawnień (aktywne, oczekujące na akceptację, zablokowane) z przyciskiem aktywacji.
- **Cykl życia sesji i powiadomień**: Równoległe błędy `401` współdzielą jedno odświeżanie tokenu (`_refreshFuture` w `ApiService`). Po nieudanym refreshu sesja jest czyszczona, `AuthNotifier` przekierowuje na `/login` (`onSessionExpired`), a `NotificationsNotifier` natychmiast zatrzymuje 30s timer odpytywania. Wyrejestrowanie urządzenia odbywa się bezpiecznym `POST /api/notifications/devices/unregister` (bez tokenu FCM w URL).

### Chipy / Badge
- `Chip` z kolorem roli — identyfikacja pracowników na grafiku
- Status badge — kolorowe oznaczenie statusu (OPEN / TAKEN / CANCELLED)
- Unread badge — czerwony licznik nieprzeczytanych powiadomień nad ikoną dzwonka

---

## Ekrany

### Start PWA (`#pwa-splash` / `/splash`)
- Statyczny ekran `#pwa-splash` w `web/index.html` spójny z `SplashScreen` (`/splash`) zapobiega mignięciu ekranu logowania podczas startu PWA.
- Zamyka się po `flutter-first-frame` lub wykryciu `flutter-view` / `flt-glass-pane` (`MutationObserver`), a po 12s bez zamontowania Fluttera pokazuje komunikat z przyciskiem **„Odśwież stronę”**.

### Login (`/login`)
- Logo aplikacji (widget `AppLogo`)
- Logowanie wyłącznie za pomocą globalnie unikalnego adresu e-mail i hasła (pole kodu restauracji / slug zostało usunięte)
- Pola formularza: Email, Hasło, przełącznik „Nie wylogowuj mnie”
- Wskazówki autouzupełniania (`AutofillGroup`) dla menedżerów haseł
- Przycisk: Zaloguj

### Server Setup (`/setup`)
- Skanowanie kodu QR z adresem serwera
- Ręczne wpisanie URL backendu
- Zapisywane w `ConfigService` (SharedPreferences)

---

### Superadmin Dashboard (`/#/superadmin`)
- Dostępne dla użytkowników o globalnej roli `SUPERADMIN`.
- Układ z trzema głównymi zakładkami w AppBarze (`TabBar`):
  1. **Restauracje**:
     - Lista wszystkich restauracji (Tenantów) prezentowana w formie kart:
       - Przełącznik aktywności lokalu
       - Przycisk edycji nazwy i identyfikatora slug
       - Przycisk Użytkownicy — dialog listy kont powiązanych z lokalem wraz z funkcją resetu hasła managera
       - Przycisk Dodaj managera
       - Przycisk **Logi** — bezpośrednie przejście do zakładki logów z automatycznie ustawionym filtrem na dany lokal
     - Floating Action Button (+) do rejestracji nowej restauracji
  2. **Logi systemowe**:
     - Pasek wyboru restauracji (`DropdownButtonFormField`) z opcją „Wszystkie lokale”
     - Przełączniki poziomu logowania (`ChoiceChip`: Wszystkie, INFO, WARNING, ERROR, CRITICAL, DEBUG) z kodowaniem kolorystycznym
     - Pole wyszukiwania tekstowego w treści logów i ścieżkach
     - Karty logów z datą, poziomem, modułem, kontekstem lokalu oraz treścią
     - Obsługa rozwijania i zwijania wieloliniowych tracebacków błędów (stack trace) oraz kopiowania treści do schowka
     - Akcje w nagłówku: odświeżanie logów oraz czyszczenie pliku logów z dialogiem potwierdzenia
  3. **Baza Danych** (`Icons.storage_rounded`):
     - Wybór tabeli z licznikiem rekordów, przełącznik `FilterChip` **„Czytelne nazwy (ID -> Login/Nazwa)”**, filtr restauracji oraz pole wyszukiwania
     - Dwukierunkowo przewijalna tabela `DataTable` z sortowaniem po kolumnach, wyróżnieniem `[REDACTED]`/`NULL`/rozwiązanych FK, modalem podglądu i kopiowania wartości komórki (JSON) oraz dolną paginacją

---

### Manager Dashboard (`/manager`)

Pasek nawigacyjny z zakładkami:

| Indeks | Etykieta | Ekran |
|--------|----------|-------|
| 0 | Home | `HomeTab` |
| 1 | Grafik | `SchedulerTab` |
| 2 | Zespół | `TeamTab` |
| 3 | Ustawienia | `SetupTab` |
| 4 | Obecności | `AttendanceApprovalTab` |
| 5 | Zmiany | `GiveawayTab` |

#### Home Tab
- Kalendarz z dziennymi wydarzeniami
- Podgląd dnia: lista pracowników, zmian i stanowisk
- Pasek górny: dzwonek powiadomień, pomoc, konfiguracja QR, moduł POS, wylogowanie

#### Scheduler Tab (Grafik)
- Nawigacja tygodniowa (poprzedni / następny tydzień)
- Siatka dni i zmian z chipami pracowników
- Wymagania kadrowe per dzień / zmiana / rola
- Tryb szkicu (Draft): generowanie bez natychmiastowego zapisu
- Ostrzeżenia o 11-godzinnym odpoczynku dobowym, brakach kadrowych oraz nadgodzinach (`Nadgodziny: {userName} (+Xh)` z `Tooltip` dla `OVER_TARGET_WARNING`)
- Przyciski akcji: Generuj, Zapisz, Opublikuj, **Eksportuj PDF**, **Historia zmian tygodnia**
- **Historia zmiany (per slot)**: Ikona `Icons.history_rounded` w prawym górnym rogu każdej komórki zmiany otwierająca modal **„Historia zmiany ({Data} – {Nazwa zmiany})”** z kolorystycznymi badge'ami operacji (`PRZYPISANIE` – zielony, `USUNIĘCIE` – czerwony, `WYMIANA` – fioletowy, `ODDANIE` – indygo, `PUBLIKACJA` – morski)
- **Panele analityczne**: Rozwijany panel „Analityka i Predykcja WFM”, pasek „Symulator Kosztu Tygodnia (Live Labor Cost)” oraz sekcja wyjaśniająca „Jak to działa?” (`SolverExplanation`)

#### Team Tab (Zespół)
- Lista pracowników z avatarami i rolami
- Przycisk **„Godziny w miesiącu”** (`Icons.calendar_month`) otwierający modal `_MonthlyHoursDialog`:
  - Nawigacja po miesiącach (`< Miesiąc Rok >`)
  - Zestawienie godzin **Przepracowanych** (zielony akcent), **Zaplanowanych** (morski akcent) oraz **Celu miesięcznego** z paskiem postępu `LinearProgressIndicator`
- Przycisk dodawania pracownika
- Okno dialogowe pracownika (`EmployeeDetailDialog`):
  - Selektor miesiąca (`< Miesiąc Rok >`) prezentujący karty **Przepracowane**, **Zaplanowane (grafik)** oraz **Zmiany (przepr. / graf.)**
  - Wykres / lista z ostatnich 6 miesięcy z podsumowaniem zmian i godzin (`h`)
  - Przypisywanie ról, edycja danych (imię, adres e-mail, cele godzinowe), reset hasła, aktywacja / dezaktywacja konta

#### Setup Tab (Ustawienia)
- Sekcja Role: lista stanowisk, kolory
- Sekcja Zmiany: godziny rozpoczęcia i zakończenia, powiązanie z konkretnymi rolami
- Sekcja Restauracja: dane lokalu, godziny otwarcia
- Sekcja Dyspozycyjność: dzień i godzina deadline'u, włącznik automatycznych przypomnień, wyprzedzenie godzinowe i kanał wysyłki

#### Attendance Approval Tab (Obecności)
- Filtry: zakres dat, status (`PENDING` / `CONFIRMED` / `REJECTED`), **Pracownik** (w tym nieaktywni), **Sortowanie** (data, pracownik A–Z/Z–A, status) oraz szybki reset filtrów
- Lista ewidencji czasu pracy z przyciskami zatwierdzenia i odrzucenia
- Ręczne dodawanie wpisów i spolonizowany eksport raportu PDF (UTF-8 PL, zgodny z aktywnymi filtrami i sortowaniem)

#### Availability View Tab (Dostępność zespołu)
- Rozwijany panel statusu złożenia dyspozycyjności (`X / Y złożonych`) i przycisk ręcznej wysyłki przypomnień
- Karty dyspozycyjności pracowników na wybrany tydzień

#### Giveaway Tab (Giełda Zmian)
- Lista otwartych zgłoszeń oddania zmiany
- Sugerowane zastępstwa na podstawie dostępności i uprawnień
- Akcje przydzielenia zastępstwa i anulowania zgłoszenia

---

### Employee Dashboard (`/employee`)

Pasek nawigacyjny z zakładkami:

| Indeks | Etykieta | Ekran |
|--------|----------|-------|
| 0 | Grafik | `MyScheduleScreen` |
| 1 | Dostępność | `AvailabilityViewTab` |
| 2 | Obecność | `AttendanceTab` |

#### My Schedule Screen
- Kalendarz z opublikowanymi zmianami
- Przełącznik widoku: „Moje zmiany” / „Cała załoga”
- Funkcja oddania zmiany na giełdę
- Funkcja bezpośredniej wymiany zmian z uprawnionym współpracownikiem

#### Availability View Tab
- Siatka dni i zmian (widoczne wyłącznie zmiany zgodne z przypisanymi rolami pracownika)
- Przełącznik statusu: Chcę / Nie mogę oraz przycisk **„Wczytaj stały szablon”** / **„Edytuj szablon”**
- Podwójny pasek zapisu przy wielu zmienionych tygodniach: **„Zapisz zmiany”** (ręcznie edytowane tygodnie do ostatnio edytowanego, z pominięciem nietkniętych tygodni z szablonu) oraz **„Zapisz wszystkie zmiany (do <data>)”**

#### Employee Settings Screen (`EmployeeSettingsScreen`)
- 5 kart konfiguracyjnych:
  1. **Kalendarz Google**: podgląd na żywo, pole szablonu tytułu + drugi wiersz 4 presetów `ChoiceChip` (`{rola} - {restauracja}`, `{rola} ({zmiana})`, `{restauracja}: {rola}`, `{zmiana} • {rola} ({godziny})`), przełączniki pól opisu (w tym `Na zmianie:`), przypomnienia oraz ręczna synchronizacja.
  2. **Preferencje grafiku i ról**: przełącznik zgody **„Zezwalaj na zmiany dłuższe niż X h”** (dynamiczny próg najdłuższej zmiany w lokalu) oraz opcjonalny checkbox **„Preferuj role w kolejności”** z listą przesuwania ról góra/dół (ukryty dla 1 roli).
  3. **Stała dyspozycyjność (szablon Pon-Nd)**: 3-trybowy selektor (*Tylko szablon* / *Automatycznie wypełniaj (bez zapisu)* / *Automatycznie składaj dyspozycyjność według szablonu*) oraz siatka 3-stanowa z przyciskiem **„Zapisz stały szablon”**.
  4. **Domyślne widoki**: zakładka startowa, domyślny zakres grafiku oraz widok całej załogi.
  5. **Powiadomienia**: 7 niezależnych przełączników kategorii.
- Etykiety przycisków `SegmentedButton` zabezpieczone przed zawijaniem i przycinaniem tekstu (`maxLines: 1`, `softWrap: false`, `overflow: TextOverflow.ellipsis`).

#### Attendance Tab
- Rejestracja obecności (check-in / check-out) z domyślnymi godzinami z grafiku
- Historia zarejestrowanych obecności i status ich zatwierdzenia

---

## Wspólne Komponenty i Widgety

| Widget | Opis |
|--------|------|
| `NotificationBell` | Dzwonek powiadomień z licznikiem, dialogiem listy powiadomień i panelem uprawnień Web Push |
| `AppLogo` | Logo systemu |
| `AvailabilityGrid` | Siatka dostępności z wielotygodniowym buforem draftów, zbiorczym zapisem i ochroną przed utratą zmian |
| `ScheduleViewer` | Uniwersalna przeglądarka grafiku |
| `BugReportDialog` | Formularz zgłaszania usterek do GitHub Issues |
| `HelpDialog` | Panel pomocy i wskazówek |
| `QrConfigDialog` | Generator kodu QR z parametrami połączenia |

## Responsywność

| Szerokość | Układ |
|-----------|-------|
| < 600px | Mobile: dolny pasek nawigacji, widok jednokolumnowy |
| 600–1200px | Tablet: siatki dwukolumnowe, adaptacyjne dialogi |
| > 1200px | Desktop / Web: pełna siatka kalendarza, nawigacja horyzontalna |

## Komunikacja Błędów i Dostępność

- Wszystkie błędy sieciowe prezentowane są w języku polskim za pośrednictwem `ApiErrorHandler`.
- Błędy walidacji formularzy (w tym złożoności hasła) wyświetlane są inline pod polami tekstowymi oraz w komunikatach SnackBar.
- Komunikaty powiadomień pierwszoplanowych pojawiają się w nieinwazyjnym banerze u góry ekranu z możliwością natychmiastowego zamknięcia.
