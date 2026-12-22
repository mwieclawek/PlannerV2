import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:intl/intl.dart';
import '../../providers/providers.dart';
import '../../models/models.dart';
import '../../utils/app_toast.dart';

class AvailabilityViewTab extends ConsumerStatefulWidget {
  const AvailabilityViewTab({super.key});

  @override
  ConsumerState<AvailabilityViewTab> createState() => _AvailabilityViewTabState();
}

class _AvailabilityViewTabState extends ConsumerState<AvailabilityViewTab> {
  DateTime _selectedWeekStart = _getMonday(DateTime.now());
  List<TeamAvailability>? _availabilities;
  List<ShiftDefinition>? _shifts;
  Map<String, dynamic>? _submissionStatus;
  bool _isSendingReminders = false;
  bool _isLoading = true;
  String? _error;

  static DateTime _getMonday(DateTime date) {
    return date.subtract(Duration(days: date.weekday - 1));
  }

  DateTime get _selectedWeekEnd => _selectedWeekStart.add(const Duration(days: 6));

  @override
  void initState() {
    super.initState();
    _loadData();
  }

  Future<void> _loadData() async {
    setState(() {
      _isLoading = true;
      _error = null;
    });

    try {
      final api = ref.read(apiServiceProvider);
      final results = await Future.wait([
        api.getTeamAvailability(_selectedWeekStart, _selectedWeekEnd),
        api.getShifts(),
        api
            .getAvailabilitySubmissionStatus(
              _selectedWeekStart,
              _selectedWeekEnd,
            )
            .catchError((_) => <String, dynamic>{}),
      ]);

      setState(() {
        _availabilities = results[0] as List<TeamAvailability>;
        _shifts = results[1] as List<ShiftDefinition>;
        final rawStatus = results[2] as Map<String, dynamic>;
        _submissionStatus = rawStatus.isEmpty ? null : rawStatus;
        _isLoading = false;
      });
    } catch (e) {
      setState(() {
        _error = e.toString();
        _isLoading = false;
      });
    }
  }

