import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp, CircleAlert, LoaderCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api, type Dataset, type PlotPlan } from '@/studio'

type Props = {
  rows: Dataset[]
  modeNames: Record<string, string>
  graph: string | null
  busy: boolean
  chooseGraph: (name: string) => Promise<unknown>
  start: (ids: string[], revision: number) => Promise<boolean>
  close: () => void
}
const messageOf = (error: unknown) => error instanceof Error ? error.message : String(error)

export function PlotPlanDialog({rows, modeNames, graph, busy, chooseGraph, start, close}: Props) {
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
        <ol className="plot-order" aria-label="绘图曲线顺序">
          {order.map((id, index) => {
            const row = rows.find(item => item.id === id)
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
