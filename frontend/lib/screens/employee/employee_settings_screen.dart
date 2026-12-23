import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';
import '../../models/models.dart';
import '../../providers/providers.dart';
import '../../utils/api_error_handler.dart';
import '../../utils/app_toast.dart';

class EmployeeSettingsScreen extends ConsumerStatefulWidget {
  const EmployeeSettingsScreen({super.key});

  @override
  ConsumerState<EmployeeSettingsScreen> createState() =>
      _EmployeeSettingsScreenState();
}

class _EmployeeSettingsScreenState
    extends ConsumerState<EmployeeSettingsScreen> {
  static const List<String> _dayLabels = [
    'Pon',
    'Wt',
    'Śr',
    'Czw',
    'Pt',
    'Sob',
    'Nd',
  ];

  static const List<String> _gcalPresets = [
    '{rola} - {restauracja}',
    '{rola} ({zmiana})',
    '{restauracja}: {rola}',
    '{zmiana} • {rola} ({godziny})',
  ];

  bool _initialized = false;
  bool _isSaving = false;
  bool _isSavingTemplate = false;
  bool _isSyncingCalendar = false;

  late TextEditingController _gcalTitleCtrl;
  bool _gcalIncludeRole = true;
  bool _gcalIncludeShiftName = true;
  bool _gcalIncludeRestaurantName = true;
  bool _gcalIncludeHours = true;
  bool _gcalIncludeCoworkers = false;
  bool _gcalIncludeAddress = true;
  int? _gcalReminderMinutes;

  String _defaultScheduleScope = 'my';
  String _defaultTeamViewMode = 'grid';
  int _defaultStartTab = 0;

  String _templateMode = 'manual'; // 'manual' | 'autofill' | 'auto_submit'

  bool _notifySchedulePublished = true;
  bool _notifyShiftChanges = true;
  bool _notifyGiveaways = true;
  bool _notifyLeaves = true;
  bool _notifyAvailabilityReminders = true;
  bool _notifyAnnouncements = true;
  bool _notifyAttendance = true;

  bool _preferLongerShifts = false;
  bool _preferRoleOrder = false;
  List<EmployeeAssignedRoleItem> _orderedRoles = [];
  double _maxShiftDurationHours = 8.0;

  // Template map keyed by "${dayOfWeek}_${shiftDefId}"
  final Map<String, AvailabilityStatus> _templateDraft = {};
  bool _templateLoaded = false;

  @override
  void initState() {
    super.initState();
    _gcalTitleCtrl = TextEditingController();
    _gcalTitleCtrl.addListener(() {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _gcalTitleCtrl.dispose();
    super.dispose();
  }

  void _applyLoadedPrefs(UserPreferencesModel p) {
    _gcalTitleCtrl.text = p.gcalTitleTemplate;
    _gcalIncludeRole = p.gcalIncludeRole;
    _gcalIncludeShiftName = p.gcalIncludeShiftName;
    _gcalIncludeRestaurantName = p.gcalIncludeRestaurantName;
    _gcalIncludeHours = p.gcalIncludeHours;
    _gcalIncludeCoworkers = p.gcalIncludeCoworkers;
    _gcalIncludeAddress = p.gcalIncludeAddress;
    _gcalReminderMinutes = p.gcalReminderMinutes;
    _defaultScheduleScope = p.defaultScheduleScope;
    _defaultTeamViewMode = p.defaultTeamViewMode;
    _defaultStartTab = p.defaultStartTab;
    if (p.useTemplateAsSolverFallback) {
      _templateMode = 'auto_submit';
    } else if (p.autoFillAvailabilityFromTemplate) {
      _templateMode = 'autofill';
    } else {
      _templateMode = 'manual';
    }
    _notifySchedulePublished = p.notifySchedulePublished;
    _notifyShiftChanges = p.notifyShiftChanges;
    _notifyGiveaways = p.notifyGiveaways;
    _notifyLeaves = p.notifyLeaves;
    _notifyAvailabilityReminders = p.notifyAvailabilityReminders;
    _notifyAnnouncements = p.notifyAnnouncements;
    _notifyAttendance = p.notifyAttendance;
    _preferLongerShifts = p.preferLongerShifts;
    _preferRoleOrder = p.preferRoleOrder;
    _orderedRoles = List<EmployeeAssignedRoleItem>.from(p.assignedRoles);
    _maxShiftDurationHours = p.maxShiftDurationHours;
    _initialized = true;
  }

  void _applyLoadedTemplate(List<RecurringAvailabilityItemModel> items) {
    _templateDraft.clear();
    for (final item in items) {
      _templateDraft['${item.dayOfWeek}_${item.shiftDefId}'] = item.status;
    }
    _templateLoaded = true;
  }

  String _formatHoursThreshold(double h) {
    return h == h.roundToDouble() ? h.toInt().toString() : h.toStringAsFixed(1);
  }

  String _renderPreviewTitle() {
    final sampleRole =
        _orderedRoles.isNotEmpty ? _orderedRoles.first.name : 'Barista';
    final raw = _gcalTitleCtrl.text.trim().isEmpty
        ? '{rola} - {restauracja}'
        : _gcalTitleCtrl.text.trim();
    return raw
        .replaceAll('{rola}', sampleRole)
        .replaceAll('{zmiana}', 'Poranna')
        .replaceAll('{restauracja}', 'Restauracja')
        .replaceAll('{godziny}', '08:00 - 16:00')
        // Backward compatibility for previously saved English placeholders
        .replaceAll('{role}', sampleRole)
        .replaceAll('{shift}', 'Poranna')
        .replaceAll('{restaurant}', 'Restauracja')
        .replaceAll('{hours}', '08:00 - 16:00')
        .trim();
  }

  String _renderPreviewDescription() {
    final sampleRole =
        _orderedRoles.isNotEmpty ? _orderedRoles.first.name : 'Barista';
    final lines = <String>[];
    if (_gcalIncludeRestaurantName) lines.add('Grafik pracy: Restauracja');
    if (_gcalIncludeRole) lines.add('Stanowisko: $sampleRole');
    if (_gcalIncludeShiftName) lines.add('Zmiana: Poranna');
    if (_gcalIncludeHours) lines.add('Godziny: 08:00 - 16:00');
    if (_gcalIncludeCoworkers) {
      lines.add('Na zmianie: Anna Kowalska, Jan Nowak');
    }
    return lines.join('\n');
  }

  Future<void> _savePreferences() async {
    setState(() => _isSaving = true);
    try {
      final api = ref.read(apiServiceProvider);
      final payload = {
        'gcal_title_template': _gcalTitleCtrl.text.trim().isEmpty
            ? '{rola} - {restauracja}'
            : _gcalTitleCtrl.text.trim(),
        'gcal_include_role': _gcalIncludeRole,
        'gcal_include_shift_name': _gcalIncludeShiftName,
        'gcal_include_restaurant_name': _gcalIncludeRestaurantName,
        'gcal_include_hours': _gcalIncludeHours,
        'gcal_include_coworkers': _gcalIncludeCoworkers,
        'gcal_include_address': _gcalIncludeAddress,
        'gcal_reminder_minutes': _gcalReminderMinutes,
        'default_schedule_scope': _defaultScheduleScope,
        'default_team_view_mode': _defaultTeamViewMode,
        'default_start_tab': _defaultStartTab,
        'auto_fill_availability_from_template': _templateMode == 'autofill',
        'use_template_as_solver_fallback': _templateMode == 'auto_submit',
        'notify_schedule_published': _notifySchedulePublished,
        'notify_shift_changes': _notifyShiftChanges,
        'notify_giveaways': _notifyGiveaways,
        'notify_leaves': _notifyLeaves,
        'notify_availability_reminders': _notifyAvailabilityReminders,
        'notify_announcements': _notifyAnnouncements,
        'notify_attendance': _notifyAttendance,
        'prefer_longer_shifts': _preferLongerShifts,
        'prefer_role_order': _preferRoleOrder,
        'preferred_role_ids': _orderedRoles.map((r) => r.id).toList(),
      };
      await api.updateEmployeePreferences(payload);
      ref.invalidate(employeePreferencesProvider);
      ref.invalidate(availabilityProvider);
      if (mounted) {
        AppToast.show(
          context,
          'Ustawienia i preferencje zapisane',
          type: ToastType.success,
        );
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          'Błąd zapisu: ${ApiErrorHandler.extractMessage(e)}',
          type: ToastType.error,
        );
      }
    } finally {
      if (mounted) setState(() => _isSaving = false);
    }
  }

  Future<void> _saveTemplate() async {
    setState(() => _isSavingTemplate = true);
    try {
      final items = <RecurringAvailabilityItemModel>[];
      _templateDraft.forEach((key, status) {
        final parts = key.split('_');
        if (parts.length == 2) {
          final dow = int.tryParse(parts[0]);
          final sid = int.tryParse(parts[1]);
          if (dow != null && sid != null) {
            items.add(
              RecurringAvailabilityItemModel(
                dayOfWeek: dow,
                shiftDefId: sid,
                status: status,
              ),
            );
          }
        }
      });
      await ref.read(apiServiceProvider).saveAvailabilityTemplate(items);
      ref.invalidate(availabilityTemplateProvider);
      ref.invalidate(availabilityProvider);
      if (mounted) {
        AppToast.show(
          context,
          'Stały szablon dyspozycyjności zapisany',
          type: ToastType.success,
        );
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          'Błąd zapisu szablonu: ${ApiErrorHandler.extractMessage(e)}',
          type: ToastType.error,
        );
      }
    } finally {
      if (mounted) setState(() => _isSavingTemplate = false);
    }
  }

  Future<void> _syncGoogleCalendarNow() async {
    setState(() => _isSyncingCalendar = true);
    try {
      final res = await ref.read(apiServiceProvider).syncGoogleCalendar();
      if (mounted) {
        final synced = res['synced'] ?? 0;
        AppToast.show(
          context,
          'Zsynchronizowano $synced zmian z Kalendarzem Google',
          type: ToastType.success,
        );
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          'Nie udało się zsynchronizować: ${ApiErrorHandler.extractMessage(e)}',
          type: ToastType.error,
        );
      }
    } finally {
      if (mounted) setState(() => _isSyncingCalendar = false);
    }
  }

  void _cycleTemplateCell(int dayOfWeek, int shiftId) {
    final key = '${dayOfWeek}_$shiftId';
    setState(() {
      final curr = _templateDraft[key];
      if (curr == null) {
        _templateDraft[key] = AvailabilityStatus.available;
      } else if (curr == AvailabilityStatus.available) {
        _templateDraft[key] = AvailabilityStatus.unavailable;
      } else {
        _templateDraft.remove(key);
      }
    });
  }

  void _moveRole(int oldIndex, int newIndex) {
    setState(() {
      if (newIndex < 0 || newIndex >= _orderedRoles.length) return;
      final item = _orderedRoles.removeAt(oldIndex);
      _orderedRoles.insert(newIndex, item);
    });
  }

  Widget _sectionCard({
    required IconData icon,
    required String title,
    String? subtitle,
    required List<Widget> children,
  }) {
    final cs = Theme.of(context).colorScheme;
    return Card(
      margin: const EdgeInsets.only(bottom: 16),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(icon, color: cs.primary, size: 22),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        style: GoogleFonts.outfit(
                          fontSize: 17,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      if (subtitle != null)
                        Text(
                          subtitle,
                          style: GoogleFonts.inter(
                            fontSize: 12.5,
                            color: Colors.grey.shade600,
                          ),
                        ),
                    ],
                  ),
                ),
              ],
            ),
            const Divider(height: 24),
            ...children,
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final prefsAsync = ref.watch(employeePreferencesProvider);
    final templateAsync = ref.watch(availabilityTemplateProvider);
    final shiftsAsync = ref.watch(shiftsProvider);

    if (prefsAsync.hasValue && !_initialized) {
      _applyLoadedPrefs(prefsAsync.value!);
    }
    if (templateAsync.hasValue && !_templateLoaded) {
      _applyLoadedTemplate(templateAsync.value!);
    }

    return Scaffold(
      appBar: AppBar(
        title: Text(
          'Ustawienia i preferencje',
          style: GoogleFonts.outfit(fontWeight: FontWeight.bold),
        ),
        actions: [
          if (_initialized)
            Padding(
              padding: const EdgeInsets.only(right: 12),
              child: FilledButton.icon(
                onPressed: _isSaving ? null : _savePreferences,
                icon: _isSaving
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: Colors.white,
                        ),
                      )
                    : const Icon(Icons.save_outlined, size: 18),
                label: const Text('Zapisz'),
              ),
            ),
        ],
      ),
      body: prefsAsync.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (e, _) => Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Text('Błąd ładowania ustawień: $e'),
          ),
        ),
        data: (prefs) {
          if (!_initialized) {
            _applyLoadedPrefs(prefs);
          }
          if (templateAsync.hasValue && !_templateLoaded) {
            _applyLoadedTemplate(templateAsync.value!);
          }
          final maxHLabel = _formatHoursThreshold(_maxShiftDurationHours);

          return Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 860),
              child: ListView(
                padding: const EdgeInsets.fromLTRB(16, 16, 16, 96),
                children: [
                  // 1. Google Calendar
                  _sectionCard(
                    icon: Icons.calendar_month_outlined,
                    title: 'Kalendarz Google',
                    subtitle:
                        'Dostosuj tytuł, opis i przypomnienia dla synchronizowanych zmian.',
                    children: [
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: Colors.teal.shade50,
                          borderRadius: BorderRadius.circular(10),
                          border: Border.all(color: Colors.teal.shade200),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              'Podgląd wydarzenia',
                              style: TextStyle(
                                fontSize: 11.5,
                                fontWeight: FontWeight.w600,
                                color: Colors.teal.shade800,
                              ),
                            ),
                            const SizedBox(height: 4),
                            Text(
                              _renderPreviewTitle(),
                              style: GoogleFonts.inter(
                                fontSize: 14.5,
                                fontWeight: FontWeight.w700,
                                color: const Color(0xFF0F172A),
                              ),
                            ),
                            if (_renderPreviewDescription().isNotEmpty) ...[
                              const SizedBox(height: 4),
                              Text(
                                _renderPreviewDescription(),
                                style: GoogleFonts.inter(
                                  fontSize: 12.5,
                                  color: Colors.blueGrey.shade800,
                                ),
                              ),
                            ],
                          ],
                        ),
                      ),
                      const SizedBox(height: 12),
                      TextField(
                        controller: _gcalTitleCtrl,
                        decoration: const InputDecoration(
                          labelText: 'Szablon tytułu wydarzenia',
                          hintText: '{rola} - {restauracja}',
                        ),
                      ),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: _gcalPresets
                            .map(
                              (preset) => ChoiceChip(
                                label: Text(preset),
                                selected: _gcalTitleCtrl.text.trim() == preset,
                                onSelected: (_) {
                                  _gcalTitleCtrl.text = preset;
                                },
                              ),
                            )
                            .toList(),
                      ),
                      const SizedBox(height: 12),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Stanowisko w opisie'),
                        value: _gcalIncludeRole,
                        onChanged: (v) => setState(() => _gcalIncludeRole = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Nazwa zmiany w opisie'),
                        value: _gcalIncludeShiftName,
                        onChanged:
                            (v) => setState(() => _gcalIncludeShiftName = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Nazwa lokalu w opisie'),
                        value: _gcalIncludeRestaurantName,
                        onChanged: (v) =>
                            setState(() => _gcalIncludeRestaurantName = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Godziny zmiany w opisie'),
                        value: _gcalIncludeHours,
                        onChanged: (v) => setState(() => _gcalIncludeHours = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Pokaż kto jest na zmianie (w opisie)'),
                        value: _gcalIncludeCoworkers,
                        onChanged:
                            (v) => setState(() => _gcalIncludeCoworkers = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Adres lokalu jako lokalizacja'),
                        value: _gcalIncludeAddress,
                        onChanged:
                            (v) => setState(() => _gcalIncludeAddress = v),
                      ),
                      const SizedBox(height: 8),
                      DropdownButtonFormField<int?>(
                        value: _gcalReminderMinutes,
                        decoration: const InputDecoration(
                          labelText: 'Przypomnienie w kalendarzu',
                        ),
                        items: const [
                          DropdownMenuItem<int?>(
                            value: null,
                            child: Text('Domyślne ustawienia Google Calendar'),
                          ),
                          DropdownMenuItem<int?>(
                            value: 0,
                            child: Text('Brak przypomnienia'),
                          ),
                          DropdownMenuItem<int?>(
                            value: 15,
                            child: Text('15 minut przed zmianą'),
                          ),
                          DropdownMenuItem<int?>(
                            value: 30,
                            child: Text('30 minut przed zmianą'),
                          ),
                          DropdownMenuItem<int?>(
                            value: 60,
                            child: Text('1 godzinę przed zmianą'),
                          ),
                          DropdownMenuItem<int?>(
                            value: 120,
                            child: Text('2 godziny przed zmianą'),
                          ),
                          DropdownMenuItem<int?>(
                            value: 1440,
                            child: Text('1 dzień przed zmianą'),
                          ),
                        ],
                        onChanged:
                            (v) => setState(() => _gcalReminderMinutes = v),
                      ),
                      const SizedBox(height: 12),
                      OutlinedButton.icon(
                        onPressed:
                            _isSyncingCalendar ? null : _syncGoogleCalendarNow,
                        icon: _isSyncingCalendar
                            ? const SizedBox(
                                width: 16,
                                height: 16,
                                child: CircularProgressIndicator(strokeWidth: 2),
                              )
                            : const Icon(Icons.sync, size: 18),
                        label: const Text('Zsynchronizuj przyszłe zmiany'),
                      ),
                    ],
                  ),

                  // 2. Solver personal preferences
                  _sectionCard(
                    icon: Icons.tune_outlined,
                    title: 'Preferencje grafiku i ról',
                    subtitle:
                        'Ustawienia brane pod uwagę podczas automatycznego układania grafiku.',
                    children: [
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(
                          'Zezwalaj na zmiany dłuższe niż $maxHLabel h',
                        ),
                        subtitle: Text(
                          'Domyślnie grafik przydziela maksymalnie tyle godzin dziennie, ile trwa najdłuższa zmiana ($maxHLabel h). Zaznaczenie daje zgodę na przydzielenie dwóch zmian jednego dnia, gdy wymaga tego obsada.',
                        ),
                        value: _preferLongerShifts,
                        onChanged:
                            (v) => setState(() => _preferLongerShifts = v),
                      ),
                      if (_orderedRoles.length > 1) ...[
                        const Divider(height: 16),
                        CheckboxListTile(
                          contentPadding: EdgeInsets.zero,
                          controlAffinity: ListTileControlAffinity.leading,
                          title: const Text('Preferuj role w kolejności'),
                          subtitle: const Text(
                            'Gdy zaznaczone, zastępuje równomierną rotację 50/50 i premiuje role wyżej na liście. Gdy odznaczone, generator nadal rotuje role równo.',
                          ),
                          value: _preferRoleOrder,
                          onChanged: (v) =>
                              setState(() => _preferRoleOrder = v ?? false),
                        ),
                        if (_preferRoleOrder) ...[
                          const SizedBox(height: 6),
                          ...List.generate(_orderedRoles.length, (idx) {
                            final role = _orderedRoles[idx];
                            return Card(
                              key: ValueKey('pref_role_${role.id}'),
                              margin: const EdgeInsets.only(bottom: 6),
                              color: Colors.grey.shade50,
                              child: ListTile(
                                dense: true,
                                leading: CircleAvatar(
                                  radius: 13,
                                  child: Text(
                                    '${idx + 1}',
                                    style: const TextStyle(fontSize: 12),
                                  ),
                                ),
                                title: Text(
                                  role.name,
                                  style: const TextStyle(
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                trailing: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    IconButton(
                                      tooltip: 'Przesuń w górę',
                                      icon: const Icon(Icons.arrow_upward, size: 18),
                                      onPressed: idx == 0
                                          ? null
                                          : () => _moveRole(idx, idx - 1),
                                    ),
                                    IconButton(
                                      tooltip: 'Przesuń w dół',
                                      icon: const Icon(Icons.arrow_downward, size: 18),
                                      onPressed: idx == _orderedRoles.length - 1
                                          ? null
                                          : () => _moveRole(idx, idx + 1),
                                    ),
                                  ],
                                ),
                              ),
                            );
                          }),
                        ],
                      ],
                    ],
                  ),

                  // 3. Recurring weekly availability template
                  _sectionCard(
                    icon: Icons.repeat_rounded,
                    title: 'Stała dyspozycyjność (szablon Pon-Nd)',
                    subtitle:
                        'Klikaj komórki: brak → Chcę (zielony) → Nie mogę (czerwony). Możesz potem jednym klikiem wczytać szablon w zakładce Dostępność.',
                    children: [
                      ...[
                        (
                          value: 'manual',
                          title: 'Tylko szablon',
                          subtitle:
                              'Szablon jest zapisany do ręcznego wczytania przyciskiem w zakładce Dostępność. Puste tygodnie pozostają niezłożone.',
                        ),
                        (
                          value: 'autofill',
                          title: 'Automatycznie wypełniaj (bez zapisu)',
                          subtitle:
                              'Po otwarciu pustego tygodnia szablon wypełnia siatkę jako wersję roboczą - musisz kliknąć Zapisz, aby złożyć dyspozycyjność.',
                        ),
                        (
                          value: 'auto_submit',
                          title:
                              'Automatycznie składaj dyspozycyjność według szablonu',
                          subtitle:
                              'Pusty tydzień jest automatycznie złożony według szablonu (tak samo widoczny dla Ciebie, managera i generatora). Ręczne zapisanie tygodnia zawsze ma pierwszeństwo.',
                        ),
                      ].map((opt) {
                        final selected = _templateMode == opt.value;
                        final primary = Theme.of(context).colorScheme.primary;
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: InkWell(
                            borderRadius: BorderRadius.circular(10),
                            onTap: () =>
                                setState(() => _templateMode = opt.value),
                            child: Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 12,
                                vertical: 10,
                              ),
                              decoration: BoxDecoration(
                                color: selected
                                    ? primary.withValues(alpha: 0.06)
                                    : Colors.transparent,
                                borderRadius: BorderRadius.circular(10),
                                border: Border.all(
                                  color: selected
                                      ? primary
                                      : Colors.grey.shade300,
                                  width: selected ? 1.5 : 1,
                                ),
                              ),
                              child: Row(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Icon(
                                    selected
                                        ? Icons.radio_button_checked
                                        : Icons.radio_button_unchecked,
                                    color: selected
                                        ? primary
                                        : Colors.grey.shade600,
                                    size: 20,
                                  ),
                                  const SizedBox(width: 10),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          opt.title,
                                          style: GoogleFonts.inter(
                                            fontWeight: selected
                                                ? FontWeight.w600
                                                : FontWeight.w500,
                                            fontSize: 13.5,
                                          ),
                                        ),
                                        const SizedBox(height: 2),
                                        Text(
                                          opt.subtitle,
                                          style: GoogleFonts.inter(
                                            fontSize: 12,
                                            color: Colors.grey.shade600,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        );
                      }),
                      const SizedBox(height: 10),
                      shiftsAsync.when(
                        loading: () => const Padding(
                          padding: EdgeInsets.all(16),
                          child: Center(child: CircularProgressIndicator()),
                        ),
                        error: (e, _) => Text('Nie udało się pobrać zmian: $e'),
                        data: (shifts) {
                          if (shifts.isEmpty) {
                            return const Text('Brak zmian przypisanych do Twoich ról.');
                          }
                          return Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              SingleChildScrollView(
                                scrollDirection: Axis.horizontal,
                                child: Table(
                                  defaultColumnWidth:
                                      const FixedColumnWidth(54),
                                  columnWidths: const {
                                    0: FixedColumnWidth(135),
                                  },
                                  border: TableBorder.all(
                                    color: Colors.grey.shade200,
                                  ),
                                  children: [
                                    TableRow(
                                      decoration: BoxDecoration(
                                        color: Colors.grey.shade100,
                                      ),
                                      children: [
                                        const Padding(
                                          padding: EdgeInsets.all(8),
                                          child: Text(
                                            'Zmiana',
                                            style: TextStyle(
                                              fontWeight: FontWeight.bold,
                                              fontSize: 12,
                                            ),
                                          ),
                                        ),
                                        ..._dayLabels.map(
                                          (d) => Padding(
                                            padding: const EdgeInsets.all(8),
                                            child: Center(
                                              child: Text(
                                                d,
                                                style: const TextStyle(
                                                  fontWeight: FontWeight.bold,
                                                  fontSize: 12,
                                                ),
                                              ),
                                            ),
                                          ),
                                        ),
                                      ],
                                    ),
                                    ...shifts.map((shift) {
                                      return TableRow(
                                        children: [
                                          Padding(
                                            padding: const EdgeInsets.all(8),
                                            child: Column(
                                              crossAxisAlignment:
                                                  CrossAxisAlignment.start,
                                              children: [
                                                Text(
                                                  shift.name,
                                                  style: const TextStyle(
                                                    fontSize: 12,
                                                    fontWeight: FontWeight.w600,
                                                  ),
                                                ),
                                                Text(
                                                  '${shift.startTime.substring(0, 5)}-${shift.endTime.substring(0, 5)}',
                                                  style: TextStyle(
                                                    fontSize: 10.5,
                                                    color: Colors.grey.shade600,
                                                  ),
                                                ),
                                              ],
                                            ),
                                          ),
                                          ...List.generate(7, (dow) {
                                            final st = _templateDraft[
                                                '${dow}_${shift.id}'];
                                            final Color bg;
                                            final IconData? icon;
                                            if (st ==
                                                AvailabilityStatus.available) {
                                              bg = Colors.green.shade100;
                                              icon = Icons.check;
                                            } else if (st ==
                                                AvailabilityStatus
                                                    .unavailable) {
                                              bg = Colors.red.shade100;
                                              icon = Icons.block;
                                            } else {
                                              bg = Colors.transparent;
                                              icon = Icons.add;
                                            }
                                            return InkWell(
                                              onTap: () => _cycleTemplateCell(
                                                dow,
                                                shift.id,
                                              ),
                                              child: Container(
                                                height: 44,
                                                color: bg,
                                                alignment: Alignment.center,
                                                child: Icon(
                                                  icon,
                                                  size: 16,
                                                  color: st ==
                                                          AvailabilityStatus
                                                              .available
                                                      ? Colors.green.shade800
                                                      : st ==
                                                              AvailabilityStatus
                                                                  .unavailable
                                                          ? Colors.red.shade800
                                                          : Colors.grey.shade400,
                                                ),
                                              ),
                                            );
                                          }),
                                        ],
                                      );
                                    }),
                                  ],
                                ),
                              ),
                              const SizedBox(height: 12),
                              Row(
                                children: [
                                  FilledButton.tonalIcon(
                                    onPressed: _isSavingTemplate
                                        ? null
                                        : _saveTemplate,
                                    icon: _isSavingTemplate
                                        ? const SizedBox(
                                            width: 14,
                                            height: 14,
                                            child: CircularProgressIndicator(
                                              strokeWidth: 2,
                                            ),
                                          )
                                        : const Icon(Icons.save, size: 18),
                                    label: const Text('Zapisz stały szablon'),
                                  ),
                                  const SizedBox(width: 8),
                                  if (_templateDraft.isNotEmpty)
                                    TextButton(
                                      onPressed: () => setState(
                                        () => _templateDraft.clear(),
                                      ),
                                      child: const Text('Wyczyść siatkę'),
                                    ),
                                ],
                              ),
                            ],
                          );
                        },
                      ),
                    ],
                  ),

                  // 4. Default views
                  _sectionCard(
                    icon: Icons.dashboard_customize_outlined,
                    title: 'Domyślne widoki',
                    subtitle: 'Wybierz, jak aplikacja otwiera się po uruchomieniu.',
                    children: [
                      DropdownButtonFormField<int>(
                        value: _defaultStartTab,
                        decoration: const InputDecoration(
                          labelText: 'Zakładka startowa',
                        ),
                        items: const [
                          DropdownMenuItem(value: 0, child: Text('Home / Grafik')),
                          DropdownMenuItem(value: 1, child: Text('Dostępność')),
                          DropdownMenuItem(value: 2, child: Text('Obecność')),
                          DropdownMenuItem(value: 3, child: Text('Giełda zmian')),
                          DropdownMenuItem(value: 4, child: Text('Operacje')),
                        ],
                        onChanged: (v) {
                          if (v != null) setState(() => _defaultStartTab = v);
                        },
                      ),
                      const SizedBox(height: 12),
                      DropdownButtonFormField<String>(
                        value: _defaultScheduleScope,
                        decoration: const InputDecoration(
                          labelText: 'Domyślny zakres grafiku',
                        ),
                        items: const [
                          DropdownMenuItem(
                            value: 'my',
                            child: Text('Moje zmiany'),
                          ),
                          DropdownMenuItem(
                            value: 'team',
                            child: Text('Cała załoga'),
                          ),
                        ],
                        onChanged: (v) {
                          if (v != null) {
                            setState(() => _defaultScheduleScope = v);
                          }
                        },
                      ),
                      const SizedBox(height: 12),
                      DropdownButtonFormField<String>(
                        value: _defaultTeamViewMode,
                        decoration: const InputDecoration(
                          labelText: 'Domyślny widok całej załogi',
                        ),
                        items: const [
                          DropdownMenuItem(
                            value: 'grid',
                            child: Text('Siatka tygodniowa'),
                          ),
                          DropdownMenuItem(
                            value: 'list',
                            child: Text('Lista dzienna'),
                          ),
                        ],
                        onChanged: (v) {
                          if (v != null) {
                            setState(() => _defaultTeamViewMode = v);
                          }
                        },
                      ),
                    ],
                  ),

                  // 5. Granular notifications
                  _sectionCard(
                    icon: Icons.notifications_active_outlined,
                    title: 'Powiadomienia',
                    subtitle:
                        'Wybierz tylko te kategorie, które chcesz otrzymywać (push i dzwonek w aplikacji).',
                    children: [
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Nowy / opublikowany grafik'),
                        value: _notifySchedulePublished,
                        onChanged: (v) =>
                            setState(() => _notifySchedulePublished = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Zmiany w moim grafiku'),
                        value: _notifyShiftChanges,
                        onChanged:
                            (v) => setState(() => _notifyShiftChanges = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Giełda zmian i wymiany'),
                        value: _notifyGiveaways,
                        onChanged: (v) => setState(() => _notifyGiveaways = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Wnioski urlopowe'),
                        value: _notifyLeaves,
                        onChanged: (v) => setState(() => _notifyLeaves = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Przypomnienia o dyspozycyjności'),
                        value: _notifyAvailabilityReminders,
                        onChanged: (v) =>
                            setState(() => _notifyAvailabilityReminders = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Ogłoszenia zespołu'),
                        value: _notifyAnnouncements,
                        onChanged:
                            (v) => setState(() => _notifyAnnouncements = v),
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text('Przypomnienia o obecności'),
                        value: _notifyAttendance,
                        onChanged: (v) => setState(() => _notifyAttendance = v),
                      ),
                    ],
                  ),

                  const SizedBox(height: 8),
                  FilledButton.icon(
                    onPressed: _isSaving ? null : _savePreferences,
                    icon: const Icon(Icons.save_outlined),
                    label: const Text('Zapisz wszystkie ustawienia'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size.fromHeight(48),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}