  Future<void> _sendRemindersToMissing() async {
    setState(() => _isSendingReminders = true);
    try {
      final api = ref.read(apiServiceProvider);
      final res = await api.sendAvailabilityReminders(
        _selectedWeekStart,
        _selectedWeekEnd,
      );
      final sentCount = res['sent_count'] ?? 0;
      if (mounted) {
        AppToast.show(
          context,
          'Wysłano przypomnienie do $sentCount pracownik(ów).',
          type: ToastType.success,
        );
      }
      await _loadData();
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          'Błąd wysyłki przypomnienia: $e',
          type: ToastType.error,
        );
      }
    } finally {
      if (mounted) {
        setState(() => _isSendingReminders = false);
      }
    }
  }

  Widget _buildSubmissionStatusPanel() {
    final status = _submissionStatus;
    if (status == null) return const SizedBox.shrink();

    final submittedCount = (status['submitted_count'] as num?)?.toInt() ?? 0;
    final totalEmployees = (status['total_employees'] as num?)?.toInt() ?? 0;
    final missingList =
        (status['missing'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
    final missingCount = missingList.length;
    final deadlineEnabled = status['deadline_enabled'] == true;
    final isPastDeadline = status['is_past_deadline'] == true;
    final rawDeadline = status['deadline_at'] as String?;

    String? deadlineText;
    if (deadlineEnabled && rawDeadline != null) {
      final parsed = DateTime.tryParse(rawDeadline);
      if (parsed != null) {
        final local = parsed.toLocal();
        deadlineText =
            'Termin: ${DateFormat('EEEE dd.MM, HH:mm', 'pl_PL').format(local)}';
      }
    }

    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
      child: Card(
        elevation: 0,
        color: missingCount == 0
            ? Colors.green.shade50
            : (isPastDeadline ? Colors.red.shade50 : Colors.amber.shade50),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(12),
          side: BorderSide(
            color: missingCount == 0
                ? Colors.green.shade200
                : (isPastDeadline
                    ? Colors.red.shade200
                    : Colors.amber.shade300),
          ),
        ),
        child: ExpansionTile(
          tilePadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 2),
          childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 12),
          leading: Icon(
            missingCount == 0
                ? Icons.check_circle_outline
                : (isPastDeadline
                    ? Icons.warning_amber_rounded
                    : Icons.schedule_outlined),
            color: missingCount == 0
                ? Colors.green.shade700
                : (isPastDeadline
                    ? Colors.red.shade700
                    : Colors.amber.shade800),
          ),
          title: Text(
            'Status dyspozycyjności: $submittedCount / $totalEmployees złożonych',
            style: GoogleFonts.inter(fontWeight: FontWeight.w600, fontSize: 14),
          ),
          subtitle: deadlineText != null
              ? Text(
                  isPastDeadline ? '$deadlineText (po terminie)' : deadlineText,
                  style: TextStyle(
                    fontSize: 12,
                    color: isPastDeadline
                        ? Colors.red.shade700
                        : Colors.grey.shade700,
                  ),
                )
              : null,
          children: [
            if (missingCount == 0)
              const Align(
                alignment: Alignment.centerLeft,
                child: Text('Wszyscy pracownicy złożyli dyspozycyjność.'),
              )
            else ...[
              Align(
                alignment: Alignment.centerLeft,
                child: Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: missingList.map((m) {
                    return Chip(
                      label: Text(
                        m['full_name']?.toString() ?? 'Pracownik',
                        style: const TextStyle(fontSize: 12),
                      ),
                      visualDensity: VisualDensity.compact,
                    );
                  }).toList(),
                ),
              ),
              const SizedBox(height: 10),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed:
                      _isSendingReminders ? null : _sendRemindersToMissing,
                  icon: _isSendingReminders
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Colors.white,
                          ),
                        )
                      : const Icon(
                          Icons.notifications_active_outlined,
                          size: 18,
                        ),
                  label: Text('Przypomnij spóźnialskim ($missingCount)'),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  void _previousWeek() {
    setState(() {
      _selectedWeekStart = _selectedWeekStart.subtract(const Duration(days: 7));
    });
    _loadData();
  }

  void _nextWeek() {
    setState(() {
      _selectedWeekStart = _selectedWeekStart.add(const Duration(days: 7));
    });
    _loadData();
  }

  Color _getStatusColor(String status) {
    switch (status) {
      case 'AVAILABLE':
        return Colors.green.shade400;
      case 'UNAVAILABLE':
      default:
        return Colors.red.shade400;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        // Week Selector
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: Theme.of(context).colorScheme.primaryContainer.withOpacity(0.3),
            border: Border(bottom: BorderSide(color: Theme.of(context).colorScheme.outlineVariant)),
          ),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              IconButton(
                icon: const Icon(Icons.chevron_left),
                onPressed: _previousWeek,
              ),
              Text(
                '${DateFormat('d MMM', 'pl_PL').format(_selectedWeekStart)} - ${DateFormat('d MMM yyyy', 'pl_PL').format(_selectedWeekEnd)}',
                style: GoogleFonts.inter(fontSize: 18, fontWeight: FontWeight.w600),
              ),
              IconButton(
                icon: const Icon(Icons.chevron_right),
                onPressed: _nextWeek,
              ),
            ],
          ),
        ),

        // Submission status panel
        if (!_isLoading && _error == null) _buildSubmissionStatusPanel(),

        // Content
        Expanded(
          child: _buildContent(),
        ),
      ],
    );
  }

  Widget _buildContent() {
    if (_isLoading) {
      return const Center(child: CircularProgressIndicator());
    }

    if (_error != null) {
      return Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(Icons.error_outline, size: 64, color: Colors.red.shade300),
            const SizedBox(height: 16),
            Text('Błąd: $_error'),
            const SizedBox(height: 16),
            ElevatedButton(onPressed: _loadData, child: const Text('Ponów')),
          ],
        ),
      );
    }

    if (_availabilities == null || _availabilities!.isEmpty) {
      return Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(Icons.event_busy, size: 64, color: Colors.grey.shade400),
            const SizedBox(height: 16),
            Text(
              'Brak danych o dostępności',
              style: GoogleFonts.inter(fontSize: 16, color: Colors.grey.shade600),
            ),
          ],
        ),
      );
    }

    return ListView.builder(
      padding: const EdgeInsets.all(16),
      itemCount: _availabilities!.length,
      itemBuilder: (context, index) {
        final teamAv = _availabilities![index];
        return _buildUserCard(teamAv);
      },
    );
  }

  Widget _buildUserCard(TeamAvailability teamAv) {
    return Card(
      margin: const EdgeInsets.only(bottom: 16),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              teamAv.userName,
              style: GoogleFonts.outfit(fontSize: 18, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),
            
            // Week grid
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: List.generate(7, (dayIndex) {
                  final date = _selectedWeekStart.add(Duration(days: dayIndex));
                  final dateStr = date.toIso8601String().split('T')[0];
                  final dayEntries = teamAv.entries.where((e) => e.date == dateStr).toList();
                  
                  return Container(
                    width: 80,
                    margin: const EdgeInsets.only(right: 8),
                    child: Column(
                      children: [
                        Text(
                          DateFormat('EEE', 'pl_PL').format(date),
                          style: GoogleFonts.inter(fontWeight: FontWeight.w600, fontSize: 12),
                        ),
                        Text(
                          DateFormat('d', 'pl_PL').format(date),
                          style: GoogleFonts.inter(fontSize: 10, color: Colors.grey),
                        ),
                        const SizedBox(height: 8),
                        if (_shifts != null)
                          ..._shifts!.map((shift) {
                            final entry = dayEntries.firstWhere(
                              (e) => e.shiftDefId == shift.id,
                              orElse: () => AvailabilityEntry(date: dateStr, shiftDefId: shift.id, status: 'UNAVAILABLE'),
                            );
                            return Container(
                              height: 24,
                              margin: const EdgeInsets.only(bottom: 2),
                              decoration: BoxDecoration(
                                color: _getStatusColor(entry.status),
                                borderRadius: BorderRadius.circular(4),
                              ),
                            );
                          }),
                      ],
                    ),
                  );
                }),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
