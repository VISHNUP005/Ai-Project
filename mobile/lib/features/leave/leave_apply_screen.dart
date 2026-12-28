import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import 'leave_cubit.dart';
import 'leave_models.dart';

class LeaveApplyScreen extends StatelessWidget {
  const LeaveApplyScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Apply for leave')),
      body: BlocConsumer<LeaveCubit, LeaveState>(
        listener: (context, state) {
          if (state.error != null) {
            ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(state.error!)));
          }
        },
        builder: (context, state) => Column(children: [
          for (final b in state.balances) ListTile(title: Text(b.leaveType), trailing: Text('${b.available}')),
          ElevatedButton(
            onPressed: () => context.read<LeaveCubit>().apply(const LeaveRequestCreate(
                leaveType: 'CASUAL', startDate: '2026-01-05', endDate: '2026-01-05', reason: 'Personal work')),
            child: const Text('Apply'),
          ),
        ]),
      ),
    );
  }
}
