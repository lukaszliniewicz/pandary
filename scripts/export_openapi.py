import argparse
import json
from pathlib import Path

from pandary.main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate or verify the shared API contract")
    parser.add_argument("--check", action="store_true", help="Compare without writing the contract")
    arguments = parser.parse_args()
    repository_root = Path(__file__).resolve().parent.parent
    output = repository_root / "packages" / "contracts" / "openapi.json"
    serialized = json.dumps(
        create_app().openapi(),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    serialized += "\n"
    if arguments.check:
        if not output.exists() or output.read_text(encoding="utf-8") != serialized:
            raise SystemExit(
                "OpenAPI differs; regenerate and review packages/contracts/openapi.json"
            )
        print("OpenAPI contract is current.")
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(serialized, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
