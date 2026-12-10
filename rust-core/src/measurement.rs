//! Numerical transforms shared by the plotting and preview paths.
use crate::cycles::{bounds, median};
use serde::Serialize;
use serde_json::Value;

pub fn preview(x: &[f64], y: &[f64], limit: usize) -> Result<Vec<usize>, String> {
    if x.len() != y.len() || limit < 6 {
        return Err("预览点数上限无效或两列长度不同。".into());
    }
    if x.len() <= limit {
        return Ok((0..x.len()).collect());
    }
    bounds(x)?;
    bounds(y)?;
    let bins = (limit - 2) / 4;
    let mut indices = vec![0, x.len() - 1];
    for bin in 0..bins {
        let start = bin * x.len() / bins;
        let stop = (bin + 1) * x.len() / bins;
        for values in [x, y] {
            let (mut min, mut max) = (start, start);
            for index in start + 1..stop {
                if values[index] < values[min] {
                    min = index;
                }
                if values[index] > values[max] {
                    max = index;
                }
            }
            indices.extend([min, max]);
        }
    }
    indices.sort_unstable();
    indices.dedup();
    Ok(indices)
}

pub fn xrd(x: &[f64], intensity: Vec<f64>, normalize: bool) -> Result<(Vec<f64>, f64), String> {
    if x.len() != intensity.len() || x.windows(2).any(|p| p[1] <= p[0]) {
        return Err("XRD 的 2θ 列必须严格递增；不自动排序或删点。".into());
    }
    bounds(x)?;
    let (_, max) = bounds(&intensity)?;
    if normalize && max <= 0.0 {
        return Err("XRD 最大强度不为正，无法按最大值归一化。".into());
    }
    let divisor = if normalize { max } else { 1.0 };
    Ok((
        intensity.into_iter().map(|value| value / divisor).collect(),
        divisor,
    ))
}

pub fn impedance(
    real: Vec<f64>,
    imaginary: Vec<f64>,
    real_factor: f64,
    imaginary_factor: f64,
    stored_negative: bool,
    frequency: Option<Vec<f64>>,
    frequency_factor: Option<f64>,
) -> Result<Impedance, String> {
    if real.len() != imaginary.len() {
        return Err("EIS 实部和虚部数据长度不同。".into());
    }
    let x = scaled(real, real_factor)?;
    let sign = if stored_negative { 1.0 } else { -1.0 };
    let y = scaled(imaginary, imaginary_factor * sign)?;
    let frequency_hz = match frequency {
        Some(frequencies) => {
            if frequencies.len() != x.len() || bounds(&frequencies)?.0 <= 0.0 {
                return Err("EIS 频率必须大于零，且与阻抗点数一致。".into());
            }
            frequency_factor
                .map(|factor| scaled(frequencies, factor))
                .transpose()?
        }
        None => None,
    };
    let negative_branch_points = y.iter().filter(|&&v| v < 0.0).count();
    Ok(Impedance {
        x,
        y,
        frequency_hz,
        negative_branch_points,
    })
}

#[derive(Serialize)]
pub struct Impedance {
    pub x: Vec<f64>,
    pub y: Vec<f64>,
    pub frequency_hz: Option<Vec<f64>>,
    pub negative_branch_points: usize,
}

pub fn scaled(values: Vec<f64>, factor: f64) -> Result<Vec<f64>, String> {
    let scaled: Vec<_> = values.into_iter().map(|value| value * factor).collect();
    bounds(&scaled)?;
    Ok(scaled)
}

pub fn rate(
    cycles: &[f64],
    current: Option<Vec<f64>>,
    steps: Option<&[Value]>,
) -> Result<Vec<(i64, i64, f64)>, String> {
    if cycles.is_empty()
        || cycles
            .iter()
            .any(|&v| !v.is_finite() || v < 0.0 || v.fract() != 0.0 || v >= i64::MAX as f64)
        || cycles.windows(2).any(|p| p[1] <= p[0])
    {
        return Err("倍率循环图每个样品每圈需要一个数值，循环序号须为递增的非负整数。可导入新威 NDA 或逐圈汇总表。".into());
    }
    let Some(mut current) = current else {
        return Ok(Vec::new());
    };
    if current.len() != cycles.len() || steps.is_some_and(|s| s.len() != cycles.len()) {
        return Err("倍率数据的循环、电流与工步数量不一致。".into());
    }
    bounds(&current)?;
    current.iter_mut().for_each(|value| *value = value.abs());
    let mut stages = Vec::new();
    let mut start = 0;
    for index in 1..current.len() {
        let changed = steps.is_some_and(|s| s[index] != s[index - 1]);
        if changed || (current[index] - current[start]).abs() > 0.01 * current[start] {
            stages.push((
                cycles[start] as i64,
                cycles[index - 1] as i64,
                median(&mut current[start..index]),
            ));
            start = index;
        }
    }
    stages.push((
        cycles[start] as i64,
        cycles[cycles.len() - 1] as i64,
        median(&mut current[start..]),
    ));
    Ok(stages)
}
