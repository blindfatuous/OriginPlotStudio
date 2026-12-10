//! Neware NDA v29 constant-current discharge records.
use crate::cycles::median;
use serde::Serialize;
use std::collections::HashSet;

const RECORD_SIZE: usize = 86;

#[derive(Clone, Copy)]
struct Record {
    index: u32,
    cycle: u32,
    step: u16,
    status: u8,
    execution: u8,
    time_ms: u64,
    current: i32,
    discharge: i64,
    range: i32,
}

impl Record {
    fn read(bytes: &[u8]) -> Self {
        Self {
            index: u32_at(bytes, 2),
            cycle: u32_at(bytes, 6),
            step: u16_at(bytes, 10),
            status: bytes[12],
            execution: bytes[13],
            time_ms: u64::from_le_bytes(bytes[14..22].try_into().unwrap()),
            current: i32::from_le_bytes(bytes[26..30].try_into().unwrap()),
            discharge: i64::from_le_bytes(bytes[46..54].try_into().unwrap()),
            range: i32::from_le_bytes(bytes[78..82].try_into().unwrap()),
        }
    }

    fn step_key(&self) -> (u32, u16, u8, u8) {
        (self.cycle, self.step, self.status, self.execution)
    }

    fn endpoint(&self) -> (u32, u32, u16, u8, u64, i64, i32) {
        (
            self.index,
            self.cycle,
            self.step,
            self.execution,
            self.time_ms,
            self.discharge,
            self.range,
        )
    }
}

fn u16_at(bytes: &[u8], start: usize) -> u16 {
    u16::from_le_bytes(bytes[start..start + 2].try_into().unwrap())
}

fn u32_at(bytes: &[u8], start: usize) -> u32 {
    u32::from_le_bytes(bytes[start..start + 4].try_into().unwrap())
}

// Range codes use the NewareNDA multiplier table already used by the Python importer.
fn multiplier(code: i32) -> Option<f64> {
    Some(match code {
        -100000000 => 10.0,
        -200000 | -100000 | -60000 | -50000 | -40000 | -30000 | -20000 | -12000 | -10000
        | -6000 | -5000 | -3000 | -2000 | -1000 | 100 | 200 | 250 | 500 => 0.01,
        -500 | -100 | 10 | 20 | 25 | 50 => 0.001,
        -50 | -25 | -20 | -10 | 1 | 2 | 5 => 0.0001,
        -5 | -2 | -1 => 0.00001,
        1000 | 6000 | 10000 | 12000 | 20000 | 30000 | 40000 | 50000 | 60000 | 100000 | 200000 => {
            0.1
        }
        0 => 0.0,
        _ => return None,
    })
}

#[derive(Serialize)]
pub struct Discharge {
    pub index: usize,
    pub capacity_mah: f64,
    pub current_ma: f64,
    pub duration_s: f64,
    pub device_cycle: u64,
    pub step: u16,
    pub first_record: u32,
    pub last_record: u32,
}

#[derive(Serialize)]
pub struct Summary {
    pub cycles: Vec<Discharge>,
    pub record_count: usize,
    pub mass_mg: f64,
    pub notices: Vec<String>,
}

fn discharge(records: &[Record], index: usize) -> Result<Discharge, String> {
    let first = records.first().unwrap();
    let last = records.last().unwrap();
    let mut currents = Vec::new();
    let mut time = 0;
    let mut capacity = 0.0;
    let range_label = format!("放电记录 {}–{}", first.index, last.index);
    for record in records {
        let factor = multiplier(record.range)
            .ok_or_else(|| format!("{range_label} 含未知电流量程 {}。", record.range))?;
        if factor <= 0.0 {
            return Err(format!("{range_label} 缺少有效电流量程。"));
        }
        let next_capacity = record.discharge as f64 * factor / 3600.0;
        if record.current > 0
            || record.time_ms < time
            || next_capacity < 0.0
            || next_capacity - capacity < -1e-9
        {
            return Err(format!(
                "{range_label} 的工步时间、电流或容量计数异常，请在 BTSDA 核对。"
            ));
        }
        if record.current < 0 {
            currents.push(-f64::from(record.current) * factor);
        }
        time = record.time_ms;
        capacity = next_capacity;
    }
    if time == 0 || currents.is_empty() {
        return Err(format!(
            "{range_label} 的工步时间、电流或容量计数异常，请在 BTSDA 核对。"
        ));
    }
    Ok(Discharge {
        index,
        capacity_mah: capacity,
        current_ma: median(&mut currents),
        duration_s: time as f64 / 1000.0,
        device_cycle: u64::from(last.cycle) + 1,
        step: last.step,
        first_record: first.index,
        last_record: last.index,
    })
}

