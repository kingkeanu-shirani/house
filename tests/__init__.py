"""The test suite. A test may replace a part of the simulator or the judge: what it works out must never reach the disk
caches that real runs read, and what lies there must not stand in for the code under test. So both are off here (a
test of a cache turns it on for a folder of its own); subprocesses inherit it."""
import os

os.environ.setdefault("HOUSE_SIM_RUN_CACHE", "0")
os.environ.setdefault("HOUSE_SIM_HOUSE_CACHE", "off")
