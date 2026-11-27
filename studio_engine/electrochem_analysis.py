"""Traceable, unsmoothed electrochemical interval analysis."""
import numpy as np
from .data_importer import NeedsInput

def turning_points(v):
    delta=np.diff(v)
    if not np.isfinite(v).all() or np.ptp(v)<=0: raise NeedsInput('电压没有有效变化。')
    sign=np.sign(delta)
    # Plateaus retain the preceding branch direction; measured points are kept.
    for i in range(1,len(sign)):
        if sign[i]==0: sign[i]=sign[i-1]
    nonzero=np.flatnonzero(sign)
    if not len(nonzero): raise NeedsInput('电压没有有效变化。')
    sign[:nonzero[0]]=sign[nonzero[0]]
    turns=(np.flatnonzero(sign[1:]!=sign[:-1])+1).tolist()
    return [0]+turns+[len(v)-1]
