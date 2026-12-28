class LeaveRequestCreate {
  const LeaveRequestCreate({
    required this.leaveType,
    required this.startDate,
    required this.endDate,
    required this.reason,
    this.hasMedicalCertificate = false,
  });

  final String leaveType;
  final String startDate;
  final String endDate;
  final String reason;
  final bool hasMedicalCertificate;

  Map<String, dynamic> toJson() => {
        'leave_type': leaveType,
        'start_date': startDate,
        'end_date': endDate,
        'reason': reason,
        'has_medical_certificate': hasMedicalCertificate,
      };
}

class LeaveRequest {
  const LeaveRequest({required this.id, required this.leaveType, required this.startDate, required this.endDate, required this.totalDays, required this.status});
  final int id;
  final String leaveType;
  final String startDate;
  final String endDate;
  final double totalDays;
  final String status;

  factory LeaveRequest.fromJson(Map<String, dynamic> json) => LeaveRequest(
        id: json['id'] as int,
        leaveType: json['leave_type'] as String,
        startDate: json['start_date'] as String,
        endDate: json['end_date'] as String,
        totalDays: (json['total_days'] as num).toDouble(),
        status: json['status'] as String,
      );
}

class LeaveBalance {
  const LeaveBalance({required this.leaveType, required this.entitled, required this.used, required this.pending});
  final String leaveType;
  final double entitled;
  final double used;
  final double pending;

  double get available => entitled - used - pending;

  factory LeaveBalance.fromJson(Map<String, dynamic> json) => LeaveBalance(
        leaveType: json['leave_type'] as String,
        entitled: (json['entitled'] as num).toDouble(),
        used: (json['used'] as num).toDouble(),
        pending: (json['pending'] as num).toDouble(),
      );
}
