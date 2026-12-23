import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:intl/intl.dart';
import '../../providers/providers.dart';
import '../../models/models.dart';

class SetupTab extends StatefulWidget {
  const SetupTab({super.key});

  @override
  State<SetupTab> createState() => _SetupTabState();
}

class _SetupTabState extends State<SetupTab>
    with SingleTickerProviderStateMixin {
  late TabController _tabController;

  @override
  void initState() {
    super.initState();
    _tabController = TabController(length: 3, vsync: this);
  }

  @override
  void dispose() {
    _tabController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Container(
          color: Colors.white,
          child: TabBar(
            controller: _tabController,
            labelColor: Theme.of(context).colorScheme.primary,
            unselectedLabelColor:
                Theme.of(context).colorScheme.onSurfaceVariant,
            indicatorColor: Theme.of(context).colorScheme.primary,
            tabs: const [
              Tab(text: 'Restauracja', icon: Icon(Icons.store)),
              Tab(text: 'Role i Zmiany', icon: Icon(Icons.people_alt)),
              Tab(text: 'Wymagania', icon: Icon(Icons.assignment)),
            ],
          ),
        ),
        Expanded(
          child: TabBarView(
            controller: _tabController,
            children: const [
              _RestaurantConfigTab(),
              _RolesShiftsTab(),
              _RequirementsTab(),
            ],
          ),
        ),
      ],
    );
  }
}

// --- TAB 1: Restaurant Config ---

class _RestaurantConfigTab extends ConsumerStatefulWidget {
  const _RestaurantConfigTab();

  @override
  ConsumerState<_RestaurantConfigTab> createState() =>
      _RestaurantConfigTabState();
}

class _RestaurantConfigTabState extends ConsumerState<_RestaurantConfigTab> {
  final _restaurantNameController = TextEditingController();
  final _openingHoursController = TextEditingController();
  final _closingHoursController = TextEditingController();
  final _addressController = TextEditingController();
  final _blockedLoginMessageController = TextEditingController();

  bool _isLoadingConfig = true;
  bool _isSavingConfig = false;
  bool _isSavingAdminSettings = false;
  bool _posEnabled = false;
  bool _requireAttendanceRegistration = false;
  DateTime? _attendanceRequiredFrom;
  bool _enableTipPool = true;
  bool _requireChecklists = false;
  bool _enableDailyCloseout = true;
  bool _availabilityDeadlineEnabled = false;
  int _availabilityDeadlineDay = 2;
  String _availabilityDeadlineTime = '20:00';
  bool _availabilityAutoReminderEnabled = false;
  int _availabilityReminderHoursBefore = 24;
  bool _isLoginEnabled = true;

  @override
  void initState() {
    super.initState();
    _loadConfig();
  }

  @override
  void dispose() {
    _restaurantNameController.dispose();
    _openingHoursController.dispose();
    _closingHoursController.dispose();
    _addressController.dispose();
    _blockedLoginMessageController.dispose();
    super.dispose();
  }

