import 'package:flutter/material.dart';

import '../models/api_models.dart';

class RagWorkflowTab extends StatefulWidget {
  const RagWorkflowTab({
    super.key,
    required this.sampleQueries,
    required this.passages,
    required this.runResult,
    required this.busy,
    required this.onRetrieve,
    required this.onRunSummary,
  });

  final List<String> sampleQueries;
  final List<RetrievedPassage> passages;
  final RunStatusResponse? runResult;
  final bool busy;
  final Future<void> Function(String query, String mode) onRetrieve;
  final Future<void> Function(String query) onRunSummary;

  @override
  State<RagWorkflowTab> createState() => _RagWorkflowTabState();
}

class _RagWorkflowTabState extends State<RagWorkflowTab> {
  final TextEditingController _queryController = TextEditingController(
    text: 'Summarize Hemoglobin A1c, fasting glucose, and blood pressure trends with citations.',
  );
  String _mode = 'hybrid';

  @override
  void dispose() {
    _queryController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final syn = widget.runResult?.synthesis;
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
                  '2. Hybrid RAG & LangGraph Synthesis',
                  style: Theme.of(context).textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                ),
                const SizedBox(height: 10),
                if (widget.sampleQueries.isNotEmpty) ...[
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: widget.sampleQueries
                        .map(
                          (q) => ActionChip(
                            label: Text(
                              q.length > 48 ? '${q.substring(0, 48)}...' : q,
                              style: const TextStyle(fontSize: 11),
                            ),
                            onPressed: () => setState(() => _queryController.text = q),
                          ),
                        )
                        .toList(),
                  ),
                  const SizedBox(height: 10),
                ],
                TextField(
                  controller: _queryController,
                  maxLines: 3,
                  decoration: const InputDecoration(
                    labelText: 'Clinical Information Query',
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 10,
                  runSpacing: 10,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    DropdownButton<String>(
                      value: _mode,
                      items: const [
                        DropdownMenuItem(value: 'hybrid', child: Text('Hybrid (Dense + BM25 + RRF)')),
                        DropdownMenuItem(value: 'dense', child: Text('Dense Only')),
                        DropdownMenuItem(value: 'bm25', child: Text('BM25 Only')),
                      ],
                      onChanged: widget.busy
                          ? null
                          : (val) {
                              if (val != null) setState(() => _mode = val);
                            },
                    ),
                    OutlinedButton.icon(
                      onPressed: widget.busy
                          ? null
                          : () => widget.onRetrieve(_queryController.text.trim(), _mode),
                      icon: const Icon(Icons.search),
                      label: const Text('Retrieve Passages'),
                    ),
                    FilledButton.icon(
                      onPressed: widget.busy
                          ? null
                          : () => widget.onRunSummary(_queryController.text.trim()),
                      icon: const Icon(Icons.account_tree),
                      label: const Text('Run LangGraph Summary'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        if (widget.passages.isNotEmpty) ...[
          const SizedBox(height: 12),
          Text(
            'Retrieved Passages (${widget.passages.length})',
            style: Theme.of(context).textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 6),
          ...widget.passages.map(
            (p) => Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Text(
                          '${p.sourceType} • ${p.locator}',
                          style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 12),
                        ),
                        Text(
                          'RRF=${p.score.toStringAsFixed(4)}',
                          style: const TextStyle(fontSize: 12),
                        ),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(p.content, style: const TextStyle(fontSize: 13)),
                    if (p.promptInjectionFlagged)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Text(
                          'Prompt-injection patterns redacted',
                          style: TextStyle(color: Colors.red.shade700, fontSize: 11),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ],
        if (widget.runResult != null && syn != null) ...[
          const SizedBox(height: 12),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        'Workflow: ${widget.runResult!.status} (${widget.runResult!.durationMs} ms)',
                        style: const TextStyle(fontWeight: FontWeight.w700),
                      ),
                      Chip(
                        label: Text('review_required=${widget.runResult!.reviewRequired}'),
                        backgroundColor: Colors.amber.shade100,
                        visualDensity: VisualDensity.compact,
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  Text(syn.summaryText),
                  const SizedBox(height: 10),
                  const Text('Cited Claims', style: TextStyle(fontWeight: FontWeight.w700)),
                  const SizedBox(height: 4),
                  ...syn.claims.map(
                    (c) => Padding(
                      padding: const EdgeInsets.only(bottom: 4),
                      child: Text(
                        '• ${c.claim} [${c.sourceType ?? 'n/a'} | ${c.locator ?? 'n/a'} | supported=${c.supported}]',
                        style: const TextStyle(fontSize: 12),
                      ),
                    ),
                  ),
                  if (syn.uncertainties.isNotEmpty) ...[
                    const SizedBox(height: 10),
                    const Text('Uncertainties / Review Flags',
                        style: TextStyle(fontWeight: FontWeight.w700)),
                    ...syn.uncertainties.map(
                      (u) => Text('• $u', style: const TextStyle(fontSize: 12)),
                    ),
                  ],
                  const SizedBox(height: 10),
                  const Text('LangGraph Execution Trace',
                      style: TextStyle(fontWeight: FontWeight.w700)),
                  const SizedBox(height: 4),
                  ...widget.runResult!.trace.map(
                    (t) => Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Expanded(
                          child: Text(
                            '${t.node} (${t.status}) — ${t.detail}',
                            style: const TextStyle(fontSize: 11),
                          ),
                        ),
                        Text('${t.durationMs} ms', style: const TextStyle(fontSize: 11)),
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
