import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import {
  Activity, ArrowDown, ArrowDownUp, ArrowUp, ChartNoAxesCombined, Check, ChevronDown, ChevronLeft,
  ChevronRight, CircleAlert, Copy, Database, Download, ExternalLink, FileSpreadsheet, FolderOpen,
  Image, LoaderCircle, Moon, PanelLeft, Search, Settings, SlidersHorizontal, Sun, Trash2, Undo2, Upload, X, ZoomIn,
} from 'lucide-react'
import { Toaster, toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api, initialState, type DataPreview, type Dataset, type ImportIssue, type OutputFolder, type StudioState } from './studio'
import { browseOutputFolder, fileSources } from './fileSources'
import { PlotPlanDialog } from './components/PlotPlanDialog'
import { SoftwareUpdates, useSoftwareUpdates } from './components/SoftwareUpdates'
import { OriginSetup } from './components/OriginSetup'
import { BatchPresets } from './components/BatchPresets'

const PlotPreview = lazy(() => import('./components/PlotPreview'))
const kindNames: Record<string,string> = { cv:'CV', gcd:'GCD', gcd_discharge:'GCD', rate:'倍率', capacitance:'比电容', eis:'EIS', xrd:'XRD' }
const modeHelp: Record<string,string> = {
  cv:'各样品与扫速分别取最后一个完整循环。',
  gcd:'各曲线显示最后一次完整充放电，从 0 s 开始。',
  gcd_discharge:'各曲线仅显示最后一个完整放电段。',
  capacitance:'用表中比电容与电流密度绘制对比。',
  rate:'每圈一个点。新威 NDA 按实测恒流放电汇总，逐圈表格沿用所选容量或比电容单位。',
  eis:'绘制 Nyquist 图与局部放大图。',
  xrd:'各曲线按最大强度归一化后堆叠。',
  custom:'按所选单图层 Origin 工程的 X/Y 列绘制。',
}
const PAGE_SIZE = 8
const RAW_PAGE_SIZE = 30
const basename = (path: string) => path.split(/[\\/]/).at(-1) || path
const formatNumber = new Intl.NumberFormat('zh-CN')
type Section = 'work' | 'data' | 'result' | 'settings'
type SortKey = 'name' | 'kind' | 'points'
type StateReply = { ok:false; error:string } | StudioState
const dataUrl = (file: File) => new Promise<string>((resolve,reject) => {
  const reader = new FileReader()
  reader.onerror = () => reject(new Error('无法读取 '+file.name))
  reader.onload = () => resolve(String(reader.result).split(',')[1])
  reader.readAsDataURL(file)
})

