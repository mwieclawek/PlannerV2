import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/models/models.dart';
import 'package:frontend/providers/providers.dart';
import 'package:frontend/services/api_service.dart';
import 'package:frontend/widgets/availability_grid.dart';
import 'package:intl/date_symbol_data_local.dart';

class _FakeApiService extends ApiService {
  _FakeApiService({
    this.prefs = const UserPreferencesModel(),
    this.template = const [],
    Map<String, List<Availability>>? availByWeek,
    this.leaves = const [],
  })  : availByWeek = availByWeek ?? const {},
        super('http://test.local');

  final UserPreferencesModel prefs;
  final List<RecurringAvailabilityItemModel> template;
  final Map<String, List<Availability>> availByWeek;
  final List<LeaveRequest> leaves;

  List<AvailabilityUpdate> lastSavedUpdates = [];
  int updateCalls = 0;

  @override
  Future<void> updateAvailability(List<AvailabilityUpdate> updates) async {
    updateCalls++;
    lastSavedUpdates = List<AvailabilityUpdate>.from(updates);
  }

  @override
  Future<UserPreferencesModel> getEmployeePreferences() async => prefs;

  @override
  Future<List<RecurringAvailabilityItemModel>> getAvailabilityTemplate() async =>
      template;

  @override
  Future<List<Availability>> getAvailability(DateTime start, DateTime end) async {
    final key = start.toIso8601String().split('T')[0];
    return availByWeek[key] ?? const [];
  }

  @override
  Future<List<LeaveRequest>> getMyLeaveRequests({String? status}) async =>
      leaves;
}

