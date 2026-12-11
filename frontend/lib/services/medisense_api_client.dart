import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../models/api_models.dart';

class ApiException implements Exception {
  ApiException(this.statusCode, this.message);

  final int statusCode;
  final String message;

  @override
  String toString() => 'HTTP $statusCode: $message';
}

class MediSenseApiClient {
  MediSenseApiClient({
    required String baseUrl,
    http.Client? httpClient,
  })  : baseUrl = baseUrl.replaceAll(RegExp(r'/+$'), ''),
        _client = httpClient ?? http.Client();

  String baseUrl;
  final http.Client _client;

  Uri _uri(String path) => Uri.parse('$baseUrl$path');

  Map<String, String> _headers(String? token, {bool jsonBody = false}) {
    final map = <String, String>{};
    if (token != null && token.isNotEmpty) {
      map['Authorization'] = 'Bearer $token';
    }
    if (jsonBody) {
      map['Content-Type'] = 'application/json';
    }
    return map;
  }

  dynamic _decodeResponse(http.Response res) {
    if (res.statusCode < 200 || res.statusCode >= 300) {
      throw ApiException(res.statusCode, res.body);
    }
    if (res.body.isEmpty) return null;
    return jsonDecode(res.body);
  }

  Future<HealthResponse> fetchHealth() async {
    final res = await _client.get(_uri('/health'));
    return HealthResponse.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<DemoScenario> fetchDemoScenario() async {
    final res = await _client.get(_uri('/api/v1/demo'));
    return DemoScenario.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<TokenResponse> issueDemoToken() async {
    final res = await _client.post(_uri('/api/v1/auth/demo-token'));
    return TokenResponse.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<List<EvidenceItem>> listPatientEvidence(
    String patientId,
    String token,
  ) async {
    final res = await _client.get(
      _uri('/api/v1/patients/$patientId/evidence'),
      headers: _headers(token),
    );
    final list = _decodeResponse(res) as List<dynamic>;
    return list
        .map((e) => EvidenceItem.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<DocumentUploadResponse> uploadDocument({
    required String patientId,
    required String modality,
    required String filename,
    required Uint8List bytes,
    required String token,
  }) async {
    final req = http.MultipartRequest('POST', _uri('/api/v1/documents'))
      ..headers.addAll(_headers(token))
      ..fields['patient_id'] = patientId
      ..fields['modality'] = modality
      ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: filename));

    final streamed = await _client.send(req);
    final res = await http.Response.fromStream(streamed);
    return DocumentUploadResponse.fromJson(
      _decodeResponse(res) as Map<String, dynamic>,
    );
  }

  Future<EvidenceItem> reviewEvidence({
    required String evidenceId,
    required String decision,
    required String token,
    Map<String, dynamic>? correctedValue,
    String? reason,
  }) async {
    final res = await _client.post(
      _uri('/api/v1/evidence/$evidenceId/review'),
      headers: _headers(token, jsonBody: true),
      body: jsonEncode({
        'decision': decision,
        'corrected_value': correctedValue,
        'reason': reason,
      }),
    );
    final body = _decodeResponse(res) as Map<String, dynamic>;
    return EvidenceItem.fromJson(body['evidence'] as Map<String, dynamic>);
  }

  Future<List<RetrievedPassage>> retrievePassages({
    required String patientId,
    required String query,
    required String mode,
    required String token,
    int topK = 5,
  }) async {
    final res = await _client.post(
      _uri('/api/v1/patients/$patientId/retrieve'),
      headers: _headers(token, jsonBody: true),
      body: jsonEncode({
        'query': query,
        'mode': mode,
        'top_k': topK,
        'include_reference': true,
      }),
    );
    final body = _decodeResponse(res) as Map<String, dynamic>;
    final list = body['passages'] as List<dynamic>? ?? [];
    return list
        .map((e) => RetrievedPassage.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<RunStatusResponse> runSummaryWorkflow({
    required String patientId,
    required String query,
    required String token,
  }) async {
    final res = await _client.post(
      _uri('/api/v1/patients/$patientId/summaries'),
      headers: _headers(token, jsonBody: true),
      body: jsonEncode({
        'query': query,
        'include_reference': true,
      }),
    );
    return RunStatusResponse.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<TrialMatchResponse> startClinicalTrialMatch({
    required String patientId,
    required String token,
    int maxResults = 20,
    String? locationPreference,
    bool includeNonRecruiting = false,
  }) async {
    final res = await _client.post(
      _uri('/api/v1/clinical-trials/match/$patientId'),
      headers: _headers(token, jsonBody: true),
      body: jsonEncode({
        'max_results': maxResults,
        'location_preference':
            (locationPreference == null || locationPreference.trim().isEmpty)
                ? null
                : locationPreference.trim(),
        'include_non_recruiting': includeNonRecruiting,
      }),
    );
    return TrialMatchResponse.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<TrialMatchResponse> getClinicalTrialMatch({
    required String matchId,
    required String token,
  }) async {
    final res = await _client.get(
      _uri('/api/v1/clinical-trials/matches/$matchId'),
      headers: _headers(token),
    );
    return TrialMatchResponse.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<void> grantConsent(String patientId, String token) async {
    final res = await _client.post(
      _uri('/api/v1/patients/$patientId/consent'),
      headers: _headers(token, jsonBody: true),
      body: jsonEncode({
        'purpose': 'clinical_trial_matching',
        'scope': 'synthetic_trial_discovery',
      }),
    );
    _decodeResponse(res);
  }

  Future<void> revokeConsent(String patientId, String token) async {
    final res = await _client.post(
      _uri('/api/v1/patients/$patientId/consent/revoke'),
      headers: _headers(token),
    );
    _decodeResponse(res);
  }
}
