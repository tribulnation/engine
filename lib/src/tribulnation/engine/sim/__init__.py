"""Simulated venue: SDK markets backed by a matching engine, with fault injection, for running processes without real orders."""

from .config import SimConfig, load_sim, sim_config
from .faults import Fault, Faults
from .simulator import SimMarkets