export function App() {
  const [state, setState] = useState(initialState)
  const [section, setSection] = useState<Section>('work')
  const updates = useSoftwareUpdates(section === 'settings')
  const notified = useRef(new Set<string>())
  const [collapsed, setCollapsed] = useState(false)
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))
  const [savingTheme, setSavingTheme] = useState(false)
  const [palette, setPalette] = useState(false)
  const [filter, setFilter] = useState('')
  const [sort, setSort] = useState<{key:SortKey; ascending:boolean}>({key:'name',ascending:true})
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<string[]>([])
  const [details, setDetails] = useState<string | null>(null)
  const [mappingId, setMapping] = useState<string | null>(null)
  const [plotRows, setPlotRows] = useState<Dataset[] | null>(null)
  const [reconnecting, setReconnecting] = useState(false)
  const [showImage, setShowImage] = useState(false)
  const [outputFolder, setOutputFolder] = useState<OutputFolder | null>(null)
  const [loading, setLoading] = useState(false)
  const [importProgress, setImportProgress] = useState('')
  const [presetName, setPresetName] = useState('')
  const [presetRefresh, setPresetRefresh] = useState(0)
  const [dragging, setDragging] = useState(false)
  const [feedback, setFeedback] = useState('')
  const busyRef = useRef(false)
  const filesPicker = useRef<HTMLInputElement>(null)
  const templatePicker = useRef<HTMLInputElement>(null)
  const outputPath = useRef<HTMLInputElement>(null)
  const reduce = useReducedMotion()
  const busy = loading || state.busy

  useEffect(() => {
    const status = updates.state
    if (!status || !['available','installed','install_error'].includes(status.phase)) return
    const key = [status.phase,status.channel,status.version || status.current_version].join('/')
    if (notified.current.has(key)) return
    notified.current.add(key)
    if (section === 'settings') return
    const options = {action:{label:'查看更新', onClick:()=>setSection('settings')}}
    if (status.phase === 'available') toast.info('发现新版本 '+status.version, options)
    else if (status.phase === 'installed') toast.success('已更新至 '+status.current_version, options)
    else toast.error(status.error || '更新安装失败', options)
  }, [updates.state, section])

  const ingestState = useCallback((reply: StateReply) => {
    if (!reply.ok) throw new Error(reply.error)
    setState(reply)
    if (reply.error) setFeedback(reply.error)
    return reply
  }, [])

  const run = useCallback(async (work: () => Promise<StateReply> | undefined, success?: string) => {
    if (busyRef.current) return null
    busyRef.current = true
    setLoading(true)
    setFeedback('')
    try {
      const pending = work()
      if (!pending) throw new Error('请在 Origin 绘图工作台桌面程序中执行此操作。')
      const reply = ingestState(await pending)
      if (success && !reply.error) toast.success(success)
      return reply
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      setFeedback(message)
      toast.error(message)
      return null
    } finally {
      busyRef.current = false
      setLoading(false)
    }
  }, [ingestState])

  const chooseFiles = useCallback(() => filesPicker.current?.click(), [])

  async function toggleTheme() {
    if (savingTheme) return
    const theme = dark ? 'light' : 'dark'
    const client = api()
    if (!client) {
      setDark(theme === 'dark')
      return
    }
    setSavingTheme(true)
    try {
      const reply = await client.set_theme(theme)
      if (!reply.ok) throw new Error(reply.error)
      setDark(reply.theme === 'dark')
    } catch (error) {
      toast.error('未能保存主题设置', { description: error instanceof Error ? error.message : String(error) })
    } finally {
      setSavingTheme(false)
    }
  }

  function showOutput(directory: 'result' | 'root' = 'result') {
    void run(async () => {
      const client = api()
      const reply = await (directory === 'root' ? client?.open_results_directory() : client?.open_output())
      if (!reply) throw new Error('请在桌面程序中打开输出目录。')
      if (!reply.ok) return reply
      const {output_folder, ...updated} = reply
      if (output_folder) {
        setShowImage(false)
        void browseFolder(output_folder, updated.result)
      }
      return updated
    })
  }

  async function browseFolder(folder: OutputFolder, result = state.result) {
    const answer = await browseOutputFolder(folder.path)
    setOutputFolder(answer.shown ? null : folder)
    if (!result || !answer.selected) return
    const selected = answer.selected.toLowerCase()
    if (selected === result.project.toLowerCase()) void run(()=>api()?.open_origin())
    else if (selected === result.image.toLowerCase()) setShowImage(true)
    else if (result.has_record && selected === (folder.path + '\\plot-record.json').toLowerCase()) {
      void exportRecord(result.id)
    }
  }

  async function copyOutputPath() {
    if (!outputFolder) return
    try {
      await navigator.clipboard.writeText(outputFolder.path)
      toast.success('已复制输出目录路径')
    } catch {
      outputPath.current?.focus()
      outputPath.current?.select()
      toast.info('路径已选中，按 Ctrl+C 复制。')
    }
  }

  useEffect(() => {
    const client = api()
    if (!client) return
    let closed = false
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      try {
        const reply = await client!.get_state()
        if (!closed) {
          ingestState(reply)
          setReconnecting(false)
        }
      } catch {
        if (!closed) {
          setReconnecting(true)
          timer = setTimeout(refresh, 1400)
        }
      }
    }
    void refresh()
    return () => { closed = true; clearTimeout(timer) }
  }, [ingestState])

  useEffect(() => {
    if (!state.busy || !state.task?.id) return
    let closed = false
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      try {
        const reply = await api()?.poll()
        if (closed || !reply) return
        const loaded = ingestState(reply)
        setReconnecting(false)
        if (loaded.busy) timer = setTimeout(poll, 500)
        else if (loaded.task?.outcome === 'success' && loaded.result?.preview) {
          toast.success(loaded.status)
          setShowImage(true)
        }
      } catch {
        if (!closed) {
          setReconnecting(true)
          timer = setTimeout(poll, 1400)
        }
      }
    }
    timer = setTimeout(poll, 350)
    return () => { closed = true; clearTimeout(timer) }
  }, [state.busy, state.task?.id, ingestState])

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
  }, [dark])
  function importFiles(files: File[]) {
    if (busy || !files.length) return
    void run(async () => {
      const client = api()
      if (!client) throw new Error('请在桌面程序中导入文件。')
      let latest = await client.get_state()
      const errors: string[] = []
      const sources = await fileSources(files)
      try {
        for (const [index, file] of files.entries()) {
          setImportProgress('正在处理 ' + (index + 1) + '/' + files.length + ' · ' + file.name)
          if (/^(?:[a-z]:[\\/]|\\\\)/i.test(sources[index])) {
            latest = await client.import_native_files([sources[index]])
          } else if (file.size > 40 * 1024 * 1024) {
            errors.push(file.name + ' 无法通过当前窗口读取大文件。可将文件拖到 EXE 图标上导入。')
            continue
          } else {
            latest = await client.import_uploads([{name:file.name,data:await dataUrl(file),source_path:sources[index]}])
          }
          if (latest.error) errors.push(latest.error)
        }
      } finally {
        setImportProgress('')
      }
      if (errors.length) {
        const state = await client.get_state()
        return state.ok ? {...state, error: errors.join('；')} : state
      }
      return latest
    })
  }

  function drop(event: DragEvent<HTMLElement>) {
    event.preventDefault()
    setDragging(false)
    importFiles(Array.from(event.dataTransfer.files))
  }

  function importTemplate(file?: File) {
    if (!file) return
    void run(async () => {
      const client = api()
      if (!client) throw new Error('请在桌面程序中选择模板。')
      if (file.size > 40 * 1024 * 1024) throw new Error('Origin 模板超过 40 MB。')
      return client.import_template(file.name, await dataUrl(file))
    })
  }

  function downloadRows(ids: string[]) {
    void run(async () => {
      const reply = await api()?.export_rows(ids)
      if (!reply) throw new Error('请在桌面程序中导出数据。')
      if (!reply.ok) return reply
      const {csv, ...result} = reply
      const download = URL.createObjectURL(new Blob([csv], {type:'text/csv;charset=utf-8'}))
      const anchor = document.createElement('a')
      anchor.href = download
      anchor.download = '实验数据.csv'
      anchor.click()
      setTimeout(() => URL.revokeObjectURL(download), 1000)
      return result
    }, 'CSV 已交给浏览器保存')
  }

  async function exportRecord(id: string) {
    try {
      const reply = await api()?.export_plot_record(id)
      if (!reply?.ok) throw new Error(reply?.error || '无法读取绘图记录。')
      const url = URL.createObjectURL(new Blob([JSON.stringify(reply.record, null, 2)], {type:'application/json'}))
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = '绘图记录.json'
      anchor.click()
      setTimeout(()=>URL.revokeObjectURL(url), 1000)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    }
  }

  async function savePreset(id: string) {
    try {
      const reply = await api()?.save_preset(id, presetName)
      if (!reply?.ok) throw new Error(reply?.error || '无法保存预设。')
      setPresetName('')
      setPresetRefresh(n=>n+1)
      toast.success('已保存批处理预设')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error))
    }
  }

  async function openRecipe(id: string, replay: boolean) {
    let ordered: string[] = []
    const updated = await run(async () => {
      const client = api()
      const reply = await (replay ? client?.replay_plot(id) : client?.use_preset(id,true))
      if (reply?.ok) ordered = reply.plot_ids
      if (!reply) throw new Error('无法读取绘图方案。')
      return reply
    })
    if (updated && ordered.length) {
      const byId = new Map(updated.rows.map(row=>[row.id,row]))
      setPlotRows(ordered.flatMap(key=>byId.get(key) ?? []))
    }
  }

  const displayed = useMemo(() => {
    const query = filter.trim().toLowerCase()
    return state.rows.filter(row => [row.name,row.path,row.sheet,row.sample_label,kindNames[row.mode] || kindNames[row.kind] || '待确认类型'].join(' ').toLowerCase().includes(query))
      .sort((a,b) => {
        const first = sort.key === 'kind' ? a.mode || a.kind : a[sort.key]
        const second = sort.key === 'kind' ? b.mode || b.kind : b[sort.key]
        const order = typeof first === 'number' && typeof second === 'number' ? first-second
          : String(first).localeCompare(String(second),'zh-CN',{numeric:true})
        return sort.ascending ? order : -order
      })
  }, [filter, sort, state.rows])
  const datasetIds = new Set(state.rows.map(row => row.id))
  const validSelected = selected.filter(id => datasetIds.has(id))
  const visibleIds = new Set(displayed.map(row=>row.id))
  const hiddenCount = validSelected.filter(id=>!visibleIds.has(id)).length
  const rowsById = new Map(state.rows.map(row=>[row.id,row]))
  const unfinished = state.task?.remaining_ids?.flatMap(id=>rowsById.get(id) ?? []) ?? []
  const included = new Set(validSelected.length ? validSelected : displayed.map(row => row.id))
  // Table sort and pagination are views. Plot order starts with import order and is editable in the plan.
  const drawRows = state.rows.filter(row => included.has(row.id))
  const canDraw = !busy && drawRows.length > 0 && (!state.import_issues.length || !!validSelected.length)
  const drawLabel = validSelected.length ? '绘制所选 ' + drawRows.length + ' 项'
    : filter.trim() ? '绘制筛选的 ' + drawRows.length + ' 项' : '绘制全部 ' + drawRows.length + ' 项'
  const draw = () => setPlotRows(drawRows)
  const mapping = state.rows.find(row => row.id === mappingId)
  const modeNames = Object.fromEntries(state.modes.map(mode => [mode.id, mode.label]))
  modeNames.custom = '原始 XY'
  useEffect(() => {
    const keys = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey)) return
      if (event.key.toLowerCase() !== 'k' && document.querySelector('[role="dialog"]')) return
      if (event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPalette(v => !v)
      } else if (event.key.toLowerCase() === 'o' && !busy) {
        event.preventDefault()
        void chooseFiles()
      } else if (event.key === 'Enter' && canDraw && !plotRows && !mappingId && !details) {
        event.preventDefault()
        setPlotRows(drawRows)
      }
    }
    window.addEventListener('keydown', keys)
    return () => window.removeEventListener('keydown', keys)
  }, [chooseFiles, drawRows, busy, canDraw, plotRows, mappingId, details])


  const totalPages = Math.max(1,Math.ceil(displayed.length/PAGE_SIZE))
  const currentPage = Math.min(page,totalPages-1)
  const visible = displayed.slice(currentPage*PAGE_SIZE,(currentPage+1)*PAGE_SIZE)
  const activeDetail = state.rows.find(row => row.id === details)
  const changeSection = (next: Section) => { setSection(next); setPalette(false) }
  const modeHint = [...new Set(state.rows.map(row => row.mode_hint).filter(Boolean))].join(' ')
  const setMode = (id:string) => run(() => api()?.set_mode(id))
  const remove = (ids:string[]) => run(() => api()?.remove_items(ids),'已移除数据')
  const clear = async () => {
    const cleared = await run(() => api()?.clear_data(),'数据列表已清空')
    if (cleared && !cleared.rows.length) {
      setFilter('')
      setSelected([])
      setPage(0)
    }
  }
  const showDetails = (id:string) => { setDetails(id); setPalette(false) }
  const selectItem = (id:string, checked:boolean) => setSelected(old => checked ? [...new Set([...old,id])] : old.filter(value => value !== id))
  const changeSort = (key:SortKey) => setSort(previous => ({key,ascending:previous.key === key ? !previous.ascending : true}))

  const nav = [
    {id:'work' as const,label:'绘图工作台',icon:ChartNoAxesCombined},
    {id:'data' as const,label:'数据浏览',icon:Database},
    {id:'result' as const,label:'绘图结果',icon:Image},
    {id:'settings' as const,label:'设置',icon:Settings},
  ]
  const description: Record<Section, [string,string]> = {
    work:['绘图工作台','导入实测数据，选择模板，在 Origin 中查看和编辑绘图结果。'],
    data:['数据浏览','筛选、检查和导出测量数据或逐圈放电汇总。'],
    result:['绘图结果','查看最近生成的图片，或打开可编辑的 Origin 工程。'],
    settings:['设置','打开结果文件夹，查看版本和更新。'],
  }
  return <div className="studio">
    <input ref={filesPicker} type="file" hidden multiple accept=".txt,.csv,.tsv,.xy,.dat,.asc,.mpt,.xls,.xlsx,.nda"
      onChange={event=>{importFiles(Array.from(event.target.files ?? []));event.target.value=''}}/>
    <input ref={templatePicker} type="file" hidden accept=".opj,.opju"
      onChange={event=>{importTemplate(event.target.files?.[0]);event.target.value=''}}/>
    <aside className={'sidebar'+(collapsed?' collapsed':'')}>
      <button className="brand" title="绘图工作台" onClick={() => changeSection('work')}>
        <span className="brand-icon"><ChartNoAxesCombined size={19}/></span>
        <span className="brand-title">Origin Studio<span>绘图工作台</span></span>
      </button>
      <div className="nav-label">工作区</div>
      <nav aria-label="工作区">
        {nav.map(({id,label,icon:Icon}) => <button key={id} className={'nav-link'+(section===id?' active':'')} aria-current={section===id?'page':undefined}
          title={label} onClick={() => changeSection(id)}><Icon size={17}/><span>{label}</span></button>)}
      </nav>
      <div className="side-bottom">
        <div className="side-status" title={busy?'正在处理':'等待操作'}><span className={'status-dot'+(busy?' working':'')}/><span>{busy?'正在处理':'工作区已就绪'}</span></div>
        <Button variant="ghost" size="icon" aria-label={collapsed?'展开侧栏':'收起侧栏'} title={collapsed?'展开侧栏':'收起侧栏'} onClick={() => setCollapsed(v=>!v)}><PanelLeft size={17}/></Button>
      </div>
    </aside>
    <div className="studio-main">
      <header className="toolbar">
        <span className="crumb"><span>工作区</span><ChevronRight size={13}/>{description[section][0]}</span>
        <div className="toolbar-actions">
          <Button variant="outline" className="global-search" onClick={() => setPalette(true)}><Search size={15}/><span>全局搜索</span><kbd>Ctrl K</kbd></Button>
          <Button variant="ghost" size="icon" aria-label={dark?'切换浅色主题':'切换深色主题'} title={dark?'切换浅色主题':'切换深色主题'} disabled={savingTheme} onClick={()=>void toggleTheme()}>{dark?<Sun size={17}/>:<Moon size={17}/>}</Button>
        </div>
      </header>
      <main className="content" id="studio-drop-target" onDragOver={e => {e.preventDefault(); if (e.dataTransfer.types.includes('Files')) setDragging(true)}}
        onDragLeave={e => {if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget)) setDragging(false)}} onDrop={drop}>
        <motion.div key={section} initial={reduce?false:{opacity:0,y:5}} animate={{opacity:1,y:0}} transition={{duration:.16}} className="view">
          <div className="page-title">
            <div><h1>{description[section][0]}</h1><p>{description[section][1]}</p></div>
            {(section==='work' || section==='data') && <Button onClick={() => void chooseFiles()} disabled={busy}><Upload size={16}/>导入数据<span className="button-shortcut">Ctrl O</span></Button>}
          </div>
          {unfinished.length > 0 && !busy && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-4 py-2 text-sm">
            <span>上次任务已保存 {state.task?.published} 组，还有 {unfinished.length} 项数据未完成。</span>
            <Button size="sm" variant="outline" onClick={()=>setPlotRows(unfinished)}>仅重试未完成项</Button>
          </div>}
          {feedback && <div className="status-error" role="alert"><CircleAlert size={17}/><span>{feedback}</span><Button variant="ghost" size="icon-sm" aria-label="关闭提示" onClick={() => setFeedback('')}><X size={15}/></Button></div>}
          {section==='settings' && <div className="updates-page">
            <OriginSetup busy={busy}/>
            <Card className="updates-card">
              <div className="updates-heading flex-wrap gap-2">
                <h2>绘图结果文件夹</h2>
                <Button variant="outline" size="sm" disabled={loading||!state.results_directory}
                  onClick={()=>showOutput('root')}><FolderOpen size={16}/>打开文件夹</Button>
              </div>
              <p className="break-all text-sm text-muted-foreground">{state.results_directory}</p>
            </Card>
            <SoftwareUpdates updates={updates} workspaceBusy={busy} hasData={state.rows.length>0}/>
          </div>}
          {section==='work' && <div className="workspace-cards">
            <Card className="import-card">
              <div className="card-heading"><span className="tile-icon"><Database size={18}/></span><div><h2>测量数据</h2><p>支持一次导入多份文件</p></div>{state.rows.length>0 && <span className="data-count">{state.rows.length} 组</span>}</div>
              <button type="button" className={'drop-area'+(dragging?' drag-active':'')} disabled={busy} onClick={() => void chooseFiles()}>
                <div className="drop-icon"><Upload size={23}/></div><strong>{dragging?'松开鼠标以导入':'将文件拖到这里'}</strong>
                <span>或选择新威 NDA、TXT、CSV、XY、Excel 文件</span>
              </button>
            </Card>
            <Card className="template-card">
              <div className="card-heading"><span className="tile-icon"><ChartNoAxesCombined size={18}/></span><div><h2>绘图模板</h2><p>选择数据处理方式和外观模板</p></div></div>
              <label className="sr-only" htmlFor="template-mode">数据处理方式</label>
              <div className="select-shell">
                <select id="template-mode" value={state.auto_mode ? 'auto' : state.mode} disabled={busy} onChange={e => void setMode(e.target.value)}>
                  <option value="auto">自动识别{state.auto_mode && state.mode ? ' · '+state.modes.find(m=>m.id===state.mode)?.label : ''}</option>
                  {state.modes.filter(mode => mode.id !== 'custom').map(mode => <option key={mode.id} value={mode.id}>{mode.label}</option>)}
                  {state.custom_template && <option value="custom">原始 XY</option>}
                </select><ChevronDown size={14}/>
              </div>
              <p className="mode-help">{state.mode==='rate' && state.rows.length===1 && state.rows[0].rate_axes
                ? state.rows[0].mode_hint : modeHelp[state.mode] || modeHint || (state.rows.length ? '按识别出的实验类型分组绘图。请在数据列表确认待定类型。' : '导入后可识别数据类型，也可手动指定模板。')}</p>
              {state.custom_template && <label className="graph-select">外观模板
                <select aria-label="外观模板" value={state.use_custom_template ? 'custom' : 'builtin'} disabled={busy}
                  onChange={e => void run(() => api()?.set_template_source(e.target.value === 'custom'))}>
                  <option value="builtin">内置模板</option><option value="custom">{basename(state.custom_template)}</option>
                </select>
              </label>}
              <div className="template-actions">
                <Button variant="outline" onClick={() => templatePicker.current?.click()} disabled={busy}><FolderOpen size={16}/>浏览工程</Button>
                <Button disabled={!canDraw} onClick={draw}>{state.busy ? <LoaderCircle className="animate-spin" size={16}/>:<Activity size={16}/>}
                  {drawRows.length ? drawLabel : '按模板绘图'}</Button>
              </div>
            </Card>
          </div>}
          {section==='work' && <BatchPresets busy={busy} refresh={presetRefresh+state.rows.length} apply={id=>void openRecipe(id,false)}/>}
          {(section==='work' || section==='data') && <Card className="data-card">
            {state.draft_count > 0 && <div className="table-bar">
              <p>上次工作区有 {state.draft_count} 项可尝试恢复。</p>
              <div className="table-actions">
                <Button variant="outline" size="sm" disabled={busy} onClick={()=>void run(()=>api()?.restore_draft())}>恢复草稿</Button>
                <Button variant="ghost" size="sm" disabled={busy} onClick={()=>void run(()=>api()?.discard_draft())}>忽略草稿</Button>
              </div>
            </div>}
            {state.import_revisions.map(issue => <div className="table-bar" key={issue.id}>
              <div><p className="break-all">{issue.name} 内容已更新。</p>
                {!!issue.results.length && <p>旧结果仍保存于历史：{issue.results.join('、')}</p>}</div>
              <div className="table-actions">
                <Button variant="outline" size="sm" disabled={busy} onClick={()=>void run(()=>api()?.resolve_import_revision(issue.id,'replace'))}>替换旧数据</Button>
                <Button variant="outline" size="sm" disabled={busy} onClick={()=>void run(()=>api()?.resolve_import_revision(issue.id,'keep'))}>保留两版</Button>
                <Button variant="ghost" size="sm" disabled={busy} onClick={()=>void run(()=>api()?.resolve_import_revision(issue.id,'dismiss'))}>忽略</Button>
              </div>
            </div>)}
            {state.import_issues.map(issue => <ImportIssueRow key={issue.id} issue={issue} busy={busy}
              retry={row => void run(() => api()?.retry_import(issue.id,row))}
              dismiss={() => void run(() => api()?.dismiss_import(issue.id))}/>)}
            <div className="table-bar"><div><h2>数据列表</h2><p>{state.rows.length ? validSelected.length ? '绘图和导出使用所选项（含其他页）。' : '绘图和导出使用当前筛选范围。' : '导入文件后可检查数据列和绘图设置。'}</p></div>
              <div className="table-actions">
                <div className="filter-box"><Search size={15}/><Input value={filter} onChange={event=>{setFilter(event.target.value);setPage(0)}} aria-label="筛选数据" placeholder="筛选数据" disabled={!state.rows.length}/></div>
                {state.can_undo_mapping && <Button variant="ghost" size="sm" disabled={busy}
                  onClick={()=>void run(()=>api()?.undo_columns(),'已撤销列映射')}><Undo2 size={15}/>撤销列设置</Button>}
                {state.can_undo_removal && <Button variant="ghost" size="sm" disabled={busy}
                  onClick={()=>void run(()=>api()?.undo_removal())}><Undo2 size={15}/>撤销移除</Button>}
                <Button variant="outline" disabled={busy || !(validSelected.length || displayed.length)} onClick={() => downloadRows(validSelected.length ? validSelected : displayed.map(row=>row.id))}><Download size={16}/>导出</Button>
                <Button variant="outline" disabled={busy || !(state.rows.length || state.import_issues.length)} onClick={() => void clear()}><Trash2 size={15}/>清空</Button>
              </div>
            </div>
            {!!state.rows.length && <div className="flex flex-wrap items-center gap-2 px-4 pb-2 text-xs">
              <Button size="sm" variant="ghost" disabled={busy || !displayed.length}
                onClick={()=>setSelected(displayed.map(row=>row.id))}>仅选当前范围（{displayed.length}）</Button>
              {!!validSelected.length && <Button size="sm" variant="ghost" disabled={busy} onClick={()=>setSelected([])}>取消全部勾选</Button>}
              {!!hiddenCount && <span role="status" className="text-amber-600">绘图及导出包含筛选外的 {hiddenCount} 项</span>}
            </div>}
            <Table>
              <TableHeader><TableRow>
                <TableHead className="selection"><input aria-label="选择本页全部数据" type="checkbox" checked={!!visible.length && visible.every(row=>validSelected.includes(row.id))} disabled={!visible.length}
                  onChange={event=>setSelected(old=>event.target.checked?[...new Set([...old,...visible.map(row=>row.id)])]:old.filter(id=>!visible.some(row=>row.id===id)))}/></TableHead>
                <SortHead keyName="name" current={sort} onSort={changeSort}>文件</SortHead>
                <SortHead keyName="kind" current={sort} onSort={changeSort}>类型</SortHead>
                <SortHead keyName="points" current={sort} onSort={changeSort}>数据点</SortHead>
                <TableHead>数据列</TableHead><TableHead className="table-context">操作</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {visible.map(row=><TableRow key={row.id} data-state={validSelected.includes(row.id)?'selected':undefined}>
                  <TableCell><input aria-label={'选择 '+row.name} type="checkbox" checked={validSelected.includes(row.id)} onChange={e=>selectItem(row.id,e.target.checked)}/></TableCell>
                  <TableCell><button className="file-name" onClick={()=>showDetails(row.id)} title={row.path}><FileSpreadsheet size={16}/><span>{row.name}{row.sheet&&<small> · {row.sheet}</small>}{(row.sample_label||row.source_folder)&&<small> · {row.sample_label||row.source_folder}</small>}</span></button></TableCell>
                  <TableCell><span className="tag" title={row.mode_hint}>{kindNames[row.mode] || (row.mode === 'custom' ? '原始 XY' : '待确认类型')}</span></TableCell>
                  <TableCell>{formatNumber.format(row.points)}</TableCell>
                  <TableCell><span className={'mapping-status '+(row.ready?'ready':'')}>{row.ready?<Check size={14}/>:<CircleAlert size={14}/>} {row.needs_sample?'请填样品名':row.ready?'已匹配':'待确认'}</span></TableCell>
                  <TableCell className="table-context"><Button variant="ghost" size="icon-sm" aria-label={'设置 '+row.name+' 的数据列'} title="设置数据列" onClick={()=>setMapping(row.id)} disabled={busy}><SlidersHorizontal size={15}/></Button>
                    <Button variant="ghost" size="icon-sm" aria-label={'移除 '+row.name} title="移除" onClick={()=>void remove([row.id])} disabled={busy}><X size={15}/></Button></TableCell>
                </TableRow>)}
                {!visible.length && <TableRow><TableCell colSpan={6}><div className="table-empty"><div className="empty-icon"><FileSpreadsheet size={24}/></div>
                  <strong>{state.rows.length?'没有匹配的数据':'暂无导入数据'}</strong><p>{state.rows.length?'调整筛选条件查看其他数据。':'添加测量文件后，可在列表中查看和确认数据列。'}</p>
                </div></TableCell></TableRow>}
              </TableBody>
            </Table>
            <div className="table-footer"><span>{validSelected.length?'已选择 '+validSelected.length+' 组':'共 '+displayed.length+' 组数据'}</span>
              <div className="pagination">
                {validSelected.length>0 && <Button variant="ghost" size="sm" disabled={busy} onClick={()=>void remove(validSelected)}>移除选中</Button>}
                <span>第 {currentPage+1} / {totalPages} 页</span>
                <Button variant="outline" size="icon-sm" aria-label="上一页" disabled={currentPage===0} onClick={()=>setPage(currentPage-1)}><ChevronLeft size={15}/></Button>
                <Button variant="outline" size="icon-sm" aria-label="下一页" disabled={currentPage+1===totalPages} onClick={()=>setPage(currentPage+1)}><ChevronRight size={15}/></Button>
              </div>
            </div>
          </Card>}
          {section==='result' && <Card className="result-card">
            <div className="table-bar"><div><h2>最近绘图结果</h2><p>{state.result ? basename(state.result.project) : '完成绘图后，图片和工程会出现在这里。'}</p></div>
              {state.result && <div className="table-actions"><Button variant="outline" disabled={busy} onClick={()=>showOutput()}><FolderOpen size={16}/>输出目录</Button><Button disabled={busy} onClick={()=>void run(()=>api()?.open_origin())}><ExternalLink size={16}/>打开 Origin 编辑</Button></div>}
            </div>
            {state.result && <>
              {state.recent.length > 1 && <label className="graph-select">选择绘图记录
                <select value={state.result.id} disabled={busy} onChange={e=>void run(()=>api()?.select_result(e.target.value))}>
                  {state.recent.map(result=><option key={result.id} value={result.id}>{localTime(result.time)} · {result.mode} · {basename(result.project)}</option>)}
                </select>
              </label>}
              <ResultContext result={state.result} current={state.result_current}/>
              {state.result.has_record && <div className="table-actions">
                <Button variant="outline" size="sm" disabled={busy} onClick={()=>void exportRecord(state.result!.id)}><Download size={15}/>导出绘图记录</Button>
                <Button variant="outline" size="sm" disabled={busy} onClick={()=>void openRecipe(state.result!.id,true)}>从原数据复画</Button>
                <form className="flex flex-wrap items-end gap-2" onSubmit={e=>{e.preventDefault();void savePreset(state.result!.id)}}>
                  <Input aria-label="预设名称" placeholder="预设名称" maxLength={80} value={presetName} onChange={e=>setPresetName(e.target.value)}/>
                  <Button type="submit" variant="outline" size="sm" disabled={busy || !presetName.trim()}>保存为预设</Button>
                </form>
              </div>}
            </>}
            {!!state.result?.preview && <button className="result-preview" onClick={()=>setShowImage(true)} aria-label="放大预览图"><img src={state.result.preview} alt="Origin 导出的绘图"/><span><ZoomIn size={17}/>放大</span></button>}
            {!state.result?.preview && <div className="table-empty"><div className="empty-icon"><Image size={24}/></div>
              <strong>{state.result?'图片已移动或无法读取':'暂无绘图结果'}</strong>
              {!state.result && <Button variant="outline" onClick={()=>changeSection('work')}>返回绘图工作台</Button>}</div>}
          </Card>}
        </motion.div>
        <AnimatePresence>{dragging && section!=='work' && <motion.div className="drop-overlay" initial={{opacity:0}} animate={{opacity:1}} exit={{opacity:0}}><Upload size={30}/>松开鼠标以导入</motion.div>}</AnimatePresence>
      </main>
      <footer className="footer" role="status">
        <span>{busy?<LoaderCircle size={14} className="animate-spin"/>:<span className="status-dot"/>}
          {reconnecting ? '正在重新连接工作台…' : importProgress || state.status || '等待操作'}
          {state.busy && state.task && ' · 已用 ' + state.task.elapsed + ' 秒'}
        </span>
        {state.busy && state.task && <div className="task-actions">
          {state.task.stage_seconds >= 45 && <span title={state.task.stage}>仍在等待当前步骤。若 Origin 有对话框，请先处理。</span>}
          <Button variant="ghost" size="sm" disabled={state.task.cancel_requested}
            onClick={()=>void run(()=>api()?.cancel_plot(state.task!.id))}>{state.task.cancel_requested?'等待安全停止':'停止绘图'}</Button>
        </div>}
        {!!state.result?.preview && <Button variant="ghost" size="sm" onClick={()=>setShowImage(true)}><Image size={15}/>图片预览</Button>}
      </footer>
    </div>
    <CommandDialog open={palette} onOpenChange={setPalette} title="全局搜索" description="搜索操作、绘图模式或已导入的数据。">
      <CommandInput placeholder="搜索操作、模板、数据或绘图结果…"/>
      <CommandList><CommandEmpty>没有匹配项</CommandEmpty>
        <CommandGroup heading="操作">
          <CommandItem onSelect={()=>{setPalette(false);void chooseFiles()}} disabled={busy}><Upload/>导入数据<kbd>Ctrl O</kbd></CommandItem>
          <CommandItem onSelect={()=>{setPalette(false);void draw()}} disabled={!canDraw}><Activity/>按模板绘图<kbd>Ctrl Enter</kbd></CommandItem>
          {nav.map(({id,label,icon:Icon})=><CommandItem key={id} onSelect={()=>changeSection(id)}><Icon/>{label}</CommandItem>)}
          <CommandItem disabled={savingTheme} onSelect={()=>{void toggleTheme();setPalette(false)}}>{dark?<Sun/>:<Moon/>}切换主题</CommandItem>
        </CommandGroup>
        <CommandGroup heading="绘图模板">{state.modes.filter(mode=>mode.id!=='custom').map(mode=><CommandItem disabled={busy} key={mode.id} onSelect={()=>{changeSection('work');void setMode(mode.id)}}>{mode.label}</CommandItem>)}</CommandGroup>
        {!!state.recent.length && <CommandGroup heading="最近绘图结果">{state.recent.map(result=>
          <CommandItem key={result.id} disabled={busy} value={[result.mode,result.template,result.project,localTime(result.time),...result.inputs,result.id].join(' ')}
            onSelect={()=>{changeSection('result');void run(()=>api()?.select_result(result.id))}}>
            <Image/>{localTime(result.time)} · {result.mode} · {basename(result.project)}
          </CommandItem>)}</CommandGroup>}
        {!!state.rows.length && <CommandGroup heading="数据文件">{state.rows.map(row=><CommandItem key={row.id} value={row.name+' '+row.sheet+' '+row.path+' '+row.id} onSelect={()=>showDetails(row.id)}><FileSpreadsheet/>{row.name} {row.sheet}</CommandItem>)}</CommandGroup>}
      </CommandList>
    </CommandDialog>
    {plotRows && <PlotPlanDialog dark={dark} rows={plotRows} modeNames={modeNames} graph={state.custom_graph} busy={busy}
      chooseGraph={graph=>run(()=>api()?.choose_graph(graph))} close={()=>setPlotRows(null)}
      start={async (ids, revision)=>!!(await run(()=>api()?.start_plot(ids,revision)))}/>}
    {activeDetail && <DataDialog key={activeDetail.id} dataset={activeDetail} dark={dark} mode={activeDetail.mode}
      close={()=>setDetails(null)} map={()=>{setDetails(null);setMapping(activeDetail.id)}}/>}
    {mapping && <MappingDialog key={mapping.id+mapping.mode} dataset={mapping} state={state} busy={busy}
      close={()=>setMapping(null)} confirmMode={mode=>run(()=>api()?.set_row_mode(mapping.id,mode))}
      save={async (x,y,xUnit,yUnit,sampleLabel,applyMatching)=>{
        const updated=await run(()=>api()?.set_columns(mapping.id,x,y,xUnit,yUnit,sampleLabel,applyMatching),'绘图设置已更新')
        if (updated && !updated.error) setMapping(null)
      }}/>}
    <Dialog open={showImage && !!state.result?.preview} onOpenChange={setShowImage}>
      <DialogContent className="image-dialog"><DialogHeader><DialogTitle>图片预览</DialogTitle><DialogDescription>{state.result && basename(state.result.image)}</DialogDescription></DialogHeader>
        {state.result && <><ResultContext result={state.result} current={state.result_current}/><div className="preview-image"><img src={state.result.preview} alt="Origin 绘图预览"/></div></>}
        <div className="dialog-actions"><Button variant="outline" disabled={busy} onClick={()=>showOutput()}><FolderOpen size={16}/>输出目录</Button><Button disabled={busy} onClick={()=>void run(()=>api()?.open_origin())}><ExternalLink size={16}/>打开 Origin 编辑</Button></div>
      </DialogContent>
    </Dialog>
    <Dialog open={!!outputFolder} onOpenChange={open=>{if(!open)setOutputFolder(null)}}>
      <DialogContent className="output-dialog">
        <DialogHeader>
          <DialogTitle>{outputFolder?.files ? '输出目录' : '绘图结果文件夹'}</DialogTitle>
          <DialogDescription>可直接重试打开文件夹，或使用下面的文件入口。</DialogDescription>
        </DialogHeader>
        {outputFolder && <>
          <div className="output-path">
            <Input aria-label="完整输出路径" ref={outputPath} readOnly value={outputFolder.path}/>
            <Button variant="outline" onClick={()=>void browseFolder(outputFolder)}><FolderOpen size={15}/>打开文件夹</Button>
            <Button variant="outline" onClick={()=>void copyOutputPath()}><Copy size={15}/>复制路径</Button>
          </div>
          {!!outputFolder.files?.length && <ul className="output-files">
            {outputFolder.files.map(file=><li key={file.kind}>
              <span><strong>{file.name}</strong><small>{formatNumber.format(Math.ceil(file.size/1024))} KB</small></span>
              {file.kind==='project'
                ? <Button variant="outline" size="sm" disabled={busy} onClick={()=>void run(()=>api()?.open_origin())}>打开 Origin 编辑</Button>
                : file.kind==='image'
                  ? <Button variant="outline" size="sm" onClick={()=>{setOutputFolder(null);setShowImage(true)}}>图片预览</Button>
                  : <Button variant="outline" size="sm" disabled={!state.result?.has_record}
                      onClick={()=>state.result && void exportRecord(state.result.id)}>导出记录</Button>}
            </li>)}
          </ul>}
          {outputFolder.files?.length===0 && <p className="text-muted-foreground">当前结果文件已移动或删除。</p>}
        </>}
      </DialogContent>
    </Dialog>
    <Toaster theme={dark?'dark':'light'} position="bottom-right" closeButton/>
  </div>
}

