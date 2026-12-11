class HealthResponse {
  const HealthResponse({
    required this.status,
    required this.appName,
    required this.environment,
    required this.modelMode,
    required this.database,
    required this.disclaimer,
  });

  final String status;
  final String appName;
  final String environment;
  final String modelMode;
  final String database;
  final String disclaimer;

  factory HealthResponse.fromJson(Map<String, dynamic> json) {
    return HealthResponse(
      status: json['status'] as String? ?? 'unknown',
      appName: json['app_name'] as String? ?? 'MediSense AI',
      environment: json['environment'] as String? ?? 'unknown',
      modelMode: json['model_mode'] as String? ?? 'demo',
      database: json['database'] as String? ?? 'unknown',
      disclaimer: json['disclaimer'] as String? ?? '',
    );
  }
}

class DemoDocumentSummary {
  const DemoDocumentSummary({
    required this.documentId,
    required this.filename,
    required this.modality,
    required this.pageCount,
    required this.status,
  });

  final String documentId;
  final String filename;
  final String modality;
  final int? pageCount;
  final String status;

  factory DemoDocumentSummary.fromJson(Map<String, dynamic> json) {
    return DemoDocumentSummary(
      documentId: json['document_id'] as String? ?? '',
      filename: json['filename'] as String? ?? '',
      modality: json['modality'] as String? ?? 'pdf',
      pageCount: json['page_count'] as int?,
      status: json['status'] as String? ?? 'unknown',
    );
  }
}

class DemoScenario {
  const DemoScenario({
    required this.patientId,
    required this.syntheticLabel,
    required this.sampleDocuments,
    required this.sampleQueries,
    required this.disclaimer,
  });

  final String patientId;
  final String syntheticLabel;
  final List<DemoDocumentSummary> sampleDocuments;
  final List<String> sampleQueries;
  final String disclaimer;

  factory DemoScenario.fromJson(Map<String, dynamic> json) {
    final docs = (json['sample_documents'] as List<dynamic>? ?? [])
        .map((e) => DemoDocumentSummary.fromJson(e as Map<String, dynamic>))
        .toList();
    final queries = (json['sample_queries'] as List<dynamic>? ?? [])
        .map((e) => e.toString())
        .toList();
    return DemoScenario(
      patientId: json['patient_id'] as String? ?? '',
      syntheticLabel: json['synthetic_label'] as String? ?? 'Synthetic Demo',
      sampleDocuments: docs,
      sampleQueries: queries,
      disclaimer: json['disclaimer'] as String? ?? '',
    );
  }
}

class TokenResponse {
  const TokenResponse({
    required this.accessToken,
    required this.userId,
    required this.username,
    required this.role,
  });

  final String accessToken;
  final String userId;
  final String username;
  final String role;

  factory TokenResponse.fromJson(Map<String, dynamic> json) {
    return TokenResponse(
      accessToken: json['access_token'] as String? ?? '',
      userId: json['user_id'] as String? ?? '',
      username: json['username'] as String? ?? '',
      role: json['role'] as String? ?? '',
    );
  }
}

class EvidenceItem {
  const EvidenceItem({
    required this.id,
    required this.patientId,
    required this.documentId,
    required this.modality,
    required this.kind,
    required this.value,
    required this.sourceLocator,
    required this.extractorName,
    required this.qualityFlags,
    required this.reviewStatus,
    required this.version,
  });

  final String id;
  final String patientId;
  final String documentId;
  final String modality;
  final String kind;
  final Map<String, dynamic> value;
  final Map<String, dynamic> sourceLocator;
  final String extractorName;
  final List<String> qualityFlags;
  final String reviewStatus;
  final int version;

  factory EvidenceItem.fromJson(Map<String, dynamic> json) {
    return EvidenceItem(
      id: json['id'] as String? ?? '',
      patientId: json['patient_id'] as String? ?? '',
      documentId: json['document_id'] as String? ?? '',
      modality: json['modality'] as String? ?? 'pdf',
      kind: json['kind'] as String? ?? '',
      value: (json['value'] as Map<String, dynamic>?) ?? const {},
      sourceLocator: (json['source_locator'] as Map<String, dynamic>?) ?? const {},
      extractorName: json['extractor_name'] as String? ?? '',
      qualityFlags: (json['quality_flags'] as List<dynamic>? ?? [])
          .map((e) => e.toString())
          .toList(),
      reviewStatus: json['review_status'] as String? ?? 'unreviewed',
      version: json['version'] as int? ?? 1,
    );
  }

