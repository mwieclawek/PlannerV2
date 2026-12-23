import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/models/models.dart';
import 'package:frontend/providers/providers.dart';
import 'package:frontend/screens/employee/employee_settings_screen.dart';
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
      gcalTitleTemplate: '{rola} — {restauracja}',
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

      // Google Calendar live preview contains role and Polish placeholders (no {coworkers})
      expect(find.text('Kelner — Restauracja'), findsOneWidget);
      expect(find.text('Rola ({rola})'), findsOneWidget);
      expect(find.text('Restauracja ({restauracja})'), findsOneWidget);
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
}