function localTime(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', {hour12:false})
}

function ResultContext({result,current}:{result:NonNullable<StudioState['result']>,current:boolean}) {
  return <div className="result-context">
    <p>{current ? '本次绘图' : '已保存的绘图'} · {localTime(result.time)} · {result.mode} · {result.template}{result.graph && ' / '+result.graph}</p>
    <details><summary>{result.inputs.length} 项来源</summary><ul>{result.inputs.map((value,index)=><li key={index}>{value}</li>)}</ul></details>
  </div>
}

function SortHead({keyName,current,onSort,children}:{keyName:SortKey,current:{key:SortKey;ascending:boolean},onSort:(key:SortKey)=>void,children:ReactNode}) {
  const Icon = current.key!==keyName?ArrowDownUp:current.ascending?ArrowUp:ArrowDown
  return <TableHead aria-sort={current.key===keyName?(current.ascending?'ascending':'descending'):'none'}><button className="sort-label" onClick={()=>onSort(keyName)}>{children}<Icon size={13}/></button></TableHead>
}

function ImportIssueRow({issue,busy,retry,dismiss}:{issue:ImportIssue;busy:boolean;retry:(row:number)=>void;dismiss:()=>void}) {
  const [row,setRow]=useState('')
  return <div className="import-issue">
    <strong title={issue.name}>{issue.name}</strong><p>{issue.error} 可修正原文件后重新导入，或确认从哪一行开始读取。</p>
    <form onSubmit={event=>{event.preventDefault();retry(Number(row))}}>
      <label>原始起始行<Input type="number" min="1" step="1" required value={row} onChange={e=>setRow(e.target.value)}/></label>
      <Button variant="outline" type="submit" disabled={busy||!row}>从此行导入</Button>
      <Button variant="ghost" type="button" disabled={busy} onClick={dismiss}>本次不导入</Button>
    </form>
  </div>
}

