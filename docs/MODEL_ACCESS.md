# Model setup

Staff can reproduce the reported results from the saved archive. Use the
instructions in the [main README](../README.md). The model servers below
are for collecting new data.

## Local QA and Kev setup

The tested setup runs the model servers in Python 3.13 through `uv` on
Apple Silicon. The project's Python environment only runs the client.
Both servers bind to localhost.

Clone the Kev runtime and start the pinned Kev checkpoint in one terminal.

```bash
git clone https://github.com/jaredpalmer/kev.git kev-runtime
cd kev-runtime
git checkout --detach 556167b5b151152cb4101629e25d883e9ead5094
uv sync --locked --extra serve
uv run --no-sync python -m kev.serve \
  --run jaredpalmer/kev-0.8b@bf75a6a8848ea6960ff2ed108d9ed44c2941174f \
  --host 127.0.0.1 --port 8009
```

In another terminal, start the QA checkpoint from the same runtime checkout.

```bash
QA_SNAPSHOT=$(uv run --no-sync python -c 'from huggingface_hub import snapshot_download; print(snapshot_download("mlx-community/Qwen2.5-1.5B-Instruct-4bit", revision="8b403126fc14f14cfc99bb4cfa72ecbc129ea677"))')
uv run --no-sync mlx_lm.server --model "$QA_SNAPSHOT" --host 127.0.0.1 --port 8010 --temp 0
```

Start a repo-local configuration file with `test -f .env || cp .env.example .env`.
Set the values below for these local servers.

```dotenv
QA_CHAT_URL=http://127.0.0.1:8010/v1/chat/completions
QA_MODEL=default_model
QA_REVISION=8b403126fc14f14cfc99bb4cfa72ecbc129ea677
QA_FINAL_FORMAT=plain
QA_RECOVER_ACTIONS=1
QA_MAX_OUTPUT_TOKENS=192
KEV_BASE_URL=http://127.0.0.1:8009
KEV_MODEL=kev-latest
KEV_REVISION=bf75a6a8848ea6960ff2ed108d9ed44c2941174f
KEV_TIMEOUT_S=10
KEV_DECISION_TIMEOUT_S=20
```

Load the file in the terminal that will launch the project and probe both servers.

```bash
set -a
. ./.env
set +a
.venv/bin/python -m quota_spec.preflight --probe qa kev --output results/local-access
```

Both local servers in this setup accept requests without a key. Model weights
and dependencies download during setup. Set per-token prices only when known.
A zero local provider price excludes hardware and electricity costs.
[Kev runtime](https://github.com/jaredpalmer/kev) ·
[QA checkpoint](https://huggingface.co/mlx-community/Qwen2.5-1.5B-Instruct-4bit)

## Hosted Jev and QA

Jev uses TypeSafe's hosted API. Put a key from the TypeSafe console in the
repo's ignored `.env` under `TYPESAFE_API_KEY`. The main README gives the
probe, error checks, and request preview. The reported study used local Kev
and history. [TypeSafe API](https://docs.typesafe.ai/api/system-one)

To try a hosted QA provider, set `QA_CHAT_URL` to the full chat-completions
URL, `QA_MODEL` to the provider's model ID, and `QA_API_KEY` if the provider
uses bearer authentication. If the endpoint requires
`max_completion_tokens`, set `QA_TOKEN_PARAMETER=max_completion_tokens`.
Use `QA_FINAL_FORMAT=json` for a JSON answer action or `plain` for a
plain-text terminal answer. Optional recovery makes one additional request
after an invalid intermediate action. Check the chosen settings with the
QA probe and a small development run before collecting new traces.
