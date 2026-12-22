import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';
import 'package:intl/intl.dart';
import '../../models/models.dart';
import '../../providers/providers.dart';
import '../../utils/app_toast.dart';
import 'leave_management_tab.dart';
import 'package:url_launcher/url_launcher.dart';

class AttendanceApprovalTab extends ConsumerStatefulWidget {
  const AttendanceApprovalTab({super.key});

  @override
  ConsumerState<AttendanceApprovalTab> createState() =>
      _AttendanceApprovalTabState();
}

class _AttendanceApprovalTabState extends ConsumerState<AttendanceApprovalTab>
    with SingleTickerProviderStateMixin {
  late TabController _tabController;

  List<Map<String, dynamic>> _attendances = [];
  List<TeamMember> _employees = [];
  bool _isLoading = false;
  String? _error;
  DateTime _startDate = DateTime.now().subtract(const Duration(days: 30));
  DateTime _endDate = DateTime.now();
  String? _statusFilter; // null = all, or PENDING, CONFIRMED, REJECTED
  String? _selectedUserId; // null = all employees
  String _sortOption = 'date_desc';

  String get _sortBy {
    switch (_sortOption) {
      case 'date_asc':
      case 'date_desc':
        return 'date';
      case 'employee_asc':
      case 'employee_desc':
        return 'employee';
      case 'status_asc':
        return 'status';
      default:
        return 'date';
    }
  }

  String get _sortDir {
    switch (_sortOption) {
      case 'date_asc':
      case 'employee_asc':
      case 'status_asc':
        return 'asc';
      case 'date_desc':
      case 'employee_desc':
      default:
        return 'desc';
    }
  }

  @override
  void initState() {
    super.initState();
    _tabController = TabController(length: 2, vsync: this);
    _loadEmployees();
    _loadAttendance();
  }

  @override
  void dispose() {
    _tabController.dispose();
    super.dispose();
  }

  Future<void> _loadEmployees() async {
    try {
      final api = ref.read(apiServiceProvider);
      final users = await api.getUsers(includeInactive: true);
      users.sort(
        (a, b) => a.fullName.toLowerCase().compareTo(b.fullName.toLowerCase()),
      );
      if (!mounted) return;
      setState(() {
        _employees = users;
      });
    } catch (_) {
      // Keep UI usable even if employee list fails to load temporarily
    }
  }

  Future<void> _loadAttendance() async {
    setState(() {
      _isLoading = true;
      _error = null;
    });

    try {
      final api = ref.read(apiServiceProvider);
      final data = await api.getAllAttendance(
        _startDate,
        _endDate,
        status: _statusFilter,
        userId: _selectedUserId,
        sortBy: _sortBy,
        sortDir: _sortDir,
      );
      setState(() {
        _attendances = data;
        _isLoading = false;
      });
    } catch (e) {
      setState(() {
        _error = e.toString();
        _isLoading = false;
      });
    }
  }

  void _resetFilters() {
    setState(() {
      _statusFilter = null;
      _selectedUserId = null;
      _sortOption = 'date_desc';
    });
    _loadAttendance();
  }

  void _exportPdf() async {
    final api = ref.read(apiServiceProvider);
    final ticket = await api.createExportTicket();
    final url = api.getAttendanceExportUrl(
      _startDate,
      _endDate,
      status: _statusFilter,
      userId: _selectedUserId,
      sortBy: _sortBy,
      sortDir: _sortDir,
      ticket: ticket,
    );

    if (await canLaunchUrl(Uri.parse(url))) {
      await launchUrl(Uri.parse(url));
    } else {
      if (mounted) {
        AppToast.show(
          context,
          'Nie można otworzyć linku eksportu',
          type: ToastType.error,
        );
      }
    }
  }

  Future<void> _confirmAttendance(String id) async {
    try {
      await ref.read(apiServiceProvider).confirmAttendance(id);
      if (mounted) {
        AppToast.show(
          context,
          'Obecność potwierdzona',
          type: ToastType.success,
        );
        await _loadAttendance();
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(context, 'Błąd: $e', type: ToastType.error);
      }
    }
  }

  Future<void> _rejectAttendance(String id) async {
    try {
      await ref.read(apiServiceProvider).rejectAttendance(id);
      if (mounted) {
        AppToast.show(
          context,
          'Obecność odrzucona',
          type: ToastType.warning,
        );
        await _loadAttendance();
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(context, 'Błąd: $e', type: ToastType.error);
      }
    }
  }

  void _showManualEntryDialog() async {
    setState(() => _isLoading = true);
    try {
      final api = ref.read(apiServiceProvider);
      final users = await api.getUsers();
      setState(() => _isLoading = false);

      if (!mounted) return;

      String? selectedUserId;
      DateTime selectedDate = DateTime.now();
      final checkInController = TextEditingController(text: "08:00");
      final checkOutController = TextEditingController(text: "16:00");

      if (mounted) {
        showDialog(
          context: context,
          builder:
              (context) => StatefulBuilder(
                builder:
                    (context, setDialogState) => AlertDialog(
                      title: const Text('Dodaj obecność ręcznie'),
                      content: SingleChildScrollView(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            DropdownButtonFormField<String>(
                              decoration: const InputDecoration(
                                labelText: 'Pracownik',
                                border: OutlineInputBorder(),
                              ),
                              items:
                                  users
                                      .where((u) => u.isEmployee)
                                      .map(
                                        (u) => DropdownMenuItem(
                                          value: u.id,
                                          child: Text(u.fullName),
                                        ),
                                      )
                                      .toList(),
                              onChanged:
                                  (val) => setDialogState(
                                    () => selectedUserId = val,
                                  ),
                            ),
                            const SizedBox(height: 16),
                            OutlinedButton.icon(
                              icon: const Icon(Icons.calendar_today),
                              label: Text(
                                DateFormat(
                                  'd MMM yyyy',
                                  'pl_PL',
                                ).format(selectedDate),
                              ),
                              onPressed: () async {
                                final d = await showDatePicker(
                                  context: context,
                                  initialDate: selectedDate,
                                  firstDate: DateTime(2020),
                                  lastDate: DateTime.now().add(
                                    const Duration(days: 365),
                                  ),
                                );
                                if (d != null) {
                                  setDialogState(() => selectedDate = d);
                                }
                              },
                            ),
                            const SizedBox(height: 16),
                            TextField(
                              controller: checkInController,
                              decoration: const InputDecoration(
                                labelText: 'Wejście (HH:mm)',
                                border: OutlineInputBorder(),
                                prefixIcon: Icon(Icons.login),
                              ),
                            ),
                            const SizedBox(height: 16),
                            TextField(
                              controller: checkOutController,
                              decoration: const InputDecoration(
                                labelText: 'Wyjście (HH:mm)',
                                border: OutlineInputBorder(),
                                prefixIcon: Icon(Icons.logout),
                              ),
                            ),
                          ],
                        ),
                      ),
                      actions: [
                        TextButton(
                          onPressed: () => Navigator.pop(context),
                          child: const Text('Anuluj'),
                        ),
                        FilledButton(
                          onPressed: () {
                            if (selectedUserId == null) {
                              AppToast.show(
                                context,
                                'Wybierz pracownika',
                                type: ToastType.warning,
                              );
                              return;
                            }
                            Navigator.pop(context);
                            _saveManualAttendance(
                              selectedUserId!,
                              selectedDate,
                              checkInController.text,
                              checkOutController.text,
                            );
                          },
                          child: const Text('Zapisz jako potwierdzone'),
                        ),
                      ],
                    ),
              ),
        );
      }
    } catch (e) {
      setState(() => _isLoading = false);
      if (mounted) {
        AppToast.show(context, 'Błąd: $e', type: ToastType.error);
      }
    }
  }

  Future<void> _saveManualAttendance(
    String userId,
    DateTime date,
    String checkIn,
    String checkOut,
  ) async {
    setState(() => _isLoading = true);
    try {
      await ref
          .read(apiServiceProvider)
          .registerManualAttendance(
            userId: userId,
            date: date,
            checkIn: checkIn,
            checkOut: checkOut,
            wasScheduled: false,
            status: 'CONFIRMED',
          );
      setState(() => _isLoading = false);
      if (mounted) {
        AppToast.show(
          context,
          'Obecność zarejestrowana',
          type: ToastType.success,
        );
      }
      _loadAttendance();
    } catch (e) {
      setState(() => _isLoading = false);
      if (mounted) {
        AppToast.show(
          context,
          'Błąd zapisu: $e',
          type: ToastType.error,
        );
      }
    }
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
              Tab(text: 'Obecności', icon: Icon(Icons.fact_check_outlined)),
              Tab(text: 'Urlopy', icon: Icon(Icons.beach_access_outlined)),
            ],
          ),
        ),
        Expanded(
          child: TabBarView(
            controller: _tabController,
            children: [
              // Sub-tab 0: Obecności
              Column(
                children: [
                  // Action toolbar
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 6,
                    ),
                    color: Theme.of(context).colorScheme.surfaceContainerLowest,
                    child: Row(
                      children: [
                        Expanded(
                          child: Text(
                            'Zarządzanie obecnościami',
                            style: GoogleFonts.outfit(
                              fontWeight: FontWeight.bold,
                              fontSize: 15,
                            ),
                          ),
                        ),
                        IconButton(
                          icon: const Icon(Icons.add_circle_outline),
                          tooltip: 'Dodaj ręcznie',
                          onPressed: _showManualEntryDialog,
                        ),
                        IconButton(
                          icon: const Icon(Icons.picture_as_pdf),
                          tooltip: 'Eksportuj do PDF',
                          onPressed: _exportPdf,
                        ),
                      ],
                    ),
                  ),
                  // Filters
                  Container(
                    padding: const EdgeInsets.all(16),
                    color: Theme.of(context).colorScheme.surfaceContainerLow,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Wrap(
                          spacing: 12,
                          runSpacing: 12,
                          crossAxisAlignment: WrapCrossAlignment.end,
                          children: [
                            // Date Range
                            ConstrainedBox(
                              constraints: const BoxConstraints(
                                minWidth: 260,
                                maxWidth: 340,
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    'Zakres dat',
                                    style: GoogleFonts.outfit(
                                      fontWeight: FontWeight.bold,
                                      fontSize: 13,
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  Row(
                                    children: [
                                      Expanded(
                                        child: OutlinedButton.icon(
                                          icon: const Icon(
                                            Icons.calendar_today,
                                            size: 16,
                                          ),
                                          label: Text(
                                            DateFormat('dd.MM.yyyy').format(_startDate),
                                            overflow: TextOverflow.ellipsis,
                                          ),
                                          onPressed: () async {
                                            final date = await showDatePicker(
                                              context: context,
                                              initialDate: _startDate,
                                              firstDate: DateTime(2020),
                                              lastDate: DateTime.now(),
                                            );
                                            if (date != null) {
                                              setState(() => _startDate = date);
                                              _loadAttendance();
                                            }
                                          },
                                        ),
                                      ),
                                      const Padding(
                                        padding: EdgeInsets.symmetric(
                                          horizontal: 6,
                                        ),
                                        child: Text('–'),
                                      ),
                                      Expanded(
                                        child: OutlinedButton.icon(
                                          icon: const Icon(
                                            Icons.calendar_today,
                                            size: 16,
                                          ),
                                          label: Text(
                                            DateFormat('dd.MM.yyyy').format(_endDate),
                                            overflow: TextOverflow.ellipsis,
                                          ),
                                          onPressed: () async {
                                            final date = await showDatePicker(
                                              context: context,
                                              initialDate: _endDate,
                                              firstDate: _startDate,
                                              lastDate: DateTime.now().add(
                                                const Duration(days: 365),
                                              ),
                                            );
                                            if (date != null) {
                                              setState(() => _endDate = date);
                                              _loadAttendance();
                                            }
                                          },
                                        ),
                                      ),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                            // Status filter
                            SizedBox(
                              width: 180,
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    'Status',
                                    style: GoogleFonts.outfit(
                                      fontWeight: FontWeight.bold,
                                      fontSize: 13,
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  DropdownButtonFormField<String?>(
                                    value: _statusFilter,
                                    decoration: const InputDecoration(
                                      border: OutlineInputBorder(),
                                      isDense: true,
                                      contentPadding: EdgeInsets.symmetric(
                                        horizontal: 12,
                                        vertical: 10,
                                      ),
                                    ),
                                    items: const [
                                      DropdownMenuItem(
                                        value: null,
                                        child: Text('Wszystkie'),
                                      ),
                                      DropdownMenuItem(
                                        value: 'PENDING',
                                        child: Text('Oczekujące'),
                                      ),
                                      DropdownMenuItem(
                                        value: 'CONFIRMED',
                                        child: Text('Potwierdzone'),
                                      ),
                                      DropdownMenuItem(
                                        value: 'REJECTED',
                                        child: Text('Odrzucone'),
                                      ),
                                    ],
                                    onChanged: (value) {
                                      setState(() => _statusFilter = value);
                                      _loadAttendance();
                                    },
                                  ),
                                ],
                              ),
                            ),
                            // Employee filter
                            SizedBox(
                              width: 240,
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    'Pracownik',
                                    style: GoogleFonts.outfit(
                                      fontWeight: FontWeight.bold,
                                      fontSize: 13,
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  DropdownButtonFormField<String?>(
                                    value:
                                        _employees.any(
                                              (u) => u.id == _selectedUserId,
                                            )
                                            ? _selectedUserId
                                            : null,
                                    isExpanded: true,
                                    decoration: const InputDecoration(
                                      border: OutlineInputBorder(),
                                      isDense: true,
                                      contentPadding: EdgeInsets.symmetric(
                                        horizontal: 12,
                                        vertical: 10,
                                      ),
                                    ),
                                    items: [
                                      const DropdownMenuItem<String?>(
                                        value: null,
                                        child: Text('Wszyscy pracownicy'),
                                      ),
                                      ..._employees.map(
                                        (u) => DropdownMenuItem<String?>(
                                          value: u.id,
                                          child: Text(
                                            u.isActive
                                                ? u.fullName
                                                : '${u.fullName} (nieaktywny)',
                                            overflow: TextOverflow.ellipsis,
                                          ),
                                        ),
                                      ),
                                    ],
                                    onChanged: (value) {
                                      setState(() => _selectedUserId = value);
                                      _loadAttendance();
                                    },
                                  ),
                                ],
                              ),
                            ),
                            // Sort dropdown
                            SizedBox(
                              width: 210,
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    'Sortowanie',
                                    style: GoogleFonts.outfit(
                                      fontWeight: FontWeight.bold,
                                      fontSize: 13,
                                    ),
                                  ),
                                  const SizedBox(height: 6),
                                  DropdownButtonFormField<String>(
                                    value: _sortOption,
                                    isExpanded: true,
                                    decoration: const InputDecoration(
                                      border: OutlineInputBorder(),
                                      isDense: true,
                                      contentPadding: EdgeInsets.symmetric(
                                        horizontal: 12,
                                        vertical: 10,
                                      ),
                                    ),
                                    items: const [
                                      DropdownMenuItem(
                                        value: 'date_desc',
                                        child: Text('Data (najnowsze)'),
                                      ),
                                      DropdownMenuItem(
                                        value: 'date_asc',
                                        child: Text('Data (najstarsze)'),
                                      ),
                                      DropdownMenuItem(
                                        value: 'employee_asc',
                                        child: Text('Pracownik (A–Z)'),
                                      ),
                                      DropdownMenuItem(
                                        value: 'employee_desc',
                                        child: Text('Pracownik (Z–A)'),
                                      ),
                                      DropdownMenuItem(
                                        value: 'status_asc',
                                        child: Text('Status (A–Z)'),
                                      ),
                                    ],
                                    onChanged: (value) {
                                      if (value == null) return;
                                      setState(() => _sortOption = value);
                                      _loadAttendance();
                                    },
                                  ),
                                ],
                              ),
                            ),
                            if (_selectedUserId != null || _statusFilter != null)
                              TextButton.icon(
                                onPressed: _resetFilters,
                                icon: const Icon(Icons.filter_alt_off, size: 18),
                                label: const Text('Resetuj filtry'),
                              ),
                          ],
                        ),
                      ],
                    ),
                  ),
                  Expanded(
                    child:
                        _isLoading
                            ? const Center(child: CircularProgressIndicator())
                            : _error != null
                            ? Center(
                              child: Column(
                                mainAxisAlignment: MainAxisAlignment.center,
                                children: [
                                  const Icon(
                                    Icons.error,
                                    size: 48,
                                    color: Colors.red,
                                  ),
                                  const SizedBox(height: 16),
                                  Text('Błąd: $_error'),
                                  const SizedBox(height: 16),
                                  ElevatedButton(
                                    onPressed: _loadAttendance,
                                    child: const Text('Spróbuj ponownie'),
                                  ),
                                ],
                              ),
                            )
                            : _attendances.isEmpty
                            ? Center(
                              child: Column(
                                mainAxisAlignment: MainAxisAlignment.center,
                                children: [
                                  Icon(
                                    Icons.inbox,
                                    size: 64,
                                    color: Colors.grey.shade400,
                                  ),
                                  const SizedBox(height: 16),
                                  Text(
                                    'Brak obecności w wybranym zakresie',
                                    style: GoogleFonts.outfit(
                                      fontSize: 16,
                                      color: Colors.grey,
                                    ),
                                  ),
                                ],
                              ),
                            )
                            : ListView.builder(
                              padding: const EdgeInsets.all(16),
                              itemCount: _attendances.length,
                              itemBuilder: (context, index) {
                                final attendance = _attendances[index];
                                final status = attendance['status'] as String;
                                final isPending = status == 'PENDING';
                                final isConfirmed = status == 'CONFIRMED';
                                final isRejected = status == 'REJECTED';
                                final colorScheme =
                                    Theme.of(context).colorScheme;
                                return Card(
                                  margin: const EdgeInsets.only(bottom: 12),
                                  elevation: isPending ? 2 : 1,
                                  color:
                                      isConfirmed
                                          ? colorScheme.primaryContainer
                                              .withOpacity(0.4)
                                          : isRejected
                                          ? colorScheme.errorContainer
                                              .withOpacity(0.4)
                                          : null,
                                  child: ListTile(
                                    leading: CircleAvatar(
                                      backgroundColor:
                                          isPending
                                              ? Colors.orange
                                              : isConfirmed
                                              ? colorScheme.primary
                                              : colorScheme.error,
                                      child: Icon(
                                        isPending
                                            ? Icons.pending
                                            : isConfirmed
                                            ? Icons.check_circle
                                            : Icons.cancel,
                                        color: colorScheme.onPrimary,
                                      ),
                                    ),
                                    title: Text(
                                      attendance['user_name'] as String,
                                      style: GoogleFonts.outfit(
                                        fontWeight: FontWeight.bold,
                                      ),
                                    ),
                                    subtitle: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        Text('Data: ${attendance['date']}'),
                                        if (attendance['is_absent'] == true)
                                          Text(
                                            '🚫 NIEOBECNY — Powód: ${attendance['absence_reason'] ?? 'Brak'}',
                                            style: TextStyle(
                                              color:
                                                  Colors.deepOrange.shade800,
                                              fontWeight: FontWeight.bold,
                                            ),
                                          )
                                        else
                                          Text(
                                            'Godz: ${attendance['check_in']} - ${attendance['check_out']}',
                                          ),
                                        if (!(attendance['was_scheduled']
                                                as bool) &&
                                            isPending)
                                          Text(
                                            '⚠️ Niezaplanowana obecność',
                                            style: TextStyle(
                                              color: Colors.orange.shade700,
                                              fontWeight: FontWeight.bold,
                                            ),
                                          ),
                                        Text(
                                          'Status: ${isPending
                                              ? "Oczekuje"
                                              : isConfirmed
                                              ? "Potwierdzone"
                                              : "Odrzucone"}',
                                          style: TextStyle(
                                            color:
                                                isPending
                                                    ? Colors.orange.shade700
                                                    : isConfirmed
                                                    ? colorScheme.primary
                                                    : colorScheme.error,
                                            fontWeight: FontWeight.bold,
                                          ),
                                        ),
                                      ],
                                    ),
                                    trailing:
                                        isPending
                                            ? Row(
                                              mainAxisSize: MainAxisSize.min,
                                              children: [
                                                IconButton(
                                                  icon: const Icon(
                                                    Icons.check_circle,
                                                    color: Colors.green,
                                                  ),
                                                  onPressed:
                                                      () => _confirmAttendance(
                                                        attendance['id']
                                                            as String,
                                                      ),
                                                  tooltip: 'Potwierdź',
                                                ),
                                                IconButton(
                                                  icon: const Icon(
                                                    Icons.cancel,
                                                    color: Colors.red,
                                                  ),
                                                  onPressed:
                                                      () => _rejectAttendance(
                                                        attendance['id']
                                                            as String,
                                                      ),
                                                  tooltip: 'Odrzuć',
                                                ),
                                              ],
                                            )
                                            : Chip(
                                              label: Text(
                                                isConfirmed
                                                    ? 'Zatwierdzone'
                                                    : 'Odrzucone',
                                                style: const TextStyle(
                                                  color: Colors.white,
                                                  fontSize: 12,
                                                ),
                                              ),
                                              backgroundColor:
                                                  isConfirmed
                                                      ? colorScheme.primary
                                                      : colorScheme.error,
                                            ),
                                  ),
                                );
                              },
                            ),
                  ),
                ],
              ),

              // Sub-tab 1: Urlopy
              const LeaveManagementTab(),
            ],
          ),
        ),
      ],
    );
  }
}
