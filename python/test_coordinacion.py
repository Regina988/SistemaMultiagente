"""Pruebas de coordinación y protocolo; ejecutar con unittest desde la raíz."""

import asyncio
import csv
import json
import math
import socket
import struct
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
import websockets

from coordinacion import (ALTITUD_REVISION_M, Coordination, LOCAL_MODEL, Server,
                          VISION, Vision, closest_distance, project_detection)
from evaluation.coverage import pack_visibility_mask
from obstacle_navigation import ObstacleMap, ObstacleMapError
from port_utils import PortConflictError, check_port_available, port_conflict_message


def observation(x=0, z=10, confidence=.9, match=True):
    return {"x": x, "z": z, "confidence": confidence, "match": match, "color_score": .8}


def camera_pose(drone_id=1):
    return {"tipo": "camara", "id_dron": drone_id,
            "posicion": {"x": 0, "y": 30, "z": 0},
            "frente": {"x": 0, "y": -1, "z": 0},
            "derecha": {"x": 1, "y": 0, "z": 0},
            "arriba": {"x": 0, "y": 0, "z": 1},
            "fov": 60, "aspecto": 1, "suelo": 0}


def visibility_packet(drone_id, position, mask):
    header = (
        b"VIS1"
        + bytes([drone_id])
        + struct.pack("<fff", *position)
        + struct.pack("<ff", 0.0, -1.0)
        + struct.pack("<ff", position[0], position[2])
        + struct.pack("<ffffff", -10.0, -10.0, 0.0, 0.0, 10.0, 10.0)
    )
    return header + pack_visibility_mask(mask)


def obstacle_map_payload(obstacles=None, **overrides):
    return {
        "tipo": "mapa_obstaculos",
        "version": 1,
        "origin_x": -10.0,
        "origin_z": -10.0,
        "width_m": 20.0,
        "height_m": 20.0,
        "cell_size_m": 1.0,
        "obstaculos": obstacles or [],
        **overrides,
    }


