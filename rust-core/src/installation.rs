//! Read Windows Origin registration and common installation locations.
use serde::Serialize;
use std::{
    env, fs,
    path::{Path, PathBuf},
};
use windows::{
    Win32::System::Registry::{
        HKEY, HKEY_CLASSES_ROOT, HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ, KEY_WOW64_32KEY,
        KEY_WOW64_64KEY, REG_SAM_FLAGS, RRF_RT_REG_EXPAND_SZ, RRF_RT_REG_SZ, RegCloseKey,
        RegEnumKeyExW, RegGetValueW, RegOpenKeyExW,
    },
    core::{PCWSTR, PWSTR},
};

const APP_PATHS: &str = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths";
const UNINSTALL: &str = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall";
const ORIGIN_CLSID: &str = r"Origin.Application\CLSID";
const DEFAULT_VIEW: REG_SAM_FLAGS = REG_SAM_FLAGS(0);

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

struct Key(HKEY);

impl Drop for Key {
    fn drop(&mut self) {
        // This handle belongs to RegOpenKeyExW, never a predefined root.
        unsafe {
            let _ = RegCloseKey(self.0);
        }
    }
}

impl Key {
    fn open(root: HKEY, key: &str, view: REG_SAM_FLAGS) -> Option<Self> {
        let path = wide(key);
        let mut handle = HKEY::default();
        unsafe { RegOpenKeyExW(root, PCWSTR(path.as_ptr()), 0, KEY_READ | view, &mut handle) }
            .ok()?;
        Some(Self(handle))
    }

    fn names(&self) -> impl Iterator<Item = String> + '_ {
        (0..).map_while(|index| {
            let mut entry = [0_u16; 256];
            let mut size = entry.len() as u32;
            unsafe {
                RegEnumKeyExW(
                    self.0,
                    index,
                    PWSTR(entry.as_mut_ptr()),
                    &mut size,
                    None,
                    PWSTR::null(),
                    None,
                    None,
                )
            }
            .ok()?;
            Some(String::from_utf16_lossy(&entry[..size as usize]))
        })
    }

    fn string(&self, name: &str) -> Option<String> {
        let name = wide(name);
        let value = PCWSTR(name.as_ptr());
        let flags = RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ;
        let mut size = 0_u32;
        // RegGetValueW reports length in bytes, including a UTF-16 terminator.
        unsafe {
            RegGetValueW(
                self.0,
                PCWSTR::null(),
                value,
                flags,
                None,
                None,
                Some(&mut size),
            )
        }
        .ok()?;
        if size == 0 || size > 65_536 {
            return None;
        }
        let mut data = vec![0_u16; (size as usize).div_ceil(2)];
        size = (data.len() * 2) as u32;
        unsafe {
            RegGetValueW(
                self.0,
                PCWSTR::null(),
                value,
                flags,
                None,
                Some(data.as_mut_ptr().cast()),
                Some(&mut size),
            )
        }
        .ok()?;
        let end = data
            .iter()
            .position(|&unit| unit == 0)
            .unwrap_or(data.len());
        String::from_utf16(&data[..end]).ok()
    }
}

fn string(root: HKEY, key: &str, name: &str, view: REG_SAM_FLAGS) -> Option<String> {
    Key::open(root, key, view)?.string(name)
}

fn is_editor(name: &str) -> bool {
    let name = name.to_ascii_lowercase();
    let Some(stem) = name
        .strip_suffix(".exe")
        .and_then(|s| s.strip_prefix("origin"))
    else {
        return false;
    };
    let stem = stem.strip_prefix("pro").unwrap_or(stem);
    let stem = stem.strip_suffix("_64").unwrap_or(stem);
    let version = stem.trim_end_matches(|c: char| c.is_ascii_alphabetic());
    stem.is_empty()
        || (stem.len() - version.len() <= 1
            && (2..=4).contains(&version.len())
            && version.bytes().all(|b| b.is_ascii_digit()))
}

fn expand(value: &str) -> String {
    let mut parts = value.split('%');
    let mut result = parts.next().unwrap_or_default().to_owned();
    while let Some(name) = parts.next() {
        if let Some(next) = parts.next() {
            match env::var(name) {
                Ok(text) => result.push_str(&text),
                Err(_) => {
                    result.push('%');
                    result.push_str(name);
                    result.push('%');
                }
            }
            result.push_str(next);
        } else {
            result.push('%');
            result.push_str(name);
        }
    }
    result
}

pub fn executable(command: &str) -> Option<PathBuf> {
    let command = expand(command.trim());
    let name = if let Some(quoted) = command.strip_prefix('"') {
        quoted.split_once('"')?.0
    } else {
        let lower = command.to_ascii_lowercase();
        let (pos, ext) = lower.match_indices(".exe").find(|(pos, ext)| {
            command[*pos + ext.len()..]
                .chars()
                .next()
                .is_none_or(|ch| ch.is_whitespace() || ch == ',')
        })?;
        &command[..pos + ext.len()]
    };
    let path = Path::new(name);
    (path.is_absolute() && path.file_name()?.to_str().is_some_and(is_editor) && path.is_file())
        .then(|| path.to_owned())
}

