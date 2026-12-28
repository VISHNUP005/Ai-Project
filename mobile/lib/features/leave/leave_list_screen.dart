import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import 'approvals_cubit.dart';
import 'leave_cubit.dart';

class LeaveListScreen extends StatelessWidget {
  const LeaveListScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final leave = context.watch<LeaveCubit>();
    return Scaffold(
      appBar: AppBar(title: const Text('My leave')),
      body: ListView(children: [
        for (final r in leave.state.requests)
          ListTile(
            title: Text('${r.leaveType} ${r.startDate} - ${r.endDate}'),
            subtitle: Text(r.status),
            trailing: IconButton(icon: const Icon(Icons.cancel), onPressed: () => leave.cancel(r.id)),
          ),
        const Divider(),
        BlocBuilder<ApprovalsCubit, List<dynamic>>(
          builder: (context, pending) => Column(children: [
            for (final r in pending) ListTile(title: Text('${r.leaveType}'), trailing: TextButton(onPressed: () => context.read<ApprovalsCubit>().approve(r.id as int), child: const Text('Approve'))),
          ]),
        ),
      ]),
    );
  }
}