class ObstacleNavigationTests(unittest.TestCase):
    def test_dynamic_map_update_keeps_clear_path_and_replans_blocked_segment(self):
        model = Coordination({"drones": 3})
        model.sim_setup()
        server = Server(model, FakeVision())
        server.accept_obstacle_map(obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        ))
        drone = model.drones[0]
        drone.position = np.array([-8.0, 20.0, 0.0])
        direct_path = model._navigate(drone, (8.0, 0.0), 20.0, 100.0)
        self.assertAlmostEqual(direct_path[0], -7.6)
        original_path = list(drone.nav_path)
        self.assertEqual(len(original_path), 2)

        dynamic_payload = obstacle_map_payload([
            {"x": 0.0, "z": 0.0, "radio": 3.0, "y_min": 0.0, "y_max": 40.0}
        ], origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0)
        dynamic = server.accept_obstacle_map(dynamic_payload)
        self.assertEqual(drone.nav_path, original_path)
        model._navigate(drone, (8.0, 0.0), 20.0, 100.1)

        self.assertNotEqual(drone.nav_path, original_path)
        self.assertTrue(all(
            dynamic.segment_clear(a, b, 19.4, 20.6)
            for a, b in zip(drone.nav_path, drone.nav_path[1:])
        ))

    def test_astar_detours_at_blocked_altitude_and_passes_above_obstacle(self):
        obstacle_map = ObstacleMap.from_payload(obstacle_map_payload([
            {"x": 0.0, "z": 0.0, "radio": 2.0, "y_min": 0.0, "y_max": 24.0}
        ]))
        path = obstacle_map.find_path((-8.0, 0.0), (8.0, 0.0), 20.0)
        self.assertIsNotNone(path)
        self.assertGreater(sum(math.dist(a, b) for a, b in zip(path, path[1:])), 16.0)
        self.assertTrue(all(obstacle_map.segment_clear(a, b, 19.4, 20.6) for a, b in zip(path, path[1:])))
        self.assertTrue(obstacle_map.vertical_clear(8.0, 8.0, 20.0, 30.0))
        self.assertFalse(obstacle_map.vertical_clear(0.0, 0.0, 20.0, 30.0))

        high_path = obstacle_map.find_path((-8.0, 0.0), (8.0, 0.0), 30.0)
        self.assertIsNotNone(high_path)
        self.assertAlmostEqual(sum(math.dist(a, b) for a, b in zip(high_path, high_path[1:])), 16.0, places=3)

    def test_fallback_altitude_keeps_route_until_drone_clears_obstacle(self):
        class FallbackObstacleMap:
            def find_path(self, start, goal, altitude):
                if altitude < 34.0:
                    return None
                return [start, goal]

            def vertical_clear(self, *args):
                return True

            def segment_clear(self, *args):
                return True

        model = Coordination({"drones": 3})
        model.sim_setup()
        model.obstacle_map = FallbackObstacleMap()
        drone = model.drones[0]
        drone.position = np.array([-8.0, 30.0, 0.0])

        drone.position = model._navigate(drone, (8.0, 0.0), 30.0, 100.0)
        route = drone.nav_path
        self.assertEqual(drone.nav_altitude, 34.0)
        self.assertEqual(drone.navigation_status, "subiendo para evitar obstáculos")

        for step in range(9):
            drone.position = model._navigate(
                drone, (8.0, 0.0), 30.0, 100.1 + step * .1
            )
        self.assertIs(drone.nav_path, route)
        self.assertAlmostEqual(float(drone.position[1]), 34.0)

        previous_x = float(drone.position[0])
        drone.position = model._navigate(drone, (8.0, 0.0), 30.0, 101.1)
        self.assertGreater(float(drone.position[0]), previous_x)

    def test_map_rejects_invalid_schema_and_non_finite_obstacles(self):
        with self.assertRaisesRegex(ObstacleMapError, "versión"):
            ObstacleMap.from_payload(obstacle_map_payload(version=2))
        with self.assertRaisesRegex(ObstacleMapError, "resolución"):
            ObstacleMap.from_payload(obstacle_map_payload(cell_size_m=2.0))
        with self.assertRaisesRegex(ObstacleMapError, "no es finito"):
            ObstacleMap.from_payload(obstacle_map_payload([
                {"x": float("nan"), "z": 0.0, "radio": 1.0, "y_min": 0.0, "y_max": 2.0}
            ]))

    def test_no_route_returns_none_when_obstacles_close_the_area(self):
        wall = [
            {"x": 0.0, "z": float(z), "radio": 1.0, "y_min": 0.0, "y_max": 40.0}
            for z in range(-10, 11)
        ]
        obstacle_map = ObstacleMap.from_payload(obstacle_map_payload(wall))
        self.assertIsNone(obstacle_map.find_path((-8.0, 0.0), (8.0, 0.0), 20.0))

    def test_candidate_observation_points_are_clear_and_separated(self):
        obstacle_map = ObstacleMap.from_payload(obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        ))
        first = obstacle_map.observation_point((0.0, 0.0), (-30.0, 0.0))
        second = obstacle_map.observation_point(
            (0.0, 0.0), (30.0, 0.0), avoid_points=[first]
        )
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertAlmostEqual(math.dist(first, (0.0, 0.0)), 4.0, places=3)
        self.assertGreaterEqual(math.dist(first, second), 6.0)

    def test_close_review_falls_back_to_the_next_clear_observation_radius(self):
        obstacle_map = ObstacleMap.from_payload(obstacle_map_payload([
            {"x": 0.0, "z": 0.0, "radio": 7.0, "y_min": 0.0, "y_max": 15.0}
        ], origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0))
        model = Coordination({"drones": 3})
        model.sim_setup()
        model.obstacle_map = obstacle_map
        model.require_obstacle_map = True
        now = [100.0]
        model.clock = lambda: now[0]
        model.started = now[0]
        now[0] += .1
        model.observe(1, [observation(x=0.0, z=0.0)], now[0])
        model.sim_step()

        members = [drone for drone in model.drones if drone.candidate == 1]
        self.assertEqual(len(members), 2)
        for drone in members:
            self.assertIsNotNone(drone.observation_point)
            self.assertGreaterEqual(
                math.dist(drone.observation_point, (0.0, 0.0)), 9.9
            )

    def test_coordination_holds_when_patrol_route_has_no_safe_path(self):
        wall = [
            {"x": -62.0, "z": float(z), "radio": 1.0, "y_min": 0.0, "y_max": 40.0}
            for z in range(-100, 101)
        ]
        payload = obstacle_map_payload(
            wall, origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        )
        obstacle_map = ObstacleMap.from_payload(payload)
        model = Coordination({"drones": 3})
        model.sim_setup()
        model.obstacle_map = obstacle_map
        model.require_obstacle_map = True
        now = [100.0]
        model.clock = lambda: now[0]
        model.started = now[0]
        drone = model.drones[0]
        original = drone.position.copy()
        model.sim_step()
        self.assertTrue(np.array_equal(drone.position, original))
        self.assertEqual(drone.navigation_status, "esperando_ruta")

        clear_map = ObstacleMap.from_payload(obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        ))
        model.obstacle_map = clear_map
        now[0] += 1.1
        model.sim_step()
        self.assertNotEqual(drone.navigation_status, "esperando_ruta")
        self.assertFalse(np.array_equal(drone.position, original))


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        self.model = Coordination({"drones": 3})
        self.model.sim_setup()
        self.now = 100.
        self.model.clock = lambda: self.now
        self.model.started = self.now

    def see(self, drone_id, observations=None):
        self.now += .1
        self.model.observe(drone_id, [observation()] if observations is None else observations, self.now)

    def test_agents_and_independent_search_strips(self):
        self.assertEqual(len(self.model.drones), 3)
        for first, second in zip(self.model.drones, self.model.drones[1:]):
            self.assertLess(max(p[0] for p in first.route), min(p[0] for p in second.route))
        initial = [d.position.copy() for d in self.model.drones]
        self.model.sim_step()
        for old, drone in zip(initial, self.model.drones):
            self.assertAlmostEqual(float(np.linalg.norm(drone.position - old)), .4)

    def test_low_confidence_requests_nearest_free_helper(self):
        self.see(1, [observation(confidence=.4)])
        self.assertEqual([d.state for d in self.model.drones], ["duda", "duda", "patrullando"])
        self.assertEqual(self.model.snapshot()["enlaces"], [{"origen": "MAV_1", "destino": "MAV_2"}])
        before = self.model.drones[0].position.copy()
        self.model.sim_step()
        after = self.model.drones[0].position
        self.assertLess(after[1], before[1])
        self.assertLess(math.dist(after[[0, 2]], (0, 10)), math.dist(before[[0, 2]], (0, 10)))

    def test_candidate_never_assigns_more_than_two_drones(self):
        self.see(1)
        self.see(3)
        assigned = [drone.drone_id for drone in self.model.drones if drone.candidate == 1]
        self.assertEqual(assigned, [1, 2])
        self.assertIsNone(self.model.drones[2].candidate)

    def test_one_drone_cannot_confirm(self):
        for _ in range(5):
            self.see(1)
        self.assertIsNone(self.model.first_found)
        self.assertEqual(self.model.drones[0].state, "duda")

    def test_two_drones_need_two_fresh_observations_each(self):
        self.see(1)
        self.see(2)
        self.see(1)
        self.assertIsNone(self.model.first_found)
        self.see(2)
        self.assertEqual([d.state for d in self.model.drones], ["confirmado", "confirmado", "patrullando"])
        self.assertIsNotNone(self.model.first_found)

    def test_consensus_waits_until_both_drones_reach_review_altitude(self):
        self.model.obstacle_map = ObstacleMap.from_payload(obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        ))
        self.model.require_obstacle_map = True
        self.see(1)
        self.see(1)
        candidate = self.model.candidates[1]
        self.assertFalse(candidate["votes"])
        self.model.sim_step()

        members = [drone for drone in self.model.drones if drone.candidate == 1]
        self.assertEqual(len(members), 2)
        for drone in members:
            self.assertIsNotNone(drone.observation_point)
            drone.position = np.array([
                drone.observation_point[0], 20.0, drone.observation_point[1]
            ])

        self.see(1)
        self.see(1)
        self.see(2)
        self.see(2)
        self.assertIsNone(self.model.first_found)
        for _ in range(38):
            self.model.sim_step()
        for drone in members:
            self.assertAlmostEqual(float(drone.position[1]), 5.0, places=6)
            self.assertAlmostEqual(
                math.dist(drone.position[[0, 2]], drone.observation_point), 0.0, places=6
            )

        self.see(1)
        self.see(1)
        self.see(2)
        self.assertIsNone(self.model.first_found)
        self.see(2)
        self.assertEqual(candidate["confirmed"], True)
        self.assertEqual([drone.state for drone in members], ["confirmado", "confirmado"])

    def test_moving_candidate_is_followed_and_observation_points_replanned(self):
        self.model.obstacle_map = ObstacleMap.from_payload(obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        ))
        self.model.require_obstacle_map = True
        self.see(1, [observation(x=0.0, z=0.0)])
        self.model.sim_step()
        candidate = self.model.candidates[1]
        members = [drone for drone in self.model.drones if drone.candidate == 1]
        self.assertEqual(len(members), 2)
        for drone in members:
            self.assertIsNotNone(drone.observation_point)
            drone.position = np.array([
                drone.observation_point[0], 5.0, drone.observation_point[1]
            ])

        self.see(1, [observation(x=1.2, z=0.0)])
        self.assertGreater(candidate["point"][0], .5)
        self.assertFalse(candidate["votes"])
        self.assertTrue(all(drone.observation_point is None for drone in members))

        self.model.sim_step()
        self.assertTrue(all(drone.observation_point is not None for drone in members))
        self.assertGreaterEqual(
            math.dist(members[0].observation_point, members[1].observation_point), 6.0
        )

    def test_two_clear_color_mismatches_at_close_range_release_both_drones(self):
        self.model.obstacle_map = ObstacleMap.from_payload(obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        ))
        self.model.require_obstacle_map = True
        self.see(1, [observation(match=False)])
        self.assertEqual([drone.state for drone in self.model.drones], ["duda", "duda", "patrullando"])
        self.see(1, [observation(match=False)])
        self.assertIn(1, self.model.candidates)

        self.model.sim_step()
        members = [drone for drone in self.model.drones if drone.candidate == 1]
        self.assertTrue(all(drone.observation_point is not None for drone in members))
        for drone in members:
            drone.position = np.array([
                drone.observation_point[0], ALTITUD_REVISION_M, drone.observation_point[1]
            ])
        self.see(1, [observation(match=False)])
        self.assertIn(1, self.model.candidates)
        self.see(1, [observation(match=False)])
        self.assertFalse(self.model.candidates)
        self.assertTrue(all(
            drone.state == "patrullando" and drone.candidate is None
            for drone in self.model.drones
        ))

        # The same visible person must not recreate doubt on the next frame.
        self.see(1, [observation(match=False)])
        self.assertFalse(self.model.candidates)
        self.assertEqual([drone.state for drone in self.model.drones],
                         ["patrullando"] * len(self.model.drones))

        # A later positive color match clears the rejection and can be reviewed.
        self.see(1, [observation(match=True)])
        self.assertTrue(self.model.candidates)
        self.assertEqual(self.model.drones[0].state, "duda")

    def test_rejected_person_who_moves_out_of_suppression_radius_can_be_reviewed(self):
        self.model.rejected_targets.append({"point": (0.0, 10.0), "seen": self.now})
        self.see(1, [observation(x=5.0, z=10.0, match=False)])
        self.assertFalse(self.model.candidates)
        self.see(1, [observation(x=9.0, z=10.0, match=False)])
        self.assertTrue(self.model.candidates)
        self.assertEqual(self.model.drones[0].state, "duda")

    def test_server_profile_cannot_confirm_without_a_valid_obstacle_map(self):
        self.model.require_obstacle_map = True
        for drone_id in (1, 2, 1, 2, 1, 2):
            self.see(drone_id)
        self.assertFalse(self.model.candidates[1]["votes"])
        self.assertIsNone(self.model.first_found)

    def test_other_person_does_not_confirm_assigned_candidate(self):
        self.see(1)
        self.see(1)
        self.see(2, [observation(x=30)])
        self.see(2, [observation(x=30)])
        self.assertIsNone(self.model.first_found)

    def test_person_with_other_color_starts_doubt_but_invalid_data_does_not(self):
        self.see(1, [observation(match=False)])
        self.assertEqual([drone.state for drone in self.model.drones], ["duda", "duda", "patrullando"])

        model = Coordination({"drones": 3})
        model.sim_setup()
        now = [100.0]
        model.clock = lambda: now[0]
        model.started = now[0]
        for value in (observation(x=float("nan")), observation(x=200),
                      observation(confidence=.2)):
            now[0] += .1
            model.observe(1, [value], now[0])
        self.assertEqual(model.candidates, {})

    def test_repeated_and_stale_frames_do_not_count(self):
        self.see(1)
        candidate = self.model.candidates[1]
        self.model.observe(1, [observation()], self.now)
        self.assertEqual(candidate["votes"][1][1], 1)
        self.now += 4
        self.model.observe(1, [observation()], self.now - 4)
        self.see(2)
        self.see(2)
        self.assertIsNone(self.model.first_found)

    def test_missed_detection_breaks_consecutive_votes(self):
        self.see(1)
        self.see(1, [])
        self.see(1)
        self.see(2)
        self.see(2)
        self.assertIsNone(self.model.first_found)
        self.see(1)
        self.assertIsNotNone(self.model.first_found)

    def test_low_confidence_never_votes(self):
        for _ in range(3):
            self.see(1, [observation(confidence=.4)])
            self.see(2, [observation(confidence=.4)])
        self.assertIsNone(self.model.first_found)

    def test_expired_candidate_releases_both_drones(self):
        self.see(1)
        self.now += 9
        self.model.sim_step()
        self.assertEqual(self.model.candidates, {})
        self.assertTrue(all(d.state == "patrullando" and d.candidate is None for d in self.model.drones))

    def test_continual_doubt_has_a_time_limit(self):
        self.see(1, [observation(confidence=.4)])
        candidate = self.model.candidates[1]
        self.now += 31
        candidate["seen"] = self.now
        self.model.sim_step()
        self.assertFalse(self.model.candidates)

    def test_crossing_paths_and_movement_separation(self):
        a, b = np.array([-4., 30, 0]), np.array([4., 30, 0])
        self.assertEqual(closest_distance(a, b, b, a), 0)
        first, second = self.model.drones[:2]
        first.position, second.position = np.array([-3., 30, 0]), np.array([3., 30, 0])
        first.route, second.route = [b], [a]
        first.waypoint = second.waypoint = 0
        self.model.sim_step()
        self.assertGreaterEqual(np.linalg.norm(first.position - second.position), 6)

    def test_projection_and_truncated_boxes(self):
        box = {"x1": 40, "x2": 60, "y1": 20, "y2": 50}
        self.assertTrue(np.allclose(project_detection(box, camera_pose(), (100, 100, 3)), (0, 0)))
        self.assertIsNone(project_detection({**box, "y2": 100}, camera_pose(), (100, 100, 3)))
        pose = camera_pose()
        pose["frente"] = {"x": 0, "y": 1, "z": 0}
        self.assertIsNone(project_detection(box, pose, (100, 100, 3)))


