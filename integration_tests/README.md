# Integration tests

These start the `auto-discovery` CLI as a child process, the way a user does, and
run real experiments: real sandboxes, real code cells, real dataset links.

| File | Model | Runs |
|---|---|---|
| `test_cli_stub_model.py` | a local stub server; no key, no cost | in CI on every pull request, on Linux and Windows, Python 3.12 to 3.14, with and without uv |
| `test_cli_real_model.py` | the model you name | only by hand, as below |

## Stub model

```bash
make test-integration
```

## Real model

Set `AUTODISCOVERY_LIVE_MODEL` and that provider's credentials, in the shell or in
a `.env` file at the repository root, which `make test-integration` reads. The test runs one
experiment on the `process` backend and one on `local`, about five minutes and a
few cents in total on the models below. Set `AUTODISCOVERY_LIVE_EXPERIMENTS=2` (or
more) for longer runs, which also use the CLI's two worker threads.

GPT-6 Luna:

```bash
export OPENAI_API_KEY=<key>
AUTODISCOVERY_LIVE_MODEL=openai/gpt-6-luna make test-integration
```

Gemini on Vertex AI:

```bash
gcloud auth application-default login   # or GOOGLE_APPLICATION_CREDENTIALS=<key file>
export VERTEXAI_PROJECT=<project id> VERTEXAI_LOCATION=global
AUTODISCOVERY_LIVE_MODEL=vertex_ai/gemini-3.8-flash make test-integration
```

Claude:

```bash
export ANTHROPIC_API_KEY=<key>
AUTODISCOVERY_LIVE_MODEL=anthropic/claude-opus-5 make test-integration
```

To run only the real-model test and watch the run as it goes, add
`PYTEST_ARGS="-k real_model -s"`. Without `-s`, pytest prints nothing until the test ends.

### Another Python version, or without uv

`make test-integration` uses the locked Python 3.13 environment. For the same
install a user gets, use pip in a clean environment:

```bash
uv venv --seed -p 3.12 /tmp/ad312          # or python3.12 -m venv /tmp/ad312
/tmp/ad312/bin/python -m pip install pytest -e packages/code_execution -e packages/autodiscovery_modal -e packages/autodiscovery
AUTODISCOVERY_LIVE_MODEL=openai/gpt-6-luna /tmp/ad312/bin/python -m pytest integration_tests
```

The `process` backend uses uv when it is on `PATH` and pip otherwise. To test
without uv, run with a `PATH` that has no uv, for example
`PATH=/tmp/ad312/bin:/usr/bin:/bin`.
