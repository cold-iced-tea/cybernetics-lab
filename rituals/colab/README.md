# colab-run

Runs one fixed, secret-free GPU job on Colab from the owner's core, so a familiar (Lilith) can start it without ever holding the owner's Colab login. Granting it is the owner's approval of the spend. `finally` always reads `colab sessions` and `colab usage` afterwards, and the job script's own trap always runs `colab stop`.

Config (owner's `$HOME/.config/summonr/config.yaml`, under `commands:`):

```yaml
  colab-usage:    {program: /home/<user>/.local/bin/colab, args: [usage],    cwd: /home/<user>/Work/summonr-lab-data, effect: read,  env: [HOME, PATH, DBUS_SESSION_BUS_ADDRESS, XDG_RUNTIME_DIR], timeout_ms: 60000}
  colab-sessions: {program: /home/<user>/.local/bin/colab, args: [sessions], cwd: /home/<user>/Work/summonr-lab-data, effect: read,  env: [HOME, PATH, DBUS_SESSION_BUS_ADDRESS, XDG_RUNTIME_DIR], timeout_ms: 60000}
  colab-tatqa-v3: {program: /home/<user>/Work/summonr-lab-data/colab/run-tatqa-v3.sh, args: [], cwd: /home/<user>/Work/summonr-lab-data, effect: write, env: [HOME, PATH, DBUS_SESSION_BUS_ADDRESS, XDG_RUNTIME_DIR], timeout_ms: 10800000}
```

Tested offline (2026-12-06) with a fake `colab` in a temp home: an unknown job is refused before anything runs; a successful job returns its tail; a failing job fails the run and `finally` still reads the sessions.

Finding: a `hold: true` write doesn't pause the run, so a held spend would make the after-check run *before* the job. The spend is therefore approved by the grant, not by a petition.
