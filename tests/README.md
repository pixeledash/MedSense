# Running the tests

Tests that need Firestore use the local emulator with project id `demo-medsense` (no cloud, no credentials).
They skip with a message when the emulator is not running.

```sh
export JAVA_HOME=/opt/homebrew/opt/openjdk@21 PATH=/opt/homebrew/opt/openjdk@21/bin:$PATH
firebase emulators:exec --only firestore,auth --project demo-medsense "uv run pytest -v"
```

BigQuery is faked; no test loads Application Default Credentials.