function MappingDialog({dataset,state,busy,close,confirmMode,save}:{
  dataset:Dataset; state:StudioState; busy:boolean; close:()=>void; confirmMode:(mode:string)=>Promise<unknown>
  save:(x:string,y:string,xUnit:string,yUnit:string,sampleLabel:string,applyMatching:boolean)=>Promise<void>
}) {
  const {x_units:xUnits,y_units:yUnits} = dataset
  const [applyMatching,setApplyMatching]=useState(false)
  const [x,setX]=useState(dataset.x || '')
  const [y,setY]=useState(dataset.y || '')
  const [sample,setSample]=useState(dataset.sample_label)
  const [xUnit,setXUnit]=useState(dataset.x_unit || (xUnits.length===1?xUnits[0]:''))
  const [yUnit,setYUnit]=useState(dataset.y_unit || (yUnits.length===1?yUnits[0]:''))
  const rateAxes = dataset.mode === 'rate' ? dataset.rate_axes : null
  const unitOptions = (values:string[]) => <><option value="" disabled>请选择单位</option>{values.map(value=><option key={value}>{value}</option>)}</>
  const columnOptions = (names: string[]) => <><option value="" disabled>请选择数据列</option>{names.map(column=><option key={column}>{column}</option>)}</>
  return <Dialog open onOpenChange={open=>{if (!open&&!busy)close()}}>
    <DialogContent><DialogHeader><DialogTitle>样品与数据列</DialogTitle><DialogDescription>{dataset.path} {dataset.sheet}</DialogDescription></DialogHeader>
      {state.auto_mode && <label className="graph-select">该数据的处理方式
        <select value={dataset.mode} disabled={busy} onChange={e=>void confirmMode(e.target.value)}>
          <option value="" disabled>请选择实验类型</option>
          {state.modes.map(mode=><option key={mode.id} value={mode.id}>{mode.label}</option>)}
        </select>
      </label>}
      {!dataset.mode && <p className="mode-help">{dataset.mode_hint || '确认实验类型后可设置数据列。'}</p>}
      {dataset.mode && <form onSubmit={e=>{e.preventDefault();void save(x,y,xUnit,yUnit,sample,applyMatching)}}>
        <div className="column-form">
          <label className="sample-name">样品名{dataset.needs_sample?'（必填）':'（可选）'}<Input value={sample} onChange={e=>setSample(e.target.value)} placeholder={dataset.source_folder||'填写用于区分来源的名称'}/></label>
          <label>X 列<select aria-label="X 列" value={x} onChange={e=>{setX(e.target.value);setXUnit(xUnits.length===1?xUnits[0]:'')}}>{columnOptions(rateAxes?[rateAxes.x]:dataset.columns)}</select></label>
          <label>X 单位<select aria-label="X 单位" value={xUnit} onChange={e=>setXUnit(e.target.value)}>{unitOptions(xUnits)}</select></label>
          <label>Y 列<select aria-label="Y 列" value={y} onChange={e=>{setY(e.target.value);setYUnit(rateAxes?.y[e.target.value] || (yUnits.length===1?yUnits[0]:''))}}>{columnOptions(rateAxes?Object.keys(rateAxes.y):dataset.columns)}</select></label>
          <label>Y 单位<select aria-label="Y 单位" value={yUnit} onChange={e=>setYUnit(e.target.value)}>{unitOptions(rateAxes && rateAxes.y[y]?[rateAxes.y[y]]:yUnits)}</select></label>
        </div>
        {dataset.compatible > 0 && <label className="mapping-reuse">
          <input type="checkbox" checked={applyMatching} onChange={e=>setApplyMatching(e.target.checked)}/>
          同时将列和单位应用到其他 {dataset.compatible} 项同结构数据
        </label>}
        <div className="dialog-actions"><Button variant="outline" type="button" onClick={close} disabled={busy}>取消</Button><Button disabled={busy||!x||!y||x===y||!xUnit||!yUnit||(dataset.needs_sample&&!sample.trim())} type="submit">应用</Button></div>
      </form>}
    </DialogContent>
  </Dialog>
}

