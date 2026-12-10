//! Physical Nyquist scale and inset placement relative to the measured curves.
use crate::cycles::bounds;
use serde::{Deserialize, Serialize};

pub type Rect = [f64; 4];

#[derive(Deserialize)]
pub struct Curve {
    pub x: Vec<f64>,
    pub y: Vec<f64>,
    pub frequency_hz: Option<Vec<f64>>,
}

fn tick_step(target: f64) -> f64 {
    let decade = 10.0_f64.powf(target.log10().floor());
    [1.0, 2.0, 2.5, 5.0, 10.0]
        .into_iter()
        .map(|factor| factor * decade)
        .min_by(|a, b| (a / target).ln().abs().total_cmp(&(b / target).ln().abs()))
        .unwrap()
}

#[derive(Serialize)]
pub struct Axes {
    pub x: [f64; 3],
    pub y: [f64; 3],
}

pub fn equal_scale(x: &[f64], y: &[f64], aspect: f64, full: bool) -> Result<Axes, String> {
    let (mut xmin, mut xmax) = bounds(x)?;
    let (mut ymin, mut ymax) = bounds(y)?;
    if !aspect.is_finite() || aspect <= 0.0 {
        return Err("EIS 图层长宽比无效。".into());
    }
    if full {
        (xmin, xmax, ymin, ymax) = (xmin.min(0.0), xmax.max(0.0), ymin.min(0.0), ymax.max(0.0));
    }
    let mut span = ((xmax - xmin) / aspect).max(ymax - ymin);
    if span == 0.0 {
        span = 0.1 * (xmin.abs() / aspect).max(ymin.abs());
        if span == 0.0 {
            span = 1.0;
        }
    }
    if !span.is_finite() {
        return Err("EIS 坐标范围溢出。".into());
    }
    let step = tick_step(span * aspect.min(1.0) / if full { 5.0 } else { 3.4 });
    let gap = 0.055 * span;
    let (mut xlow, xhigh) = (xmin - gap * aspect, xmax + gap * aspect);
    let (mut ylow, yhigh) = (ymin - gap, ymax + gap);
    let height;
    if full {
        let grid = step / 5.0;
        xlow = if xmin == 0.0 {
            0.0
        } else {
            (xlow / grid).floor() * grid
        };
        ylow = if ymin == 0.0 {
            0.0
        } else {
            (ylow / grid).floor() * grid
        };
        height = (((xhigh - xlow) / aspect).max(yhigh - ylow) / grid).ceil() * grid;
    } else {
        height = ((xhigh - xlow) / aspect).max(yhigh - ylow);
        xlow = (xmin + xmax - height * aspect) / 2.0;
        if xmin >= 0.0 {
            xlow = xlow.max(0.0);
        }
        ylow = (ymin + ymax - height) / 2.0;
    }
    Ok(Axes {
        x: [xlow, xlow + height * aspect, step],
        y: [ylow, ylow + height, step],
    })
}

fn crosses(x: [f64; 2], y: [f64; 2], [left, bottom, right, top]: Rect) -> bool {
    let (dx, dy) = (x[1] - x[0], y[1] - y[0]);
    let (mut enter, mut exit): (f64, f64) = (0.0, 1.0);
    for (p, q) in [
        (-dx, x[0] - left),
        (dx, right - x[0]),
        (-dy, y[0] - bottom),
        (dy, top - y[0]),
    ] {
        if p == 0.0 && q < 0.0 {
            return false;
        }
        if p < 0.0 {
            enter = enter.max(q / p);
        } else if p > 0.0 {
            exit = exit.min(q / p);
        }
    }
    enter <= exit
}

fn hits_curve(x: &[f64], y: &[f64], rect: Rect) -> bool {
    if x.len() == 1 {
        return rect[0] <= x[0] && x[0] <= rect[2] && rect[1] <= y[0] && y[0] <= rect[3];
    }
    x.windows(2)
        .zip(y.windows(2))
        .any(|(x, y)| crosses([x[0], x[1]], [y[0], y[1]], rect))
}

