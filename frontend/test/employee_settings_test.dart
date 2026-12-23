import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/models/models.dart';
import 'package:frontend/providers/providers.dart';
import 'package:frontend/screens/employee/employee_settings_screen.dart';
import 'package:frontend/screens/employee/my_schedule_screen.dart';
import 'package:frontend/services/api_service.dart';
import 'package:frontend/widgets/availability_grid.dart';
import 'package:intl/date_symbol_data_local.dart';

class _FakePreferencesApi extends ApiService {
  Map<String, dynamic>? lastSavedPrefs;
  List<RecurringAvailabilityItemModel>? lastSavedTemplate;
  List<AvailabilityUpdate>? lastSavedAvailability;

  _FakePreferencesApi() : super('http://test.local');

  @override
  Future<void> updateAvailability(List<AvailabilityUpdate> updates) async {
    lastSavedAvailability = List<AvailabilityUpdate>.from(updates);
  }

  @override
  Future<UserPreferencesModel> getEmployeePreferences() async {
    return const UserPreferencesModel(
      gcalTitleTemplate: '{rola} - {restauracja}',
      maxShiftDurationHours: 8.5,
      assignedRoles: [
        EmployeeAssignedRoleItem(id: 1, name: 'Kelner', colorHex: '#2196F3'),
        EmployeeAssignedRoleItem(id: 2, name: 'Barista', colorHex: '#795548'),
      ],
      preferredRoleIds: [1, 2],
      availableGcalPlaceholders: [
        {'token': '{rola}', 'label': 'Rola'},
        {'token': '{zmiana}', 'label': 'Zmiana'},
        {'token': '{restauracja}', 'label': 'Restauracja'},
        {'token': '{godziny}', 'label': 'Godziny'},
      ],
    );
  }

  @override
  Future<UserPreferencesModel> updateEmployeePreferences(
    Map<String, dynamic> data,
  ) async {
    lastSavedPrefs = Map<String, dynamic>.from(data);
    return UserPreferencesModel.fromJson({
      ...data,
      'max_shift_duration_hours': 8.5,
      'assigned_roles': [
        {'id': 1, 'name': 'Kelner', 'color_hex': '#2196F3'},
        {'id': 2, 'name': 'Barista', 'color_hex': '#795548'},
      ],
    });
  }

  @override
  Future<List<RecurringAvailabilityItemModel>> getAvailabilityTemplate() async {
    return const [
      RecurringAvailabilityItemModel(
        dayOfWeek: 0,
        shiftDefId: 10,
        status: AvailabilityStatus.available,
      ),
    ];
  }

  @override
  Future<List<RecurringAvailabilityItemModel>> saveAvailabilityTemplate(
    List<RecurringAvailabilityItemModel> items,
  ) async {
    lastSavedTemplate = items;
    return items;
  }

  @override
  Future<List<ShiftDefinition>> getShifts({bool allShifts = false}) async {
    return [
      ShiftDefinition(
        id: 10,
        name: 'Poranna',
        startTime: '08:00:00',
        endTime: '16:30:00',
        applicableDays: const [0, 1, 2, 3, 4, 5, 6],
      ),
    ];
  }

  @override
  Future<List<Availability>> getAvailability(DateTime start, DateTime end) async =>
      const [];

  @override
  Future<List<LeaveRequest>> getMyLeaveRequests({String? status}) async =>
      const [];
}

