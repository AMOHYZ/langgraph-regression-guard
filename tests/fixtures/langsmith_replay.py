# built from the Go struct at 4e502c4, not recorded live.
"""Made-up `langsmith replay --format json` report: one case per status."""

PROJECT_ID = "3f2a9c1e-8b47-4d6a-9e10-2c5b7a8d0f11"

# UUIDv4-style ids; the importer never decodes start_time from a trace id.
FIXED_ID = "a1111111-1111-4111-8111-111111111111"
PASSES_ID = "a2222222-2222-4222-8222-222222222222"
STILL_ID = "a3333333-3333-4333-8333-333333333333"
DIFF_ID = "a4444444-4444-4444-8444-444444444444"
TIMEOUT_ID = "a5555555-5555-4555-8555-555555555555"
SKIP_ID = "a6666666-6666-4666-8666-666666666666"
NOT_RUN_ID = "a7777777-7777-4777-8777-777777777777"

REPORT: dict[str, object] = {
    "project": {"id": PROJECT_ID, "name": "support-prod"},
    "window": {"start": "2026-12-18T00:00:00Z", "end": "2026-12-19T00:00:00Z"},
    "command": ["python", "replay.py"],
    "dry_run": False,
    "verdict": "partially_fixed",
    "summary": {
        "cases": 7,
        "replayed": 6,
        "fixed": 1,
        "passes": 1,
        "still_failing": 1,
        "fails_differently": 1,
        "timed_out": 1,
        "skipped": 1,
    },
    "findings": [
        {
            "finding": 1,
            "run": "tools",
            "error": "TimeoutError",
            "likely_cause": "Timeout",
            "result": {"cases": 1, "replayed": 1, "timed_out": 1},
        }
    ],
    "cases": [
        {
            "trace_id": FIXED_ID,
            "finding": 2,
            "root_name": "agent",
            "original": {
                "failed": True,
                "error": "ValueError: bad city",
                "likely_cause": "BadInput",
            },
            "status": "fixed",
            "exit_code": 0,
            "duration_seconds": 0.12,
            "output_preview": "ok",
            "input_bytes": 24,
        },
        {
            "trace_id": PASSES_ID,
            "finding": 1,
            "root_name": "agent",
            "original": {"failed": False},
            "status": "passes",
            "exit_code": 0,
            "duration_seconds": 0.08,
            "input_bytes": 18,
        },
        {
            "trace_id": STILL_ID,
            "finding": 1,
            "root_name": "agent",
            "original": {
                "failed": True,
                "error": "TimeoutError: lookup",
                "likely_cause": "Timeout",
            },
            "status": "still_failing",
            "exit_code": 1,
            "duration_seconds": 0.4,
            "error": "TimeoutError: lookup",
            "likely_cause": "Timeout",
            "input_bytes": 20,
        },
        {
            "trace_id": DIFF_ID,
            "finding": 3,
            "root_name": "agent",
            "original": {"failed": True, "error": "ValueError: bad city"},
            "status": "fails_differently",
            "exit_code": 1,
            "error": "KeyError: zip",
            "input_bytes": 22,
        },
        {
            "trace_id": TIMEOUT_ID,
            "finding": 1,
            "original": {"failed": True, "error": "TimeoutError: lookup"},
            "status": "timed_out",
            "error": "timed out",
            "likely_cause": "Timeout",
            "input_bytes": 20,
        },
        {
            "trace_id": SKIP_ID,
            "finding": 2,
            "original": {"failed": True, "error": "ValueError: bad city"},
            "status": "skipped",
            "skip_reason": "root run has no inputs",
            "input_bytes": 0,
        },
        {
            "trace_id": NOT_RUN_ID,
            "original": {"failed": True, "error": "RuntimeError: boom"},
            "status": "not_run",
            "input_bytes": 16,
        },
    ],
    "omitted_cases": 2,
    "next": [{"description": "Inspect a production trace that still fails", "command": "echo"}],
}
