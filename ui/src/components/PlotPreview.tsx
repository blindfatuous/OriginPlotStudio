import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { LineChart, ScatterChart, type LineSeriesOption, type ScatterSeriesOption } from "echarts/charts";
import {
  AriaComponent,
  DataZoomComponent,
  GridComponent,
  TooltipComponent,
  type AriaComponentOption,
  type DataZoomComponentOption,
  type GridComponentOption,
  type TooltipComponentOption,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { Activity, AlertCircle, LoaderCircle, Maximize, Minus, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

echarts.use([LineChart, ScatterChart, AriaComponent, DataZoomComponent, GridComponent, TooltipComponent, CanvasRenderer]);

export type PlotSeries = {
  name: string;
  points: ReadonlyArray<readonly [number, number]>;
  color?: string;
  kind?: "line" | "scatter";
  total: number;
};

type PlotPreviewProps = {
  series: PlotSeries[];
  xLabel?: string;
  yLabel?: string;
  dark?: boolean;
  revealOnMount?: boolean;
  state?: "idle" | "loading" | "error";
  error?: string;
  className?: string;
  onViewport?: (range: [number, number] | null) => void;
};

type PreviewOption = echarts.ComposeOption<
  LineSeriesOption | ScatterSeriesOption | GridComponentOption | DataZoomComponentOption | TooltipComponentOption | AriaComponentOption
>;

const colors = ["#5a60cc", "#087e72", "#b65b30", "#226ba0", "#85529c"];
const darkColors = ["#a5aaff", "#54baad", "#ea9c72", "#6eb9f0", "#cb9ee4"];
const zoomIds = ["preview-x", "preview-y"];
type ZoomOption = { id: string; start?: number; end?: number };
const countFormat = new Intl.NumberFormat('zh-CN');
const normalNumber = new Intl.NumberFormat("zh-CN", {
  maximumSignificantDigits: 5,
  useGrouping: false,
});

function formatNumber(value: number) {
  const magnitude = Math.abs(value);
  return magnitude !== 0 && (magnitude < 0.001 || magnitude >= 100000)
    ? value.toExponential(3)
    : normalNumber.format(value);
}

function zoomRange(start: number, end: number, scale: number) {
  const width = Math.min(100, Math.max(0.05, (end - start) * scale));
  const center = (start + end) / 2;
  const left = Math.min(100 - width, Math.max(0, center - width / 2));
  return { start: left, end: left + width };
}

export function PlotPreview({
  series,
  xLabel = "X",
  yLabel = "Y",
  dark = false,
  revealOnMount = false,
  state = "idle",
  error,
  className,
  onViewport,
}: PlotPreviewProps) {
  const container = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.EChartsType>(null);
  const hasPoints = series.some((trace) => trace.points.length > 0);
  const showChart = hasPoints;
  const requestedZoom = useRef("0/100");
  const xBounds = useMemo(() => {
    let low = Infinity;
    let high = -Infinity;
    for (const trace of series) {
      for (const [x] of trace.points) {
        low = Math.min(low, x);
        high = Math.max(high, x);
      }
    }
    if (low === high) {
      const pad = Math.max(1, Math.abs(low) * 0.05);
      return [low - pad, high + pad];
    }
    return [low, high];
  }, [series]);
  const [xMin, xMax] = xBounds;
  const displayedCount = series.reduce((count, trace) => count + trace.points.length, 0);
  const totalCount = series.reduce((count, trace) => count + trace.total, 0);
  const palette = dark ? darkColors : colors;
  // Lift the reference inks against dark panels. Origin output retains its original RGB values.
  const displayColor = (color: string) => dark && /^#[0-9a-f]{6}$/i.test(color)
    ? '#' + color.slice(1).replace(/../g, pair => Math.round(89 + parseInt(pair, 16) * 0.65).toString(16))
    : color;

  useEffect(() => {
    const element = container.current;
    if (!showChart || !element) return;
    const instance = echarts.init(element);
    chart.current = instance;
    const observer = new ResizeObserver(() => {
      if (element.clientWidth && element.clientHeight) instance.resize();
    });
    observer.observe(element);
    if (revealOnMount) element.scrollIntoView({ block: "center" });
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, [showChart, revealOnMount]);

  useEffect(() => {
    if (!showChart || !chart.current) return;
    const zoom = (chart.current.getOption()?.dataZoom ?? []) as ZoomOption[];
    const previousZoom = (id: string) => {
      const option = zoom.find(item => item.id === id);
      return {start: option?.start ?? 0, end: option?.end ?? 100};
    };
    const text = dark ? "#9da6b8" : "#626b7a";
    const border = dark ? "#3b4353" : "#cfd5df";
    const grid = dark ? "#262d3b" : "#e8ebf1";
    const commonAxis = {
      type: "value" as const,
      scale: true,
      nameLocation: "middle" as const,
      nameTextStyle: { color: text, fontSize: 11 },
      axisLine: { show: true, lineStyle: { color: border } },
      axisTick: { show: false },
      axisLabel: { color: text, fontSize: 10, formatter: formatNumber, hideOverlap: true },
      splitLine: { lineStyle: { color: grid } },
    };
    const option: PreviewOption = {
      animation: false,
      aria: { enabled: true, label: { description: `数据预览，横轴 ${xLabel}，纵轴 ${yLabel}。` } },
      textStyle: { fontFamily: "Inter, Segoe UI, Microsoft YaHei, sans-serif" },
      grid: { top: 21, right: 21, bottom: 42, left: 64 },
      xAxis: { ...commonAxis, name: xLabel, nameGap: 26, min: xMin, max: xMax },
      yAxis: { ...commonAxis, name: yLabel, nameGap: 51 },
      tooltip: {
        trigger: "item",
        renderMode: "richText",
        confine: true,
        transitionDuration: 0,
        backgroundColor: dark ? "#242b37" : "#ffffff",
        borderColor: border,
        textStyle: { color: dark ? "#eaedf2" : "#242b37", fontSize: 12 },
        formatter(items) {
          const item = Array.isArray(items) ? items[0] : items;
          if (!item || !Array.isArray(item.value)) return "";
          const [x, y] = item.value;
          return `${item.seriesName ?? ""}\n${xLabel}  ${formatNumber(Number(x))}\n${yLabel}  ${formatNumber(Number(y))}`;
        },
      },
      dataZoom: [
        { id: zoomIds[0], ...previousZoom(zoomIds[0]), type: "inside", xAxisIndex: 0, filterMode: "none", zoomOnMouseWheel: "ctrl", moveOnMouseMove: "shift", moveOnMouseWheel: false },
        { id: zoomIds[1], ...previousZoom(zoomIds[1]), type: "inside", yAxisIndex: 0, filterMode: "none", zoomOnMouseWheel: "ctrl", moveOnMouseMove: "shift", moveOnMouseWheel: false },
      ],
      series: series.map((trace, index): LineSeriesOption | ScatterSeriesOption => {
        const color = displayColor(trace.color ?? palette[index % palette.length]);
        const data = trace.points.map(([x, y]) => [x, y]);
        if (trace.kind === "scatter" || data.length === 1) {
          return { name: trace.name, data, type: "scatter", symbolSize: 5, itemStyle: { color } };
        }
        return {
          name: trace.name,
          data,
          type: "line",
          smooth: false,
          showSymbol: true,
          showAllSymbol: true,
          symbolSize: 3,
          itemStyle: { color },
          lineStyle: { color, width: 1.55 },
          emphasis: { scale: 1.8 },
        };
      }),
    };
    chart.current.setOption(option, { notMerge: true });
  }, [showChart, series, xLabel, yLabel, dark, palette, xMin, xMax]);

  useEffect(() => {
    const instance = chart.current;
    if (!instance || !onViewport || !Number.isFinite(xMin) || !Number.isFinite(xMax)) return;
    let timer: ReturnType<typeof setTimeout>;
    function changed() {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const options = instance!.getOption().dataZoom as ZoomOption[];
        const x = options.find(option => option.id === zoomIds[0]);
        const start = x?.start ?? 0;
        const end = x?.end ?? 100;
        const key = start + "/" + end;
        if (requestedZoom.current === key) return;
        requestedZoom.current = key;
        if (totalCount <= 3000 || (start <= 0 && end >= 100)) {
          onViewport!(null);
        } else {
          const span = xMax - xMin;
          onViewport!([xMin + start * span / 100, xMin + end * span / 100]);
        }
      }, 200);
    }
    instance.on("datazoom", changed);
    return () => { clearTimeout(timer); instance.off("datazoom", changed); };
  }, [onViewport, showChart, totalCount, xMin, xMax]);

  function adjustZoom(scale: number | null) {
    const instance = chart.current;
    if (!instance) return;
    const options = instance.getOption().dataZoom as ZoomOption[];
    instance.dispatchAction({
      type: "dataZoom",
      batch: (scale === null ? zoomIds : [zoomIds[0]]).map((id) => {
        const current = options.find((option) => option.id === id);
        const range = scale === null ? { start: 0, end: 100 } : zoomRange(current?.start ?? 0, current?.end ?? 100, scale);
        return { dataZoomId: id, ...range };
      }),
    });
  }

  if (!showChart) {
    const Icon = state === "loading" ? LoaderCircle : state === "error" ? AlertCircle : Activity;
    return (
      <div className={cn("flex min-h-72 items-center justify-center px-6 py-8 text-center", className)} role={state === "error" ? "alert" : "status"}>
        <div className="grid justify-items-center gap-2">
          <div className="mb-1 grid size-11 place-items-center rounded-xl border bg-muted/60 text-muted-foreground">
            <Icon className={cn("size-5", state === "loading" && "motion-safe:animate-spin")} aria-hidden="true" />
          </div>
          <p className="text-sm font-medium">
            {state === "loading" ? "正在读取曲线" : state === "error" ? "无法预览曲线" : "暂无曲线预览"}
          </p>
          <p className="max-w-xs text-xs leading-relaxed text-muted-foreground">
            {state === "error" ? error || "请选择一份含有效数值的测量数据。" : state === "loading" ? "正在从测量文件读取数据点。" : "选中一份数据并确认 X、Y 列后查看曲线。"}
          </p>
        </div>
      </div>
    );
  }

  return (
    <section className={cn("min-w-0", className)} aria-label="数据曲线预览">
      <div className="flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1 px-3">
        {series.map((trace, index) => (
          <span className="inline-flex max-w-44 items-center gap-1.5 text-xs text-muted-foreground" key={`${trace.name}-${index}`} title={trace.name}>
            <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: displayColor(trace.color ?? palette[index % palette.length]) }} />
            <span className="truncate">{trace.name}</span>
          </span>
        ))}
        <div className="ms-auto flex shrink-0 items-center gap-0.5" role="group" aria-label="图表缩放">
          <Button variant="ghost" size="icon" className="size-7" title="缩小" aria-label="缩小图表" onClick={() => adjustZoom(1.25)}>
            <Minus className="size-3.5" />
          </Button>
          <Button variant="ghost" size="icon" className="size-7" title="放大" aria-label="放大图表" onClick={() => adjustZoom(0.8)}>
            <Plus className="size-3.5" />
          </Button>
          <Button variant="ghost" size="icon" className="size-7" title="恢复全图" aria-label="恢复全图" onClick={() => adjustZoom(null)}>
            <Maximize className="size-3.5" />
          </Button>
        </div>
      </div>
      <div className="h-64 w-full" ref={container} />
      <p className="px-3 pb-2 text-xs text-muted-foreground" role={state === "error" ? "alert" : "status"}>
        {state === "loading" ? "正在读取细节…" : state === "error" ? error :
          "显示 " + countFormat.format(displayedCount) + " / " + countFormat.format(totalCount) + " 点"}
        {state === "idle" && displayedCount < totalCount && " · 缩放可查看局部细节"}
      </p>
    </section>
  );
}

export default PlotPreview;