void main() {
  setUpAll(() async {
    await initializeDateFormatting('pl_PL', null);
  });

  testWidgets(
    'EmployeeSettingsScreen renders GCal preview, dynamic max shift hours, role priority reorder and saves preferences',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 1600);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fakeApi = _FakePreferencesApi();

      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
          child: const MaterialApp(home: EmployeeSettingsScreen()),
        ),
      );
      await tester.pumpAndSettle();

      // Google Calendar live preview contains role and ONLY preset ChoiceChips (row 1 placeholder ActionChips removed)
      expect(find.text('Kelner - Restauracja'), findsOneWidget);
      expect(find.text('Rola ({rola})'), findsNothing);
      expect(find.text('Restauracja ({restauracja})'), findsNothing);
      expect(find.widgetWithText(ChoiceChip, '{rola} - {restauracja}'), findsOneWidget);
      expect(find.widgetWithText(ChoiceChip, '{rola} ({zmiana})'), findsOneWidget);
      expect(find.widgetWithText(ChoiceChip, '{restauracja}: {rola}'), findsOneWidget);
      expect(find.widgetWithText(ChoiceChip, '{zmiana} • {rola} ({godziny})'), findsOneWidget);
      expect(find.textContaining('{coworkers}'), findsNothing);

      // Coworkers label says "Na zmianie:" when enabled
      await tester.tap(find.text('Pokaż kto jest na zmianie (w opisie)'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Na zmianie:'), findsOneWidget);
      expect(find.textContaining('Współpracownicy:'), findsNothing);

      // Section 2 has no "(AI)" and uses permission wording
      expect(find.text('Preferencje grafiku i ról'), findsOneWidget);
      expect(find.textContaining('(AI)'), findsNothing);
      expect(find.text('Zezwalaj na zmiany dłuższe niż 8.5 h'), findsOneWidget);

      // Multi-role checkbox toggles role ordering UI
      final roleOrderCheckbox = find.text('Preferuj role w kolejności');
      expect(roleOrderCheckbox, findsOneWidget);
      await tester.tap(roleOrderCheckbox);
      await tester.pumpAndSettle();

      expect(find.text('Barista'), findsOneWidget);
      // Move Barista up so it becomes priority #1
      final moveUpButtons = find.byTooltip('Przesuń w górę');
      await tester.tap(moveUpButtons.last);
      await tester.pumpAndSettle();

      // Save all settings
      await tester.tap(find.text('Zapisz'));
      await tester.pumpAndSettle();

      expect(fakeApi.lastSavedPrefs, isNotNull);
      expect(fakeApi.lastSavedPrefs!['prefer_role_order'], isTrue);
      expect(fakeApi.lastSavedPrefs!['preferred_role_ids'], equals([2, 1]));
    },
  );

  testWidgets(
    'AvailabilityGrid loads recurring template into week draft and marks unsaved changes',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fakeApi = _FakePreferencesApi();
      final container = ProviderContainer(
        overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
      );
      addTearDown(container.dispose);

      final shifts = [
        ShiftDefinition(
          id: 10,
          name: 'Poranna',
          startTime: '08:00:00',
          endTime: '16:30:00',
          applicableDays: const [0, 1, 2, 3, 4, 5, 6],
        ),
      ];

      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            home: Scaffold(
              body: AvailabilityGrid(
                weekStart: DateTime(2027, 1, 4),
                shifts: shifts,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(container.read(hasUnsavedAvailabilityChangesProvider), isFalse);
      final loadBtn = find.text('Wczytaj stały szablon');
      expect(loadBtn, findsOneWidget);
      await tester.tap(loadBtn);
      await tester.pumpAndSettle();

      expect(container.read(hasUnsavedAvailabilityChangesProvider), isTrue);
      // Wait out AppToast auto-dismiss timer cleanly
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'AvailabilityGrid shows dual save buttons and Zapisz zmiany skips untouched template week',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fakeApi = _FakePreferencesApi();
      final container = ProviderContainer(
        overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
      );
      addTearDown(container.dispose);

      final shifts = [
        ShiftDefinition(
          id: 10,
          name: 'Poranna',
          startTime: '08:00:00',
          endTime: '16:30:00',
          applicableDays: const [0, 1, 2, 3, 4, 5, 6],
        ),
      ];

      Future<void> pumpWeek(DateTime ws) async {
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: container,
            child: MaterialApp(
              home: Scaffold(
                body: AvailabilityGrid(weekStart: ws, shifts: shifts),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      // Week 1: manual edit
      final w1 = DateTime(2027, 1, 4);
      await pumpWeek(w1);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      // Week 2: manual edit
      final w2 = DateTime(2027, 1, 11);
      await pumpWeek(w2);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      // Week 3: loaded from template ONLY (not manually edited)
      final w3 = DateTime(2027, 1, 18);
      await pumpWeek(w3);
      await tester.tap(find.text('Wczytaj stały szablon'));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();

      // Move 1 week back to Week 2
      await pumpWeek(w2);

      // Both buttons are shown
      expect(find.text('Zapisz zmiany'), findsOneWidget);
      expect(find.textContaining('Zapisz wszystkie zmiany'), findsOneWidget);

      // Tap "Zapisz zmiany" -> should save ONLY Week 1 + Week 2 (14 entries), skipping Week 3 template
      await tester.tap(find.text('Zapisz zmiany'));
      await tester.pumpAndSettle();
      expect(fakeApi.lastSavedAvailability, isNotNull);
      expect(fakeApi.lastSavedAvailability!.length, equals(14));
      expect(
        fakeApi.lastSavedAvailability!.any((u) => !u.date.isBefore(w3)),
        isFalse,
      );
      expect(container.read(hasUnsavedAvailabilityChangesProvider), isFalse);

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'Single-role employee hides Preferuj role w kolejności and formats integer max hours',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 1400);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final fakeApi = _FakePreferencesApi();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiServiceProvider.overrideWithValue(fakeApi),
            employeePreferencesProvider.overrideWith(
              (ref) async => const UserPreferencesModel(
                maxShiftDurationHours: 8.0,
                assignedRoles: [
                  EmployeeAssignedRoleItem(id: 1, name: 'Kelner', colorHex: '#2196F3'),
                ],
                preferredRoleIds: [1],
              ),
            ),
          ],
          child: const MaterialApp(home: EmployeeSettingsScreen()),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Zezwalaj na zmiany dłuższe niż 8 h'), findsOneWidget);
      expect(find.text('Preferuj role w kolejności'), findsNothing);
    },
  );

  testWidgets(
    '3-role priority reorder enforces top/bottom disabled bounds and saves exact order',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 1800);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final fakeApi = _FakePreferencesApi();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiServiceProvider.overrideWithValue(fakeApi),
            employeePreferencesProvider.overrideWith(
              (ref) async => const UserPreferencesModel(
                maxShiftDurationHours: 8.5,
                assignedRoles: [
                  EmployeeAssignedRoleItem(id: 1, name: 'Kelner', colorHex: '#2196F3'),
                  EmployeeAssignedRoleItem(id: 2, name: 'Barista', colorHex: '#795548'),
                  EmployeeAssignedRoleItem(id: 3, name: 'Kucharz', colorHex: '#F44336'),
                ],
                preferredRoleIds: [1, 2, 3],
              ),
            ),
          ],
          child: const MaterialApp(home: EmployeeSettingsScreen()),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.text('Preferuj role w kolejności'));
      await tester.pumpAndSettle();

      final upButtons = tester
          .widgetList<IconButton>(
            find.byWidgetPredicate(
              (w) => w is IconButton && w.tooltip == 'Przesuń w górę',
            ),
          )
          .toList();
      final downButtons = tester
          .widgetList<IconButton>(
            find.byWidgetPredicate(
              (w) => w is IconButton && w.tooltip == 'Przesuń w dół',
            ),
          )
          .toList();
      expect(upButtons.length, equals(3));
      expect(upButtons.first.onPressed, isNull);
      expect(downButtons.last.onPressed, isNull);

      // Move Kucharz (index 2) up twice -> [3, 1, 2]
      await tester.tap(find.byTooltip('Przesuń w górę').last);
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Przesuń w górę').at(1));
      await tester.pumpAndSettle();

      await tester.tap(find.text('Zapisz'));
      await tester.pumpAndSettle();
      expect(fakeApi.lastSavedPrefs!['preferred_role_ids'], equals([3, 1, 2]));

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'Legacy English preview, preset/placeholder chips, longer shift toggle, and notification mute persist',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 2600);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final fakeApi = _FakePreferencesApi();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiServiceProvider.overrideWithValue(fakeApi),
            employeePreferencesProvider.overrideWith(
              (ref) async => const UserPreferencesModel(
                gcalTitleTemplate: '{role} | {restaurant}',
                maxShiftDurationHours: 8.5,
                assignedRoles: [
                  EmployeeAssignedRoleItem(id: 1, name: 'Kelner', colorHex: '#2196F3'),
                  EmployeeAssignedRoleItem(id: 2, name: 'Barista', colorHex: '#795548'),
                ],
                preferredRoleIds: [1, 2],
              ),
            ),
          ],
          child: const MaterialApp(home: EmployeeSettingsScreen()),
        ),
      );
      await tester.pumpAndSettle();

      // Legacy English template renders cleanly
      expect(find.text('Kelner | Restauracja'), findsOneWidget);

      // Preset ChoiceChip updates template & live preview
      await tester.tap(find.text('{rola} ({zmiana})'));
      await tester.pumpAndSettle();
      expect(find.text('Kelner (Poranna)'), findsOneWidget);

      // Row 1 placeholder ActionChips are removed
      expect(find.text('Godziny ({godziny})'), findsNothing);

      // Toggle longer shifts permission ON
      await tester.tap(find.text('Zezwalaj na zmiany dłuższe niż 8.5 h'));
      await tester.pumpAndSettle();

      // Mute announcements (scroll into view on smaller viewports)
      await tester.scrollUntilVisible(
        find.text('Ogłoszenia zespołu'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('Ogłoszenia zespołu'));
      await tester.pumpAndSettle();

      await tester.tap(find.text('Zapisz'));
      await tester.pumpAndSettle();

      expect(fakeApi.lastSavedPrefs!['gcal_title_template'], equals('{rola} ({zmiana})'));
      expect(fakeApi.lastSavedPrefs!['prefer_longer_shifts'], isTrue);
      expect(fakeApi.lastSavedPrefs!['notify_announcements'], isFalse);

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'Recurring template grid cycles 3 states, saves exact payload, and clears cleanly',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 2400);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final fakeApi = _FakePreferencesApi();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
          child: const MaterialApp(home: EmployeeSettingsScreen()),
        ),
      );
      await tester.pumpAndSettle();

      // Initial template has Mon (dow=0) = AVAILABLE (Icons.check)
      expect(find.byIcon(Icons.check), findsOneWidget);
      await tester.ensureVisible(find.byIcon(Icons.check));
      // Tap Mon -> UNAVAILABLE (Icons.block)
      await tester.tap(find.byIcon(Icons.check));
      await tester.pumpAndSettle();
      expect(find.byIcon(Icons.block), findsOneWidget);

      // Tap Tue (first Icons.add) -> AVAILABLE (Icons.check)
      await tester.tap(find.byIcon(Icons.add).first);
      await tester.pumpAndSettle();

      await tester.ensureVisible(find.text('Zapisz stały szablon'));
      await tester.tap(find.text('Zapisz stały szablon'));
      await tester.pumpAndSettle();

      expect(fakeApi.lastSavedTemplate, isNotNull);
      final savedByDow = {
        for (final item in fakeApi.lastSavedTemplate!) item.dayOfWeek: item.status
      };
      expect(savedByDow[0], equals(AvailabilityStatus.unavailable));
      expect(savedByDow[1], equals(AvailabilityStatus.available));

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();

      // Clear grid and save empty template
      await tester.tap(find.text('Wyczyść siatkę'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Zapisz stały szablon'));
      await tester.pumpAndSettle();
      expect(fakeApi.lastSavedTemplate, isEmpty);

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'MyScheduleScreen applies defaultScheduleScope=team preference on load',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final fakeApi = _FakeScheduleApi();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiServiceProvider.overrideWithValue(fakeApi),
            employeePreferencesProvider.overrideWith(
              (ref) async => const UserPreferencesModel(
                defaultScheduleScope: 'team',
                defaultTeamViewMode: 'list',
              ),
            ),
          ],
          child: const MaterialApp(home: Scaffold(body: MyScheduleScreen())),
        ),
      );
      await tester.pumpAndSettle();

      expect(fakeApi.teamScheduleCalls, greaterThanOrEqualTo(1));
    },
  );

  testWidgets(
    '3-mode recurring template selector saves exact boolean pairs',
    (tester) async {
      tester.view.physicalSize = const Size(1280, 2000);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final fakeApi = _FakePreferencesApi();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
          child: const MaterialApp(home: EmployeeSettingsScreen()),
        ),
      );
      await tester.pumpAndSettle();
      await tester.pumpAndSettle();

      // Mode 1: Tylko szablon -> (false, false)
      await tester.tap(find.text('Zapisz'));
      await tester.pumpAndSettle();
      expect(fakeApi.lastSavedPrefs!['auto_fill_availability_from_template'], isFalse);
      expect(fakeApi.lastSavedPrefs!['use_template_as_solver_fallback'], isFalse);
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();

      // Mode 2: Automatycznie wypełniaj (bez zapisu) -> (true, false)
      await tester.ensureVisible(find.text('Automatycznie wypełniaj (bez zapisu)'));
      await tester.tap(find.text('Automatycznie wypełniaj (bez zapisu)'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Zapisz'));
      await tester.pumpAndSettle();
      expect(fakeApi.lastSavedPrefs!['auto_fill_availability_from_template'], isTrue);
      expect(fakeApi.lastSavedPrefs!['use_template_as_solver_fallback'], isFalse);
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();

      // Mode 3: Automatycznie składaj dyspozycyjność według szablonu -> (false, true)
      await tester.ensureVisible(
        find.text('Automatycznie składaj dyspozycyjność według szablonu'),
      );
      await tester.tap(
        find.text('Automatycznie składaj dyspozycyjność według szablonu'),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('Zapisz'));
      await tester.pumpAndSettle();
      expect(fakeApi.lastSavedPrefs!['auto_fill_availability_from_template'], isFalse);
      expect(fakeApi.lastSavedPrefs!['use_template_as_solver_fallback'], isTrue);
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );
}

class _FakeScheduleApi extends ApiService {
  _FakeScheduleApi() : super('http://test.local');

  int teamScheduleCalls = 0;

  @override
  Future<List<EmployeeScheduleEntry>> getEmployeeSchedule(
    DateTime start,
    DateTime end,
  ) async =>
      const [];

  @override
  Future<List<ScheduleEntry>> getTeamSchedule(
    DateTime start,
    DateTime end,
  ) async {
    teamScheduleCalls++;
    return const [];
  }

  @override
  Future<Map<String, dynamic>> getScheduleSummary({
    required int year,
    required int month,
    DateTime? weekStart,
    DateTime? weekEnd,
  }) async =>
      const {};

  @override
  Future<List<AnnouncementModel>> getEmployeeAnnouncements() async => const [];

  @override
  Future<Map<String, dynamic>> getMissingAttendance() async =>
      const {'missing': []};

  @override
  Future<List<Map<String, dynamic>>> getEmployeeGiveaways() async => const [];

  @override
  Future<List<ShiftDefinition>> getShifts({bool allShifts = false}) async =>
      const [];

  @override
  Future<List<JobRole>> getRoles() async => const [];
}
