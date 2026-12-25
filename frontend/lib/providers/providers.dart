import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../services/api_service.dart';
import '../models/models.dart';
import '../services/push_service.dart';
import '../utils/api_error_handler.dart';

import 'config_provider.dart';
import '../services/sysadmin_service.dart';

// API Service Provider
final apiServiceProvider = Provider<ApiService>((ref) {
  final baseUrl = ref.watch(configProvider);
  if (baseUrl == null) {
    return ApiService('http://unconfigured-server');
  }
  return ApiService(baseUrl);
});

// SysAdmin Service Provider
final sysAdminServiceProvider = Provider<SysAdminService>((ref) {
  final api = ref.watch(apiServiceProvider);
  return SysAdminService(api.client);
});

// Push Service Provider
final pushServiceProvider = Provider<PushService>((ref) {
  final api = ref.watch(apiServiceProvider);
  return PushService(api, ref);
});

// Current User Provider
final currentUserProvider = FutureProvider<User?>((ref) async {
  final api = ref.watch(apiServiceProvider);
  try {
    final isLoggedIn = await api.isLoggedIn();
    if (!isLoggedIn) return null;
    return await api.getCurrentUser();
  } catch (e) {
    return null;
  }
});

// Roles Provider
final rolesProvider = FutureProvider<List<JobRole>>((ref) async {
  final api = ref.watch(apiServiceProvider);
  return await api.getRoles();
});

// Shifts Provider
final shiftsProvider = FutureProvider.autoDispose<List<ShiftDefinition>>((
  ref,
) async {
  final api = ref.watch(apiServiceProvider);
  return await api.getShifts();
});

// All Shifts Provider (unfiltered by role, for full restaurant schedule view)
final allShiftsProvider = FutureProvider.autoDispose<List<ShiftDefinition>>((
  ref,
) async {
  final api = ref.watch(apiServiceProvider);
  return await api.getShifts(allShifts: true);
});

// Availability Provider (for a specific week)
final availabilityProvider = FutureProvider.autoDispose
    .family<List<Availability>, DateRange>((ref, dateRange) async {
      final api = ref.watch(apiServiceProvider);
      return await api.getAvailability(dateRange.start, dateRange.end);
    });

// Leave Requests Provider
final myLeaveRequestsProvider = FutureProvider.autoDispose<List<LeaveRequest>>((
  ref,
) async {
  final api = ref.watch(apiServiceProvider);
  return await api.getMyLeaveRequests();
});

// Giveaway Provider for Dashboard Badge
final openGiveawaysCountProvider = FutureProvider.autoDispose<int>((ref) async {
  final api = ref.watch(apiServiceProvider);
  try {
    final giveaways = await api.getEmployeeGiveaways();
    return giveaways.where((g) => g['status'] == 'OPEN').length;
  } catch (e) {
    return 0;
  }
});

class DateRange {
  final DateTime start;
  final DateTime end;

  DateRange(this.start, this.end);

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is DateRange &&
          runtimeType == other.runtimeType &&
          start == other.start &&
          end == other.end;

  @override
  int get hashCode => start.hashCode ^ end.hashCode;
}

class InitialAuthState {
  final bool hasToken;
  final User? cachedUser;

  const InitialAuthState({required this.hasToken, this.cachedUser});
}

/// Optional synchronous initial auth snapshot loaded in `main()` before `runApp`.
final initialAuthStateProvider = Provider<InitialAuthState?>((ref) => null);

// Auth State Notifier
class AuthNotifier extends StateNotifier<AsyncValue<User?>> {
  final ApiService _api;
  final PushService _pushService;

  AuthNotifier(
    this._api,
    this._pushService, {
    InitialAuthState? initialAuth,
  }) : super(_computeInitialState(initialAuth)) {
    _api.onSessionExpired = _handleSessionExpired;
    if (initialAuth == null) {
      _checkAuth();
    } else if (initialAuth.hasToken && initialAuth.cachedUser != null) {
      _verifySessionInBackground();
    } else if (initialAuth.hasToken && initialAuth.cachedUser == null) {
      _checkAuth();
    }
  }

  void _handleSessionExpired() {
    if (mounted && state.valueOrNull != null) {
      state = const AsyncValue.data(null);
    }
  }

  @override
  void dispose() {
    if (_api.onSessionExpired == _handleSessionExpired) {
      _api.onSessionExpired = null;
    }
    super.dispose();
  }

  static AsyncValue<User?> _computeInitialState(InitialAuthState? initialAuth) {
    if (initialAuth == null) return const AsyncValue.loading();
    if (!initialAuth.hasToken) return const AsyncValue.data(null);
    if (initialAuth.cachedUser != null) {
      return AsyncValue.data(initialAuth.cachedUser);
    }
    return const AsyncValue.loading();
  }

  bool _isAuthFailure(Object error) {
    if (error is DioException) {
      final code = error.response?.statusCode;
      return code == 401 || code == 403;
    }
    if (error is FriendlyDioException) {
      final code = error.response?.statusCode;
      return code == 401 || code == 403;
    }
    return false;
  }

  Future<void> _verifySessionInBackground() async {
    try {
      final freshUser = await _api.getCurrentUser();
      await _api.saveCachedUser(freshUser);
      if (mounted) {
        state = AsyncValue.data(freshUser);
      }
      _pushService.initialize();
    } catch (e) {
      if (_isAuthFailure(e)) {
        await _api.logout();
        if (mounted) {
          state = const AsyncValue.data(null);
        }
      }
      // On transient network error / offline wake-up in PWA, keep cached session active.
    }
  }

