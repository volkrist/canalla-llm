"""Model staging: the fix for the 18-61 minute cold startup.

llama.cpp's mmap over a Network Volume performs random 4K reads. For this 20 GB GGUF that was
measured at 18, 32 and 61 minutes inside real paid Pods, so a healthy, progressing load was being
killed by the startup deadline. A sequential copy to container disk takes ~91 s cold and the local
load then takes ~68 s, which is what these functions implement. Everything here is offline: no
GPU, no provider call, no network.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.compute import remote_runtime as runtime


def _script(tmp_path: Path, text: str) -> Path:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "start-llm.sh").write_text(text, encoding="utf-8")
    return root


def test_patch_replaces_only_the_model_assignment():
    original = (
        "#!/bin/bash\n"
        "ROOT=/workspace\n"
        "MODEL=\"$ROOT/models/orcarouter-qwen38/x.gguf\"\n"
        "MODEL_PATH=$MODEL\n"
        "exec llama-server --model \"$MODEL\"\n"
    )
    patched = runtime.patch_model_script(original, "/tmp/canalla-model.gguf")
    assert 'MODEL="/tmp/canalla-model.gguf"' in patched
    # Only the bare MODEL= line changes; MODEL_PATH= is a different variable and must survive.
    assert "MODEL_PATH=$MODEL" in patched
    assert "--model \"$MODEL\"" in patched
    assert "ROOT=/workspace" in patched


def test_patch_refuses_to_guess_when_the_pattern_is_absent():
    assert runtime.patch_model_script("#!/bin/bash\nllama-server\n", "/tmp/x") == ""


def test_copy_is_reused_only_after_a_real_copy_proved_the_file(tmp_path: Path):
    source = tmp_path / "source.gguf"
    source.write_bytes(b"x" * 1024)
    destination = tmp_path / "copy.gguf"
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"
    assert Path(str(destination) + ".json").is_file()
    assert runtime.copy_model(str(source), str(destination)) == ("reuse", 0.0)


def test_a_same_size_file_without_a_manifest_is_not_reused(tmp_path: Path):
    """Size equality is not identity: an unrelated or half-written file must be replaced."""
    source = tmp_path / "source.gguf"
    source.write_bytes(b"x" * 1024)
    destination = tmp_path / "copy.gguf"
    destination.write_bytes(b"y" * 1024)
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"
    assert destination.read_bytes() == b"x" * 1024


def test_a_truncated_copy_is_not_reused(tmp_path: Path):
    source = tmp_path / "source.gguf"
    source.write_bytes(b"x" * 4096)
    destination = tmp_path / "copy.gguf"
    runtime.copy_model(str(source), str(destination))
    # Same manifest, but the bytes were truncated after the copy.
    destination.write_bytes(b"x" * 2048)
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"
    assert destination.read_bytes() == source.read_bytes()


def test_a_corrupt_manifest_is_not_reused(tmp_path: Path):
    source = tmp_path / "source.gguf"
    source.write_bytes(b"x" * 1024)
    destination = tmp_path / "copy.gguf"
    runtime.copy_model(str(source), str(destination))
    Path(str(destination) + ".json").write_text("{not json", encoding="utf-8")
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"


def test_a_copy_records_full_and_sampled_digests(tmp_path: Path):
    payload = bytes(range(256)) * 64
    source = tmp_path / "source.gguf"
    source.write_bytes(payload)
    destination = tmp_path / "copy.gguf"
    runtime.copy_model(str(source), str(destination))
    manifest = __import__("json").loads(Path(str(destination) + ".json").read_text(encoding="utf-8"))
    assert manifest["bytes"] == len(payload)
    assert manifest["sha256"] == __import__("hashlib").sha256(payload).hexdigest()
    assert manifest["samples"] == runtime.sample_digest(str(destination), len(payload))["samples"]
    assert manifest["source_samples"] == runtime.sample_digest(str(source), len(payload))["samples"]
    assert manifest["source_size"] == len(payload)


def test_a_changed_source_of_the_same_size_is_not_reused(tmp_path: Path):
    payload = bytes(range(256)) * 64
    source = tmp_path / "source.gguf"
    source.write_bytes(payload)
    destination = tmp_path / "copy.gguf"
    runtime.copy_model(str(source), str(destination))
    # Same length, different content in a sampled region.
    changed = bytearray(payload)
    changed[len(changed) // 2] ^= 0xFF
    source.write_bytes(changed)
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"
    assert destination.read_bytes() == bytes(changed)


def test_a_local_copy_corrupted_outside_the_samples_is_not_reused(tmp_path: Path):
    """The full sha256 of the local copy is checked, not only head/middle/tail."""
    payload = bytes(range(256)) * 40000  # > 3 sample windows
    source = tmp_path / "source.gguf"
    source.write_bytes(payload)
    destination = tmp_path / "copy.gguf"
    runtime.copy_model(str(source), str(destination))
    data = bytearray(destination.read_bytes())
    offset = runtime.SAMPLE_CHUNK + 12345  # outside 0, middle and tail windows
    data[offset] ^= 0xFF
    destination.write_bytes(bytes(data))
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"
    assert destination.read_bytes() == payload


def test_a_source_with_a_different_mtime_is_not_reused(tmp_path: Path):
    source = tmp_path / "source.gguf"
    source.write_bytes(b"x" * 4096)
    destination = tmp_path / "copy.gguf"
    runtime.copy_model(str(source), str(destination))
    stat = source.stat()
    __import__("os").utime(source, (stat.st_atime + 60, stat.st_mtime + 60))
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"


def test_copy_reports_insufficient_space_instead_of_failing(monkeypatch, tmp_path: Path):
    source = tmp_path / "source.gguf"
    source.write_bytes(b"x" * 1024)
    monkeypatch.setattr(
        runtime.shutil,
        "disk_usage",
        lambda _path: type("U", (), {"free": 1024})(),
    )
    outcome, seconds = runtime.copy_model(str(source), str(tmp_path / "copy.gguf"))
    assert outcome == "insufficient_space"
    assert seconds == 0.0


def test_copy_stops_and_cleans_up_when_the_lease_expires(tmp_path: Path):
    source = tmp_path / "source.gguf"
    source.write_bytes(b"x" * (runtime.COPY_CHUNK * 4))
    destination = tmp_path / "copy.gguf"
    with pytest.raises(runtime.LeaseExpired):
        runtime.copy_model(str(source), str(destination), lease_check=lambda: True)
    assert not destination.exists()
    assert not Path(str(destination) + ".part").exists()


def test_copy_is_a_byte_identical_sequential_copy(tmp_path: Path):
    payload = bytes(range(256)) * 64
    source = tmp_path / "source.gguf"
    source.write_bytes(payload)
    destination = tmp_path / "copy.gguf"
    assert runtime.copy_model(str(source), str(destination))[0] == "copied"
    assert destination.read_bytes() == payload


def test_prepare_patches_a_real_script_and_writes_a_run_wrapper(tmp_path: Path):
    root = _script(tmp_path, '#!/bin/bash\nMODEL="/workspace/m.gguf"\nexec llama-server\n')
    gguf = root / "m.gguf"
    gguf.write_bytes(b"g" * 1024)
    wrapper = tmp_path / "out"
    wrapper.mkdir()
    local = tmp_path / "local-model.gguf"
    script, outcome = runtime.prepare_start_script(
        str(root), str(gguf), wrapper_dir=str(wrapper), local_path=str(local)
    )
    assert outcome == "copied"
    assert script == wrapper / "alex-start-llm-local.sh"
    assert local.read_bytes() == b"g" * 1024
    assert script.read_text(encoding="utf-8").count(f'MODEL="{local}"') == 1
    if os.name != "nt":
        assert os.access(script, os.X_OK)


def test_prepare_falls_back_to_the_original_script_on_an_unknown_format(tmp_path: Path, capsys):
    root = _script(tmp_path, "#!/bin/bash\nllama-server\n")
    gguf = root / "m.gguf"
    gguf.write_bytes(b"g" * 1024)
    script, outcome = runtime.prepare_start_script(
        str(root), str(gguf), wrapper_dir=str(tmp_path), local_path=str(tmp_path / "local.gguf")
    )
    assert outcome == "pattern_missing"
    assert script == root / "start-llm.sh"
    assert "ALEX_LLM_FALLBACK=mmap_over_volume reason=pattern_missing" in capsys.readouterr().out


def test_prepare_falls_back_to_the_original_script_when_the_gguf_is_missing(tmp_path: Path, capsys):
    root = _script(tmp_path, '#!/bin/bash\nMODEL="/workspace/m.gguf"\n')
    script, outcome = runtime.prepare_start_script(
        str(root),
        str(root / "absent.gguf"),
        wrapper_dir=str(tmp_path),
        local_path=str(tmp_path / "local.gguf"),
    )
    assert outcome == "copy_error"
    assert script == root / "start-llm.sh"
    assert "ALEX_LLM_FALLBACK=mmap_over_volume reason=copy_error" in capsys.readouterr().out


def test_a_fallback_start_is_reported_as_a_distinct_slow_phase():
    """A silent fallback to mmap is what made a 61-minute load look like a normal start."""
    import inspect

    source = inspect.getsource(runtime.main)
    assert "starting_llm_slow" in source