  String get displayTitle {
    final testName = value['test_name'];
    if (testName != null && testName.toString().isNotEmpty) {
      return testName.toString();
    }
    return kind;
  }

  String get displaySummary {
    if (value.containsKey('raw_value')) {
      final raw = value['raw_value']?.toString() ?? '';
      final unit = value['unit']?.toString() ?? '';
      final ref = value['reference_range']?.toString() ?? 'n/a';
      return '$raw ${unit.trim()} (Ref: $ref)'.trim();
    }
    return value['description']?.toString() ??
        value['transcript_summary']?.toString() ??
        value.toString();
  }
}

class DocumentUploadResponse {
  const DocumentUploadResponse({
    required this.documentId,
    required this.jobId,
    required this.modality,
    required this.status,
    required this.evidenceCount,
    required this.qualityFlags,
  });

  final String documentId;
  final String jobId;
  final String modality;
  final String status;
  final int evidenceCount;
  final List<String> qualityFlags;

  factory DocumentUploadResponse.fromJson(Map<String, dynamic> json) {
    return DocumentUploadResponse(
      documentId: json['document_id'] as String? ?? '',
      jobId: json['job_id'] as String? ?? '',
      modality: json['modality'] as String? ?? 'pdf',
      status: json['status'] as String? ?? 'completed',
      evidenceCount: json['evidence_count'] as int? ?? 0,
      qualityFlags: (json['quality_flags'] as List<dynamic>? ?? [])
          .map((e) => e.toString())
          .toList(),
    );
  }
}

class RetrievedPassage {
  const RetrievedPassage({
    required this.chunkId,
    required this.documentId,
    required this.sourceType,
    required this.section,
    required this.locator,
    required this.content,
    required this.score,
    required this.retrievalChannels,
    required this.promptInjectionFlagged,
  });

  final String chunkId;
  final String documentId;
  final String sourceType;
  final String section;
  final String locator;
  final String content;
  final double score;
  final List<String> retrievalChannels;
  final bool promptInjectionFlagged;

  factory RetrievedPassage.fromJson(Map<String, dynamic> json) {
    return RetrievedPassage(
      chunkId: json['chunk_id'] as String? ?? '',
      documentId: json['document_id'] as String? ?? '',
      sourceType: json['source_type'] as String? ?? 'patient_record',
      section: json['section'] as String? ?? 'general',
      locator: json['locator'] as String? ?? '',
      content: json['content'] as String? ?? '',
      score: (json['score'] as num? ?? 0).toDouble(),
      retrievalChannels: (json['retrieval_channels'] as List<dynamic>? ?? [])
          .map((e) => e.toString())
          .toList(),
      promptInjectionFlagged: json['prompt_injection_flagged'] as bool? ?? false,
    );
  }
}

class CitationClaim {
  const CitationClaim({
    required this.claim,
    required this.sourceId,
    required this.sourceType,
    required this.locator,
    required this.supported,
  });

  final String claim;
  final String? sourceId;
  final String? sourceType;
  final String? locator;
  final bool supported;

  factory CitationClaim.fromJson(Map<String, dynamic> json) {
    return CitationClaim(
      claim: json['claim'] as String? ?? '',
      sourceId: json['source_id'] as String?,
      sourceType: json['source_type'] as String?,
      locator: json['locator'] as String?,
      supported: json['supported'] as bool? ?? false,
    );
  }
}

class WorkflowTraceEvent {
  const WorkflowTraceEvent({
    required this.node,
    required this.status,
    required this.durationMs,
    required this.detail,
  });

  final String node;
  final String status;
  final double durationMs;
  final String detail;

