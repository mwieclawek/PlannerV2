import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:intl/intl.dart';
import '../models/models.dart';
import '../providers/providers.dart';
import '../screens/employee/employee_settings_screen.dart';
import '../utils/app_toast.dart';

class AvailabilityGrid extends ConsumerStatefulWidget {
  final DateTime weekStart;
  final List<ShiftDefinition> shifts;

  const AvailabilityGrid({
    super.key,
    required this.weekStart,
    required this.shifts,
  });

  @override
  ConsumerState<AvailabilityGrid> createState() => AvailabilityGridState();
}

class AvailabilityGridState extends ConsumerState<AvailabilityGrid> {
  final Map<String, AvailabilityStatus> _localAvailability = {};
  final Set<String> _leaveBlockedDates = {};

  // Multi-week draft buffer keyed by Monday ISO date (YYYY-MM-DD)
  final Map<String, Map<String, AvailabilityStatus>> _draftByWeek = {};
  final Set<String> _dirtyWeeks = {};
  final Set<String> _manualDirtyWeeks = {};
  final Set<String> _templateOnlyWeeks = {};
  final Map<String, DateTime> _dirtyWeekStarts = {};
  final Map<String, Set<String>> _leaveBlockedByWeek = {};
  final Map<String, Map<String, AvailabilityStatus>> _savedByWeek = {};
  final Map<String, bool> _hasExistingByWeek = {};

  bool _isEditing = false;
  bool _hasExistingData = false;
  bool _isSaving = false;

  bool get hasUnsavedChanges => _dirtyWeeks.isNotEmpty;
  int get dirtyWeeksCount => _dirtyWeeks.length;

  String _weekKeyFor(DateTime weekStart) =>
      DateFormat('yyyy-MM-dd').format(DateTime(weekStart.year, weekStart.month, weekStart.day));

  String get _currentWeekKey => _weekKeyFor(widget.weekStart);

  void _syncUnsavedProvider() {
    final dirty = _dirtyWeeks.isNotEmpty;
    Future.microtask(() {
      if (!mounted) return;
      ref.read(hasUnsavedAvailabilityChangesProvider.notifier).state = dirty;
    });
  }

  @override
  void initState() {
    super.initState();
    _loadAvailability();
  }

  @override
  void didUpdateWidget(AvailabilityGrid oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (_weekKeyFor(oldWidget.weekStart) != _currentWeekKey) {
      _loadAvailability();
    }
  }

  void _loadAvailability() async {
    final weekStart = DateTime(
      widget.weekStart.year,
      widget.weekStart.month,
      widget.weekStart.day,
    );
    final weekEnd = weekStart.add(const Duration(days: 6));
    final weekKey = _weekKeyFor(weekStart);
    final dateRange = DateRange(weekStart, weekEnd);

    try {
      final results = await Future.wait([
        ref.read(availabilityProvider(dateRange).future),
        ref.read(myLeaveRequestsProvider.future),
      ]);

      final availabilities = results[0] as List<Availability>;
      final leaveRequests = results[1] as List<LeaveRequest>;

      if (!mounted) return;

      final savedMap = <String, AvailabilityStatus>{};
      for (final avail in availabilities) {
        final key =
            '${avail.date.toIso8601String().split('T')[0]}_${avail.shiftDefId}';
        savedMap[key] = avail.status;
      }

      final blockedSet = <String>{};
      for (final req in leaveRequests) {
        if (req.status == 'APPROVED' || req.status == 'PENDING') {
          DateTime curr = DateTime.parse(req.startDate);
          DateTime end = DateTime.parse(req.endDate);
          while (curr.isBefore(end) || curr.isAtSameMomentAs(end)) {
            if (!curr.isBefore(weekStart) && !curr.isAfter(weekEnd)) {
              blockedSet.add(curr.toIso8601String().split('T')[0]);
            }
            curr = curr.add(const Duration(days: 1));
          }
        }
      }

      int userAvailCount = 0;
      for (final avail in availabilities) {
        if (!blockedSet.contains(avail.date.toIso8601String().split('T')[0])) {
          userAvailCount++;
        }
      }

      _savedByWeek[weekKey] = savedMap;
      _leaveBlockedByWeek[weekKey] = blockedSet;
      _hasExistingByWeek[weekKey] = userAvailCount > 0;

      // Ignore stale async response if user already navigated to another week
      if (_currentWeekKey != weekKey) return;

      setState(() {
        _leaveBlockedDates
          ..clear()
          ..addAll(blockedSet);
        _hasExistingData = userAvailCount > 0;

        if (_draftByWeek.containsKey(weekKey)) {
          _localAvailability
            ..clear()
            ..addAll(_draftByWeek[weekKey]!);
          _isEditing = true;
        } else {
          _localAvailability
            ..clear()
            ..addAll(savedMap);
          _isEditing = !_hasExistingData;
        }
      });

      // Auto-fill empty weeks from recurring template if enabled in preferences
      if (!_draftByWeek.containsKey(weekKey) && !_hasExistingData) {
        try {
          final prefs = await ref.read(employeePreferencesProvider.future);
          if (prefs.autoFillAvailabilityFromTemplate &&
              !prefs.useTemplateAsSolverFallback &&
              mounted &&
              _currentWeekKey == weekKey &&
              !_draftByWeek.containsKey(weekKey)) {
            await _loadTemplateIntoCurrentWeek(silentIfEmpty: true);
          }
        } catch (_) {}
      }
      _syncUnsavedProvider();
    } catch (_) {
      if (!mounted || _currentWeekKey != weekKey) return;
      if (_draftByWeek.containsKey(weekKey)) {
        setState(() {
          _localAvailability
            ..clear()
            ..addAll(_draftByWeek[weekKey]!);
          _isEditing = true;
        });
      }
    }
  }

