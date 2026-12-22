import 'dart:async';
import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:frontend/models/models.dart';
import 'package:frontend/providers/config_provider.dart';
import 'package:frontend/providers/notification_provider.dart';
import 'package:frontend/providers/providers.dart';
import 'package:frontend/screens/login_screen.dart';
import 'package:frontend/services/api_service.dart';
import 'package:frontend/services/config_service.dart';
import 'package:frontend/services/push_service.dart';
import 'package:frontend/utils/router.dart';
import 'package:intl/date_symbol_data_local.dart';

class _StubConfigService implements ConfigService {
  String? _url;

  _StubConfigService(this._url);

  @override
  String? get baseUrl => _url;

  @override
  Future<void> clear() async {
    _url = null;
  }

  @override
  Future<void> init() async {}

  @override
  Future<void> setBaseUrl(String url) async {
    _url = url;
  }
}

class _StubPushService extends PushService {
  _StubPushService(super.api, super.ref);

  @override
  Future<void> initialize() async {}

  @override
  Future<void> unregisterOnLogout() async {}
}

class _DelayedApiService extends ApiService {
  final Completer<User> meCompleter = Completer<User>();
  final bool loggedIn;

  _DelayedApiService({this.loggedIn = true}) : super('http://test.local');

  @override
  Future<bool> isLoggedIn() async => loggedIn;

  @override
  Future<User> getCurrentUser() => meCompleter.future;

  @override
  Future<void> saveCachedUser(User user) async {}

  @override
  Future<void> clearCachedUser() async {}

  @override
  Future<void> logout() async {}

  @override
  Future<List<ShiftDefinition>> getShifts({bool allShifts = false}) async => [];

  @override
  Future<List<AppNotification>> getNotifications() async => [];

  @override
  Future<List<Map<String, dynamic>>> getEmployeeGiveaways() async => [];
}

class _StaticConfigNotifier extends ConfigNotifier {
  _StaticConfigNotifier(String? url) : super(_StubConfigService(url));
}

