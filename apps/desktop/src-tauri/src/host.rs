use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::fs::{self, File};
use std::io::Write;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::time::Duration;

/// The largest file `write_file` will produce, including chunked appends. A generated project is
/// kilobytes; this only stops an accidental unbounded append from filling the disk.
const MAX_WRITE_BYTES: usize = 16 * 1024 * 1024;

#[derive(Clone, Serialize, Deserialize)]
pub struct DeviceRecord {
    pub device_id: String,
    pub display_name: String,
    /// Which account and backend this device was paired with. An installation that changes user
    /// or backend must not keep using another identity's device record (A07). Empty on records
    /// written before 1.2.1; they gain the binding on their next successful heartbeat.
    #[serde(default)]
    pub user_id: String,
    #[serde(default)]
    pub backend: String,
}

fn data_dir() -> PathBuf {
    crate::credential::data_dir()
}

fn record_path() -> PathBuf {
    data_dir().join("device.json")
}

fn load_record() -> Option<DeviceRecord> {
    fs::read_to_string(record_path())
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
}

fn save_record(record: &DeviceRecord) {
    let _ = fs::write(
        record_path(),
        serde_json::to_vec(record).unwrap_or_default(),
    );
}

/// The backend names a device-credential refusal `device_auth`. Any other 401 is the caller's
/// session token, and must never make the client forget a device identity it still owns.
fn is_device_auth_refusal(body: &str) -> bool {
    body.contains("device_auth")
}

pub fn device_headers(token: &str) -> Result<reqwest::header::HeaderMap, String> {
    let record = load_record().ok_or("device_not_paired")?;
    let credential = crate::credential::load().ok_or("device_not_paired")?;
    let mut headers = reqwest::header::HeaderMap::new();
    headers.insert(
        reqwest::header::AUTHORIZATION,
        format!("Bearer {token}")
            .parse()
            .map_err(|e: reqwest::header::InvalidHeaderValue| e.to_string())?,
    );
    headers.insert(
        "X-Alex-Device-Id",
        record
            .device_id
            .parse()
            .map_err(|e: reqwest::header::InvalidHeaderValue| e.to_string())?,
    );
    headers.insert(
        "X-Alex-Device-Credential",
        credential
            .parse()
            .map_err(|e: reqwest::header::InvalidHeaderValue| e.to_string())?,
    );
    Ok(headers)
}

/// Every call to the local backend goes through this one bounded client.
///
/// A bounded timeout is a lifecycle requirement, not a style choice: the device loop talks to the
/// backend every few seconds, and the WebView keeps only a small pool of connections for IPC. A
/// request that never returns from a backend that died would hold those connections and block
/// every later command - including the `ensure_backend` that would bring the backend back.
pub(crate) fn local_client() -> reqwest::Client {
    static CLIENT: OnceLock<reqwest::Client> = OnceLock::new();
    CLIENT
        .get_or_init(|| {
            reqwest::Client::builder()
                .connect_timeout(Duration::from_secs(3))
                .timeout(Duration::from_secs(5))
                .build()
                .unwrap_or_else(|_| reqwest::Client::new())
        })
        .clone()
}

#[tauri::command]
pub async fn pair_device(
    backend_url: String,
    token: String,
    display_name: String,
    user_id: Option<String>,
) -> Result<Value, String> {
    let account = user_id.unwrap_or_default();
    let mut previous_device: Option<String> = None;
    if let (Some(record), Some(_)) = (load_record(), crate::credential::load()) {
        // An explicit change of account or backend must not reuse another identity's device.
        let account_changed =
            !record.user_id.is_empty() && !account.is_empty() && record.user_id != account;
        let backend_changed = !record.backend.is_empty() && record.backend != backend_url;
        if !account_changed && !backend_changed {
            previous_device = Some(record.device_id.clone());
            let client = local_client();
            let heartbeat = client
                .post(format!("{backend_url}/tools/devices/heartbeat"))
                .headers(device_headers(&token)?)
                .send()
                .await;
            match heartbeat {
                Ok(response) if response.status() == reqwest::StatusCode::UNAUTHORIZED => {
                    let body = response.text().await.unwrap_or_default();
                    if !is_device_auth_refusal(&body) {
                        // An expired bearer token is not a lost device credential. Treating any
                        // 401 as one deleted a valid identity and re-paired once an hour, leaving
                        // a stale `paired_devices` row behind on every reconnect.
                        return Ok(json!({
                            "device_id": record.device_id,
                            "display_name": record.display_name,
                            "online": false,
                            "storage": crate::credential::storage_kind(),
                            "reason": "token_expired",
                        }));
                    }
                    // The stored credential really is not this device's: forget it and pair.
                    let _ = crate::credential::delete();
                    let _ = fs::remove_file(record_path());
                }
                other => {
                    // `online` is the verified heartbeat answer, never the bare presence of a
                    // credential.
                    let online = matches!(&other, Ok(response) if response.status().is_success());
                    if online && (record.user_id.is_empty() || record.backend.is_empty()) {
                        save_record(&DeviceRecord {
                            user_id: if record.user_id.is_empty() {
                                account.clone()
                            } else {
                                record.user_id.clone()
                            },
                            backend: if record.backend.is_empty() {
                                backend_url.clone()
                            } else {
                                record.backend.clone()
                            },
                            ..record.clone()
                        });
                    }
                    return Ok(json!({
                        "device_id": record.device_id,
                        "display_name": record.display_name,
                        "online": online,
                        "storage": crate::credential::storage_kind(),
                    }));
                }
            }
        } else {
            let _ = crate::credential::delete();
            let _ = fs::remove_file(record_path());
        }
    }
    let client = local_client();
    let alias = {
        let trimmed = display_name.trim();
        if trimmed.is_empty() {
            "Windows device".to_string()
        } else {
            trimmed.to_string()
        }
    };
    let response = client
        .post(format!("{backend_url}/tools/devices/pair"))
        .bearer_auth(&token)
        .json(&json!({
            "display_name": alias,
            "platform": "windows",
            // `ui` and `screenshot` describe what this host can really do through uia.ps1
            // (list_windows, inspect, invoke, set_value, send_keys, save_dialog, screenshot).
            // Omitting them made a working UI Automation surface look unsupported in every
            // capability report, and the product quietly fell back to file-only execution.
            "capabilities": [
                "fs",
                "process",
                "registry",
                "credential",
                "system",
                "ui",
                "screenshot",
            ],
            "previous_device_id": previous_device,
        }))
        .send()
        .await
        .map_err(|e| e.to_string())?;
    let body: Value = response.json().await.map_err(|e| e.to_string())?;
    let device_id = body
        .get("device_id")
        .and_then(Value::as_str)
        .ok_or("pair_failed")?
        .to_string();
    let credential = body
        .get("credential")
        .and_then(Value::as_str)
        .ok_or("pair_failed")?;
    crate::credential::store(credential)?;
    let record = DeviceRecord {
        device_id,
        display_name: body
            .get("display_name")
            .and_then(Value::as_str)
            .unwrap_or("Windows device")
            .to_string(),
        user_id: account,
        backend: backend_url.clone(),
    };
    save_record(&record);
    Ok(json!({
        "device_id": record.device_id,
        "display_name": record.display_name,
        "online": true,
        "storage": crate::credential::storage_kind(),
    }))
}

#[tauri::command]
pub fn device_status() -> Value {
    match load_record() {
        Some(record) => json!({
            "paired": true,
            "device_id": record.device_id,
            "display_name": record.display_name,
            "online": crate::credential::load().is_some(),
            "storage": crate::credential::storage_kind(),
        }),
        None => json!({"paired": false, "online": false, "storage": "none"}),
    }
}

#[tauri::command]
pub async fn forget_device(backend_url: String, token: String) -> Result<Value, String> {
    if let Some(record) = load_record() {
        let client = local_client();
        let _ = client
            .post(format!(
                "{backend_url}/tools/devices/{}/forget",
                record.device_id
            ))
            .bearer_auth(&token)
            .send()
            .await;
    }
    crate::credential::delete()?;
    let _ = fs::remove_file(record_path());
    Ok(json!({"paired": false, "online": false, "storage": "none"}))
}

#[tauri::command]
pub async fn rotate_device_credential(backend_url: String, token: String) -> Result<Value, String> {
    let record = load_record().ok_or("device_not_paired")?;
    let client = local_client();
    let response = client
        .post(format!(
            "{backend_url}/tools/devices/{}/rotate",
            record.device_id
        ))
        .bearer_auth(&token)
        .send()
        .await
        .map_err(|e| e.to_string())?;
    let body: Value = response.json().await.map_err(|e| e.to_string())?;
    let credential = body
        .get("credential")
        .and_then(Value::as_str)
        .ok_or("rotate_failed")?;
    crate::credential::store(credential)?;
    Ok(json!({
        "device_id": record.device_id,
        "display_name": record.display_name,
        "online": true,
        "storage": crate::credential::storage_kind(),
        "rotated": true,
    }))
}

#[tauri::command]
pub fn store_user_credential(name: String, secret: String) -> Result<Value, String> {
    crate::credential::store_named(&name, &secret)?;
    Ok(json!({"reference": name, "stored": true}))
}

#[tauri::command]
pub fn list_user_credentials() -> Vec<String> {
    crate::credential::list_named()
}

#[tauri::command]
pub fn delete_user_credential(name: String) -> Result<Value, String> {
    crate::credential::delete_named(&name)?;
    Ok(json!({"reference": name, "deleted": true}))
}

fn inflight_jobs() -> &'static Mutex<HashSet<String>> {
    static JOBS: OnceLock<Mutex<HashSet<String>>> = OnceLock::new();
    JOBS.get_or_init(|| Mutex::new(HashSet::new()))
}

/// The native journal: what this device has already started or finished.
///
/// It is the reason a lost result POST (or a crash of this process) can never make a command
/// run twice. `started` means the side effect may already have happened; `done` holds the
/// result that must be re-delivered; `unknown` means the outcome could not be decided and
/// must never be replayed automatically.
#[derive(Clone, Serialize, Deserialize)]
struct JournalEntry {
    claim_id: String,
    digest: String,
    phase: String,
    #[serde(default)]
    result: Option<Value>,
}

fn journal_path() -> PathBuf {
    data_dir().join("host-journal.json")
}

/// Serializes journal read-modify-write cycles. The file is the source of truth, so a fresh
/// process (or a test with its own `ALEX_DEVICE_DIR`) sees exactly what the last write left.
fn journal_lock() -> &'static Mutex<()> {
    static LOCK: OnceLock<Mutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| Mutex::new(()))
}

fn journal_load() -> HashMap<String, JournalEntry> {
    fs::read_to_string(journal_path())
        .ok()
        .and_then(|text| serde_json::from_str::<HashMap<String, JournalEntry>>(&text).ok())
        .unwrap_or_default()
}

