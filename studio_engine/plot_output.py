"""An Origin template draw publishes one editable project and its matching PNG."""
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4

import numpy as np
from PIL import Image

from . import bootstrap
from .origin_controller import OriginController, ltquote
from .plot_inputs import prepare_curves
from .plot_manager import PlotManager
from .curve_styles import reference_colors
from .plot_record import RECORD_NAME, make_record
from .runtime_paths import write_json


@dataclass(frozen=True)
class PlotResult:
    project: Path
    image: Path
    graph: str = ''


def verify_graph(c, project, graph, curves, links):
    # Reopen the saved project and verify data columns, lengths and plot count.
    c.load(project);c.activate(graph);c.execute('layer -c;')
    if int(c.number('count') or 0)!=len(curves):raise RuntimeError('工程重开后曲线数不一致')
    expected_layers=sorted(set(link['layer'] for link in links))
    is_eis = curves[0]['kind'] == 'eis'
    if int(c.number('page.nlayers'))!=len(expected_layers):raise RuntimeError('工程重开后图层数不一致')
    for li in expected_layers:
        c.activate(graph,li);c.execute('layer -c;')
        if int(c.number('count') or 0)!=sum(link['layer']==li for link in links):raise RuntimeError('工程重开后图层曲线数不一致')
        if is_eis:
            from .eis_inset import layer_aspect
            span_x = c.number('layer.x.to') - c.number('layer.x.from')
            span_y = c.number('layer.y.to') - c.number('layer.y.from')
            if not np.isclose(span_x / span_y, layer_aspect(c), rtol=.006):
                raise RuntimeError(f'工程重开后 EIS 第 {li} 层横纵轴的每欧姆长度不一致。')
            if c.number('layer.isisometric') != 1:
                raise RuntimeError('工程重开后 EIS 图层没有保留等比例设置。')
    c.activate(graph, 1)
    for axis, label in zip(('x', 'y'), curves[0]['analysis'].get('visible_axes', ())):
        if c.number(label + '.show') != 1 or c.string(label + '.text$') != curves[0][axis + '_title']:
            raise RuntimeError(f'工程重开后 {axis.upper()} 轴标题或单位发生变化。')
    for axis in ('x', 'y'):
        low, high = c.number(f'layer.{axis}.from'), c.number(f'layer.{axis}.to')
        if not np.isfinite([low, high]).all() or high <= low:
            raise RuntimeError(f'工程重开后 {axis.upper()} 轴范围无效。')
        for curve in curves:
            values = curve[axis]
            tol = max(abs(low), abs(high), 1e-12) * 1e-8
            if min(values) < low - tol or max(values) > high + tol:
                raise RuntimeError(f'工程重开后 {axis.upper()} 轴范围截断了实测数据。')
    checked_books = set()
    colors = reference_colors(curves)
    for link in links:
        curve_index = link.get('curve_index',link['plot']-1)
        p=curves[curve_index]
        bk=link['x'].split(']')[0][1:]
        c.activate(graph,link['layer'])
        c.execute(f'range apTrace=[{graph}]{link["layer"]}!{link["plot"]};get apTrace -c apColor;')
        if c.number('apColor') != colors[curve_index]:
            raise RuntimeError('工程重开后曲线颜色与参考 OPJ 不一致。')
        c.execute(f'apSourceX$=%({link["plot"]}X,@D); apSourceY$=%({link["plot"]}Y,@D);')
        if c.string('apSourceX$')!=bk+'_A' or c.string('apSourceY$')!=bk+'_B':raise RuntimeError('工程重开后曲线关联到错误数据列')
        c.execute(f'range apX=[{bk}]1!1; range apY=[{bk}]1!2;')
        source_rows = link.get('source_indices')
        count = len(p['x']) if source_rows is None else len(source_rows)
        if int(c.number('apX.nrows') or 0)!=count:raise RuntimeError('工程重开后数据行数不一致')
        first, last = link.get('plot_rows', (1, count))
        if p['kind'] == 'rate':
            from .rate_curves import worksheet_details
            c.execute('get apTrace -pt apType;get apTrace -b apFirst;get apTrace -e apLast;')
            if [c.number('apType'), c.number('apFirst'), c.number('apLast')] != [201, first, last]:
                raise RuntimeError('工程重开后倍率散点或显示圈数不一致。')
            for name, caption, x, y, _, angle in p['analysis'].get('rate_annotations', []):
                if (c.string(name+'.text$') != caption or c.number(name+'.show') != 1 or c.number(name+'.rotate') != angle or
                        not np.allclose([c.number(name+'.x'), c.number(name+'.y')], [x,y], rtol=1e-4, atol=.02)):
                    raise RuntimeError(f'工程重开后倍率标注 {caption} 发生变化。')
            expected = [p['x'], p['y'], *(v for _, _, v in worksheet_details(p))]
            for ci, values in enumerate(expected):
                actual = np.asarray(c.read_column(bk, ci, count), dtype=float).ravel()
                if actual.shape != values.shape or not np.allclose(actual, values, rtol=1e-10, atol=1e-12):
                    raise RuntimeError(f'工程重开后 {bk} 第 {ci+1} 列与逐圈数据不一致。')
            continue
        if is_eis:
            c.execute(f'range apTrace=[{graph}]{link["layer"]}!{link["plot"]};get apTrace -b apFirst;get apTrace -e apLast;'
                      'get apTrace -pt apType;get apTrace -d apDash;')
            if c.number('apType') != 202 or c.number('apDash') != 0:
                raise RuntimeError('工程重开后 EIS 实测标记或实线样式发生变化。')
            if [c.number('apFirst'), c.number('apLast')] != [first, last]:
                raise RuntimeError('工程重开后 EIS 曲线的实测频点范围不一致。')
            if bk not in checked_books:
                for ci,key in enumerate(('x','y','frequency_hz')):
                    if p.get(key) is None:
                        continue
                    values = p[key] if source_rows is None else p[key][source_rows]
                    actual = np.asarray(c.read_column(bk, ci, count), dtype=float).reshape(-1)
                    if actual.shape != values.shape or not np.allclose(actual, values, rtol=1e-10, atol=1e-12):
                        raise RuntimeError(f'工程重开后 {bk} 的 {key} 列与 EIS 实测数据不一致。')
                checked_books.add(bk)
            continue
        for ci, axis in enumerate(('x', 'y')):
            actual = np.asarray(c.read_column(bk, ci, count), dtype=float).ravel()
            expected = p[axis]
            if actual.shape != expected.shape or not np.allclose(actual, expected, rtol=1e-10, atol=1e-12):
                raise RuntimeError(f'工程重开后 {axis.upper()} 数据列与原曲线不一致。')
    inset=curves[0]['analysis'].get('inset',{})
    if inset.get('enabled'):
        c.activate(graph,inset['layer'])
        for key,value in inset['page_geometry'].items():
            if not np.isclose(c.number('layer.'+key),value,rtol=1e-6,atol=.02):raise RuntimeError('工程重开后小图位置发生变化')
        for axis in ['x','y']:
            for prop,value in zip(['from','to'],inset['zoom'][axis]):
                if not np.isclose(c.number('layer.'+axis+'.'+prop),value):raise RuntimeError('工程重开后小图放大范围发生变化')
        for name,position in inset['title_positions'].items():
            for prop,value in zip(['x','y'],position):
                if not np.isclose(c.number(name+'.'+prop),value,rtol=1e-5,atol=.02):raise RuntimeError('工程重开后小图标题位置发生变化')
    c.activate(graph,1)