fn intersects(a: Rect, b: Rect) -> bool {
    a[0] <= b[2] && a[2] >= b[0] && a[1] <= b[3] && a[3] >= b[1]
}

#[derive(Serialize)]
pub struct Placement {
    position: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    rectangle: Option<Rect>,
    #[serde(skip_serializing_if = "Option::is_none")]
    reserved_rectangle: Option<Rect>,
    main_curve_overlap: bool,
    outside_main: bool,
}

pub fn placement(
    curves: Vec<Curve>,
    limits: Rect,
    legend: Option<Rect>,
) -> Result<Placement, String> {
    let [xf, xt, yf, yt] = limits;
    if xt <= xf || yt <= yf || curves.iter().any(|curve| curve.x.len() != curve.y.len()) {
        return Err("EIS 数据形状或坐标范围无效。".into());
    }
    let normalized: Vec<_> = curves
        .into_iter()
        .map(|curve| {
            let x: Vec<_> = curve.x.into_iter().map(|v| (v - xf) / (xt - xf)).collect();
            let y: Vec<_> = curve.y.into_iter().map(|v| (v - yf) / (yt - yf)).collect();
            (x, y)
        })
        .collect();
    for (position, right, lower) in [
        ("bottom_right", true, true),
        ("top_left", false, false),
        ("top_right", true, false),
        ("bottom_left", false, true),
    ] {
        for (width, height) in [(0.48, 0.44), (0.42, 0.38), (0.36, 0.33), (0.30, 0.27)] {
            let left = if right { 1.0 - 0.035 - width } else { 0.12 };
            let bottom = if lower { 0.13 } else { 1.0 - 0.07 - height };
            let rect = [left, bottom, left + width, bottom + height];
            let occupied = [
                left - 0.095,
                bottom - 0.10,
                left + width + 0.025,
                bottom + height + 0.06,
            ];
            if legend.is_some_and(|other| intersects(occupied, other))
                || normalized.iter().any(|(x, y)| hits_curve(x, y, occupied))
            {
                continue;
            }
            return Ok(Placement {
                position,
                rectangle: Some(rect),
                reserved_rectangle: Some(occupied),
                main_curve_overlap: false,
                outside_main: false,
            });
        }
    }
    Ok(Placement {
        position: "outside_bottom_right",
        rectangle: None,
        reserved_rectangle: None,
        main_curve_overlap: false,
        outside_main: true,
    })
}

pub fn frequency_window(curves: &[Curve]) -> (Option<Vec<Vec<usize>>>, Option<[f64; 2]>) {
    let Some(freqs) = curves
        .iter()
        .map(|curve| curve.frequency_hz.as_deref())
        .collect::<Option<Vec<_>>>()
    else {
        return (None, None);
    };
    let Ok(ranges) = freqs
        .iter()
        .map(|freq| bounds(freq))
        .collect::<Result<Vec<_>, _>>()
    else {
        return (None, None);
    };
    let upper = ranges
        .iter()
        .map(|&(_, high)| high)
        .fold(f64::INFINITY, f64::min);
    let lower = ranges
        .iter()
        .map(|&(low, _)| low)
        .fold(upper / 1000.0, f64::max);
    if lower >= upper {
        return (None, None);
    }
    let rows: Vec<Vec<_>> = freqs
        .iter()
        .map(|freq| {
            freq.iter()
                .enumerate()
                .filter_map(|(i, &value)| (lower <= value && value <= upper).then_some(i))
                .collect()
        })
        .collect();
    if rows.iter().zip(freqs).any(|(rows, freq)| {
        rows.first()
            .is_none_or(|&first| rows.iter().all(|&row| freq[row] == freq[first]))
    }) {
        return (None, None);
    }
    (Some(rows), Some([lower, upper]))
}