  String _getKey(DateTime date, int shiftId) {
    return '${date.toIso8601String().split('T')[0]}_$shiftId';
  }

  AvailabilityStatus _getStatus(DateTime date, int shiftId) {
    return _localAvailability[_getKey(date, shiftId)] ??
        AvailabilityStatus.unavailable;
  }

  void _markCurrentWeekDirty({bool isManual = true}) {
    final weekKey = _currentWeekKey;
    _draftByWeek[weekKey] = Map<String, AvailabilityStatus>.from(
      _localAvailability,
    );
    _dirtyWeeks.add(weekKey);
    if (isManual) {
      _manualDirtyWeeks.add(weekKey);
      _templateOnlyWeeks.remove(weekKey);
    } else if (!_manualDirtyWeeks.contains(weekKey)) {
      _templateOnlyWeeks.add(weekKey);
    }
    _dirtyWeekStarts[weekKey] = DateTime(
      widget.weekStart.year,
      widget.weekStart.month,
      widget.weekStart.day,
    );
    _syncUnsavedProvider();
  }

  void _toggleStatus(DateTime date, int shiftId) {
    if (!_isEditing) return; // Block toggles when not editing
    final dateStr = date.toIso8601String().split('T')[0];
    if (_leaveBlockedDates.contains(dateStr)) return; // Block on leave days

    final key = _getKey(date, shiftId);
    final currentStatus = _getStatus(date, shiftId);

    final newStatus =
        currentStatus == AvailabilityStatus.unavailable
            ? AvailabilityStatus.available
            : AvailabilityStatus.unavailable;

    setState(() {
      _localAvailability[key] = newStatus;
      _markCurrentWeekDirty();
    });
  }

  void _setAllPreferred() {
    setState(() {
      for (int i = 0; i < 7; i++) {
        final date = widget.weekStart.add(Duration(days: i));
        final dateStr = date.toIso8601String().split('T')[0];
        if (_leaveBlockedDates.contains(dateStr)) continue;

        for (final shift in widget.shifts) {
          final dayIndex = date.weekday - 1;
          if (shift.applicableDays.contains(dayIndex)) {
            final key = _getKey(date, shift.id);
            _localAvailability[key] = AvailabilityStatus.available;
          }
        }
      }
      _markCurrentWeekDirty();
    });
  }