  Future<void> _checkAuth() async {
    if (mounted) {
      state = const AsyncValue.loading();
    }
    try {
      final isLoggedIn = await _api.isLoggedIn();
      if (isLoggedIn) {
        try {
          final user = await _api.getCurrentUser();
          await _api.saveCachedUser(user);
          if (mounted) {
            state = AsyncValue.data(user);
          }
          _pushService.initialize();
        } catch (e) {
          if (_isAuthFailure(e)) {
            await _api.logout();
            if (mounted) {
              state = const AsyncValue.data(null);
            }
          } else {
            final cached = await _api.getCachedUser();
            if (cached != null) {
              if (mounted) {
                state = AsyncValue.data(cached);
              }
            } else {
              await _api.logout();
              if (mounted) {
                state = const AsyncValue.data(null);
              }
            }
          }
        }
      } else {
        await _api.clearCachedUser();
        if (mounted) {
          state = const AsyncValue.data(null);
        }
      }
    } catch (e) {
      if (mounted) {
        state = const AsyncValue.data(null);
      }
    }
  }

  Future<void> login(
    String email,
    String password, {
    bool rememberMe = true,
  }) async {
    state = const AsyncValue.loading();
    try {
      await _api.login(
        email,
        password,
        rememberMe: rememberMe,
      );
      final user = await _api.getCurrentUser();
      await _api.saveCachedUser(user);
      state = AsyncValue.data(user);
      _pushService.initialize();
    } catch (e) {
      state = const AsyncValue.data(null);
      rethrow; // Rethrow so UI can show SnackBar
    }
  }

  Future<User?> refreshUser() async {
    try {
      final user = await _api.getCurrentUser();
      await _api.saveCachedUser(user);
      state = AsyncValue.data(user);
      return user;
    } catch (e) {
      return state.valueOrNull;
    }
  }

  Future<void> register(
    String username,
    String password,
    String fullName,
    String roleSystem, {
    String? managerPin,
  }) async {
    state = const AsyncValue.loading();
    try {
      await _api.register(
        username,
        password,
        fullName,
        roleSystem,
        managerPin: managerPin,
      );
      final user = await _api.getCurrentUser();
      await _api.saveCachedUser(user);
      state = AsyncValue.data(user);
      _pushService.initialize();
    } catch (e) {
      state = const AsyncValue.data(null);
      rethrow; // Rethrow so UI can show SnackBar
    }
  }

  Future<void> logout() async {
    await _pushService.unregisterOnLogout();
    await _api.logout();
    if (mounted) {
      state = const AsyncValue.data(null);
    }
  }
}

final authProvider = StateNotifierProvider<AuthNotifier, AsyncValue<User?>>((
  ref,
) {
  final api = ref.watch(apiServiceProvider);
  final push = ref.watch(pushServiceProvider);
  final initialAuth = ref.watch(initialAuthStateProvider);
  return AuthNotifier(api, push, initialAuth: initialAuth);
});

// Track unsaved changes in scheduler (for warning on tab switch/exit)
final hasUnsavedScheduleChangesProvider = StateProvider<bool>((ref) => false);

// Track unsaved changes in employee availability grid (for warning on tab switch)
final hasUnsavedAvailabilityChangesProvider = StateProvider<bool>((ref) => false);

// POS Module enabled flag (from backend config)
final posEnabledProvider = FutureProvider<bool>((ref) async {
  final api = ref.watch(apiServiceProvider);
  try {
    final config = await api.getConfig();
    return config['pos_enabled'] == true;
  } catch (e) {
    return false;
  }
});

// Employee restaurant configuration (deadline, feature flags, etc.)
final employeeRestaurantConfigProvider =
    FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
      final api = ref.watch(apiServiceProvider);
      return api.getEmployeeRestaurantConfig();
    });

// Tip Pool enabled flag (works for both Manager and Employee)
final tipPoolEnabledProvider = FutureProvider.autoDispose<bool>((ref) async {
  final api = ref.watch(apiServiceProvider);
  try {
    final cfg = await api.getEmployeeRestaurantConfig();
    return cfg['enable_tip_pool'] != false;
  } catch (_) {
    try {
      final cfg = await api.getConfig();
      return cfg['enable_tip_pool'] != false;
    } catch (_) {
      return true;
    }
  }
});

// Daily Closeout Module enabled flag (from backend config)
final dailyCloseoutEnabledProvider = FutureProvider.autoDispose<bool>((ref) async {
  final api = ref.watch(apiServiceProvider);
  try {
    final cfg = await api.getConfig();
    return cfg['enable_daily_closeout'] != false;
  } catch (_) {
    return true;
  }
});

// Employee personalization & preferences
final employeePreferencesProvider =
    FutureProvider.autoDispose<UserPreferencesModel>((ref) async {
      final api = ref.watch(apiServiceProvider);
      return api.getEmployeePreferences();
    });

// Recurring weekly availability template (Mon–Sun)
final availabilityTemplateProvider =
    FutureProvider.autoDispose<List<RecurringAvailabilityItemModel>>((ref) async {
      final api = ref.watch(apiServiceProvider);
      return api.getAvailabilityTemplate();
    });
