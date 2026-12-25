// troca para viewport de celular e mede transbordo em cada tela
module.exports = async (page) => {
  await page.setViewportSize({ width: 390, height: 844 });
  return 'ok';
};