void main() {
  setUpAll(() async {
    await initializeDateFormatting('pl_PL', null);
  });

  testWidgets(
    'Router stays on /splash and never shows LoginScreen while auth is loading',
    (tester) async {
      final api = _DelayedApiService(loggedIn: true);

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            configProvider.overrideWith((ref) => _StaticConfigNotifier('http://test.local')),
            apiServiceProvider.overrideWithValue(api),
            pushServiceProvider.overrideWith((ref) => _StubPushService(api, ref)),
            initialAuthStateProvider.overrideWithValue(
              const InitialAuthState(hasToken: true, cachedUser: null),
            ),
          ],
          child: Consumer(
            builder: (context, ref, _) {
              final router = ref.watch(routerProvider);
              return MaterialApp.router(routerConfig: router);
            },
          ),
        ),
      );
      await tester.pump();

      expect(find.byType(SplashScreen), findsOneWidget);
      expect(find.byType(LoginScreen), findsNothing);
    },
  );

  testWidgets(
    'Router navigates directly to /employee or /manager when initialAuthState has cachedUser',
    (tester) async {
      final api = _DelayedApiService(loggedIn: true);
      final cachedEmployee = User(
        id: 'emp-1',
        username: 'anna',
        fullName: 'Anna Test',
        roleSystem: 'EMPLOYEE',
        createdAt: DateTime(2026, 1, 1),
      );

      final container = ProviderContainer(
        overrides: [
          configProvider.overrideWith((ref) => _StaticConfigNotifier('http://test.local')),
          apiServiceProvider.overrideWithValue(api),
          pushServiceProvider.overrideWith((ref) => _StubPushService(api, ref)),
          notificationsProvider.overrideWith(
            (ref) => NotificationsNotifier(api, const AsyncValue.data(null)),
          ),
          initialAuthStateProvider.overrideWithValue(
            InitialAuthState(hasToken: true, cachedUser: cachedEmployee),
          ),
        ],
      );

      expect(container.read(authProvider).isLoading, isFalse);
      expect(container.read(authProvider).value?.id, equals('emp-1'));

      final router = container.read(routerProvider);
      expect(router.routeInformationProvider.value.uri.path, equals('/splash'));

      // Trigger redirect evaluation with MaterialApp.router
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp.router(routerConfig: router),
        ),
      );
      await tester.pump();
      expect(router.routeInformationProvider.value.uri.path, equals('/employee'));
      expect(find.byType(LoginScreen), findsNothing);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 50));
      container.dispose();
    },
  );

  testWidgets(
    'Router navigates directly to /manager when cachedUser is MANAGER',
    (tester) async {
      final api = _DelayedApiService(loggedIn: true);
      final cachedManager = User(
        id: 'mgr-1',
        username: 'manager',
        fullName: 'Manager Test',
        roleSystem: 'MANAGER',
        createdAt: DateTime(2026, 1, 1),
      );

      final container = ProviderContainer(
        overrides: [
          configProvider.overrideWith((ref) => _StaticConfigNotifier('http://test.local')),
          apiServiceProvider.overrideWithValue(api),
          pushServiceProvider.overrideWith((ref) => _StubPushService(api, ref)),
          notificationsProvider.overrideWith(
            (ref) => NotificationsNotifier(api, const AsyncValue.data(null)),
          ),
          initialAuthStateProvider.overrideWithValue(
            InitialAuthState(hasToken: true, cachedUser: cachedManager),
          ),
        ],
      );

      final router = container.read(routerProvider);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp.router(routerConfig: router),
        ),
      );
      await tester.pump();
      expect(router.routeInformationProvider.value.uri.path, equals('/manager'));
      expect(find.byType(LoginScreen), findsNothing);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 50));
      container.dispose();
    },
  );

  testWidgets(
    'Unauthenticated initialAuthState redirects immediately to /login',
    (tester) async {
      final api = _DelayedApiService(loggedIn: false);

      final container = ProviderContainer(
        overrides: [
          configProvider.overrideWith((ref) => _StaticConfigNotifier('http://test.local')),
          apiServiceProvider.overrideWithValue(api),
          pushServiceProvider.overrideWith((ref) => _StubPushService(api, ref)),
          initialAuthStateProvider.overrideWithValue(
            const InitialAuthState(hasToken: false, cachedUser: null),
          ),
        ],
      );

      final router = container.read(routerProvider);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp.router(routerConfig: router),
        ),
      );
      await tester.pump();
      expect(router.routeInformationProvider.value.uri.path, equals('/login'));
      expect(find.byType(LoginScreen), findsOneWidget);
      expect(find.byType(SplashScreen), findsNothing);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 50));
      container.dispose();
    },
  );

  testWidgets(
    'Stale token with 401 transitions to /login even if unregisterOnLogout hangs',
    (tester) async {
      final api = _DelayedApiService(loggedIn: true);

      final container = ProviderContainer(
        overrides: [
          configProvider.overrideWith((ref) => _StaticConfigNotifier('http://test.local')),
          apiServiceProvider.overrideWithValue(api),
          pushServiceProvider.overrideWith(
            (ref) => _HangingUnregisterPushService(api, ref),
          ),
          initialAuthStateProvider.overrideWithValue(
            const InitialAuthState(hasToken: true, cachedUser: null),
          ),
        ],
      );

      final router = container.read(routerProvider);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp.router(routerConfig: router),
        ),
      );
      await tester.pump();
      expect(find.byType(SplashScreen), findsOneWidget);

      final requestOptions = RequestOptions(path: '/auth/me');
      api.meCompleter.completeError(
        DioException(
          requestOptions: requestOptions,
          response: Response(requestOptions: requestOptions, statusCode: 401),
          type: DioExceptionType.badResponse,
        ),
      );

      await tester.pumpAndSettle();
      expect(router.routeInformationProvider.value.uri.path, equals('/login'));
      expect(find.byType(LoginScreen), findsOneWidget);
      expect(find.byType(SplashScreen), findsNothing);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 50));
      container.dispose();
    },
  );
}

class _HangingUnregisterPushService extends PushService {
  _HangingUnregisterPushService(super.api, super.ref);

  @override
  Future<void> initialize() async {}

  @override
  Future<void> unregisterOnLogout() => Completer<void>().future;
}
