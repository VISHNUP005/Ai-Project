import 'package:flutter_bloc/flutter_bloc.dart';

import 'leave_models.dart';
import 'leave_repository.dart';

class ApprovalsCubit extends Cubit<List<LeaveRequest>> {
  ApprovalsCubit(this.repo) : super(const []);

  final LeaveRepository repo;

  Future<void> refresh() async => emit(await repo.teamRequests());

  Future<void> approve(int id) async {
    await repo.approve(id);
    await refresh();
  }
}