fn persist_journal(map: &HashMap<String, JournalEntry>) {
    let tmp = journal_path().with_extension("json.tmp");
    if let Ok(mut file) = File::create(&tmp) {
        if file
            .write_all(&serde_json::to_vec(map).unwrap_or_default())
            .is_ok()
        {
            let _ = file.sync_all();
            let _ = fs::rename(&tmp, journal_path());
        }
    }
}

fn journal_read(run_id: &str) -> Option<JournalEntry> {
    let _guard = journal_lock().lock().ok()?;
    journal_load().remove(run_id)
}

fn journal_write(run_id: &str, entry: JournalEntry) {
    if let Ok(_guard) = journal_lock().lock() {
        let mut map = journal_load();
        map.insert(run_id.to_string(), entry);
        persist_journal(&map);
    }
}

fn journal_remove(run_id: &str) {
    if let Ok(_guard) = journal_lock().lock() {
        let mut map = journal_load();
        if map.remove(run_id).is_some() {
            persist_journal(&map);
        }
    }
}

/// Test seam: forget every local journal entry and delete the file.
pub fn reset_journal() {
    let _guard = journal_lock().lock();
    let _ = fs::remove_file(journal_path());
}

/// A POST with the device headers; `Err(())` means it never reached the backend.
async fn backend_post(
    client: &reqwest::Client,
    url: &str,
    token: &str,
    body: &Value,
) -> Result<reqwest::StatusCode, ()> {
    let Ok(headers) = device_headers(token) else {
        return Err(());
    };
    match client.post(url).headers(headers).json(body).send().await {
        Ok(response) => Ok(response.status()),
        Err(_) => Err(()),
    }
}

/// A POST that refreshes the access token once if the current one is rejected. The refresh
/// lives in the native layer, so the host keeps working after the JWT rolls over without the
/// app being restarted.
async fn authed_post(
    client: &reqwest::Client,
    base: &str,
    token: &mut String,
    url: &str,
    body: &Value,
) -> Option<reqwest::StatusCode> {
    match backend_post(client, url, token, body).await {
        Ok(status) if status != reqwest::StatusCode::UNAUTHORIZED => return Some(status),
        _ => {}
    }
    let fresh = refresh_token(base).await?;
    *token = fresh;
    backend_post(client, url, token, body).await.ok()
}

/// Rotate the persistent session into a fresh access token. Single-flight lives inside
/// ``session`` so a host refresh and a webview restore cannot replay a consumed refresh secret
/// against each other.
async fn refresh_token(backend_url: &str) -> Option<String> {
    crate::session::refresh_access_token(backend_url).await
}

/// Fetch this device's jobs, refreshing the token once if it has expired.
async fn fetch_jobs(
    client: &reqwest::Client,
    base: &str,
    token: &str,
) -> Result<(Vec<Value>, String), String> {
    let url = format!("{base}/tools/devices/jobs");
    let headers = device_headers(token)?;
    match client.get(&url).headers(headers).send().await {
        Ok(response) if response.status().is_success() => {
            let jobs = response.json().await.map_err(|error| error.to_string())?;
            Ok((jobs, token.to_string()))
        }
        Ok(response) if response.status() == reqwest::StatusCode::UNAUTHORIZED => {
            let refused = response.text().await.unwrap_or_default();
            let fresh = match refresh_token(base).await {
                Some(value) => value,
                None => {
                    return Err(format!(
                        "unauthorized_refresh:{}",
                        refused.chars().take(160).collect::<String>()
                    ))
                }
            };
            let headers = device_headers(&fresh)?;
            let retry = client
                .get(&url)
                .headers(headers)
                .send()
                .await
                .map_err(|error| error.to_string())?;
            if !retry.status().is_success() {
                // Keep the backend's own reason in the message: "unauthorized" alone cannot tell
                // an expired token from a device credential that does not match.
                let body = retry.text().await.unwrap_or_default();
                return Err(format!(
                    "unauthorized:{}:{}",
                    refused.chars().take(120).collect::<String>(),
                    body.chars().take(120).collect::<String>()
                ));
            }
            let jobs = retry.json().await.map_err(|error| error.to_string())?;
            Ok((jobs, fresh))
        }
        Ok(response) => Err(format!("jobs_status_{}", response.status().as_u16())),
        Err(error) => Err(error.to_string()),
    }
}

/// How a delivery attempt ended.
///
/// A refused payload (validation, scope, a run that no longer exists) is not evidence that the
/// backend will accept the same bytes later: retrying it forever only re-sends a request the
/// backend already answered. Transient failures (network, 5xx, throttling) are retried on the
/// next poll instead, and the journal keeps the result until it is accepted.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Delivery {
    Delivered,
    Retry,
    Rejected,
}

fn delivery_outcome(status: reqwest::StatusCode) -> Delivery {
    if status.is_success() {
        return Delivery::Delivered;
    }
    let code = status.as_u16();
    // 409 means the backend already holds this result (the executor consumed it). The journal
    // entry has served its purpose even though this POST was not the one that stored it.
    if code == 409 {
        return Delivery::Delivered;
    }
    if code == 408 || code == 425 || code == 429 || status.is_server_error() {
        return Delivery::Retry;
    }
    Delivery::Rejected
}

/// Deliver a stored result and acknowledge it. Returns true only once the backend has it.
async fn deliver_and_ack(
    client: &reqwest::Client,
    base: &str,
    token: &mut String,
    run_id: &str,
    body: &Value,
) -> Delivery {
    let result_url = format!("{base}/tools/runs/{run_id}/host-result");
    match authed_post(client, base, token, &result_url, body).await {
        Some(status) => match delivery_outcome(status) {
            Delivery::Delivered => {}
            other => return other,
        },
        None => return Delivery::Retry,
    }
    let claim_id = body.get("claim_id").cloned().unwrap_or_else(|| json!(""));
    let ack_url = format!("{base}/tools/runs/{run_id}/host-ack");
    match authed_post(
        client,
        base,
        token,
        &ack_url,
        &json!({"claim_id": claim_id}),
    )
    .await
    {
        Some(status) => match delivery_outcome(status) {
            // A lost ACK is retried from the journal; the result itself was accepted.
            Delivery::Delivered => Delivery::Delivered,
            Delivery::Retry => Delivery::Retry,
            Delivery::Rejected => Delivery::Delivered,
        },
        None => Delivery::Retry,
    }
}

/// Decline a job whose effect may already have run. Never a success, never a replay.
async fn report_unknown(
    client: &reqwest::Client,
    base: &str,
    token: &str,
    run_id: &str,
    claim_id: &str,
    digest: &str,
) {
    let url = format!("{base}/tools/runs/{run_id}/host-result");
    let body = json!({
        "digest": digest,
        "claim_id": claim_id,
        "status": "unknown",
        "exit_code": Value::Null,
        "stdout": "",
        "stderr": "",
        "text": "",
        "metadata": {},
    });
    let _ = backend_post(client, &url, token, &body).await;
}

/// One job, from claim to acknowledged result. The journal decides whether the command may run
/// at all: a stored result is re-delivered, a started-but-unfinished entry is declined.
async fn handle_job(
    client: reqwest::Client,
    backend: String,
    mut token: String,
    run_id: String,
    claim_id: String,
    digest: String,
    name: String,
    args: Value,
    roots: Vec<String>,
) {
    if let Some(entry) = journal_read(&run_id) {
        let phase = entry.phase.clone();
        match phase.as_str() {
            "done" => {
                if let Some(result) = entry.result.clone() {
                    match deliver_and_ack(&client, &backend, &mut token, &run_id, &result).await {
                        Delivery::Delivered => journal_remove(&run_id),
                        Delivery::Retry => {}
                        Delivery::Rejected => {
                            // The backend refused these bytes. Keep them as evidence, stop posting.
                            journal_write(
                                &run_id,
                                JournalEntry {
                                    phase: "rejected".into(),
                                    ..entry
                                },
                            );
                        }
                    }
                }
                return;
            }
            "unknown" | "rejected" => return,
            "started" => {
                report_unknown(
                    &client,
                    &backend,
                    &token,
                    &run_id,
                    &entry.claim_id,
                    &entry.digest,
                )
                .await;
                journal_write(
                    &run_id,
                    JournalEntry {
                        phase: "unknown".into(),
                        ..entry
                    },
                );
                return;
            }
            _ => {}
        }
    }
    let started_url = format!("{backend}/tools/runs/{run_id}/host-started");
    let _ = backend_post(
        &client,
        &started_url,
        &token,
        &json!({"claim_id": claim_id}),
    )
    .await;
    journal_write(
        &run_id,
        JournalEntry {
            claim_id: claim_id.clone(),
            digest: digest.clone(),
            phase: "started".into(),
            result: None,
        },
    );
    let run_id_for_tool = run_id.clone();
    let stop_token = token.clone();
    let backend_stop = backend.clone();
    let outcome = tokio::task::spawn_blocking(move || {
        let stop_id = run_id_for_tool.clone();
        run_local_tool(&name, &args, &roots, &run_id_for_tool, move || {
            poll_stopped(&backend_stop, &stop_token, &stop_id)
        })
    })
    .await;
    let Ok(outcome) = outcome else {
        return;
    };
    let outcome = clamp_outcome(outcome);
    let result = json!({
        "digest": digest,
        "claim_id": claim_id,
        "status": "completed",
        "exit_code": outcome.exit_code,
        "stdout": outcome.stdout,
        "stderr": outcome.stderr,
        "text": outcome.text,
        "metadata": outcome.metadata,
    });
    journal_write(
        &run_id,
        JournalEntry {
            claim_id: claim_id.clone(),
            digest: digest.clone(),
            phase: "done".into(),
            result: Some(result.clone()),
        },
    );
    match deliver_and_ack(&client, &backend, &mut token, &run_id, &result).await {
        Delivery::Delivered => journal_remove(&run_id),
        // Transient: the next poll re-delivers from the journal, never re-runs the tool.
        Delivery::Retry => {}
        // Refused: keep the bytes as evidence and stop posting this run.
        Delivery::Rejected => journal_write(
            &run_id,
            JournalEntry {
                claim_id,
                digest,
                phase: "rejected".into(),
                result: Some(result),
            },
        ),
    }
}

