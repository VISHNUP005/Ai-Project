# HRMS mobile client (sample)

Small Flutter client for the HRMS backend, used to test the context platform's Dart analyzer.
Structure: screen -> Cubit -> repository -> `ApiClient` -> backend route.
It deliberately contains two awkward cases: a request path built at runtime (`LeaveRepository.history`)
and a call to an endpoint the backend does not have (`LeaveRepository.withdraw`).
Platform folders (android/ios) are not included; run `flutter create .` here to add them.