  Future<void> _loadConfig() async {
    try {
      final config = await ref.read(apiServiceProvider).getConfig();
      Map<String, dynamic>? adminSettings;
      try {
        adminSettings = await ref.read(apiServiceProvider).getAdminSettings();
      } catch (e) {
        debugPrint('Could not load admin settings: $e');
      }

      if (mounted) {
        setState(() {
          _restaurantNameController.text = config['name'] ?? '';
          _addressController.text = config['address'] ?? '';
          _posEnabled = config['pos_enabled'] == true;
          _requireAttendanceRegistration =
              config['require_attendance_registration'] == true;
          _requireChecklists = config['require_checklists'] == true;
          _enableDailyCloseout = config['enable_daily_closeout'] != false;
          _availabilityDeadlineEnabled =
              config['availability_deadline_enabled'] == true;
          _availabilityDeadlineDay =
              (config['availability_deadline_day'] as num?)?.toInt() ?? 2;
          _availabilityDeadlineTime =
              (config['availability_deadline_time'] as String?) ?? '20:00';
          _availabilityAutoReminderEnabled =
              config['availability_auto_reminder_enabled'] == true;
          _availabilityReminderHoursBefore =
              (config['availability_reminder_hours_before'] as num?)?.toInt() ??
              24;
          final rawFrom = config['attendance_required_from'];
          if (rawFrom is String && rawFrom.isNotEmpty) {
            _attendanceRequiredFrom = DateTime.tryParse(rawFrom);
          } else {
            _attendanceRequiredFrom = null;
          }
          _enableTipPool = config['enable_tip_pool'] ?? true;
          final hours = config['opening_hours'] ?? '';
          if (hours.isNotEmpty && hours.contains('-')) {
            final parts = hours.split('-');
            if (parts.length == 2) {
              _openingHoursController.text = parts[0].trim();
              _closingHoursController.text = parts[1].trim();
            }
          }
          if (adminSettings != null) {
            _isLoginEnabled = adminSettings['is_login_enabled'] ?? true;
            _blockedLoginMessageController.text =
                adminSettings['blocked_login_message'] ??
                'Dostęp do aplikacji został tymczasowo wstrzymany. Skontaktuj się z administratorem.';
          }
          _isLoadingConfig = false;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _isLoadingConfig = false);
    }
  }

  Future<void> _saveConfig() async {
    setState(() => _isSavingConfig = true);
    try {
      final openingHours =
          '${_openingHoursController.text}-${_closingHoursController.text}';
      await ref
          .read(apiServiceProvider)
          .saveConfig(
            _restaurantNameController.text,
            openingHours,
            _addressController.text.isNotEmpty ? _addressController.text : null,
            posEnabled: _posEnabled,
            requireAttendanceRegistration: _requireAttendanceRegistration,
            attendanceRequiredFrom:
                _attendanceRequiredFrom != null
                    ? DateFormat('yyyy-MM-dd').format(_attendanceRequiredFrom!)
                    : null,
            clearAttendanceRequiredFrom: _attendanceRequiredFrom == null,
            enableTipPool: _enableTipPool,
            requireChecklists: _requireChecklists,
            enableDailyCloseout: _enableDailyCloseout,
            availabilityDeadlineEnabled: _availabilityDeadlineEnabled,
            availabilityDeadlineDay: _availabilityDeadlineDay,
            availabilityDeadlineTime: _availabilityDeadlineTime,
            availabilityAutoReminderEnabled: _availabilityAutoReminderEnabled,
            availabilityReminderHoursBefore: _availabilityReminderHoursBefore,
          );
      // Refresh providers so UI updates immediately
      ref.invalidate(posEnabledProvider);
      ref.invalidate(tipPoolEnabledProvider);
      ref.invalidate(dailyCloseoutEnabledProvider);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: const Text('✓ Zapisano ustawienia restauracji'),
            backgroundColor: Colors.green.shade600,
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Błąd: $e'),
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _isSavingConfig = false);
    }
  }

  Future<void> _saveAdminSettings() async {
    setState(() => _isSavingAdminSettings = true);
    try {
      await ref.read(apiServiceProvider).updateAdminSettings(
            isLoginEnabled: _isLoginEnabled,
            blockedLoginMessage: _blockedLoginMessageController.text.trim(),
          );
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: const Text('✓ Zapisano ustawienia blokady logowania'),
            backgroundColor: Colors.green.shade600,
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Błąd: $e'),
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _isSavingAdminSettings = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            'Konfiguracja Restauracji',
            style: GoogleFonts.outfit(
              fontSize: 24,
              fontWeight: FontWeight.bold,
            ),
          ),
          const SizedBox(height: 16),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child:
                  _isLoadingConfig
                      ? const Center(child: CircularProgressIndicator())
                      : Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          TextField(
                            controller: _restaurantNameController,
                            decoration: const InputDecoration(
                              labelText: 'Nazwa restauracji',
                              hintText: 'np. Kawiarnia Pod Lipą',
                              border: OutlineInputBorder(),
                              prefixIcon: Icon(Icons.restaurant),
                            ),
                          ),
                          const SizedBox(height: 16),
                          TextField(
                            controller: _addressController,
                            decoration: const InputDecoration(
                              labelText: 'Adres',
                              hintText: 'np. ul. Główna 15, Warszawa',
                              border: OutlineInputBorder(),
                              prefixIcon: Icon(Icons.location_on),
                            ),
                          ),
                          const SizedBox(height: 16),
                          Row(
                            children: [
                              Expanded(
                                child: TextField(
                                  controller: _openingHoursController,
                                  decoration: const InputDecoration(
                                    labelText: 'Otwarcie (HH:MM)',
                                    hintText: '08:00',
                                    border: OutlineInputBorder(),
                                    prefixIcon: Icon(Icons.access_time),
                                  ),
                                ),
                              ),
                              const SizedBox(width: 16),
                              Expanded(
                                child: TextField(
                                  controller: _closingHoursController,
                                  decoration: const InputDecoration(
                                    labelText: 'Zamknięcie (HH:MM)',
                                    hintText: '22:00',
                                    border: OutlineInputBorder(),
                                    prefixIcon: Icon(Icons.watch_later),
                                  ),
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 24),
                          Card(
                            color: _requireAttendanceRegistration
                                ? Colors.blue.shade50
                                : null,
                            child: Column(
                              children: [
                                SwitchListTile(
                                  title: const Text(
                                    'Wymagana rejestracja czasu pracy',
                                  ),
                                  subtitle: Text(
                                    _requireAttendanceRegistration
                                        ? 'Włączona - powiadomienie wysyłane 30 min po zakończeniu zmiany w razie braku wpisu'
                                        : 'Wyłączona - brak automatycznych przypomnień o rejestracji obecności',
                                  ),
                                  secondary: Icon(
                                    Icons.fact_check_outlined,
                                    color: _requireAttendanceRegistration
                                        ? Colors.blue.shade700
                                        : Colors.grey,
                                  ),
                                  value: _requireAttendanceRegistration,
                                  onChanged:
                                      (val) => setState(() {
                                        _requireAttendanceRegistration = val;
                                        if (val &&
                                            _attendanceRequiredFrom == null) {
                                          _attendanceRequiredFrom =
                                              DateTime.now();
                                        }
                                      }),
                                ),
                                const Divider(height: 1),
                                ListTile(
                                  leading: Icon(
                                    Icons.event_available,
                                    color: Colors.blue.shade700,
                                  ),
                                  title: const Text(
                                    'Od kiedy obowiązkowa rejestracja obecności',
                                  ),
                                  subtitle: Text(
                                    _attendanceRequiredFrom != null
                                        ? 'Obowiązuje od: ${DateFormat('dd.MM.yyyy (EEEE)', 'pl_PL').format(_attendanceRequiredFrom!)}'
                                        : 'Nie ustawiono daty początkowej (obejmuje ostatnie 30 dni)',
                                  ),
                                  trailing: Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      if (_attendanceRequiredFrom != null)
                                        IconButton(
                                          tooltip: 'Wyczyść datę',
                                          icon: const Icon(Icons.clear),
                                          onPressed:
                                              () => setState(
                                                () =>
                                                    _attendanceRequiredFrom =
                                                        null,
                                              ),
                                        ),
                                      OutlinedButton.icon(
                                        icon: const Icon(
                                          Icons.calendar_today,
                                          size: 16,
                                        ),
                                        label: const Text('Wybierz datę'),
                                        onPressed: () async {
                                          final picked = await showDatePicker(
                                            context: context,
                                            locale: const Locale('pl', 'PL'),
                                            initialDate:
                                                _attendanceRequiredFrom ??
                                                DateTime.now(),
                                            firstDate: DateTime(2024),
                                            lastDate: DateTime.now().add(
                                              const Duration(days: 365),
                                            ),
                                          );
                                          if (picked != null) {
                                            setState(
                                              () =>
                                                  _attendanceRequiredFrom =
                                                      picked,
                                            );
                                          }
                                        },
                                      ),
                                    ],
                                  ),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 12),
                          Card(
                            color: _enableTipPool
                                ? Colors.teal.shade50
                                : null,
                            child: SwitchListTile(
                              title: const Text('Pula napiwków (Tip Pool)'),
                              subtitle: Text(
                                _enableTipPool
                                    ? 'Włączona - rozliczanie napiwków widoczne w Operacjach i Obecności'
                                    : 'Wyłączona - moduł napiwków ukryty w całej aplikacji',
                              ),
                              secondary: Icon(
                                Icons.volunteer_activism_outlined,
                                color: _enableTipPool
                                    ? Colors.teal.shade700
                                    : Colors.grey,
                              ),
                              value: _enableTipPool,
                              onChanged:
                                  (val) => setState(() => _enableTipPool = val),
                            ),
                          ),
                          const SizedBox(height: 12),
                          Card(
                            color: _requireChecklists
                                ? Colors.amber.shade50
                                : null,
                            child: SwitchListTile(
                              title: const Text('Wymagaj wykonania checklisty'),
                              subtitle: Text(
                                _requireChecklists
                                    ? 'Włączona - pracownik musi uzupełnić lub uzasadnić pominięcie checklisty przy rejestracji wyjścia'
                                    : 'Wyłączona - rejestracja wyjścia bez wymogu checklisty',
                              ),
                              secondary: Icon(
                                Icons.checklist_rtl_outlined,
                                color: _requireChecklists
                                    ? Colors.amber.shade800
                                    : Colors.grey,
                              ),
                              value: _requireChecklists,
                              onChanged:
                                  (val) => setState(() => _requireChecklists = val),
                            ),
                          ),
                          const SizedBox(height: 12),
                          Card(
                            color: _enableDailyCloseout
                                ? Colors.indigo.shade50
                                : null,
                            child: SwitchListTile(
                              title: const Text('Moduł Zamknięcia Dnia i Labor Cost'),
                              subtitle: Text(
                                _enableDailyCloseout
                                    ? 'Włączony - wskaźnik Labor Cost i rozliczenie utargu widoczne na pulpicie managera'
                                    : 'Wyłączony - moduł zamknięcia dnia ukryty na pulpicie',
                              ),
                              secondary: Icon(
                                Icons.payments_outlined,
                                color: _enableDailyCloseout
                                    ? Colors.indigo.shade700
                                    : Colors.grey,
                              ),
                              value: _enableDailyCloseout,
                              onChanged:
                                  (val) => setState(() => _enableDailyCloseout = val),
                            ),
                          ),
                          const SizedBox(height: 12),
                          Card(
                            color: _posEnabled
                                ? Colors.green.shade50
                                : null,
                            child: SwitchListTile(
                              title: const Text('Moduł POS / Kuchnia'),
                              subtitle: Text(
                                _posEnabled
                                    ? 'Włączony - ikona POS widoczna w panelu'
                                    : 'Wyłączony - moduł POS ukryty',
                              ),
                              secondary: Icon(
                                Icons.restaurant,
                                color: _posEnabled
                                    ? Colors.green.shade700
                                    : Colors.grey,
                              ),
                              value: _posEnabled,
                              onChanged: (val) => setState(() => _posEnabled = val),
                            ),
                          ),
                          const SizedBox(height: 12),
                          Card(
                            color: _availabilityDeadlineEnabled
                                ? Colors.teal.shade50
                                : null,
                            child: Padding(
                              padding: const EdgeInsets.only(bottom: 8),
                              child: Column(
                                children: [
                                  SwitchListTile(
                                    title: const Text(
                                      'Termin składania dyspozycyjności',
                                    ),
                                    subtitle: const Text(
                                      'Ustal termin w tygodniu poprzedzającym grafik',
                                    ),
                                    secondary: Icon(
                                      Icons.event_available_outlined,
                                      color: _availabilityDeadlineEnabled
                                          ? Colors.teal.shade700
                                          : Colors.grey,
                                    ),
                                    value: _availabilityDeadlineEnabled,
                                    onChanged: (val) => setState(
                                      () => _availabilityDeadlineEnabled = val,
                                    ),
                                  ),
                                  if (_availabilityDeadlineEnabled) ...[
                                    Padding(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 16,
                                        vertical: 8,
                                      ),
                                      child: Wrap(
                                        spacing: 12,
                                        runSpacing: 12,
                                        crossAxisAlignment:
                                            WrapCrossAlignment.center,
                                        children: [
                                          SizedBox(
                                            width: 240,
                                            child: DropdownButtonFormField<int>(
                                              value: _availabilityDeadlineDay,
                                              decoration: const InputDecoration(
                                                labelText:
                                                    'Dzień (tydzień wcześniej)',
                                                border: OutlineInputBorder(),
                                                isDense: true,
                                              ),
                                              items: const [
                                                DropdownMenuItem(
                                                  value: 0,
                                                  child: Text('Poniedziałek'),
                                                ),
                                                DropdownMenuItem(
                                                  value: 1,
                                                  child: Text('Wtorek'),
                                                ),
                                                DropdownMenuItem(
                                                  value: 2,
                                                  child: Text('Środa'),
                                                ),
                                                DropdownMenuItem(
                                                  value: 3,
                                                  child: Text('Czwartek'),
                                                ),
                                                DropdownMenuItem(
                                                  value: 4,
                                                  child: Text('Piątek'),
                                                ),
                                                DropdownMenuItem(
                                                  value: 5,
                                                  child: Text('Sobota'),
                                                ),
                                                DropdownMenuItem(
                                                  value: 6,
                                                  child: Text('Niedziela'),
                                                ),
                                              ],
                                              onChanged: (v) {
                                                if (v != null) {
                                                  setState(
                                                    () =>
                                                        _availabilityDeadlineDay =
                                                            v,
                                                  );
                                                }
                                              },
                                            ),
                                          ),
                                          OutlinedButton.icon(
                                            icon: const Icon(
                                              Icons.access_time,
                                              size: 18,
                                            ),
                                            label: Text(
                                              'Godzina: $_availabilityDeadlineTime',
                                            ),
                                            onPressed: () async {
                                              final parts =
                                                  _availabilityDeadlineTime
                                                      .split(':');
                                              final initHour =
                                                  int.tryParse(parts.first) ??
                                                  20;
                                              final initMin =
                                                  parts.length > 1
                                                      ? (int.tryParse(
                                                            parts[1],
                                                          ) ??
                                                          0)
                                                      : 0;
                                              final picked =
                                                  await showTimePicker(
                                                    context: context,
                                                    initialTime: TimeOfDay(
                                                      hour: initHour,
                                                      minute: initMin,
                                                    ),
                                                  );
                                              if (picked != null && mounted) {
                                                setState(() {
                                                  _availabilityDeadlineTime =
                                                      '${picked.hour.toString().padLeft(2, '0')}:${picked.minute.toString().padLeft(2, '0')}';
                                                });
                                              }
                                            },
                                          ),
                                        ],
                                      ),
                                    ),
                                    SwitchListTile(
                                      title: const Text(
                                        'Automatyczne przypomnienie push dla spóźnialskich',
                                      ),
                                      subtitle: const Text(
                                        'Wysyłane jednorazowo przed upływem terminu',
                                      ),
                                      value: _availabilityAutoReminderEnabled,
                                      onChanged: (val) => setState(
                                        () =>
                                            _availabilityAutoReminderEnabled =
                                                val,
                                      ),
                                    ),
                                    if (_availabilityAutoReminderEnabled)
                                      Padding(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 16,
                                          vertical: 4,
                                        ),
                                        child: DropdownButtonFormField<int>(
                                          value:
                                              _availabilityReminderHoursBefore,
                                          decoration: const InputDecoration(
                                            labelText:
                                                'Wyślij przypomnienie przed terminem',
                                            border: OutlineInputBorder(),
                                            isDense: true,
                                          ),
                                          items: const [
                                            DropdownMenuItem(
                                              value: 6,
                                              child: Text('6 godz. przed'),
                                            ),
                                            DropdownMenuItem(
                                              value: 12,
                                              child: Text('12 godz. przed'),
                                            ),
                                            DropdownMenuItem(
                                              value: 24,
                                              child: Text('24 godz. przed'),
                                            ),
                                            DropdownMenuItem(
                                              value: 48,
                                              child: Text('48 godz. przed'),
                                            ),
                                          ],
                                          onChanged: (v) {
                                            if (v != null) {
                                              setState(
                                                () =>
                                                    _availabilityReminderHoursBefore =
                                                        v,
                                              );
                                            }
                                          },
                                        ),
                                      ),
                                  ],
                                ],
                              ),
                            ),
                          ),
                          const SizedBox(height: 24),
                          SizedBox(
                            width: double.infinity,
                            height: 50,
                            child: ElevatedButton.icon(
                              onPressed: _isSavingConfig ? null : _saveConfig,
                              icon:
                                  _isSavingConfig
                                      ? const SizedBox(
                                        width: 20,
                                        height: 20,
                                        child: CircularProgressIndicator(
                                          strokeWidth: 2,
                                          color: Colors.white,
                                        ),
                                      )
                                      : const Icon(Icons.save),
                              label: Text(
                                _isSavingConfig
                                    ? 'Zapisywanie...'
                                    : 'Zapisz ustawienia restauracji',
                              ),
                              style: ElevatedButton.styleFrom(
                                backgroundColor:
                                    Theme.of(context).colorScheme.primary,
                                foregroundColor:
                                    Theme.of(context).colorScheme.onPrimary,
                              ),
                            ),
                          ),
                        ],
                      ),
            ),
          ),
          const SizedBox(height: 24),
          Text(
            'Blokada Logowania (Maintenance Mode / Kill Switch)',
            style: GoogleFonts.outfit(
              fontSize: 22,
              fontWeight: FontWeight.bold,
            ),
          ),
          const SizedBox(height: 16),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: _isLoadingConfig
                  ? const Center(child: CircularProgressIndicator())
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Card(
                          color: !_isLoginEnabled
                              ? Colors.amber.shade50
                              : Colors.green.shade50,
                          child: SwitchListTile(
                            title: const Text(
                              'Zezwól na logowanie użytkownikom',
                              style: TextStyle(fontWeight: FontWeight.bold),
                            ),
                            subtitle: Text(
                              _isLoginEnabled
                                  ? 'Logowanie aktywne dla wszystkich użytkowników'
                                  : 'Logowanie ZABLOKOWANE (dostęp tylko dla konta administratora/mateusz)',
                            ),
                            secondary: Icon(
                              _isLoginEnabled ? Icons.lock_open : Icons.block,
                              color: _isLoginEnabled
                                  ? Colors.green.shade700
                                  : Colors.amber.shade900,
                            ),
                            value: _isLoginEnabled,
                            onChanged: (val) =>
                                setState(() => _isLoginEnabled = val),
                          ),
                        ),
                        const SizedBox(height: 16),
                        TextField(
                          controller: _blockedLoginMessageController,
                          maxLines: 3,
                          decoration: const InputDecoration(
                            labelText:
                                'Komunikat wyświetlany przy blokadzie logowania',
                            hintText:
                                'Dostęp do aplikacji został tymczasowo wstrzymany...',
                            border: OutlineInputBorder(),
                            prefixIcon: Icon(Icons.message),
                          ),
                        ),
                        const SizedBox(height: 24),
                        SizedBox(
                          width: double.infinity,
                          height: 50,
                          child: ElevatedButton.icon(
                            onPressed: _isSavingAdminSettings
                                ? null
                                : _saveAdminSettings,
                            icon: _isSavingAdminSettings
                                ? const SizedBox(
                                    width: 20,
                                    height: 20,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                      color: Colors.white,
                                    ),
                                  )
                                : const Icon(Icons.admin_panel_settings),
                            label: Text(
                              _isSavingAdminSettings
                                  ? 'Zapisywanie...'
                                  : 'Zapisz ustawienia blokady logowania',
                            ),
                            style: ElevatedButton.styleFrom(
                              backgroundColor: !_isLoginEnabled
                                  ? Colors.amber.shade900
                                  : Theme.of(context).colorScheme.primary,
                              foregroundColor: Colors.white,
                            ),
                          ),
                        ),
                      ],
                    ),
            ),
          ),
        ],
      ),
    );
  }
}

