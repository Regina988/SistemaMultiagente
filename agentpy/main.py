"""Small offline smoke run; live camera evaluation runs in servidor_vision.py."""

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SWARM_ROOT = PROJECT_ROOT / "swarm_agents"
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(SWARM_ROOT))

from model import DroneModel  # noqa: E402


parameters = {
    "num_drones": 3,
    "initial_positions": [
        (0.0, 30.0, 0.0),
        (-25.0, 30.0, 0.0),
        (25.0, 30.0, 0.0),
    ],
    "step_duration_s": 1.0,
}

model = DroneModel(parameters)
output = model.run(steps=5, display=False)
print(output["variables"][model.type])
