import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import 'attendance_cubit.dart';

class AttendanceScreen extends StatelessWidget {
  const AttendanceScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Attendance')),
      body: BlocBuilder<AttendanceCubit, AttendanceState>(
        builder: (context, state) {
          final today = state.today;
          return ListView(children: [
            ListTile(title: Text(today?.checkInAt == null ? 'Not checked in' : 'In: ${today!.checkInAt}')),
            Row(children: [
              ElevatedButton(onPressed: () => context.read<AttendanceCubit>().checkIn(), child: const Text('Check in')),
              ElevatedButton(onPressed: () => context.read<AttendanceCubit>().checkOut(), child: const Text('Check out')),
            ]),
            for (final day in state.history) ListTile(title: Text(day.workDate), subtitle: Text(day.status ?? 'open')),
          ]);
        },
      ),
    );
  }
}
