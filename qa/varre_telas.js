// varre cada tela do menu e diz o que apareceu, com os erros de JS
(async () => {
  const erros = [];
  window.addEventListener('error', e => erros.push(e.message));
  const telas = Object.keys(ITL.SCREENS).filter(k => !k.startsWith('__'));
  const out = {};
  for (const t of telas) {
    try {
      await ITL.navigate(t, {}, true);
      await new Promise(r => setTimeout(r, 900));
      const v = document.getElementById('view');
      const h = (v.querySelector('h1') || {}).innerText || '';
      const txt = v.innerText || '';
      out[t] = txt.includes('Não foi possível abrir')
        ? 'ERRO: ' + txt.replace(/\n+/g, ' ').slice(0, 100)
        : (h || '(sem titulo)');
    } catch (e) { out[t] = 'EXCECAO: ' + e.message; }
  }
  window.__VARREDURA = { out, erros };
  return 'ok';
})()