  /// Discard all unsaved drafts across all weeks and revert current week view.
  void discardAllDrafts() {
    final weekKey = _currentWeekKey;
    final saved = _savedByWeek[weekKey] ?? const {};
    final hasExisting = _hasExistingByWeek[weekKey] ?? false;

    setState(() {
      _draftByWeek.clear();
      _dirtyWeeks.clear();
      _manualDirtyWeeks.clear();
      _templateOnlyWeeks.clear();
      _dirtyWeekStarts.clear();
      _localAvailability
        ..clear()
        ..addAll(saved);
      _hasExistingData = hasExisting;
      _isEditing = !hasExisting;
    });
    _syncUnsavedProvider();
  }

  List<String> _computePrimarySaveWeeks() {
    final sorted = _dirtyWeeks.toList()..sort();
    if (_manualDirtyWeeks.isNotEmpty) {
      final sortedManual = _manualDirtyWeeks.toList()..sort();
      final lastManual = sortedManual.last;
      final selected = sorted
          .where(
            (w) =>
                w.compareTo(lastManual) <= 0 && !_templateOnlyWeeks.contains(w),
          )
          .toList();
      if (selected.isNotEmpty) return selected;
    }
    final upToCurrent =
        sorted.where((w) => w.compareTo(_currentWeekKey) <= 0).toList();
    if (upToCurrent.isNotEmpty) return upToCurrent;
    return sorted;
  }

  String _formatLastDirtyWeekLabel() {
    final sorted = _dirtyWeeks.toList()..sort();
    if (sorted.isEmpty) return '';
    final lastKey = sorted.last;
    final dt = _dirtyWeekStarts[lastKey];
    if (dt == null) return lastKey;
    final endDt = dt.add(const Duration(days: 6));
    return DateFormat('d MMM', 'pl_PL').format(endDt);
  }

  /// Save all dirty weeks in a single batched API call and invalidate cached providers.
  Future<bool> saveAllDrafts() => _saveChanges();

  Future<bool> _saveChanges({
    List<String>? onlyWeeks,
    bool dropRemainingTemplateOnly = false,
  }) async {
    if (_dirtyWeeks.isEmpty || _isSaving) return false;

    final weeksToSave =
        (onlyWeeks != null && onlyWeeks.isNotEmpty
                ? onlyWeeks.where(_dirtyWeeks.contains).toList()
                : _dirtyWeeks.toList())
            ..sort();
    if (weeksToSave.isEmpty) return false;

    setState(() => _isSaving = true);
    final updates = <AvailabilityUpdate>[];

    for (final weekKey in weeksToSave) {
      final weekStart = _dirtyWeekStarts[weekKey];
      if (weekStart == null) continue;
      final draftMap = _draftByWeek[weekKey] ?? const {};
      final blockedDates = _leaveBlockedByWeek[weekKey] ?? const {};

      for (int i = 0; i < 7; i++) {
        final date = weekStart.add(Duration(days: i));
        final dateStr = date.toIso8601String().split('T')[0];
        if (blockedDates.contains(dateStr)) continue;

        for (final shift in widget.shifts) {
          final key = _getKey(date, shift.id);
          final status = draftMap[key] ?? AvailabilityStatus.unavailable;
          updates.add(
            AvailabilityUpdate(date: date, shiftDefId: shift.id, status: status),
          );
        }
      }
    }

    try {
      await ref.read(apiServiceProvider).updateAvailability(updates);

      // Invalidate cached availability provider for every saved week
      for (final weekKey in weeksToSave) {
        final ws = _dirtyWeekStarts[weekKey];
        if (ws != null) {
          _savedByWeek[weekKey] = Map<String, AvailabilityStatus>.from(
            _draftByWeek[weekKey] ?? const {},
          );
          _hasExistingByWeek[weekKey] = true;
          ref.invalidate(
            availabilityProvider(DateRange(ws, ws.add(const Duration(days: 6)))),
          );
        }
      }

      if (mounted) {
        final savedCount = weeksToSave.length;
        setState(() {
          for (final wk in weeksToSave) {
            _draftByWeek.remove(wk);
            _dirtyWeeks.remove(wk);
            _manualDirtyWeeks.remove(wk);
            _templateOnlyWeeks.remove(wk);
            _dirtyWeekStarts.remove(wk);
          }
          if (dropRemainingTemplateOnly) {
            final toDrop = _templateOnlyWeeks.toList();
            for (final wk in toDrop) {
              _draftByWeek.remove(wk);
              _dirtyWeeks.remove(wk);
              _templateOnlyWeeks.remove(wk);
              _dirtyWeekStarts.remove(wk);
            }
          }
          if (weeksToSave.contains(_currentWeekKey)) {
            _hasExistingData = true;
            _isEditing = false;
          } else if (!_dirtyWeeks.contains(_currentWeekKey)) {
            final saved = _savedByWeek[_currentWeekKey] ?? const {};
            final hasExisting = _hasExistingByWeek[_currentWeekKey] ?? false;
            _localAvailability
              ..clear()
              ..addAll(saved);
            _hasExistingData = hasExisting;
            _isEditing = !hasExisting;
          }
          _isSaving = false;
        });
        _syncUnsavedProvider();
        AppToast.show(
          context,
          savedCount > 1
              ? 'Dostępność zapisana ($savedCount tyg.)'
              : 'Dostępność zapisana',
          type: ToastType.success,
        );
      }
      return true;
    } catch (e) {
      if (mounted) {
        setState(() => _isSaving = false);
        AppToast.show(context, 'Błąd zapisu: $e', type: ToastType.error);
      }
      return false;
    }
  }

