import 'dart:convert';

import 'package:http/http.dart' as http;

class ApiException implements Exception {
  ApiException(this.status, this.code, this.message);
  final int status;
  final String code;
  final String message;

  @override
  String toString() => '$code ($status): $message';
}

/// The only place that talks HTTP. Repositories call get/post with a path relative to [baseUrl].
class ApiClient {
  ApiClient({http.Client? client, this.token}) : _client = client ?? http.Client();

  static const String baseUrl = 'http://localhost:8000/api/v1';

  final http.Client _client;
  String? token;

  Map<String, String> get _headers => {
        'Content-Type': 'application/json',
        if (token != null) 'Authorization': 'Bearer $token',
      };

  Future<dynamic> get(String path, {Map<String, String>? query}) => _send('GET', path, query: query);

  Future<dynamic> post(String path, {Object? body}) => _send('POST', path, body: body);

  Future<dynamic> _send(String method, String path, {Map<String, String>? query, Object? body}) async {
    final uri = Uri.parse('$baseUrl$path').replace(queryParameters: query);
    final request = http.Request(method, uri)..headers.addAll(_headers);
    if (body != null) request.body = jsonEncode(body);
    final response = await http.Response.fromStream(await _client.send(request));
    final decoded = response.body.isEmpty ? null : jsonDecode(response.body);
    if (response.statusCode >= 400) {
      final error = (decoded is Map ? decoded['error'] : null) as Map?;
      throw ApiException(response.statusCode, '${error?['code'] ?? 'ERROR'}', '${error?['message'] ?? response.body}');
    }
    return decoded;
  }
}
