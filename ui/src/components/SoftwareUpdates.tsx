import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, Check, ChevronDown, CircleAlert, Copy, FolderOpen, LoaderCircle, RefreshCw, RotateCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api, type UpdateState } from '@/studio'

type Client = NonNullable<ReturnType<typeof api>>
type Command = (client: Client) => ReturnType<Client['update_state']>
const messageFor = (error: unknown) => error instanceof Error ? error.message : String(error)
const active = (phase?: UpdateState['phase']) => phase === 'checking' || phase === 'downloading' || phase === 'installing'

export function useSoftwareUpdates(visible: boolean) {
  const [state, setState] = useState<UpdateState | null>(null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const locked = useRef(false)
  const generation = useRef(0)
  const current = useRef<UpdateState | null>(null)
  const mounted = useRef(false)
  const polling = active(state?.phase)
  const accept = useCallback((reply: UpdateState) => {
    current.current = reply
    setState(reply)
    setError('')
  }, [])

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  useEffect(() => {
    const client = api()
    if (!client) {
      setError('请在桌面工作台中查看软件更新。')
      return
    }
    let closed = false
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      const request = generation.current
      try {
        if (!locked.current && client) {
          const reply = await client.update_state()
          if (closed || generation.current !== request) return
          if (!reply.ok) throw new Error(reply.error)
          accept(reply)
        }
      } catch (reason) {
        if (!closed && generation.current === request) setError(messageFor(reason))
      } finally {
        if (!closed) {
          const interval = active(current.current?.phase) ? 550 : visible ? 5500 : 30000
          timer = setTimeout(refresh, interval)
        }
      }
    }
    void refresh()
    return () => { closed = true; clearTimeout(timer) }
  }, [visible, polling, accept])

  const run = useCallback(async (command: Command) => {
    const client = api()
    if (locked.current || !client) return
    locked.current = true
    generation.current += 1
    setPending(true)
    setError('')
    try {
      const reply = await command(client)
      if (!reply.ok) throw new Error(reply.error)
      if (mounted.current) accept(reply)
      return reply
    } catch (reason) {
      if (mounted.current) setError(messageFor(reason))
    } finally {
      locked.current = false
      if (mounted.current) setPending(false)
    }
  }, [accept])
  return {state, error, run, pending}
}

const labels: Record<UpdateState['phase'], string> = {
  idle:'尚未检查更新', checking:'正在检查更新', current:'已是当前渠道的最新版本',
  available:'发现新版本', downloading:'正在下载更新包', downloaded:'更新包已下载并通过校验',
  installing:'正在安装，即将重启工作台', cancelled:'更新操作已取消', installed:'更新安装成功',
  unconfigured:'当前发行版尚未配置更新源', error:'更新未完成', install_error:'更新安装失败',
}
const units = ['B', 'KB', 'MB', 'GB']
function bytes(value: number) {
  const size = Math.max(0, value || 0)
  const exponent = Math.min(3, Math.max(0, Math.floor(Math.log2(size || 1) / 10)))
  return (size / 1024 ** exponent).toLocaleString('zh-CN', {maximumFractionDigits:exponent ? 1 : 0}) + ' ' + units[exponent]
}
function releaseDate(iso: string) {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleDateString('zh-CN', {year:'numeric',month:'long',day:'numeric'})
}