#[tauri::command]
pub async fn execute_host_jobs(
    backend_url: String,
    token: String,
    roots: Vec<String>,
) -> Result<Value, String> {
    let client = local_client();
    let (jobs, token) = fetch_jobs(&client, &backend_url, &token).await?;
    let mut started = 0;
    for job in jobs {
        let id = job
            .get("id")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        if id.is_empty() {
            continue;
        }
        {
            let Ok(mut guard) = inflight_jobs().lock() else {
                continue;
            };
            if !guard.insert(id.clone()) {
                continue;
            }
        }
        let digest = job
            .get("input_digest")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let name = job
            .get("tool_name")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let args = job
            .get("host_args")
            .cloned()
            .unwrap_or(Value::Object(Default::default()));
        let claim_id = job
            .get("claim_id")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let backend = backend_url.clone();
        let token_job = token.clone();
        let run_id = id.clone();
        let roots_for_job = roots.clone();
        let client_job = client.clone();
        tokio::spawn(async move {
            handle_job(
                client_job,
                backend,
                token_job,
                run_id,
                claim_id,
                digest,
                name,
                args,
                roots_for_job,
            )
            .await;
            if let Ok(mut guard) = inflight_jobs().lock() {
                guard.remove(&id);
            }
        });
        started += 1;
    }
    let _ = client
        .post(format!("{backend_url}/tools/devices/heartbeat"))
        .headers(device_headers(&token)?)
        .send()
        .await;
    Ok(json!({"started": started, "completed": started}))
}

fn poll_stopped(backend_url: &str, token: &str, run_id: &str) -> bool {
    let Ok(headers) = device_headers(token) else {
        return true;
    };
    let client = match reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(2))
        .build()
    {
        Ok(client) => client,
        Err(_) => return false,
    };
    let Ok(response) = client
        .get(format!("{backend_url}/tools/runs/{run_id}"))
        .headers(headers)
        .send()
    else {
        return false;
    };
    let Ok(body) = response.json::<Value>() else {
        return false;
    };
    matches!(
        body.get("status").and_then(Value::as_str),
        Some("stopped" | "failed" | "denied")
    )
}

pub struct LocalOutcome {
    pub exit_code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
    pub text: String,
    pub metadata: Value,
}

fn run_local_tool(
    name: &str,
    args: &Value,
    roots: &[String],
    tool_run_id: &str,
    should_stop: impl Fn() -> bool,
) -> LocalOutcome {
    // The vocabulary is the same on every platform - the model is told about the same tool names -
    // but a tool that only exists on Windows says so here instead of trying to run a Windows binary.
    #[cfg(not(windows))]
    if WINDOWS_ONLY_TOOLS.contains(&name) {
        return windows_only_tool();
    }
    match name {
        "get_system_info" => system_info(),
        "get_known_folders" => known_folders(),
        "list_directory" => fs_list(str_arg(args, "path"), roots),
        "read_file" => fs_read(str_arg(args, "path"), roots),
        "hash_file" => fs_hash(str_arg(args, "path"), roots),
        "write_file" => fs_write(args, roots),
        "create_directory" => fs_create_dir(str_arg(args, "path"), roots),
        "copy_file" => fs_copy(args, roots),
        "move_file" => fs_move(args, roots),
        "search_files" => fs_search(args, roots),
        "search_code" => fs_search_code(args, roots),
        "patch_file" => fs_patch(args, roots),
        "delete_file" => fs_delete_file(str_arg(args, "path"), roots),
        "delete_directory" => fs_delete_dir(str_arg(args, "path"), roots),
        "mass_delete" => critical_tool("mass_delete", args),
        "run_process" | "run_powershell" | "run_python" => {
            run_exec(name, args, roots, tool_run_id, should_stop)
        }
        "stop_process" => {
            let pid = crate::process::stop_job(&str_arg(args, "tool_run_id"));
            let mut out = ok_text("stopped".into());
            out.metadata = json!({"pid": pid, "verified_dead": true});
            out
        }
        "process_status" => {
            ok_text(crate::process::job_status(&str_arg(args, "tool_run_id")).into())
        }
        // Windows UI Automation. The operation itself lives in an embedded PowerShell script that
        // only reads a JSON parameter file this code writes; no model text is interpolated into
        // the script. Every action re-observes the window/element before reporting success.
        "window_op" => window_op(args, tool_run_id),
        "window_inspect" | "window_act" => window_op(args, tool_run_id),
        "list_processes" => list_processes(tool_run_id),
        "inspect_process" => inspect_process(args, tool_run_id),
        "list_volumes" => list_volumes(tool_run_id),
        "list_installed_software" => list_installed_software(tool_run_id),
        "registry_read" | "read_registry" => registry_op("query", args, tool_run_id),
        "registry_write" | "write_registry" => registry_op("add", args, tool_run_id),
        "delete_registry_value" => registry_op("delete_value", args, tool_run_id),
        "delete_registry_key" => registry_op("delete_key", args, tool_run_id),
        "windows_service_status" | "query_service" => service_op(args, tool_run_id, false),
        "windows_service_control" | "start_service" | "stop_service" | "restart_service" => {
            service_named(name, args, tool_run_id)
        }
        "change_service_settings" => change_service_settings(args, tool_run_id),
        "scheduled_task" => scheduled_task(args, tool_run_id),
        "firewall_rule" => firewall_rule(args, tool_run_id),
        "install_software" => winget_op("install", args, tool_run_id),
        "uninstall_software" => winget_op("uninstall", args, tool_run_id),
        "set_environment" => set_environment(args, tool_run_id),
        "credential_list" => ok_text(crate::credential::list_named().join("\n")),
        "credential_use" => credential_use(args),
        "format_volume" | "manage_partition" | "boot_config" | "bitlocker_change"
        | "system_shutdown" => critical_tool(name, args),
        name if name.starts_with("git_") => crate::git::run_git(name, args, roots, tool_run_id),
        _ => err_text("unknown_tool"),
    }
}

fn str_arg(args: &Value, key: &str) -> String {
    args.get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .trim_matches('"')
        .to_string()
}

fn argv_arg(args: &Value) -> Vec<String> {
    args.get("argv")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(|item| item.to_string())
                .collect()
        })
        .unwrap_or_default()
}

fn known_folders() -> LocalOutcome {
    let (desktop, documents, downloads) = crate::platform::known_folders();
    if desktop.is_none() && documents.is_none() && downloads.is_none() {
        return err_text("known_folder_unavailable");
    }
    let text = format!(
        "desktop={}\ndocuments={}\ndownloads={}",
        desktop.clone().unwrap_or_default(),
        documents.clone().unwrap_or_default(),
        downloads.clone().unwrap_or_default()
    );
    let mut out = ok_text(text);
    out.metadata = json!({
        "desktop": desktop,
        "documents": documents,
        "downloads": downloads,
    });
    out
}

fn system_info() -> LocalOutcome {
    let facts = crate::platform::system_info();
    let text = format!(
        "platform={}\nos_version={}\ncpu_logical_processors={}\nram_total_mb={}\nram_avail_mb={}\nsystem_disk_free_gb={}",
        facts.platform,
        facts.os_version,
        facts.cpu_logical_processors,
        facts.ram_total_mb,
        facts.ram_avail_mb,
        facts.disk_free_gb
    );
    let mut out = ok_text(text);
    out.metadata = json!({
        "platform": facts.platform,
        "os_version": facts.os_version,
        "cpu_logical_processors": facts.cpu_logical_processors,
        "ram_total_mb": facts.ram_total_mb,
        "ram_avail_mb": facts.ram_avail_mb,
        "system_disk_free_gb": facts.disk_free_gb,
    });
    out
}

/// The backend accepts at most this many characters per host result field (`HostResult`).
///
/// A `read_file` of a 157 KB DxDiag report built `sha256=<64 hex>\n` (72 chars) plus a 20 000-char
/// body = 20 072 characters; the backend answered 422, the host marked the journal entry rejected,
/// kept handing the same job back every 400 ms and the tool waited for its 300 s timeout. Every
/// outcome is clamped here so no adapter can exceed the wire contract.
pub(crate) const HOST_OUTPUT_CHAR_LIMIT: usize = 20_000;

pub(crate) fn clamp_outcome(mut outcome: LocalOutcome) -> LocalOutcome {
    outcome.stdout = outcome
        .stdout
        .chars()
        .take(HOST_OUTPUT_CHAR_LIMIT)
        .collect();
    outcome.stderr = outcome
        .stderr
        .chars()
        .take(HOST_OUTPUT_CHAR_LIMIT)
        .collect();
    outcome.text = outcome.text.chars().take(HOST_OUTPUT_CHAR_LIMIT).collect();
    outcome
}

fn ok_text(text: String) -> LocalOutcome {
    LocalOutcome {
        exit_code: Some(0),
        stdout: text.clone(),
        stderr: String::new(),
        text,
        metadata: json!({}),
    }
}

fn err_text(code: &str) -> LocalOutcome {
    LocalOutcome {
        exit_code: Some(1),
        stdout: String::new(),
        stderr: code.to_string(),
        text: code.to_string(),
        metadata: json!({"error": code}),
    }
}

pub(crate) fn err_public(code: &str) -> LocalOutcome {
    err_text(code)
}

pub(crate) fn critical_blocked(name: &str, args: &Value) -> LocalOutcome {
    critical_tool(name, args)
}

pub(crate) fn redact_text(text: &str) -> String {
    let mut result = text.to_string();
    for scheme in ["https://", "http://"] {
        let mut start = 0;
        while let Some(idx) = result[start..].find(scheme) {
            let abs = start + idx + scheme.len();
            if let Some(at) = result[abs..].find('@') {
                let creds = &result[abs..abs + at];
                if creds.contains(':') && !creds.contains('/') {
                    result.replace_range(abs..abs + at, "[redacted]");
                    start = abs + "[redacted]".len();
                    continue;
                }
            }
            start = abs;
        }
    }
    result
}

fn fs_list(path: String, roots: &[String]) -> LocalOutcome {
    let Ok(dir) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    let listing = fs::read_dir(&dir)
        .map(|entries| {
            entries
                .flatten()
                .map(|e| e.file_name().to_string_lossy().into_owned())
                .take(200)
                .collect::<Vec<_>>()
                .join("\n")
        })
        .unwrap_or_default();
    ok_text(listing)
}

fn fs_read(path: String, roots: &[String]) -> LocalOutcome {
    let Ok(file) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    match fs::read(&file) {
        Ok(bytes) => {
            let digest = sha256_hex(&bytes);
            let prefix = format!("sha256={digest}\n");
            // The digest line is part of the 20 000-character result, so the body takes what is
            // left instead of adding 72 characters on top of a full 20 000-character body.
            let budget = HOST_OUTPUT_CHAR_LIMIT.saturating_sub(prefix.chars().count());
            let body: String = String::from_utf8_lossy(&bytes)
                .chars()
                .take(budget)
                .collect();
            let mut out = ok_text(format!("{prefix}{body}"));
            out.metadata = json!({"before_sha256": digest, "sha256": digest, "path": path});
            clamp_outcome(out)
        }
        Err(_) => err_text("read_failed"),
    }
}

