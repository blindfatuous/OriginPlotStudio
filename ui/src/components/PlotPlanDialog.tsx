import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { ArrowDown, ArrowUp, CircleAlert, LoaderCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api, type Dataset, type GroupPreview, type PlotPlan } from '@/studio'

const PlotPreview = lazy(() => import('./PlotPreview'))

type Props = {
  dark: boolean
  rows: Dataset[]
  modeNames: Record<string, string>
  graph: string | null
  busy: boolean
  chooseGraph: (name: string) => Promise<unknown>
  start: (ids: string[], revision: number) => Promise<boolean>
  close: () => void
}
const messageOf = (error: unknown) => error instanceof Error ? error.message : String(error)

export function PlotPlanDialog({dark, rows, modeNames, graph, busy, chooseGraph, start, close}: Props) {
  const [order, setOrder] = useState(rows.map(row => row.id))
  const [plan, setPlan] = useState<PlotPlan | null>(null)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(true)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    setChecking(true)
    setError('')
    setPlan(null)
    const client = api()
    const timer = setTimeout(async () => {
      try {
        if (!client) throw new Error('请在桌面工作台中执行绘图。')
        const reply = await client.plot_plan(order)
        if (!active) return
        if (!reply.ok) throw new Error(reply.error)
        setPlan(reply)
      } catch (reason) {
        if (active) setError(messageOf(reason))
      } finally {
        if (active) setChecking(false)
      }
    }, 150)
    return () => { active = false; clearTimeout(timer) }
  }, [order, graph, attempt])

  const byId = new Map(rows.map(row => [row.id, row]))
  function reorder(next: string[]) {
    setChecking(true)
    setOrder(next)
  }
  function move(index: number, step: number) {
    setChecking(true)
    setOrder(previous => {
      const next = previous.slice()
      const target = index + step
      const moved = next[index]
      next[index] = next[target]
      next[target] = moved
      return next
    })
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) close() }}>
    <DialogContent className="plot-plan">
      <DialogHeader>
        <DialogTitle>确认绘图方案</DialogTitle>
        <DialogDescription>检查 {order.length} 项数据和曲线顺序。{rows.some(row=>row.mode==='xrd') && 'XRD 按列表从下往上堆叠。'}</DialogDescription>
      </DialogHeader>
      <div className="plot-plan-body">
        {order.length > 1 && <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" disabled={busy} onClick={() => reorder([...order].sort((a,b) => {
            const key = (id:string) => {
              const row = byId.get(id)!
              return [row.sample_label || row.source_folder, row.name, row.sheet].join(' ')
            }
            return key(a).localeCompare(key(b), 'zh-CN', {numeric:true})
          }))}>按样品名排序</Button>
          <Button variant="outline" size="sm" disabled={busy} onClick={() => reorder([...order].reverse())}>倒序</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={() => reorder(rows.map(row=>row.id))}>恢复初始顺序</Button>
        </div>}
        <ol className="plot-order" aria-label="绘图曲线顺序">
          {order.map((id, index) => {
            const row = byId.get(id)
            if (!row) return null
            const name = [row.sample_label || row.source_folder, row.name, row.sheet].filter(Boolean).join(' / ')
            return <li key={id}>
              <span title={row.path}>{index + 1}. {name}<small>{modeNames[row.mode] || '待确认类型'}</small></span>
              <Button size="icon-sm" variant="ghost" aria-label={name + ' 上移'} disabled={!index || busy} onClick={() => move(index, -1)}><ArrowUp size={15}/></Button>
              <Button size="icon-sm" variant="ghost" aria-label={name + ' 下移'} disabled={index + 1 === order.length || busy} onClick={() => move(index, 1)}><ArrowDown size={15}/></Button>
            </li>
          })}
        </ol>
        {checking && <p role="status" className="plan-progress"><LoaderCircle size={15} className="animate-spin"/>正在核对数据与模板…</p>}
        {error && <div className="status-error" role="alert"><CircleAlert size={16}/><span>{error}</span>
          <Button size="sm" variant="ghost" onClick={() => setAttempt(previous => previous + 1)}>重试</Button></div>}
        {plan && <div className="plan-review">
          <p>外观模板 · {plan.template || '内置模板'}{plan.graph && ' / '+plan.graph}</p>
          {plan.graphs.length > 1 && <label className="graph-select">自选图页
            <select aria-label="自选图页" value={plan.graph} disabled={busy}
              onChange={event => {setChecking(true);void chooseGraph(event.target.value).finally(() => setAttempt(v => v + 1))}}>
              <option value="" disabled>请选择图页</option>
              {plan.graphs.map(name => <option key={name}>{name}</option>)}
            </select>
          </label>}
          {plan.groups.map(group => <div className="plan-group" key={group.mode}>
            <strong>{group.name} · {group.count} 条曲线</strong>
            <small>{group.axes[0]} × {group.axes[1]}</small>
            <p title={group.labels.join('、')}>{group.labels.join('、')}</p>
            {!plan.unresolved.length && <GroupReview ids={order} revision={plan.revision} mode={group.mode} dark={dark}/>}
          </div>)}
          {plan.unresolved.length > 0 && <ul className="plan-issues" role="alert">
            {plan.unresolved.map((issue, index) => <li key={index}>{issue}</li>)}
          </ul>}
        </div>}
      </div>
      <div className="dialog-actions">
        <Button variant="outline" onClick={close} disabled={busy}>返回</Button>
        <Button disabled={busy || checking || !plan?.groups.length || !!plan.unresolved.length}
          onClick={async () => { if (plan && await start(order, plan.revision)) close() }}>开始绘制</Button>
      </div>
    </DialogContent>
  </Dialog>
}