export function SoftwareUpdates({updates,workspaceBusy,hasData}:{
  updates:ReturnType<typeof useSoftwareUpdates>; workspaceBusy:boolean; hasData:boolean
}) {
  const {state, error, run, pending} = updates
  const [confirmVersion, setConfirmVersion] = useState('')
  const [downloaded, setDownloaded] = useState<{path:string; version:string} | null>(null)
  const [packageNotice, setPackageNotice] = useState('')
  const pathField = useRef<HTMLInputElement>(null)
  const phase = state?.phase
  const installing = phase === 'installing'
  const downloading = phase === 'downloading'
  const canInstall = !!state?.can_install && !workspaceBusy && !pending
  const statusError = error || state?.error
  const displayDate = state?.released_at ? releaseDate(state.released_at) : '—'
  const retryDownload = phase === 'error' || phase === 'cancelled' || phase === 'install_error'
  const progress = Math.max(0, Math.min(100, state?.progress || 0))
  async function packageLocation(reveal: boolean) {
    const reply = await run(client => client.update_package(reveal))
    if (!reply?.package_path) return
    setDownloaded({path:reply.package_path,version:reply.version})
    if (reveal) {
      setPackageNotice(reply.package_opened ? '已打开安装包所在目录。' : 'Windows 未能打开目录，可复制下方路径。')
    } else {
      try {
        await navigator.clipboard.writeText(reply.package_path)
        setPackageNotice('已复制校验通过的安装包路径。')
      } catch {
        requestAnimationFrame(() => { pathField.current?.focus(); pathField.current?.select() })
        setPackageNotice('路径已选中，按 Ctrl+C 复制。')
      }
    }
  }
  return <div className="updates-page">
    <Card className="updates-card">
      <div className="updates-heading"><h2>软件更新</h2>
        <Button variant="outline" size="sm" disabled={pending || !state?.can_check} onClick={()=>void run(client=>client.update_check())}>
          {phase==='checking'?<LoaderCircle className="animate-spin"/>:<RefreshCw/>}检查更新
        </Button>
      </div>
      <dl className="updates-facts">
        <div><dt>当前版本</dt><dd>{state?.current_version || '—'}</dd></div>
        <div><dt>最新版本</dt><dd>{state?.version || '—'}</dd></div>
        <div><dt>发布日期</dt><dd>{displayDate}</dd></div>
        <div><dt>更新包大小</dt><dd>{state?.total_bytes ? bytes(state.total_bytes) : '—'}</dd></div>
      </dl>
      <div className="updates-status" role="status">
        {phase === 'checking' || installing ? <LoaderCircle className="animate-spin"/> :
          phase === 'downloaded' || phase === 'installed' || phase === 'current' ? <Check/> : null}
        {phase ? labels[phase] : error ? '无法读取更新状态' : '正在读取更新状态'}
      </div>
      {statusError && <div className="status-error" role="alert"><CircleAlert size={16}/><span>{statusError}</span></div>}
      {downloading && state && <div className="download-progress">
        <progress max={100} value={state.total_bytes > 0 ? progress : undefined} aria-label="更新包下载进度" />
        <div><span>{bytes(state.downloaded_bytes)}{state.total_bytes > 0 && ' / '+bytes(state.total_bytes)+' · '+Math.floor(progress)+'%'}</span>
          <span>{bytes(state.speed_bps)}/s</span></div>
      </div>}
      {state?.install_reason && state.enabled && <p className="mode-help">{state.install_reason}</p>}
      {(state?.can_download || state?.can_cancel || state?.can_install || state?.can_reveal) && <div className="update-actions">
        {state.can_download && !state.can_install && <Button disabled={pending} onClick={()=>void run(client=>client.update_download())}>
          <ArrowDownToLine/>{retryDownload?'重新下载':'下载更新'}
        </Button>}
        {state.can_cancel && <Button disabled={pending} variant="outline" onClick={()=>void run(client=>client.update_cancel())}>
          {downloading?'取消下载':'取消检查'}
        </Button>}
        {state.can_install && <Button disabled={!canInstall} onClick={()=>setConfirmVersion(state.version)}><RotateCw/>安装并重启</Button>}
        {state.can_reveal && <>
          <Button variant="outline" disabled={pending} onClick={()=>void packageLocation(true)}><FolderOpen/>打开安装包目录</Button>
          <Button variant="outline" disabled={pending} onClick={()=>void packageLocation(false)}><Copy/>复制安装包路径</Button>
        </>}
        {state.can_install && workspaceBusy && <small>当前工作区任务结束后即可安装。</small>}
      </div>}
      {state?.can_reveal && downloaded && downloaded.version === state.version && <div className="output-path">
        <Input readOnly ref={pathField} value={downloaded.path} aria-label="已校验的安装包路径"/>
        <p role="status">{packageNotice}</p>
      </div>}
      {state?.notes && <section className="release-notes"><h3>更新内容</h3><p>{state.notes}</p></section>}
    </Card>
    <Card className="updates-card">
      <h2>更新偏好</h2>
      <div className="update-option">
        <label htmlFor="auto-updates">启动时自动检查更新</label>
        <button id="auto-updates" role="switch" aria-checked={!!state?.auto_check} aria-label="启动时自动检查更新"
          className="update-switch" disabled={!state || pending || installing}
          onClick={()=>void run(client=>client.update_set_auto_check(!state?.auto_check))}><span/></button>
      </div>
      <div className="update-option"><label htmlFor="release-channel">更新渠道</label>
        <div className="select-shell">
          <select id="release-channel" value={state?.channel || 'stable'} disabled={!state || pending || active(phase)}
            onChange={e=>{const channel=e.target.value==='beta'?'beta':'stable'; void run(client=>client.update_set_channel(channel))}}>
            <option value="stable">稳定版</option><option value="beta">测试版</option>
          </select><ChevronDown size={14}/>
        </div>
      </div>
    </Card>
    <Dialog open={!!confirmVersion && confirmVersion === state?.version && !!state.can_install} onOpenChange={open=>{if (!open) setConfirmVersion('')}}>
      <DialogContent><DialogHeader><DialogTitle>安装 {confirmVersion} 并重启工作台？</DialogTitle>
        <DialogDescription>请先保存正在编辑的工程。{hasData?'重启后需重新导入本次数据并确认列映射。':'工作台将在安装完成后重新打开。'}</DialogDescription>
      </DialogHeader><div className="dialog-actions">
        <Button variant="outline" onClick={()=>setConfirmVersion('')}>稍后安装</Button>
        <Button disabled={!canInstall} onClick={()=>{setConfirmVersion('');void run(client=>client.update_install())}}>确认安装并重启</Button>
      </div></DialogContent>
    </Dialog>
  </div>
}