  factory WorkflowTraceEvent.fromJson(Map<String, dynamic> json) {
    return WorkflowTraceEvent(
      node: json['node'] as String? ?? '',
      status: json['status'] as String? ?? '',
      durationMs: (json['duration_ms'] as num? ?? 0).toDouble(),
      detail: json['detail'] as String? ?? '',
    );
  }
}

class SynthesisOutput {
  const SynthesisOutput({
    required this.summaryText,
    required this.claims,
    required this.uncertainties,
    required this.modelMode,
    required this.adapterName,
  });

  final String summaryText;
  final List<CitationClaim> claims;
  final List<String> uncertainties;
  final String modelMode;
  final String adapterName;

  factory SynthesisOutput.fromJson(Map<String, dynamic> json) {
    return SynthesisOutput(
      summaryText: json['summary_text'] as String? ?? '',
      claims: (json['claims'] as List<dynamic>? ?? [])
          .map((e) => CitationClaim.fromJson(e as Map<String, dynamic>))
          .toList(),
      uncertainties: (json['uncertainties'] as List<dynamic>? ?? [])
          .map((e) => e.toString())
          .toList(),
      modelMode: json['model_mode'] as String? ?? 'demo',
      adapterName: json['adapter_name'] as String? ?? '',
    );
  }
}

class RunStatusResponse {
  const RunStatusResponse({
    required this.runId,
    required this.status,
    required this.modelMode,
    required this.reviewRequired,
    required this.synthesis,
    required this.trace,
    required this.durationMs,
  });

  final String runId;
  final String status;
  final String modelMode;
  final bool reviewRequired;
  final SynthesisOutput? synthesis;
  final List<WorkflowTraceEvent> trace;
  final double durationMs;

  factory RunStatusResponse.fromJson(Map<String, dynamic> json) {
    final syn = json['synthesis'] as Map<String, dynamic>?;
    return RunStatusResponse(
      runId: json['run_id'] as String? ?? '',
      status: json['status'] as String? ?? '',
      modelMode: json['model_mode'] as String? ?? 'demo',
      reviewRequired: json['review_required'] as bool? ?? true,
      synthesis: syn == null ? null : SynthesisOutput.fromJson(syn),
      trace: (json['trace'] as List<dynamic>? ?? [])
          .map((e) => WorkflowTraceEvent.fromJson(e as Map<String, dynamic>))
          .toList(),
      durationMs: (json['duration_ms'] as num? ?? 0).toDouble(),
    );
  }
}

class CriterionEvaluation {
  const CriterionEvaluation({
    required this.criterionId,
    required this.criterionType,
    required this.originalText,
    required this.patientAttributeUsed,
    required this.evidenceSourceId,
    required this.state,
    required this.explanation,
    required this.unknownOrReviewReason,
  });

  final String criterionId;
  final String criterionType;
  final String originalText;
  final String? patientAttributeUsed;
  final String? evidenceSourceId;
  final String state;
  final String explanation;
  final String? unknownOrReviewReason;

  factory CriterionEvaluation.fromJson(Map<String, dynamic> json) {
    return CriterionEvaluation(
      criterionId: json['criterion_id'] as String? ?? '',
      criterionType: json['criterion_type'] as String? ?? 'inclusion',
      originalText: json['original_text'] as String? ?? '',
      patientAttributeUsed: json['patient_attribute_used'] as String?,
      evidenceSourceId: json['evidence_source_id'] as String?,
      state: json['state'] as String? ?? 'UNKNOWN',
      explanation: json['explanation'] as String? ?? '',
      unknownOrReviewReason: json['unknown_or_review_reason'] as String?,
    );
  }
}

class TrialMatchResult {
  const TrialMatchResult({
    required this.nctId,
    required this.title,
    required this.recruitmentStatus,
    required this.phase,
    required this.studyType,
    required this.conditions,
    required this.locationsText,
    required this.registryUpdatedAt,
    required this.sourceUrl,
    required this.rankPosition,
    required this.relevanceScore,
    required this.eligibilityStatus,
    required this.matchedCriteria,
    required this.failedCriteria,
    required this.unknownCriteria,
    required this.reviewCriteria,
    required this.explanation,
  });

