type FileBridge = {
  postMessage(message: unknown): void
  postMessageWithAdditionalObjects(message: string, files: File[]): void
  addEventListener(type: 'message', handler: (event: MessageEvent) => void): void
  removeEventListener(type: 'message', handler: (event: MessageEvent) => void): void
}

export function browseOutputFolder(path: string): Promise<{shown: boolean; selected: string}> {
  const host = (window as Window & {chrome?: {webview?: FileBridge}}).chrome?.webview
  if (!host?.postMessage) return Promise.resolve({shown:false, selected:''})
  const request = crypto.randomUUID()
  return new Promise(resolve => {
    const finish = (shown = false, selected = '') => {
      clearTimeout(timer)
      host.removeEventListener('message', receive)
      resolve({shown, selected})
    }
    const receive = ({data}: MessageEvent) => {
      if (data?.request !== request) return
      if (data.started === true) clearTimeout(timer)
      else finish(data.shown === true, typeof data.selected === 'string' ? data.selected : '')
    }
    const timer = setTimeout(finish, 2000)
    host.addEventListener('message', receive)
    try { host.postMessage({action:'browse-output-folder', request, path}) }
    catch { finish() }
  })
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
