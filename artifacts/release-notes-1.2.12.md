# Canalla LLM 1.2.12

**Release candidate — not yet published.** What changed since 1.2.11, in the order a user meets it.

## Fixed

- **Workbook attachments work.** An uploaded `.xlsx` was refused because the stored file has no
  suffix and the parser inferred the format from the name. It is read from the content now, and a
  parser failure writes its own diagnosis to the log instead of a bare message.
- **The model's own tool-call dialect is understood.** On coding tasks the served Qwen asked for
  tools as `<tool_call><function=…><parameter=…>` inside the message text. The planner counted zero
  calls and the turn ended `tests_not_verified` while the model had done exactly as asked. Both
  dialects now reach the same tool loop.
- **A request that cannot fit the window is refused locally.** The first planner call of a task was
  measured at 33 014 tokens against a 32 768 window; the estimate said it fit, llama.cpp answered
  400, and the turn was paid for nothing. An uncalibrated estimate now assumes 2 characters per
  token (it was calibrated only after the first real `prompt_tokens`), and an over-window payload
  never leaves the process.
- **A hidden task belongs to its own device.** Reviving a `WAITING_DEVICE` task checked only the
  user; any device of that user could continue it. It now requires the device the task was bound to,
  or an explicit re-pair that transfers the task.
- **Queued work follows the build it was recorded against.** The execution queue reported 1.2.9
  while 1.2.11 was installed and published, because two version strings were typed by hand. They
  are derived from the installed stamp, the release manifest and the publication record.

## Hardened

- **A paid Pod stops when the client is gone, from outside the desktop.** The in-Pod lease parks the
  runtime but keeps billing, and RunPod has no terminate-after field. A direct-mode session now
  announces its one Pod to a lease controller on the gateway host; if the announcements stop it
  terminates exactly that id through the provider API and verifies the result. The TTL is bounded
  server-side, only explicitly registered Pod ids are ever touched, and a Pod priced above the
  announced ceiling is stopped immediately.
- **Model copies are identified by content.** Reusing a copy on the container disk requires the full
  SHA-256 of the local file to match the verified registry, and the source's size, mtime and sampled
  digests to be unchanged.
- **Backups are compared by content, not by row count.** A change in every message that kept the
  count would have passed; the preservation check now compares canonical digests of the user rows,
  plus SQLite integrity, foreign keys and the Alembic revision.
- **Evidence is bound to the request that produced it.** Acceptance evidence records the
  `generation_id` of the turn, not "the newest task in this chat".

## Notes

- Authenticode remains waived by the owner; the installer is unsigned. The updater signature
  (minisign, production key `9B328EFF111D1FB2`) is still required and still verified.
- The bundled Tor runtime, the model and the Network Volumes are unchanged.
