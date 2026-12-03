"""The five-color reference palette for the built-in and custom templates."""
import re
from itertools import chain, cycle

# Colors read from both layers of the five-sample EIS reference project.
REFERENCE_RGB = ((47, 54, 64), (20, 99, 157), (181, 73, 18), (0, 123, 99), (132, 73, 145))
REFERENCE_SAMPLES = ('0', '25', '50', '75', '100')


def reference_sample(ds):
    if ds is None:
        return None
    explicit = ds.metadata.get('sample_name') or ds.metadata.get('sample_label')
    names = (explicit,) if explicit else (ds.sheet, ds.source_path.stem, ds.source_path.parent.name)
    for name in names:
        token = str(name).strip().casefold().replace('％', '%')
        if token in ('对照', '对照组', 'control'):
            return 0
        match = re.fullmatch(r'(?:wp[-_ ]*|hmta[-_ ]*)?(0|25|50|75|100)(?:\.0+)?\s*%?'
                             r'(?:[-_ ]*(?:对照组|hmta|qqt|组))?', token)
        if match:
            return REFERENCE_SAMPLES.index(match[1])
    return None


def reference_colors(curves):
    groups = [reference_sample(p.get('dataset')) for p in curves]
    # A series of scan rates/current densities for just one sample needs its own color sequence.
    if len(groups) > 1 and len(set(groups)) == 1:
        groups = [None] * len(groups)
    available = [i for i in range(len(REFERENCE_RGB)) if i not in groups]
    fallback = chain(available, cycle(range(len(REFERENCE_RGB))))
    return [origin_color(REFERENCE_RGB[g if g is not None else next(fallback)]) for g in groups]

def origin_color(rgb):
    return 16777216 + int(rgb[0]) + 256 * int(rgb[1]) + 65536 * int(rgb[2])
