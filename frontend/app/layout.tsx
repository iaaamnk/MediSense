import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MediSense AI — Multimodal Clinical Information Support (Synthetic Demo)",
  description:
    "Educational and research-oriented multimodal healthcare information prototype with Hybrid RAG and LangGraph orchestration.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
