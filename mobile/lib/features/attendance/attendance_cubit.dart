import 'package:flutter_bloc/flutter_bloc.dart';

import 'attendance_repository.dart';

class AttendanceState {
  const AttendanceState({this.today, this.history = const [], this.busy = false, this.error});
  final AttendanceDay? today;
  final List<AttendanceDay> history;
  final bool busy;
  final String? error;
}

class AttendanceCubit extends Cubit<AttendanceState> {
  AttendanceCubit(this.repository) : super(const AttendanceState());

  final AttendanceRepository repository;

  Future<void> load() async {
    emit(const AttendanceState(busy: true));
    try {
      final today = await repository.today();
      final now = DateTime.now();
      final history = await repository.history(now.subtract(const Duration(days: 30)), now);
      emit(AttendanceState(today: today, history: history));
    } catch (e) {
      emit(AttendanceState(error: '$e'));
    }
  }

  Future<void> checkIn({double? latitude, double? longitude}) async {
    try {
      final day = await repository.checkIn(latitude: latitude, longitude: longitude);
      emit(AttendanceState(today: day, history: state.history));
    } catch (e) {
      emit(AttendanceState(today: state.today, history: state.history, error: '$e'));
    }
  }

  Future<void> checkOut({double? latitude, double? longitude}) async {
    try {
      final day = await repository.checkOut(latitude: latitude, longitude: longitude);
      emit(AttendanceState(today: day, history: state.history));
    } catch (e) {
      emit(AttendanceState(today: state.today, history: state.history, error: '$e'));
    }
  }
}
