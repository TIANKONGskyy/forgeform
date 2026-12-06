"""Every local Agent route must check the separate Agent credential."""
import ast
from pathlib import Path


def test_all_agent_routes_require_authorization():
    tree = ast.parse((Path(__file__).resolve().parents[1] / 'app.py').read_text(encoding='utf-8'))
    routes = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if (isinstance(decorator, ast.Call) and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                    and decorator.args[0].value.startswith('/agent/')):
                routes.append((decorator.args[0].value, node))
    assert routes
    for path, node in routes:
        assert any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                   and isinstance(call.func.value, ast.Name)
                   and call.func.value.id == '_agent_auth' and call.func.attr == 'require'
                   for call in ast.walk(node)), path
