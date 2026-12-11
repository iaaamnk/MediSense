import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../config.dart';
import '../models/api_models.dart';
import '../services/medisense_api_client.dart';
import '../widgets/clinical_trials_tab.dart';
import '../widgets/evidence_tab.dart';
import '../widgets/rag_workflow_tab.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.apiClient});

  final MediSenseApiClient apiClient;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _selectedIndex = 0;
  bool _busy = false;
  HealthResponse? _health;
  DemoScenario? _demo;
  String _token = '';
  bool _consentActive = true;
  List<EvidenceItem> _evidence = const [];
  List<RetrievedPassage> _passages = const [];
  RunStatusResponse? _runResult;
  TrialMatchResponse? _trialMatch;
  String _statusMsg = '';
  String _errorMsg = '';

  @override
  void initState() {
    super.initState();
    _checkHealth();
  }

  Future<void> _checkHealth() async {
    try {
      final h = await widget.apiClient.fetchHealth();
      if (mounted) setState(() => _health = h);
    } catch (e) {
      if (mounted) {
        setState(() => _errorMsg = 'Backend unreachable at ${widget.apiClient.baseUrl}: $e');
      }
    }
  }

  Future<void> _loadDemo() async {
    setState(() {
      _busy = true;
      _errorMsg = '';
      _statusMsg = 'Loading synthetic demo workspace...';
    });
    try {
      final demoData = await widget.apiClient.fetchDemoScenario();
      final tok = await widget.apiClient.issueDemoToken();
      final ev = await widget.apiClient.listPatientEvidence(
        demoData.patientId,
        tok.accessToken,
      );
      if (!mounted) return;
      setState(() {
        _demo = demoData;
        _token = tok.accessToken;
        _evidence = ev;
        _consentActive = true;
        _statusMsg = 'Loaded ${demoData.syntheticLabel} (${ev.length} extracted items).';
      });
    } catch (e) {
      if (mounted) setState(() => _errorMsg = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _toggleConsent(bool grant) async {
    if (_demo == null || _token.isEmpty) return;
    setState(() {
      _busy = true;
      _errorMsg = '';
    });
    try {
      if (grant) {
        await widget.apiClient.grantConsent(_demo!.patientId, _token);
      } else {
        await widget.apiClient.revokeConsent(_demo!.patientId, _token);
      }
      if (!mounted) return;
      setState(() {
        _consentActive = grant;
        _statusMsg = grant
            ? 'Active patient consent granted.'
            : 'Patient consent revoked (clinical processing blocked with 403).';
      });
    } catch (e) {
      if (mounted) setState(() => _errorMsg = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _handleUpload(String modality, String filename, PlatformFile file) async {
    if (_demo == null || _token.isEmpty || file.bytes == null) return;
    setState(() {
      _busy = true;
      _errorMsg = '';
      _statusMsg = 'Uploading ${modality.toUpperCase()} document...';
    });
    try {
      final res = await widget.apiClient.uploadDocument(
        patientId: _demo!.patientId,
        modality: modality,
        filename: filename,
        bytes: file.bytes!,
        token: _token,
      );
      final ev = await widget.apiClient.listPatientEvidence(_demo!.patientId, _token);
      if (!mounted) return;
      setState(() {
        _evidence = ev;
        _statusMsg =
            'Job ${res.jobId.substring(0, 8)} completed (${res.evidenceCount} extracted items).';
      });
    } catch (e) {
      if (mounted) setState(() => _errorMsg = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _handleReview(
    String evidenceId,
    String decision, {
    Map<String, dynamic>? correctedValue,
    String? reason,
  }) async {
    if (_demo == null || _token.isEmpty) return;
    setState(() {
      _busy = true;
      _errorMsg = '';
    });
    try {
      await widget.apiClient.reviewEvidence(
        evidenceId: evidenceId,
        decision: decision,
        token: _token,
        correctedValue: correctedValue,
        reason: reason,
      );
      final ev = await widget.apiClient.listPatientEvidence(_demo!.patientId, _token);
      if (!mounted) return;
      setState(() {
        _evidence = ev;
        _statusMsg = 'Saved human review ($decision) for ${evidenceId.substring(0, 8)}.';
      });
    } catch (e) {
      if (mounted) setState(() => _errorMsg = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _handleRetrieve(String query, String mode) async {
    if (_demo == null || _token.isEmpty) return;
    setState(() {
      _busy = true;
      _errorMsg = '';
    });
    try {
      final res = await widget.apiClient.retrievePassages(
        patientId: _demo!.patientId,
        query: query,
        mode: mode,
        token: _token,
      );
      if (!mounted) return;
      setState(() {
        _passages = res;
        _statusMsg = 'Retrieved ${res.length} passages via ${mode.toUpperCase()} RAG.';
      });
    } catch (e) {
      if (mounted) setState(() => _errorMsg = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _handleSummary(String query) async {
    if (_demo == null || _token.isEmpty) return;
    setState(() {
      _busy = true;
      _errorMsg = '';
      _statusMsg = 'Running LangGraph synthesis workflow...';
    });
    try {
      final run = await widget.apiClient.runSummaryWorkflow(
        patientId: _demo!.patientId,
        query: query,
        token: _token,
      );
      if (!mounted) return;
      setState(() {
        _runResult = run;
        _statusMsg = 'Workflow ${run.runId.substring(0, 8)} finished (${run.status}).';
      });
    } catch (e) {
      if (mounted) setState(() => _errorMsg = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _handleDiscoverTrials(String? locationPref, bool includeNonRecruiting) async {
    if (_demo == null || _token.isEmpty) return;
    setState(() {
      _busy = true;
      _errorMsg = '';
      _statusMsg = 'Running 11-node Clinical Trial Matching workflow...';
    });
    try {
      var latest = await widget.apiClient.startClinicalTrialMatch(
        patientId: _demo!.patientId,
        token: _token,
        locationPreference: locationPref,
        includeNonRecruiting: includeNonRecruiting,
      );
      if (mounted) setState(() => _trialMatch = latest);

      for (var i = 0; i < 20; i++) {
        if (latest.status != 'queued' && latest.status != 'processing') break;
        await Future<void>.delayed(const Duration(milliseconds: 400));
        latest = await widget.apiClient.getClinicalTrialMatch(
          matchId: latest.matchId,
          token: _token,
        );
        if (mounted) setState(() => _trialMatch = latest);
      }
      if (!mounted) return;
      setState(() {
        _statusMsg = 'Trial matching finished (${latest.results.length} trials ranked).';
      });
    } catch (e) {
      if (mounted) setState(() => _errorMsg = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _editBackendUrlDialog() async {
    final controller = TextEditingController(text: widget.apiClient.baseUrl);
    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Backend API URL'),
        content: TextField(
          controller: controller,
          decoration: const InputDecoration(
            labelText: 'FastAPI Base URL',
            border: OutlineInputBorder(),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('Connect'),
          ),
        ],
      ),
    );
    if (saved == true && controller.text.trim().isNotEmpty) {
      widget.apiClient.baseUrl = controller.text.trim().replaceAll(RegExp(r'/+$'), '');
      await _checkHealth();
    }
    controller.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.of(context).size.width >= 820;

    Widget bodyContent;
    if (_demo == null) {
      bodyContent = Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 520),
          child: Card(
            margin: const EdgeInsets.all(24),
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.medical_information, size: 48),
                  const SizedBox(height: 12),
                  Text(
                    'MediSense AI Workspace',
                    style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    AppConfig.clinicalDisclaimer,
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 12),
                  ),
                  const SizedBox(height: 16),
                  FilledButton.icon(
                    onPressed: _busy ? null : _loadDemo,
                    icon: const Icon(Icons.play_arrow),
                    label: const Text('Load Synthetic Demo Workspace'),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    } else if (_selectedIndex == 0) {
      bodyContent = EvidenceTab(
        patientLabel: _demo!.syntheticLabel,
        evidence: _evidence,
        busy: _busy,
        onUpload: _handleUpload,
        onReview: _handleReview,
      );
    } else if (_selectedIndex == 1) {
      bodyContent = RagWorkflowTab(
        sampleQueries: _demo!.sampleQueries,
        passages: _passages,
        runResult: _runResult,
        busy: _busy,
        onRetrieve: _handleRetrieve,
        onRunSummary: _handleSummary,
      );
    } else {
      bodyContent = ClinicalTrialsTab(
        matchResult: _trialMatch,
        busy: _busy,
        onDiscover: _handleDiscoverTrials,
      );
    }

    return Scaffold(
      appBar: AppBar(
        title: const Text('MediSense AI'),
        actions: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 6),
            child: Chip(
              label: Text(
                'API: ${_health?.status ?? 'offline'} (${_health?.modelMode ?? 'demo'})',
                style: const TextStyle(fontSize: 11),
              ),
              backgroundColor: _health?.status == 'ok'
                  ? Colors.green.shade100
                  : Colors.red.shade100,
              visualDensity: VisualDensity.compact,
            ),
          ),
          if (_demo != null)
            IconButton(
              tooltip: _consentActive ? 'Revoke Patient Consent' : 'Grant Patient Consent',
              icon: Icon(
                _consentActive ? Icons.verified_user : Icons.gpp_bad,
                color: _consentActive ? Colors.green.shade700 : Colors.red.shade700,
              ),
              onPressed: _busy ? null : () => _toggleConsent(!_consentActive),
            ),
          IconButton(
            tooltip: 'Configure Backend URL',
            icon: const Icon(Icons.settings_ethernet),
            onPressed: _editBackendUrlDialog,
          ),
          Padding(
            padding: const EdgeInsets.only(right: 12),
            child: FilledButton.tonal(
              onPressed: _busy ? null : _loadDemo,
              child: const Text('Load Demo'),
            ),
          ),
        ],
      ),
      body: Column(
        children: [
          Container(
            width: double.infinity,
            color: Colors.amber.shade50,
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            child: Text(
              _health?.disclaimer ?? AppConfig.clinicalDisclaimer,
              style: TextStyle(fontSize: 11, color: Colors.amber.shade900),
            ),
          ),
          if (_errorMsg.isNotEmpty || _statusMsg.isNotEmpty)
            Container(
              width: double.infinity,
              color: _errorMsg.isNotEmpty ? Colors.red.shade50 : Colors.blue.shade50,
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              child: Text(
                _errorMsg.isNotEmpty ? _errorMsg : _statusMsg,
                style: TextStyle(
                  fontSize: 12,
                  color: _errorMsg.isNotEmpty ? Colors.red.shade900 : Colors.blue.shade900,
                ),
              ),
            ),
          Expanded(
            child: Row(
              children: [
                if (wide)
                  NavigationRail(
                    selectedIndex: _selectedIndex,
                    onDestinationSelected: (idx) => setState(() => _selectedIndex = idx),
                    labelType: NavigationRailLabelType.all,
                    destinations: const [
                      NavigationRailDestination(
                        icon: Icon(Icons.fact_check_outlined),
                        selectedIcon: Icon(Icons.fact_check),
                        label: Text('Evidence'),
                      ),
                      NavigationRailDestination(
                        icon: Icon(Icons.account_tree_outlined),
                        selectedIcon: Icon(Icons.account_tree),
                        label: Text('RAG & AI'),
                      ),
                      NavigationRailDestination(
                        icon: Icon(Icons.biotech_outlined),
                        selectedIcon: Icon(Icons.biotech),
                        label: Text('Trials'),
                      ),
                    ],
                  ),
                Expanded(child: bodyContent),
              ],
            ),
          ),
        ],
      ),
      bottomNavigationBar: wide
          ? null
          : NavigationBar(
              selectedIndex: _selectedIndex,
              onDestinationSelected: (idx) => setState(() => _selectedIndex = idx),
              destinations: const [
                NavigationDestination(icon: Icon(Icons.fact_check), label: 'Evidence'),
                NavigationDestination(icon: Icon(Icons.account_tree), label: 'RAG & AI'),
                NavigationDestination(icon: Icon(Icons.biotech), label: 'Trials'),
              ],
            ),
    );
  }
}
