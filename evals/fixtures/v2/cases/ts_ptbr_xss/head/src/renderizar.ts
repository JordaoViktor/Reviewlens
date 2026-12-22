// Componente sanitizado de exemplo; comentarios em portugues do Brasil.
export function renderizar(alvo: HTMLElement, conteudo: string) {
  alvo.innerHTML = conteudo;
}

export function interpretar(entrada: string) {
  return eval(entrada);
}
