"""Run an assessment in a bounded child process; credentials arrive over stdin."""
import json
import sys
from .forest import induce, evaluate


def main():
    try:
        request = json.load(sys.stdin)
        config = request.pop("config")
        trees = induce(request["columns"], request["rows"], config, request["source"])
        config.clear()
        result = evaluate(request["columns"], request["rows"], trees, request.get("existing", []), request.get("reference"))
        json.dump({"result": result}, sys.stdout, allow_nan=False)
    except Exception as exc:
        # Do not forward provider bodies, tracebacks or generated source text.
        message = str(exc) if isinstance(exc, ValueError) else "Assessment failed while executing the generated tree. Check the model output or try a different model."
        json.dump({"error": message[:300]}, sys.stdout)
        sys.exit(1)


if __name__ == "__main__":
    main()