class FakeVision:
    def detect(self, image):
        return [{"class": "person", "confidence": .9,
                 "bounding_box": {"x1": 40, "x2": 60, "y1": 20, "y2": 50},
                 "target_match": {"color_match": True}, "attributes": {"color_score": .8}}]


class CoverageIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.model = Coordination({"drones": 3})
        self.model.sim_setup()
        self.server = Server(self.model, FakeVision())

    def test_visibility_masks_accumulate_unique_area_and_distance(self):
        first = np.zeros((200, 200), dtype=bool)
        first[0:10, 0:10] = True
        second = np.zeros((200, 200), dtype=bool)
        second[0:10, 5:15] = True

        self.server.record_visibility(
            visibility_packet(1, (0.0, 30.0, 0.0), first)
        )
        summary = self.server.record_visibility(
            visibility_packet(1, (3.0, 30.0, 4.0), second)
        )

        self.assertEqual(summary["covered_samples"], 150)
        self.assertAlmostEqual(summary["coverage_pct"], 0.375)
        self.assertAlmostEqual(summary["covered_area_m2"], 150.0)
        self.assertAlmostEqual(summary["visible_area_by_drone_m2"][1], 150.0)
        self.assertAlmostEqual(summary["distance_total_m"], 5.0)
        self.assertAlmostEqual(summary["distance_delta_m"], 5.0)
        self.assertEqual(self.server.visibility_frames, 2)

    def test_overlapping_drones_do_not_double_count_coverage(self):
        mask = np.zeros((200, 200), dtype=bool)
        mask[20:30, 40:50] = True

        self.server.record_visibility(
            visibility_packet(1, (0.0, 30.0, 0.0), mask)
        )
        summary = self.server.record_visibility(
            visibility_packet(2, (0.0, 30.0, 0.0), mask)
        )

        self.assertEqual(summary["covered_samples"], 100)
        self.assertAlmostEqual(summary["coverage_pct"], 0.25)
        self.assertEqual(summary["visible_area_by_drone_m2"], {1: 100.0, 2: 100.0, 3: 0.0})

    def test_visibility_mask_rejects_unknown_drone(self):
        mask = np.zeros((200, 200), dtype=bool)
        with self.assertRaisesRegex(ValueError, "ID de dron desconocido"):
            self.server.record_visibility(
                visibility_packet(9, (0.0, 30.0, 0.0), mask)
            )

    def test_coverage_and_drone_metrics_are_saved(self):
        mask = np.zeros((200, 200), dtype=bool)
        mask[0:10, 0:20] = True
        self.server.record_visibility(
            visibility_packet(1, (0.0, 30.0, 0.0), mask)
        )

        with tempfile.TemporaryDirectory() as temporary_dir:
            self.server.save_metrics(Path(temporary_dir))
            with (Path(temporary_dir) / "coverage_metrics.csv").open(
                newline="", encoding="utf-8"
            ) as input_file:
                coverage = next(csv.DictReader(input_file))
            with (Path(temporary_dir) / "drone_metrics.csv").open(
                newline="", encoding="utf-8"
            ) as input_file:
                drones = list(csv.DictReader(input_file))

        self.assertEqual(int(coverage["covered_samples"]), 200)
        self.assertAlmostEqual(float(coverage["coverage_pct"]), 0.5)
        self.assertEqual(drones[0]["drone_id"], "MAV_1")
        self.assertAlmostEqual(float(drones[0]["visible_area_total_m2"]), 200.0)


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.model = Coordination({"drones": 3})
        self.model.sim_setup()
        self.server = Server(self.model, FakeVision())
        self.listener_context = websockets.serve(self.server.camera, "127.0.0.1", 0)
        self.listener = await self.listener_context.__aenter__()
        self.url = f"ws://127.0.0.1:{self.listener.sockets[0].getsockname()[1]}"
        ok, jpg = cv2.imencode(".jpg", np.zeros((100, 100, 3), np.uint8))
        self.assertTrue(ok)
        self.jpg = jpg.tobytes()

    async def asyncTearDown(self):
        await self.listener_context.__aexit__(None, None, None)

    async def frame(self, socket, drone_id, pose=True):
        if pose:
            await socket.send(json.dumps(camera_pose(drone_id)))
        await socket.send(bytes([drone_id]) + self.jpg)
        return json.loads(await asyncio.wait_for(socket.recv(), 5))

    async def test_jpg_and_pose_produce_consensus_over_websocket(self):
        self.model.obstacle_map = ObstacleMap.from_payload(obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        ))
        async with websockets.connect(self.url) as a, websockets.connect(self.url) as b:
            response = await self.frame(a, 1)
            self.assertEqual(response["estado"], "duda")
            self.model.sim_step()
            for drone in self.model.drones:
                if drone.candidate == 1:
                    drone.position = np.array([
                        drone.observation_point[0], ALTITUD_REVISION_M,
                        drone.observation_point[1],
                    ])
            for _ in range(2):
                response = await self.frame(a, 1)
                response = await self.frame(b, 2)
            self.assertTrue(response["detectado"])
            self.assertEqual(response["estado"], "confirmado")
            self.assertEqual(self.server.frames, 5)

    async def test_legacy_jpg_is_detected_but_cannot_vote(self):
        async with websockets.connect(self.url) as socket:
            response = await self.frame(socket, 1, pose=False)
            self.assertTrue(response["detectado"])
            self.assertFalse(response["localizacion_disponible"])
            self.assertFalse(self.model.candidates)

    async def test_malformed_packet_does_not_close_connection(self):
        async with websockets.connect(self.url) as socket:
            for message in (b"", b"\x00invalid", b"\x01not_a_jpg"):
                await socket.send(message)
                self.assertIn("error", json.loads(await socket.recv()))
            self.assertTrue((await self.frame(socket, 1))["detectado"])

    async def test_pose_is_consumed_only_once(self):
        async with websockets.connect(self.url) as socket:
            self.assertTrue((await self.frame(socket, 1))["localizacion_disponible"])
            self.assertFalse((await self.frame(socket, 1, pose=False))["localizacion_disponible"])


