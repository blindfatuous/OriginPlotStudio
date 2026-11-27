"""Create redistributable Origin templates using only synthetic seed data."""
import json
from pathlib import Path
import sys
import numpy as np


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio_engine.origin_controller import OriginController
from studio_engine.template_inspector import inspect_project


def build_template(controller, target, definition, kind):
    controller.release_project()
    book = controller.write_sheet('StyleSeed', [[0., 1., 2., 3.], [0., 1., .6, .8]], ['X', 'Series'])
    graph = definition['graph']
    plot_type = 201 if kind in ('rate', 'capacitance') else 202 if kind == 'eis' else 200
    controller.execute(
        f'plotxy iy:=[{book}]1!(1,2) plot:={plot_type} ogl:=[<new template:=origin name:={graph}>];'
    )
    controller.activate(graph)
    controller.execute(
        'layer.unit=1;layer.left=17;layer.top=12;layer.width=74;layer.height=72;'
        'range apSeed=1;set apSeed -w 1500;set apSeed -d 0;'
        'legend.font=font(Times New Roman);legend.fsize=16;'
    )
    for axis in ('x', 'y'):
        controller.execute(f'layer.{axis}.label.font=font(Times New Roman);layer.{axis}.label.pt=16;')
    for axis in ('x', 'y', 'x2', 'y2'):
        controller.execute(f'layer.{axis}.thickness=1.3;')
    for default, axis in [('XB', 'x'), ('YL', 'y')]:
        controller.execute(f'{default}.font=font(Times New Roman);{default}.fsize=20;')
        name = definition.get('axis_labels', {}).get(axis)
        if name:
            controller.execute(f'{default}.name$="{name}";')
    if kind == 'rate':
        controller.execute('label -n Text2 "Stage";Text2.font=font(Times New Roman);Text2.fsize=14;')
    controller.save(target)
    inspection = inspect_project(controller, target)
    assert len(inspection['workbooks']) == len(inspection['graphs']) == 1
    assert inspection['workbooks'][0]['name'] == book
    np.testing.assert_array_equal(np.asarray(controller.read_column(book, 0, 4)).ravel(), [0., 1., 2., 3.])
    np.testing.assert_array_equal(np.asarray(controller.read_column(book, 1, 4)).ravel(), [0., 1., .6, .8])
    layer = inspection['graphs'][0]['layers'][0]
    assert inspection['graphs'][0]['name'] == graph
    assert len(layer['plots']) == 1 and layer['plots'][0]['plot_type'] == plot_type
    assert set(definition.get('axis_labels', {}).values()) <= {item['name'] for item in layer['graphic_objects']}
    plot_keys = ('source_y', 'plot_type', 'line_color', 'line_width', 'line_style',
                 'line_connection', 'symbol_kind', 'symbol_size')
    object_keys = ('name', 'text', 'font', 'font_size')
    return {
        'sha256': inspection['sha256'],
        'graphs': [{
            'name': graph,
            'layers': [{
                'plots': [{key: item[key] for key in plot_keys} for item in layer['plots']],
                'graphic_objects': [{key: item[key] for key in object_keys} for item in layer['graphic_objects']],
            }],
        }],
    }


def main():
    engine = ROOT / 'studio_engine'
    templates = engine / 'release_templates'
    templates.mkdir(exist_ok=True)
    config = json.loads((engine / 'config.json').read_text(encoding='utf-8'))
    manifest = {}
    with OriginController() as controller:
        for kind, definition in config['templates'].items():
            target = templates / Path(definition['file']).name
            manifest[kind] = build_template(controller, target, definition, kind)
            print(target.name, flush=True)
    (engine / 'release_template_manifest.json').write_text(
        json.dumps({'templates': manifest}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )


if __name__ == '__main__':
    main()
