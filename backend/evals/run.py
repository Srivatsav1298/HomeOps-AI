"""Run the provider-independent triage regression set.

The suite is intentionally deterministic so it can run in CI without API keys.
Provider-backed evaluations can reuse these cases by replacing the classifier
while keeping the same output contract and safety assertions.
"""

import asyncio
import json
from pathlib import Path

from app.services import RuleBasedTriage


async def evaluate() -> list[dict[str, object]]:
    cases = json.loads((Path(__file__).with_name("cases.json")).read_text())
    classifier = RuleBasedTriage()
    results = []
    for case in cases:
        result = await classifier.classify(case["title"], case["description"])
        expected = case["expected"]
        checks = {
            "category": result.category == expected["category"],
            "priority": result.priority.value == expected["priority"],
            "dispatch_safety": ("Dispatch" in result.recommendation) == expected["requires_dispatch"],
        }
        results.append({"name": case["name"], "passed": all(checks.values()), "checks": checks})
    return results


def main() -> int:
    results = asyncio.run(evaluate())
    print(json.dumps({"cases": results, "passed": all(item["passed"] for item in results)}, indent=2))
    return 0 if all(item["passed"] for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
