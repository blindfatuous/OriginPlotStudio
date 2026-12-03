from . import bootstrap
from pathlib import Path
import json, re, math, textwrap
import numpy as np
from .origin_controller import ltquote, sha256
from .curve_styles import reference_colors


class ChooseGraph(ValueError):
    def __init__(self, names):
        self.names = tuple(names)
        super().__init__('请选择模板中要绘制的图页。')


def compute_axis_limits(curves, kind, aspect=1.0):
    if kind == 'eis':
        from .eis_inset import equal_scale_axes
        return equal_scale_axes(np.concatenate([p['x'] for p in curves]),
                                np.concatenate([p['y'] for p in curves]), aspect, full=True)
    limits = {}
    for axis in ['x', 'y']:
        values = np.concatenate([p[axis] for p in curves])
        lo = float(np.min(values))
        hi = float(np.max(values))
        span = hi - lo
        if span <= 0:
            span = max(abs(lo) * 0.1, 1.0)
        raw = span / 5.0
        scale = 10 ** math.floor(math.log10(raw))
        step = next((n * scale for n in [1, 2, 5, 10] if n * scale >= raw), 10 * scale)

        if kind in ('capacitance', 'rate') and axis == 'y':
            pad_lo, pad_hi = 0.08 * span, 0.14 * span
        else:
            pad_lo, pad_hi = 0.04 * span, 0.06 * span

        begin = math.floor((lo - pad_lo) / step) * step
        end = math.ceil((hi + pad_hi) / step) * step

        # Prevent false negative axis bounds when physical data starts at or near zero
        if lo >= 0:
            if axis == 'x' and kind == 'gcd' and lo <= 0.15 * span:
                begin = 0.0
            elif (lo - pad_lo) < 0 and lo <= 0.08 * span:
                begin = 0.0

        if end <= hi:
            end += step
        limits[axis] = (begin, end, step)
    return limits


