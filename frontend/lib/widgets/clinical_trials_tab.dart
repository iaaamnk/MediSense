import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../models/api_models.dart';

class ClinicalTrialsTab extends StatefulWidget {
  const ClinicalTrialsTab({
    super.key,
    required this.matchResult,
    required this.busy,
    required this.onDiscover,
  });

  final TrialMatchResponse? matchResult;
  final bool busy;
  final Future<void> Function(String? locationPreference, bool includeNonRecruiting) onDiscover;

  @override
  State<ClinicalTrialsTab> createState() => _ClinicalTrialsTabState();
}

class _ClinicalTrialsTabState extends State<ClinicalTrialsTab> {
  final TextEditingController _locationController = TextEditingController();
  bool _includeNonRecruiting = false;

  @override
  void dispose() {
    _locationController.dispose();
    super.dispose();
  }

  Color _statusBg(String status) {
    if (status == 'Potentially eligible') return Colors.green.shade100;
    if (status == 'Needs review') return Colors.amber.shade100;
    return Colors.red.shade100;
  }

  Future<void> _openRegistryUrl(String url) async {
    final uri = Uri.tryParse(url);
    if (uri != null) {
      await launchUrl(uri, mode: LaunchMode.externalApplication);
    }
  }

  Widget _criteriaSection(String title, List<CriterionEvaluation> items, Color accent) {
    if (items.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '$title (${items.length})',
            style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: accent),
          ),
          const SizedBox(height: 4),
          ...items.map(
            (c) => Container(
              width: double.infinity,
              margin: const EdgeInsets.only(bottom: 4),
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: Colors.grey.shade300),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '[${c.criterionType.toUpperCase()}] ${c.originalText} (${c.state})',
                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                  ),
                  Text(c.explanation, style: const TextStyle(fontSize: 11)),
                  if (c.patientAttributeUsed != null)
                    Text(
                      'Evidence: ${c.patientAttributeUsed} (source=${c.evidenceSourceId ?? 'n/a'})',
                      style: TextStyle(fontSize: 10, color: Colors.grey.shade700),
                    ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final match = widget.matchResult;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '3. Clinical Trial Discovery & Eligibility Matching',
                  style: Theme.of(context).textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                ),
                const SizedBox(height: 4),
                const Text(
                  'Retrieves candidate studies via Hybrid RAG and evaluates eligibility deterministically. '
                  'Relevance scores never imply enrollment probability or treatment benefit.',
                  style: TextStyle(fontSize: 12),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 12,
                  runSpacing: 12,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    SizedBox(
                      width: 260,
                      child: TextField(
                        controller: _locationController,
                        decoration: const InputDecoration(
                          labelText: 'Optional City / State (e.g. Boston)',
                          border: OutlineInputBorder(),
                          isDense: true,
                        ),
                      ),
                    ),
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Checkbox(
                          value: _includeNonRecruiting,
                          onChanged: (v) => setState(() => _includeNonRecruiting = v ?? false),
                        ),
                        const Text('Include non-recruiting'),
                      ],
                    ),
                    FilledButton.icon(
                      onPressed: widget.busy
                          ? null
                          : () => widget.onDiscover(
                                _locationController.text,
                                _includeNonRecruiting,
                              ),
                      icon: const Icon(Icons.biotech),
                      label: const Text('Discover Top 20 Trials'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        if (match != null) ...[
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              Chip(label: Text('Status: ${match.status}')),
              Chip(label: Text('Retrieved: ${match.retrievedStudiesCount}')),
              Chip(
                label: Text('Eligible: ${match.potentiallyEligibleCount}'),
                backgroundColor: Colors.green.shade100,
              ),
              Chip(
                label: Text('Needs Review: ${match.needsReviewCount}'),
                backgroundColor: Colors.amber.shade100,
              ),
              Chip(
                label: Text('Not Eligible: ${match.notEligibleCount}'),
                backgroundColor: Colors.red.shade100,
              ),
            ],
          ),
          const SizedBox(height: 10),
          ...match.results.map(
            (t) => Card(
              margin: const EdgeInsets.only(bottom: 10),
              child: ExpansionTile(
                tilePadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                title: Row(
                  children: [
                    Text(
                      '#${t.rankPosition} ${t.nctId}',
                      style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
                    ),
                    const SizedBox(width: 8),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                      decoration: BoxDecoration(
                        color: _statusBg(t.eligibilityStatus),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Text(
                        t.eligibilityStatus,
                        style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w600),
                      ),
                    ),
                  ],
                ),
                subtitle: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const SizedBox(height: 4),
                    Text(t.title, style: const TextStyle(fontWeight: FontWeight.w600)),
                    const SizedBox(height: 2),
                    Text(
                      '${t.recruitmentStatus} • ${t.phase ?? 'N/A'} • Relevance: ${t.relevanceScore.toStringAsFixed(4)} • ${t.locationsText}',
                      style: const TextStyle(fontSize: 11),
                    ),
                    const SizedBox(height: 2),
                    Text(t.explanation, style: const TextStyle(fontSize: 12)),
                  ],
                ),
                children: [
                  Container(
                    width: double.infinity,
                    color: Colors.grey.shade50,
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Align(
                          alignment: Alignment.centerLeft,
                          child: OutlinedButton.icon(
                            onPressed: () => _openRegistryUrl(t.sourceUrl),
                            icon: const Icon(Icons.open_in_new, size: 16),
                            label: const Text('View on ClinicalTrials.gov'),
                          ),
                        ),
                        _criteriaSection(
                          'Passed Criteria',
                          t.matchedCriteria,
                          Colors.green.shade800,
                        ),
                        _criteriaSection(
                          'Failed Criteria',
                          t.failedCriteria,
                          Colors.red.shade800,
                        ),
                        _criteriaSection(
                          'Unknown Information (Not Assumed Negative)',
                          t.unknownCriteria,
                          Colors.amber.shade900,
                        ),
                        _criteriaSection(
                          'Requires Clinician Review',
                          t.reviewCriteria,
                          Colors.orange.shade900,
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ],
    );
  }
}
