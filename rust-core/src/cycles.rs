//! Select complete measured intervals in acquisition order.
use serde::Deserialize;
use serde_json::Value;
use std::{collections::HashSet, ops::Range};

#[derive(Default, Deserialize)]
#[serde(default)]
pub struct Scan {
    pub low: Option<f64>,
    pub high: Option<f64>,
    pub anchor: Option<f64>,
    pub positive: Option<bool>,
    pub interval: Option<f64>,
    pub cycles: Option<Vec<Value>>,
}

pub fn bounds(values: &[f64]) -> Result<(f64, f64), String> {
    let mut low = f64::INFINITY;
    let mut high = f64::NEG_INFINITY;
    for &value in values {
        if !value.is_finite() {
            return Err("数据包含非有限数值。".into());
        }
        low = low.min(value);
        high = high.max(value);
    }
    if values.is_empty() {
        return Err("没有测量点。".into());
    }
    Ok((low, high))
}

pub fn median(values: &mut [f64]) -> f64 {
    values.sort_unstable_by(f64::total_cmp);
    let middle = values.len() / 2;
    if values.len().is_multiple_of(2) {
        (values[middle - 1] + values[middle]) * 0.5
    } else {
        values[middle]
    }
}

fn cycle_key(value: &Value) -> String {
    if let Some(number) = value.as_i64() {
        return format!("number:{number}");
    }
    if let Some(number) = value.as_u64() {
        return format!("number:{number}");
    }
    if let Some(number) = value.as_f64() {
        // Integer and floating representations of the same ID denote one cycle.
        format!("number:{}", if number == 0.0 { 0.0 } else { number })
    } else {
        value.to_string()
    }
}

fn blocks(length: usize, ids: Option<&[Value]>) -> Result<Vec<Range<usize>>, String> {
    let Some(ids) = ids else {
        return Ok(std::iter::once(0..length).collect());
    };
    if ids.len() != length || ids.iter().any(Value::is_null) {
        return Err("循环编号含空值或长度与数据不符。".into());
    }
    let mut ranges = Vec::new();
    let mut seen = HashSet::new();
    let mut start = 0;
    let mut previous = None;
    for (index, id) in ids.iter().enumerate() {
        let key = cycle_key(id);
        if previous.as_ref() != Some(&key) {
            if !seen.insert(key.clone()) {
                return Err("同一循环编号出现在不连续的区间。".into());
            }
            if index != 0 {
                ranges.push(start..index);
            }
            previous = Some(key);
            start = index;
        }
    }
    ranges.push(start..length);
    Ok(ranges)
}

fn turning_points(values: &[f64]) -> Vec<usize> {
    let mut points = vec![0];
    let mut previous = 0;
    for (index, pair) in values.windows(2).enumerate() {
        let direction = if pair[1] > pair[0] {
            1
        } else if pair[1] < pair[0] {
            -1
        } else {
            previous
        };
        if previous != 0 && direction != previous {
            points.push(index);
        }
        previous = direction;
    }
    points.push(values.len() - 1);
    points
}

fn cutoff_visits(
    values: &[f64],
    low: f64,
    high: f64,
    tolerance: f64,
    gcd: bool,
) -> Vec<(i8, usize)> {
    let mut visits: Vec<(i8, usize)> = Vec::new();
    for index in turning_points(values) {
        let side = if !gcd && (values[index] - low).abs() <= tolerance {
            -1
        } else if (values[index] - high).abs() <= tolerance {
            1
        } else if (values[index] - low).abs() <= tolerance {
            -1
        } else {
            continue;
        };
        if let Some((last_side, last_index)) = visits.last_mut() {
            if *last_side == side {
                let improvement = f64::from(side) * (values[index] - values[*last_index]);
                if improvement > 0.0 || (gcd && improvement == 0.0) {
                    *last_index = index;
                }
                continue;
            }
        }
        visits.push((side, index));
    }
    visits
}

