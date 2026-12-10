"""Editable Nyquist inset, with collision checks against entire line segments."""
import math
import numpy as np
from . import rust_core
from .data_importer import NeedsInput


def parse_limits(value):
    if value is None or value=='':return None
    try:
        parts=value.replace('，',',').split(',') if isinstance(value,str) else value
        result=[float(v) for v in parts]
        if len(result)!=2 or not all(math.isfinite(v) for v in result) or result[0]>=result[1]:raise ValueError()
        return result
    except (ValueError,TypeError):raise NeedsInput('EIS 小图范围请填写两个递增数值，例如 0,10。')


def segment_hits_rect(x,y,rect):
    """Liang–Barsky: detect crossing even when both endpoints are outside."""
    x=np.asarray(x);y=np.asarray(y);left,bottom,right,top=rect
    if np.any((x>=left)&(x<=right)&(y>=bottom)&(y<=top)):return True
    dx=np.diff(x);dy=np.diff(y);start=np.zeros(len(dx));end=np.ones(len(dx));valid=np.ones(len(dx),dtype=bool)
    for p,q in [(-dx,x[:-1]-left),(dx,right-x[:-1]),(-dy,y[:-1]-bottom),(dy,top-y[:-1])]:
        parallel=p==0;valid &= ~(parallel & (q<0))
        t=np.divide(q,p,out=np.zeros_like(q,dtype=float),where=~parallel)
        start=np.where(p<0,np.maximum(start,t),start);end=np.where(p>0,np.minimum(end,t),end)
    return bool(np.any(valid & (start<=end)))


def intersects(a,b):return a[0]<=b[2] and a[2]>=b[0] and a[1]<=b[3] and a[3]>=b[1]


def choose_placement(curves,limits,legend_rect=None):
    if rust_core.enabled():
        return rust_core.calculate(
            'inset_placement', curves=[{'x': p['x'].tolist(), 'y': p['y'].tolist()} for p in curves],
            limits=list(limits), legend=legend_rect,
        )
    xf,xt,yf,yt=limits
    normalized=[((p['x']-xf)/(xt-xf),(p['y']-yf)/(yt-yf)) for p in curves]
    # Reserve room for tick labels, axis titles and a gap around the whole inset.
    for corner in ['bottom_right','top_left','top_right','bottom_left']:
        for w,h in [(.48,.44),(.42,.38),(.36,.33),(.30,.27)]:
            left=1-.035-w if corner.endswith('right') else .12
            bottom=.13 if corner.startswith('bottom') else 1-.07-h
            rect=[left,bottom,left+w,bottom+h]
            occupied=[left-.095,bottom-.10,left+w+.025,bottom+h+.06]
            if legend_rect and intersects(occupied,legend_rect):continue
            if any(segment_hits_rect(x,y,occupied) for x,y in normalized):continue
            return {'position':corner,'rectangle':rect,'reserved_rectangle':occupied,'main_curve_overlap':False,'outside_main':False}
    # If the main layer is crowded, provide a separate right-hand column.
    return {'position':'outside_bottom_right','main_curve_overlap':False,'outside_main':True}


def layer_aspect(c):
    """Physical frame width/height. Percent of page alone ignores the page shape."""
    c.execute('layer.unit=2;')
    width, height = c.number('layer.width'), c.number('layer.height')
    c.execute('layer.unit=1;')
    return width / height


def tick_step(target):
    decade = 10 ** math.floor(math.log10(target))
    return min((n * decade for n in (1, 2, 2.5, 5, 10)), key=lambda s: abs(math.log(s / target)))


