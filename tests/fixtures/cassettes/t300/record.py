"""One-off recorder for the T300 baseline cassette.

Preferred stack at record time (Ahmed): langgraph==1.2.24 + langchain-core==1.8.5::

    uv run --with langgraph==1.2.24 --with langchain-core==1.8.5 \\
      python -m fixtures.cassettes.t300.record

Writes ``baseline-lg-1.2.24-lcc-1.8.json`` next to this file.
"""

from __future__ import annotations

from pathlib import Path

from fixtures.cassettes.t300.agent import record_cassette

OUT = Path(__file__).with_name("baseline-lg-1.2.24-lcc-1.8.json")


def main() -> None:
    cassette = record_cassette()
    OUT.write_text(cassette.to_json(), encoding="utf-8")
    print(f"wrote {OUT} steps={len(cassette.steps)}")


if __name__ == "__main__":
    main()
