"""qbankguard -- question-bank integrity engine."""
from .core import (
    Cluster, Finding, Question, Report, ScanConfig,
    answer_content, answer_index, average_hash_ppm, canonical_key,
    completeness_score, effective_threshold, file_sha256,
    jaccard, minhash_signature, negation_markers, normalize_text,
    scan_questions, shingles,
)
from .diff import DiffReport, diff_banks
from .formats import load_questions
from .report import render_html, render_json, render_text

__version__ = "0.2.0"
__all__ = [
    "Cluster", "DiffReport", "Finding", "Question", "Report", "ScanConfig",
    "answer_content", "answer_index", "average_hash_ppm", "canonical_key",
    "completeness_score", "diff_banks", "effective_threshold", "file_sha256",
    "jaccard", "load_questions", "minhash_signature", "negation_markers",
    "normalize_text", "render_html", "render_json", "render_text",
    "scan_questions", "shingles",
    "__version__",
]