function DataDialog({dataset,dark,mode,close,map}:{dataset:Dataset,dark:boolean,mode:string,close:()=>void,map:()=>void}) {
  const [page,setPage]=useState(0)
  const [preview,setPreview]=useState<DataPreview | null>(null)
  const [viewport,setViewport]=useState<[number,number] | null>(null)
  const [error,setError]=useState('')
  const [loading,setLoading]=useState(true)
  useEffect(()=>{
    let cancelled=false
    setLoading(true)
    api()?.preview_rows(dataset.id,page*RAW_PAGE_SIZE,RAW_PAGE_SIZE,viewport).then(reply=>{
      if(cancelled)return
      if(reply.ok){ setPreview(reply);setError('') }else setError(reply.error)
    }).catch(reason=>{if(!cancelled)setError(String(reason))}).finally(()=>{if(!cancelled)setLoading(false)})
    return ()=>{cancelled=true}
  },[dataset.id,page,viewport])
  const series=preview?.series
  const plotSeries=useMemo(()=>series?[series,...(series.traces||[])].map(trace=>({
    name:trace.name||dataset.name,points:trace.x.map((x,i)=>[x,trace.y[i]] as const),color:trace.color,total:trace.total,
    kind:mode==='rate'?'scatter' as const:'line' as const,
  })):[],[series,dataset.name,mode])
  const chartError=error||preview?.series_error||''
  const totalPages=Math.max(1,Math.ceil((preview?.total||0)/RAW_PAGE_SIZE))
  return <Dialog open onOpenChange={open=>{if(!open)close()}}>
    <DialogContent className="data-dialog"><DialogHeader><DialogTitle>{dataset.name}</DialogTitle><DialogDescription>{dataset.path}{dataset.confirmed_start_row && ' · 已确认从原始第 '+dataset.confirmed_start_row+' 行读取'}</DialogDescription></DialogHeader>
      <Suspense fallback={<div className="table-empty" role="status">正在加载图表…</div>}>
        <PlotPreview series={plotSeries} xLabel={series?.x_title} yLabel={series?.y_title} dark={dark} state={loading?'loading':chartError?'error':'idle'} error={chartError} onViewport={setViewport} className="data-plot"/>
      </Suspense>
      {dataset.rate_axes && <p className="mode-help">逐圈放电汇总 · {dataset.mode_hint}</p>}
      <div className="raw-table">
        <Table><TableHeader><TableRow>{preview?.columns.map((column,i)=><TableHead key={i}>{column}</TableHead>)}</TableRow></TableHeader>
          <TableBody>{preview?.rows.map((row,i)=><TableRow key={i}>{row.map((cell,j)=><TableCell key={j}>{cell??''}</TableCell>)}</TableRow>)}</TableBody>
        </Table>
      </div>
      <div className="table-footer"><Button variant="outline" onClick={map}><SlidersHorizontal size={15}/>设置列</Button>
        <div className="pagination"><span>第 {page+1} / {totalPages} 页</span><Button variant="outline" size="icon-sm" aria-label="原始数据上一页" disabled={page===0||loading} onClick={()=>setPage(p=>p-1)}><ChevronLeft size={15}/></Button>
          <Button variant="outline" size="icon-sm" aria-label="原始数据下一页" disabled={page+1>=totalPages||loading} onClick={()=>setPage(p=>p+1)}><ChevronRight size={15}/></Button></div>
      </div>
    </DialogContent>
  </Dialog>
}

