import '../../core/api_client.dart';

class Session {
  const Session({required this.token, required this.role, required this.employeeId});
  final String token;
  final String role;
  final int employeeId;
}

class AuthRepository {
  AuthRepository(this._api);

  final ApiClient _api;

  Future<Session> login(String email, String password) async {
    final json = await _api.post('/auth/login', body: {'email': email, 'password': password});
    _api.token = json['access_token'] as String;
    return Session(token: json['access_token'] as String, role: json['role'] as String, employeeId: json['employee_id'] as int);
  }

  Future<Map<String, dynamic>> me() async {
    final json = await _api.get('/auth/me');
    return json as Map<String, dynamic>;
  }

  Future<void> changePassword(String oldPassword, String newPassword) async {
    await _api.post('/auth/change-password', body: {'old_password': oldPassword, 'new_password': newPassword});
  }
}
