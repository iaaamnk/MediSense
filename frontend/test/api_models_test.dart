import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:medisense_frontend/services/medisense_api_client.dart';

void main() {
  group('MediSenseApiClient', () {
    test('parses health and trial match responses cleanly', () async {
      final mockClient = MockClient((request) async {
        if (request.url.path == '/health') {
          return http.Response(
            jsonEncode({
              'status': 'ok',
              'app_name': 'MediSense AI',
              'environment': 'production',
              'model_mode': 'demo',
              'database': 'ok',
              'disclaimer': 'Synthetic prototype only',
            }),
            200,
          );
        }
        if (request.url.path == '/api/v1/clinical-trials/matches/m1') {
          return http.Response(
            jsonEncode({
              'match_id': 'm1',
              'patient_id': 'p1',
              'status': 'needs_review',
              'retrieved_studies_count': 20,
              'potentially_eligible_count': 3,
              'needs_review_count': 12,
              'not_eligible_count': 5,
              'results': [
                {
                  'nct_id': 'NCT09000101',
                  'title': 'Glycemic Study',
                  'recruitment_status': 'RECRUITING',
                  'phase': 'PHASE2',
                  'study_type': 'INTERVENTIONAL',
                  'conditions': ['Prediabetes'],
                  'locations': [
                    {'city': 'Boston', 'state': 'MA', 'country': 'United States'}
                  ],
                  'registry_updated_at': '2026-10-01',
                  'source_url': 'https://clinicaltrials.gov/study/NCT09000101',
                  'rank_position': 1,
                  'relevance_score': 0.032,
                  'eligibility_status': 'Needs review',
                  'matched_criteria': [],
                  'failed_criteria': [],
                  'unknown_criteria': [],
                  'review_criteria': [],
                  'explanation': 'Needs review',
                }
              ],
              'trace': [],
            }),
            200,
          );
        }
        return http.Response('Not Found', 404);
      });

      final api = MediSenseApiClient(
        baseUrl: 'https://medisense-1-dnbo.onrender.com/',
        httpClient: mockClient,
      );

      final health = await api.fetchHealth();
      expect(health.status, 'ok');
      expect(health.modelMode, 'demo');

      final match = await api.getClinicalTrialMatch(matchId: 'm1', token: 'tok');
      expect(match.results.length, 1);
      expect(match.results.first.nctId, 'NCT09000101');
      expect(match.results.first.locationsText, 'Boston, MA, United States');
    });
  });
}
