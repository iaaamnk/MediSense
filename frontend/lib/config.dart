class AppConfig {
  static const String defaultApiBaseUrl = String.fromEnvironment(
    'API_BASE_URL',
    defaultValue: 'https://medisense-1-dnbo.onrender.com',
  );

  static const String clinicalDisclaimer =
      'MediSense AI is an educational and research-oriented clinical-information '
      'support prototype using synthetic/de-identified data. It does not diagnose, '
      'prescribe, triage emergencies, or replace a qualified healthcare professional.';
}
