import 'package:flutter_test/flutter_test.dart';
import 'package:hrms_mobile/core/api_client.dart';
import 'package:hrms_mobile/features/leave/leave_cubit.dart';
import 'package:hrms_mobile/features/leave/leave_models.dart';
import 'package:hrms_mobile/features/leave/leave_repository.dart';

class FakeLeaveRepository extends LeaveRepository {
  FakeLeaveRepository() : super(ApiClient());
  final applied = <LeaveRequestCreate>[];

  @override
  Future<List<LeaveBalance>> balances() async => const [LeaveBalance(leaveType: 'CASUAL', entitled: 12, used: 1, pending: 0)];

  @override
  Future<List<LeaveRequest>> history({String? status}) async => const [];

  @override
  Future<LeaveRequest> apply(LeaveRequestCreate data) async {
    applied.add(data);
    return const LeaveRequest(id: 1, leaveType: 'CASUAL', startDate: '2026-01-05', endDate: '2026-01-05', totalDays: 1, status: 'PENDING');
  }
}

void main() {
  test('applying for leave sends the request and reloads balances', () async {
    final repo = FakeLeaveRepository();
    final cubit = LeaveCubit(repository: repo);
    final ok = await cubit.apply(const LeaveRequestCreate(leaveType: 'CASUAL', startDate: '2026-01-05', endDate: '2026-01-05', reason: 'x'));
    expect(ok, isTrue);
    expect(repo.applied.single.toJson()['leave_type'], 'CASUAL');
    expect(cubit.state.balances.single.available, 11);
  });

  test('request body uses the backend field names', () {
    final keys = const LeaveRequestCreate(leaveType: 'A', startDate: 'b', endDate: 'c', reason: 'd').toJson().keys.toSet();
    expect(keys, {'leave_type', 'start_date', 'end_date', 'reason', 'has_medical_certificate'});
  });
}
