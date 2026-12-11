//! Request folder navigation through the Windows Runtime launcher.
use std::{
    sync::{
        OnceLock,
        mpsc::{self, Sender},
    },
    thread,
    time::Duration,
};
use windows::{
    System::Launcher,
    Win32::System::WinRT::{RO_INIT_MULTITHREADED, RoInitialize, RoUninitialize},
    core::HSTRING,
};

struct Apartment;

impl Drop for Apartment {
    fn drop(&mut self) {
        // This guard owns a successful initialization on the request thread.
        unsafe { RoUninitialize() };
    }
}

struct Request {
    path: String,
    reply: Sender<Result<bool, String>>,
}

static LAUNCHER: OnceLock<Result<Sender<Request>, String>> = OnceLock::new();

fn start_launcher() -> Result<Sender<Request>, String> {
    let (sender, receiver) = mpsc::channel::<Request>();
    thread::Builder::new()
        .name("windows-folder-launcher".into())
        .spawn(move || {
            // Keep the apartment alive while the WinRT activation factory is reused.
            let apartment = unsafe { RoInitialize(RO_INIT_MULTITHREADED) }.map(|_| Apartment);
            for request in receiver {
                let result = match &apartment {
                    Ok(_) => Launcher::LaunchFolderPathAsync(&HSTRING::from(request.path))
                        .and_then(|operation| operation.get()),
                    Err(error) => Err(error.clone()),
                };
                let _ = request
                    .reply
                    .send(result.map_err(|error| error.to_string()));
            }
        })
        .map_err(|error| error.to_string())?;
    Ok(sender)
}

pub fn open(path: String) -> Result<bool, String> {
    let launcher = LAUNCHER
        .get_or_init(start_launcher)
        .as_ref()
        .map_err(Clone::clone)?;
    let (reply, result) = mpsc::channel();
    launcher
        .send(Request { path, reply })
        .map_err(|error| error.to_string())?;
    result
        .recv_timeout(Duration::from_secs(6))
        .map_err(|error| error.to_string())?
}