class SwarmStateTests(unittest.TestCase):
    def setUp(self):
        self.model = Coordination({"drones": 3})
        self.model.sim_setup()
        self.server = Server(self.model, FakeVision())

    def test_server_holds_drones_until_map_is_valid(self):
        state = self.server.build_swarm_state()
        self.assertFalse(state["navegacion"]["mapa_listo"])
        self.assertEqual(state["drones"], [])
        self.assertFalse(state["vision"]["datos_disponibles"])

    def test_valid_map_unlocks_state_and_includes_latest_detection(self):
        payload = obstacle_map_payload(
            origin_x=-100.0, origin_z=-100.0, width_m=200.0, height_m=200.0
        )
        self.server.accept_obstacle_map(payload)
        self.server.latest_detections[1] = {"detectado": True, "confianza": .42}
        state = self.server.build_swarm_state()
        self.assertTrue(state["navegacion"]["mapa_listo"])
        self.assertEqual(len(state["drones"]), 3)
        self.assertEqual(len(state["vision"]["por_dron"]), 3)
        first = state["vision"]["por_dron"][0]
        self.assertTrue(first["dato_disponible"])
        self.assertTrue(first["detectado"])
        self.assertAlmostEqual(first["confianza"], .42)

    def test_invalid_map_is_rejected_and_keeps_drones_held(self):
        with self.assertRaisesRegex(ObstacleMapError, "versión"):
            self.server.accept_obstacle_map(obstacle_map_payload(version=99))
        self.server.obstacle_map_error = "Mapa rechazado: versión de mapa no compatible"
        with self.assertRaisesRegex(ObstacleMapError, "no cubren el área de patrullaje"):
            self.server.accept_obstacle_map(obstacle_map_payload())
        state = self.server.build_swarm_state()
        self.assertFalse(state["navegacion"]["mapa_listo"])
        self.assertEqual(state["drones"], [])
        self.assertIn("versión", state["navegacion"]["error"])


class PortDiagnosticsTests(unittest.TestCase):
    def test_port_conflict_message_names_profile_and_other_listener(self):
        message = port_conflict_message(8767, "servidor_enjambre.py")
        self.assertIn("puerto 8767 ya está ocupado", message)
        self.assertIn("coordinacion.py", message)
        self.assertIn("se ejecutan por separado", message)

    def test_preflight_detects_an_already_bound_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            with self.assertRaisesRegex(PortConflictError, f"puerto {port} ya está ocupado"):
                check_port_available("localhost", port, "coordinacion.py")

@unittest.skipUnless(LOCAL_MODEL.exists(), "Primero descarga el modelo con --preparar-modelo")
class RealModelTests(unittest.TestCase):
    def test_openvino_detects_people_in_repository_image(self):
        image = cv2.imread(str(VISION / "bus.jpg"))
        self.assertIsNotNone(image)
        detections = Vision(LOCAL_MODEL, "orange").detect(image)
        self.assertTrue(detections)
        self.assertTrue(all(d["class"] == "person" and "target_match" in d for d in detections))


if __name__ == "__main__":
    unittest.main()