function GroupReview({ids, revision, mode, dark}: {ids:string[]; revision:number; mode:string; dark:boolean}) {
  const [open,setOpen] = useState(false)
  const [viewport,setViewport] = useState<[number,number]|null>(null)
  const [data,setData] = useState<GroupPreview | null>(null)
  const [error,setError] = useState('')
  const [loading,setLoading] = useState(false)
  const [saving,setSaving] = useState(false)
  const [notice,setNotice] = useState('')
  useEffect(()=>{
    if (!open) return
    let active=true
    setLoading(true)
    setError('')
    api()!.preview_group(ids,revision,mode,viewport).then(reply=>{
      if (!active) return
      if (reply.ok) setData(reply)
      else setError(reply.error)
    }).catch(reason=>{if(active)setError(messageOf(reason))}).finally(()=>{if(active)setLoading(false)})
    return ()=>{active=false}
  },[open,ids,revision,mode,viewport])
  const traces=useMemo(()=>data?[data.series,...(data.series.traces||[])].map((trace,index)=>{
    const [first,last]=data.ranges[index]
    return {name:(trace.name||mode)+(first && last?' · 原始行 '+first+'–'+last:''),
      points:trace.x.map((x,i)=>[x,trace.y[i]] as const),color:trace.color,total:trace.total,
      kind:mode==='rate'?'scatter' as const:'line' as const}
  }):[],[data,mode])
  async function save(){
    setSaving(true)
    setNotice('')
    try {
      const reply=await api()!.export_group(ids,revision,mode)
      if (!reply.ok) throw new Error(reply.error)
      const anchor=document.createElement('a')
      anchor.href=URL.createObjectURL(new Blob([reply.csv],{type:'text/csv;charset=utf-8'}))
      anchor.download=mode+'-绘图坐标.csv'
      anchor.click()
      setTimeout(()=>URL.revokeObjectURL(anchor.href),10000)
      setNotice('已提交保存完整坐标，不受预览缩放影响。')
    } catch(reason){ setNotice(messageOf(reason)) }
    finally {setSaving(false)}
  }
  return <div className="min-w-0">
    <div className="flex flex-wrap gap-2 py-1">
      <Button size="sm" variant="outline" aria-expanded={open} onClick={()=>{setViewport(null);setOpen(!open)}}>{open?'收起预览':'预览整组曲线'}</Button>
      <Button size="sm" variant="ghost" disabled={saving} onClick={save}>{saving?'正在导出…':'导出绘图坐标 CSV'}</Button>
    </div>
    {notice && <p role="status">{notice}</p>}
    {open && <div><Suspense fallback={<p>正在加载预览…</p>}>
      <PlotPreview className="group-review-chart" revealOnMount series={traces} xLabel={data?.series.x_title} yLabel={data?.series.y_title} dark={dark}
        state={loading?'loading':error?'error':'idle'} error={error} onViewport={setViewport}/>
      <p>预览显示处理后的坐标，最终排版以 Origin 为准。{mode==='xrd' && 'Y 已含堆叠偏移，CSV 单列记录偏移量。'}</p>
    </Suspense></div>}
  </div>
}