  Future<void> _loadTemplateIntoCurrentWeek({bool silentIfEmpty = false}) async {
    try {
      final template = await ref.read(availabilityTemplateProvider.future);
      if (!mounted) return;
      if (template.isEmpty) {
        if (!silentIfEmpty) {
          AppToast.show(
            context,
            'Brak zapisanego stałego szablonu - ustaw go w preferencjach',
            type: ToastType.info,
          );
        }
        return;
      }

      final weekStart = DateTime(
        widget.weekStart.year,
        widget.weekStart.month,
        widget.weekStart.day,
      );
      final weekKey = _weekKeyFor(weekStart);
      final blocked = _leaveBlockedByWeek[weekKey] ?? _leaveBlockedDates;
      final shiftIds = widget.shifts.map((s) => s.id).toSet();

      final newDraft = Map<String, AvailabilityStatus>.from(_localAvailability);
      int applied = 0;
      for (int i = 0; i < 7; i++) {
        final d = weekStart.add(Duration(days: i));
        final dStr = d.toIso8601String().split('T')[0];
        if (blocked.contains(dStr)) continue;
        final dow = d.weekday - 1; // 0=Mon .. 6=Sun
        for (final item in template) {
          if (item.dayOfWeek == dow && shiftIds.contains(item.shiftDefId)) {
            newDraft['${dStr}_${item.shiftDefId}'] = item.status;
            applied++;
          }
        }
      }

      if (applied == 0) {
        if (!silentIfEmpty) {
          AppToast.show(
            context,
            'Szablon nie zawiera zmian pasujących do tego tygodnia',
            type: ToastType.info,
          );
        }
        return;
      }

      setState(() {
        _localAvailability
          ..clear()
          ..addAll(newDraft);
        _draftByWeek[weekKey] = Map<String, AvailabilityStatus>.from(newDraft);
        _dirtyWeeks.add(weekKey);
        if (!_manualDirtyWeeks.contains(weekKey)) {
          _templateOnlyWeeks.add(weekKey);
        }
        _dirtyWeekStarts[weekKey] = weekStart;
        _isEditing = true;
      });
      _syncUnsavedProvider();
      AppToast.show(
        context,
        'Wczytano stały szablon ($applied pozycji) - kliknij Zapisz',
        type: ToastType.info,
      );
    } catch (e) {
      if (!silentIfEmpty && mounted) {
        AppToast.show(
          context,
          'Błąd wczytywania szablonu: $e',
          type: ToastType.error,
        );
      }
    }
  }

  String _formatDirtyWeeksLabel() {
    final sortedKeys = _dirtyWeeks.toList()..sort();
    final labels = sortedKeys.map((k) {
      final dt = _dirtyWeekStarts[k];
      if (dt == null) return k;
      return DateFormat('d MMM', 'pl_PL').format(dt);
    }).toList();
    return labels.join(', ');
  }

  Color _getStatusColor(AvailabilityStatus status) {
    switch (status) {
      case AvailabilityStatus.available:
        return Colors.green.shade400;
      case AvailabilityStatus.unavailable:
        return Colors.red.shade400;
    }
  }

