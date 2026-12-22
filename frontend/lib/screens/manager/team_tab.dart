import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:google_fonts/google_fonts.dart';
import '../../models/models.dart';
import '../../providers/providers.dart';
import '../../utils/api_error_handler.dart';
import 'employee_detail_dialog.dart';

class TeamTab extends ConsumerStatefulWidget {
  const TeamTab({super.key});

  @override
  ConsumerState<TeamTab> createState() => _TeamTabState();
}

class _TeamTabState extends ConsumerState<TeamTab> {
  List<TeamMember>? _users;
  List<JobRole>? _roles;
  bool _isLoading = true;
  bool _showInactive = false;
  String? _error;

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
      final users = await api.getUsers(includeInactive: _showInactive);
      final roles = await api.getRoles();

      setState(() {
        _users = users.where((u) => u.isEmployee).toList();
        _roles = roles;
        _isLoading = false;
      });
    } catch (e) {
      setState(() {
        _error = e.toString();
        _isLoading = false;
      });
    }
  }

  Future<void> _toggleUserActive(TeamMember user) async {
    final newActive = !user.isActive;
    final actionText = newActive ? 'aktywowany' : 'dezaktywowany';
    try {
      final api = ref.read(apiServiceProvider);
      await api.updateUser(user.id, isActive: newActive);

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('${user.fullName} został $actionText'),
            backgroundColor:
                newActive
                    ? Colors.green
                    : Theme.of(context).colorScheme.tertiary,
          ),
        );
      }
      await _loadData();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Błąd: $e'), backgroundColor: Colors.red),
        );
      }
    }
  }

  Color _parseHexColor(String hex) {
    final hexCode = hex.replaceAll('#', '');
    return Color(int.parse('FF$hexCode', radix: 16));
  }

  void _showEditUserDialog(TeamMember user) {
    // Split full name into first/last
    final parts = user.fullName.split(' ');
    final firstNameController = TextEditingController(
      text: parts.isNotEmpty ? parts.first : '',
    );
    final lastNameController = TextEditingController(
      text: parts.length > 1 ? parts.sublist(1).join(' ') : '',
    );
    final emailController = TextEditingController(
      text: user.email ?? '',
    );
    final hourlyRateController = TextEditingController(
      text: user.hourlyRate != null ? user.hourlyRate!.toStringAsFixed(2) : '',
    );
    bool isLoading = false;

    showDialog(
      context: context,
      builder:
          (context) => StatefulBuilder(
            builder:
                (context, setDialogState) => AlertDialog(
                  title: const Text('Edytuj dane pracownika'),
                  content: SizedBox(
                    width: 320,
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        TextField(
                          controller: firstNameController,
                          decoration: InputDecoration(
                            labelText: 'Imię',
                            prefixIcon: const Icon(Icons.person),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(8),
                            ),
                          ),
                          textCapitalization: TextCapitalization.words,
                        ),
                        const SizedBox(height: 16),
                        TextField(
                          controller: lastNameController,
                          decoration: InputDecoration(
                            labelText: 'Nazwisko',
                            prefixIcon: const Icon(Icons.person_outline),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(8),
                            ),
                          ),
                          textCapitalization: TextCapitalization.words,
                        ),
                        const SizedBox(height: 16),
                        TextField(
                          controller: emailController,
                          decoration: InputDecoration(
                            labelText: 'Email',
                            prefixIcon: const Icon(Icons.email),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(8),
                            ),
                          ),
                          keyboardType: TextInputType.emailAddress,
                        ),
                        const SizedBox(height: 16),
                        TextField(
                          controller: hourlyRateController,
                          decoration: InputDecoration(
                            labelText: 'Stawka godzinowa (PLN/h)',
                            prefixIcon: const Icon(Icons.payments_outlined),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(8),
                            ),
                          ),
                          keyboardType: const TextInputType.numberWithOptions(
                            decimal: true,
                          ),
                        ),
                      ],
                    ),
                  ),
                  actions: [
                    TextButton(
                      onPressed:
                          isLoading ? null : () => Navigator.pop(context),
                      child: const Text('Anuluj'),
                    ),
                    FilledButton(
                      onPressed:
                          isLoading
                              ? null
                              : () async {
                                final firstName =
                                    firstNameController.text.trim();
                                final lastName = lastNameController.text.trim();
                                final email = emailController.text.trim().toLowerCase();
                                final emailRegex = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');
                                final rate = double.tryParse(
                                  hourlyRateController.text
                                      .replaceAll(',', '.')
                                      .trim(),
                                );
                                if (firstName.isEmpty) {
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    const SnackBar(
                                      content: Text('Imię jest wymagane'),
                                    ),
                                  );
                                  return;
                                }
                                if (email.isEmpty || !emailRegex.hasMatch(email)) {
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    const SnackBar(
                                      content: Text('Podaj poprawny adres e-mail'),
                                    ),
                                  );
                                  return;
                                }
                                final fullName =
                                    lastName.isNotEmpty
                                        ? '$firstName $lastName'
                                        : firstName;

                                setDialogState(() => isLoading = true);
                                try {
                                  final api = ref.read(apiServiceProvider);
                                  await api.updateUser(
                                    user.id,
                                    fullName: fullName,
                                    email: email,
                                    hourlyRate: rate,
                                    clearHourlyRate:
                                        hourlyRateController.text.trim().isEmpty,
                                  );
                                  if (context.mounted) {
                                    Navigator.pop(context);
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      const SnackBar(
                                        content: Text('Dane zaktualizowane'),
                                        backgroundColor: Colors.green,
                                      ),
                                    );
                                    _loadData();
                                  }
                                } catch (e) {
                                  setDialogState(() => isLoading = false);
                                  if (context.mounted) {
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      SnackBar(
                                        content: Text('Błąd: $e'),
                                        backgroundColor: Colors.red,
                                      ),
                                    );
                                  }
                                }
                              },
                      child:
                          isLoading
                              ? const SizedBox(
                                width: 16,
                                height: 16,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                  color: Colors.white,
                                ),
                              )
                              : const Text('Zapisz'),
                    ),
                  ],
                ),
          ),
    );
  }

  void _showRoleDialog(TeamMember user) {
    final selectedRoles = Set<int>.from(user.jobRoleIds);

    showDialog(
      context: context,
      builder:
          (context) => StatefulBuilder(
            builder:
                (context, setDialogState) => AlertDialog(
                  title: Text('Role dla ${user.fullName}'),
                  content: SizedBox(
                    width: 300,
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children:
                          _roles!
                              .map(
                                (role) => CheckboxListTile(
                                  title: Text(role.name),
                                  secondary: Container(
                                    width: 24,
                                    height: 24,
                                    decoration: BoxDecoration(
                                      color: _parseHexColor(role.colorHex),
                                      borderRadius: BorderRadius.circular(4),
                                    ),
                                  ),
                                  value: selectedRoles.contains(role.id),
                                  onChanged: (value) {
                                    setDialogState(() {
                                      if (value == true) {
                                        selectedRoles.add(role.id);
                                      } else {
                                        selectedRoles.remove(role.id);
                                      }
                                    });
                                  },
                                ),
                              )
                              .toList(),
                    ),
                  ),
                  actions: [
                    TextButton(
                      onPressed: () => Navigator.pop(context),
                      child: const Text('Anuluj'),
                    ),
                    FilledButton(
                      onPressed: () async {
                        Navigator.pop(context);
                        await _saveRoles(user.id, selectedRoles.toList());
                      },
                      child: const Text('Zapisz'),
                    ),
                  ],
                ),
          ),
    );
  }

  Future<void> _saveRoles(String userId, List<int> roleIds) async {
    try {
      final api = ref.read(apiServiceProvider);
      await api.setUserRoles(userId, roleIds);

      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('Role zapisane')));
      }

      await _loadData(); // Refresh
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Błąd: ${ApiErrorHandler.extractMessage(e)}')));
      }
    }
  }

  void _showPreferencesDialog(TeamMember user) {
    final hoursController = TextEditingController(
      text: user.targetHoursPerMonth?.toString() ?? '',
    );
    final shiftsController = TextEditingController(
      text: user.targetShiftsPerMonth?.toString() ?? '',
    );
    final hourlyRateController = TextEditingController(
      text: user.hourlyRate != null ? user.hourlyRate!.toStringAsFixed(2) : '',
    );

    showDialog(
      context: context,
      builder:
          (context) => AlertDialog(
            title: Text('Cele i stawka: ${user.fullName}'),
            content: SizedBox(
              width: 320,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  TextField(
                    controller: hourlyRateController,
                    keyboardType: const TextInputType.numberWithOptions(
                      decimal: true,
                    ),
                    decoration: InputDecoration(
                      labelText: 'Stawka godzinowa (PLN/h)',
                      prefixIcon: const Icon(Icons.payments_outlined),
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8),
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  TextField(
                    controller: hoursController,
                    keyboardType: TextInputType.number,
                    decoration: InputDecoration(
                      labelText: 'Docelowa liczba godzin / m-c',
                      prefixIcon: const Icon(Icons.timer),
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8),
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  TextField(
                    controller: shiftsController,
                    keyboardType: TextInputType.number,
                    decoration: InputDecoration(
                      labelText: 'Docelowa liczba zmian / m-c',
                      prefixIcon: const Icon(Icons.calendar_view_day),
                      border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8),
                      ),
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
                onPressed: () async {
                  Navigator.pop(context);
                  final rawRate =
                      hourlyRateController.text.replaceAll(',', '.').trim();
                  await _savePreferences(
                    user.id,
                    int.tryParse(hoursController.text),
                    int.tryParse(shiftsController.text),
                    double.tryParse(rawRate),
                    rawRate.isEmpty,
                  );
                },
                child: const Text('Zapisz'),
              ),
            ],
          ),
    );
  }

  Future<void> _savePreferences(
    String userId,
    int? targetHours,
    int? targetShifts,
    double? hourlyRate,
    bool clearHourlyRate,
  ) async {
    try {
      final api = ref.read(apiServiceProvider);
      // If the user cleared both fields, we want to erase them on the backend
      final clearTargets = targetHours == null && targetShifts == null;
      await api.updateUser(
        userId,
        targetHoursPerMonth: targetHours,
        targetShiftsPerMonth: targetShifts,
        clearTargets: clearTargets,
        hourlyRate: hourlyRate,
        clearHourlyRate: clearHourlyRate,
      );

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Zapisano ustawienia pracownika'),
            backgroundColor: Colors.green,
          ),
        );
      }

      await _loadData(); // Refresh to see updated targets if needed or just for consistency
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Błąd: ${ApiErrorHandler.extractMessage(e)}'), backgroundColor: Colors.red),
        );
      }
    }
  }

  void _showPasswordDialog(TeamMember user) {
    final newPasswordController = TextEditingController();
    final confirmPasswordController = TextEditingController();
    String? errorText;

    showDialog(
      context: context,
      builder:
          (context) => StatefulBuilder(
            builder:
                (context, setDialogState) => AlertDialog(
                  title: Text('Zmień hasło: ${user.fullName}'),
                  content: SizedBox(
                    width: 300,
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        TextField(
                          controller: newPasswordController,
                          obscureText: true,
                          decoration: InputDecoration(
                            labelText: 'Nowe hasło',
                            helperText: 'Min. 8 znaków, cyfra i wielka litera',
                            prefixIcon: const Icon(Icons.lock),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(8),
                            ),
                          ),
                        ),
                        const SizedBox(height: 16),
                        TextField(
                          controller: confirmPasswordController,
                          obscureText: true,
                          decoration: InputDecoration(
                            labelText: 'Powtórz hasło',
                            prefixIcon: const Icon(Icons.lock_outline),
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(8),
                            ),
                            errorText: errorText,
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
                      onPressed: () async {
                        final newPass = newPasswordController.text;
                        final confirmPass = confirmPasswordController.text;

                        final passError = ApiErrorHandler.validatePassword(newPass);
                        if (passError != null) {
                          setDialogState(() => errorText = passError);
                          return;
                        }
                        if (newPass != confirmPass) {
                          setDialogState(
                            () => errorText = 'Hasła nie są zgodne',
                          );
                          return;
                        }

                        Navigator.pop(context);
                        await _resetPassword(user.id, newPass);
                      },
                      child: const Text('Zapisz'),
                    ),
                  ],
                ),
          ),
    );
  }

  Future<void> _resetPassword(String userId, String newPassword) async {
    try {
      final api = ref.read(apiServiceProvider);
      await api.resetUserPassword(userId, newPassword);

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: const Text('Hasło zostało zmienione'),
            backgroundColor: Colors.green.shade600,
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Błąd: ${ApiErrorHandler.extractMessage(e)}'),
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    Widget content;

    if (_isLoading) {
      content = const Center(child: CircularProgressIndicator());
    } else if (_error != null) {
      content = Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Text('Błąd: $_error'),
            const SizedBox(height: 16),
            ElevatedButton(onPressed: _loadData, child: const Text('Ponów')),
          ],
        ),
      );
    } else if (_users == null || _users!.isEmpty) {
      content = Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(Icons.people_outline, size: 64, color: Colors.grey.shade400),
            const SizedBox(height: 16),
            Text(
              'Brak pracowników',
              style: GoogleFonts.inter(
                fontSize: 18,
                color: Colors.grey.shade600,
              ),
            ),
          ],
        ),
      );
    } else {
      content = RefreshIndicator(
        onRefresh: _loadData,
        child: ListView.builder(
          padding: const EdgeInsets.all(16),
          itemCount: _users!.length,
          itemBuilder: (context, index) {
            final user = _users![index];
            final userRoles =
                _roles?.where((r) => user.jobRoleIds.contains(r.id)).toList() ??
                [];

            return Card(
              margin: const EdgeInsets.only(bottom: 12),
              color: user.isActive ? null : Colors.grey.shade100,
              child: Opacity(
                opacity: user.isActive ? 1.0 : 0.6,
                child: ListTile(
                  leading: Stack(
                    children: [
                      CircleAvatar(
                        backgroundColor:
                            user.isActive
                                ? Theme.of(context).colorScheme.primaryContainer
                                : Colors.grey.shade300,
                        child: Text(
                          user.fullName.isNotEmpty
                              ? user.fullName[0].toUpperCase()
                              : '?',
                          style: TextStyle(
                            color:
                                user.isActive
                                    ? Theme.of(
                                      context,
                                    ).colorScheme.onPrimaryContainer
                                    : Colors.grey.shade600,
                          ),
                        ),
                      ),
                      if (!user.isActive)
                        Positioned(
                          right: 0,
                          bottom: 0,
                          child: Container(
                            width: 12,
                            height: 12,
                            decoration: BoxDecoration(
                              color: Theme.of(context).colorScheme.error,
                              shape: BoxShape.circle,
                              border: Border.all(
                                color: Colors.white,
                                width: 1.5,
                              ),
                            ),
                          ),
                        ),
                    ],
                  ),
                  title: Row(
                    children: [
                      Expanded(
                        child: Text(
                          user.fullName,
                          style: GoogleFonts.inter(fontWeight: FontWeight.w600),
                        ),
                      ),
                      if (!user.isActive)
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 6,
                            vertical: 2,
                          ),
                          decoration: BoxDecoration(
                            color: Theme.of(context).colorScheme.errorContainer,
                            borderRadius: BorderRadius.circular(4),
                            border: Border.all(
                              color: Theme.of(
                                context,
                              ).colorScheme.error.withOpacity(0.5),
                            ),
                          ),
                          child: Text(
                            'NIEAKTYWNY',
                            style: TextStyle(
                              fontSize: 9,
                              fontWeight: FontWeight.bold,
                              color: Theme.of(context).colorScheme.error,
                            ),
                          ),
                        ),
                    ],
                  ),
                  subtitle: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        user.hourlyRate != null
                            ? '@${user.username} • ${user.hourlyRate!.toStringAsFixed(2)} PLN/h'
                            : '@${user.username}',
                        style: TextStyle(color: Colors.grey.shade600),
                      ),

                      // Next Shift Display
                      if (user.nextShift != null && user.isActive) ...[
                        const SizedBox(height: 4),
                        Row(
                          children: [
                            Icon(
                              Icons.calendar_today,
                              size: 14,
                              color: Theme.of(context).colorScheme.primary,
                            ),
                            const SizedBox(width: 4),
                            Text(
                              'Następna: ${user.nextShift!.shiftName} (${user.nextShift!.roleName})',
                              style: GoogleFonts.inter(
                                fontSize: 12,
                                fontWeight: FontWeight.w600,
                                color: Theme.of(context).colorScheme.primary,
                              ),
                            ),
                          ],
                        ),
                        Text(
                          '${user.nextShift!.date.day}.${user.nextShift!.date.month}  ${user.nextShift!.startTime} - ${user.nextShift!.endTime}',
                          style: GoogleFonts.inter(
                            fontSize: 12,
                            color: Colors.grey.shade700,
                          ),
                        ),
                      ] else if (user.isActive) ...[
                        const SizedBox(height: 4),
                        Text(
                          'Brak nadchodzących zmian',
                          style: TextStyle(
                            fontSize: 12,
                            color: Colors.grey.shade500,
                            fontStyle: FontStyle.italic,
                          ),
                        ),
                      ],

                      if (userRoles.isNotEmpty) ...[
                        const SizedBox(height: 8),
                        Wrap(
                          spacing: 4,
                          runSpacing: 4,
                          children:
                              userRoles
                                  .map(
                                    (role) => Chip(
                                      label: Text(
                                        role.name,
                                        style: const TextStyle(
                                          fontSize: 12,
                                          color: Colors.white,
                                        ),
                                      ),
                                      backgroundColor: _parseHexColor(
                                        role.colorHex,
                                      ),
                                      padding: EdgeInsets.zero,
                                      materialTapTargetSize:
                                          MaterialTapTargetSize.shrinkWrap,
                                    ),
                                  )
                                  .toList(),
                        ),
                      ],
                    ],
                  ),
                  trailing: PopupMenuButton<String>(
                    icon: const Icon(Icons.more_vert, color: Colors.grey),
                    onSelected: (value) {
                      switch (value) {
                        case 'details':
                          showDialog(
                            context: context,
                            builder:
                                (context) => EmployeeDetailDialog(
                                  user: user,
                                  onEdit: () => _showPreferencesDialog(user),
                                  onEditRoles: () => _showRoleDialog(user),
                                  onResetPassword:
                                      () => _showPasswordDialog(user),
                                  onEditName: () => _showEditUserDialog(user),
                                ),
                          );
                          break;
                        case 'edit_name':
                          _showEditUserDialog(user);
                          break;
                        case 'toggle_active':
                          _toggleUserActive(user);
                          break;
                      }
                    },
                    itemBuilder:
                        (context) => [
                          const PopupMenuItem(
                            value: 'details',
                            child: ListTile(
                              leading: Icon(Icons.info_outline),
                              title: Text('Szczegóły'),
                              contentPadding: EdgeInsets.zero,
                            ),
                          ),
                          const PopupMenuItem(
                            value: 'edit_name',
                            child: ListTile(
                              leading: Icon(Icons.edit),
                              title: Text('Edytuj dane'),
                              contentPadding: EdgeInsets.zero,
                            ),
                          ),
                          PopupMenuItem(
                            value: 'toggle_active',
                            child: ListTile(
                              leading: Icon(
                                user.isActive ? Icons.person_off : Icons.person,
                                color:
                                    user.isActive
                                        ? Theme.of(context).colorScheme.tertiary
                                        : Colors.green,
                              ),
                              title: Text(
                                user.isActive ? 'Dezaktywuj' : 'Aktywuj',
                              ),
                              contentPadding: EdgeInsets.zero,
                            ),
                          ),
                        ],
                  ),
                  onTap: () {
                    showDialog(
                      context: context,
                      builder:
                          (context) => EmployeeDetailDialog(
                            user: user,
                            onEdit: () => _showPreferencesDialog(user),
                            onEditRoles: () => _showRoleDialog(user),
                            onResetPassword: () => _showPasswordDialog(user),
                            onEditName: () => _showEditUserDialog(user),
                          ),
                    );
                  },
                ),
              ),
            );
          },
        ),
      );
    }

    return Scaffold(
      body: Column(
        children: [
          // Show inactive toggle
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
            child: Row(
              children: [
                Icon(Icons.filter_list, size: 18, color: Colors.grey.shade600),
                const SizedBox(width: 8),
                Text(
                  'Pokaż nieaktywnych',
                  style: GoogleFonts.inter(fontSize: 13),
                ),
                const SizedBox(width: 8),
                Switch(
                  value: _showInactive,
                  onChanged: (v) {
                    setState(() => _showInactive = v);
                    _loadData();
                  },
                ),
                const Spacer(),
                OutlinedButton.icon(
                  onPressed: _showMonthlyHoursDialog,
                  icon: const Icon(Icons.schedule, size: 18),
                  label: const Text('Godziny w miesiącu'),
                ),
              ],
            ),
          ),
          Expanded(child: content),
        ],
      ),
      floatingActionButton: FloatingActionButton(
        onPressed: _showAddUserDialog,
        child: const Icon(Icons.person_add),
      ),
    );
  }

  void _showMonthlyHoursDialog() {
    showDialog(
      context: context,
      builder: (context) => _MonthlyHoursDialog(
        onOpenUserDetails: (userId) {
          final match = _users?.where((u) => u.id == userId).toList();
          if (match != null && match.isNotEmpty) {
            final user = match.first;
            showDialog(
              context: this.context,
              builder: (ctx) => EmployeeDetailDialog(
                user: user,
                onEdit: () => _showPreferencesDialog(user),
                onEditRoles: () => _showRoleDialog(user),
                onResetPassword: () => _showPasswordDialog(user),
                onEditName: () => _showEditUserDialog(user),
              ),
            );
          }
        },
      ),
    );
  }

  void _showAddUserDialog() {
    final formKey = GlobalKey<FormState>();
    final usernameController = TextEditingController();
    final passwordController = TextEditingController();
    final fullNameController = TextEditingController();
    final emailController = TextEditingController();
    final hoursController = TextEditingController();
    final shiftsController = TextEditingController();
    final hourlyRateController = TextEditingController();
    String roleSystem = 'EMPLOYEE';
    bool isLoading = false;

    showDialog(
      context: context,
      builder:
          (context) => StatefulBuilder(
            builder:
                (context, setDialogState) => AlertDialog(
                  title: const Text('Dodaj pracownika'),
                  content: SizedBox(
                    width: 400,
                    child: Form(
                      key: formKey,
                      child: SingleChildScrollView(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            TextFormField(
                              controller: passwordController,
                              decoration: const InputDecoration(
                                labelText: 'Hasło *',
                                helperText: 'Min. 8 znaków, cyfra i wielka litera',
                              ),
                              obscureText: true,
                              validator: ApiErrorHandler.validatePassword,
                            ),
                            const SizedBox(height: 16),
                            TextFormField(
                              controller: fullNameController,
                              decoration: const InputDecoration(
                                labelText: 'Pełna nazwa *',
                              ),
                              validator:
                                  (v) =>
                                      v != null && v.isNotEmpty
                                          ? null
                                          : 'Wymagane',
                            ),
                            const SizedBox(height: 16),
                            TextFormField(
                              controller: emailController,
                              decoration: const InputDecoration(
                                labelText: 'Email *',
                                hintText: 'np. jan.kowalski@firma.pl',
                              ),
                              keyboardType: TextInputType.emailAddress,
                              validator: (v) {
                                final val = v?.trim() ?? '';
                                if (val.isEmpty) return 'Email jest wymagany';
                                final re = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');
                                if (!re.hasMatch(val)) {
                                  return 'Nieprawidłowy format adresu e-mail';
                                }
                                return null;
                              },
                            ),
                            const SizedBox(height: 16),
                            DropdownButtonFormField<String>(
                              value: roleSystem,
                              decoration: const InputDecoration(
                                labelText: 'Rola systemowa',
                              ),
                              items: const [
                                DropdownMenuItem(
                                  value: 'EMPLOYEE',
                                  child: Text('Pracownik'),
                                ),
                                DropdownMenuItem(
                                  value: 'MANAGER',
                                  child: Text('Manager'),
                                ),
                              ],
                              onChanged:
                                  (v) => setDialogState(() => roleSystem = v!),
                            ),
                            const SizedBox(height: 16),
                            Row(
                              children: [
                                Expanded(
                                  child: TextFormField(
                                    controller: hoursController,
                                    keyboardType: TextInputType.number,
                                    decoration: const InputDecoration(
                                      labelText: 'Cel Godzin',
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 16),
                                Expanded(
                                  child: TextFormField(
                                    controller: shiftsController,
                                    keyboardType: TextInputType.number,
                                    decoration: const InputDecoration(
                                      labelText: 'Cel Zmian',
                                    ),
                                  ),
                                ),
                              ],
                            ),
                            const SizedBox(height: 16),
                            TextFormField(
                              controller: hourlyRateController,
                              keyboardType: const TextInputType.numberWithOptions(
                                decimal: true,
                              ),
                              decoration: const InputDecoration(
                                labelText: 'Domyślna stawka godzinowa (PLN/h)',
                              ),
                            ),
                            if (isLoading)
                              const Padding(
                                padding: EdgeInsets.only(top: 16.0),
                                child: Center(
                                  child: CircularProgressIndicator(),
                                ),
                              ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  actions: [
                    TextButton(
                      onPressed:
                          isLoading ? null : () => Navigator.pop(context),
                      child: const Text('Anuluj'),
                    ),
                    FilledButton(
                      onPressed:
                          isLoading
                              ? null
                              : () async {
                                if (!formKey.currentState!.validate()) return;

                                setDialogState(() => isLoading = true);

                                try {
                                  final api = ref.read(apiServiceProvider);
                                  await api.createUser(
                                    password: passwordController.text,
                                    fullName: fullNameController.text,
                                    roleSystem: roleSystem,
                                    email: emailController.text.trim().toLowerCase(),
                                    targetHoursPerMonth: int.tryParse(
                                      hoursController.text,
                                    ),
                                    targetShiftsPerMonth: int.tryParse(
                                      shiftsController.text,
                                    ),
                                    hourlyRate: double.tryParse(
                                      hourlyRateController.text
                                          .replaceAll(',', '.')
                                          .trim(),
                                    ),
                                  );

                                  if (context.mounted) {
                                    Navigator.pop(context);
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      const SnackBar(
                                        content: Text('Dodano pracownika'),
                                        backgroundColor: Colors.green,
                                      ),
                                    );
                                    _loadData();
                                  }
                                } catch (e) {
                                  if (context.mounted) {
                                    setDialogState(() => isLoading = false);
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      SnackBar(
                                        content: Text('Błąd: ${ApiErrorHandler.extractMessage(e)}'),
                                        backgroundColor:
                                            Theme.of(context).colorScheme.error,
                                      ),
                                    );
                                  }
                                }
                              },
                      child: const Text('Dodaj'),
                    ),
                  ],
                ),
          ),
    );
  }
}


class _MonthlyHoursDialog extends ConsumerStatefulWidget {
  final void Function(String userId)? onOpenUserDetails;

  const _MonthlyHoursDialog({this.onOpenUserDetails});

  @override
  ConsumerState<_MonthlyHoursDialog> createState() => _MonthlyHoursDialogState();
}

class _MonthlyHoursDialogState extends ConsumerState<_MonthlyHoursDialog> {
  late int _month;
  late int _year;
  late Future<List<Map<String, dynamic>>> _hoursFuture;

  static const List<String> _monthNames = [
    'Styczeń',
    'Luty',
    'Marzec',
    'Kwiecień',
    'Maj',
    'Czerwiec',
    'Lipiec',
    'Sierpień',
    'Wrzesień',
    'Październik',
    'Listopad',
    'Grudzień',
  ];

  @override
  void initState() {
    super.initState();
    final now = DateTime.now();
    _month = now.month;
    _year = now.year;
    _hoursFuture = _loadHours();
  }

  Future<List<Map<String, dynamic>>> _loadHours() {
    return ref.read(apiServiceProvider).getEmployeeHours(_month, _year);
  }

  void _changeMonth(int delta) {
    setState(() {
      var m = _month + delta;
      var y = _year;
      while (m <= 0) {
        m += 12;
        y -= 1;
      }
      while (m > 12) {
        m -= 12;
        y += 1;
      }
      _month = m;
      _year = y;
      _hoursFuture = _loadHours();
    });
  }

  @override
  Widget build(BuildContext context) {
    final monthLabel = '${_monthNames[_month - 1]} $_year';
    return Dialog(
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
      child: Container(
        width: 620,
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.8,
        ),
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  Icons.schedule,
                  color: Theme.of(context).colorScheme.primary,
                ),
                const SizedBox(width: 8),
                Text(
                  'Godziny pracowników',
                  style: GoogleFonts.inter(
                    fontSize: 18,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                const Spacer(),
                IconButton(
                  icon: const Icon(Icons.chevron_left),
                  tooltip: 'Poprzedni miesiąc',
                  onPressed: () => _changeMonth(-1),
                ),
                Text(
                  monthLabel,
                  style: GoogleFonts.inter(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                IconButton(
                  icon: const Icon(Icons.chevron_right),
                  tooltip: 'Następny miesiąc',
                  onPressed: () => _changeMonth(1),
                ),
              ],
            ),
            const Divider(height: 24),
            Expanded(
              child: FutureBuilder<List<Map<String, dynamic>>>(
                future: _hoursFuture,
                builder: (context, snapshot) {
                  if (snapshot.connectionState == ConnectionState.waiting) {
                    return const Center(child: CircularProgressIndicator());
                  }
                  if (snapshot.hasError) {
                    return Center(
                      child: Text(
                        'Błąd ładowania godzin: ${snapshot.error}',
                        style: const TextStyle(color: Colors.red),
                      ),
                    );
                  }
                  final rows = snapshot.data ?? const [];
                  if (rows.isEmpty) {
                    return const Center(child: Text('Brak pracowników.'));
                  }
                  return ListView.separated(
                    itemCount: rows.length,
                    separatorBuilder: (_, __) => const Divider(height: 1),
                    itemBuilder: (context, index) {
                      final r = rows[index];
                      final name = (r['user_name'] ?? 'Nieznany').toString();
                      final worked =
                          (r['worked_hours'] as num?)?.toDouble() ?? 0.0;
                      final planned =
                          (r['planned_hours'] as num?)?.toDouble() ??
                          (r['total_hours'] as num?)?.toDouble() ??
                          0.0;
                      final workedShifts =
                          (r['worked_shift_count'] as num?)?.toInt() ?? 0;
                      final plannedShifts =
                          (r['shift_count'] as num?)?.toInt() ?? 0;
                      final target = r['target_hours_per_month'] as num?;
                      final userId = r['user_id']?.toString();

                      return ListTile(
                        title: Text(
                          name,
                          style: GoogleFonts.inter(fontWeight: FontWeight.w600),
                        ),
                        subtitle: Text(
                          'Zatwierdzone: $workedShifts zm.  •  Grafik: $plannedShifts zm.'
                          '${target != null ? '  •  Cel: ${target}h' : ''}',
                          style: TextStyle(
                            fontSize: 12,
                            color: Colors.grey.shade600,
                          ),
                        ),
                        trailing: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          crossAxisAlignment: CrossAxisAlignment.end,
                          children: [
                            Text(
                              '${worked.toStringAsFixed(1)} h',
                              style: GoogleFonts.inter(
                                fontSize: 15,
                                fontWeight: FontWeight.bold,
                                color: Colors.green.shade700,
                              ),
                            ),
                            Text(
                              'Plan: ${planned.toStringAsFixed(1)} h',
                              style: TextStyle(
                                fontSize: 12,
                                color: Colors.blue.shade700,
                              ),
                            ),
                          ],
                        ),
                        onTap: userId == null || widget.onOpenUserDetails == null
                            ? null
                            : () {
                                Navigator.of(context).pop();
                                widget.onOpenUserDetails!(userId);
                              },
                      );
                    },
                  );
                },
              ),
            ),
            const SizedBox(height: 12),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(
                onPressed: () => Navigator.of(context).pop(),
                child: const Text('Zamknij'),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