// --- TAB 2: Roles & Shifts ---

class _RolesShiftsTab extends ConsumerStatefulWidget {
  const _RolesShiftsTab();

  @override
  ConsumerState<_RolesShiftsTab> createState() => _RolesShiftsTabState();
}

class _RolesShiftsTabState extends ConsumerState<_RolesShiftsTab> {
  final _roleNameController = TextEditingController();
  final _roleHourlyRateController = TextEditingController();
  int _roleColorIndex = 0;
  final _shiftNameController = TextEditingController();
  final _shiftStartController = TextEditingController();
  final _shiftEndController = TextEditingController();
  List<int> _selectedDays = [0, 1, 2, 3, 4, 5, 6];
  List<int> _selectedRoleIds = [];
  int? _editingShiftId;

  @override
  void dispose() {
    _roleNameController.dispose();
    _roleHourlyRateController.dispose();
    _shiftNameController.dispose();
    _shiftStartController.dispose();
    _shiftEndController.dispose();
    super.dispose();
  }

  String _generateRoleColor() {
    final hue = (_roleColorIndex * 137.508) % 360;
    final saturation = 0.65 + (_roleColorIndex % 3) * 0.1;
    final lightness = 0.50 + (_roleColorIndex % 2) * 0.05;

    final c = (1 - (2 * lightness - 1).abs()) * saturation;
    final x = c * (1 - ((hue / 60) % 2 - 1).abs());
    final m = lightness - c / 2;

    double r = 0, g = 0, b = 0;
    if (hue < 60) {
      r = c;
      g = x;
    } else if (hue < 120) {
      r = x;
      g = c;
    } else if (hue < 180) {
      g = c;
      b = x;
    } else if (hue < 240) {
      g = x;
      b = c;
    } else if (hue < 300) {
      r = x;
      b = c;
    } else {
      r = c;
      b = x;
    }

    final red = ((r + m) * 255).round();
    final green = ((g + m) * 255).round();
    final blue = ((b + m) * 255).round();

    _roleColorIndex++;
    return '#${red.toRadixString(16).padLeft(2, '0')}${green.toRadixString(16).padLeft(2, '0')}${blue.toRadixString(16).padLeft(2, '0')}'
        .toUpperCase();
  }

