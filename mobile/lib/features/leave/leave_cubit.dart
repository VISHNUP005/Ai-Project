import 'package:flutter_bloc/flutter_bloc.dart';

import 'leave_models.dart';
import 'leave_repository.dart';

class LeaveState {
  const LeaveState({this.balances = const [], this.requests = const [], this.busy = false, this.error});
  final List<LeaveBalance> balances;
  final List<LeaveRequest> requests;
  final bool busy;
  final String? error;
}

class LeaveCubit extends Cubit<LeaveState> {
  LeaveCubit({required LeaveRepository repository})
      : _repository = repository,
        super(const LeaveState());

  final LeaveRepository _repository;

  Future<void> load() async {
    emit(const LeaveState(busy: true));
    try {
      final balances = await _repository.balances();
      final requests = await _repository.history();
      emit(LeaveState(balances: balances, requests: requests));
    } catch (e) {
      emit(LeaveState(error: '$e'));
    }
  }

  Future<bool> apply(LeaveRequestCreate data) async {
    try {
      await _repository.apply(data);
      await load();
      return true;
    } catch (e) {
      emit(LeaveState(balances: state.balances, requests: state.requests, error: '$e'));
      return false;
    }
  }

  Future<void> cancel(int id) async {
    await _repository.cancel(id);
    await load();
  }

  Future<void> withdraw(int id) async {
    await _repository.withdraw(id);
    await load();
  }
}
