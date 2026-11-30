import json
import requests

PORTS = {8000: "fraud", 8001: "budget", 8002: "investments", 8003: "assistant", 8004: "payments"}


def resolve(spec, node, depth=0):
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        name = node["$ref"].split("/")[-1]
        if depth > 2:
            return name
        return resolve(spec, spec["components"]["schemas"][name], depth + 1)
    if "anyOf" in node:
        return " | ".join(str(resolve(spec, x, depth + 1)) for x in node["anyOf"])
    if node.get("type") == "array":
        return [resolve(spec, node.get("items", {}), depth + 1)]
    if node.get("type") == "object" or "properties" in node:
        req = set(node.get("required", []))
        return {k + ("*" if k in req else ""): resolve(spec, v, depth + 1)
                for k, v in node.get("properties", {}).items()}
    return node.get("type", "any")


lines = []
for port, name in PORTS.items():
    lines.append("=" * 70)
    lines.append(f"{name}  http://127.0.0.1:{port}")
    try:
        spec = requests.get(f"http://127.0.0.1:{port}/openapi.json", timeout=4).json()
    except Exception as e:
        lines.append(f"  NOT REACHABLE ({type(e).__name__})")
        continue
    for path, methods in spec.get("paths", {}).items():
        for method, op in methods.items():
            lines.append(f"  {method.upper()} {path}")
            for p in op.get("parameters", []):
                lines.append(f"     param {p['in']}: {p['name']}{'*' if p.get('required') else ''}")
            body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            if body:
                lines.append("     body: " + json.dumps(resolve(spec, body)))
            ok = op.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {}).get("schema")
            if ok:
                lines.append("     returns: " + json.dumps(resolve(spec, ok))[:600])

open("api_summary.txt", "w", encoding="utf-8").write("\n".join(lines))
print("\n".join(lines))