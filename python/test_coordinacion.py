"""Pruebas de coordinación y protocolo; ejecutar con unittest desde la raíz."""

import asyncio
import csv
import json
import math
import struct
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
import websockets

from coordinacion import (Coordination, LOCAL_MODEL, Server, VISION, Vision,
                          closest_distance, project_detection)
from evaluation.coverage import pack_visibility_mask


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

    def test_other_person_does_not_confirm_assigned_candidate(self):
        self.see(1)
        self.see(1)
        self.see(2, [observation(x=30)])
        self.see(2, [observation(x=30)])
        self.assertIsNone(self.model.first_found)

    def test_wrong_color_or_invalid_values_do_not_create_candidates(self):
        for value in (observation(match=False), observation(x=float("nan")),
                      observation(x=200), observation(confidence=.2)):
            self.see(1, [value])
        self.assertEqual(self.model.candidates, {})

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
        self.listener = await websockets.serve(self.server.camera, "127.0.0.1", 0)
        self.url = f"ws://127.0.0.1:{self.listener.sockets[0].getsockname()[1]}"
        ok, jpg = cv2.imencode(".jpg", np.zeros((100, 100, 3), np.uint8))
        self.assertTrue(ok)
        self.jpg = jpg.tobytes()

    async def asyncTearDown(self):
        self.listener.close()
        await self.listener.wait_closed()

    async def frame(self, socket, drone_id, pose=True):
        if pose:
            await socket.send(json.dumps(camera_pose(drone_id)))
        await socket.send(bytes([drone_id]) + self.jpg)
        return json.loads(await asyncio.wait_for(socket.recv(), 5))

    async def test_jpg_and_pose_produce_consensus_over_websocket(self):
        async with websockets.connect(self.url) as a, websockets.connect(self.url) as b:
            for _ in range(2):
                response = await self.frame(a, 1)
                response = await self.frame(b, 2)
            self.assertTrue(response["detectado"])
            self.assertEqual(response["estado"], "confirmado")
            self.assertEqual(self.server.frames, 4)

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
