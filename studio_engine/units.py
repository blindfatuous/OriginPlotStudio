"""Input units, their dimensions, and conversion to the units used on plots."""
import math
import re
import unicodedata


SCALE = {
    'V': 1, 'mV': 1e-3, 'A': 1, 'mA': 1e-3, 'µA': 1e-6,
    'A/g': 1, 'mA/g': 1e-3, 'µA/g': 1e-6, 'F/g': 1, 'mF/g': 1e-3, 'µF/g': 1e-6,
    'mAh/g': 1, 'Ah/g': 1000, 'µAh/g': 1e-3, 'mAh': 1, 'Ah': 1000, 'µAh': 1e-3,
    's': 1, 'ms': 1e-3, 'min': 60, 'deg': 1, 'rad': 180 / math.pi,
    'Ohm': 1, 'kOhm': 1e3, 'MOhm': 1e6, 'mOhm': 1e-3, 'µOhm': 1e-6,
    '圈数': 1, '原始强度': 1, '原始数值': 1,
}
IMPEDANCE = ('Ohm', 'kOhm', 'MOhm', 'mOhm', 'µOhm')
CURRENT_DENSITY = ('A/g', 'mA/g', 'µA/g')
SPECIFIC_CAPACITY = ('mAh/g', 'Ah/g', 'µAh/g')
CAPACITY = ('mAh', 'Ah', 'µAh')
CAPACITANCE = ('F/g', 'mF/g', 'µF/g')
UNITS = {
    'potential': ('V', 'mV'), 'current': ('A', 'mA', 'µA', *CURRENT_DENSITY),
    'current_density': CURRENT_DENSITY, 'capacitance': CAPACITANCE,
    'rate_value': (*SPECIFIC_CAPACITY, *CAPACITY, *CAPACITANCE),
    'time': ('s', 'ms', 'min'), 'cycle': ('圈数',), 'two_theta': ('deg', 'rad'),
    'intensity': ('原始强度',), 'z_real': IMPEDANCE,
    'z_imag': tuple(f'{sign} / {unit}' for sign in ('Im(Z)', '-Im(Z)') for unit in IMPEDANCE),
    'x': ('原始数值',), 'y': ('原始数值',),
}


def _key(text):
    text = unicodedata.normalize('NFKC', text).strip().replace('−', '-')
    text = re.sub(r'[Ωω]|(?i:ohms?)', 'Ohm', text)
    text = re.sub(r'[\s·⋅*^]', '', text)
    text = re.sub(r'^[uμ](?=[AF]|Ohm)', 'µ', text)
    return re.sub(r'g-1$', '/g', text)


# Capacity is a different physical quantity. Recognize it so the mapping
# dialog cannot relabel it as capacitance even when a unit is chosen by hand.
_KNOWN = {_key(unit): unit for unit in SCALE}
_KNOWN.update({name: 's' for name in ('sec', 'secs', 'second', 'seconds')})
_KNOWN.update({name: 'deg' for name in ('°', 'degree', 'degrees')})
_KNOWN.update({'radian': 'rad', 'radians': 'rad', 'KOhm': 'kOhm'})
_QUANTITY_WORDS = re.compile(
    r'(?:specific|gravimetric|mass specific) capacitance|current density|scan rate|'
    r'(?:elapsed|test|step) time|(?:real|imaginary) impedance|(?:two|2) (?:theta|θ)', re.I)


def declared_unit(label):
    """Match an entire unit field, including its SI prefix and denominator."""
    text = unicodedata.normalize('NFKC', str(label)).strip()
    direct = _KNOWN.get(_key(text))
    if direct:
        return direct
    if re.search(r'\bor\b|或者|[|,;，；]', text, re.I):
        return None
    # Re(Z) (µΩ), Specific capacitance [mF g^-1], Potential (V), etc.
    bracket = re.search(r'[\[(]([^\[\]()]+)[\])]\s*$', text)
    if bracket:
        unit = _KNOWN.get(_key(bracket[1]))
        preceding = re.findall(r'[\[(]([^\[\]()]+)[\])]', text[:bracket.start()])
        earlier = {_KNOWN.get(_key(field)) for field in preceding}
        if earlier - {None, unit}:
            return None
        return unit
    # CHI and other instruments write a quantity, a slash, then the full unit.
    prefix, slash, unit = text.partition('/')
    if slash and _key(prefix) not in _KNOWN:
        match = _KNOWN.get(_key(unit))
        if match:
            return match
    # Only strip the quantity name. Retrying progressively shorter suffixes
    # could turn an unsupported "nano Ω" field into plain Ω.
    for boundary in re.finditer(r'\s+', text):
        quantity = text[:boundary.start()]
        if not _QUANTITY_WORDS.fullmatch(quantity) and (
            any(c.isspace() for c in quantity) or '/' in quantity or len(quantity) == 1 and quantity not in ('E','I','Z','t','j')
        ):
            continue
        match = _KNOWN.get(_key(text[boundary.end():]))
        if match:
            return match
    return None


def input_unit(role, selected):
    return selected.split(' / ')[-1] if role == 'z_imag' else selected
