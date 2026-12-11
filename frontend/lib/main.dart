import 'package:flutter/material.dart';

import 'config.dart';
import 'screens/home_screen.dart';
import 'services/medisense_api_client.dart';

void main() {
  final client = MediSenseApiClient(baseUrl: AppConfig.defaultApiBaseUrl);
  runApp(MediSenseApp(apiClient: client));
}

class MediSenseApp extends StatelessWidget {
  const MediSenseApp({super.key, required this.apiClient});

  final MediSenseApiClient apiClient;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'MediSense AI',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF0F766E)),
        scaffoldBackgroundColor: const Color(0xFFF8FAFC),
      ),
      home: HomeScreen(apiClient: apiClient),
    );
  }
}
