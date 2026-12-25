import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:frontend/models/models.dart';
import 'package:frontend/providers/notification_provider.dart';
import 'package:frontend/services/api_service.dart';
import 'package:frontend/utils/api_error_handler.dart';

class _RecordingAdapter implements HttpClientAdapter {
  final Future<ResponseBody> Function(RequestOptions options) handler;
  final List<RequestOptions> requests = [];

  _RecordingAdapter(this.handler);

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    return handler(options);
  }

  @override
  void close({bool force = false}) {}
}

class _UnauthorizedApiService extends ApiService {
  int callCount = 0;

  _UnauthorizedApiService() : super('http://test.local');

  @override
  Future<List<AppNotification>> getNotifications() async {
    callCount++;
    final req = RequestOptions(path: '/api/notifications');
    final dioErr = DioException(
      requestOptions: req,
      response: Response(requestOptions: req, statusCode: 401),
      type: DioExceptionType.badResponse,
    );
    throw FriendlyDioException.fromDioException(dioErr);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('NotificationsNotifier 401 handling', () {
    test('stops polling and clears state on 401 response', () async {
      final api = _UnauthorizedApiService();
      final user = User(
        id: 'u-1',
        username: 'jan',
        fullName: 'Jan Test',
        email: 'jan@example.com',
        roleSystem: 'EMPLOYEE',
        createdAt: DateTime(2026, 1, 1),
        isActive: true,
      );

      final notifier = NotificationsNotifier(api, AsyncValue.data(user));
      await Future<void>.delayed(const Duration(milliseconds: 50));

      expect(api.callCount, 1);
      expect(notifier.state.value, isEmpty);

      notifier.dispose();
    });
  });

  group('ApiService.unregisterDeviceToken', () {
    test('skips network request when no access token is stored', () async {
      SharedPreferences.setMockInitialValues({});
      final api = ApiService('http://test.local');
      final adapter = _RecordingAdapter((_) async {
        return ResponseBody.fromString('{}', 200, headers: {
          Headers.contentTypeHeader: ['application/json'],
        });
      });
      api.client.httpClientAdapter = adapter;

      await api.unregisterDeviceToken('fcm-secret-token-1234567890');
      expect(adapter.requests, isEmpty);
    });

    test('uses POST body endpoint instead of DELETE URL path', () async {
      SharedPreferences.setMockInitialValues({'access_token': 'valid-token'});
      final api = ApiService('http://test.local');
      final adapter = _RecordingAdapter((_) async {
        return ResponseBody.fromString('{"status":"ok"}', 200, headers: {
          Headers.contentTypeHeader: ['application/json'],
        });
      });
      api.client.httpClientAdapter = adapter;

      const fcmToken = 'fcm-secret-token-1234567890';
      await api.unregisterDeviceToken(fcmToken);

      expect(adapter.requests.length, 1);
      final req = adapter.requests.first;
      expect(req.method, 'POST');
      expect(req.path, '/api/notifications/devices/unregister');
      expect(req.path.contains(fcmToken), isFalse);
      expect(req.data, {'token': fcmToken});
    });
  });

  group('ApiService 401 refresh failure notification', () {
    test('clears stored tokens and notifies onSessionExpired when refresh token is missing', () async {
      SharedPreferences.setMockInitialValues({
        'access_token': 'expired-access',
        'cached_user_json': jsonEncode({'id': 'u-1'}),
      });

      final api = ApiService('http://test.local');
      int expiredCalls = 0;
      api.onSessionExpired = () {
        expiredCalls++;
      };

      api.client.httpClientAdapter = _RecordingAdapter((options) async {
        return ResponseBody.fromString(
          '{"detail":"Not authenticated"}',
          401,
          headers: {
            Headers.contentTypeHeader: ['application/json'],
          },
        );
      });

      final results = await Future.wait([
        api.getNotifications().catchError((_) => <AppNotification>[]),
        api.getNotifications().catchError((_) => <AppNotification>[]),
      ]);

      expect(results.length, 2);
      expect(expiredCalls, greaterThanOrEqualTo(1));

      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('access_token'), isNull);
      expect(prefs.getString(ApiService.cachedUserKey), isNull);
    });
  });
}
