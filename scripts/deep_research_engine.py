#!/usr/bin/env python3
"""Compatibility shim forwarding legacy deep_research_engine.py calls to devdeep_engine.py."""
from devdeep_engine import main

if __name__ == "__main__":
    raise SystemExit(main())
