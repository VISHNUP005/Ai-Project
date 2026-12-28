import 'package:flutter/material.dart';
import 'package:flutter_bloc/flutter_bloc.dart';

import 'auth_cubit.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _email = TextEditingController();
  final _password = TextEditingController();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Sign in')),
      body: BlocBuilder<AuthCubit, AuthState>(
        builder: (context, state) => Padding(
          padding: const EdgeInsets.all(16),
          child: Column(children: [
            TextField(controller: _email, decoration: const InputDecoration(labelText: 'Email')),
            TextField(controller: _password, obscureText: true, decoration: const InputDecoration(labelText: 'Password')),
            if (state.error != null) Text(state.error!),
            ElevatedButton(
              onPressed: state.busy ? null : () => context.read<AuthCubit>().login(_email.text, _password.text),
              child: const Text('Sign in'),
            ),
          ]),
        ),
      ),
    );
  }
}
