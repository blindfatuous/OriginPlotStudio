"""Verify all built-in plots using the Origin resources bundled by the release spec."""
import argparse
from contextlib import nullcontext
import csv
import json
from pathlib import Path
import shutil
import sys
import tempfile
import traceback

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_engine import bootstrap
from studio_engine.data_importer import load_file
from studio_engine.origin_controller import OriginController
from studio_engine.plot_inputs import suggest
from studio_engine.plot_output import render_plot

CONTRACT = {
    'cv': (['Potential (V)', 'Current (A)'], ['V', 'A'], ['cv-qa'], [5]),
    'gcd': (['Time (s)', 'Potential (V)'], ['s', 'V'], ['gcd-qa'], [6]),
    'gcd_discharge': (['Time (s)', 'Potential (V)'], ['s', 'V'], ['gcd-qa'], [3]),
    'capacitance': (['Current density (A/g)', 'Specific capacitance (F/g)'],
                    ['A/g', 'F/g'], ['cap-qa'], [3]),
    'rate': (['Cycle number', 'Specific capacity (mAh/g)'], ['', 'mAh/g'], ['rate-qa'], [6]),
    'eis': (['Z′ (Ω)', '-Z″ (Ω)'], ['Ω', 'Ω'], ['0-对照组', '100'], [48, 48]),
    'xrd': (['2θ (°)', 'Normalized intensity + offset (a.u.)'], ['°', 'a.u.'], ['wp25', 'wp100'], [241, 241]),
}


def csv_file(folder, name, header, rows, preamble=''):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        stream.write(preamble)
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def fixtures(folder):
    cv = csv_file(folder, 'cv-qa.csv', ['Potential (V)', 'Current (mA)'],
                  zip([0,.5,1,.5,0,.5,1,.5,0,.5,1,.5], range(12)),
                  'Cyclic Voltammetry\nLow E (V) = 0\nHigh E (V) = 1\n')
    gcd = csv_file(folder, 'gcd-qa.csv', ['Elapsed Time (s)', 'Potential (V)'],
                   zip(range(15), [0,.5,1,.8,.4,0,.5,1,.75,.3,0,.4,1,.8,.45]),
                   'Chronopotentiometry\nLow E (V) = 0\nHigh E (V) = 1\n')
    cap = csv_file(folder, 'cap-qa.csv', ['Current density (A/g)', 'Specific capacitance (mF/g)'],
                   [(1,2000),(2,1500),(4,1200)])
    rate = csv_file(folder, 'rate-qa.csv', ['Cycle', 'Discharge capacity (mAh/g)', 'Current density (A/g)'],
                    [(1,112,1),(2,109,1),(3,96,2),(4,94,2),(5,83,4),(6,80,4)])
    freq = np.geomspace(100000, .05, 48)
    phase = np.linspace(0, np.pi, len(freq))
    curve_x = 2 + (1 - np.cos(phase)) * 3 + np.maximum(0, phase-1.8) ** 1.6 * 27
    curve_y = np.sin(phase) * 3 + np.maximum(0, phase-1.8) ** 1.5 * 75
    eis = [csv_file(folder / name, 'EIS.txt', ['Frequency (Hz)', "Z' (Ohm)", "-Z'' (Ohm)"],
                    zip(freq, curve_x * scale, curve_y * scale))
           for name, scale in [('0-对照组', 1), ('100', .85)]]
    angle = np.linspace(10, 90, 241)
    xrd = [csv_file(folder, name + '.csv', ['2theta (deg)', 'Intensity'], zip(
        angle, 12 + 120 * np.exp(-((angle-position)/5)**2) + 15 * np.exp(-((angle-44)/3)**2)))
           for name, position in [('wp25', 25), ('wp100', 26)]]
    return {'cv': [cv], 'gcd': [gcd], 'gcd_discharge': [gcd], 'capacitance': [cap],
            'rate': [rate], 'eis': eis, 'xrd': xrd}


