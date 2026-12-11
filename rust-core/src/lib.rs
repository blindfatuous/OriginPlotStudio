//! Rust plotting calculations for Origin Plot Studio.
pub mod cycles;
#[cfg(windows)]
mod folder;
#[cfg(windows)]
mod installation;
pub mod measurement;
pub mod nda;
pub mod nyquist;
#[cfg(windows)]
mod origin;
pub mod table;
pub mod workbook;

use serde::Deserialize;
use serde_json::{Value, json};
use std::panic::catch_unwind;

#[derive(Deserialize)]
#[serde(tag = "operation", rename_all = "snake_case")]
enum Request {
    Cv {
        voltage: Vec<f64>,
        scan: cycles::Scan,
    },
    Gcd {
        time: Vec<f64>,
        voltage: Vec<f64>,
        phases: Option<Vec<i8>>,
        scan: cycles::Scan,
        discharge_only: bool,
    },
    Xrd {
        x: Vec<f64>,
        intensity: Vec<f64>,
        normalize: bool,
    },
    Impedance {
        real: Vec<f64>,
        imaginary: Vec<f64>,
        real_factor: f64,
        imaginary_factor: f64,
        stored_negative: bool,
        frequency: Option<Vec<f64>>,
        frequency_factor: Option<f64>,
    },
    Rate {
        cycles: Vec<f64>,
        current: Option<Vec<f64>>,
        steps: Option<Vec<Value>>,
    },
    Preview {
        x: Vec<f64>,
        y: Vec<f64>,
        limit: usize,
    },
    Table {
        lines: Vec<String>,
        first_row: usize,
        separator: String,
        names: Vec<String>,
        numeric_columns: Vec<usize>,
    },
    EqualScale {
        x: Vec<f64>,
        y: Vec<f64>,
        aspect: f64,
        full: bool,
    },
    InsetPlacement {
        curves: Vec<nyquist::Curve>,
        limits: nyquist::Rect,
        legend: Option<nyquist::Rect>,
    },
    FrequencyWindow {
        curves: Vec<nyquist::Curve>,
    },
    Workbook {
        path: std::path::PathBuf,
    },
    #[cfg(windows)]
    Origin {
        command: origin::Command,
    },
    #[cfg(windows)]
    OriginInstallation {
        manual: String,
    },
    #[cfg(windows)]
    OriginExecutable {
        path: String,
    },
    #[cfg(windows)]
    OpenFolder {
        path: String,
    },
}

fn execute(input: &[u8]) -> Result<Value, String> {
    let request: Request =
        serde_json::from_slice(input).map_err(|err| format!("Rust 绘图参数无效：{err}"))?;
    Ok(match request {
        Request::Cv { voltage, scan } => {
            let part = cycles::cv(voltage, scan)?;
            json!([part.start, part.end])
        }
        Request::Gcd {
            time,
            voltage,
            phases,
            scan,
            discharge_only,
        } => {
            let part = cycles::gcd(&time, &voltage, phases.as_deref(), scan, discharge_only)?;
            json!([part.start, part.end])
        }
        Request::Xrd {
            x,
            intensity,
            normalize,
        } => json!(measurement::xrd(&x, intensity, normalize)?),
        Request::Impedance {
            real,
            imaginary,
            real_factor,
            imaginary_factor,
            stored_negative,
            frequency,
            frequency_factor,
        } => json!(measurement::impedance(
            real,
            imaginary,
            real_factor,
            imaginary_factor,
            stored_negative,
            frequency,
            frequency_factor
        )?),
        Request::Rate {
            cycles,
            current,
            steps,
        } => json!(measurement::rate(&cycles, current, steps.as_deref())?),
        Request::Preview { x, y, limit } => json!(measurement::preview(&x, &y, limit)?),
        Request::Table {
            lines,
            first_row,
            separator,
            names,
            numeric_columns,
        } => json!(table::read(
            lines,
            first_row,
            &separator,
            &names,
            numeric_columns
        )?),
        Request::EqualScale { x, y, aspect, full } => {
            json!(nyquist::equal_scale(&x, &y, aspect, full)?)
        }
        Request::InsetPlacement {
            curves,
            limits,
            legend,
        } => json!(nyquist::placement(curves, limits, legend)?),
        Request::FrequencyWindow { curves } => json!(nyquist::frequency_window(&curves)),
        Request::Workbook { path } => json!(workbook::read(&path)),
        #[cfg(windows)]
        Request::Origin { command } => origin::run(command)?,
        #[cfg(windows)]
        Request::OriginInstallation { manual } => json!(installation::discover(&manual)),
        #[cfg(windows)]
        Request::OriginExecutable { path } => json!(installation::executable(&path)),
        #[cfg(windows)]
        Request::OpenFolder { path } => json!(folder::open(path)?),
    })
}

#[repr(C)]
pub struct Buffer {
    data: *mut u8,
    length: usize,
}

fn reply(input: &[u8], operation: fn(&[u8]) -> Result<Value, String>) -> Buffer {
    let value = match catch_unwind(|| operation(input)) {
        Ok(Ok(value)) => json!({"value": value}),
        Ok(Err(message)) => json!({"error": message}),
        Err(_) => json!({"error": "Rust 绘图计算出现内部错误。"}),
    };
    let message = value.to_string().into_bytes().into_boxed_slice();
    Buffer {
        length: message.len(),
        data: Box::into_raw(message) as *mut u8,
    }
}

/// # Safety
/// The caller provides a readable buffer of length bytes and keeps it alive until return.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn origin_studio_core_run(data: *const u8, length: usize) -> Buffer {
    if data.is_null() || length == 0 {
        return reply(&[], execute);
    }
    reply(unsafe { std::slice::from_raw_parts(data, length) }, execute)
}

/// # Safety
/// The caller provides a readable NDA file buffer of length bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn origin_studio_core_nda(data: *const u8, length: usize) -> Buffer {
    let input = if data.is_null() || length == 0 {
        &[]
    } else {
        unsafe { std::slice::from_raw_parts(data, length) }
    };
    reply(input, |bytes| {
        nda::parse(bytes).map(|summary| json!(summary))
    })
}

/// # Safety
/// The buffer must have been returned by this library and freed only once.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn origin_studio_core_free(buffer: Buffer) {
    if !buffer.data.is_null() {
        let pointer = std::ptr::slice_from_raw_parts_mut(buffer.data, buffer.length);
        drop(unsafe { Box::from_raw(pointer) });
    }
}
