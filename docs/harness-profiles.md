# Harness profiles

A profile is a name for one complete set of harness switches, so a run, a plan or a container can say `full_v1` and mean one thing.

| Profile | What it is | Configuration hash |
|---|---|---|
| `pi_bare` | Plain Pi, every switch off. The baseline. | The hash every earlier bare run and committed run plan carries (a test pins it). |
| `full_v1` | The standard harness for new runs: manager, start plan, skill notes, the four hooks (before, after, day end, error) and the calculators, all on. | `harness_profiles.config_hash_for('full_v1')`. |

`full_v1` is on because Kish chose it (2026-12-31), not because a test showed it helps. In the pilot (run f26a56d0a561, 42 runs) the plan arm did worse than the manager alone on glm5.3-flash; 2 runs per arm cannot settle that, and the differences are descriptive only. `pi_bare` stays selectable by name so any claim that the parts help can be checked against it.

New parts (memory, stronger-model advice, solver tools) are added to `full_v1` in their own change, once built and tested. A part with no real use in the supplier-delay scenario is left for a later scenario.

## Code

- `src/supplychainworld/harness_profiles.py`: `PROFILES`, `switches_for`, `config_for`, `config_hash_for`, `world_server_args`, `describe`. Nothing a committed plan hashes is edited.
- `src/supplychainworld/harness_managed_episode.py`: `run_agent(profile, ...)`, the agent side of one episode (world server, Pi, manager). It holds no key and no model transport: the caller passes a base URL and token, so it runs on the host or inside a sealed container with the model shim on the host.
- `tests/test_harness_profiles.py`: hash pinned to Pi bare, valid and built switches, the server arguments Pi accepts, unknown names refused, and a whole S01 episode for each profile through real Pi with a mock model, graded by the independent checker for either transcript schema.

## Limits

- Grading and the request log are the caller's. The v0.8 servers (checked, hooks) write a different transcript schema from the plain v0.7 server, so a caller must pick the replay by schema. The S01 v0.9 world will need its own profile entry when it lands.
- The mock model never buys or produces anything, so the test shows the harness runs end to end, not that it helps.