def equal_scale_axes(x, y, aspect, *, full=False):
    """One ohm has the same physical length along both linear axes."""
    if rust_core.enabled():
        axes = rust_core.calculate('equal_scale', x=np.asarray(x).tolist(), y=np.asarray(y).tolist(),
                                    aspect=aspect, full=full)
        return {name: tuple(axis) for name, axis in axes.items()}
    xmin, xmax = float(min(x)), float(max(x))
    ymin, ymax = float(min(y)), float(max(y))
    if full:
        xmin, xmax = min(xmin, 0), max(xmax, 0)
        ymin, ymax = min(ymin, 0), max(ymax, 0)
    span = max((xmax - xmin) / aspect, ymax - ymin)
    if span == 0:
        span = 0.1 * max(abs(xmin) / aspect, abs(ymin)) or 1.0
    step = tick_step(span * min(1, aspect) / (5 if full else 3.4))
    gap = 0.055 * span
    xlow, xhigh = xmin - gap * aspect, xmax + gap * aspect
    ylow, yhigh = ymin - gap, ymax + gap
    if full:
        grid = step / 5
        xlow = 0 if xmin == 0 else math.floor(xlow / grid) * grid
        ylow = 0 if ymin == 0 else math.floor(ylow / grid) * grid
        height = math.ceil(max((xhigh - xlow) / aspect, yhigh - ylow) / grid) * grid
    else:
        height = max((xhigh - xlow) / aspect, yhigh - ylow)
        xlow = (xmin + xmax - height * aspect) / 2
        if xmin >= 0:
            xlow = max(0, xlow)
        ylow = (ymin + ymax - height) / 2
    return {'x': (xlow, xlow + height * aspect, step), 'y': (ylow, ylow + height, step)}


def high_frequency_rows(curves):
    """Use the same measured frequency window for every sample."""
    frequencies = [p.get('frequency_hz') for p in curves]
    if any(f is None for f in frequencies):
        return None, None
    if rust_core.enabled():
        rows, band = rust_core.calculate('frequency_window', curves=[
            {'x': [], 'y': [], 'frequency_hz': frequency.tolist()} for frequency in frequencies
        ])
        return (None if rows is None else [np.asarray(indices) for indices in rows]), band
    upper = min(float(max(f)) for f in frequencies)
    lower = max(max(float(min(f)) for f in frequencies), upper / 1000)
    if lower >= upper:
        return None, None
    rows = [np.flatnonzero((f >= lower) & (f <= upper)) for f in frequencies]
    if any(np.unique(f[r]).size < 2 for f, r in zip(frequencies, rows)):
        return None, None
    return rows, [lower, upper]


def zoom_limits(curves, params, aspect=1.0):
    manual_x = parse_limits(params.get('eis_inset_x'))
    manual_y = parse_limits(params.get('eis_inset_y'))
    rows, band = None, None
    if manual_x or manual_y:
        focus = []
        for p in curves:
            mask = np.ones(len(p['x']), dtype=bool)
            for key, limits in [('x', manual_x), ('y', manual_y)]:
                if limits:
                    mask &= (p[key] >= limits[0]) & (p[key] <= limits[1])
            focus.append(np.flatnonzero(mask))
        if not any(len(r) for r in focus):
            raise NeedsInput('EIS 小图范围内没有测量点，请调整放大范围。')
        selection = 'manual axis range'
    else:
        rows, band = high_frequency_rows(curves)
        if rows is not None:
            focus = rows
            selection = 'measured frequencies in the upper three decades of the shared sweep'
        else:
            # With no common frequency reference, magnify the region near the
            # smallest |Z| of each curve and label it only as a geometric zoom.
            focus = [np.argsort(np.hypot(p['x'], p['y']))[:max(2, math.ceil(len(p['x']) / 4))]
                     for p in curves]
            selection = 'local impedance window'
    x, y = (np.concatenate([p[key][r] for p, r in zip(curves, focus)]) for key in ('x', 'y'))
    axes = equal_scale_axes(x, y, aspect)
    xr, yr = manual_x or list(axes['x'][:2]), manual_y or list(axes['y'][:2])
    step = tick_step(min(xr[1] - xr[0], yr[1] - yr[0]) / 3.4)
    counts = [len(r) for r in rows] if rows is not None else [
        int(np.count_nonzero((p['x'] >= xr[0]) & (p['x'] <= xr[1])
                             & (p['y'] >= yr[0]) & (p['y'] <= yr[1]))) for p in curves]
    measured = np.concatenate([p['frequency_hz'][r] for p, r in zip(curves, rows)]) if rows is not None else None
    return {'x': xr, 'y': yr, 'x_step': step, 'y_step': step, 'selection': selection,
            'frequency_band_hz': band, 'shown_frequency_hz': [float(measured.min()),float(measured.max())] if measured is not None else None,
            'source_indices': [r.tolist() for r in rows] if rows is not None else None,
            'points_inside': counts}


