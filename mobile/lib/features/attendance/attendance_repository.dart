import '../../core/api_client.dart';

class AttendanceDay {
  const AttendanceDay({required this.workDate, this.checkInAt, this.checkOutAt, this.status});
  final String workDate;
  final String? checkInAt;
  final String? checkOutAt;
  final String? status;

  factory AttendanceDay.fromJson(Map<String, dynamic> json) => AttendanceDay(
        workDate: json['work_date'] as String,
        checkInAt: json['check_in_at'] as String?,
        checkOutAt: json['check_out_at'] as String?,
        status: json['status'] as String?,
      );
}

class AttendanceRepository {
  AttendanceRepository(this._api);

  final ApiClient _api;

  Future<AttendanceDay> checkIn({String workMode = 'OFFICE', double? latitude, double? longitude}) async {
    final json = await _api.post('/attendance/check-in',
        body: {'work_mode': workMode, 'latitude': latitude, 'longitude': longitude});
    return AttendanceDay.fromJson(json as Map<String, dynamic>);
  }

  Future<AttendanceDay> checkOut({double? latitude, double? longitude}) async {
    final json = await _api.post('/attendance/check-out', body: {'latitude': latitude, 'longitude': longitude});
    return AttendanceDay.fromJson(json as Map<String, dynamic>);
  }

  Future<AttendanceDay> today() async {
    final json = await _api.get('/attendance/today');
    return AttendanceDay.fromJson(json as Map<String, dynamic>);
  }

  Future<List<AttendanceDay>> history(DateTime from, DateTime to) async {
    final json = await _api.get('/attendance/me', query: {'from': _day(from), 'to': _day(to)});
    return (json as List).map((e) => AttendanceDay.fromJson(e as Map<String, dynamic>)).toList();
  }

  String _day(DateTime d) => d.toIso8601String().substring(0, 10);
}