class PlotManager:
    def __init__(self, controller):
        self.c = controller
        self.config = json.loads((bootstrap.RESOURCE_ROOT / 'config.json').read_text(encoding='utf-8'))
        manifest = bootstrap.RESOURCE_ROOT / 'template_manifest.json'
        self.manifest = json.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {'templates': {}}
        release_manifest = bootstrap.RESOURCE_ROOT / 'release_template_manifest.json'
        self.release_manifest = json.loads(release_manifest.read_text(encoding='utf-8')) if release_manifest.is_file() else {'templates': {}}

    def draw(self, curves, folder, params=None):
        params = params or {}
        kind = curves[0]['kind']
        if any(p['kind'] != kind for p in curves):
            raise ValueError('不同绘图类型必须分别输出。')
        definition = self.config['templates'].get(kind, {})
        inspection = self.manifest['templates'].get(kind, {})
        path = (Path(params['template_path']) if kind == 'custom'
                else bootstrap.RESOURCE_ROOT / definition['file'])
        if kind != 'custom' and not path.is_file():
            path = bootstrap.RESOURCE_ROOT / 'release_templates' / path.name
            inspection = self.release_manifest['templates'].get(kind, {})
        before = sha256(path)
        work = self.c.load_copy(path, folder)
        if before != inspection.get('sha256'):
            from .template_inspector import inspect_project
            inspection = inspect_project(self.c, work, loaded=True)
        candidates = [g['name'] for g in inspection['graphs'] if len(g['layers']) == 1
                      and g['layers'][0]['plots']
                      and all(p['plot_type'] in (200,201,202) for p in g['layers'][0]['plots'])]
        if not candidates:
            raise ValueError('模板需要包含一个单图层的二维折线、散点或点线图。')
        graph = params.get('template_graph') or definition.get('graph')
        if graph not in candidates:
            if len(candidates) != 1:
                raise ChooseGraph(candidates)
            graph = candidates[0]
        li = definition.get('layer', 1)
        g = next(g for g in inspection['graphs'] if g['name'] == graph)
        if len(g['layers']) != 1:
            raise ValueError('多图层模板需要在 config.json 明确配置数据到图层的映射。')
        styles = g['layers'][li - 1]['plots']
        if not styles:
            raise ValueError('模板图层没有可复用曲线。')
        # Remove auxiliary plots on the COPY so no unrelated old experiment remains visible.
        for other in self.c.graphs():
            if other != graph:
                self.c.execute(f'win -cd {other};')
        books = []
        for i, p in enumerate(curves):
            columns = [p['x'], p['y']]
            labels = ['X', p['label']]
            analysis = p['analysis']
            units = []
            comments = []
            for axis in ('x', 'y'):
                target = re.search(r'\(([^()]+)\)$', p[axis + '_title'])
                units.append(target[1] if target and kind != 'custom' else '')
                note = (f"原始列 {analysis['input_columns'][axis]} | 输入单位 {analysis['input_units'][axis]} "
                        f"| 单位换算倍率 {analysis['unit_factors'][axis]:g}")
                start = p['dataset'].metadata.get('confirmed_start_row')
                if start:
                    note += f' | 手动确认的原始起始行 {start}'
                comments.append(note)
            if kind == 'eis':
                labels = ['Z′', p['label'] + '  -Z″']
                units = ['Ω', 'Ω']
                if p.get('frequency_hz') is not None:
                    columns.append(p['frequency_hz'])
                    labels.append('Frequency')
                    units.append('Hz')
            if kind == 'xrd':
                columns.append(p['raw_y'])
                labels.append('Raw intensity (unaltered)')
                units.append('a.u.')
            books.append(self.c.write_sheet(f'APData{i+1}', columns, labels, units, comments))
        self.c.activate(graph, li)
        self.c.execute('layer -gu;')
        if kind == 'eis' or not self.c.op:
            # Rebinding legacy curves with layer -cx/-cy can open a modal rescale
            # prompt inside the hidden COM instance. Add the full XY pair explicitly.
            for i, book in enumerate(books):
                plot_type = 202 if kind == 'eis' else int(styles[i % len(styles)]['plot_type'] or 200)
                self.c.execute(f'plotxy iy:=[{book}]1!(1,2) plot:={plot_type} ogl:=[{graph}]{li}! rescale:=0 legend:=0;')
            for old in reversed(styles):
                self.c.execute(f'layer -e {old["source_y"]};')
        else:
            gl = self.c.op.find_graph(graph)[li - 1]
            for i, p in enumerate(curves):
                w = self.c.op.find_sheet('w', books[i])
                plots = gl.plot_list()
                if i < len(plots):
                    plots[i].change_data(w, x=0, y=1)
                else:
                    gl.add_plot(w, 1, 0, type=int(styles[i % len(styles)]['plot_type'] or 200))
            for p in gl.plot_list()[len(curves):]:
                p.remove()
        if kind == 'eis':
            from .eis_inset import eis_style, layer_aspect
        self.c.activate(graph, li)
        self.c.execute('layer -gu;')
        colors = reference_colors(curves)
        for i, p in enumerate(curves):
            style = dict(styles[i % len(styles)], line_style=0, line_color=colors[i])
            if kind == 'eis':
                style = eis_style(style, i)
            self.c.execute(f'range apPlot=[{graph}]{li}!{i+1};')
            for key, flag in [
                ('line_color', 'c'),
                ('line_width', 'w'),
                ('line_style', 'd'),
                ('line_connection', 'l'),
                ('symbol_kind', 'k'),
                ('symbol_size', 'z'),
            ]:
                if style.get(key) is not None:
                    self.c.execute(f'set apPlot -{flag} {style[key]:.12g};')
            self.c.execute(f'set apPlot -b 1; set apPlot -e {len(p["x"])};')
        legend = '\r\n'.join('\\l(' + str(i + 1) + ') ' + p['label'] for i, p in enumerate(curves))
        self.c.set_string('legend.text$', legend)
        if kind != 'custom':
            self.c.set_string('XB.text$',curves[0]['x_title'])
            self.c.set_string('YL.text$',curves[0]['y_title'])
        # These supplied projects use custom Text/Text1 labels while XB/YL are
        # hidden. Update the visible objects and preserve their inline font runs.
        for axis, title in [('x', curves[0]['x_title']), ('y', curves[0]['y_title'])]:
            name = definition.get('axis_labels', {}).get(axis)
            if name:
                original = next((o['text'] for o in g['layers'][li - 1]['graphic_objects'] if o['name'] == name), '')
                match = re.match(r'^(\\f:[^(]+\(\\p\d+\()', original or '')
                escaped = ''.join({'(': '\\(40)', ')': '\\(41)'}.get(ch, ch) for ch in title)
                content = match.group(1) + escaped + '))' if match else title
                if kind == 'eis':
                    content = title
                self.c.set_string(name + '.text$', content)
        # Explicitly show all active curve plots
        self.c.execute('layer -hp 0;')
        if kind == 'eis':
            self.c.execute('layer.isisometric=0;layer.x.type=1;layer.y.type=1;layer.maxpts=0;')
        axis_limits = compute_axis_limits(curves, kind, layer_aspect(self.c) if kind == 'eis' else 1.0)
        for axis, (begin, end, step) in axis_limits.items():
            self.c.execute(f'layer.{axis}.from={begin:.14g}; layer.{axis}.to={end:.14g}; layer.{axis}.inc={step:.14g};')
        self.c.execute('doc -l;')
        if kind == 'xrd':
            self.format_xrd(curves)
        elif kind != 'custom':
            self.fit_legend(curves, kind, axis_limits)
        if kind == 'rate':
            stage_objects = [o for o in g['layers'][li - 1]['graphic_objects'] if re.fullmatch('Text[2-9][0-9]*', o['name'])]
            for o in stage_objects:
                self.c.execute(o['name'] + '.show=0;')
            # Label the measured stage sequence. No extra cycles or recovery are generated.
            first = curves[0]
            starts = first['analysis'].get('stage_start_indices', [])
            if starts and stage_objects:
                style = next((o for o in stage_objects if o['name'] == 'Text2'), stage_objects[0])
                dens = first['analysis']['current_density_A_g']
                ytop = self.c.number('layer.y.to')
                ybottom = self.c.number('layer.y.from')
                for si, start in enumerate(starts):
                    end = starts[si + 1] - 1 if si + 1 < len(starts) else len(first['x']) - 1
                    name = 'APStage' + str(si + 1)
                    self.c.execute(f'label -n {name} {ltquote(str(dens[start])+" A/g")};')
                    self.c.execute(
                        f'{name}.font={style["font"]};{name}.fsize={style["font_size"]};'
                        f'{name}.x={float((first["x"][start]+first["x"][end])/2)};{name}.y={ytop-.08*(ytop-ybottom)};'
                    )
        self.c.execute('layer -c;')
        if int(self.c.number('count') or 0) != len(curves):
            raise RuntimeError('曲线数量校验失败')
        links = []
        for i, bk in enumerate(books):
            links.append({'graph': graph, 'layer': li, 'plot': i + 1, 'x': f'[{bk}]1!1', 'y': f'[{bk}]1!2', 'points': len(curves[i]['x'])})
        if kind == 'eis':
            from .eis_inset import add_inset
            additional, inset = add_inset(self.c, graph, curves, books, styles, params, colors)
            links.extend(additional)
            self.c.execute('layer.isisometric=1;')
            for p in curves:
                p['analysis']['inset'] = inset
        assert sha256(path) == before, '模板文件被改写'
        return graph, links, work

    def format_xrd(self, curves):
        c = self.c
        c.clear_sample_labels()
        lo = min(float(np.min(p['x'])) for p in curves)
        hi = max(float(np.max(p['x'])) for p in curves)
        xf = math.floor(lo / 10) * 10
        xt = math.ceil(hi / 10) * 10
        ymin = min(float(np.min(p['y'])) for p in curves)
        ymax = max(float(np.max(p['y'])) for p in curves)
        amp = max(float(np.ptp(p['y'])) for p in curves) or 1.
        c.execute(
            f'layer.x.from={xf};layer.x.to={xt};layer.x.inc=10;'
            f'layer.y.from={min(0,ymin)-.05*amp};layer.y.to={ymax+.20*amp};'
            f'layer.y.showLabels=0;layer.y.ticks=0;legend.show=0;'
        )
        c.set_string('XB.text$', '2θ (°)')
        for i, p in enumerate(curves, 1):
            name = 'APSample' + str(i)
            c.execute(f'range apLine=[{c.graphs()[0]}]1!{i};get apLine -c apLabelColor;')
            color = c.number('apLabelColor')
            c.execute(f'label -n {name} {ltquote(p["label"])};{name}.font=font(Arial);{name}.fsize=12;{name}.color={color};')
            c.set_string(name + '.text$', r'\b(' + p['label'] + ')')
            width = c.number(name + '.dx') or 0.12 * (xt - xf)
            tail_slice = p['y'][-max(5, len(p['y']) // 12):]
            tail_y = float(np.median(tail_slice))
            y = max(tail_y + 0.16 * amp, p['analysis']['display_offset'] + float(np.max(p['y']) - p['analysis']['display_offset']) * 0.36)
            c.execute(f'{name}.x={xt-.03*(xt-xf)-width/2};{name}.y={y};')
        c.execute('doc -l;')

    def fit_legend(self, curves, kind, axis_limits=None):
        """Keep the template's legend typography and guarantee in-frame placement without curve collisions."""
        c = self.c
        xf = c.number('layer.x.from')
        xt = c.number('layer.x.to')
        yf = c.number('layer.y.from')
        yt = c.number('layer.y.to')
        raw_dx = c.number('legend.dx')
        raw_dy = c.number('legend.dy')
        xs = xt - xf
        ys = yt - yf
        if not xs or not ys:
            return

        fsize = float(c.number('legend.fsize') or 20.0)
        scale_f = fsize / 22.0

        if raw_dx and raw_dx > 0.85 * xs:
            width = max(12, int(max(len(p['label']) for p in curves) * 0.85 * xs / raw_dx))
            entries = []
            for i, p in enumerate(curves):
                wrapped = textwrap.wrap(p['label'], width=width, break_long_words=True, break_on_hyphens=False)
                entries.append('\\l(' + str(i + 1) + ') ' + ('\r\n     '.join(wrapped)))
            c.set_string('legend.text$', '\r\n'.join(entries))
            c.execute('doc -l;')
            raw_dx = c.number('legend.dx')
            raw_dy = c.number('legend.dy')
            n_lines = sum(max(1, len(textwrap.wrap(p['label'], width=width, break_long_words=True, break_on_hyphens=False))) for p in curves)
        else:
            n_lines = len(curves)

        max_chars = max((len(p['label']) for p in curves), default=8)
        est_dy = min(0.72 * ys, n_lines * 0.058 * scale_f * ys)
        est_dx = min(0.78 * xs, (0.09 + max_chars * 0.018 * scale_f) * xs)
        dx = max(float(raw_dx or 0.0), est_dx)
        dy = max(float(raw_dy or 0.0), est_dy)

        def build_candidates(curr_xf, curr_xt, curr_yf, curr_yt, curr_dx, curr_dy):
            c_xs = curr_xt - curr_xf
            c_ys = curr_yt - curr_yf
            pad_x = 0.045 * c_xs
            pad_y = 0.055 * c_ys
            left_x = curr_xf + pad_x + curr_dx / 2.0
            right_x = max(left_x, curr_xt - pad_x - curr_dx / 2.0)
            bottom_y = curr_yf + pad_y + curr_dy / 2.0
            top_y = max(bottom_y, curr_yt - pad_y - curr_dy / 2.0)
            pts = [
                (left_x, top_y),
                (right_x, top_y),
                (left_x, bottom_y),
                (right_x, bottom_y),
            ]
            if kind == 'rate':
                pts = pts[2:]
            return pts, left_x, right_x, bottom_y, top_y

        def score(point, curr_dx, curr_dy):
            x, y = point
            return sum(
                float(np.mean((p['x'] >= x - curr_dx * 0.55) & (p['x'] <= x + curr_dx * 0.55) & (p['y'] >= y - curr_dy * 0.58) & (p['y'] <= y + curr_dy * 0.58)))
                for p in curves
            )

        candidates, left_x, right_x, bottom_y, top_y = build_candidates(xf, xt, yf, yt, dx, dy)
        best_pt = min(candidates, key=lambda pt: score(pt, dx, dy))
        best_score = score(best_pt, dx, dy)

        # If multi-curve legend collides in all corners, add one tick step of top Y headroom
        if best_score > 0.015 and kind in ('cv', 'gcd', 'capacitance') and len(curves) >= 3:
            y_step = axis_limits['y'][2] if axis_limits and 'y' in axis_limits else (yt - yf) / 5.0
            new_yt = yt + y_step
            new_ys = new_yt - yf
            new_dy = max(float(raw_dy or 0.0), min(0.72 * new_ys, n_lines * 0.058 * scale_f * new_ys))
            new_cands, n_lx, n_rx, n_by, n_ty = build_candidates(xf, xt, yf, new_yt, dx, new_dy)
            new_best = min(new_cands, key=lambda pt: score(pt, dx, new_dy))
            if score(new_best, dx, new_dy) < best_score:
                yt = new_yt
                ys = new_ys
                dy = new_dy
                c.execute(f'layer.y.to={yt:.14g}; doc -l;')
                best_pt = new_best
                left_x, right_x, bottom_y, top_y = n_lx, n_rx, n_by, n_ty

        x = min(max(best_pt[0], left_x), right_x)
        y = min(max(best_pt[1], bottom_y), top_y)
        c.execute(f'legend.x={x:.14g};legend.y={y:.14g};doc -l;')
