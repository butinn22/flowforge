"""Private process entry point. Keep the parent Hermes session out of agent history."""
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from flowforge.core import engine, store

    store._ROOT = Path(sys.argv[1])
    engine.run_worker(sys.argv[2], sys.argv[3])
