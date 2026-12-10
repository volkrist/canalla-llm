"""Duplicate action suppression and no-progress detection."""

import hashlib
import json
import re

from .facts import bump_metric, store


def signature(name: str, arguments) -> str:
    if isinstance(arguments, str):
        payload = arguments
    else:
        payload = json.dumps(arguments or {}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(f"{name}:{payload}".encode("utf-8")).hexdigest()


def remember(facts: dict, name: str, arguments, novelty: bool) -> dict:
    payload = dict(facts or {})
    recent = list(payload.get("action_signatures") or [])
    digest = signature(name, arguments)
    recent.append({"tool": name, "digest": digest, "novelty": bool(novelty)})
    payload["action_signatures"] = recent[-24:]
    return payload


def similar_count(facts: dict, name: str, arguments) -> int:
    digest = signature(name, arguments)
    return sum(
        1
        for item in (facts or {}).get("action_signatures") or []
        if item.get("tool") == name and item.get("digest") == digest and not item.get("novelty")
    )


# Tools that can change a file on the user's machine without the product seeing a write. A read
# cache is only valid while none of them ran after it: a Python script, a GUI save or an external
# editor can rewrite a file with the same size and leave no FILE_WRITTEN fact behind.
MUTATING_TOOLS = frozenset(
    {
        "write_file",
        "patch_file",
        "copy_file",
        "move_file",
        "delete_file",
        "delete_directory",
        "mass_delete",
        "run_process",
        "run_python",
        "run_powershell",
        "install_dependency",
        "window_act",
        "git_commit",
        "git_checkout",
    }
)


def _mutated_after_last_read(facts: dict) -> bool:
    """Could any file have changed after the task last read one?

    True means "do not reuse the recorded content". The comparison is against the *last read
    action*, not this call's digest: a re-read may legitimately carry a different purpose string,
    and the question is whether something that can write ran in between. When the history no longer
    holds a read, freshness cannot be proven and the read is allowed again.
    """
    history = list((facts or {}).get("action_signatures") or [])
    index = next(
        (position for position in range(len(history) - 1, -1, -1) if history[position].get("tool") == "read_file"),
        None,
    )
    if index is None:
        return True
    return any(item.get("tool") in MUTATING_TOOLS for item in history[index + 1 :])


def should_block(facts: dict, name: str, arguments, prompt: str = "") -> str | None:
    asked = prompt or ""
    args = arguments if isinstance(arguments, dict) else {}
    purpose = str(args.get("purpose") or "")
    if name == "read_file" and re.search(
        r"(?i)перечитай|re-?read|recheck|заново прочит", asked + " " + purpose
    ):
        return None
    if name == "write_file":
        # A resumed task must not write the same bytes again just because the model lost the
        # earlier tool result. A *different* content (the corrective edit) still executes.
        content = args.get("content")
        path = str(args.get("path") or "")
        if isinstance(content, str) and path:
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            from .facts import latest

            written = latest(facts, "FILE_WRITTEN", path) or latest(facts, "FILE_CREATED", path)
            if written and digest in {
                str(written.get("after_sha") or ""),
                str(written.get("expected_sha256") or ""),
            }:
                return "already_applied"
    if re.search(r"(?i)заново посчитай|пересчитай|recompute", asked) and name == "hash_file":
        return None
    if name in {"hash_file", "read_file"}:
        from .facts import latest
        from .targets import coerce_file_argument, is_directory_path

        offered = str(args.get("path") or "")
        try:
            resolved = coerce_file_argument(name, offered, asked)
        except Exception:
            resolved = offered
        if name == "hash_file":
            hashed = latest(facts, "HASH_RESULT", resolved or None) or latest(facts, "HASH_RESULT")
            if hashed and hashed.get("digest"):
                if offered and is_directory_path(offered):
                    return "duplicate_readonly"
                if resolved and _same_tool_path(hashed.get("path"), resolved):
                    return "duplicate_readonly"
        if name == "read_file":
            read = latest(facts, "FILE_READ", resolved or None)
            if read and not re.search(r"(?i)перечитай|re-?read|заново прочит", asked):
                # The same file was read and has not been written since: the recorded content is
                # still the answer. This used to apply only to a *directory*, so a loop of 113
                # read_file calls over 26 files re-read identical bytes and never reached the
                # write. A write after the read makes the read stale and is allowed again.
                wrote = latest(facts, "FILE_WRITTEN", resolved or None) or latest(
                    facts, "FILE_CREATED", resolved or None
                )
                if wrote is None or str(wrote.get("timestamp") or "") <= str(
                    read.get("timestamp") or ""
                ):
                    # A process or a GUI action after the read can change the file without a
                    # FILE_WRITTEN fact; such a read is not proven fresh and is allowed again.
                    if not _mutated_after_last_read(facts):
                        return "duplicate_readonly"
    digest = signature(name, arguments)
    history = list((facts or {}).get("action_signatures") or [])
    same = [item for item in history if item.get("digest") == digest]
    if name == "verify_result":
        # Re-running the *same* failed verification with the same expected values cannot tell the
        # model anything new. A live run repeated one stale sha256 check 20 times and never
        # corrected the expected digest; blocking the repeat forces a replan instead of a loop.
        failed_same = [
            item
            for item in history
            if item.get("tool") == name and item.get("digest") == digest and not item.get("novelty")
        ]
        if failed_same:
            return "no_progress"
    if len(same) >= 1 and name in {
        "read_file",
        "hash_file",
        "get_system_info",
        "get_known_folders",
        "list_directory",
        "search_code",
        "search_files",
    }:
        return "duplicate_readonly"
    stale = [item for item in history if item.get("tool") == name and not item.get("novelty")]
    if len(stale) >= 2 and name in {
        "list_directory",
        "search_files",
        "search_code",
        "run_powershell",
        "run_python",
    }:
        return "no_progress"
    return None


def _same_tool_path(stored, needle) -> bool:
    left = str(stored or "").replace("/", "\\").casefold().rstrip("\\")
    right = str(needle or "").replace("/", "\\").casefold().rstrip("\\")
    return bool(left and right and left == right)


def apply_block(facts: dict, code: str) -> dict:
    payload = bump_metric(
        facts,
        "no_progress_events" if code == "no_progress" else "duplicate_actions_blocked",
    )
    payload["last_progress_error"] = code
    return payload


def recommended(code: str) -> str:
    if code in {"duplicate_readonly", "already_applied"}:
        return "reuse_verified_fact"
    if code == "no_progress":
        return "use_typed_search_or_replan"
    return "stop"


def applied_result(facts: dict, name: str, arguments) -> dict | None:
    """The verified result of an identical write that already happened in this task."""
    from .facts import latest

    args = arguments if isinstance(arguments, dict) else {}
    path = str(args.get("path") or "")
    if name != "write_file" or not path:
        return None
    written = latest(facts, "FILE_WRITTEN", path) or latest(facts, "FILE_CREATED", path)
    if not written:
        return None
    digest = str(written.get("after_sha") or written.get("expected_sha256") or "")
    return {
        "text": f"path={path}\nsha256={digest}\nalready_applied=true",
        "metadata": {
            "path": path,
            "sha256": digest,
            "expected_sha256": digest,
            "verified": True,
            "already_applied": True,
            "reused": True,
        },
        "origin": "server_policy",
        "tool": name,
    }


def reused_result(facts: dict, name: str, arguments) -> dict | None:
    from .facts import latest
    from .targets import coerce_file_argument

    args = arguments if isinstance(arguments, dict) else {}
    path = str(args.get("path") or args.get("root") or "")
    prompt = str(args.get("purpose") or "")
    if name in {"read_file", "hash_file"} and path:
        try:
            path = coerce_file_argument(name, path, prompt)
        except Exception:
            pass
    if name == "read_file":
        item = latest(facts, "FILE_READ", path or None)
        if item:
            return {
                "text": f"sha256={item.get('sha256') or ''}\n{item.get('content_excerpt') or ''}",
                "metadata": {"sha256": item.get("sha256"), "path": item.get("path"), "reused": True},
                "origin": "server_policy",
                "tool": name,
            }
    if name == "hash_file":
        item = latest(facts, "HASH_RESULT", path or None)
        if item and item.get("digest"):
            return {
                "text": str(item["digest"]),
                "metadata": {
                    "digest": item["digest"],
                    "sha256": item["digest"],
                    "path": item.get("path"),
                    "reused": True,
                },
                "origin": "server_policy",
                "tool": name,
            }
    if name == "get_system_info":
        item = latest(facts, "SYSTEM_INFO")
        if item:
            text = (
                f"os_version={item.get('windows_version')}\ncpu_logical_processors={item.get('cpu')}\n"
                f"ram_total_mb={item.get('ram')}\nsystem_disk_free_gb={item.get('disk')}"
            )
            return {
                "text": text,
                "metadata": {**item, "reused": True},
                "origin": "server_policy",
                "tool": name,
            }
    if name in {"search_code", "search_files"}:
        item = latest(facts, "FILE_FOUND")
        if item and str(args.get("query") or "") == str(item.get("query") or ""):
            return {
                "text": str(item.get("path") or ""),
                "metadata": {"path": item.get("path"), "reused": True},
                "origin": "server_policy",
                "tool": name,
            }
    return None


def novelty_from_output(name: str, output: dict, facts: dict) -> bool:
    text = str((output or {}).get("text") or "")
    if not text.strip():
        return False
    if name == "verify_result":
        # A failed verification is not progress, however many times it is asked. Without this the
        # action signature was always "novel" and the repeat guard could never see the loop.
        meta = (output or {}).get("metadata") or {}
        if meta.get("ok") is False:
            return False
        if re.search(r'"ok"\s*:\s*false', text):
            return False
    if name in {"search_code", "search_files"}:
        return bool(text.strip()) and not latest_same_text(facts, text)
    if (output or {}).get("error"):
        return False
    return True


def latest_same_text(facts: dict, text: str) -> bool:
    needle = (text or "").strip()[:200]
    for item in reversed(store(facts)):
        blob = str(item.get("content_excerpt") or item.get("path") or "")
        if needle and needle in blob:
            return True
    return False
