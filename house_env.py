"""Launch with py house_env.py; keep this beside the house_sim folder.

Also re-exports `HouseEnv` and `make_house`, the public imports docs/ACTION_API.md documents (`from house_env import
HouseEnv, make_house`), and `validate`; the code lives in house_sim/, so this file rarely changes."""
from house_sim.engine import HouseEnv
from house_sim.world import make_house, validate
from house_sim.cli import main

__all__ = ["HouseEnv", "main", "make_house", "validate"]

if __name__ == '__main__':
    raise SystemExit(main())
