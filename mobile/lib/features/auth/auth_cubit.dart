import 'package:flutter_bloc/flutter_bloc.dart';

import 'auth_repository.dart';

class AuthState {
  const AuthState({this.session, this.busy = false, this.error});
  final Session? session;
  final bool busy;
  final String? error;
}

class AuthCubit extends Cubit<AuthState> {
  AuthCubit(this._repository) : super(const AuthState());

  final AuthRepository _repository;

  Future<void> login(String email, String password) async {
    emit(const AuthState(busy: true));
    try {
      final session = await _repository.login(email, password);
      emit(AuthState(session: session));
    } catch (e) {
      emit(AuthState(error: '$e'));
    }
  }
}
