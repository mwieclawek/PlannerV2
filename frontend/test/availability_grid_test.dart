import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/models/models.dart';
import 'package:frontend/providers/providers.dart';
import 'package:frontend/services/api_service.dart';
import 'package:frontend/widgets/availability_grid.dart';
import 'package:intl/date_symbol_data_local.dart';

class _FakeApiService extends ApiService {
  _FakeApiService() : super('http://test.local');

  List<AvailabilityUpdate> lastSavedUpdates = [];
  int updateCalls = 0;

  @override
  Future<void> updateAvailability(List<AvailabilityUpdate> updates) async {
    updateCalls++;
    lastSavedUpdates = List<AvailabilityUpdate>.from(updates);
  }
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

      // Navigate to Week 2 — Week 1 draft must remain kept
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

      // Navigate back to Week 1 — unsaved drafts still present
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
}