  final String nctId;
  final String title;
  final String recruitmentStatus;
  final String? phase;
  final String? studyType;
  final List<String> conditions;
  final String locationsText;
  final String? registryUpdatedAt;
  final String sourceUrl;
  final int rankPosition;
  final double relevanceScore;
  final String eligibilityStatus;
  final List<CriterionEvaluation> matchedCriteria;
  final List<CriterionEvaluation> failedCriteria;
  final List<CriterionEvaluation> unknownCriteria;
  final List<CriterionEvaluation> reviewCriteria;
  final String explanation;

  factory TrialMatchResult.fromJson(Map<String, dynamic> json) {
    final locs = (json['locations'] as List<dynamic>? ?? [])
        .whereType<Map<String, dynamic>>()
        .toList();
    String locSummary = 'Location not listed';
    if (locs.isNotEmpty) {
      final first = locs.first;
      final parts = [
        first['city']?.toString(),
        first['state']?.toString(),
        first['country']?.toString(),
      ].where((s) => s != null && s.isNotEmpty).cast<String>().toList();
      if (parts.isNotEmpty) {
        locSummary = parts.join(', ');
      }
    }

    List<CriterionEvaluation> parseCrits(String key) =>
        (json[key] as List<dynamic>? ?? [])
            .map((e) => CriterionEvaluation.fromJson(e as Map<String, dynamic>))
            .toList();

    return TrialMatchResult(
      nctId: json['nct_id'] as String? ?? '',
      title: json['title'] as String? ?? '',
      recruitmentStatus: json['recruitment_status'] as String? ?? 'UNKNOWN',
      phase: json['phase'] as String?,
      studyType: json['study_type'] as String?,
      conditions: (json['conditions'] as List<dynamic>? ?? [])
          .map((e) => e.toString())
          .toList(),
      locationsText: locSummary,
      registryUpdatedAt: json['registry_updated_at'] as String?,
      sourceUrl: json['source_url'] as String? ?? '',
      rankPosition: json['rank_position'] as int? ?? 0,
      relevanceScore: (json['relevance_score'] as num? ?? 0).toDouble(),
      eligibilityStatus: json['eligibility_status'] as String? ?? 'Needs review',
      matchedCriteria: parseCrits('matched_criteria'),
      failedCriteria: parseCrits('failed_criteria'),
      unknownCriteria: parseCrits('unknown_criteria'),
      reviewCriteria: parseCrits('review_criteria'),
      explanation: json['explanation'] as String? ?? '',
    );
  }
}

class TrialMatchResponse {
  const TrialMatchResponse({
    required this.matchId,
    required this.patientId,
    required this.status,
    required this.retrievedStudiesCount,
    required this.potentiallyEligibleCount,
    required this.needsReviewCount,
    required this.notEligibleCount,
    required this.results,
    required this.trace,
  });

  final String matchId;
  final String patientId;
  final String status;
  final int retrievedStudiesCount;
  final int potentiallyEligibleCount;
  final int needsReviewCount;
  final int notEligibleCount;
  final List<TrialMatchResult> results;
  final List<WorkflowTraceEvent> trace;

  factory TrialMatchResponse.fromJson(Map<String, dynamic> json) {
    return TrialMatchResponse(
      matchId: json['match_id'] as String? ?? '',
      patientId: json['patient_id'] as String? ?? '',
      status: json['status'] as String? ?? 'queued',
      retrievedStudiesCount: json['retrieved_studies_count'] as int? ?? 0,
      potentiallyEligibleCount: json['potentially_eligible_count'] as int? ?? 0,
      needsReviewCount: json['needs_review_count'] as int? ?? 0,
      notEligibleCount: json['not_eligible_count'] as int? ?? 0,
      results: (json['results'] as List<dynamic>? ?? [])
          .map((e) => TrialMatchResult.fromJson(e as Map<String, dynamic>))
          .toList(),
      trace: (json['trace'] as List<dynamic>? ?? [])
          .map((e) => WorkflowTraceEvent.fromJson(e as Map<String, dynamic>))
          .toList(),
    );
  }
}
