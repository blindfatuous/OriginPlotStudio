import { useCallback, useEffect, useState } from 'react'
import { ExternalLink, RefreshCw } from 'lucide-react'
import { Button } from './ui/button'
import { Card } from './ui/card'
import { Input } from './ui/input'
import { api, type OriginStatus } from '../studio'

export function OriginSetup({ busy }: { busy: boolean }) {
  const [status, setStatus] = useState<OriginStatus>()
  const [path, setPath] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const run = useCallback(async (action: 'check' | 'save' | 'launch', value = '') => {
    const client = api()
    if (!client) return
    setPending(true)
    setError('')
    try {
      const reply = await (action === 'launch' ? client.launch_origin() : action === 'save'
        ? client.set_origin_path(value) : client.origin_status())
      if (!reply.ok) throw new Error(reply.error)
      setStatus(reply)
      setPath(reply.manual)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setPending(false)
    }
  }, [])
  useEffect(() => { void run('check') }, [run])
  return <Card className="updates-card">
    <div className="updates-heading flex-wrap gap-2">
      <h2>Origin 安装</h2>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" disabled={pending || busy} onClick={()=>void run('check')}><RefreshCw size={15}/>重新检测</Button>
        <Button variant="outline" size="sm" disabled={pending || busy || !status?.path} onClick={()=>void run('launch')}><ExternalLink size={15}/>启动 Origin</Button>
      </div>
    </div>
    <p className="text-sm" role="status">{pending ? '正在检查 Origin…' : status?.status}</p>
    {!!status?.path && <p className="break-all text-sm text-muted-foreground">{status.source} · {status.path}</p>}
    <form className="flex flex-wrap items-end gap-2" onSubmit={e=>{e.preventDefault();void run('save', path)}}>
      <label className="min-w-56 flex-1 text-sm">
        后备 Origin EXE 路径
        <Input value={path} onChange={e=>setPath(e.target.value)} placeholder="自动检测时可留空" disabled={busy || pending}/>
      </label>
      <Button type="submit" variant="outline" size="sm" disabled={busy || pending || path === (status?.manual ?? '')}>保存路径</Button>
    </form>
    {!!error && <p className="text-sm text-destructive" role="alert">{error}</p>}
  </Card>
}
