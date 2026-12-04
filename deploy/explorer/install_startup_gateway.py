import ast
import sys
from pathlib import Path

target = (
    Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/opt/safelens/deploy/explorer/gateway.py")
)
template = Path(__file__).with_name("gateway.py")
source = target.read_text()
if '@app.post("/api/deployment/start")' in source:
    print("Async startup endpoint already installed")
else:
    reference = template.read_text()
    app = next(n for n in ast.parse(reference).body if getattr(n, "name", None) == "create_gateway")
    method = next(n for n in app.body if getattr(n, "name", None) == "start_deployment")
    start = min([method.lineno] + [d.lineno for d in method.decorator_list])
    block = "".join(reference.splitlines(keepends=True)[start - 1 : method.end_lineno])
    anchor = '    @app.get("/api/deployment")\n'
    if source.count(anchor) != 1:
        raise SystemExit("Unknown gateway version; unchanged")
    result = source.replace(anchor, block + "\n\n" + anchor, 1)
    compile(result, str(target), "exec")
    backup = target.with_name("gateway.py.before-async-startup")
    if not backup.exists():
        backup.write_text(source)
    target.write_text(result)
    print("Async startup installed; restart frontend")
