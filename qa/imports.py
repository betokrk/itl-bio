"""Acha Nome usado e não definido em cada módulo (import esquecido)."""
import ast, os, sys, builtins
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
problemas = []
for arq in sorted(os.listdir(BASE)):
    if not arq.endswith(".py"): continue
    caminho = os.path.join(BASE, arq)
    src = open(caminho, encoding="utf-8").read()
    try:
        arvore = ast.parse(src)
    except SyntaxError as e:
        problemas.append((arq, "SINTAXE", str(e))); continue
    definidos = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}
    for n in ast.walk(arvore):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            definidos.add(n.name)
            for a in n.args.args + n.args.kwonlyargs if hasattr(n, "args") else []:
                definidos.add(a.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            definidos.add(n.id)
        elif isinstance(n, ast.arg):
            definidos.add(n.arg)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                definidos.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            definidos.add(n.name)
        elif isinstance(n, ast.comprehension):
            for t in ast.walk(n.target):
                if isinstance(t, ast.Name): definidos.add(t.id)
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for it in n.items:
                if it.optional_vars is not None:
                    for t in ast.walk(it.optional_vars):
                        if isinstance(t, ast.Name): definidos.add(t.id)
        elif isinstance(n, ast.Global):
            for nome in n.names: definidos.add(nome)
    carregados = {}
    for n in ast.walk(arvore):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            carregados.setdefault(n.id, n.lineno)
    for nome, linha in carregados.items():
        if nome not in definidos:
            problemas.append((arq, linha, nome))
if problemas:
    print("NOMES USADOS E NÃO DEFINIDOS (import esquecido ou erro de digitação):")
    for p in problemas:
        print(f"  {p[0]}:{p[1]}  {p[2]}")
else:
    print("nenhum nome sem definição")
print(f"\ntotal: {len(problemas)}")
