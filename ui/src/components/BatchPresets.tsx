import { useCallback, useEffect, useState } from 'react'
import { Button } from './ui/button'
import { Card } from './ui/card'
import { api, type Preset } from '../studio'

export function BatchPresets({ busy, refresh, apply }: {busy: boolean; refresh: number; apply: (id: string) => void}) {
  const [presets, setPresets] = useState<Preset[]>([])
  const [chosen, setChosen] = useState('')
  const [preview, setPreview] = useState<{matching: string[]; issues: string[]} | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const run = useCallback(async (action: 'list' | 'preview' | 'delete', id = '') => {
    const client = api()
    if (!client) return
    setPending(true)
    setError('')
    try {
      if (action === 'preview') {
        const reply = await client.use_preset(id)
        if (!reply.ok) throw new Error(reply.error)
        setPreview(reply)
      } else {
        const reply = await (action === 'list' ? client.list_presets() : client.delete_preset(id))
        if (!reply.ok) throw new Error(reply.error)
        setPresets(reply.presets)
        if (action === 'delete') setChosen('')
        setPreview(null)
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setPending(false)
    }
  }, [])
  useEffect(() => { void run('list') }, [run, refresh])
  return <Card className="updates-card">
    <div className="updates-heading"><h2>批处理预设</h2></div>
    {!presets.length && <p className="text-sm text-muted-foreground">可从一次已完成的绘图记录保存预设。</p>}
    {!!presets.length && <div className="flex flex-wrap items-center gap-2">
      <label>预设 <select className="max-w-60" value={chosen} onChange={e=>{setChosen(e.target.value);setPreview(null)}} disabled={busy || pending}>
        <option value="">选择预设</option>
        {presets.map(p=><option key={p.id} value={p.id}>{p.name} · {p.count} 项</option>)}
      </select></label>
      <Button variant="outline" size="sm" disabled={!chosen || busy || pending} onClick={()=>void run('preview', chosen)}>核对匹配</Button>
      <Button variant="ghost" size="sm" disabled={!chosen || busy || pending} onClick={()=>void run('delete', chosen)}>删除</Button>
    </div>}
    {preview && <div className="text-sm" role="status">
      <p>匹配顺序：{preview.matching.join(' → ') || '没有匹配项'}</p>
      {!!preview.issues.length && <p className="whitespace-pre-line text-destructive">{preview.issues.join('\n')}</p>}
      {!preview.issues.length && <Button size="sm" disabled={busy || pending || !preview.matching.length} onClick={()=>apply(chosen)}>打开绘图方案</Button>}
    </div>}
    {!!error && <p className="text-sm text-destructive" role="alert">{error}</p>}
  </Card>
}
