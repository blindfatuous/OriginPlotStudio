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
  mode: string
  compatible: number
  x_units: string[]
  y_units: string[]
  points: number
  columns: string[]
  x: string
  y: string
  x_unit: string
  y_unit: string
  ready: boolean
}
export type SavedPlot = {
  id: string; project: string; image: string; time: string; mode: string
  template: string; graph: string; inputs: string[]; has_record?: boolean
}
export type PlotResult = SavedPlot & { preview: string }
export type PlotTask = {
  id: string; stage: string; groups: number; group: number; published: number
  remaining_ids?: string[]
  elapsed: number; stage_seconds: number; mode?: string; cancel_requested: boolean
  outcome: 'running' | 'success' | 'failed' | 'choose_graph' | 'cancelled'
}
export type PlotPlan = {
  ok: true; revision: number; template: string; graph: string; graphs: string[]
  groups: { mode: string; name: string; count: number; labels: string[]; axes: [string, string] }[]
  unresolved: string[]
}
export type OutputFolder = {
  path: string
  files?: { kind: 'project' | 'image' | 'record'; name: string; size: number }[]
}
export type Theme = 'light' | 'dark'
export type Mode = { id: string; label: string }
export type ImportIssue = {id: string; name: string; error: string}
export type OriginStatus = {ok: true; path: string; source: string; status: string; automation: boolean; manual: string}
export type Preset = {id: string; name: string; count: number}
export type StudioState = {
  ok: true
  mode: string
  auto_mode: boolean
  results_directory: string
  import_issues: ImportIssue[]
  import_revisions: {id: string; name: string; results: string[]}[]
  draft_count: number
  can_undo_removal: boolean
  modes: Mode[]
  rows: Dataset[]
  x_units: string[]
  y_units: string[]
  custom_template: string | null
  custom_graph: string | null
  graphs: string[]
  use_custom_template: boolean
  can_undo_mapping: boolean
  task: PlotTask | null
  recent: SavedPlot[]
  result_current: boolean
  busy: boolean
  status: string
  error: string | null
  result: PlotResult | null
}
export type GroupPreview = {ok:true; series: NonNullable<DataPreview['series']>; ranges: [number|null,number|null][]}
export type DataPreview = {
  ok: true
  columns: string[]
  rows: (string | number | null)[][]
  total: number
  series: (Trace & { x_title: string; y_title: string; traces?: Trace[] }) | null
  series_error?: string | null
  series_count?: number
}
type Trace = { name?: string; color: string; total: number; x: number[]; y: number[] }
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
  can_reveal: boolean
  install_reason: string
  package_path?: string
  package_opened?: boolean
}
type Reply<T> = Promise<T | ErrorReply>
type StudioApi = {
  update_state(): Reply<UpdateState>
  update_check(): Reply<UpdateState>
  update_download(): Reply<UpdateState>
  update_cancel(): Reply<UpdateState>
  update_install(): Reply<UpdateState>
  update_package(reveal: boolean): Reply<UpdateState>
  update_set_auto_check(enabled: boolean): Reply<UpdateState>
  update_set_channel(channel: UpdateChannel): Reply<UpdateState>
  get_state(): Reply<StudioState>
  set_theme(theme: Theme): Reply<{ ok: true; theme: Theme }>
  origin_status(): Reply<OriginStatus>
  set_origin_path(path: string): Reply<OriginStatus>
  launch_origin(): Reply<OriginStatus>
  import_native_files(paths: string[]): Reply<StudioState>
  resolve_import_revision(id: string, action: 'replace' | 'keep' | 'dismiss'): Reply<StudioState>
  restore_draft(): Reply<StudioState>
  discard_draft(): Reply<StudioState>
  undo_removal(): Reply<StudioState>
  export_plot_record(id: string): Reply<{ok: true; record: unknown}>
  replay_plot(id: string): Reply<StudioState & {plot_ids: string[]}>
  list_presets(): Reply<{ok: true; presets: Preset[]}>
  save_preset(id: string, name: string): Reply<{ok: true; presets: Preset[]}>
  delete_preset(id: string): Reply<{ok: true; presets: Preset[]}>
  use_preset(id: string, apply?: false): Reply<{ok: true; matching: string[]; issues: string[]}>
  use_preset(id: string, apply: true): Reply<StudioState & {plot_ids: string[]}>
  import_uploads(files: { name: string; data: string; source_path?: string }[]): Reply<StudioState>
  retry_import(id: string, firstRow: number): Reply<StudioState>
  dismiss_import(id: string): Reply<StudioState>
  remove_items(ids: string[]): Reply<StudioState>
  clear_data(): Reply<StudioState>
  import_template(name: string, data: string): Reply<StudioState>
  choose_graph(graph: string): Reply<StudioState>
  set_mode(mode: string): Reply<StudioState>
  set_row_mode(id: string, mode: string): Reply<StudioState>
  set_template_source(useCustom: boolean): Reply<StudioState>
  preview_rows(id: string, offset: number, limit: number, viewport?: [number, number] | null): Reply<DataPreview>
  set_columns(id: string, x: string, y: string, xUnit: string, yUnit: string, sampleLabel: string, applyMatching: boolean): Reply<StudioState>
  undo_columns(): Reply<StudioState>
  preview_group(ids: string[], revision: number, mode: string, viewport: [number,number] | null): Reply<GroupPreview>
  export_group(ids: string[], revision: number, mode: string): Reply<{ok:true; csv:string}>
  plot_plan(ids: string[]): Reply<PlotPlan>
  start_plot(ids: string[], revision: number): Reply<StudioState>
  cancel_plot(taskId: string): Reply<StudioState>
  select_result(id: string): Reply<StudioState>
  poll(): Reply<StudioState>
  export_rows(ids: string[]): Reply<StudioState & { csv: string }>
  open_origin(): Reply<StudioState>
  open_output(): Reply<StudioState & { output_folder: OutputFolder | null }>
  open_results_directory(): Reply<StudioState & { output_folder: OutputFolder | null }>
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
      signal: method === 'poll' || method === 'get_state' ? AbortSignal.timeout(7000) : undefined,
    })
    if (!response.ok) throw new Error('暂时无法读取工作台状态。')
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
  ok: true, mode: '', auto_mode: true, results_directory: '', import_issues: [], import_revisions: [], draft_count: 0,
  can_undo_removal: false, modes, rows: [], x_units: [], y_units: [], custom_template: null, custom_graph: null,
  graphs: [], use_custom_template: false, can_undo_mapping: false, task: null, recent: [], result_current: false, busy: false, status: '等待导入数据', error: null, result: null,
}