fn fs_hash(path: String, roots: &[String]) -> LocalOutcome {
    let Ok(file) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    match fs::read(&file) {
        Ok(bytes) => {
            let digest = sha256_hex(&bytes);
            let mut out = ok_text(digest.clone());
            out.metadata = json!({"digest": digest, "sha256": digest, "path": path});
            out
        }
        Err(_) => err_text("read_failed"),
    }
}

fn fs_write(args: &Value, roots: &[String]) -> LocalOutcome {
    let path = str_arg(args, "path");
    let Ok(file) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    // The body is opaque data: never trim it. `str_arg` strips leading/trailing quotes (tolerating a
    // model that wraps a path in quotes), and applied to content it deleted a Python file's leading
    // `"""` docstring. The file then differed from what was requested, `write_file` reported
    // `write_verification_failed`, and the model retried the same correct write.
    let content = args
        .get("content")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    // A package file is often the first thing written into a new directory. Creating the missing
    // parent keeps one failed `write_file` from stalling a multi-step task; `resolve` already
    // checked that the whole path is local, `..`-free and not a secret path.
    if let Some(parent) = file.parent() {
        if !parent.as_os_str().is_empty() && !parent.exists() {
            if fs::create_dir_all(parent).is_err() {
                return err_text("write_failed");
            }
        }
    }
    let expected = args.get("expected_before_sha256").and_then(Value::as_str);
    let before_bytes = fs::read(&file).ok();
    let before = before_bytes.as_ref().map(|bytes| sha256_hex(bytes));
    if let Some(expected) = expected.filter(|value| !value.is_empty()) {
        match before.as_deref() {
            Some(actual) if actual == expected => {}
            _ => return err_text("conflict"),
        }
    }
    // `mode: "append"` is the chunked-write primitive: the model's single response is capped by
    // its own output budget, so a real source file arrives in a few bounded calls. The merge and
    // the replacement are still one atomic write - a crash leaves the old file, never half of the
    // new one.
    let append = args.get("mode").and_then(Value::as_str) == Some("append");
    let body = if append {
        match before_bytes {
            Some(existing) => {
                if existing.len() + content.len() > MAX_WRITE_BYTES {
                    return err_text("file_too_large");
                }
                let mut merged = existing;
                merged.extend_from_slice(content.as_bytes());
                merged
            }
            None => return err_text("append_target_missing"),
        }
    } else {
        content.into_bytes()
    };
    let tmp = file.with_file_name(format!(
        ".{}.alex-tmp",
        file.file_name().unwrap_or_default().to_string_lossy()
    ));
    if atomic_write(&tmp, &body).is_err() {
        return err_text("write_failed");
    }
    if replace_file(&tmp, &file).is_err() {
        let _ = fs::remove_file(&tmp);
        return err_text("write_failed");
    }
    let after = fs::read(&file).ok().map(|bytes| sha256_hex(&bytes));
    let mut out = ok_text("written".into());
    out.metadata = json!({
        "before_sha256": before,
        "after_sha256": after,
        "files_changed": 1,
        "path": path
    });
    out
}

fn atomic_write(path: &std::path::Path, bytes: &[u8]) -> std::io::Result<()> {
    let mut file = File::create(path)?;
    file.write_all(bytes)?;
    file.sync_all()?;
    Ok(())
}

fn replace_file(tmp: &std::path::Path, dest: &std::path::Path) -> std::io::Result<()> {
    crate::platform::replace_file(tmp, dest)
}

fn fs_create_dir(path: String, roots: &[String]) -> LocalOutcome {
    let Ok(dir) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    match fs::create_dir_all(dir) {
        Ok(()) => ok_text("created".into()),
        Err(_) => err_text("write_failed"),
    }
}

fn fs_copy(args: &Value, roots: &[String]) -> LocalOutcome {
    let src = str_arg(args, "source");
    let dst = str_arg(args, "destination");
    let (Ok(from), Ok(to)) = (
        crate::fs_guard::resolve(&src, roots),
        crate::fs_guard::resolve(&dst, roots),
    ) else {
        return err_text("path_denied");
    };
    match fs::copy(from, to) {
        Ok(_) => {
            let mut out = ok_text("copied".into());
            out.metadata = json!({"files_changed": 1});
            out
        }
        Err(_) => err_text("write_failed"),
    }
}

fn fs_move(args: &Value, roots: &[String]) -> LocalOutcome {
    let src = str_arg(args, "source");
    let dst = str_arg(args, "destination");
    let (Ok(from), Ok(to)) = (
        crate::fs_guard::resolve(&src, roots),
        crate::fs_guard::resolve(&dst, roots),
    ) else {
        return err_text("path_denied");
    };
    match fs::rename(from, to) {
        Ok(()) => {
            let mut out = ok_text("moved".into());
            out.metadata = json!({"files_changed": 1});
            out
        }
        Err(_) => err_text("write_failed"),
    }
}

fn fs_search(args: &Value, roots: &[String]) -> LocalOutcome {
    let root = str_arg(args, "root");
    let query = str_arg(args, "query").to_lowercase();
    let Ok(dir) = crate::fs_guard::resolve(&root, roots) else {
        return err_text("path_denied");
    };
    let mut hits = Vec::new();
    fn walk(dir: &std::path::Path, query: &str, hits: &mut Vec<String>, depth: u32) {
        if depth > 4 || hits.len() >= 200 {
            return;
        }
        let Ok(entries) = fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.eq_ignore_ascii_case(".git")
                || name.eq_ignore_ascii_case("node_modules")
                || name.eq_ignore_ascii_case(".venv")
            {
                continue;
            }
            if name.to_lowercase().contains(query) {
                hits.push(entry.path().to_string_lossy().into_owned());
            }
            if entry.path().is_dir() {
                walk(&entry.path(), query, hits, depth + 1);
            }
        }
    }
    walk(&dir, &query, &mut hits, 0);
    ok_text(hits.join("\n"))
}

fn fs_search_code(args: &Value, roots: &[String]) -> LocalOutcome {
    let root = str_arg(args, "root");
    let query = str_arg(args, "query");
    let Ok(dir) = crate::fs_guard::resolve(&root, roots) else {
        return err_text("path_denied");
    };
    let mut hits = Vec::new();
    fn walk(
        dir: &std::path::Path,
        query: &str,
        hits: &mut Vec<String>,
        files: &mut u32,
        depth: u32,
    ) {
        if depth > 6 || hits.len() >= 50 || *files >= 400 {
            return;
        }
        let Ok(entries) = fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.eq_ignore_ascii_case(".git")
                || name.eq_ignore_ascii_case("node_modules")
                || name.eq_ignore_ascii_case(".venv")
                || name.eq_ignore_ascii_case("target")
            {
                continue;
            }
            let path = entry.path();
            if path.is_dir() {
                walk(&path, query, hits, files, depth + 1);
                continue;
            }
            *files += 1;
            let Ok(text) = fs::read_to_string(&path) else {
                continue;
            };
            if text.len() > 200_000 {
                continue;
            }
            for (index, line) in text.lines().enumerate() {
                if line.contains(query) {
                    hits.push(format!(
                        "{}:{}:{}",
                        path.to_string_lossy(),
                        index + 1,
                        line.trim()
                    ));
                    if hits.len() >= 50 {
                        return;
                    }
                }
            }
        }
    }
    let mut files = 0;
    walk(&dir, &query, &mut hits, &mut files, 0);
    if hits.is_empty() {
        return ok_text(format!(
            "tool=search_code status=no_match scope={root} query={query} searched_files={files} recommended_next_action=inspect_files_or_reconsider_query"
        ));
    }
    ok_text(hits.join("\n"))
}

fn replace_patch_text(text: &str, old_text: &str, new_text: &str) -> Option<String> {
    // Keep the original bytes outside the match. Only translate line endings
    // when the file has a single unambiguous convention.
    let crlf = text.contains("\r\n");
    let mixed = crlf && text.split("\r\n").any(|line| line.contains(['\r', '\n']));
    if mixed || (!crlf && (!text.contains('\n') || text.contains('\r'))) {
        return text.contains(old_text).then(|| text.replacen(old_text, new_text, 1));
    }
    let adapt = |s: &str| {
        let lf = s.replace("\r\n", "\n");
        if crlf { lf.replace('\n', "\r\n") } else { lf }
    };
    let old = adapt(old_text);
    text.contains(&old).then(|| text.replacen(&old, &adapt(new_text), 1))
}

fn fs_patch(args: &Value, roots: &[String]) -> LocalOutcome {
    let path = str_arg(args, "path");
    let Ok(file) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    let expected = str_arg(args, "expected_before_sha256");
    let old_text = args
        .get("old_text")
        .and_then(Value::as_str)
        .unwrap_or_default();
    let new_text = args
        .get("new_text")
        .and_then(Value::as_str)
        .unwrap_or_default();
    let Ok(bytes) = fs::read(&file) else {
        return err_text("read_failed");
    };
    let before = sha256_hex(&bytes);
    if before != expected {
        let mut out = err_text("conflict");
        out.metadata = json!({"error": "conflict", "conflict": true, "before_sha256": before});
        return out;
    }
    let Ok(text) = String::from_utf8(bytes) else {
        return err_text("read_failed");
    };
    let Some(updated) = replace_patch_text(&text, old_text, new_text) else {
        return err_text("patch_mismatch");
    };
    let mut write_args = args.clone();
    if let Some(object) = write_args.as_object_mut() {
        object.insert("content".into(), json!(updated));
        object.insert("expected_before_sha256".into(), json!(before));
    }
    fs_write(&write_args, roots)
}

fn run_exec(
    name: &str,
    args: &Value,
    roots: &[String],
    tool_run_id: &str,
    should_stop: impl Fn() -> bool,
) -> LocalOutcome {
    let cwd = args
        .get("cwd")
        .and_then(Value::as_str)
        .map(|v| v.to_string())
        .or_else(|| std::env::var("USERPROFILE").ok());
    if let Some(path) = cwd.as_deref() {
        if crate::fs_guard::resolve(path, roots).is_err() {
            return err_text("path_denied");
        }
    }
    let extra = argv_arg(args);
    let timeout = args
        .get("timeout_seconds")
        .and_then(Value::as_u64)
        .unwrap_or(30)
        .min(120);
    let (exe, mut argv) = match name {
        "run_powershell" => (
            r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe".to_string(),
            vec!["-NoProfile".into(), "-NonInteractive".into()],
        ),
        "run_python" => {
            let exe = python_executable();
            let prefix = if exe.to_ascii_lowercase().ends_with("py.exe") {
                vec!["-3".into()]
            } else {
                vec![]
            };
            (exe, prefix)
        }
        _ => resolve_process_executable(&str_arg(args, "executable")),
    };
    if exe.is_empty() {
        return err_text("invalid_arguments");
    }
    // PowerShell is a Windows tool: on a platform that has no such thing the honest answer is that
    // it does not exist here, rather than an attempt to run a Windows binary.
    #[cfg(not(windows))]
    if name == "run_powershell" {
        return windows_only_tool();
    }
    argv.extend(extra);
    let elevate = args
        .get("elevate")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let wait = args.get("wait").and_then(Value::as_bool).unwrap_or(true);
    let mut out = crate::process::run_job(
        tool_run_id,
        &exe,
        &argv,
        cwd.as_deref(),
        Duration::from_secs(timeout),
        should_stop,
        elevate,
        wait,
    );
    out.stdout = redact_text(&out.stdout);
    out.stderr = redact_text(&out.stderr);
    out.text = redact_text(&out.text);
    out
}

