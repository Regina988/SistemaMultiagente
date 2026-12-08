import unittest
from model import DroneModel

class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.model = DroneModel({
            "initial_positions": [
                (-20.0, 30.0, 0.0),
                (20.0, 30.0, 0.0),
                (0.0, 30.0, 20.0)
            ],
            "max_speed": 10.0,
            "step_duration_s": 1.0
        })
        self.model.sim_setup(steps=10, seed=1)

    def test_coordination_uses_model_drones(self):
        self.assertEqual(len(self.model.coordination.drones), len(self.model.drones))
        for drone in self.model.drones:
            self.assertIs(self.model.coordination.by_camera_id[drone.camera_id],drone)

    def test_coordination_changes_drone_movement(self):
        drone = self.model.drones[0]
        drone.coordination_point = (30.0, 0.0)
        initial_position = drone.position
        self.model.step()
        self.assertNotEqual(drone.position,initial_position)
        self.assertGreater(drone.position[0], initial_position[0])

    def test_other_drones_keep_exploring(self):
        drone = self.model.drones[0]
        drone.coordination_point = (30.0, 0.0)
        self.model.step()
        for other in self.model.drones[1:]:
            self.assertIsNone(other.coordination_point)

if __name__ == "__main__":
    unittest.main()