def verify(mode, project, image, *, controller=None, reverse_xrd=False):
    expected_axes, expected_units, labels, points = CONTRACT[mode]
    if mode == 'xrd' and reverse_xrd:
        labels, points = labels[::-1], points[::-1]
    with Image.open(image) as rendered:
        assert min(rendered.size) >= 400 and rendered.format == 'PNG', rendered.size
        assert all(abs(dpi - 600) < 1 for dpi in rendered.info.get('dpi', (0, 0))), rendered.info.get('dpi')
        size = list(rendered.size)
    with (OriginController() if controller is None else nullcontext(controller)) as c:
        c.load(project)
        graph, = c.graphs()
        c.activate(graph)
        layers = int(c.number('page.nlayers'))
        assert layers == (2 if mode == 'eis' else 1), layers
        c.execute('layer -c;')
        assert int(c.number('count')) == len(labels)
        axes = ('APRateX', 'APRateY') if mode == 'rate' else ('APAxisX', 'APAxisY')
        assert [c.string(axis+'.text$') for axis in axes] == expected_axes
        assert [c.number(axis+'.show') for axis in axes] == [1, 1]
        bounds = [[c.number(f'layer.{axis}.{side}') for side in ('from', 'to')] for axis in 'xy']
        legend = c.string('legend.text$')
        for i, label in enumerate(labels, 1):
            if mode == 'xrd':
                assert label in c.string(f'APSample{i}.text$')
            else:
                assert label in legend
            c.execute(f'range apVerify=[{graph}]1!{i};get apVerify -d apDash;get apVerify -pt apType;')
            assert c.number('apDash') == 0, mode
            if mode in ('rate', 'eis'):
                assert c.number('apType') == (201 if mode == 'rate' else 202), mode
            c.execute(f'apSheet$=%({i}Y,@D);')
            book = c.string('apSheet$').rsplit('_', 1)[0]
            c.execute(f'win -a {book};')
            units = [c.string(f'wks.col{j}.unit$') for j in (1, 2)]
            assert units == expected_units, (mode, units)
            c.execute(f'range apX=[{book}]1!1;')
            assert c.number('apX.nrows') == points[i-1], (mode, label)
            for j in (0, 1):
                values = np.asarray(c.read_column(book, j, points[i-1]), dtype=float)
                assert np.min(values) >= bounds[j][0] - 1e-8 and np.max(values) <= bounds[j][1] + 1e-8
            c.activate(graph)
        c.release_project()
        return {'origin': c.version, 'backend': c.backend, 'project': str(project), 'image': str(image),
                'pixels': size, 'graph': graph, 'layers': layers, 'labels': labels, 'axes': expected_axes,
                'ranges': bounds, 'points': points, 'units': expected_units}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--fixtures-only', action='store_true')
    parser.add_argument('--mode', choices=CONTRACT, help='Verify a single drawing mode.')
    options = parser.parse_args()
    target = options.output.resolve()
    target.mkdir(parents=True, exist_ok=True)
    sources = fixtures(target / 'fixtures')
    if options.fixtures_only:
        return
    records = {}
    resource_root = bootstrap.RESOURCE_ROOT
    try:
        with tempfile.TemporaryDirectory(prefix='origin-release-qa-') as folder:
            mirror = Path(folder)
            for name in ('config.json', 'release_template_manifest.json'):
                shutil.copy2(resource_root / name, mirror / name)
            shutil.copytree(resource_root / 'release_templates', mirror / 'release_templates')
            bootstrap.RESOURCE_ROOT = mirror
            with OriginController() as controller:
                for mode, paths in sources.items():
                    if options.mode and mode != options.mode:
                        continue
                    try:
                        data = [entry for path in paths for entry in load_file(path)]
                        result = render_plot([(ds, suggest(ds, mode)) for ds in data], mode, output_root=target / 'graphs',
                                             controller=controller)
                        records[mode] = verify(mode, result.project, result.image, controller=controller)
                        print(mode, result.project.name, flush=True)
                    except Exception as exc:
                        records[mode] = {'error': repr(exc)}
                        print(mode, repr(exc), flush=True)
                        traceback.print_exc()
                    (target / 'report.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
    finally:
        bootstrap.RESOURCE_ROOT = resource_root
    if any('error' in record for record in records.values()):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
