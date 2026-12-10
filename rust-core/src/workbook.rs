//! XLSX and XLS cells, with source row positions independent of blank leading rows.
use calamine::{Data, Reader, open_workbook_auto};
use serde::Serialize;
use serde_json::{Value, json};
use std::path::Path;

#[derive(Serialize)]
pub struct Sheet {
    name: String,
    start_row: u32,
    rows: Vec<Vec<Value>>,
}

fn cell(value: &Data) -> Option<Value> {
    Some(match value {
        Data::Empty | Data::Error(_) => Value::Null,
        Data::Bool(v) => json!(v),
        Data::Int(v) => json!(v),
        Data::Float(v) if v.fract() == 0.0 && *v >= i64::MIN as f64 && *v < i64::MAX as f64 => {
            json!(*v as i64)
        }
        Data::Float(v) => json!(v),
        Data::String(v) => json!(v),
        // During migration, let the established Excel adapter handle date- and
        // duration-formatted cells so that their Python/CSV representation stays exact.
        Data::DateTime(_) | Data::DateTimeIso(_) | Data::DurationIso(_) => return None,
    })
}

pub fn read(path: &Path) -> Option<Vec<Sheet>> {
    let mut workbook = open_workbook_auto(path).ok()?;
    let mut sheets = Vec::new();
    for name in workbook.sheet_names() {
        let range = workbook.worksheet_range(&name).ok()?;
        let Some((start_row, _)) = range.start() else {
            continue;
        };
        let rows = range
            .rows()
            .map(|row| row.iter().map(cell).collect::<Option<_>>())
            .collect::<Option<_>>()?;
        sheets.push(Sheet {
            name,
            start_row,
            rows,
        });
    }
    Some(sheets)
}