fn crossing(values: &[f64], start: usize, stop: usize, anchor: f64, tol: f64) -> Option<usize> {
    let part = values.get(start..=stop)?;
    if part.first()? > &(anchor + tol) || part.last()? < &(anchor - tol) {
        return None;
    }
    (start..=stop).min_by(|&a, &b| {
        (values[a] - anchor)
            .abs()
            .total_cmp(&(values[b] - anchor).abs())
    })
}

fn cv_loop(
    values: &[f64],
    low: f64,
    high: f64,
    anchor: f64,
    tolerance: f64,
) -> Option<Range<usize>> {
    let visits = cutoff_visits(values, low, high, tolerance, false);
    if (anchor - low).abs() <= tolerance {
        for visit in visits.windows(3).rev() {
            if visit[0].0 == -1 {
                let (mut start, mut end) = (visit[0].1, visit[2].1);
                if values[..start].iter().all(|value| *value == values[start]) {
                    start = 0;
                } else {
                    while start + 1 < end && values[start + 1] == values[start] {
                        start += 1;
                    }
                }
                while end + 1 < values.len() && values[end + 1] == values[end] {
                    end += 1;
                }
                return Some(start..end + 1);
            }
        }
    } else {
        for index in (0..visits.len().saturating_sub(1)).rev() {
            if visits[index].0 == 1 {
                let left = index.checked_sub(1).map_or(0, |i| visits[i].1);
                let right = visits
                    .get(index + 2)
                    .map_or(values.len() - 1, |visit| visit.1);
                let start = crossing(values, left, visits[index].1, anchor, tolerance);
                let end = crossing(values, visits[index + 1].1, right, anchor, tolerance);
                if let (Some(start), Some(end)) = (start, end) {
                    return Some(start..end + 1);
                }
            }
        }
    }
    None
}

pub fn cv(mut voltage: Vec<f64>, scan: Scan) -> Result<Range<usize>, String> {
    let (min, max) = bounds(&voltage)?;
    let (mut low, mut high) = (scan.low.unwrap_or(min), scan.high.unwrap_or(max));
    let span = high - low;
    let mut steps: Vec<_> = voltage
        .windows(2)
        .map(|w| (w[1] - w[0]).abs())
        .filter(|step| *step > 0.0)
        .collect();
    if span <= 0.0 || steps.is_empty() {
        return Err("CV 电位没有有效扫描窗口。".into());
    }
    let step = scan
        .interval
        .map_or_else(|| median(&mut steps).min(0.01 * span), f64::abs);
    let tol = step.min(0.05 * span) + 1e-10 * 1.0_f64.max(low.abs()).max(high.abs());
    let mut anchor = scan.anchor.unwrap_or(voltage[0]);
    let positive = match scan.positive {
        Some(value) => value,
        None if (anchor - low).abs() <= tol || (anchor - high).abs() <= tol => {
            (anchor - low).abs() <= tol
        }
        None => voltage
            .iter()
            .find(|v| (**v - anchor).abs() > tol)
            .map(|v| *v > anchor)
            .ok_or("CV 初始扫描方向不明确。")?,
    };
    if !positive {
        voltage.iter_mut().for_each(|v| *v = -*v);
        (low, high, anchor) = (-high, -low, -anchor);
    }
    for block in blocks(voltage.len(), scan.cycles.as_deref())?
        .into_iter()
        .rev()
    {
        let part = &voltage[block.clone()];
        if part.len() >= 3 && part.iter().any(|value| *value != part[0]) {
            if let Some(interval) = cv_loop(part, low, high, anchor, tol) {
                return Ok(block.start + interval.start..block.start + interval.end);
            }
        }
    }
    Err("未找到完整 CV 循环。请检查正反向扫描、上下截止电位及循环编号。".into())
}