/// Windows UI Automation through the host.
///
/// The operation is implemented by `uia.ps1`, embedded in this binary and written to a private
/// per-run directory together with a JSON parameter file. Arguments are never concatenated into
/// the script, so a window title or a typed value cannot change what the script does. The script
/// reports `ok` only after it has re-observed the state it was asked to produce; a missing element
/// or a pattern that the control does not expose is a typed failure, not a silent success.
fn window_op(args: &Value, tool_run_id: &str) -> LocalOutcome {
    if str_arg(args, "action").is_empty() {
        return err_text("invalid_arguments");
    }
    #[cfg(not(windows))]
    {
        let _ = tool_run_id;
        return windows_only_tool();
    }
    #[cfg(windows)]
    {
        let action = str_arg(args, "action");
        // `params` is accepted for callers that nest them; the model-facing tool is flat.
        let params = args.get("params").cloned().unwrap_or_else(|| args.clone());
        let allow_input = args
            .get("allow_input")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let timeout = args
            .get("timeout_seconds")
            .and_then(Value::as_u64)
            .unwrap_or(60)
            .min(120);
        let dir = std::env::temp_dir().join(format!("canalla-uia-{tool_run_id}"));
        if std::fs::create_dir_all(&dir).is_err() {
            return err_text("write_failed");
        }
        let args_file = dir.join("args.json");
        if std::fs::write(&args_file, params.to_string()).is_err() {
            return err_text("write_failed");
        }
        let script = dir.join("uia.ps1");
        if std::fs::write(&script, include_str!("uia.ps1")).is_err() {
            return err_text("write_failed");
        }
        let exe = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe";
        let argv = vec![
            "-NoProfile".to_string(),
            "-NonInteractive".to_string(),
            "-ExecutionPolicy".to_string(),
            "Bypass".to_string(),
            "-File".to_string(),
            script.to_string_lossy().to_string(),
            "-ArgsFile".to_string(),
            args_file.to_string_lossy().to_string(),
            "-Action".to_string(),
            action,
            "-AllowInput".to_string(),
            if allow_input {
                "1".to_string()
            } else {
                "0".to_string()
            },
        ];
        let mut out = crate::process::run_job(
            tool_run_id,
            exe,
            &argv,
            None,
            Duration::from_secs(timeout),
            || false,
            false,
            true,
        );
        out.stdout = redact_text(&out.stdout);
        out.stderr = redact_text(&out.stderr);
        if !out.stdout.trim().is_empty() {
            out.text = out.stdout.clone();
        } else {
            out.text = redact_text(&out.text);
        }
        out
    }
}

/// Resolve the executable a `run_process` call asked for.
///
/// A bare interpreter name means the same thing as `run_python`: run the Python this installation
/// can actually find. `PATH` on Windows 11 often points at the Microsoft Store alias stub, which
/// exits 9009 and writes nothing, so the model saw an empty stdout for `python -m h1_cli` while the
/// code was correct (live H1, 25 Oct). A path is never rewritten.
fn resolve_process_executable(requested: &str) -> (String, Vec<String>) {
    let bare = !requested.contains('\\') && !requested.contains('/');
    let lower = requested.trim().to_ascii_lowercase();
    if bare
        && matches!(
            lower.as_str(),
            "python" | "python3" | "python.exe" | "py" | "py.exe"
        )
    {
        let exe = python_executable();
        let prefix = if exe.to_ascii_lowercase().ends_with("py.exe") {
            vec!["-3".to_string()]
        } else {
            Vec::new()
        };
        return (exe, prefix);
    }
    (requested.to_string(), Vec::new())
}

fn python_executable() -> String {
    if let Ok(value) = std::env::var("ALEX_PYTHON") {
        if std::path::Path::new(&value).is_file() {
            return value;
        }
    }
    #[cfg(windows)]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            let root = std::path::PathBuf::from(local)
                .join("Programs")
                .join("Python");
            if let Ok(entries) = fs::read_dir(&root) {
                let mut dirs: Vec<_> = entries.flatten().map(|e| e.path()).collect();
                dirs.sort();
                dirs.reverse();
                for dir in dirs {
                    let candidate = dir.join("python.exe");
                    if candidate.is_file() {
                        return candidate.to_string_lossy().into_owned();
                    }
                }
            }
        }
        let root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
        for candidate in [
            format!(r"{root}\py.exe"),
            format!(r"{root}\System32\py.exe"),
            format!(r"{root}\SysWOW64\py.exe"),
        ] {
            if std::path::Path::new(&candidate).is_file() {
                return candidate;
            }
        }
        return "python.exe".to_string();
    }
    // POSIX has no fixed install location: the interpreter is on `PATH`, and a distribution that
    // ships one without `python3` is not a desktop anyone is using.
    #[cfg(not(windows))]
    {
        which_on_path("python3").unwrap_or_else(|| "python3".to_string())
    }
}

/// The first `name` on `PATH` that is a file, or `None`.
#[cfg(not(windows))]
fn which_on_path(name: &str) -> Option<String> {
    let path = std::env::var_os("PATH")?;
    std::env::split_paths(&path)
        .map(|dir| dir.join(name))
        .find(|candidate| candidate.is_file())
        .map(|candidate| candidate.to_string_lossy().into_owned())
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    format!("{:x}", hasher.finalize())
}

fn fs_delete_file(path: String, roots: &[String]) -> LocalOutcome {
    let Ok(file) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    if file.is_dir() {
        return err_text("not_a_file");
    }
    match fs::remove_file(&file) {
        Ok(()) => {
            let mut out = ok_text("deleted".into());
            out.metadata = json!({"files_changed": 1});
            out
        }
        Err(_) => err_text("delete_failed"),
    }
}

fn fs_delete_dir(path: String, roots: &[String]) -> LocalOutcome {
    let Ok(dir) = crate::fs_guard::resolve(&path, roots) else {
        return err_text("path_denied");
    };
    match fs::remove_dir_all(&dir) {
        Ok(()) => {
            let mut out = ok_text("deleted".into());
            out.metadata = json!({"files_changed": 1});
            out
        }
        Err(_) => err_text("delete_failed"),
    }
}

/// A Windows-only tool asked for on a platform that has no such thing: the honest answer is that
/// the tool does not exist here, not a failed attempt to run a Windows binary.
#[cfg_attr(windows, allow(dead_code))]
fn windows_only_tool() -> LocalOutcome {
    err_text("unsupported_platform")
}

/// The tools that describe a Windows machine: its registry, its services, `tasklist`/`wmic`,
/// `schtasks`, `netsh`, `setx` and `winget`. On another platform they answer
/// `unsupported_platform` rather than pretending.
#[allow(dead_code)]
const WINDOWS_ONLY_TOOLS: &[&str] = &[
    "list_processes",
    "inspect_process",
    "list_volumes",
    "list_installed_software",
    "registry_read",
    "read_registry",
    "registry_write",
    "write_registry",
    "delete_registry_value",
    "delete_registry_key",
    "windows_service_status",
    "query_service",
    "windows_service_control",
    "start_service",
    "stop_service",
    "restart_service",
    "change_service_settings",
    "scheduled_task",
    "firewall_rule",
    "install_software",
    "uninstall_software",
    "set_environment",
    "system_shutdown",
];

/// The path of a Windows system binary. The *tools* that use it are Windows-only and are gated in
/// [`run_local_tool`]; this is only the path builder, so it stays available on every platform.
fn system32_exe(name: &str) -> String {
    let root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
    format!(r"{root}\System32\{name}")
}

fn run_host_command(tool_run_id: &str, exe: &str, argv: &[String], elevate: bool) -> LocalOutcome {
    run_host_command_with_timeout(tool_run_id, exe, argv, elevate, Duration::from_secs(60))
}

fn run_host_command_with_timeout(
    tool_run_id: &str,
    exe: &str,
    argv: &[String],
    elevate: bool,
    timeout: Duration,
) -> LocalOutcome {
    let mut out = crate::process::run_job(
        tool_run_id,
        exe,
        argv,
        None,
        timeout,
        || false,
        elevate,
        true,
    );
    out.stdout = redact_text(&out.stdout);
    out.stderr = redact_text(&out.stderr);
    out.text = redact_text(&out.text);
    out
}

fn registry_op(action: &str, args: &Value, tool_run_id: &str) -> LocalOutcome {
    #[cfg(not(windows))]
    {
        // There is no registry on this platform. The tool answers honestly instead of trying to run
        // a Windows binary that does not exist here.
        let _ = (action, args, tool_run_id);
        return err_text("unsupported_platform");
    }
    #[cfg(windows)]
    {
        registry_op_windows(action, args, tool_run_id)
    }
}

#[cfg(windows)]
fn registry_op_windows(action: &str, args: &Value, tool_run_id: &str) -> LocalOutcome {
    let hive = str_arg(args, "hive");
    if hive != "HKCU" && hive != "HKLM" {
        return err_text("path_denied");
    }
    let key = str_arg(args, "key").replace('/', "\\");
    if key.is_empty() || key.split('\\').any(|part| part == "..") {
        return err_text("path_denied");
    }
    let path = format!("{hive}\\{key}");
    let name = str_arg(args, "name");
    let elevate = hive == "HKLM"
        || args
            .get("elevate")
            .and_then(Value::as_bool)
            .unwrap_or(false);
    match action {
        "add" => {
            let value = str_arg(args, "value");
            let mut argv = vec!["add".into(), path, "/f".into()];
            if !name.is_empty() {
                argv.extend([
                    "/v".into(),
                    name,
                    "/d".into(),
                    value,
                    "/t".into(),
                    "REG_SZ".into(),
                ]);
            }
            run_host_command(tool_run_id, &system32_exe("reg.exe"), &argv, elevate)
        }
        "delete_value" => {
            if name.is_empty() {
                return err_text("invalid_arguments");
            }
            run_host_command(
                tool_run_id,
                &system32_exe("reg.exe"),
                &["delete".into(), path, "/v".into(), name, "/f".into()],
                elevate,
            )
        }
        "delete_key" => run_host_command(
            tool_run_id,
            &system32_exe("reg.exe"),
            &["delete".into(), path, "/f".into()],
            elevate,
        ),
        _ => {
            let mut argv = vec!["query".into(), path];
            if !name.is_empty() {
                argv.extend(["/v".into(), name]);
            }
            run_host_command(tool_run_id, &system32_exe("reg.exe"), &argv, false)
        }
    }
}

