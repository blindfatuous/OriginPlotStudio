export type Dataset = {
  id: string
  name: string
  path: string
  sample_label: string
  source_folder: string
  needs_sample: boolean
  mode_hint: string
  rate_axes: { x: string; y: Record<string, string> } | null
  confirmed_start_row: number | null
  sheet: string
  kind: string
  points: number
  columns: string[]
  x: string
  y: string
  x_unit: string
  y_unit: string
  ready: boolean
}
export type PlotResult = { preview: string; project: string; image: string }
export type OutputFolder = {
  path: string
  files: { kind: 'project' | 'image'; name: string; size: number }[]
}
export type Mode = { id: string; label: string }
export type ImportIssue = {id: string; name: string; error: string}
export type StudioState = {
  ok: true
  mode: string
  auto_mode: boolean
  import_issues: ImportIssue[]
  modes: Mode[]
  rows: Dataset[]
  x_units: string[]
  y_units: string[]
  custom_template: string | null
  custom_graph: string | null
  graphs: string[]
  busy: boolean
  status: string
  error: string | null
  result: PlotResult | null
}
export type DataPreview = {
  ok: true
  columns: string[]
  rows: (string | number | null)[][]
  total: number
  series: (Trace & { x_title: string; y_title: string; traces?: Trace[] }) | null
  series_error?: string | null
  series_count?: number
}
type Trace = { name?: string; color: string; x: number[]; y: number[] }
type ErrorReply = { ok: false; error: string }
export type UpdateChannel = 'stable' | 'beta'
export type UpdateState = {
  ok: true
  current_version: string
  version: string
  released_at: string
  notes: string
  repository: string
  enabled: boolean
  auto_check: boolean
  channel: UpdateChannel
  phase: 'idle' | 'checking' | 'available' | 'current' | 'downloading' | 'downloaded' | 'installing'
    | 'cancelled' | 'error' | 'unconfigured' | 'installed' | 'install_error'
  error: string | null
  downloaded_bytes: number
  total_bytes: number
  speed_bps: number
  progress: number
  can_check: boolean
  can_download: boolean
  can_cancel: boolean
  can_install: boolean
}
type Reply<T> = Promise<T | ErrorReply>
type StudioApi = {
  update_state(): Reply<UpdateState>
  update_check(): Reply<UpdateState>
  update_download(): Reply<UpdateState>
  update_cancel(): Reply<UpdateState>
  update_install(): Reply<UpdateState>
  update_set_auto_check(enabled: boolean): Reply<UpdateState>
  update_set_channel(channel: UpdateChannel): Reply<UpdateState>
  get_state(): Reply<StudioState>
  import_uploads(files: { name: string; data: string; source_path?: string }[]): Reply<StudioState>
  retry_import(id: string, firstRow: number): Reply<StudioState>
  dismiss_import(id: string): Reply<StudioState>
  remove_items(ids: string[]): Reply<StudioState>
  clear_data(): Reply<StudioState>
  import_template(name: string, data: string): Reply<StudioState>
  choose_graph(graph: string): Reply<StudioState>
  set_mode(mode: string): Reply<StudioState>
  preview_rows(id: string, offset: number, limit: number): Reply<DataPreview>
  set_columns(id: string, x: string, y: string, xUnit: string, yUnit: string, sampleLabel: string): Reply<StudioState>
  start_plot(): Reply<StudioState>
  poll(): Reply<StudioState>
  export_rows(ids: string[]): Reply<StudioState & { csv: string }>
  open_origin(): Reply<StudioState>
  open_output(): Reply<StudioState & { output_folder: OutputFolder | null }>
}
const desktopSession = window.location.hostname === '127.0.0.1'
  ? /^\/([A-Za-z0-9_-]{32})\/index\.html$/.exec(window.location.pathname)?.[1]
  : undefined
const desktopClient = desktopSession ? new Proxy({} as StudioApi, {
  get: (_, method) => async (...args: unknown[]) => {
    const response = await fetch('./api/' + encodeURIComponent(String(method)), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Studio-Session': desktopSession },
      body: JSON.stringify(args),
    })
    if (!response.ok) throw new Error('桌面服务未响应，请重新启动绘图工作台。')
    return response.json()
  },
}) : undefined

export function api() { return desktopClient }

export const modes: Mode[] = [
  { id: 'cv', label: 'CV 末圈曲线' },
  { id: 'gcd', label: 'GCD 末圈充放电' },
  { id: 'gcd_discharge', label: 'GCD 仅放电' },
  { id: 'capacitance', label: '比电容对比' },
  { id: 'rate', label: '倍率循环图' },
  { id: 'eis', label: 'EIS 阻抗与局部放大' },
  { id: 'xrd', label: 'XRD 归一化堆叠' },
]
export const initialState: StudioState = {
  ok: true, mode: '', auto_mode: true, import_issues: [], modes, rows: [], x_units: [], y_units: [], custom_template: null, custom_graph: null,
  graphs: [], busy: false, status: '等待导入数据', error: null, result: null,
}
