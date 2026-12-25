"""Confere o HTML de cada tela por perfil: nenhum helper faltando, nenhum script sem carimbo."""
import re, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
c = app.create_app().test_client()
h = c.get('/').get_data(as_text=True)
# 1. todo script com ?v=
falta = re.findall(r'src="(/static/js/[\w.-]+\.js)"', h)
print('scripts sem carimbo:', falta or 'nenhum')
# 2. ordem dos scripts
ordem = re.findall(r'/static/js/([\w.-]+\.js)\?v=', h)
print('ordem:', ordem)
# 3. helpers exportados pelo core
core = open('static/js/core.js', encoding='utf-8').read()
exp = re.search(r'global\.ITL = \{(.*?)\};', core, re.S).group(1)
nomes = set(re.findall(r'[A-Za-z_]\w*', exp))
falhas = []
for arq in sorted(os.listdir('static/js')):
    if not arq.startswith('screens-'): continue
    src = open('static/js/' + arq, encoding='utf-8').read()
    m = re.search(r'= window\.ITL;', src, re.S)
    if not m: continue
    bloco = src[:m.start()]; bloco = bloco[bloco.rindex('const {'):]
    dentro = bloco[len('const {'):].split('}')[0]
    pedidos = [x.strip() for x in dentro.replace('\n',' ').split(',') if x.strip()]
    f = [p for p in pedidos if p not in nomes]
    if f: falhas.append((arq, f))
print('imports quebrados:', falhas or 'nenhum')
# 4. telas duplicadas
reg = {}
dup = []
for arq in sorted(os.listdir('static/js')):
    if not arq.startswith('screens-'): continue
    src = open('static/js/' + arq, encoding='utf-8').read()
    for nome in re.findall(r"registerScreen\('([\w-]+)'", src):
        if nome in reg: dup.append((nome, reg[nome], arq))
        reg[nome] = arq
print('telas duplicadas:', dup or 'nenhuma')
print('total de telas registradas:', len(reg))
