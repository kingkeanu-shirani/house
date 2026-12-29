# Source and asset provenance

The original Python environment, catalog and build brief were supplied by the
user and are kept under `catalog/raw/`, unchanged but for one added catalog entry
(below). No separate source license was included with them. On 2026-11-29 the user put the whole project,
these inputs included, under the Apache License 2.0 (`LICENSE`). The catalog as
supplied is in git history (commit 1dd253b, `catalog/raw/household_catalog.txt`);
today's file is that file plus one added entry, with the same CRLF bytes.

The added implementation, tests and documents were created for this project.
There are no downloaded third-party models, images, meshes, sounds, datasets or
code snippets. `house_sim` imports only Python's standard library. The optional
`house_physics/` add-on imports `mujoco` and numpy, and its browser replay loads
three.js from a public server. Optional package building uses the installed
setuptools tooling; it is not part of this repository.
