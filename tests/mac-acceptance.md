# First-boot acceptance (on the target Mac)

These are checks to run on your own hardware, not claimed benchmark results.

1. On trusted home Wi-Fi, clone the repo outside an empty lab root. Run `./install.sh --all`. Do not use sudo. Verify no models are fetched by engine installers.
2. At the terminal prompt, accept or skip the archive import. If only previewing available space, skip here and run `./lab import-models --dry-run`. Enter SMB credentials in the native local prompt only. Confirm it lists the expected file count and destination. A full copy should end with SHA-256 checks; nothing is written to the remote share. If interrupted, rerun.
3. Run `./lab doctor` and `./lab start`. Open the Studio on port 8787. Select a known **text** instruct GGUF (for a split model, the first shard). Start with a conservative context; wait for Ready. Confirm the engine log mentions its Metal device. Run a second request in the same conversation, refresh and verify the conversation remains.
4. For agent tools, use a GGUF with a known tool-call chat template. Select a context appropriate to available unified memory. Open `./lab hermes-ui`; send a simple local question, then try a harmless, read-only tool in a disposable directory. A successful chat does not prove every model's tool parser works.
5. Unload the GGUF. Try another supported model in one of the other engines at a time; avoid running two large models on the same 64 GiB pool. Stop any foreground engine, stop the Hermes gateway from its scoped profile, then `./lab stop`.
6. If you plan to uninstall, verify the root path and backup models/sessions you wish to keep. The interactive retire command renames only the marked lab root, not the git checkout; nothing is irreversibly deleted by it.
