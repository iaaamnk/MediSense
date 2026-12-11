import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../models/api_models.dart';

class EvidenceTab extends StatefulWidget {
  const EvidenceTab({
    super.key,
    required this.patientLabel,
    required this.evidence,
    required this.busy,
    required this.onUpload,
    required this.onReview,
  });

  final String patientLabel;
  final List<EvidenceItem> evidence;
  final bool busy;
  final Future<void> Function(String modality, String filename, PlatformFile file) onUpload;
  final Future<void> Function(
    String evidenceId,
    String decision, {
    Map<String, dynamic>? correctedValue,
    String? reason,
  }) onReview;

  @override
  State<EvidenceTab> createState() => _EvidenceTabState();
}

class _EvidenceTabState extends State<EvidenceTab> {
  String _modality = 'pdf';

  Future<void> _pickAndUpload() async {
    final allowedExts = _modality == 'pdf'
        ? ['pdf']
        : _modality == 'image'
            ? ['png', 'jpg', 'jpeg', 'webp']
            : ['wav', 'mp3', 'm4a', 'ogg', 'flac'];

    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: allowedExts,
      withData: true,
    );
    if (result == null || result.files.isEmpty) return;
    final picked = result.files.first;
    if (picked.bytes == null) return;
    await widget.onUpload(_modality, picked.name, picked);
  }

  Future<void> _showCorrectDialog(EvidenceItem item) async {
    final controller = TextEditingController(
      text: item.value['raw_value']?.toString() ?? '',
    );
    final reasonController = TextEditingController(
      text: 'Verified against source document in Flutter UI',
    );
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Correct ${item.displayTitle}'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: controller,
              decoration: const InputDecoration(
                labelText: 'Corrected Value',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: reasonController,
              decoration: const InputDecoration(
                labelText: 'Audit Reason',
                border: OutlineInputBorder(),
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Save Correction'),
          ),
        ],
      ),
    );
    if (confirmed == true && controller.text.trim().isNotEmpty) {
      final raw = controller.text.trim();
      final numVal = double.tryParse(raw);
      await widget.onReview(
        item.id,
        'corrected',
        correctedValue: {
          'raw_value': raw,
          if (numVal != null) 'numeric_value': numVal,
        },
        reason: reasonController.text.trim(),
      );
    }
    controller.dispose();
    reasonController.dispose();
  }

  @override
  Widget build(BuildContext context) {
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
                  '1. Multimodal Document Intake',
                  style: Theme.of(context).textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                ),
                const SizedBox(height: 4),
                Text(
                  'Workspace: ${widget.patientLabel}',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 12,
                  runSpacing: 12,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    DropdownButton<String>(
                      value: _modality,
                      items: const [
                        DropdownMenuItem(value: 'pdf', child: Text('PDF Lab / Report')),
                        DropdownMenuItem(
                          value: 'image',
                          child: Text('Medical Image (Experimental)'),
                        ),
                        DropdownMenuItem(
                          value: 'audio',
                          child: Text('Consultation Audio (Experimental)'),
                        ),
                      ],
                      onChanged: widget.busy
                          ? null
                          : (val) {
                              if (val != null) setState(() => _modality = val);
                            },
                    ),
                    FilledButton.icon(
                      onPressed: widget.busy ? null : _pickAndUpload,
                      icon: const Icon(Icons.upload_file),
                      label: const Text('Pick File & Extract Evidence'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        Text(
          'Normalized Evidence Timeline (${widget.evidence.length})',
          style: Theme.of(context).textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
        ),
        const SizedBox(height: 8),
        if (widget.evidence.isEmpty)
          const Card(
            child: Padding(
              padding: EdgeInsets.all(20),
              child: Text('No extracted evidence items yet. Upload a synthetic PDF/image/audio file.'),
            ),
          )
        else
          ...widget.evidence.map(
            (item) => Card(
              margin: const EdgeInsets.only(bottom: 10),
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Expanded(
                          child: Text(
                            '[${item.modality.toUpperCase()}] ${item.displayTitle}',
                            style: const TextStyle(fontWeight: FontWeight.w700),
                          ),
                        ),
                        Chip(
                          label: Text('v${item.version} • ${item.reviewStatus}'),
                          visualDensity: VisualDensity.compact,
                        ),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(item.displaySummary),
                    const SizedBox(height: 4),
                    Text(
                      'Locator: ${item.sourceLocator}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                    if (item.qualityFlags.isNotEmpty) ...[
                      const SizedBox(height: 6),
                      Wrap(
                        spacing: 6,
                        runSpacing: 4,
                        children: item.qualityFlags
                            .map(
                              (f) => Chip(
                                label: Text(f, style: const TextStyle(fontSize: 11)),
                                backgroundColor: Colors.amber.shade100,
                                visualDensity: VisualDensity.compact,
                              ),
                            )
                            .toList(),
                      ),
                    ],
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      children: [
                        FilledButton.tonal(
                          onPressed: widget.busy
                              ? null
                              : () => widget.onReview(
                                    item.id,
                                    'approved',
                                    reason: 'Approved in Flutter UI',
                                  ),
                          child: const Text('Approve'),
                        ),
                        OutlinedButton(
                          onPressed: widget.busy ? null : () => _showCorrectDialog(item),
                          child: const Text('Correct'),
                        ),
                        TextButton(
                          onPressed: widget.busy
                              ? null
                              : () => widget.onReview(
                                    item.id,
                                    'rejected',
                                    reason: 'Rejected in Flutter UI',
                                  ),
                          style: TextButton.styleFrom(foregroundColor: Colors.red.shade700),
                          child: const Text('Reject'),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
      ],
    );
  }
}