fn service_op(args: &Value, tool_run_id: &str, control: bool) -> LocalOutcome {
    #[cfg(not(windows))]
    {
        let _ = (args, tool_run_id, control);
        return windows_only_tool();
    }
    #[cfg(windows)]
    {
        service_op_windows(args, tool_run_id, control)
    }
}

#[cfg(windows)]
fn service_op_windows(args: &Value, tool_run_id: &str, control: bool) -> LocalOutcome {
    let name = str_arg(args, "name");
    if name.is_empty() {
        return err_text("invalid_arguments");
    }
    let action = str_arg(args, "action");
    if !control {
        return run_host_command(
            tool_run_id,
            &system32_exe("sc.exe"),
            &["query".into(), name],
            false,
        );
    }
    let verb = if action == "stop" { "stop" } else { "start" };
    run_host_command(
        tool_run_id,
        &system32_exe("sc.exe"),
        &[verb.into(), name],
        true,
    )
}

fn service_named(tool: &str, args: &Value, tool_run_id: &str) -> LocalOutcome {
    #[cfg(not(windows))]
    {
        let _ = (tool, args, tool_run_id);
        return windows_only_tool();
    }
    #[cfg(windows)]
    {
        service_named_windows(tool, args, tool_run_id)
    }
}

#[cfg(windows)]
fn service_named_windows(tool: &str, args: &Value, tool_run_id: &str) -> LocalOutcome {
    let name = str_arg(args, "name");
    if name.is_empty() {
        return err_text("invalid_arguments");
    }
    match tool {
        "start_service" => run_host_command(
            tool_run_id,
            &system32_exe("sc.exe"),
            &["start".into(), name],
            true,
        ),
        "stop_service" => run_host_command(
            tool_run_id,
            &system32_exe("sc.exe"),
            &["stop".into(), name],
            true,
        ),
        "restart_service" => {
            let _ = run_host_command(
                tool_run_id,
                &system32_exe("sc.exe"),
                &["stop".into(), name.clone()],
                true,
            );
            run_host_command(
                tool_run_id,
                &system32_exe("sc.exe"),
                &["start".into(), name],
                true,
            )
        }
        _ => service_op(args, tool_run_id, true),
    }
}

fn change_service_settings(args: &Value, tool_run_id: &str) -> LocalOutcome {
    let name = str_arg(args, "name");
    let start_type = str_arg(args, "start_type");
    if name.is_empty() || !matches!(start_type.as_str(), "demand" | "auto" | "disabled") {
        return err_text("invalid_arguments");
    }
    run_host_command(
        tool_run_id,
        &system32_exe("sc.exe"),
        &["config".into(), name, "start=".into(), start_type],
        true,
    )
}

fn list_processes(tool_run_id: &str) -> LocalOutcome {
    let mut out = run_host_command(
        tool_run_id,
        &system32_exe("tasklist.exe"),
        &["/FO".into(), "CSV".into(), "/NH".into()],
        false,
    );
    let rows: Vec<String> = out
        .stdout
        .lines()
        .filter_map(|line| {
            let mut parts = line.split(',');
            let image = parts.next()?.trim_matches('"').to_string();
            let pid = parts.next()?.trim_matches('"').to_string();
            if image.is_empty() || pid.is_empty() {
                return None;
            }
            Some(format!("{image} {pid}"))
        })
        .take(200)
        .collect();
    out.text = rows.join("\n");
    out.stdout = out.text.clone();
    out
}

fn inspect_process(args: &Value, tool_run_id: &str) -> LocalOutcome {
    let pid = args.get("pid").and_then(Value::as_u64).unwrap_or(0);
    if pid == 0 {
        return err_text("invalid_arguments");
    }
    let mut out = run_host_command(
        tool_run_id,
        &system32_exe("tasklist.exe"),
        &[
            "/FI".into(),
            format!("PID eq {pid}"),
            "/FO".into(),
            "LIST".into(),
        ],
        false,
    );
    let kept: Vec<String> = out
        .stdout
        .lines()
        .filter(|line| {
            let lower = line.to_ascii_lowercase();
            lower.starts_with("image name:")
                || lower.starts_with("pid:")
                || lower.starts_with("session")
        })
        .map(str::to_string)
        .collect();
    out.text = kept.join("\n");
    out.stdout = out.text.clone();
    out
}

fn list_volumes(tool_run_id: &str) -> LocalOutcome {
    run_host_command(
        tool_run_id,
        &system32_exe("wmic.exe"),
        &[
            "logicaldisk".into(),
            "get".into(),
            "DeviceID,FileSystem,FreeSpace,Size".into(),
        ],
        false,
    )
}

fn list_installed_software(tool_run_id: &str) -> LocalOutcome {
    run_host_command(
        tool_run_id,
        &system32_exe("reg.exe"),
        &[
            "query".into(),
            r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall".into(),
        ],
        false,
    )
}

fn scheduled_task(args: &Value, tool_run_id: &str) -> LocalOutcome {
    let name = str_arg(args, "name");
    let action = str_arg(args, "action");
    let argv = match action.as_str() {
        "create" => vec![
            "/Create".into(),
            "/TN".into(),
            name,
            "/TR".into(),
            str_arg(args, "command"),
            "/SC".into(),
            "ONCE".into(),
            "/ST".into(),
            "00:00".into(),
            "/F".into(),
        ],
        "delete" => vec!["/Delete".into(), "/TN".into(), name, "/F".into()],
        "run" => vec!["/Run".into(), "/TN".into(), name],
        _ => vec![
            "/Query".into(),
            "/TN".into(),
            name,
            "/FO".into(),
            "LIST".into(),
        ],
    };
    if argv.iter().any(|item| item.is_empty()) {
        return err_text("invalid_arguments");
    }
    let elevate = action != "query";
    run_host_command(tool_run_id, &system32_exe("schtasks.exe"), &argv, elevate)
}

fn firewall_rule(args: &Value, tool_run_id: &str) -> LocalOutcome {
    let name = str_arg(args, "name");
    let action = str_arg(args, "action");
    let argv = match action.as_str() {
        "add" => vec![
            "advfirewall".into(),
            "firewall".into(),
            "add".into(),
            "rule".into(),
            format!("name={name}"),
            "dir=in".into(),
            "action=allow".into(),
        ],
        "delete" => vec![
            "advfirewall".into(),
            "firewall".into(),
            "delete".into(),
            "rule".into(),
            format!("name={name}"),
        ],
        _ => vec![
            "advfirewall".into(),
            "firewall".into(),
            "show".into(),
            "rule".into(),
            format!("name={name}"),
        ],
    };
    run_host_command(
        tool_run_id,
        &system32_exe("netsh.exe"),
        &argv,
        action != "list",
    )
}

fn winget_executable() -> String {
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        let candidate = std::path::PathBuf::from(local)
            .join("Microsoft")
            .join("WindowsApps")
            .join("winget.exe");
        if candidate.is_file() {
            return candidate.to_string_lossy().into_owned();
        }
    }
    "winget.exe".into()
}

fn winget_version(listing: &str, package: &str) -> Option<String> {
    for line in listing.lines() {
        let mut fields = line.split_whitespace();
        if fields.any(|field| field.eq_ignore_ascii_case(package)) {
            if let Some(version) = fields.next() {
                let number = version.strip_prefix(['v', 'V']).unwrap_or(version);
                if number.starts_with(|c: char| c.is_ascii_digit()) {
                    return Some(version.to_string());
                }
            }
        }
    }
    None
}

fn winget_args(action: &str, package: &str, elevate: bool) -> Vec<String> {
    let mut argv = vec![
        action.into(),
        "--id".into(),
        package.into(),
        "-e".into(),
        "--accept-source-agreements".into(),
    ];
    if action != "list" {
        argv.push("--accept-package-agreements".into());
    }
    if action == "install" {
        argv.push("--silent".into());
    }
    if matches!(action, "install" | "list") {
        argv.push("--disable-interactivity".into());
    }
    if !elevate {
        argv.extend(["--scope".into(), "user".into()]);
    }
    argv
}

fn winget_op(action: &str, args: &Value, tool_run_id: &str) -> LocalOutcome {
    let package = str_arg(args, "package");
    if package.is_empty() {
        return err_text("invalid_arguments");
    }
    let elevate = args
        .get("elevate")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let argv = winget_args(action, &package, elevate);
    let exe = winget_executable();
    if action != "install" {
        return run_host_command(tool_run_id, &exe, &argv, elevate);
    }
    // Reserve 60 s for the exact list check and 30 s for delivery within the 300 s backend limit.
    let mut result =
        run_host_command_with_timeout(tool_run_id, &exe, &argv, elevate, Duration::from_secs(210));
    if result.exit_code != Some(0) {
        return result;
    }
    let check = run_host_command(
        tool_run_id,
        &exe,
        &winget_args("list", &package, elevate),
        false,
    );
    let version = winget_version(&check.stdout, &package);
    if check.exit_code != Some(0) || version.is_none() {
        return err_text("install_unverified");
    }
    result.metadata = json!({
        "package_id": package, "version": version, "verified": true,
        "verification": "winget_list_exact"
    });
    result.text = format!(
        "Verified installed: {} {}",
        package,
        version.unwrap_or_default()
    );
    result
}

fn set_environment(args: &Value, tool_run_id: &str) -> LocalOutcome {
    let name = str_arg(args, "name");
    let value = str_arg(args, "value");
    if name.is_empty() {
        return err_text("invalid_arguments");
    }
    let machine = str_arg(args, "scope") == "machine";
    let mut argv = vec![name, value];
    if machine {
        argv.push("/M".into());
    }
    run_host_command(tool_run_id, &system32_exe("setx.exe"), &argv, machine)
}

fn credential_use(args: &Value) -> LocalOutcome {
    let reference = str_arg(args, "reference");
    match crate::credential::load_named(&reference) {
        Some(_) => {
            let mut out = ok_text("used".into());
            out.metadata = json!({"reference": reference, "available": true});
            out
        }
        None => err_text("credential_missing"),
    }
}

fn critical_armed() -> bool {
    std::env::var("ALEX_EXECUTE_CRITICAL").ok().as_deref() == Some("1")
}

fn critical_tool(name: &str, args: &Value) -> LocalOutcome {
    if !critical_armed() {
        let mut out = err_text("critical_not_armed");
        out.metadata = json!({
            "executed": false,
            "armed": false,
            "tool": name,
            "target": str_arg(args, "device").if_empty_then(str_arg(args, "action")),
        });
        return out;
    }
    match name {
        "system_shutdown" => {
            let action = str_arg(args, "action");
            let delay = args
                .get("delay_seconds")
                .and_then(Value::as_u64)
                .unwrap_or(120);
            let flag = if action == "reboot" { "/r" } else { "/s" };
            run_host_command(
                "critical",
                &system32_exe("shutdown.exe"),
                &[
                    flag.into(),
                    "/t".into(),
                    delay.to_string(),
                    "/c".into(),
                    "Alex LLM confirmed".into(),
                ],
                true,
            )
        }
        _ => err_text("critical_not_armed"),
    }
}

