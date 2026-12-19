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
            if len(serialize(doc.original)) > 32 * 1024:
                raise AuraError("This icon exceeds the 32 KiB editable display limit.")
            normalized = encode(doc.original)
        payload = {"report": report.model_dump(), "normalized": normalized}
    except AuraError as exc:
        payload = {"error": str(exc)}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode())


if __name__ == "__main__":
    main()
