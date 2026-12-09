Canalla LLM 1.2.10

- The Pod stages the GGUF on container disk before loading it. llama.cpp mmap over a Network
  Volume was measured at 18-61 minutes for this model; the local copy plus load now takes about
  two minutes cold, and the readiness proof is a real model answer.
- A Pod whose lease is lost parks instead of exiting: it refuses inference, releases the model
  and stays visible until the owner of the provider key terminates it. Exiting had let the
  provider restart the container and keep billing.
- Context compaction is sized before the planner request, so a long task no longer fails with a
  400 that was reported as a refused tool schema after dozens of executed calls.
- The release scripts no longer treat PyInstaller and cargo progress on stderr as a fatal
  PowerShell error, so the sidecar is really rebuilt for the version being shipped.
- Tor runtime pinned to 16.0.1 from the official Tor Project archive.
