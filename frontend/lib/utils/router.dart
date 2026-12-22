import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:firebase_analytics/firebase_analytics.dart';
import 'package:firebase_core/firebase_core.dart';
import '../providers/providers.dart';
import '../screens/login_screen.dart';
import '../screens/employee/employee_dashboard.dart';
import '../screens/manager/manager_dashboard.dart';
import '../screens/server_setup_screen.dart';
import '../screens/sysadmin/sysadmin_dashboard.dart';
import '../providers/config_provider.dart';
import '../widgets/app_logo.dart';

import '../providers/module_provider.dart';
import '../screens/pos/manager_setup_screen.dart';
import '../screens/pos/waiter_tables_screen.dart';
import '../screens/pos/kds_screen.dart';

/// Lightweight startup splash screen displayed while auth state is loading,
/// preventing the Login screen from flashing in PWA launches.
class SplashScreen extends StatelessWidget {
  const SplashScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFFAFDFC),
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const AppLogo(size: 72),
            const SizedBox(height: 24),
            SizedBox(
              width: 28,
              height: 28,
              child: CircularProgressIndicator(
                strokeWidth: 2.8,
                color: Theme.of(context).colorScheme.primary,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Listenable that notifies when auth state or module state changes
class RouterNotifierListenable extends ChangeNotifier {
  RouterNotifierListenable(this._ref) {
    _ref.listen(authProvider, (_, __) {
      notifyListeners();
    });
    _ref.listen(moduleProvider, (_, __) {
      notifyListeners();
    });
  }

  final Ref _ref;
}

final routerListenableProvider = Provider<RouterNotifierListenable>((ref) {
  return RouterNotifierListenable(ref);
});

List<NavigatorObserver> _buildRouterObservers() {
  try {
    if (Firebase.apps.isNotEmpty) {
      return [FirebaseAnalyticsObserver(analytics: FirebaseAnalytics.instance)];
    }
  } catch (e) {
    debugPrint('FirebaseAnalyticsObserver disabled: $e');
  }
  return const [];
}

final routerProvider = Provider<GoRouter>((ref) {
  final routerListenable = ref.watch(routerListenableProvider);
  const bool posEnabled = kPosModuleDefaultEnabled;

  return GoRouter(
    initialLocation: '/splash',
    refreshListenable: routerListenable,
    observers: _buildRouterObservers(),
    redirect: (context, state) {
      final configUrl = ref.read(configProvider);
      final isSetupRoute = state.matchedLocation == '/setup';
      final isSplashRoute = state.matchedLocation == '/splash';
      final isLoginRoute = state.matchedLocation == '/login';

      if (configUrl == null) {
        return isSetupRoute ? null : '/setup';
      }

      if (isSetupRoute) {
        return '/splash';
      }

      final authState = ref.read(authProvider);
      final isLoading = authState.isLoading;
      final user = authState.value;
      final isLoggedIn = user != null;

      if (isLoading) {
        // Never show /login while auth check is pending
        return isSplashRoute ? null : '/splash';
      }

      if (!isLoggedIn) {
        return isLoginRoute ? null : '/login';
      }

      if (isLoggedIn) {
        final activeModule = ref.read(moduleProvider);

        final isSysAdminRoute = state.matchedLocation == '/superadmin';

        if (user.isSuperadmin) {
          // SuperAdmin is locked to their panel (no normal POS/Planning dashboard)
          if (!isSysAdminRoute) {
            return '/superadmin';
          }
          return null; // allow access to /superadmin
        } else if (isSysAdminRoute) {
          // Regular user trying to access sysadmin panel -> redirect to normal dash
          return user.isManager ? '/manager' : '/employee';
        }

        if (isLoginRoute || isSplashRoute) {
          if (!posEnabled || activeModule == AppModule.planning) {
            return user.isManager ? '/manager' : '/employee';
          } else {
            return user.isManager ? '/pos/manager' : '/pos/waiter';
          }
        }

        // Module isolation redirects (POS routes are blocked when posEnabled == false)
        final isPosRoute = state.matchedLocation.startsWith('/pos');

        if ((!posEnabled || activeModule == AppModule.planning) && isPosRoute) {
          return user.isManager ? '/manager' : '/employee';
        }

        if (posEnabled && activeModule == AppModule.posKds && !isPosRoute) {
          return user.isManager ? '/pos/manager' : '/pos/waiter';
        }

        // Role isolation redirects within modules
        if (!posEnabled || activeModule == AppModule.planning) {
          if (!user.isManager && state.matchedLocation.startsWith('/manager')) {
            return '/employee';
          }
        } else {
          if (!user.isManager &&
              state.matchedLocation.startsWith('/pos/manager')) {
            return '/pos/waiter';
          }
        }
      }

      return null;
    },
    routes: [
      // Common Auth/Setup
      GoRoute(
        path: '/splash',
        builder: (context, state) => const SplashScreen(),
      ),
      GoRoute(
        path: '/setup',
        builder: (context, state) => const ServerSetupScreen(),
      ),
      GoRoute(path: '/login', builder: (context, state) => const LoginScreen()),
      GoRoute(
        path: '/superadmin',
        builder: (context, state) => const SysAdminDashboardScreen(),
      ),

      // Module: Planning
      GoRoute(
        path: '/employee',
        builder: (context, state) => const EmployeeDashboard(),
      ),
      GoRoute(
        path: '/manager',
        builder: (context, state) => const ManagerDashboard(),
      ),

      // Module: POS & KDS (hidden by default when posEnabled = false)
      if (posEnabled) ...[
        GoRoute(
          path: '/pos/manager',
          builder: (context, state) => const ManagerSetupScreen(),
        ),
        GoRoute(
          path: '/pos/waiter',
          builder: (context, state) => const WaiterTablesScreen(),
        ),
        GoRoute(
          path: '/pos/kds',
          builder: (context, state) => const KdsScreen(),
        ),
      ],
    ],
  );
});