fn marked_interval(
    v: &[f64],
    phase: &[i8],
    low: f64,
    high: f64,
    discharge_only: bool,
) -> Option<Range<usize>> {
    let tol = 0.03 * (high - low);
    let mut steps = Vec::new();
    let mut start = 0;
    for end in 1..=phase.len() {
        if end < phase.len() && phase[end] == phase[start] {
            continue;
        }
        let direction = phase[start];
        if direction != 0 && end - start >= 2 {
            let finish = end - 1;
            let (from, to) = if v[finish] > v[start] {
                (low, high)
            } else {
                (high, low)
            };
            let complete = ((v[start] - from).abs() <= tol
                || (start > 0 && (v[start - 1] - from).abs() <= tol))
                && (v[finish] - to).abs() <= tol;
            steps.push((direction, start, end, complete));
        }
        start = end;
    }
    if discharge_only {
        return steps
            .into_iter()
            .rev()
            .find(|step| step.0 == -1 && step.3)
            .map(|(_, start, end, _)| start..end);
    }
    let first_direction = steps.first()?.0;
    steps
        .windows(2)
        .rev()
        .find(|pair| {
            pair[0].0 == first_direction && pair[1].0 == -first_direction && pair[0].3 && pair[1].3
        })
        .map(|pair| pair[0].1..pair[1].2)
}

fn gcd_interval(
    v: &[f64],
    low: f64,
    high: f64,
    positive: Option<bool>,
    discharge_only: bool,
) -> Option<Range<usize>> {
    let tol = 0.03 * (high - low);
    let visits = cutoff_visits(v, low, high, tol, true);
    if discharge_only {
        for pair in visits.windows(2).rev() {
            if pair[0].0 == 1 {
                let peak = pair[0].1;
                let start = if peak > 0 { peak + 1 } else { peak };
                if start < pair[1].1 {
                    return Some(start..pair[1].1 + 1);
                }
            }
        }
        return None;
    }
    let first = visits.first()?.0;
    let limit = if first == 1 { high } else { low };
    let inferred = if (v[0] - limit).abs() <= tol {
        first
    } else {
        -first
    };
    let side = positive.map_or(inferred, |value| if value { -1 } else { 1 });
    visits
        .windows(3)
        .rev()
        .find(|visit| visit[0].0 == side)
        .map(|visit| visit[0].1..visit[2].1 + 1)
}

pub fn gcd(
    time: &[f64],
    voltage: &[f64],
    phases: Option<&[i8]>,
    scan: Scan,
    discharge_only: bool,
) -> Result<Range<usize>, String> {
    let (min, max) = bounds(voltage)?;
    bounds(time)?;
    if time.len() != voltage.len() || phases.is_some_and(|p| p.len() != time.len()) {
        return Err("GCD 时间、电位和工步的长度不一致。".into());
    }
    let (low, high) = (scan.low.unwrap_or(min), scan.high.unwrap_or(max));
    if high <= low {
        return Err("GCD 电位窗口无效。".into());
    }
    let groups = blocks(voltage.len(), scan.cycles.as_deref())?;
    if groups
        .iter()
        .any(|block| time[block.clone()].windows(2).any(|p| p[1] < p[0]))
    {
        return Err("时间发生回跳，请提供循环编号及每圈连续的时间列。".into());
    }
    for block in groups.into_iter().rev() {
        let v = &voltage[block.clone()];
        if v.len() < 2 || v.iter().all(|value| *value == v[0]) {
            continue;
        }
        let interval = match phases {
            Some(p) => marked_interval(v, &p[block.clone()], low, high, discharge_only),
            None => gcd_interval(v, low, high, scan.positive, discharge_only),
        };
        if let Some(interval) = interval {
            let (start, end) = (block.start + interval.start, block.start + interval.end);
            if time[end - 1] > time[start] {
                return Ok(start..end);
            }
        }
    }
    let required = if discharge_only {
        "完整放电段"
    } else {
        "完整充放电循环"
    };
    Err(format!(
        "未找到{required}。请检查时间、电位、循环编号及电位是否达到上下截止值。"
    ))
}