def publish_result(project, preview, output, name, record=None):
    final = output / (name + '_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    # Publish files under the output directory's normal permissions rather
    # than moving the restricted working directory into the result location.
    pending = output / ('.发布_' + uuid4().hex)
    pending.mkdir()
    try:
        shutil.copyfile(project, pending / project.name)
        shutil.copyfile(preview, pending / preview.name)
        if record is not None:
            write_json(pending / RECORD_NAME, record)
        pending.rename(final)
    finally:
        shutil.rmtree(pending, ignore_errors=True)
    return PlotResult(final / project.name, final / preview.name)


def render_plot(entries, kind, template_path=None, template_graph=None, output_root=None, *, checkpoint=None, curves=None, controller=None):
    report = checkpoint or (lambda stage: None)
    report('准备曲线')
    curves = curves if curves is not None else prepare_curves(entries, kind)
    first_file = entries[0][0].path
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', entries[0][0].source_path.stem)[:45].strip(' .') or '数据'
    if len(curves) > 1:
        stem += f'_等{len(curves)}条'
    suffix = {'gcd':'GCD_末圈充放电', 'gcd_discharge':'GCD_仅放电'}.get(kind, kind.upper())
    name = stem + '_' + (Path(template_path).stem[:35] if template_path else suffix)
    output = Path(output_root) if output_root else first_file.parent / '绘图结果'
    try:
        output.mkdir(parents=True, exist_ok=True)
        staging = tempfile.TemporaryDirectory(dir=output, prefix='.绘图_', ignore_cleanup_errors=True)
    except PermissionError:
        if output_root:
            raise
        output = bootstrap.ROOT / '绘图结果'
        output.mkdir(parents=True, exist_ok=True)
        staging = tempfile.TemporaryDirectory(dir=output, prefix='.绘图_', ignore_cleanup_errors=True)
    with staging as working:
        stage = Path(working)
        ready = stage / 'result'
        ready.mkdir()
        if controller is None:
            report('连接 Origin')
        with (OriginController() if controller is None else nullcontext(controller)) as c:
            report('写入数据并绘制图页')
            manager = PlotManager(c)
            graph, links, _ = manager.draw(curves, stage, {
                'template_path':template_path, 'template_graph':template_graph,
            })
            c.activate(graph)
            project = ready / (name + ('.opju' if c.op else '.opj'))
            preview = ready / (name + '.png')
            report('保存可编辑工程')
            c.save(project)
            report('导出 600 DPI 图片')
            c.execute(f'expGraph type:=png path:={ltquote(ready)} filename:={ltquote(name)} '
                      'overwrite:=replace theme:="" tr2.PNG.dotsperinch:=600;')
            if not preview.is_file():
                raise RuntimeError('Origin 未生成预览图。')
            with Image.open(preview) as image:
                if image.format != 'PNG' or min(image.size) < 2:
                    raise RuntimeError('Origin 导出的预览图无效。')
                image.verify()
            report('重新打开工程并核对曲线')
            verify_graph(c, project, graph, curves, links)
            c.release_project()
            record = make_record(kind, graph, entries, curves, manager.template_path,
                                 bool(template_path), project, preview, c.version)
        report('发布已校验的结果')
        saved = publish_result(project, preview, output, name, record)
        return PlotResult(saved.project, saved.image, graph)

