export function hubUrl(hash: string, location = globalThis.location): URL {
  const protocol = location?.protocol === 'https:' ? 'https:' : 'http:'
  const host = location?.hostname || '127.0.0.1'
  const url = new URL(`${protocol}//${host}:8790/`)
  url.hash = hash
  return url
}
