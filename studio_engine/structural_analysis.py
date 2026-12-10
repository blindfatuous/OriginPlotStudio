"""Nyquist and XRD transformations retain every measured point and sign."""
import re
import numpy as np
from .data_importer import values,unit_factor,NeedsInput
from . import rust_core

def frequency_in_hz(ds):
    """Only label frequencies in Hz when the source actually specifies its unit."""
    column = ds.mapping.get('frequency')
    if not column:
        return None
    frequencies = values(ds, 'frequency')
    if np.any(frequencies <= 0):
        raise NeedsInput('EIS 频率必须大于零。', ds)
    label = ds.metadata.get('input_units', {}).get('frequency', column)
    unit = re.search(r'(?<![A-Za-z])([kKmMµμu]?)[Hh][Zz](?![A-Za-z])', label)
    if unit:
        factor = {'':1, 'k':1e3, 'K':1e3, 'm':1e-3, 'M':1e6, 'µ':1e-6, 'μ':1e-6, 'u':1e-6}
        return frequencies * factor[unit.group(1)]
    return None

def process_structural(ds,params,kind):
    label=params.get('sample') or ds.metadata.get('sample_name') or (ds.source_path.stem if kind=='xrd' else ds.source_path.parent.name)
    label=params.get('series_labels',{}).get(str(ds.path),label)
    meta={'kind':kind,'source':str(ds.source_path),'source_sheet':ds.sheet,'source_sha256':ds.metadata['sha256'],'mapping':ds.mapping,'metadata':ds.metadata,'raw_points':len(ds.frame),'selected_source_rows':ds.frame.source_row.astype(int).tolist()}
    if kind=='eis':
        real, imaginary = values(ds, 'z_real'), values(ds, 'z_imag')
        real_factor, imaginary_factor = unit_factor(ds, 'z_real'), unit_factor(ds, 'z_imag')
        imag_col=ds.mapping['z_imag'].strip().replace('−','-').replace('－','-')
        convention=params.get('eis_imaginary','auto')
        if convention=='auto' and not any(s in imag_col.lower() for s in ['im','z"',"z''",'z″',"z′′"]):raise NeedsInput('虚部列名未说明 Z″ 还是 -Z″，请在主界面选择 EIS 虚部口径。',ds)
        stored_negative=imag_col.startswith('-') or 'negative' in imag_col.lower() or '-im' in imag_col.lower()
        if convention=='negative_imaginary':stored_negative=True
        if convention=='imaginary':stored_negative=False
        frequencies = frequency_in_hz(ds)
        if rust_core.enabled():
            try:
                result = rust_core.calculate(
                    'impedance', real=real.tolist(), imaginary=imaginary.tolist(),
                    real_factor=real_factor, imaginary_factor=imaginary_factor,
                    stored_negative=stored_negative,
                    frequency=frequencies.tolist() if frequencies is not None else None,
                    frequency_factor=1.0,
                )
            except ValueError as exc:
                raise NeedsInput(str(exc), ds) from exc
            x, y = np.asarray(result['x']), np.asarray(result['y'])
        else:
            x = real * real_factor
            raw = imaginary * imaginary_factor
            y = raw if stored_negative else -raw
        meta.update({'nyquist_y':'-Im(Z), Ohm','source_imaginary_convention':'negative_imaginary' if stored_negative else 'imaginary','imaginary_multiplier':1 if stored_negative else -1,'negative_branch_points':int(np.sum(y<0)),'fit_performed':False})
        if frequencies is not None:
            meta['frequency_column']=ds.mapping['frequency']
            meta['frequency_range_hz'] = [float(frequencies.min()), float(frequencies.max())]
        return {'kind':kind,'x':x,'y':y,'frequency_hz':frequencies,'label':label,
                'x_title':'Z′ (Ω)','y_title':'-Z″ (Ω)','analysis':meta,'dataset':ds,'selected':np.arange(len(x))}
    x=values(ds,'two_theta')*unit_factor(ds,'two_theta');raw=values(ds,'intensity')
    mode=params.get('xrd_normalization','max')
    if mode not in ('max', 'raw'):
        raise NeedsInput('XRD 归一化可选 max 或 raw。', ds)
    if rust_core.enabled():
        try:
            normalized, factor = rust_core.calculate('xrd', x=x.tolist(), intensity=raw.tolist(),
                                                      normalize=mode == 'max')
        except ValueError as exc:
            raise NeedsInput(str(exc), ds) from exc
        y = np.asarray(normalized)
    elif np.any(np.diff(x) <= 0):
        raise NeedsInput('XRD 的 2θ 列必须严格递增；不自动排序或删点。', ds)
    elif mode=='max':
        factor=float(np.max(raw))
        if factor<=0:raise NeedsInput('XRD 最大强度不为正，无法按最大值归一化。',ds)
        y=raw/factor
    else:factor=1.;y=raw.copy()
    meta.update({'normalization':mode,'normalization_divisor':factor,'formula':'I/max(I)' if mode=='max' else 'I','background_subtraction':False,'smoothing':False,'display_offset':0.})
    return {'kind':kind,'x':x,'y':y,'raw_y':raw,'label':label,'x_title':'2θ (°)','y_title':'Normalized intensity + offset (a.u.)' if mode=='max' else 'Intensity + offset (a.u.)','analysis':meta,'dataset':ds,'selected':np.arange(len(x))}