void main() {
  setUpAll(() async {
    await initializeDateFormatting('pl_PL', null);
  });

  testWidgets(
    'Multi-week draft buffer keeps changes across weeks and saves both weeks together',
    (tester) async {
      final fakeApi = _FakeApiService();
      final shifts = [
        ShiftDefinition(
          id: 1,
          name: 'Poranna',
          startTime: '08:00',
          endTime: '16:00',
          applicableDays: const [0, 1, 2, 3, 4, 5, 6],
        ),
      ];
      final week1 = DateTime(2026, 11, 2);
      final week2 = DateTime(2026, 11, 9);
      final gridKey = GlobalKey<AvailabilityGridState>();

      // Use a desktop width so the Table layout is active
      tester.view.physicalSize = const Size(1280, 800);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      // Build with a stateful wrapper so we can switch weeks while preserving the State & ProviderScope
      final weekNotifier = ValueNotifier<DateTime>(week1);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            apiServiceProvider.overrideWithValue(fakeApi),
            availabilityProvider.overrideWith((ref, range) async => <Availability>[]),
            myLeaveRequestsProvider.overrideWith((ref) async => <LeaveRequest>[]),
          ],
          child: MaterialApp(
            home: Scaffold(
              body: ValueListenableBuilder<DateTime>(
                valueListenable: weekNotifier,
                builder: (_, ws, __) => AvailabilityGrid(
                  key: gridKey,
                  weekStart: ws,
                  shifts: shifts,
                ),
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Edit Week 1: tap "Ustaw wszystkie na Chcę"
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();
      expect(gridKey.currentState!.hasUnsavedChanges, isTrue);
      expect(gridKey.currentState!.dirtyWeeksCount, equals(1));
      expect(find.text('Zapisz zmiany'), findsOneWidget);

      // Navigate to Week 2 - Week 1 draft must remain kept
      weekNotifier.value = week2;
      await tester.pumpAndSettle();
      expect(gridKey.currentState!.dirtyWeeksCount, equals(1));
      expect(find.text('Zapisz zmiany'), findsOneWidget);

      // Edit Week 2 as well
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();
      expect(gridKey.currentState!.dirtyWeeksCount, equals(2));
      expect(find.text('Zapisz zmiany'), findsOneWidget);
      expect(find.textContaining('Zapisz wszystkie zmiany'), findsOneWidget);

      // Navigate back to Week 1 - unsaved drafts still present
      weekNotifier.value = week1;
      await tester.pumpAndSettle();
      expect(gridKey.currentState!.dirtyWeeksCount, equals(2));
      expect(find.textContaining('Zapisz wszystkie zmiany'), findsOneWidget);

      // Save all drafts in a single call
      await tester.tap(find.textContaining('Zapisz wszystkie zmiany'));
      await tester.pumpAndSettle();

      expect(fakeApi.updateCalls, equals(1));
      // 2 weeks * 7 days * 1 shift = 14 updates
      expect(fakeApi.lastSavedUpdates.length, equals(14));
      expect(gridKey.currentState!.hasUnsavedChanges, isFalse);
      expect(gridKey.currentState!.dirtyWeeksCount, equals(0));
      expect(find.textContaining('Zapisz wszystkie zmiany'), findsNothing);

      // Flush toast timer cleanly
      await tester.pump(const Duration(seconds: 3));
      await tester.pumpAndSettle();
    },
  );

  ShiftDefinition makeShift() => ShiftDefinition(
        id: 1,
        name: 'Poranna',
        startTime: '08:00',
        endTime: '16:00',
        applicableDays: const [0, 1, 2, 3, 4, 5, 6],
      );

  testWidgets(
    'Single dirty week renders only Zapisz zmiany (no Zapisz wszystkie zmiany)',
    (tester) async {
      final fakeApi = _FakeApiService();
      tester.view.physicalSize = const Size(1280, 800);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
          child: MaterialApp(
            home: Scaffold(
              body: AvailabilityGrid(
                weekStart: DateTime(2027, 1, 4),
                shifts: [makeShift()],
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();
      expect(find.text('Zapisz zmiany'), findsOneWidget);
      expect(find.textContaining('Zapisz wszystkie zmiany'), findsNothing);
    },
  );

  testWidgets(
    '3 weeks forward (2 manual + 3rd template) + 1 back: Zapisz wszystkie zmiany saves all 3 weeks',
    (tester) async {
      final fakeApi = _FakeApiService(
        template: const [
          RecurringAvailabilityItemModel(
            dayOfWeek: 0,
            shiftDefId: 1,
            status: AvailabilityStatus.available,
          ),
        ],
      );
      final container = ProviderContainer(
        overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
      );
      addTearDown(container.dispose);

      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final w1 = DateTime(2027, 1, 4);
      final w2 = DateTime(2027, 1, 11);
      final w3 = DateTime(2027, 1, 18);

      Future<void> pumpWeek(DateTime ws) async {
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: container,
            child: MaterialApp(
              home: Scaffold(
                body: AvailabilityGrid(weekStart: ws, shifts: [makeShift()]),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      await pumpWeek(w1);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      await pumpWeek(w2);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      await pumpWeek(w3);
      await tester.tap(find.text('Wczytaj stały szablon'));
      await tester.pumpAndSettle();
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();

      await pumpWeek(w2);
      await tester.tap(find.textContaining('Zapisz wszystkie zmiany'));
      await tester.pumpAndSettle();

      expect(fakeApi.updateCalls, equals(1));
      expect(fakeApi.lastSavedUpdates.length, equals(21));
      expect(container.read(hasUnsavedAvailabilityChangesProvider), isFalse);

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'autoFillAvailabilityFromTemplate promotes edited weeks to manual and skips untouched 3rd week',
    (tester) async {
      final fakeApi = _FakeApiService(
        prefs: const UserPreferencesModel(autoFillAvailabilityFromTemplate: true),
        template: const [
          RecurringAvailabilityItemModel(
            dayOfWeek: 0,
            shiftDefId: 1,
            status: AvailabilityStatus.available,
          ),
        ],
      );
      final container = ProviderContainer(
        overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
      );
      addTearDown(container.dispose);

      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final w1 = DateTime(2027, 1, 4);
      final w2 = DateTime(2027, 1, 11);
      final w3 = DateTime(2027, 1, 18);

      Future<void> pumpWeek(DateTime ws) async {
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: container,
            child: MaterialApp(
              home: Scaffold(
                body: AvailabilityGrid(weekStart: ws, shifts: [makeShift()]),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      // W1 auto-fills -> manual edit promotes it
      await pumpWeek(w1);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      // W2 auto-fills -> manual edit promotes it
      await pumpWeek(w2);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      // W3 auto-fills -> stays untouched template-only
      await pumpWeek(w3);
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();

      // Back to W2, tap "Zapisz zmiany" -> saves W1 + W2 (14 entries), drops W3
      await pumpWeek(w2);
      await tester.tap(find.text('Zapisz zmiany'));
      await tester.pumpAndSettle();

      expect(fakeApi.lastSavedUpdates.length, equals(14));
      expect(fakeApi.lastSavedUpdates.any((u) => !u.date.isBefore(w3)), isFalse);
      expect(container.read(hasUnsavedAvailabilityChangesProvider), isFalse);

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'All-template dirty weeks + 1 back: Zapisz zmiany saves up to current week only',
    (tester) async {
      final fakeApi = _FakeApiService(
        template: const [
          RecurringAvailabilityItemModel(
            dayOfWeek: 0,
            shiftDefId: 1,
            status: AvailabilityStatus.available,
          ),
        ],
      );
      final container = ProviderContainer(
        overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
      );
      addTearDown(container.dispose);

      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final w1 = DateTime(2027, 1, 4);
      final w2 = DateTime(2027, 1, 11);
      final w3 = DateTime(2027, 1, 18);

      Future<void> pumpWeek(DateTime ws) async {
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: container,
            child: MaterialApp(
              home: Scaffold(
                body: AvailabilityGrid(weekStart: ws, shifts: [makeShift()]),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      for (final w in [w1, w2, w3]) {
        await pumpWeek(w);
        await tester.tap(find.text('Wczytaj stały szablon'));
        await tester.pumpAndSettle();
        await tester.pump(const Duration(seconds: 4));
        await tester.pumpAndSettle();
      }

      await pumpWeek(w2);
      await tester.tap(find.text('Zapisz zmiany'));
      await tester.pumpAndSettle();

      expect(fakeApi.lastSavedUpdates.length, equals(14));
      expect(fakeApi.lastSavedUpdates.any((u) => !u.date.isBefore(w3)), isFalse);
      expect(container.read(hasUnsavedAvailabilityChangesProvider), isFalse);

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'autoFillAvailabilityFromTemplate skips week with existing data and respects leave statuses',
    (tester) async {
      final w1 = DateTime(2027, 1, 4);
      final w2 = DateTime(2027, 1, 11);
      final fakeApi = _FakeApiService(
        prefs: const UserPreferencesModel(autoFillAvailabilityFromTemplate: true),
        template: const [
          RecurringAvailabilityItemModel(
            dayOfWeek: 0,
            shiftDefId: 1,
            status: AvailabilityStatus.available,
          ),
          RecurringAvailabilityItemModel(
            dayOfWeek: 2,
            shiftDefId: 1,
            status: AvailabilityStatus.available,
          ),
        ],
        availByWeek: {
          '2027-01-04': [
            Availability(
              id: 'a1',
              userId: 'u1',
              date: w1,
              shiftDefId: 1,
              status: AvailabilityStatus.available,
            ),
          ],
        },
        leaves: [
          LeaveRequest(
            id: 'l1',
            userId: 'u1',
            userName: 'U',
            startDate: '2027-01-11',
            endDate: '2027-01-11',
            status: 'APPROVED',
            createdAt: '2027-01-01T00:00:00Z',
          ),
          LeaveRequest(
            id: 'l2',
            userId: 'u1',
            userName: 'U',
            startDate: '2027-01-12',
            endDate: '2027-01-12',
            status: 'PENDING',
            createdAt: '2027-01-01T00:00:00Z',
          ),
          LeaveRequest(
            id: 'l3',
            userId: 'u1',
            userName: 'U',
            startDate: '2027-01-13',
            endDate: '2027-01-13',
            status: 'REJECTED',
            createdAt: '2027-01-01T00:00:00Z',
          ),
        ],
      );
      final gridKey = GlobalKey<AvailabilityGridState>();
      final container = ProviderContainer(
        overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
      );
      addTearDown(container.dispose);

      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      // W1 already has saved server entry -> no auto-fill
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            home: Scaffold(
              body: AvailabilityGrid(key: gridKey, weekStart: w1, shifts: [makeShift()]),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(gridKey.currentState!.hasUnsavedChanges, isFalse);
      expect(gridKey.currentState!.dirtyWeeksCount, equals(0));

      // W2 empty with APPROVED Mon + PENDING Tue + REJECTED Wed -> auto-fills and skips Mon+Tue
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            home: Scaffold(
              body: AvailabilityGrid(key: gridKey, weekStart: w2, shifts: [makeShift()]),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Urlop'), findsNWidgets(2));
      expect(gridKey.currentState!.hasUnsavedChanges, isTrue);

      await tester.tap(find.text('Zapisz zmiany'));
      await tester.pumpAndSettle();

      // 7 days - 2 blocked leave days (APPROVED Mon + PENDING Tue) = 5 saved updates
      expect(fakeApi.lastSavedUpdates.length, equals(5));
      expect(
        fakeApi.lastSavedUpdates.any((u) => u.date.toIso8601String().startsWith('2027-01-11')),
        isFalse,
      );
      expect(
        fakeApi.lastSavedUpdates.any((u) => u.date.toIso8601String().startsWith('2027-01-12')),
        isFalse,
      );
      final wedUpdate = fakeApi.lastSavedUpdates.firstWhere(
        (u) => u.date.toIso8601String().startsWith('2027-01-13'),
      );
      expect(wedUpdate.status, equals(AvailabilityStatus.available));

      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'Odrzuć clears all multi-week drafts without calling updateAvailability',
    (tester) async {
      final fakeApi = _FakeApiService();
      final gridKey = GlobalKey<AvailabilityGridState>();
      final container = ProviderContainer(
        overrides: [apiServiceProvider.overrideWithValue(fakeApi)],
      );
      addTearDown(container.dispose);

      tester.view.physicalSize = const Size(1280, 900);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final w1 = DateTime(2027, 1, 4);
      final w2 = DateTime(2027, 1, 11);

      Future<void> pumpWeek(DateTime ws) async {
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: container,
            child: MaterialApp(
              home: Scaffold(
                body: AvailabilityGrid(key: gridKey, weekStart: ws, shifts: [makeShift()]),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      await pumpWeek(w1);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      await pumpWeek(w2);
      await tester.tap(find.text('Ustaw wszystkie na Chcę'));
      await tester.pumpAndSettle();

      expect(gridKey.currentState!.dirtyWeeksCount, equals(2));
      await tester.tap(find.text('Odrzuć'));
      await tester.pumpAndSettle();

      expect(gridKey.currentState!.hasUnsavedChanges, isFalse);
      expect(gridKey.currentState!.dirtyWeeksCount, equals(0));
      expect(container.read(hasUnsavedAvailabilityChangesProvider), isFalse);
      expect(fakeApi.updateCalls, equals(0));
    },
  );
}
