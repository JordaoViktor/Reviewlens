// Context fixture: eval(x) appears only in a comment and should not be parsed as code.
export function safeRender(container: HTMLElement, text: string): void {
  container.textContent = text;
}
