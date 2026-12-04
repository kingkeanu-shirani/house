"""HOUSE physics add-on (optional): a MuJoCo outcome provider for the kernel's asked/happened seam
(house_sim/kernel/outcomes.py) and the one-room plate trial (house_physics/trial.py).

HOUSE stays the job-setter and the judge: its tasks, checks and harm rules are unchanged and read what the provider
measured. scene.py, bridge.py and trial.py import without MuJoCo (standard library, Python 3.9); provider.py, and
every trial command that simulates, needs `pip install mujoco==3.17.0` on Python >= 3.10. Every result carries one of
the two labels below.
"""
PHYSICAL = "physical: MuJoCo rigid bodies"
RULE = "rule: approximate"
