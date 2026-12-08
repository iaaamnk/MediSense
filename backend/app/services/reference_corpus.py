"""Approved, versioned synthetic medical-reference passages for educational RAG."""

REFERENCE_CORPUS_VERSION = "ref-v1.0.0"

MEDICAL_REFERENCE_PASSAGES: list[dict[str, str]] = [
    {
        "document_id": "ref-glycemic-01",
        "section": "glycemic_markers",
        "locator": "ref-section-1",
        "content": (
            "Educational Reference (Glycemic Markers): Hemoglobin A1c reflects average glycemic "
            "exposure over roughly 2 to 3 months. Laboratory-provided reference intervals "
            "commonly list non-diabetic ranges around 4.0% to 5.6%, while values of 5.7% to 6.4% "
            "or >= 6.5% are flagged for clinician review in context of fasting glucose and "
            "repeat testing. Always confirm units (%) and assay notes."
        ),
    },
    {
        "document_id": "ref-lipids-01",
        "section": "lipid_panel",
        "locator": "ref-section-2",
        "content": (
            "Educational Reference (Lipid Panel): Fasting lipid panels report total cholesterol, "
            "LDL cholesterol, HDL cholesterol, and triglycerides in mg/dL or mmol/L. "
            "Interpretation depends on cardiovascular risk profile, fasting status, and prior "
            "trend. Do not convert units silently when comparing across laboratories."
        ),
    },
    {
        "document_id": "ref-vitals-01",
        "section": "blood_pressure",
        "locator": "ref-section-3",
        "content": (
            "Educational Reference (Blood Pressure): Single-visit systolic or diastolic blood "
            "pressure measurements (mmHg) can vary with cuff size, rest period, and measurement "
            "context. Trends across multiple visits and home logs should be reviewed by a "
            "qualified clinician before any clinical decision."
        ),
    },
    {
        "document_id": "ref-renal-01",
        "section": "electrolytes_renal",
        "locator": "ref-section-4",
        "content": (
            "Educational Reference (Electrolytes & Renal): Serum potassium (mEq/L or mmol/L) and "
            "creatinine (mg/dL) require careful attention to specimen hemolysis, hydration, and "
            "date of collection. Ambiguous or missing collection dates should be flagged for "
            "human verification."
        ),
    },
]
