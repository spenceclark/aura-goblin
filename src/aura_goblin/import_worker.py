"""Single-use child. Only JSON and UTF-8 bytes cross the process boundary."""

import json
import sys

from .worker_limits import restrict


def main() -> None:
    restrict(sys.argv[1])
    from .codec import MAX_PASTE, encode
    from .diagnostics import diagnose_document
    from .document import inspect
    from .serialization import AuraError, serialize

    try:
        paste = sys.stdin.buffer.read(MAX_PASTE + 1).decode("utf-8")
        doc = inspect(paste)
        report = diagnose_document(doc)
        normalized = None
        if report.editable:
            # Keep large imported labels and unusually large tables out of the API.
            limit = 32 * 1024 * (4 if report.displays > 1 else 1)
            if len(serialize(doc.original)) > limit:
                raise AuraError(
                    f"This export exceeds the {limit // 1024} KiB editable display limit."
                )
            normalized = encode(doc.original)
            if len(normalized) > 65536:
                raise AuraError("This group's import string is too long to edit.")
        payload = {"report": report.model_dump(), "normalized": normalized}
    except AuraError as exc:
        payload = {"error": str(exc)}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode())


if __name__ == "__main__":
    main()
