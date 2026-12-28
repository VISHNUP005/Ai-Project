import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import 'core/api_client.dart';
import 'features/attendance/attendance_cubit.dart';
import 'features/attendance/attendance_repository.dart';
import 'features/attendance/attendance_screen.dart';
import 'features/auth/auth_cubit.dart';
import 'features/auth/auth_repository.dart';
import 'features/auth/login_screen.dart';
import 'features/leave/approvals_cubit.dart';
import 'features/leave/leave_apply_screen.dart';
import 'features/leave/leave_cubit.dart';
import 'features/leave/leave_list_screen.dart';
import 'features/leave/leave_repository.dart';

void main() => runApp(const HrmsApp());

class HrmsApp extends StatelessWidget {
  const HrmsApp({super.key});

  @override
  Widget build(BuildContext context) {
    final api = ApiClient();
    final leaveRepository = LeaveRepository(api);
    return MultiBlocProvider(
      providers: [
        BlocProvider(create: (_) => AuthCubit(AuthRepository(api))),
        BlocProvider(create: (_) => AttendanceCubit(AttendanceRepository(api))..load()),
        BlocProvider(create: (_) => LeaveCubit(repository: leaveRepository)..load()),
        BlocProvider(create: (_) => ApprovalsCubit(leaveRepository)),
      ],
      child: MaterialApp(
        title: 'HRMS',
        routes: {
          '/': (_) => const LoginScreen(),
          '/attendance': (_) => const AttendanceScreen(),
          '/leave/apply': (_) => const LeaveApplyScreen(),
          '/leave': (_) => const LeaveListScreen(),
        },
      ),
    );
  }
}