  IconData _getStatusIcon(AvailabilityStatus status) {
    switch (status) {
      case AvailabilityStatus.available:
        return Icons.thumb_up;
      case AvailabilityStatus.unavailable:
        return Icons.block;
    }
  }

  String _getStatusLabel(AvailabilityStatus status) {
    switch (status) {
      case AvailabilityStatus.available:
        return 'Chcę';
      case AvailabilityStatus.unavailable:
        return 'Nie mogę';
    }
  }

  String _formatTimeWithoutSeconds(String time) {
    final parts = time.split(':');
    if (parts.length >= 2) {
      return '${parts[0].padLeft(2, '0')}:${parts[1].padLeft(2, '0')}';
    }
    return time;
  }

  String _formatShiftInterval(String start, String end) {
    return '${_formatTimeWithoutSeconds(start)} - ${_formatTimeWithoutSeconds(end)}';
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.of(context).size.width < 600;

    // Legend items
    final legendItems = [
      AvailabilityStatus.available,
      AvailabilityStatus.unavailable,
    ];

    return Column(
      children: [
        // Legend
        Padding(
          padding: const EdgeInsets.all(16.0),
          child: Wrap(
            spacing: 16,
            runSpacing: 8,
            alignment: WrapAlignment.center,
            children:
                legendItems.map((status) {
                  return Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        _getStatusIcon(status),
                        color: _getStatusColor(status),
                        size: 20,
                      ),
                      const SizedBox(width: 4),
                      Text(
                        _getStatusLabel(status),
                        style: GoogleFonts.inter(fontSize: 12),
                      ),
                    ],
                  );
                }).toList(),
          ),
        ),

