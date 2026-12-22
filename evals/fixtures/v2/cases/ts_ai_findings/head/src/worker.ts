export async function fetchAll(urls: string[]) {
  const results: Response[] = [];
  for (const url of urls) {
    results.push(await fetch(url));
  }
  return results;
}

export function parse(raw: string) {
  try {
    return JSON.parse(raw);
  } catch (error) {}
}