pub fn parse(raw: &[u8]) -> Result<Summary, String> {
    if raw.len() < 15 || &raw[..6] != b"NEWARE" {
        return Err("文件缺少新威 NDA 标识，请核对原文件。".into());
    }
    if raw[14] != 29 {
        return Err(format!(
            "这是新威 NDA v{}。当前直接读取 v29，可在 BTSDA 导出逐圈放电容量表后导入。",
            raw[14]
        ));
    }
    if raw.len() < 156 {
        return Err("NDA 文件头不完整，请重新复制或导出原文件。".into());
    }
    let start = u32_at(raw, 64) as usize;
    let length = u32_at(raw, 68) as usize;
    let section = start
        .checked_add(length)
        .and_then(|end| raw.get(start..end));
    let Some(section) =
        section.filter(|_| start >= 156 && length > 0 && length.is_multiple_of(RECORD_SIZE))
    else {
        return Err("NDA 记录区不完整，请从仪器重新复制或导出完整文件。".into());
    };
    let mut points: Vec<Record> = Vec::new();
    let mut endpoints = HashSet::new();
    for bytes in section.chunks_exact(RECORD_SIZE) {
        match u16_at(bytes, 0) {
            0x0055 => {
                let record = Record::read(bytes);
                let next = points
                    .last()
                    .map_or(Some(record.index), |v| v.index.checked_add(1));
                if record.index == 0 || next != Some(record.index) {
                    return Err(
                        "NDA 实测记录号缺失、重复或乱序，无法核对每一圈。请重新导出完整文件。"
                            .into(),
                    );
                }
                points.push(record);
            }
            0xffaa if bytes[12] == 2 => {
                endpoints.insert(Record::read(bytes).endpoint());
            }
            _ => {}
        }
    }
    if points.is_empty() {
        return Err("NDA 文件没有实测记录。".into());
    }
    let mut cycles = Vec::new();
    let mut notices = Vec::new();
    let mut charged = false;
    let mut discharged = false;
    let mut start = 0;
    for end in 1..=points.len() {
        if end < points.len() && points[end].step_key() == points[start].step_key() {
            continue;
        }
        match points[start].status {
            1 | 3 | 7 | 9 | 27 => {
                charged = true;
                discharged = false;
            }
            2 => {
                if discharged {
                    return Err(
                        "一次充电后含多段放电。请在 BTSDA 核对各段并导出逐圈放电容量表。".into(),
                    );
                }
                discharged = true;
                if !charged {
                    notices.push("已略过文件开头未配对的放电。".into());
                } else if end == points.len() && !endpoints.contains(&points[end - 1].endpoint()) {
                    notices.push("末次放电缺少工步结束记录，已略过。".into());
                } else {
                    cycles.push(discharge(&points[start..end], cycles.len() + 1)?);
                }
                charged = false;
            }
            8 | 10 | 19 | 20 | 26 => {
                return Err("此程序包含非恒流放电。请从 BTSDA 导出逐圈容量和实测倍率表。".into());
            }
            4 | 5 | 6 | 13 | 21 | 22 => {}
            status => {
                return Err(format!(
                    "记录 {} 的工步类型 {status} 无法按恒流倍率循环解释。",
                    points[start].index
                ));
            }
        }
        start = end;
    }
    if charged {
        notices.push("文件末尾的充电尚未配对到放电。".into());
    }
    if cycles.is_empty() {
        return Err(format!(
            "未找到可核对的完整充电—恒流放电循环。{}",
            notices.concat()
        ));
    }
    let mass_mg = f64::from(u32_at(raw, 152)) / 1000.0;
    Ok(Summary {
        cycles,
        record_count: points.len(),
        mass_mg,
        notices,
    })
}