  Color _parseColor(String hex) {
    try {
      return Color(int.parse(hex.replaceFirst('#', 'FF'), radix: 16));
    } catch (e) {
      return Colors.grey;
    }
  }

  String _formatDays(List<int> days) {
    if (days.length == 7) return 'Codziennie';
    const names = ['Pn', 'Wt', 'Śr', 'Cz', 'Pt', 'Sb', 'Nd'];
    return days.map((d) => names[d]).join(', ');
  }

  Future<void> _addRole() async {
    if (_roleNameController.text.isEmpty) return;
    try {
      final rate = double.tryParse(
        _roleHourlyRateController.text.replaceAll(',', '.').trim(),
      );
      await ref
          .read(apiServiceProvider)
          .createRole(
            _roleNameController.text,
            _generateRoleColor(),
            hourlyRate: rate,
          );
      _roleNameController.clear();
      _roleHourlyRateController.clear();
      ref.invalidate(rolesProvider);
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('✓ Rola dodana')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Błąd: $e')));
      }
    }
  }

  void _showEditRoleDialog(JobRole role) {
    final nameController = TextEditingController(text: role.name);
    final rateController = TextEditingController(
      text: role.hourlyRate != null ? role.hourlyRate!.toStringAsFixed(2) : '',
    );
    showDialog(
      context: context,
      builder:
          (ctx) => AlertDialog(
            title: Text('Edytuj rolę: ${role.name}'),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextField(
                  controller: nameController,
                  decoration: const InputDecoration(
                    labelText: 'Nazwa roli',
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: rateController,
                  keyboardType: const TextInputType.numberWithOptions(
                    decimal: true,
                  ),
                  decoration: const InputDecoration(
                    labelText: 'Domyślna stawka godzinowa (PLN/h)',
                    border: OutlineInputBorder(),
                  ),
                ),
              ],
            ),
            actions: [
              TextButton(
                onPressed: () => Navigator.pop(ctx),
                child: const Text('Anuluj'),
              ),
              FilledButton(
                onPressed: () async {
                  final rate = double.tryParse(
                    rateController.text.replaceAll(',', '.').trim(),
                  );
                  await ref
                      .read(apiServiceProvider)
                      .updateRole(
                        role.id,
                        nameController.text.trim(),
                        role.colorHex,
                        hourlyRate: rate,
                      );
                  ref.invalidate(rolesProvider);
                  if (ctx.mounted) Navigator.pop(ctx);
                },
                child: const Text('Zapisz'),
              ),
            ],
          ),
    );
  }

  Future<void> _addShift() async {
    if (_shiftNameController.text.isEmpty) return;
    try {
      final isEditing = _editingShiftId != null;
      if (isEditing) {
        await ref
            .read(apiServiceProvider)
            .updateShift(
              _editingShiftId!,
              _shiftNameController.text,
              _shiftStartController.text,
              _shiftEndController.text,
              _selectedDays,
              _selectedRoleIds,
            );
      } else {
        await ref
            .read(apiServiceProvider)
            .createShift(
              _shiftNameController.text,
              _shiftStartController.text,
              _shiftEndController.text,
              applicableDays: _selectedDays, allowedRoleIds: _selectedRoleIds,
            );
      }
      _shiftNameController.clear();
      _shiftStartController.clear();
      _shiftEndController.clear();
      setState(() {
        _selectedDays = [0, 1, 2, 3, 4, 5, 6];
        _selectedRoleIds = [];
        _editingShiftId = null;
      });
      ref.invalidate(shiftsProvider);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              isEditing ? '✓ Zmiana zaktualizowana' : '✓ Zmiana dodana',
            ),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Błąd: $e')));
      }
    }
  }

  void _editShift(ShiftDefinition shift) {
    setState(() {
      _editingShiftId = shift.id;
      _shiftNameController.text = shift.name;
      _shiftStartController.text = shift.startTime;
      _shiftEndController.text = shift.endTime;
      _selectedDays = List.from(shift.applicableDays);
      _selectedRoleIds = List.from(shift.allowedRoleIds);
    });
  }

  void _cancelEditShift() {
    setState(() {
      _editingShiftId = null;
      _shiftNameController.clear();
      _shiftStartController.clear();
      _shiftEndController.clear();
      _selectedDays = [0, 1, 2, 3, 4, 5, 6];
        _selectedRoleIds = [];
    });
  }

  Future<void> _deleteRole(JobRole role) async {
    try {
      await ref.read(apiServiceProvider).deleteRole(role.id);
      ref.invalidate(rolesProvider);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Błąd: $e')));
      }
    }
  }

  Future<void> _deleteShift(ShiftDefinition shift) async {
    try {
      await ref.read(apiServiceProvider).deleteShift(shift.id);
      ref.invalidate(shiftsProvider);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Błąd: $e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final rolesAsync = ref.watch(rolesProvider);
    final shiftsAsync = ref.watch(shiftsProvider);

    return SingleChildScrollView(
      padding: const EdgeInsets.all(16),
      child: Column(
        children: [
          // Roles Card
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Role / Stanowiska',
                    style: GoogleFonts.outfit(
                      fontSize: 20,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 16),
                  Row(
                    children: [
                      Expanded(
                        flex: 2,
                        child: TextField(
                          controller: _roleNameController,
                          decoration: const InputDecoration(
                            labelText: 'Nazwa roli',
                            border: OutlineInputBorder(),
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        flex: 1,
                        child: TextField(
                          controller: _roleHourlyRateController,
                          keyboardType: const TextInputType.numberWithOptions(
                            decimal: true,
                          ),
                          decoration: const InputDecoration(
                            labelText: 'Stawka PLN/h',
                            border: OutlineInputBorder(),
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      ElevatedButton(
                        onPressed: _addRole,
                        child: const Text('Dodaj'),
                      ),
                    ],
                  ),
                  const SizedBox(height: 16),
                  rolesAsync.when(
                    data:
                        (roles) => Column(
                          children:
                              roles
                                  .map(
                                    (role) => ListTile(
                                      leading: CircleAvatar(
                                        backgroundColor: _parseColor(
                                          role.colorHex,
                                        ),
                                        radius: 12,
                                      ),
                                      title: Text(role.name),
                                      subtitle:
                                          role.hourlyRate != null
                                              ? Text(
                                                'Stawka roli: ${role.hourlyRate!.toStringAsFixed(2)} PLN/h',
                                              )
                                              : null,
                                      trailing: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          IconButton(
                                            icon: const Icon(Icons.edit),
                                            onPressed:
                                                () => _showEditRoleDialog(role),
                                          ),
                                          IconButton(
                                            icon: const Icon(Icons.delete),
                                            onPressed: () => _deleteRole(role),
                                          ),
                                        ],
                                      ),
                                    ),
                                  )
                                  .toList(),
                        ),
                    loading: () => const CircularProgressIndicator(),
                    error: (e, s) => Text('Błąd: $e'),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 24),
          // Shifts Card
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Zmiany',
                    style: GoogleFonts.outfit(
                      fontSize: 20,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 16),
                  TextField(
                    controller: _shiftNameController,
                    decoration: const InputDecoration(
                      labelText: 'Nazwa zmiany',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: _shiftStartController,
                          decoration: const InputDecoration(
                            labelText: 'Start (HH:MM)',
                            border: OutlineInputBorder(),
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: TextField(
                          controller: _shiftEndController,
                          decoration: const InputDecoration(
                            labelText: 'Koniec (HH:MM)',
                            border: OutlineInputBorder(),
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 4,
                    children: List.generate(
                      7,
                      (i) => FilterChip(
                        label: Text(
                          ['Pn', 'Wt', 'Śr', 'Cz', 'Pt', 'Sb', 'Nd'][i],
                        ),
                        selected: _selectedDays.contains(i),
                        onSelected:
                            (s) => setState(
                              () =>
                                  s
                                      ? _selectedDays.add(i)
                                      : _selectedDays.remove(i),
                            ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 8),
                  const Text("Przypisane role (puste = wszystkie):", style: TextStyle(fontSize: 12)),
                  rolesAsync.when(
                    data: (roles) => Wrap(
                      spacing: 4,
                      children: roles.map((role) => FilterChip(
                        label: Text(role.name),
                        selected: _selectedRoleIds.contains(role.id),
                        onSelected: (s) => setState(() => s ? _selectedRoleIds.add(role.id) : _selectedRoleIds.remove(role.id)),
                      )).toList(),
                    ),
                    loading: () => const SizedBox(),
                    error: (_, __) => const SizedBox(),
                  ),
                  const SizedBox(height: 16),
                  if (_editingShiftId != null)
                    Row(
                      children: [
                        Expanded(
                          child: ElevatedButton(
                            onPressed: _addShift,
                            child: const Text('Zapisz'),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: OutlinedButton(
                            onPressed: _cancelEditShift,
                            child: const Text('Anuluj'),
                          ),
                        ),
                      ],
                    )
                  else
                    SizedBox(
                      width: double.infinity,
                      child: ElevatedButton(
                        onPressed: _addShift,
                        child: const Text('Dodaj Zmianę'),
                      ),
                    ),
                  const SizedBox(height: 16),
                  shiftsAsync.when(
                    data:
                        (shifts) => Column(
                          children:
                              shifts
                                  .map(
                                    (shift) => ListTile(
                                      title: Text(shift.name),
                                      subtitle: Text(
                                        '${shift.startTime} - ${shift.endTime} (${_formatDays(shift.applicableDays)})',
                                      ),
                                      trailing: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          IconButton(
                                            icon: const Icon(
                                              Icons.edit,
                                              color: Colors.blue,
                                            ),
                                            onPressed: () => _editShift(shift),
                                          ),
                                          IconButton(
                                            icon: const Icon(
                                              Icons.delete,
                                              color: Colors.red,
                                            ),
                                            onPressed:
                                                () => _deleteShift(shift),
                                          ),
                                        ],
                                      ),
                                    ),
                                  )
                                  .toList(),
                        ),
                    loading: () => const CircularProgressIndicator(),
                    error: (e, s) => Text('Błąd: $e'),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// --- TAB 3: Requirements ---

class _RequirementsTab extends ConsumerStatefulWidget {
  const _RequirementsTab();

  @override
  ConsumerState<_RequirementsTab> createState() => _RequirementsTabState();
}

class _RequirementsTabState extends ConsumerState<_RequirementsTab> {
  DateTime _selectedWeekStart = DateTime.now().subtract(
    Duration(days: DateTime.now().weekday - 1),
  );
  bool _isRequirementsLoading = false;
  bool _isSaving = false;
  bool _isWeeklyMode = false;
  final Map<String, int> _requirementCounts = {};

  DateTime get _selectedWeekEnd =>
      _selectedWeekStart.add(const Duration(days: 6));

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _loadRequirements());
  }

  void _loadRequirements() async {
    setState(() => _isRequirementsLoading = true);
    try {
      final requirements = await ref
          .read(apiServiceProvider)
          .getRequirements(_selectedWeekStart, _selectedWeekEnd);
      setState(() {
        _requirementCounts.clear();
        for (var req in requirements) {
          if (req.date != null) {
            _requirementCounts['${req.date!.toIso8601String().split('T')[0]}_${req.shiftDefId}_${req.roleId}'] =
                req.minCount;
          }
          if (req.dayOfWeek != null) {
            _requirementCounts['dow_${req.dayOfWeek}_${req.shiftDefId}_${req.roleId}'] =
                req.minCount;
          }
        }
        _isRequirementsLoading = false;
      });
    } catch (e) {
      setState(() => _isRequirementsLoading = false);
    }
  }

  void _saveRequirements() async {
    setState(() => _isSaving = true);
    try {
      final updates = <RequirementUpdate>[];

      // Get all cells that are visible in the current view to ensure we send 0s for cleared requirements
      final roles = ref.read(rolesProvider).value ?? [];
      final shifts = ref.read(shiftsProvider).value ?? [];
      final weekDays = List.generate(
        7,
        (i) => _selectedWeekStart.add(Duration(days: i)),
      );

      final visibleKeys = <String>{};

      for (var shift in shifts) {
        for (var role in roles) {
          if (_isWeeklyMode) {
            for (var dow = 0; dow < 7; dow++) {
              visibleKeys.add('dow_${dow}_${shift.id}_${role.id}');
            }
          } else {
            for (var date in weekDays) {
              final dateStr = date.toIso8601String().split('T')[0];
              visibleKeys.add('${dateStr}_${shift.id}_${role.id}');
            }
          }
        }
      }

      // Also include any keys that are in _requirementCounts but aren't currently "visible"
      // (though usually they are bound to the current view)
      visibleKeys.addAll(_requirementCounts.keys);

      for (var key in visibleKeys) {
        final count = _requirementCounts[key] ?? 0;
        final parts = key.split('_');

        if (key.startsWith('dow_')) {
          updates.add(
            RequirementUpdate(
              dayOfWeek: int.parse(parts[1]),
              shiftDefId: int.parse(parts[2]),
              roleId: int.parse(parts[3]),
              minCount: count,
            ),
          );
        } else {
          updates.add(
            RequirementUpdate(
              date: DateTime.parse(parts[0]),
              shiftDefId: int.parse(parts[1]),
              roleId: int.parse(parts[2]),
              minCount: count,
            ),
          );
        }
      }

      await ref.read(apiServiceProvider).setRequirements(updates);
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('✓ Zapisano wymagania')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Błąd: $e')));
      }
    } finally {
      if (mounted) setState(() => _isSaving = false);
    }
  }

  int _getCount(DateTime? date, int? dow, int shiftId, int roleId) {
    final key =
        date != null
            ? '${date.toIso8601String().split('T')[0]}_${shiftId}_$roleId'
            : 'dow_${dow}_${shiftId}_$roleId';
    return _requirementCounts[key] ?? 0;
  }

  void _setCount(DateTime? date, int? dow, int shiftId, int roleId, int count) {
    final key =
        date != null
            ? '${date.toIso8601String().split('T')[0]}_${shiftId}_$roleId'
            : 'dow_${dow}_${shiftId}_$roleId';
    setState(() {
      if (count >= 0) {
        // Keep explicit 0 in map so we know it was touched, or just handle all visible cells in save
        _requirementCounts[key] = count;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final rolesAsync = ref.watch(rolesProvider);
    final shiftsAsync = ref.watch(shiftsProvider);
    final weekDays = List.generate(
      7,
      (i) => _selectedWeekStart.add(Duration(days: i)),
    );

    if (_isRequirementsLoading) {
      return const Center(child: CircularProgressIndicator());
    }

    return rolesAsync.when(
      data:
          (roles) => shiftsAsync.when(
            data:
                (shifts) => SingleChildScrollView(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    children: [
                      SegmentedButton<bool>(
                        segments: const [
                          ButtonSegment(
                            value: false,
                            label: Text('Daty', maxLines: 1, softWrap: false),
                            icon: Icon(Icons.calendar_month),
                          ),
                          ButtonSegment(
                            value: true,
                            label: Text('Tygodniowe', maxLines: 1, softWrap: false),
                            icon: Icon(Icons.repeat),
                          ),
                        ],
                        selected: {_isWeeklyMode},
                        onSelectionChanged:
                            (s) => setState(() => _isWeeklyMode = s.first),
                      ),
                      const SizedBox(height: 16),
                      if (!_isWeeklyMode)
                        Row(
                          mainAxisAlignment: MainAxisAlignment.spaceBetween,
                          children: [
                            IconButton(
                              icon: const Icon(Icons.chevron_left),
                              onPressed: () {
                                setState(
                                  () =>
                                      _selectedWeekStart = _selectedWeekStart
                                          .subtract(const Duration(days: 7)),
                                );
                                _loadRequirements();
                              },
                            ),
                            Text(
                              '${DateFormat('d MMM').format(_selectedWeekStart)} - ${DateFormat('d MMM').format(_selectedWeekEnd)}',
                              style: const TextStyle(
                                fontWeight: FontWeight.bold,
                              ),
                            ),
                            IconButton(
                              icon: const Icon(Icons.chevron_right),
                              onPressed: () {
                                setState(
                                  () =>
                                      _selectedWeekStart = _selectedWeekStart
                                          .add(const Duration(days: 7)),
                                );
                                _loadRequirements();
                              },
                            ),
                          ],
                        ),
                      const SizedBox(height: 16),
                      Card(
                        child: SingleChildScrollView(
                          scrollDirection: Axis.horizontal,
                          padding: const EdgeInsets.all(16),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                children: [
                                  const SizedBox(
                                    width: 100,
                                    child: Text(
                                      'Zmiana',
                                      style: TextStyle(
                                        fontWeight: FontWeight.bold,
                                      ),
                                    ),
                                  ),
                                  ...(_isWeeklyMode
                                          ? List.generate(7, (i) => i)
                                          : weekDays)
                                      .map(
                                        (d) => SizedBox(
                                          width: 60,
                                          child: Center(
                                            child: Text(
                                              _isWeeklyMode
                                                  ? [
                                                    'Pn',
                                                    'Wt',
                                                    'Śr',
                                                    'Cz',
                                                    'Pt',
                                                    'Sb',
                                                    'Nd',
                                                  ][d as int]
                                                  : DateFormat(
                                                    'EE dd',
                                                  ).format(d as DateTime),
                                              style: const TextStyle(
                                                fontSize: 12,
                                                fontWeight: FontWeight.bold,
                                              ),
                                            ),
                                          ),
                                        ),
                                      ),
                                ],
                              ),
                              const Divider(),
                              ...shifts.map(
                                (shift) => Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      shift.name,
                                      style: const TextStyle(
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                    ...roles.map(
                                      (role) => Row(
                                        children: [
                                          SizedBox(
                                            width: 100,
                                            child: Text(
                                              role.name,
                                              style: const TextStyle(
                                                fontSize: 12,
                                              ),
                                              overflow: TextOverflow.ellipsis,
                                            ),
                                          ),
                                          ...(_isWeeklyMode
                                                  ? List.generate(7, (i) => i)
                                                  : weekDays)
                                              .map((d) {
                                                final count =
                                                    _isWeeklyMode
                                                        ? _getCount(
                                                          null,
                                                          d as int,
                                                          shift.id,
                                                          role.id,
                                                        )
                                                        : _getCount(
                                                          d as DateTime,
                                                          null,
                                                          shift.id,
                                                          role.id,
                                                        );
                                                return SizedBox(
                                                  width: 60,
                                                  child: Center(
                                                    child: Row(
                                                      mainAxisSize:
                                                          MainAxisSize.min,
                                                      children: [
                                                        InkWell(
                                                          onTap:
                                                              () => _setCount(
                                                                _isWeeklyMode
                                                                    ? null
                                                                    : d as DateTime,
                                                                _isWeeklyMode
                                                                    ? d as int
                                                                    : null,
                                                                shift.id,
                                                                role.id,
                                                                count - 1,
                                                              ),
                                                          child: const Icon(
                                                            Icons.remove,
                                                            size: 16,
                                                          ),
                                                        ),
                                                        Text(
                                                          '$count',
                                                          style:
                                                              const TextStyle(
                                                                fontWeight:
                                                                    FontWeight
                                                                        .bold,
                                                              ),
                                                        ),
                                                        InkWell(
                                                          onTap:
                                                              () => _setCount(
                                                                _isWeeklyMode
                                                                    ? null
                                                                    : d as DateTime,
                                                                _isWeeklyMode
                                                                    ? d as int
                                                                    : null,
                                                                shift.id,
                                                                role.id,
                                                                count + 1,
                                                              ),
                                                          child: const Icon(
                                                            Icons.add,
                                                            size: 16,
                                                          ),
                                                        ),
                                                      ],
                                                    ),
                                                  ),
                                                );
                                              }),
                                        ],
                                      ),
                                    ),
                                    const Divider(),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                      const SizedBox(height: 16),
                      SizedBox(
                        width: double.infinity,
                        child: ElevatedButton.icon(
                          onPressed: _isSaving ? null : _saveRequirements,
                          icon: const Icon(Icons.save),
                          label: const Text('Zapisz wymagania'),
                        ),
                      ),
                    ],
                  ),
                ),
            loading: () => const Center(child: CircularProgressIndicator()),
            error: (e, s) => Text('Błąd: $e'),
          ),
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, s) => Text('Błąd: $e'),
    );
  }
}


