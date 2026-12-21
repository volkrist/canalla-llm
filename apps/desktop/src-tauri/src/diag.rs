//! Structured, append-only diagnostics for the backend supervisor.
//!
//! Every path that can end or replace the backend writes one JSON line here, so a restart can never
//! be anonymous again: which command entered, which child was killed, whether a spawn became ready
//! or timed out, and what the watchdog decided. It writes to `<data_root>/logs/supervisor.jsonl`,
//! never blocks a decision, and never records a secret (only ids, pids, codes and timings).

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::OnceLock;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

static SEQ: AtomicU64 = AtomicU64::new(0);
static START: OnceLock<Instant> = OnceLock::new();

fn mono_ms() -> u64 {
    START.get_or_init(Instant::now).elapsed().as_millis() as u64
}

fn utc_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

/// Append one event. Failures are ignored on purpose: diagnostics must never change a decision.
pub fn event(kind: &str, fields: serde_json::Value) {
    let path = crate::backend::data_root()
        .join("logs")
        .join("supervisor.jsonl");
    let mut map = fields.as_object().cloned().unwrap_or_default();
    let seq = SEQ.fetch_add(1, Ordering::Relaxed);
    map.insert("kind".into(), serde_json::Value::String(kind.to_string()));
    map.insert("seq".into(), serde_json::Value::from(seq));
    map.insert("pid".into(), serde_json::Value::from(std::process::id()));
    map.insert("mono_ms".into(), serde_json::Value::from(mono_ms()));
    map.insert("utc_ms".into(), serde_json::Value::from(utc_ms()));
    let line = serde_json::Value::Object(map).to_string();
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    use std::io::Write;
    if let Ok(mut handle) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
    {
        let _ = writeln!(handle, "{line}");
    }
}

/// Shorthand for a single string field.
pub fn note(kind: &str, key: &str, value: impl Into<String>) {
    event(kind, serde_json::json!({ key: value.into() }));
}