def frequency_label(value):
    for factor, unit in [(1e6, 'MHz'), (1e3, 'kHz'), (1, 'Hz'), (1e-3, 'mHz')]:
        if value >= factor:
            return f'{value/factor:.4g} {unit}'
    return f'{value:.4g} Hz'


def eis_style(style, index, *, inset=False):
    # Fixed EIS template styles distinguish even the fifth trace on a white page.
    symbols = (2, 1, 3, 5, 4, 6, 7, 8)
    return dict(style, line_style=0, line_connection=1, line_width=min(style.get('line_width') or 900, 850),
                symbol_kind=symbols[index % len(symbols)], symbol_size=4.2 if inset else 5.2)


def add_inset(c,graph,curves,books,styles,params,colors):
    if not params.get('eis_inset',True):return [],{'enabled':False}
    c.activate(graph,1)
    limits=[c.number('layer.'+s) for s in ['x.from','x.to','y.from','y.to']]
    xf,xt,yf,yt=limits
    lx=c.number('legend.x');ly=c.number('legend.y');dx=c.number('legend.dx') or 0;dy=c.number('legend.dy') or 0
    legend=[(lx-dx/2-xf)/(xt-xf),(ly-dy/2-yf)/(yt-yf),(lx+dx/2-xf)/(xt-xf),(ly+dy/2-yf)/(yt-yf)] if lx is not None and ly is not None else None
    placement=choose_placement(curves,limits,legend)
    # Capture geometry in page percent before adding the independent native layer.
    c.execute('layer.unit=1;')
    ml,mt,mw,mh=[c.number('layer.'+s) for s in ['left','top','width','height']]
    if placement['outside_main']:
        page_width=c.number('page.width');factor=1.48
        c.execute(f'page.width={page_width*factor};layer.left={ml/factor};layer.width={mw/factor};')
        left=(ml+mw+12)/factor;width=31/factor;height=mh*.42;top=mt+mh*.43
    else:
        l,b,r,t=placement['rectangle'];left=ml+l*mw;top=mt+(1-t)*mh;width=(r-l)*mw;height=(t-b)*mh
    c.execute('layadd type:=normal;')
    layer=int(c.number('page.active'));c.activate(graph,layer)
    # The user's default Origin layer may carry sample captions from an earlier plot.
    c.clear_sample_labels()
    c.execute(f'layer.link=0;layer.isisometric=0;layer.unit=1;layer.left={left};layer.top={top};layer.width={width};layer.height={height};layer.fixed=1;layer.factor=1;layer.color=color(white);layer.clip=1;layer.maxpts=0;')
    aspect = layer_aspect(c)
    zoom = zoom_limits(curves, params, aspect)
    if zoom['selection'] == 'manual axis range':
        # Exact user ranges determine frame shape; shrink inside the space reserved above.
        desired = (zoom['x'][1] - zoom['x'][0]) / (zoom['y'][1] - zoom['y'][0])
        new_width = width * min(1, desired / aspect)
        new_height = height * min(1, aspect / desired)
        c.execute(f'layer.left={left+(width-new_width)/2};layer.top={top+(height-new_height)/2};'
                  f'layer.width={new_width};layer.height={new_height};')
    links = []
    for i, (bk, p) in enumerate(zip(books, curves)):
        source_indices = None
        first, last = 1, len(p['x'])
        if zoom['source_indices'] is not None:
            rows = zoom['source_indices'][i]
            first, last = rows[0] + 1, rows[-1] + 1
            if last - first + 1 != len(rows):
                # A non-contiguous sweep cannot be expressed as one Origin row range.
                # Keep the selected rows, frequency and original row numbers together.
                bk = c.write_sheet(f'APZoom{i+1}', [p['x'][rows], p['y'][rows], p['frequency_hz'][rows],
                                   p['dataset'].frame['source_row'].to_numpy()[rows]],
                                   ['Z′', p['label'] + '  -Z″', 'Frequency', 'Source row'], ['Ω','Ω','Hz',''])
                source_indices = rows
                first, last = 1, len(rows)
                c.activate(graph, layer)
        style = eis_style(dict(styles[i % len(styles)], line_color=colors[i]), i, inset=True)
        c.execute(f'plotxy iy:=[{bk}]1!(1,2) plot:=202 ogl:=[{graph}]{layer}! rescale:=0 legend:=0;'
                  f'range apInset=[{graph}]{layer}!{i+1};set apInset -b {first};set apInset -e {last};')
        for key, flag in [('line_color','c'), ('line_width','w'), ('line_style','d'), ('line_connection','l'),
                          ('symbol_kind','k'), ('symbol_size','z')]:
            if style.get(key) is not None:
                c.execute(f'set apInset -{flag} {style[key]:.12g};')
        links.append({'graph':graph,'layer':layer,'plot':i+1,'curve_index':i,'x':f'[{bk}]1!1','y':f'[{bk}]1!2',
                      'points':last-first+1,'plot_rows':[first,last],'source_indices':source_indices})
    c.execute('layer -gu;layer -hp 0;layer.x.showAxes=3;layer.y.showAxes=3;layer.x.showLabels=1;layer.y.showLabels=1;')
    for axis in ['x','y']:
        lo,hi=zoom[axis];step=zoom[axis+'_step']
        c.execute(f'layer.{axis}.type=1;layer.{axis}.from={lo};layer.{axis}.to={hi};layer.{axis}.inc={step};layer.{axis}.label.font=font(Times New Roman);layer.{axis}.label.pt=12;')
    c.execute('label -xb "Z";label -yl "Z";XB.show=0;YL.show=0;layer.tickl=3;layer.tickw=.7;')
    for axis in ['x','y','x2','y2']:c.execute(f'layer.{axis}.thickness=.9;layer.{axis}.ticks=1;layer.{axis}.minorTicks=1;')
    # Origin 2017 automatically repositions native axis titles during redraw.
    # Use editable custom title objects, as the supplied main-layer template does.
    for name,text in [('APInsetX',curves[0]['x_title']),('APInsetY',curves[0]['y_title'])]:
        c.execute(f'label -n {name} "Z";{name}.attach=2;{name}.font=font(Times New Roman);{name}.fsize=13;')
        c.set_string(name+'.text$',text)
    c.execute('APInsetY.rotate=90;')
    band = zoom['shown_frequency_hz']
    title = 'High f (' + ' – '.join(frequency_label(f) for f in band) + ')' if band else 'Local zoom'
    c.execute('label -n APInsetTitle "Zoom";APInsetTitle.font=font(Times New Roman);APInsetTitle.fsize=12;')
    c.set_string('APInsetTitle.text$', title)
    xlo,xhi=zoom['x'];ylo,yhi=zoom['y'];xs=xhi-xlo;ys=yhi-ylo
    positions={'APInsetX':[(xlo+xhi)/2,ylo-.15*ys],'APInsetY':[xlo-.14*xs,(ylo+yhi)/2],'APInsetTitle':[(xlo+xhi)/2,yhi+.085*ys]}
    c.execute('APInsetTitle.attach=2;')
    for name,(x,y) in positions.items():c.execute(f'{name}.x={x};{name}.y={y};')
    c.execute('layer.isisometric=1;doc -l;')
    actual_geometry={k:c.number('layer.'+k) for k in ['left','top','width','height']}
    metadata={'enabled':True,'layer':layer,**placement,'zoom':zoom,'page_geometry':actual_geometry,
              'title':title,'title_positions':positions,'editable_native_layer':True,'same_original_xy_data':True}
    c.activate(graph,1)
    return links,metadata
