import '../../core/api_client.dart';
import 'leave_models.dart';

class LeaveRepository {
  LeaveRepository(this._api);

  final ApiClient _api;

  Future<List<LeaveBalance>> balances() async {
    final json = await _api.get('/leave/balances/me');
    return (json as List).map((e) => LeaveBalance.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<LeaveRequest> apply(LeaveRequestCreate data) async {
    final json = await _api.post('/leave/requests', body: data.toJson());
    return LeaveRequest.fromJson(json as Map<String, dynamic>);
  }

  Future<List<LeaveRequest>> history({String? status}) async {
    // the path depends on a runtime value, so it cannot be matched to a route with certainty
    final path = status == null ? '/leave/requests/me' : '/leave/requests/me?status=$status';
    final json = await _api.get(path);
    return (json as List).map((e) => LeaveRequest.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<void> cancel(int id) async {
    await _api.post('/leave/requests/$id/cancel');
  }

  /// The backend has no withdraw endpoint: the client calls something that does not exist.
  Future<void> withdraw(int id) async {
    await _api.post('/leave/requests/$id/withdraw');
  }

  Future<List<LeaveRequest>> teamRequests() async {
    final json = await _api.get('/leave/requests/team');
    return (json as List).map((e) => LeaveRequest.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<void> approve(int id, {String? remark}) async {
    await _api.post('/leave/requests/$id/approve', body: {'remark': remark});
  }
}
