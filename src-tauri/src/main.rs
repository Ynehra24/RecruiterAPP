#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use tauri::{Manager, RunEvent};
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_shell::ShellExt;

fn pick_free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(8765)
}

fn wait_for_server(port: u16) -> bool {
    let addr = format!("127.0.0.1:{}", port);
    for _ in 0..150 {
        if TcpStream::connect(&addr).is_ok() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    false
}

fn main() {
    let port = pick_free_port();
    let child_holder: Arc<Mutex<Option<CommandChild>>> = Arc::new(Mutex::new(None));
    let child_for_exit = child_holder.clone();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .setup(move |app| {
            let sidecar = app
                .shell()
                .sidecar("notice-board-server")?
                .args(["--port", &port.to_string()]);
            let (_rx, child) = sidecar.spawn()?;
            *child_holder.lock().unwrap() = Some(child);

            let handle = app.handle().clone();
            std::thread::spawn(move || {
                if wait_for_server(port) {
                    let h2 = handle.clone();
                    let _ = handle.run_on_main_thread(move || {
                        if let Some(window) = h2.get_webview_window("main") {
                            let js = format!(
                                "window.__API_BASE__ = 'http://127.0.0.1:{}'; if (window.loadData) window.loadData();",
                                port
                            );
                            let _ = window.eval(&js);
                        }
                    });
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error building Tauri application");

    app.run(move |_app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(child) = child_for_exit.lock().unwrap().take() {
                let _ = child.kill();
            }
        }
    });
}