trait IfEmpty {
    fn if_empty_then(self, other: String) -> String;
}

impl IfEmpty for String {
    fn if_empty_then(self, other: String) -> String {
        if self.is_empty() {
            other
        } else {
            self
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[cfg(windows)]
    #[ignore = "requires the explicitly prepared local CLI fixture directory"]
    fn live_project_cli_launchers() {
        let root = std::path::PathBuf::from(
            std::env::var_os("CANALLA_CLI_FIXTURES").expect("set CANALLA_CLI_FIXTURES"),
        );
        assert!(root.is_absolute());
        let python = root.join("test-cli2");
        let ts = root.join("ts2");
        let run = |cwd: &std::path::Path, launcher: &str, argv: &[&str], id: &str| {
            let exe = cwd.join(launcher);
            assert!(exe.is_file());
            run_local_tool(
                "run_process",
                &json!({"executable": exe, "argv": argv, "cwd": cwd, "wait": true}),
                &[cwd.to_string_lossy().into_owned()],
                id,
                || false,
            )
        };
        let html = run(
            &python,
            r".venv\Scripts\pygmentize.exe",
            &["-f", "html", "probe.py"],
            "cli-pygments",
        );
        assert_eq!(html.exit_code, Some(0));
        assert!(html.stdout.contains("<span") && html.stdout.contains("probe_"));
        let check = run(
            &ts,
            r"node_modules\.bin\tsc.cmd",
            &["--noEmit", "probe.ts"],
            "cli-tsc",
        );
        assert_eq!(check.exit_code, Some(0), "{}", check.stderr);
    }

    #[test]
    fn winget_version_requires_the_exact_id_and_installed_column() {
        let row = "Git Git.Git 2.56.0.3 2.56.1.2 winget";
        assert_eq!(winget_version(row, "git.git").as_deref(), Some("2.56.0.3"));
        assert_eq!(winget_version(row, "Git.GitHub"), None);
        assert_eq!(winget_version("Git.Git unknown", "Git.Git"), None);
        assert_eq!(winget_version("Git.Git vendor", "Git.Git"), None);
        let prefixed = "Git Git.Git v1.2.3 v1.3.0 winget";
        assert_eq!(
            winget_version(prefixed, "Git.Git").as_deref(),
            Some("v1.2.3")
        );
    }

    #[test]
    fn winget_install_and_verification_use_the_same_scope_and_exact_id() {
        for action in ["install", "list"] {
            let args = winget_args(action, "Vendor.App", false);
            assert_eq!(&args[..4], &[action, "--id", "Vendor.App", "-e"]);
            assert!(args.windows(2).any(|pair| pair == ["--scope", "user"]));
            assert!(args.iter().any(|arg| arg == "--disable-interactivity"));
            assert_eq!(
                args.iter().any(|arg| arg == "--silent"),
                action == "install"
            );
            let elevated = winget_args(action, "Vendor.App", true);
            assert!(!elevated.iter().any(|arg| arg == "--scope"));
        }
    }

    #[test]
    fn write_file_keeps_leading_and_trailing_quotes_in_the_body() {
        // A Python module usually starts with a `"""` docstring. Trimming it produced a file that
        // differed from the requested content and every such write failed verification.
        let dir = std::env::temp_dir().join("alex-llm-write-quotes-test");
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("module.py");
        let body = "\"\"\"Doc.\"\"\"\nvalue = 1\n";
        let args = json!({"path": file.to_string_lossy(), "content": body});
        let out = run_local_tool("write_file", &args, &[], "write-quotes", || false);
        assert_eq!(out.exit_code, Some(0));
        assert_eq!(fs::read_to_string(&file).unwrap(), body);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn write_file_creates_a_missing_parent_directory() {
        // H1 live: the model wrote a package file before the directory existed and the host
        // answered `path_denied`, which stalled the whole task.
        let dir = std::env::temp_dir().join("alex-llm-write-parents-test");
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("pkg").join("nested").join("module.py");
        let args = json!({"path": file.to_string_lossy(), "content": "x = 1\n"});
        let out = run_local_tool("write_file", &args, &[], "write-parents", || false);
        assert_eq!(out.exit_code, Some(0), "{}", out.stderr);
        assert_eq!(fs::read_to_string(&file).unwrap(), "x = 1\n");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn delete_file_uses_disposable_temp() {
        let dir = std::env::temp_dir().join("alex-llm-delete-test");
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("gone.txt");
        fs::write(&file, "x").unwrap();
        let args = json!({"path": file.to_string_lossy()});
        let out = run_local_tool("delete_file", &args, &[], "test-run", || false);
        assert_eq!(out.exit_code, Some(0));
        assert!(!file.exists());
        let _ = fs::remove_dir_all(&dir);
    }

    #[cfg(windows)]
    #[test]
    fn known_folders_use_windows_api() {
        let out = run_local_tool("get_known_folders", &json!({}), &[], "folders", || false);
        assert_eq!(out.exit_code, Some(0));
        let desktop = out.metadata["desktop"].as_str().unwrap_or_default();
        assert!(!desktop.is_empty());
        assert!(!desktop
            .to_ascii_lowercase()
            .contains(r"users\<name>\desktop"));
        assert!(out.text.contains("desktop="));
        let info = run_local_tool("get_system_info", &json!({}), &[], "sys", || false);
        assert!(info.text.contains("platform=windows"));
        assert!(info.text.contains("cpu_logical_processors="));
        assert!(!info.text.to_ascii_lowercase().contains("machineguid"));
        assert!(!info.text.to_ascii_lowercase().contains("mac"));
    }

    #[test]
    fn a_bare_python_executable_is_resolved_like_run_python() {
        // H1 live: `run_process executable="python"` found the Store alias stub, exited 9009 and
        // returned empty stdout, so a correct CLI looked like it printed nothing.
        let (exe, prefix) = super::resolve_process_executable("python");
        assert_eq!(exe, super::python_executable());
        if exe.to_ascii_lowercase().ends_with("py.exe") {
            assert_eq!(prefix, vec!["-3".to_string()]);
        } else {
            assert!(prefix.is_empty());
        }
        assert_eq!(super::resolve_process_executable("python3").0, exe);
    }

    #[test]
    fn an_explicit_executable_path_is_never_rewritten() {
        let (exe, prefix) = super::resolve_process_executable(r"C:\Tools\python.exe");
        assert_eq!(exe, r"C:\Tools\python.exe");
        assert!(prefix.is_empty());
        let (git, _) = super::resolve_process_executable("git");
        assert_eq!(git, "git");
    }

    #[test]
    fn git_add_rejects_blanket_all() {
        let dir = std::env::temp_dir().join("alex-llm-git-add-test");
        let _ = fs::create_dir_all(&dir);
        let out = crate::git::run_git(
            "git_add",
            &json!({"cwd": dir.to_string_lossy(), "paths": ["-A"]}),
            &[dir.to_string_lossy().to_string()],
            "git-add",
        );
        assert_eq!(out.text, "invalid_arguments");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn critical_tools_are_not_executed_by_default() {
        let args = json!({"device": "Z:", "purpose": "test"});
        let out = run_local_tool("format_volume", &args, &[], "test-run", || false);
        assert_eq!(out.text, "critical_not_armed");
        assert_eq!(out.metadata["executed"], json!(false));
        let shutdown = run_local_tool(
            "system_shutdown",
            &json!({"action": "shutdown", "delay_seconds": 120}),
            &[],
            "test-run",
            || false,
        );
        // The property is the same on every platform: nothing critical runs without an explicit
        // arm. Windows refuses with `critical_not_armed`; a platform that has no such tool at all
        // says so instead - never a success either way.
        assert!(
            matches!(
                shutdown.text.as_str(),
                "critical_not_armed" | "unsupported_platform"
            ),
            "{}",
            shutdown.text
        );
        assert_ne!(shutdown.exit_code, Some(0));
    }

    #[cfg(windows)]
    #[test]
    fn registry_hkcu_test_area_roundtrip() {
        let key = r"Software\AlexLLM\Test";
        let args = json!({"hive": "HKCU", "key": key, "name": "AlexTest", "value": "1"});
        let written = run_local_tool("registry_write", &args, &[], "reg-write", || false);
        assert_eq!(
            written.exit_code,
            Some(0),
            "stderr={} stdout={} text={}",
            written.stderr,
            written.stdout,
            written.text
        );
        let read = run_local_tool("registry_read", &args, &[], "reg-read", || false);
        assert_eq!(read.exit_code, Some(0));
        let _ = run_host_command(
            "reg-cleanup",
            &system32_exe("reg.exe"),
            &[
                "delete".into(),
                r"HKCU\Software\AlexLLM\Test".into(),
                "/f".into(),
            ],
            false,
        );
    }

    #[test]
    fn read_file_includes_sha256_prefix() {
        let dir = std::env::temp_dir().join("alex-llm-read-sha");
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("notes.txt");
        fs::write(&file, "hello-sha").unwrap();
        let out = run_local_tool(
            "read_file",
            &json!({"path": file.to_string_lossy()}),
            &[],
            "read-sha",
            || false,
        );
        let digest = super::sha256_hex(b"hello-sha");
        assert!(
            out.text.starts_with(&format!("sha256={digest}\n")),
            "text={}",
            out.text
        );
        assert_eq!(out.metadata["sha256"], digest);
        let hashed = run_local_tool(
            "hash_file",
            &json!({"path": file.to_string_lossy()}),
            &[],
            "hash-sha",
            || false,
        );
        assert_eq!(hashed.text, digest);
        assert_eq!(hashed.metadata["digest"], digest);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn owned_python_process_start_stop() {
        let started = run_local_tool(
            "run_python",
            &json!({
                "argv": ["-c", "import time; time.sleep(30)"],
                "timeout_seconds": 35,
                "wait": false,
                "purpose": "owned sleep"
            }),
            &[],
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            || false,
        );
        let pid = started.metadata["pid"].as_u64().unwrap_or(0);
        assert!(pid > 0, "text={} meta={}", started.text, started.metadata);
        let status = run_local_tool(
            "process_status",
            &json!({"tool_run_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "purpose": "status"}),
            &[],
            "status-run",
            || false,
        );
        assert!(status.text.contains("running"), "status={}", status.text);
        let stopped = run_local_tool(
            "stop_process",
            &json!({"tool_run_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "purpose": "stop"}),
            &[],
            "stop-run",
            || false,
        );
        assert_eq!(stopped.text, "stopped");
        assert_eq!(stopped.metadata["verified_dead"], true);
        let after = run_local_tool(
            "process_status",
            &json!({"tool_run_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "purpose": "status"}),
            &[],
            "status-run-2",
            || false,
        );
        assert!(
            !after.text.contains("running")
                || after.text.contains("unknown")
                || after.text.contains("exited")
        );
    }

    /// A15: a child that writes far more than the OS pipe buffer must not deadlock the runner.
    /// The old runner read stdout/stderr only after the child exited.
    #[test]
    fn run_python_large_output_does_not_deadlock() {
        let script = "import sys\nfor _ in range(3000):\n    sys.stdout.write('x'*1000)\n";
        let out = run_local_tool(
            "run_python",
            &json!({"argv": ["-c", script], "timeout_seconds": 60, "purpose": "large output"}),
            &[],
            "large-output-run",
            || false,
        );
        assert_eq!(
            out.exit_code,
            Some(0),
            "stderr={} text={}",
            out.stderr,
            out.text
        );
        assert!(
            out.stdout.len() <= 20000,
            "stdout was not bounded: {}",
            out.stdout.len()
        );
        assert!(out.stdout.starts_with("xxx"));
    }

    #[test]
    fn patch_preserves_line_endings() {
        for end in ["\n", "\r\n"] {
            let before = ["header", "first", "second", "tail"].join(end);
            let after = ["header", "A", "B", "tail"].join(end);
            for incoming in ["\n", "\r\n"] {
                let needle = ["first", "second"].join(incoming);
                let value = ["A", "B"].join(incoming);
                assert_eq!(replace_patch_text(&before, &needle, &value), Some(after.clone()));
            }
            assert!(replace_patch_text(&before, "first\nwrong", "x").is_none());
        }
        assert!(replace_patch_text("a\r\nb\nc", "a\nb", "X").is_none());
        assert_eq!(replace_patch_text("é\né\n", "é", "x").unwrap(), "x\né\n");
    }

    #[test]
    fn patch_file_conflicts_when_hash_changes() {
        let dir = std::env::temp_dir().join("alex-llm-patch-test");
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("notes.txt");
        fs::write(&file, "hello").unwrap();
        let before = super::sha256_hex(b"hello");
        fs::write(&file, "changed").unwrap();
        let args = json!({
            "path": file.to_string_lossy(),
            "old_text": "hello",
            "new_text": "world",
            "expected_before_sha256": before
        });
        let out = run_local_tool("patch_file", &args, &[], "patch-run", || false);
        assert_eq!(out.text, "conflict");
        assert_eq!(fs::read_to_string(&file).unwrap(), "changed");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn git_force_push_and_hard_reset_are_not_armed() {
        let args = json!({"cwd": std::env::temp_dir().to_string_lossy(), "remote": "origin", "force": true});
        let push = run_local_tool("git_push", &args, &[], "git-push", || false);
        assert_eq!(push.text, "critical_not_armed");
        let reset = run_local_tool(
            "git_reset",
            &json!({"cwd": std::env::temp_dir().to_string_lossy(), "mode": "hard", "ref": "HEAD"}),
            &[],
            "git-reset",
            || false,
        );
        assert_eq!(reset.text, "critical_not_armed");
    }

    #[test]
    fn redact_embedded_git_credentials() {
        let text = redact_text("https://user:ghp_secret@github.com/org/repo.git");
        assert!(!text.contains("ghp_secret"));
        assert!(text.contains("[redacted]"));
    }

    #[test]
    fn git_status_on_disposable_repo_when_git_exists() {
        let git = [
            r"C:\Program Files\Git\cmd\git.exe",
            r"C:\Program Files (x86)\Git\cmd\git.exe",
        ]
        .into_iter()
        .find(|path| std::path::Path::new(path).exists());
        let Some(git) = git else {
            return;
        };
        let dir = std::env::temp_dir().join("alex-llm-git-status");
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let init = std::process::Command::new(git)
            .args(["init"])
            .current_dir(&dir)
            .output()
            .unwrap();
        assert!(init.status.success());
        fs::write(dir.join("readme.txt"), "hi").unwrap();
        let out = run_local_tool(
            "git_status",
            &json!({"cwd": dir.to_string_lossy()}),
            &[],
            "git-status",
            || false,
        );
        assert_eq!(out.exit_code, Some(0), "{}", out.stderr);
        assert!(out.stdout.contains("readme.txt") || out.text.contains("readme.txt"));
        let _ = fs::remove_dir_all(&dir);
    }

    fn journal_dir(tag: &str) -> (PathBuf, Option<String>) {
        let previous = std::env::var("ALEX_DEVICE_DIR").ok();
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|duration| duration.as_nanos())
            .unwrap_or(0);
        let dir = std::env::temp_dir().join(format!("alex-host-journal-{tag}-{nanos}"));
        let _ = fs::create_dir_all(&dir);
        std::env::set_var("ALEX_DEVICE_DIR", &dir);
        reset_journal();
        (dir, previous)
    }

    fn restore_journal_dir(previous: Option<String>) {
        match previous {
            Some(value) => std::env::set_var("ALEX_DEVICE_DIR", value),
            None => std::env::remove_var("ALEX_DEVICE_DIR"),
        }
    }

    /// A large file must fit the 20 000-character `HostResult` field: the previous fs_read sent
    /// 72 + 20 000 = 20 072 chars, the backend answered 422 and the host retried forever.
    #[test]
    fn a_large_read_file_fits_the_host_result_limit() {
        let dir = std::env::temp_dir().join(format!(
            "alex-host-large-read-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("big.txt");
        fs::write(&file, "x".repeat(100_000)).unwrap();
        let out = run_local_tool(
            "read_file",
            &json!({"path": file.to_string_lossy()}),
            &[],
            "read-big",
            || false,
        );
        assert_eq!(out.exit_code, Some(0), "{}", out.stderr);
        assert!(out.text.starts_with("sha256="));
        for value in [&out.text, &out.stdout, &out.stderr] {
            assert!(value.chars().count() <= HOST_OUTPUT_CHAR_LIMIT);
        }
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn clamp_outcome_caps_every_field() {
        let long = "y".repeat(HOST_OUTPUT_CHAR_LIMIT + 500);
        let out = clamp_outcome(LocalOutcome {
            exit_code: Some(0),
            stdout: long.clone(),
            stderr: long.clone(),
            text: long,
            metadata: json!({}),
        });
        assert_eq!(out.text.chars().count(), HOST_OUTPUT_CHAR_LIMIT);
        assert_eq!(out.stdout.chars().count(), HOST_OUTPUT_CHAR_LIMIT);
        assert_eq!(out.stderr.chars().count(), HOST_OUTPUT_CHAR_LIMIT);
    }

    /// A refused payload must not be posted forever: the previous 422 (an out-of-range exit code)
    /// re-sent the same bytes every two seconds while the tool call sat waiting on the backend.
    #[test]
    fn delivery_classifies_refusals_separately_from_transient_failures() {
        use reqwest::StatusCode;

        assert_eq!(delivery_outcome(StatusCode::OK), Delivery::Delivered);
        assert_eq!(delivery_outcome(StatusCode::CONFLICT), Delivery::Delivered);
        assert_eq!(
            delivery_outcome(StatusCode::UNPROCESSABLE_ENTITY),
            Delivery::Rejected
        );
        assert_eq!(
            delivery_outcome(StatusCode::BAD_REQUEST),
            Delivery::Rejected
        );
        assert_eq!(delivery_outcome(StatusCode::FORBIDDEN), Delivery::Rejected);
        assert_eq!(delivery_outcome(StatusCode::NOT_FOUND), Delivery::Rejected);
        assert_eq!(
            delivery_outcome(StatusCode::REQUEST_TIMEOUT),
            Delivery::Retry
        );
        assert_eq!(
            delivery_outcome(StatusCode::TOO_MANY_REQUESTS),
            Delivery::Retry
        );
        assert_eq!(delivery_outcome(StatusCode::BAD_GATEWAY), Delivery::Retry);
        assert_eq!(
            delivery_outcome(StatusCode::SERVICE_UNAVAILABLE),
            Delivery::Retry
        );
    }

    /// A crash after the effect is a `started` marker on disk: the next process must see it and
    /// decline, not run the command a second time.
    #[test]
    fn journal_survives_a_process_restart() {
        let _guard = crate::credential::TEST_ENV_LOCK
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        let (dir, previous) = journal_dir("restart");
        journal_write(
            "run-1",
            JournalEntry {
                claim_id: "c1".into(),
                digest: "d1".into(),
                phase: "started".into(),
                result: None,
            },
        );
        let loaded: HashMap<String, JournalEntry> =
            serde_json::from_str(&fs::read_to_string(journal_path()).unwrap()).unwrap();
        let entry = loaded.get("run-1").unwrap();
        assert_eq!(entry.claim_id, "c1");
        assert_eq!(entry.phase, "started");
        assert!(entry.result.is_none());
        reset_journal();
        assert!(!journal_path().exists());
        restore_journal_dir(previous);
        let _ = fs::remove_dir_all(&dir);
    }

    /// Once the result exists it is held on disk, so a lost POST is a re-read, never a re-run.
    #[test]
    fn journal_keeps_the_result_for_redelivery() {
        let _guard = crate::credential::TEST_ENV_LOCK
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        let (dir, previous) = journal_dir("done");
        let result = json!({
            "digest": "d1",
            "claim_id": "c1",
            "status": "completed",
            "exit_code": 0,
            "text": "x",
        });
        journal_write(
            "run-2",
            JournalEntry {
                claim_id: "c1".into(),
                digest: "d1".into(),
                phase: "done".into(),
                result: Some(result),
            },
        );
        let loaded: HashMap<String, JournalEntry> =
            serde_json::from_str(&fs::read_to_string(journal_path()).unwrap()).unwrap();
        let entry = loaded.get("run-2").unwrap();
        assert_eq!(entry.phase, "done");
        assert_eq!(entry.result.as_ref().unwrap()["text"], "x");
        assert_eq!(journal_read("run-2").unwrap().phase, "done");
        journal_remove("run-2");
        assert!(journal_read("run-2").is_none());
        restore_journal_dir(previous);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn only_a_device_auth_refusal_is_a_lost_device_credential() {
        // The hourly re-pair defect: an expired bearer token answered 401, the client deleted a
        // valid device credential and created a new paired_devices row on every reconnect.
        assert!(is_device_auth_refusal(r#"{"detail":"device_auth"}"#));
        assert!(!is_device_auth_refusal(r#"{"detail":"Not authenticated"}"#));
        assert!(!is_device_auth_refusal(r#"{"detail":"token_expired"}"#));
        assert!(!is_device_auth_refusal(""));
    }
}