fn in_directory(value: &str) -> Option<PathBuf> {
    let folder = PathBuf::from(expand(value.trim().trim_matches('"')));
    if !folder.is_absolute() {
        return None;
    }
    let mut files: Vec<_> = fs::read_dir(folder)
        .ok()?
        .flatten()
        .filter(|entry| entry.file_name().to_str().is_some_and(is_editor))
        .map(|entry| entry.path())
        .filter(|path| path.is_file())
        .collect();
    files.sort_by_key(|path| {
        let name = path
            .file_stem()
            .unwrap_or_default()
            .to_string_lossy()
            .to_ascii_lowercase();
        (!name.ends_with("64"), name)
    });
    files.into_iter().next()
}

fn registered(view: REG_SAM_FLAGS) -> Option<PathBuf> {
    let clsid = string(HKEY_CLASSES_ROOT, ORIGIN_CLSID, "", view)?;
    let command = string(
        HKEY_CLASSES_ROOT,
        &format!(r"CLSID\{clsid}\LocalServer32"),
        "",
        view,
    )?;
    executable(&command)
}

#[derive(Default, Serialize)]
pub struct Installation {
    path: Option<PathBuf>,
    source: &'static str,
    automation: Option<PathBuf>,
}

impl Installation {
    fn fallback(path: PathBuf, source: &'static str) -> Self {
        Self {
            path: Some(path),
            source,
            automation: None,
        }
    }
}

fn from_app_paths(root: HKEY, view: REG_SAM_FLAGS) -> Option<PathBuf> {
    Key::open(root, APP_PATHS, view)?
        .names()
        .filter(|name| is_editor(name))
        .find_map(|name| {
            let command = string(root, &format!(r"{APP_PATHS}\{name}"), "", view)?;
            executable(&command)
        })
}

fn from_installer(root: HKEY, view: REG_SAM_FLAGS) -> Option<PathBuf> {
    Key::open(root, UNINSTALL, view)?.names().find_map(|name| {
        let key = Key::open(root, &format!(r"{UNINSTALL}\{name}"), view)?;
        let publisher = key.string("Publisher")?;
        if !publisher.to_ascii_lowercase().contains("originlab") {
            return None;
        }
        let label = key.string("DisplayName")?.to_ascii_lowercase();
        if !label
            .split_whitespace()
            .next()
            .is_some_and(|part| matches!(part, "origin" | "originpro"))
        {
            return None;
        }
        key.string("DisplayIcon")
            .and_then(|path| executable(&path))
            .or_else(|| {
                key.string("InstallLocation")
                    .and_then(|path| in_directory(&path))
            })
    })
}

pub fn discover(manual: &str) -> Installation {
    if let Some(path) = registered(DEFAULT_VIEW) {
        return Installation {
            path: Some(path.clone()),
            source: "Windows COM 注册",
            automation: Some(path),
        };
    }
    if let Some(path) = executable(manual) {
        return Installation::fallback(path, "手动指定");
    }
    for (extension, source) in [(".opju", ".OPJU 文件关联"), (".opj", ".OPJ 文件关联")] {
        let choice = format!(
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{extension}\UserChoice"
        );
        for progid in [
            string(HKEY_CURRENT_USER, &choice, "ProgId", DEFAULT_VIEW),
            string(HKEY_CLASSES_ROOT, extension, "", DEFAULT_VIEW),
        ]
        .into_iter()
        .flatten()
        {
            if let Some(path) = string(
                HKEY_CLASSES_ROOT,
                &format!(r"{progid}\shell\open\command"),
                "",
                DEFAULT_VIEW,
            )
            .and_then(|command| executable(&command))
            {
                return Installation::fallback(path, source);
            }
        }
    }
    for view in [KEY_WOW64_64KEY, KEY_WOW64_32KEY] {
        if let Some(path) = registered(view) {
            return Installation::fallback(path, "其他注册表视图");
        }
        for root in [HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE] {
            if let Some(path) = from_app_paths(root, view) {
                return Installation::fallback(path, "Windows 应用路径");
            }
            if let Some(path) = from_installer(root, view) {
                return Installation::fallback(path, "Origin 安装记录");
            }
        }
    }
    for root in [
        "ProgramW6432",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "LOCALAPPDATA",
    ] {
        let Some(vendor) = env::var_os(root).map(|path| PathBuf::from(path).join("OriginLab"))
        else {
            continue;
        };
        if let Ok(entries) = fs::read_dir(vendor) {
            let mut directories: Vec<_> = entries
                .flatten()
                .filter(|d| {
                    d.file_name()
                        .to_string_lossy()
                        .to_ascii_lowercase()
                        .starts_with("origin")
                })
                .map(|d| d.path())
                .collect();
            directories.sort_unstable();
            if let Some(path) = directories
                .iter()
                .rev()
                .find_map(|dir| in_directory(&dir.to_string_lossy()))
            {
                return Installation::fallback(path, "OriginLab 安装目录");
            }
        }
    }
    Installation::default()
}

#[cfg(test)]
mod tests {
    use super::is_editor;

    #[test]
    fn recognizes_legacy_and_current_editors() {
        for name in [
            "Origin94_64.exe",
            "Origin64.EXE",
            "Origin.exe",
            "Origin2025b.exe",
        ] {
            assert!(is_editor(name), "{name}");
        }
        for name in [
            "OriginPlotStudio.exe",
            "OriginLauncher.exe",
            "helper.exe",
            "Origin64.exe.bak",
        ] {
            assert!(!is_editor(name), "{name}");
        }
    }
}
