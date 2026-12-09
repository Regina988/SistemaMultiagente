import unittest
import numpy as np
from model import DroneModel
from evaluation.coverage import pack_visibility_mask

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

    def test_queued_camera_masks_update_coverage_and_distance(self):
        self.model.start_live(seed=1)
        first = np.zeros((200, 200), dtype=bool)
        first[0:10, 0:10] = True
        second = np.zeros((200, 200), dtype=bool)
        second[0:10, 5:15] = True

        self.model.queue_camera_observation(
            1, (0.0, 30.0, 0.0), pack_visibility_mask(first)
        )
        self.model.sim_step()
        self.model.queue_camera_observation(
            1, (3.0, 30.0, 4.0), pack_visibility_mask(second)
        )
        self.model.sim_step()

        self.assertEqual(self.model.coverage.observed_samples, 150)
        self.assertAlmostEqual(self.model.coverage_pct, 0.375)
        self.assertAlmostEqual(self.model.distance_total_m, 5.0)

    def test_camera_observation_rejects_unknown_id_or_bad_mask(self):
        self.model.start_live(seed=1)
        mask = np.zeros((200, 200), dtype=bool)
        with self.assertRaisesRegex(ValueError, "Unknown camera id"):
            self.model.queue_camera_observation(
                9, (0.0, 30.0, 0.0), pack_visibility_mask(mask)
            )
        with self.assertRaisesRegex(ValueError, "Visibility mask must be"):
            self.model.queue_camera_observation(
                1, (0.0, 30.0, 0.0), b"bad"
            )

if __name__ == "__main__":
    unittest.main()
