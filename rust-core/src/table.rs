//! Read instrument records after a table boundary has been confirmed.
use serde::Serialize;
use serde_json::{Value, json};
use std::collections::HashSet;

#[derive(Debug, Serialize)]
pub struct Table {
    pub rows: Vec<Vec<Value>>,
    pub source_rows: Vec<usize>,
}

fn fields(line: &str, separator: &str) -> Result<Vec<String>, String> {
    let delimiter = match separator {
        "whitespace" => return Ok(line.split_whitespace().map(str::to_owned).collect()),
        "," => ',',
        ";" => ';',
        "\t" => '\t',
        _ => return Err("不支持的数据列分隔符。".into()),
    };
    let mut result = Vec::new();
    let mut field = String::new();
    let mut characters = line.chars().peekable();
    let mut quoted = false;
    let mut started = false;
    while let Some(character) = characters.next() {
        if quoted {
            if character != '"' {
                field.push(character);
            } else if characters.peek() == Some(&'"') {
                characters.next();
                field.push('"');
            } else {
                quoted = false;
            }
        } else if character == delimiter {
            result.push(field.trim().to_owned());
            field.clear();
            started = false;
        } else {
            if !started && character == '"' {
                quoted = true;
            } else {
                field.push(character);
            }
            started = true;
        }
    }
    result.push(field.trim().to_owned());
    Ok(result)
}

fn number(field: &str) -> Option<f64> {
    let mut normalized = field.replace(['d', 'D'], "e");
    if normalized.contains('_') {
        let bytes = normalized.as_bytes();
        if bytes.iter().enumerate().any(|(index, byte)| {
            *byte == b'_'
                && !(index > 0
                    && bytes[index - 1].is_ascii_digit()
                    && bytes.get(index + 1).is_some_and(u8::is_ascii_digit))
        }) {
            return None;
        }
        normalized.retain(|ch| ch != '_');
    }
    normalized.parse::<f64>().ok().filter(|v| v.is_finite())
}

pub fn read(
    lines: Vec<String>,
    first_row: usize,
    separator: &str,
    names: &[String],
    numeric_columns: Vec<usize>,
) -> Result<Table, String> {
    let numeric: HashSet<_> = numeric_columns.into_iter().collect();
    if numeric.iter().any(|&index| index >= names.len()) {
        return Err("数据列索引超出表头范围。".into());
    }
    let mut rows = Vec::new();
    let mut source_rows = Vec::new();
    for (offset, line) in lines.into_iter().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let row_number = first_row + offset;
        let values = fields(&line, separator)?;
        if values.len() != names.len() {
            return Err(format!(
                "原始第 {row_number} 行有 {} 列，表头有 {} 列。",
                values.len(),
                names.len()
            ));
        }
        let mut row = Vec::with_capacity(values.len());
        let mut count = 0;
        for (index, value) in values.into_iter().enumerate() {
            let parsed = if numeric.contains(&index) || numeric.len() < 2 {
                number(&value)
            } else {
                None
            };
            count += usize::from(parsed.is_some());
            if numeric.contains(&index) {
                let measurement = parsed.ok_or_else(|| {
                    format!(
                        "原始第 {row_number} 行「{}」的值 {value:?} 不是有限数值。",
                        names[index]
                    )
                })?;
                row.push(json!(measurement));
            } else {
                row.push(Value::String(value));
            }
        }
        if count < 2 {
            return Err(format!("原始第 {row_number} 行缺少两个有效测量数值。"));
        }
        rows.push(row);
        source_rows.push(row_number);
    }
    Ok(Table { rows, source_rows })
}