        // Action buttons row
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16.0),
          child: Wrap(
            spacing: 8,
            runSpacing: 8,
            alignment: WrapAlignment.end,
            children: [
              OutlinedButton.icon(
                onPressed: () => _loadTemplateIntoCurrentWeek(),
                icon: const Icon(Icons.repeat_rounded, size: 17),
                label: const Text('Wczytaj stały szablon'),
              ),
              TextButton.icon(
                onPressed: () {
                  Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => const EmployeeSettingsScreen(),
                    ),
                  );
                },
                icon: const Icon(Icons.tune_rounded, size: 17),
                label: const Text('Edytuj szablon'),
              ),
              // "Set all to Want" button
              if (_isEditing)
                OutlinedButton.icon(
                  onPressed: _setAllPreferred,
                  icon: const Icon(Icons.check_circle_outline, size: 18),
                  label: const Text('Ustaw wszystkie na Chcę'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: Colors.green.shade700,
                    side: BorderSide(color: Colors.green.shade400),
                  ),
                ),
              // Edit / Read-only toggle
              if (_hasExistingData && !_isEditing)
                FilledButton.icon(
                  onPressed: () => setState(() => _isEditing = true),
                  icon: const Icon(Icons.edit, size: 18),
                  label: const Text('Edytuj dyspozycyjność'),
                ),
            ],
          ),
        ),

        if (!_isEditing && _hasExistingData)
          Padding(
            padding: const EdgeInsets.symmetric(
              horizontal: 16.0,
              vertical: 8.0,
            ),
            child: Row(
              children: [
                Icon(Icons.lock_outline, size: 14, color: Colors.grey.shade500),
                const SizedBox(width: 4),
                Expanded(
                  child: Text(
                    'Dyspozycyjność jest w trybie podglądu. Kliknij "Edytuj" aby wprowadzić zmiany.',
                    style: GoogleFonts.inter(
                      fontSize: 11,
                      color: Colors.grey.shade500,
                      fontStyle: FontStyle.italic,
                    ),
                  ),
                ),
              ],
            ),
          ),

        const SizedBox(height: 8),

        // Grid
        Expanded(
          child: Opacity(
            opacity: _isEditing ? 1.0 : 0.7,
            child: isMobile ? _buildMobileView() : _buildDesktopView(),
          ),
        ),

        // Save bar - visible whenever ANY week has unsaved drafts
        if (_dirtyWeeks.isNotEmpty)
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            decoration: BoxDecoration(
              color: Colors.white,
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withValues(alpha: 0.1),
                  blurRadius: 8,
                  offset: const Offset(0, -2),
                ),
              ],
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_dirtyWeeks.length > 1 ||
                    !_dirtyWeeks.contains(_currentWeekKey))
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: Text(
                      'Niezapisane tygodnie (${_dirtyWeeks.length}): ${_formatDirtyWeeksLabel()}',
                      style: GoogleFonts.inter(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: Colors.orange.shade800,
                      ),
                    ),
                  ),
                Row(
                  children: [
                    OutlinedButton(
                      onPressed: _isSaving ? null : discardAllDrafts,
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(0, 46),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      child: const Text('Odrzuć'),
                    ),
                    const SizedBox(width: 8),
                    if (_dirtyWeeks.length > 1) ...[
                      Expanded(
                        child: SizedBox(
                          height: 46,
                          child: OutlinedButton.icon(
                            onPressed: _isSaving
                                ? null
                                : () => _saveChanges(
                                      onlyWeeks: _computePrimarySaveWeeks(),
                                      dropRemainingTemplateOnly: true,
                                    ),
                            icon: const Icon(Icons.save_outlined, size: 18),
                            label: Text(
                              'Zapisz zmiany',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                            style: OutlinedButton.styleFrom(
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(12),
                              ),
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: SizedBox(
                          height: 46,
                          child: ElevatedButton.icon(
                            onPressed: _isSaving ? null : saveAllDrafts,
                            icon: _isSaving
                                ? const SizedBox(
                                    width: 18,
                                    height: 18,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                      color: Colors.white,
                                    ),
                                  )
                                : const Icon(Icons.save, size: 18),
                            label: Text(
                              'Zapisz wszystkie zmiany (do ${_formatLastDirtyWeekLabel()})',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                            style: ElevatedButton.styleFrom(
                              backgroundColor:
                                  Theme.of(context).colorScheme.primary,
                              foregroundColor: Colors.white,
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(12),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ] else
                      Expanded(
                        child: SizedBox(
                          height: 46,
                          child: ElevatedButton.icon(
                            onPressed: _isSaving ? null : saveAllDrafts,
                            icon: _isSaving
                                ? const SizedBox(
                                    width: 18,
                                    height: 18,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                      color: Colors.white,
                                    ),
                                  )
                                : const Icon(Icons.save),
                            label: const Text('Zapisz zmiany'),
                            style: ElevatedButton.styleFrom(
                              backgroundColor:
                                  Theme.of(context).colorScheme.primary,
                              foregroundColor: Colors.white,
                              shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(12),
                              ),
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildMobileView() {
    return ListView.builder(
      padding: const EdgeInsets.all(16),
      itemCount: 7,
      itemBuilder: (context, dayIndex) {
        final date = widget.weekStart.add(Duration(days: dayIndex));
        final dayName = DateFormat('EEEE, d MMM', 'pl_PL').format(date);
        final dateStr = date.toIso8601String().split('T')[0];

        if (_leaveBlockedDates.contains(dateStr)) {
          return Card(
            margin: const EdgeInsets.only(bottom: 16),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    dayName,
                    style: GoogleFonts.outfit(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 12),
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: Colors.grey.shade200,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Row(
                      children: [
                        Icon(Icons.beach_access, color: Colors.grey.shade600),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            'Dzień zablokowany (Urlop)',
                            style: GoogleFonts.inter(
                              color: Colors.grey.shade700,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          );
        }

        return Card(
          margin: const EdgeInsets.only(bottom: 16),
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  dayName,
                  style: GoogleFonts.outfit(
                    fontSize: 18,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                const SizedBox(height: 12),
                ...widget.shifts.map((shift) {
                  // Check if applicable
                  final dayIndex = date.weekday - 1;
                  if (!shift.applicableDays.contains(dayIndex)) {
                    return const SizedBox.shrink(); // Hide if not applicable
                  }

                  final status = _getStatus(date, shift.id);
                  return Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: InkWell(
                      onTap: () => _toggleStatus(date, shift.id),
                      borderRadius: BorderRadius.circular(8),
                      child: Container(
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: _getStatusColor(status),
                          borderRadius: BorderRadius.circular(8),
                        ),
                        child: Row(
                          children: [
                            Icon(_getStatusIcon(status), color: Colors.white),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    shift.name,
                                    style: GoogleFonts.inter(
                                      color: Colors.white,
                                      fontWeight: FontWeight.w600,
                                    ),
                                  ),
                                  Text(
                                    _formatShiftInterval(shift.startTime, shift.endTime),
                                    style: GoogleFonts.inter(
                                      color: Colors.white.withValues(alpha: 0.8),
                                      fontSize: 11,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            Text(
                              _getStatusLabel(status),
                              style: GoogleFonts.inter(
                                color: Colors.white,
                                fontSize: 12,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  );
                }),
              ],
            ),
          ),
        );
      },
    );
  }

  Widget _buildDesktopView() {
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: SingleChildScrollView(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Table(
            border: TableBorder.all(color: Colors.grey.shade300),
            defaultColumnWidth: const FixedColumnWidth(120),
            children: [
              // Header row
              TableRow(
                decoration: BoxDecoration(
                  color: Theme.of(
                    context,
                  ).colorScheme.primaryContainer.withValues(alpha: 0.3),
                ),
                children: [
                  _buildHeaderCell('Zmiana'),
                  ...List.generate(7, (i) {
                    final date = widget.weekStart.add(Duration(days: i));
                    return _buildHeaderCell(
                      DateFormat('EEE\nd MMM', 'pl_PL').format(date),
                    );
                  }),
                ],
              ),
              // Shift rows
              ...widget.shifts.map((shift) {
                return TableRow(
                  children: [
                    _buildShiftNameCell(shift),
                    ...List.generate(7, (i) {
                      final date = widget.weekStart.add(Duration(days: i));
                      final status = _getStatus(date, shift.id);
                      return _buildStatusCell(date, shift.id, status);
                    }),
                  ],
                );
              }),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildHeaderCell(String text) {
    return Padding(
      padding: const EdgeInsets.all(12),
      child: Text(
        text,
        textAlign: TextAlign.center,
        style: GoogleFonts.outfit(fontWeight: FontWeight.bold, fontSize: 14),
      ),
    );
  }

  Widget _buildShiftNameCell(ShiftDefinition shift) {
    return Container(
      padding: const EdgeInsets.all(12),
      color: Theme.of(context).colorScheme.surfaceContainerLow,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Text(
            shift.name,
            style: GoogleFonts.inter(fontWeight: FontWeight.w600, fontSize: 13),
          ),
          const SizedBox(height: 4),
          Text(
            _formatShiftInterval(shift.startTime, shift.endTime),
            style: GoogleFonts.inter(fontSize: 11, color: Colors.grey.shade600),
          ),
        ],
      ),
    );
  }

  Widget _buildStatusCell(
    DateTime date,
    int shiftId,
    AvailabilityStatus status,
  ) {
    // Check if shift is applicable for this day
    final shift = widget.shifts.firstWhere((s) => s.id == shiftId);
    // DateTime.weekday is 1..7 (Mon..Sun), applicableDays is 0..6 (Mon..Sun)
    final dayIndex = date.weekday - 1;
    final dateStr = date.toIso8601String().split('T')[0];

    if (_leaveBlockedDates.contains(dateStr)) {
      return Container(
        height: 60,
        color: Colors.grey.shade200,
        child: Center(
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(Icons.beach_access, color: Colors.grey.shade500, size: 20),
              Text(
                'Urlop',
                style: GoogleFonts.inter(
                  fontSize: 10,
                  color: Colors.grey.shade600,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ],
          ),
        ),
      );
    }

    if (!shift.applicableDays.contains(dayIndex)) {
      return Container(
        height: 60,
        color: Colors.grey.shade200,
        child: Center(
          child: Icon(Icons.block, color: Colors.grey.shade400, size: 20),
        ),
      );
    }

    return InkWell(
      onTap: () => _toggleStatus(date, shiftId),
      child: Container(
        height: 60,
        color: _getStatusColor(status),
        child: Center(
          child: Icon(_getStatusIcon(status), color: Colors.white, size: 28),
        ),
      ),
    );
  }
}
