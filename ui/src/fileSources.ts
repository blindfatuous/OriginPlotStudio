type FileBridge = {
  postMessageWithAdditionalObjects(message: string, files: File[]): void
  addEventListener(type: 'message', handler: (event: MessageEvent) => void): void
  removeEventListener(type: 'message', handler: (event: MessageEvent) => void): void
}

/** File objects from both the picker and Explorer drops carry native handles in WebView2. */
export async function fileSources(files: File[]): Promise<string[]> {
  const fallback = files.map(file => file.webkitRelativePath || file.name)
  const host = (window as Window & {chrome?: {webview?: FileBridge}}).chrome?.webview
  if (!host?.postMessageWithAdditionalObjects) return fallback
  const request = 'file-sources/' + crypto.randomUUID()
  return new Promise(resolve => {
    const finish = (paths: string[]) => {
      clearTimeout(timer)
      host.removeEventListener('message', receive)
      resolve(paths)
    }
    const receive = ({data}: MessageEvent) => {
      if (data?.request !== request) return
      const paths: unknown[] = Array.isArray(data.paths) ? data.paths : []
      finish(files.map((file, i) => {
        const path = paths[i]
        return typeof path === 'string' && path.split(/[\\/]/).at(-1) === file.name ? path : fallback[i]
      }))
    }
    const timer = setTimeout(() => finish(fallback), 2000)
    host.addEventListener('message', receive)
    try {
      host.postMessageWithAdditionalObjects(request, files)
    } catch {
      finish(fallback)
    }
  })
}
