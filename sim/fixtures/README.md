# Sim fixtures — shape reference only.

The sim flow (`SIMULATE=1`, `POST /trigger`) generates synthetic session IDs of
the form `devin-sim-<sha1>` and does NOT load these files. The `_sim_session` /
`_sim_messages` fallbacks in `devin.py` return canned responses keyed by that
generated ID, so to replay recorded responses you must name the file after the
generated ID (e.g. `devin-sim-c84b832976.session.json`).

These `sim-dummy.*` files exist as:
1. A shape example for the v3 session/message envelope.
2. Input for the unit tests in `tests/test_smoke.py`.

They are not wired into the live sim progression.
